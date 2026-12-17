"""Adapter session: initialisation, protocol detection, serialised command queue.

Every byte to the adapter goes through :meth:`Session.command`, which

* serialises access (one outstanding command; ELM327 is half-duplex),
* runs the safety guard (:mod:`carly_scanner.core.safety`),
* records TX/RX in the raw log so the UI console shows exactly what happened,
* avoids redundant ``ATSH`` / ``ATCEA`` round trips by caching adapter state.
"""

from __future__ import annotations

import asyncio
import contextlib
import contextvars
import time
from collections import deque
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field

from carly_scanner.core.isotp import ParseResult, parse_response
from carly_scanner.core.safety import BlockedCommand, check_command
from carly_scanner.core.transport.base import Transport, TransportError

PROTOCOLS = {
    0: "Automatic",
    1: "SAE J1850 PWM",
    2: "SAE J1850 VPW",
    3: "ISO 9141-2",
    4: "ISO 14230-4 KWP (5 baud init)",
    5: "ISO 14230-4 KWP (fast init)",
    6: "ISO 15765-4 CAN (11 bit, 500 kbaud)",
    7: "ISO 15765-4 CAN (29 bit, 500 kbaud)",
    8: "ISO 15765-4 CAN (11 bit, 250 kbaud)",
    9: "ISO 15765-4 CAN (29 bit, 250 kbaud)",
    10: "SAE J1939 CAN",
}


#: Set to True inside a task (e.g. the live-poll loop) to tag its traffic as
#: routine so the UI console can hide it. Errors are never tagged quiet.
quiet_raw: contextvars.ContextVar[bool] = contextvars.ContextVar("quiet_raw", default=False)


@dataclass
class RawEntry:
    ts: float
    kind: str  # "tx", "rx", "info", "error", "blocked"
    text: str
    quiet: bool = False


class RawLog:
    """Ring buffer of everything sent/received, with change observers."""

    def __init__(self, maxlen: int = 5000) -> None:
        self.entries: deque[RawEntry] = deque(maxlen=maxlen)
        self.observers: list[Callable[[RawEntry], None]] = []

    def add(self, kind: str, text: str) -> None:
        quiet = quiet_raw.get() and kind not in ("error", "blocked")
        e = RawEntry(time.time(), kind, text, quiet)
        self.entries.append(e)
        for cb in list(self.observers):
            cb(e)


@dataclass
class SessionInfo:
    elm_version: str = ""
    device_desc: str = ""
    voltage: str = ""
    protocol: int | None = None
    protocol_name: str = ""
    connected: bool = False


@dataclass
class Stats:
    commands: int = 0
    total_time: float = 0.0
    timeouts: int = 0
    last_latency: float = 0.0
    per_cmd: dict[str, float] = field(default_factory=dict)


class SessionError(Exception):
    pass


