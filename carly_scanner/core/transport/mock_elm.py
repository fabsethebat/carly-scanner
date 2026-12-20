"""Mock ELM327 v1.4 + simulated vehicle.

Emulates the adapter's *text protocol* (echo, linefeeds, spaces, headers,
SEARCHING..., ISO-TP framing, response-count digit, CAN extended addressing)
so the full stack above the transport is exercised exactly as with hardware.

All vehicle data here is invented for testing and clearly marked MOCK.
"""

from __future__ import annotations

import asyncio
import contextlib
import math
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from carly_scanner.core.transport.base import Transport

MOCK_VIN = "MOCK0VIN000E87001"  # position 10 is "0": no model year (auto → E fallback)
MOCK_VIN_E_PRE2007 = "MOCK0VIN05E870001"  # position 10 "5" → model year 2005
MOCK_VIN_F = "MOCK0VIN0DF300001"  # position 10 "D" → model year 2013
MOCK_CARS = ("e", "e-pre2007", "f")


def _bitmap(pids: set[int], base: int) -> bytes:
    v = 0
    for p in pids:
        if base < p <= base + 32:
            v |= 1 << (32 - (p - base))
    return v.to_bytes(4, "big")


def _dtc_bytes(code: str) -> bytes:
    letter = "PCBU".index(code[0])
    v = (letter << 14) | int(code[1:], 16)
    return v.to_bytes(2, "big")


@dataclass
class MockEcu:
    """An OBD-responding ECU (functional 0x7DF / physical 0x7E0+n)."""

    name: str
    rx_id: int  # id it listens on physically
    tx_id: int  # id it answers on
    pids: set[int] = field(default_factory=set)
    stored: list[str] = field(default_factory=list)
    pending: list[str] = field(default_factory=list)
    permanent: list[str] = field(default_factory=list)
    freeze_dtc: str | None = None
    vin: str | None = None
    ecu_name: str = ""
    calid: str = ""


@dataclass
class MockModule:
    """A BMW D-CAN module addressed via 0x6F1 + extended address byte."""

    addr: int
    dialect: str  # "uds" or "kwp"
    dtcs: list[tuple[int, int]] = field(default_factory=list)  # (3-byte code, status)
    ident: bytes = b""


