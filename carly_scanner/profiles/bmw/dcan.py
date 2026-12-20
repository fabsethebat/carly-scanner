"""BMW D-CAN access through an ELM327.

Addressing scheme (UNVERIFIED on the target car):
  * tester sends on CAN id 0x6F1, first data byte = target module address
    (ISO 15765-2 *extended addressing*) → ``ATSH6F1`` + ``ATCEA<addr>``
  * module answers on 0x600 + addr, first data byte = 0xF1 (tester)
    → receive filter ``ATCRA6xx``
  * ISO-TP flow control from tester must also carry the address byte
    → ``ATFCSH6F1``, ``ATFCSD<addr>300000``, ``ATFCSM1``

Per the EdiabasLib documentation, stock ELM327 adapters can only reach BMW
modules over D-CAN, which BMW introduced on the OBD socket from 03/2007.
Older E87s expose only the emissions OBD (0x7DF/0x7E8) over CAN.

Only read services are used. Discovery probe = TesterPresent (0x3E 00);
any answer (positive or negative) means "a module is at this address".
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

from carly_scanner.core.safety import BlockedCommand
from carly_scanner.core.session import Session
from carly_scanner.core.transport.base import TransportError
from carly_scanner.core.uds import DtcRecord, UdsClient, UdsResponse
from carly_scanner.profiles.bmw.modules import E_SERIES, ChassisTable

TESTER = 0xF1
TESTER_CAN_ID = "6F1"


@dataclass
class ModuleProbe:
    addr: int
    present: bool
    name: str
    verified: bool
    response: str  # describe() of the probe
    raw: list[str] = field(default_factory=list)

    @property
    def short(self) -> str:
        """Compact probe result for narrow tables: OK / NRC 0x11 / error / —."""
        if self.response == "positive":
            return "OK"
        if self.response.startswith("NRC 0x"):
            return self.response[:8]
        if self.response.startswith("error"):
            return "error"
        return "—"


@dataclass
class ModuleDtcs:
    addr: int
    name: str
    verified: bool
    dialect: str  # "UDS 0x19", "KWP 0x18", or "?"
    dtcs: list[DtcRecord] = field(default_factory=list)
    raw: list[str] = field(default_factory=list)
    error: str | None = None
    ident: UdsResponse | None = None

    def summary_line(self) -> str:
        """One line per module: address, label, dialect, number of DTCs, error."""
        dtcs = "—" if self.error else f"{len(self.dtcs)} DTC(s)"
        line = f"0x{self.addr:02X}  {self.name:<56} {self.dialect:<9} {dtcs}"
        return f"{line}  error: {self.error}" if self.error else line


class BmwDcan:
    def __init__(
        self, session: Session, *, timeout_ms: int = 200, table: ChassisTable = E_SERIES
    ) -> None:
        self.s = session
        self.timeout_ms = timeout_ms
        # Only labels + the quick-scan list come from the table; any address
        # can be probed and read.
        self.table = table

    def client(self, addr: int, *, flow_control: bool = True) -> UdsClient:
        """``flow_control=False`` skips the FC setup for requests whose answer is a
        single frame (the discovery probe) — saves a round trip per address."""

        async def _address() -> None:
            await self.s.set_timeout_ms(self.timeout_ms)
            await self.s.set_header(TESTER_CAN_ID)
            await self.s.set_ext_address(addr)
            await self.s.set_receive_filter(f"{0x600 + addr:03X}")
            if flow_control:
                await self.s.set_flow_control(TESTER_CAN_ID, f"{addr:02X}300000")

        return UdsClient(self.s, _address, ext_addressing=True)

    async def leave(self) -> None:
        """Restore standard OBD addressing so the live view keeps working."""
        await self.s.obd_addressing()

    # -- discovery -------------------------------------------------------
    async def probe(self, addr: int) -> ModuleProbe:
        name, verified = self.table.name(addr)
        try:
            r = await self.client(addr, flow_control=False).tester_present()
        except TransportError as e:
            return ModuleProbe(addr, False, name, verified, f"error: {e}")
        return ModuleProbe(addr, r.responded, name, verified, r.describe(), r.raw)

    async def scan(
        self,
        addresses: Iterable[int] | None = None,
        progress: Callable[[int, int, ModuleProbe], None] | None = None,
    ) -> list[ModuleProbe]:
        addrs = list(self.table.quick_scan if addresses is None else addresses)
        out = []
        try:
            for i, a in enumerate(addrs):
                p = await self.probe(a)
                out.append(p)
                if progress:
                    progress(i + 1, len(addrs), p)
        finally:
            await self.leave()
        return out

    # -- fault memory ----------------------------------------------------
    async def read_dtcs(self, addr: int) -> ModuleDtcs:
        """Try UDS 0x19 02 first, fall back to KWP2000 0x18 (E-series DME/CAS etc.)."""
        name, verified = self.table.name(addr)
        res = ModuleDtcs(addr, name, verified, "?")
        c = self.client(addr)
        try:
            r, dtcs = await c.read_dtcs_uds(0xFF)
            res.raw += [f"19 02 FF → {x}" for x in r.raw] or [f"19 02 FF → {r.describe()}"]
            if r.ok:
                res.dialect, res.dtcs = "UDS 0x19", dtcs
            else:
                r2, dtcs2 = await c.read_dtcs_kwp()
                res.raw += [f"18 02 FF FF → {x}" for x in r2.raw] or [
                    f"18 02 FF FF → {r2.describe()}"
                ]
                if r2.ok:
                    res.dialect, res.dtcs = "KWP 0x18", dtcs2
                    res.ident = await c.read_ident_kwp()
                else:
                    res.error = f"UDS: {r.describe()} / KWP: {r2.describe()}"
        except (TransportError, BlockedCommand) as e:
            res.error = str(e)
        return res

    async def read_all(
        self,
        addresses: Iterable[int],
        progress: Callable[[int, int, ModuleDtcs], None] | None = None,
    ) -> list[ModuleDtcs]:
        addrs = list(addresses)
        out = []
        try:
            for i, a in enumerate(addrs):
                m = await self.read_dtcs(a)
                out.append(m)
                if progress:
                    progress(i + 1, len(addrs), m)
        finally:
            await self.leave()
        return out