class Session:
    def __init__(
        self,
        transport: Transport,
        *,
        protocol: str = "6",
        allow_clear: bool = False,
        raw: RawLog | None = None,
        timeout: float = 2.0,
    ) -> None:
        self.transport = transport
        self.protocol_pref = protocol  # "6", "auto", ...
        self.allow_clear = allow_clear
        self.raw = raw or RawLog()
        self.timeout = timeout
        self.info = SessionInfo()
        self.stats = Stats()
        self._lock = asyncio.Lock()
        self._owner: asyncio.Task[object] | None = None
        # cached adapter state (None = unknown → always send)
        self._header: str | None = None
        self._cea: str | None = None
        self._cra: str | None = None
        self._fc: str | None = None  # flow control mode "0" (ELM auto) / "1" (custom)
        self._fc_header: str | None = None
        self._fc_data: str | None = None
        self._st: str | None = None
        self.headers_on = True
        self.header_len = 3

    @property
    def is_real(self) -> bool:
        return self.transport.is_real

    # -- low level ---------------------------------------------------------
    async def command(self, cmd: str, timeout: float | None = None) -> str:
        """Send one line, return the adapter's text up to the prompt."""
        try:
            check_command(cmd, is_real=self.transport.is_real, allow_clear=self.allow_clear)
        except BlockedCommand as e:
            self.raw.add("blocked", f"{cmd}  ← BLOCKED: {e}")
            raise
        async with self.transaction():
            return await self._command_locked(cmd, timeout)

    @contextlib.asynccontextmanager
    async def transaction(self) -> AsyncIterator[None]:
        """Hold the adapter across several commands (e.g. set addressing + request)
        so no other task can change the adapter state in between. Re-entrant
        within the same task."""
        task = asyncio.current_task()
        if task is not None and self._owner is task:
            yield
            return
        async with self._lock:
            self._owner = task
            try:
                yield
            finally:
                self._owner = None

    async def _command_locked(self, cmd: str, timeout: float | None) -> str:
        stale = self.transport.discard_input()
        if stale.strip(b"\r\n> "):
            self.raw.add("info", f"discarded stale input: {stale!r}")
        self.raw.add("tx", cmd)
        t0 = time.perf_counter()
        try:
            await self.transport.write(cmd.encode("ascii") + b"\r")
            data = await self.transport.read_until_prompt(timeout or self.timeout)
        except TransportError as e:
            self.stats.timeouts += 1
            self.raw.add("error", str(e))
            # Give a late prompt a moment to arrive so the next command starts clean.
            # Deliberately send nothing: a bare CR makes the ELM327 *repeat* the
            # previous command, which must never happen (it could be mode 04).
            if not self.transport.closed:
                with contextlib.suppress(TransportError):
                    await self.transport.read_until_prompt(0.5)
            raise
        dt = time.perf_counter() - t0
        self.stats.commands += 1
        self.stats.total_time += dt
        self.stats.last_latency = dt
        text = data.decode("ascii", "replace")
        shown = " | ".join(
            self._pretty(x.strip()) for x in text.replace("\r", "\n").split("\n") if x.strip()
        )
        self.raw.add("rx", f"{shown or '(empty)'}   [{dt * 1000:.0f} ms]")
        return text

    def _pretty(self, line: str) -> str:
        """Group a space-less hex line as 'HDR BB BB ..' for the console (same bytes)."""
        if " " in line or len(line) < 4 or any(c not in "0123456789ABCDEF" for c in line):
            return line
        hl = self.header_len if self.headers_on else 0
        head, body = line[:hl], line[hl:]
        if len(body) % 2:
            return line
        pairs = " ".join(body[i : i + 2] for i in range(0, len(body), 2))
        return f"{head} {pairs}" if head else pairs

    async def at(self, cmd: str, timeout: float | None = None) -> str:
        text = await self.command(cmd, timeout)
        return " ".join(x.strip() for x in text.replace("\r", "\n").split("\n") if x.strip())

    # -- connection --------------------------------------------------------
    async def connect(self) -> SessionInfo:
        self.raw.add("info", f"opening {self.transport.name}")
        await self.transport.open()
        self.raw.add("info", f"connected: {self.transport.describe()}")
        await self.initialize()
        return self.info

    async def initialize(self) -> None:
        try:
            reset = await self.at("ATZ", timeout=4.0)
        except TransportError:
            # Some clones answer ATZ slowly or garble it; a warm start + ATI is enough.
            self.raw.add("info", "ATZ timed out — trying ATWS")
            reset = await self.at("ATWS", timeout=4.0)
        self.info.elm_version = reset.replace("ATZ", "").replace("ATWS", "").strip() or "?"
        for c in ("ATE0", "ATL0", "ATS0", "ATH1", "ATAT1"):
            r = await self.at(c)
            if "OK" not in r:
                raise SessionError(f"{c} failed: {r!r}")
        self.headers_on = True
        try:
            self.info.device_desc = await self.at("AT@1")
        except (TransportError, BlockedCommand):
            self.info.device_desc = ""
        self.info.voltage = await self.at("ATRV")
        pref = self.protocol_pref.lower()
        sp = "ATSP0" if pref in ("auto", "0") else f"ATSP{pref.upper()}"
        await self.at(sp)
        # ATZ reset everything; these are the ELM defaults now.
        self._header = None
        self._cea = ""
        self._cra = ""
        self._fc = "0"
        self._fc_header = None
        self._fc_data = None
        self._st = None
        await self.detect_protocol()
        self.info.connected = True

    async def detect_protocol(self) -> int | None:
        """Trigger the bus search with 0100, then read the protocol number."""
        res = await self.request(b"\x01\x00", timeout=8.0)
        dpn = (await self.at("ATDPN")).upper().lstrip("A").strip()
        try:
            proto = int(dpn[:1], 16)
        except ValueError:
            proto = None
        self.info.protocol = proto
        self.info.protocol_name = PROTOCOLS.get(proto or -1, "unknown")
        if proto in (7, 9):
            self.header_len = 8
        elif proto in (6, 8):
            self.header_len = 3
        elif proto is not None and proto < 6:
            # Non-CAN: header format differs; use headers-off parsing.
            await self.at("ATH0")
            self.headers_on = False
        if res.no_data and proto in (None, 0):
            self.raw.add("error", "no ECU answered 0100 — is the ignition on?")
        return proto

    async def close(self) -> None:
        self.info.connected = False
        try:
            await self.transport.close()
        finally:
            self.raw.add("info", "closed")

    # -- addressing --------------------------------------------------------
    async def set_header(self, header: str) -> None:
        h = header.upper()
        if self._header != h:
            await self.at(f"ATSH{h}")
            self._header = h

    async def set_ext_address(self, addr: int | None) -> None:
        """BMW D-CAN uses ISO 15765 extended addressing (ATCEA hh)."""
        want = "" if addr is None else f"{addr:02X}"
        if self._cea != want:
            await self.at(f"ATCEA{want}")
            self._cea = want

    async def set_receive_filter(self, can_id: str | None) -> None:
        want = (can_id or "").upper()
        if self._cra != want:
            await self.at(f"ATCRA{want}")
            self._cra = want

    async def set_flow_control(self, header: str | None, data: str | None = None) -> None:
        """Custom ISO-TP flow control frames (needed with extended addressing).

        ``None`` restores the ELM's automatic flow control (ATFCSM0). Header,
        data and mode are cached separately so switching module only costs one
        ``ATFCSD`` round trip.
        """
        if header is None:
            if self._fc != "0":
                await self.at("ATFCSM0")
                self._fc = "0"
            return
        if self._fc_header != header:
            await self.at(f"ATFCSH{header}")
            self._fc_header = header
        if self._fc_data != data:
            await self.at(f"ATFCSD{data}")
            self._fc_data = data
        if self._fc != "1":
            await self.at("ATFCSM1")
            self._fc = "1"

    async def set_timeout_ms(self, ms: int) -> None:
        """ATST: adapter's wait for a response, in 4 ms units (max ~1 s)."""
        v = f"{max(1, min(255, ms // 4)):02X}"
        if self._st != v:
            await self.at(f"ATST{v}")
            self._st = v

    async def obd_addressing(self) -> None:
        """Back to standard functional OBD addressing (0x7DF, all responders)."""
        await self.set_ext_address(None)
        await self.set_receive_filter(None)
        await self.set_flow_control(None)
        if self.info.protocol is not None and self.info.protocol < 6:
            return  # non-CAN: keep the ELM's default functional header
        # 29-bit: ATSH sets the low 3 bytes; priority 0x18 is the ELM default (ATCP).
        await self.set_header("DB33F1" if self.header_len == 8 else "7DF")

    # -- requests ----------------------------------------------------------
    async def request(
        self,
        payload: bytes,
        *,
        expect: int | None = None,
        timeout: float | None = None,
        ext_addressing: bool = False,
    ) -> ParseResult:
        """Send a diagnostic request (hex), parse + reassemble the answer.

        ``expect``: number of ECU responses to wait for (ELM327 count digit);
        saves the adapter's trailing timeout when we know how many will answer.
        """
        cmd = payload.hex().upper()
        if expect and 0 < expect < 16:
            cmd += f"{expect:X}"
        text = await self.command(cmd, timeout)
        return parse_response(
            text,
            headers=self.headers_on,
            header_len=self.header_len,
            ext_addressing=ext_addressing,
        )