class MockVehicle:
    """Generates responses. Time-varying live data based on a wall clock."""

    def __init__(self, *, vin: str = MOCK_VIN) -> None:
        self.t0 = time.monotonic()
        self.dme = MockEcu(
            "DME",
            0x7E0,
            0x7E8,
            pids={
                0x00,
                0x01,
                0x03,
                0x04,
                0x05,
                0x06,
                0x07,
                0x0B,
                0x0C,
                0x0D,
                0x0E,
                0x0F,
                0x10,
                0x11,
                0x13,
                0x14,
                0x15,
                0x1C,
                0x1F,
                0x20,
                0x21,
                0x2F,
                0x30,
                0x31,
                0x33,
                0x3C,
                0x40,
                0x41,
                0x42,
                0x43,
                0x44,
                0x45,
                0x46,
                0x47,
                0x49,
                0x4C,
                0x4D,
                0x4E,
            },
            stored=["P0171", "P0300"],
            pending=["P0420"],
            permanent=["P0171"],
            freeze_dtc="P0171",
            vin=vin,
            ecu_name="ECM\x00-MOCK DME",
            calid="MOCKCAL000000001",
        )
        self.egs = MockEcu(
            "EGS",
            0x7E1,
            0x7E9,
            pids={0x00, 0x01, 0x1C},
            stored=["P0715"],
            ecu_name="TCM\x00-MOCK EGS",
        )
        self.ecus = [self.dme, self.egs]
        self.modules = {
            0x12: MockModule(0x12, "kwp", [(0x2A8F00, 0x24), (0x2ED800, 0x20)], b"MOCK-DME"),
            0x18: MockModule(0x18, "kwp", [], b"MOCK-EGS"),
            0x29: MockModule(0x29, "uds", [(0x5E2000, 0x08)], b"MOCK-DSC"),
            0x40: MockModule(0x40, "kwp", [(0xA0B100, 0x2C)], b"MOCK-CAS"),
            0x60: MockModule(0x60, "uds", [(0x930000, 0x09), (0x931100, 0x01)], b"MOCK-KOMBI"),
        }

    @classmethod
    def preset(cls, car: str = "e") -> MockVehicle:
        """``e``: E87 with D-CAN (default) · ``e-pre2007``: E-series built before
        03/2007 (engine OBD-II only, no D-CAN modules) · ``f``: F-series-like car
        (UDS-only modules, some at addresses the E car doesn't use)."""
        if car == "e":
            return cls()
        if car == "e-pre2007":
            v = cls(vin=MOCK_VIN_E_PRE2007)
            v.modules = {}  # modules are on K-line: nothing answers on D-CAN
            return v
        if car == "f":
            v = cls(vin=MOCK_VIN_F)
            v.modules = {
                0x10: MockModule(0x10, "uds", [], b"MOCK-ZGW"),
                0x12: MockModule(0x12, "uds", [(0x1B2F00, 0x2F)], b"MOCK-DME-F"),
                0x29: MockModule(0x29, "uds", [], b"MOCK-DSC-F"),
                0x30: MockModule(0x30, "uds", [(0x482A10, 0x08)], b"MOCK-EPS"),
                0x40: MockModule(0x40, "uds", [(0x80241A, 0x09)], b"MOCK-FEM"),
                0x60: MockModule(0x60, "uds", [], b"MOCK-KOMBI-F"),
                0x63: MockModule(0x63, "uds", [(0xB7F3A2, 0x08), (0xB7F3A3, 0x01)], b"MOCK-HU"),
            }
            return v
        raise ValueError(f"unknown mock car {car!r}; expected one of {MOCK_CARS}")

    # -- live data ------------------------------------------------------
    def _t(self) -> float:
        return time.monotonic() - self.t0

    def pid_data(self, pid: int, ecu: MockEcu) -> bytes | None:
        if pid not in ecu.pids:
            return None
        t = self._t()
        if pid in (0x00, 0x20, 0x40, 0x60):
            return _bitmap(ecu.pids, pid)
        rpm = 800 + 2400 * (0.5 + 0.5 * math.sin(t / 2.5))
        speed = max(0.0, 60 + 50 * math.sin(t / 7.0))
        load = 20 + 60 * (rpm - 800) / 2400
        if pid == 0x01:
            n = len(ecu.stored)
            # MIL on if any stored; spark ignition; misfire/fuel/comp supported,
            # catalyst+evap+O2+O2 heater supported; catalyst + evap incomplete.
            return bytes([(0x80 if n else 0) | n, 0x07, 0x65, 0x05])
        if pid == 0x03:
            return bytes([0x02, 0x00])
        if pid == 0x04:
            return bytes([round(load * 255 / 100)])
        if pid == 0x05:
            return bytes([min(255, int(40 + min(90.0, 20 + t * 2)))])
        if pid in (0x06, 0x07):
            trim = 3.1 if pid == 0x06 else 7.8
            return bytes([round(trim * 128 / 100 + 128)])
        if pid == 0x0B:
            return bytes([round(30 + load)])
        if pid == 0x0C:
            v = round(rpm * 4)
            return v.to_bytes(2, "big")
        if pid == 0x0D:
            return bytes([round(speed)])
        if pid == 0x0E:
            return bytes([((12 + 64) * 2)])
        if pid == 0x0F:
            return bytes([40 + 18])
        if pid == 0x10:
            return round(rpm / 100 * 100).to_bytes(2, "big")
        if pid == 0x11:
            return bytes([round((10 + load * 0.6) * 255 / 100)])
        if pid == 0x13:
            return bytes([0x33])
        if pid in (0x14, 0x15):
            volts = 0.45 + 0.4 * math.sin(t * 5)
            return bytes([round(volts * 200), 0x80])
        if pid == 0x1C:
            return bytes([6])  # EOBD
        if pid == 0x1F:
            return round(t).to_bytes(2, "big")
        if pid == 0x21:
            return (12).to_bytes(2, "big")
        if pid == 0x2F:
            return bytes([round(42 * 255 / 100)])
        if pid == 0x30:
            return bytes([7])
        if pid == 0x31:
            return (345).to_bytes(2, "big")
        if pid == 0x33:
            return bytes([101])
        if pid == 0x3C:
            return ((620 + 40) * 10).to_bytes(2, "big")
        if pid == 0x41:
            return bytes([0x00, 0x07, 0x65, 0x65])
        if pid == 0x42:
            return round((13.9 + 0.2 * math.sin(t)) * 1000).to_bytes(2, "big")
        if pid == 0x43:
            return round(load * 255 / 100).to_bytes(2, "big")
        if pid == 0x44:
            return (32768).to_bytes(2, "big")
        if pid == 0x45:
            return bytes([round(load * 0.5 * 255 / 100)])
        if pid == 0x46:
            return bytes([40 + 7])
        if pid in (0x47, 0x49, 0x4C):
            return bytes([round(load * 0.7 * 255 / 100)])
        if pid == 0x4D:
            return (95).to_bytes(2, "big")
        if pid == 0x4E:
            return (4321).to_bytes(2, "big")
        return None

    # -- OBD request handling ------------------------------------------
    def obd(self, ecu: MockEcu, req: bytes) -> bytes | None:
        sid = req[0]
        if sid == 0x01:
            out = bytearray([0x41])
            for pid in req[1:7]:
                d = self.pid_data(pid, ecu)
                if d is not None:
                    out.append(pid)
                    out.extend(d)
            return bytes(out) if len(out) > 1 else None
        if sid == 0x02:
            if len(req) < 3 or req[2] != 0 or not ecu.freeze_dtc:
                return None
            pid = req[1]
            if pid == 0x02:
                return bytes([0x42, 0x02, 0x00]) + _dtc_bytes(ecu.freeze_dtc)
            if pid == 0x00:
                ff = {0x02, 0x04, 0x05, 0x06, 0x07, 0x0C, 0x0D, 0x11}
                return bytes([0x42, 0x00, 0x00]) + _bitmap(ff, 0)
            if pid in (0x04, 0x05, 0x06, 0x07, 0x0C, 0x0D, 0x11):
                d = self.pid_data(pid, ecu)
                return bytes([0x42, pid, 0x00]) + (d or b"")
            return None
        if sid in (0x03, 0x07, 0x0A):
            codes = {0x03: ecu.stored, 0x07: ecu.pending, 0x0A: ecu.permanent}[sid]
            if sid != 0x03 and not codes and ecu is not self.dme:
                return None
            body = b"".join(_dtc_bytes(c) for c in codes)
            return bytes([sid + 0x40, len(codes)]) + body
        if sid == 0x04:
            ecu.stored.clear()
            ecu.pending.clear()
            ecu.freeze_dtc = None
            return b"\x44"
        if sid == 0x09:
            if len(req) < 2:
                return None
            info = req[1]
            if info == 0x00:
                sup = {0x02, 0x04, 0x0A} if ecu.vin else {0x0A}
                return bytes([0x49, 0x00]) + _bitmap(sup, 0)
            if info == 0x02 and ecu.vin:
                return bytes([0x49, 0x02, 0x01]) + ecu.vin.encode()
            if info == 0x04 and ecu.calid:
                return bytes([0x49, 0x04, 0x01]) + ecu.calid.encode().ljust(16, b"\x00")
            if info == 0x0A and ecu.ecu_name:
                return bytes([0x49, 0x0A, 0x01]) + ecu.ecu_name.encode().ljust(20, b"\x00")
            return None
        return None

    def bmw(self, mod: MockModule, req: bytes) -> bytes:
        sid = req[0]
        if sid == 0x3E:
            return b"\x7e" + req[1:2]
        if sid == 0x10 and len(req) >= 2:
            if mod.dialect == "uds":
                return bytes([0x50, req[1], 0x00, 0x32, 0x01, 0xF4])
            return bytes([0x50, req[1]])
        if mod.dialect == "uds":
            if sid == 0x19 and len(req) >= 3 and req[1] == 0x02:
                mask = req[2]
                body = b"".join(c.to_bytes(3, "big") + bytes([s]) for c, s in mod.dtcs if s & mask)
                return bytes([0x59, 0x02, 0xFF]) + body
            if sid == 0x22 and len(req) >= 3:
                did = (req[1] << 8) | req[2]
                if did == 0xF190:
                    return bytes([0x62, 0xF1, 0x90]) + MOCK_VIN.encode()
                return bytes([0x7F, 0x22, 0x31])
        else:
            if sid == 0x18:
                body = b"".join((c >> 8).to_bytes(2, "big") + bytes([s]) for c, s in mod.dtcs)
                return bytes([0x58, len(mod.dtcs)]) + body
            if sid == 0x1A and len(req) >= 2:
                return bytes([0x5A, req[1]]) + mod.ident
        return bytes([0x7F, sid, 0x11])


@dataclass
class _ElmState:
    echo: bool = True
    linefeeds: bool = True
    spaces: bool = True
    headers: bool = False
    protocol: int = 0  # 0 = auto, not yet detected
    detected: bool = False
    header: int = 0x7DF
    cea: int | None = None


class MockElm(Transport):
    """In-process ELM327 v1.4 emulator."""

    is_real = False
    name = "mock"

    def __init__(
        self,
        *,
        latency: float = 0.0,
        tail_wait: float = 0.0,
        chunk: int = 20,
        vehicle: MockVehicle | None = None,
        count_mode: str = "messages",
    ) -> None:
        super().__init__()
        self.latency = latency  # per-request bus round trip
        self.tail_wait = tail_wait  # ELM waiting for more ECUs when no count digit given
        self.chunk = chunk  # emulate BLE notification size
        # How the response-count digit is interpreted: whole ISO-TP "messages",
        # or raw CAN "frames" (would truncate multi-frame answers).
        self.count_mode = count_mode
        self.vehicle = vehicle or MockVehicle()
        self.state = _ElmState()
        self.inbox = bytearray()
        self.sent: list[str] = []  # every command line received (for tests)
        self.on_request: Callable[[str], None] | None = None
        self._task: asyncio.Task[None] | None = None
        self._queue: asyncio.Queue[str] = asyncio.Queue()

    async def open(self) -> None:
        self._closed = False
        self._task = asyncio.create_task(self._worker())

    async def close(self) -> None:
        self._closed = True
        if self._task:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None

    async def _write(self, data: bytes) -> None:
        self.inbox.extend(data)
        while True:
            i = self.inbox.find(b"\r")
            if i < 0:
                break
            line = self.inbox[:i].decode("ascii", "replace")
            del self.inbox[: i + 1]
            self._queue.put_nowait(line)

    async def _worker(self) -> None:
        while True:
            line = await self._queue.get()
            self.sent.append(line)
            if self.on_request:
                self.on_request(line)
            text, delay = self._handle(line)
            if delay:
                await asyncio.sleep(delay)
            out = text.encode()
            for i in range(0, len(out), self.chunk):
                self._feed(out[i : i + self.chunk])
                await asyncio.sleep(0)

    # -- protocol emulation --------------------------------------------
    def _nl(self) -> str:
        return "\r\n" if self.state.linefeeds else "\r"

    def _wrap(self, line: str, body_lines: list[str]) -> str:
        nl = self._nl()
        echo = line + nl if self.state.echo else ""
        return echo + nl.join(body_lines) + nl + nl + ">"

    def _handle(self, line: str) -> tuple[str, float]:
        cmd = line.replace(" ", "").upper()
        if not cmd:
            return self._wrap(line, ["?"]), 0.0
        if cmd.startswith("AT"):
            return self._wrap(line, self._at(cmd[2:])), 0.0
        try:
            if len(cmd) % 2:
                count = int(cmd[-1], 16)
                req = bytes.fromhex(cmd[:-1])
            else:
                count = 0
                req = bytes.fromhex(cmd)
        except ValueError:
            return self._wrap(line, ["?"]), 0.0
        lines = self._request(req, count)
        delay = self.latency + (0.0 if count else self.tail_wait)
        return self._wrap(line, lines), delay

    def _at(self, c: str) -> list[str]:
        s = self.state
        if c == "Z":
            self.state = _ElmState()
            return ["", "ELM327 v1.4"]
        if c == "WS":
            self.state = _ElmState()
            return ["ELM327 v1.4"]
        if c == "I":
            return ["ELM327 v1.4"]
        if c == "@1":
            return ["MOCK Carly Universal (simulated)"]
        if c == "RV":
            return ["12.6V"]
        if c == "DP":
            if s.protocol == 0 and not s.detected:
                return ["AUTO"]
            return [("AUTO, " if s.protocol == 0 else "") + "ISO 15765-4 (CAN 11/500)"]
        if c == "DPN":
            if s.protocol == 0:
                return ["A6" if s.detected else "A0"]
            return [f"{s.protocol:X}"]
        simple = {
            "E0": ("echo", False),
            "E1": ("echo", True),
            "L0": ("linefeeds", False),
            "L1": ("linefeeds", True),
            "S0": ("spaces", False),
            "S1": ("spaces", True),
            "H0": ("headers", False),
            "H1": ("headers", True),
        }
        if c in simple:
            attr, val = simple[c]
            setattr(s, attr, val)
            return ["OK"]
        if c.startswith("SP"):
            p = c[2:].lstrip("A")
            try:
                s.protocol = int(p, 16)
            except ValueError:
                return ["?"]
            s.detected = s.protocol != 0
            return ["OK"]
        if c.startswith("SH"):
            try:
                s.header = int(c[2:], 16)
            except ValueError:
                return ["?"]
            return ["OK"]
        if c == "CEA":
            s.cea = None
            return ["OK"]
        if c.startswith("CEA"):
            s.cea = int(c[3:], 16)
            return ["OK"]
        if c == "D":
            self.state = _ElmState(echo=s.echo)
            return ["OK"]
        if c[:2] in ("AT", "ST", "CR", "FC", "CA", "CF", "PC", "M0", "AR", "R0", "R1", "AL", "NL"):
            return ["OK"]
        return ["?"]

    def _request(self, req: bytes, count: int) -> list[str]:
        s = self.state
        prefix: list[str] = []
        if s.protocol == 0 and not s.detected:
            prefix = ["SEARCHING..."]
            s.detected = True
        if s.protocol not in (0, 6):
            return ["UNABLE TO CONNECT"]
        replies: list[tuple[int, bytes, int | None]] = []
        v = self.vehicle
        if s.cea is not None:
            if s.header == 0x6F1 and s.cea in v.modules:
                replies.append((0x600 + s.cea, v.bmw(v.modules[s.cea], req), 0xF1))
        elif s.header == 0x7DF:
            for ecu in v.ecus:
                r = v.obd(ecu, req)
                if r is not None:
                    replies.append((ecu.tx_id, r, None))
        else:
            for ecu in v.ecus:
                if ecu.rx_id == s.header:
                    r = v.obd(ecu, req)
                    if r is not None:
                        replies.append((ecu.tx_id, r, None))
        if count and self.count_mode == "messages":
            replies = replies[:count]
        if not replies:
            return [*prefix, "NO DATA"]
        out = list(prefix)
        frames: list[str] = []
        for can_id, payload, ext in replies:
            frames.extend(self._frames(can_id, payload, ext))
        if count and self.count_mode == "frames":
            frames = frames[:count]
        return out + frames

    def _fmt(self, bs: bytes) -> str:
        return (" " if self.state.spaces else "").join(f"{b:02X}" for b in bs)

    def _frames(self, can_id: int, payload: bytes, ext: int | None) -> list[str]:
        s = self.state
        pre = bytes([ext]) if ext is not None else b""
        room = 7 - len(pre)
        sep = " " if s.spaces else ""
        if not s.headers:
            # headers off: ELM strips PCI and prints the classic format
            if len(payload) <= room:
                return [self._fmt(pre + payload)]
            lines = [f"{len(payload):03X}"]
            first = room - 1
            chunks = [payload[:first]] + [
                payload[i : i + room] for i in range(first, len(payload), room)
            ]
            for i, ch in enumerate(chunks):
                lines.append(f"{i & 0xF:X}:{sep}{self._fmt(ch)}")
            return lines
        hdr = f"{can_id:03X}"
        frames: list[bytes] = []
        if len(payload) <= room:
            f = pre + bytes([len(payload)]) + payload
            frames.append(f.ljust(8, b"\x55"))
        else:
            first = room - 1
            frames.append(
                pre + bytes([0x10 | (len(payload) >> 8), len(payload) & 0xFF]) + payload[:first]
            )
            seq = 1
            for i in range(first, len(payload), room):
                f = pre + bytes([0x20 | (seq & 0xF)]) + payload[i : i + room]
                frames.append(f.ljust(8, b"\x55"))
                seq += 1
        return [hdr + sep + self._fmt(f) for f in frames]
