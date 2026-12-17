"""Generic OBD-II (SAE J1979 / ISO 15031-5) services 0x01–0x0A.

Decoding formulas follow SAE J1979. PIDs without a known formula are shown
as raw bytes — nothing is guessed.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from carly_scanner.core.isotp import EcuMessage
from carly_scanner.core.session import Session

# ---------------------------------------------------------------------------
# PID table
# ---------------------------------------------------------------------------

Decoder = Callable[[bytes], "float | str | dict[str, object]"]


@dataclass(frozen=True)
class Pid:
    pid: int
    name: str
    size: int  # data bytes
    unit: str = ""
    decode: Decoder | None = None
    lo: float | None = None  # gauge range (for UI)
    hi: float | None = None
    live: bool = True  # sensible to poll continuously


def _u16(d: bytes) -> int:
    return (d[0] << 8) | d[1]


def _s16(d: bytes) -> int:
    v = _u16(d)
    return v - 0x10000 if v & 0x8000 else v


def _pct(d: bytes) -> float:
    return d[0] * 100 / 255


def _temp(d: bytes) -> float:
    return d[0] - 40


def _trim(d: bytes) -> float:
    return (d[0] - 128) * 100 / 128


FUEL_SYSTEM_STATUS = {
    0: "—",
    1: "Open loop (insufficient temp)",
    2: "Closed loop",
    4: "Open loop (load/decel)",
    8: "Open loop (system failure)",
    16: "Closed loop (feedback fault)",
}

OBD_STANDARDS = {
    1: "OBD-II (CARB)",
    2: "OBD (EPA)",
    3: "OBD + OBD-II",
    4: "OBD-I",
    5: "Not OBD compliant",
    6: "EOBD (Europe)",
    7: "EOBD + OBD-II",
    8: "EOBD + OBD",
    9: "EOBD + OBD + OBD-II",
    10: "JOBD (Japan)",
    11: "JOBD + OBD-II",
    12: "JOBD + EOBD",
    13: "JOBD + EOBD + OBD-II",
}

FUEL_TYPES = {
    0: "Not available",
    1: "Gasoline",
    2: "Methanol",
    3: "Ethanol",
    4: "Diesel",
    5: "LPG",
    6: "CNG",
    7: "Propane",
    8: "Electric",
}


def _fuel_status(d: bytes) -> str:
    a = FUEL_SYSTEM_STATUS.get(d[0], f"0x{d[0]:02X}")
    if d[1]:
        return f"{a} / B2: {FUEL_SYSTEM_STATUS.get(d[1], f'0x{d[1]:02X}')}"
    return a


def _o2_volt(d: bytes) -> dict[str, object]:
    out: dict[str, object] = {"V": round(d[0] / 200, 3)}
    if d[1] != 0xFF:
        out["trim %"] = round((d[1] - 128) * 100 / 128, 1)
    return out


def _o2_lambda_v(d: bytes) -> dict[str, object]:
    return {"λ": round(_u16(d[0:2]) * 2 / 65536, 3), "V": round(_u16(d[2:4]) * 8 / 65536, 3)}


def _o2_lambda_ma(d: bytes) -> dict[str, object]:
    return {"λ": round(_u16(d[0:2]) * 2 / 65536, 3), "mA": round(_u16(d[2:4]) / 256 - 128, 2)}


def _bitmap_str(d: bytes) -> str:
    return d.hex(" ").upper()


_PIDS: list[Pid] = [
    Pid(0x00, "PIDs supported 01-20", 4, decode=_bitmap_str, live=False),
    Pid(0x01, "Monitor status since DTCs cleared", 4, decode=_bitmap_str, live=False),
    Pid(0x02, "DTC that caused freeze frame", 2, live=False),
    Pid(0x03, "Fuel system status", 2, decode=_fuel_status),
    Pid(0x04, "Calculated engine load", 1, "%", _pct, 0, 100),
    Pid(0x05, "Coolant temperature", 1, "°C", _temp, -40, 130),
    Pid(0x06, "Short term fuel trim B1", 1, "%", _trim, -25, 25),
    Pid(0x07, "Long term fuel trim B1", 1, "%", _trim, -25, 25),
    Pid(0x08, "Short term fuel trim B2", 1, "%", _trim, -25, 25),
    Pid(0x09, "Long term fuel trim B2", 1, "%", _trim, -25, 25),
    Pid(0x0A, "Fuel pressure (gauge)", 1, "kPa", lambda d: d[0] * 3, 0, 765),
    Pid(0x0B, "Intake manifold pressure", 1, "kPa", lambda d: d[0], 0, 255),
    Pid(0x0C, "Engine speed", 2, "rpm", lambda d: _u16(d) / 4, 0, 7000),
    Pid(0x0D, "Vehicle speed", 1, "km/h", lambda d: d[0], 0, 250),
    Pid(0x0E, "Timing advance", 1, "°", lambda d: d[0] / 2 - 64, -64, 64),
    Pid(0x0F, "Intake air temperature", 1, "°C", _temp, -40, 100),
    Pid(0x10, "MAF air flow", 2, "g/s", lambda d: _u16(d) / 100, 0, 300),
    Pid(0x11, "Throttle position", 1, "%", _pct, 0, 100),
    Pid(0x12, "Commanded secondary air status", 1, decode=_bitmap_str, live=False),
    Pid(0x13, "O2 sensors present (2 banks)", 1, decode=_bitmap_str, live=False),
    *[Pid(0x14 + i, f"O2 sensor B{1 + i // 4}S{1 + i % 4}", 2, "", _o2_volt) for i in range(8)],
    Pid(
        0x1C,
        "OBD standard",
        1,
        decode=lambda d: OBD_STANDARDS.get(d[0], f"0x{d[0]:02X}"),
        live=False,
    ),
    Pid(0x1D, "O2 sensors present (4 banks)", 1, decode=_bitmap_str, live=False),
    Pid(
        0x1E, "Auxiliary input status", 1, decode=lambda d: "PTO active" if d[0] & 1 else "PTO off"
    ),
    Pid(0x1F, "Run time since engine start", 2, "s", _u16, 0, 65535),
    Pid(0x20, "PIDs supported 21-40", 4, decode=_bitmap_str, live=False),
    Pid(0x21, "Distance with MIL on", 2, "km", _u16, live=False),
    Pid(0x22, "Fuel rail pressure (rel. vacuum)", 2, "kPa", lambda d: round(_u16(d) * 0.079, 2)),
    Pid(0x23, "Fuel rail gauge pressure", 2, "kPa", lambda d: _u16(d) * 10),
    *[Pid(0x24 + i, f"O2 sensor {i + 1} λ/voltage", 4, "", _o2_lambda_v) for i in range(8)],
    Pid(0x2C, "Commanded EGR", 1, "%", _pct, 0, 100),
    Pid(0x2D, "EGR error", 1, "%", _trim, -100, 100),
    Pid(0x2E, "Commanded evaporative purge", 1, "%", _pct, 0, 100),
    Pid(0x2F, "Fuel tank level", 1, "%", _pct, 0, 100),
    Pid(0x30, "Warm-ups since codes cleared", 1, "", lambda d: d[0], live=False),
    Pid(0x31, "Distance since codes cleared", 2, "km", _u16, live=False),
    Pid(0x32, "Evap system vapor pressure", 2, "Pa", lambda d: _s16(d) / 4),
    Pid(0x33, "Barometric pressure", 1, "kPa", lambda d: d[0], 0, 255),
    *[Pid(0x34 + i, f"O2 sensor {i + 1} λ/current", 4, "", _o2_lambda_ma) for i in range(8)],
    Pid(0x3C, "Catalyst temp B1S1", 2, "°C", lambda d: _u16(d) / 10 - 40, -40, 1000),
    Pid(0x3D, "Catalyst temp B2S1", 2, "°C", lambda d: _u16(d) / 10 - 40, -40, 1000),
    Pid(0x3E, "Catalyst temp B1S2", 2, "°C", lambda d: _u16(d) / 10 - 40, -40, 1000),
    Pid(0x3F, "Catalyst temp B2S2", 2, "°C", lambda d: _u16(d) / 10 - 40, -40, 1000),
    Pid(0x40, "PIDs supported 41-60", 4, decode=_bitmap_str, live=False),
    Pid(0x41, "Monitor status this drive cycle", 4, decode=_bitmap_str, live=False),
    Pid(0x42, "Control module voltage", 2, "V", lambda d: _u16(d) / 1000, 0, 16),
    Pid(0x43, "Absolute load", 2, "%", lambda d: round(_u16(d) * 100 / 255, 1), 0, 400),
    Pid(0x44, "Commanded equivalence ratio", 2, "λ", lambda d: round(_u16(d) * 2 / 65536, 3), 0, 2),
    Pid(0x45, "Relative throttle position", 1, "%", _pct, 0, 100),
    Pid(0x46, "Ambient air temperature", 1, "°C", _temp, -40, 60),
    Pid(0x47, "Absolute throttle position B", 1, "%", _pct, 0, 100),
    Pid(0x48, "Absolute throttle position C", 1, "%", _pct, 0, 100),
    Pid(0x49, "Accelerator pedal position D", 1, "%", _pct, 0, 100),
    Pid(0x4A, "Accelerator pedal position E", 1, "%", _pct, 0, 100),
    Pid(0x4B, "Accelerator pedal position F", 1, "%", _pct, 0, 100),
    Pid(0x4C, "Commanded throttle actuator", 1, "%", _pct, 0, 100),
    Pid(0x4D, "Time run with MIL on", 2, "min", _u16, live=False),
    Pid(0x4E, "Time since codes cleared", 2, "min", _u16, live=False),
    Pid(0x51, "Fuel type", 1, decode=lambda d: FUEL_TYPES.get(d[0], f"0x{d[0]:02X}"), live=False),
    Pid(0x52, "Ethanol fuel", 1, "%", _pct, 0, 100),
    Pid(0x53, "Absolute evap vapor pressure", 2, "kPa", lambda d: _u16(d) / 200),
    Pid(0x59, "Fuel rail absolute pressure", 2, "kPa", lambda d: _u16(d) * 10),
    Pid(0x5A, "Relative accelerator pedal", 1, "%", _pct, 0, 100),
    Pid(0x5B, "Hybrid battery remaining", 1, "%", _pct, 0, 100),
    Pid(0x5C, "Engine oil temperature", 1, "°C", _temp, -40, 160),
    Pid(0x5D, "Fuel injection timing", 2, "°", lambda d: round(_u16(d) / 128 - 210, 2)),
    Pid(0x5E, "Engine fuel rate", 2, "L/h", lambda d: _u16(d) / 20, 0, 50),
    Pid(0x60, "PIDs supported 61-80", 4, decode=_bitmap_str, live=False),
    Pid(0x61, "Driver demand torque", 1, "%", lambda d: d[0] - 125, -125, 130),
    Pid(0x62, "Actual engine torque", 1, "%", lambda d: d[0] - 125, -125, 130),
    Pid(0x63, "Engine reference torque", 2, "Nm", _u16, live=False),
    Pid(0x80, "PIDs supported 81-A0", 4, decode=_bitmap_str, live=False),
    Pid(0xA0, "PIDs supported A1-C0", 4, decode=_bitmap_str, live=False),
    Pid(0xC0, "PIDs supported C1-E0", 4, decode=_bitmap_str, live=False),
]
PIDS: dict[int, Pid] = {p.pid: p for p in _PIDS}
SUPPORT_PIDS = (0x00, 0x20, 0x40, 0x60, 0x80, 0xA0, 0xC0)


def _response_len(pids: list[int]) -> int:
    """Bytes in a mode-01 answer to these PIDs (service byte + pid + data each)."""
    return 1 + sum(1 + PIDS[p].size for p in pids if p in PIDS)


# ---------------------------------------------------------------------------
# Value objects
# ---------------------------------------------------------------------------


@dataclass
class PidValue:
    pid: int
    name: str
    value: float | str | dict[str, object] | None
    unit: str
    raw: bytes
    ecu: int | None = None

    def display(self) -> str:
        v = self.value
        if v is None:
            return f"raw {self.raw.hex(' ').upper()}"
        if isinstance(v, dict):
            return "  ".join(f"{val} {k}" for k, val in v.items())
        if isinstance(v, float):
            s = f"{v:.1f}" if abs(v) < 1000 else f"{v:.0f}"
            return f"{s} {self.unit}".strip()
        return f"{v} {self.unit}".strip()


def decode_pid(pid: int, data: bytes, ecu: int | None = None) -> PidValue:
    p = PIDS.get(pid)
    if p is None or p.decode is None:
        name = p.name if p else f"PID 0x{pid:02X} (no formula — raw)"
        return PidValue(pid, name, None, "", data, ecu)
    try:
        v = p.decode(data)
    except (IndexError, ValueError):
        return PidValue(pid, p.name, None, p.unit, data, ecu)
    if isinstance(v, int):
        v = float(v)
    return PidValue(pid, p.name, v, p.unit, data, ecu)


def decode_dtc(b: bytes) -> str:
    v = (b[0] << 8) | b[1]
    return "PCBU"[v >> 14] + f"{(v >> 12) & 3}{(v >> 8) & 0xF:X}{(v >> 4) & 0xF:X}{v & 0xF:X}"


def parse_dtc_payload(data: bytes, *, can: bool = True) -> list[str]:
    """Body after the service byte (0x43/0x47/0x4A)."""
    body = data[1:]
    if can and len(body) % 2 == 1:
        body = body[1 : 1 + 2 * body[0]]  # CAN: leading count byte
    out = []
    for i in range(0, len(body) - 1, 2):
        pair = body[i : i + 2]
        if pair != b"\x00\x00":
            out.append(decode_dtc(pair))
    return out


# ---------------------------------------------------------------------------
# Readiness
# ---------------------------------------------------------------------------

SPARK_MONITORS = [
    "Catalyst",
    "Heated catalyst",
    "Evaporative system",
    "Secondary air system",
    "A/C refrigerant",
    "Oxygen sensor",
    "Oxygen sensor heater",
    "EGR system",
]
DIESEL_MONITORS = [
    "NMHC catalyst",
    "NOx/SCR monitor",
    "(reserved)",
    "Boost pressure",
    "(reserved)",
    "Exhaust gas sensor",
    "PM filter",
    "EGR/VVT system",
]
CONTINUOUS_MONITORS = ["Misfire", "Fuel system", "Components"]


@dataclass
class MonitorState:
    name: str
    supported: bool
    complete: bool

    @property
    def text(self) -> str:
        if not self.supported:
            return "n/a"
        return "complete" if self.complete else "INCOMPLETE"


@dataclass
class Readiness:
    mil_on: bool
    dtc_count: int
    diesel: bool
    monitors: list[MonitorState]
    raw: bytes

    @property
    def ready(self) -> bool:
        return all(m.complete for m in self.monitors if m.supported)


def decode_readiness(d: bytes) -> Readiness:
    a, b, c, dd = d[0], d[1], d[2], d[3]
    diesel = bool(b & 0x08)
    mons = [
        MonitorState(name, bool(b & (1 << i)), not (b & (1 << (i + 4))))
        for i, name in enumerate(CONTINUOUS_MONITORS)
    ]
    names = DIESEL_MONITORS if diesel else SPARK_MONITORS
    for i, name in enumerate(names):
        if name == "(reserved)":
            continue
        mons.append(MonitorState(name, bool(c & (1 << i)), not (dd & (1 << i))))
    return Readiness(bool(a & 0x80), a & 0x7F, diesel, mons, bytes(d))


# ---------------------------------------------------------------------------
# Client
# ---------------------------------------------------------------------------


@dataclass
class DtcEntry:
    code: str
    status: str  # stored | pending | permanent
    ecu: int | None


@dataclass
class FreezeFrame:
    dtc: str | None
    values: list[PidValue] = field(default_factory=list)
    ecu: int | None = None


@dataclass
class VehicleInfo:
    vin: str | None = None
    calibration_ids: list[str] = field(default_factory=list)
    ecu_names: dict[int, str] = field(default_factory=dict)


def _ascii(b: bytes) -> str:
    return b.replace(b"\x00", b"").decode("ascii", "replace").strip()


class Obd2:
    """High-level OBD-II client on top of a :class:`Session`."""

    MAX_PIDS_PER_REQUEST = 6  # SAE J1979 limit for CAN

    def __init__(self, session: Session) -> None:
        self.s = session
        self.supported: dict[int, set[int]] = {}  # ecu can_id -> supported mode-01 PIDs
        self.ecus: list[int] = []
        # Whether the ELM's response-count digit is safe for *multi-frame* answers.
        # None = not calibrated → only used when the answer fits one CAN frame.
        self.count_multiframe_ok: bool | None = None

    @property
    def is_can(self) -> bool:
        return self.s.info.protocol is None or self.s.info.protocol >= 6

    def all_supported(self) -> set[int]:
        out: set[int] = set()
        for v in self.supported.values():
            out |= v
        return out

    async def _req(self, payload: bytes, expect: int | None = None) -> list[EcuMessage]:
        async with self.s.transaction():
            await self.s.obd_addressing()
            res = await self.s.request(payload, expect=expect)
        want = payload[0] + 0x40
        return [m for m in res.messages if m.data and m.data[0] == want and m.complete]

    # -- mode 01 ---------------------------------------------------------
    async def discover_pids(self) -> dict[int, set[int]]:
        """Walk 0100/0120/0140/... once and cache the result per ECU."""
        self.supported = {}
        base = 0x00
        while base <= 0xC0:
            msgs = await self._req(bytes([0x01, base]))
            more = False
            for m in msgs:
                if len(m.data) < 6 or m.data[1] != base:
                    continue
                key = m.can_id if m.can_id is not None else 0
                bits = int.from_bytes(m.data[2:6], "big")
                sup = self.supported.setdefault(key, set())
                for i in range(32):
                    if bits & (1 << (31 - i)):
                        sup.add(base + 1 + i)
                if bits & 1:
                    more = True
            if not more:
                break
            base += 0x20
        self.ecus = sorted(self.supported)
        return self.supported

    def _expected_responders(self, pids: list[int]) -> int | None:
        if not self.supported:
            return None
        n = sum(1 for sup in self.supported.values() if any(p in sup for p in pids))
        if not n:
            return None
        if self.count_multiframe_ok is not True and _response_len(pids) > 7:
            return None  # not proven safe: the ELM might count frames, not messages
        return n

    async def calibrate_count_digit(self) -> bool | None:
        """Find out (read-only) whether the ELM's count digit counts whole ISO-TP
        messages. Sends one multi-frame mode-01 request answered by a single ECU
        with count '1' and checks the answer arrived complete."""
        if not self.supported:
            return None
        counts: dict[int, int] = {}
        for sup in self.supported.values():
            for p in sup:
                counts[p] = counts.get(p, 0) + 1
        single = sorted(
            p
            for p, c in counts.items()
            if c == 1 and p in PIDS and p not in SUPPORT_PIDS and PIDS[p].live
        )
        pids = single[: self.MAX_PIDS_PER_REQUEST]
        if _response_len(pids) <= 7:
            return None  # can't build a multi-frame test; stay conservative
        async with self.s.transaction():
            await self.s.obd_addressing()
            res = await self.s.request(bytes([0x01, *pids]), expect=1)
        msgs = [m for m in res.messages if m.data[:1] == b"\x41"]
        ok = len(msgs) == 1 and msgs[0].complete and not res.errors
        self.count_multiframe_ok = ok
        self.s.raw.add(
            "info",
            "count digit OK for multi-frame answers"
            if ok
            else "count digit cuts multi-frame answers → only used for single-frame answers",
        )
        return ok

    async def read_pids(self, pids: list[int]) -> list[PidValue]:
        """Read PIDs, batching up to 6 per request (sizes must be known)."""
        known = [p for p in pids if p in PIDS]
        unknown = [p for p in pids if p not in PIDS]
        out: list[PidValue] = []
        for i in range(0, len(known), self.MAX_PIDS_PER_REQUEST):
            batch = known[i : i + self.MAX_PIDS_PER_REQUEST]
            out.extend(await self._read_batch(batch))
        for p in unknown:  # size unknown → one per request, raw display
            for m in await self._req(bytes([0x01, p]), self._expected_responders([p])):
                if len(m.data) >= 2 and m.data[1] == p:
                    out.append(decode_pid(p, m.data[2:], m.can_id))
        return out

    async def _read_batch(self, batch: list[int]) -> list[PidValue]:
        msgs = await self._req(bytes([0x01, *batch]), self._expected_responders(batch))
        out = []
        for m in msgs:
            d = m.data
            i = 1
            while i < len(d):
                pid = d[i]
                p = PIDS.get(pid)
                if p is None or pid not in batch or i + 1 + p.size > len(d):
                    break  # can't safely continue parsing; remaining bytes ambiguous
                out.append(decode_pid(pid, d[i + 1 : i + 1 + p.size], m.can_id))
                i += 1 + p.size
        return out

    async def readiness(self) -> dict[int, Readiness]:
        out = {}
        for m in await self._req(b"\x01\x01", self._expected_responders([0x01])):
            if len(m.data) >= 6 and m.data[1] == 0x01:
                out[m.can_id if m.can_id is not None else 0] = decode_readiness(m.data[2:6])
        return out

    # -- DTCs ------------------------------------------------------------
    async def _dtcs(self, mode: int, status: str) -> list[DtcEntry]:
        out = []
        for m in await self._req(bytes([mode])):
            for code in parse_dtc_payload(m.data, can=self.is_can):
                out.append(DtcEntry(code, status, m.can_id))
        return out

    async def read_dtcs(self) -> list[DtcEntry]:
        """Stored (03) + pending (07) + permanent (0A)."""
        out = await self._dtcs(0x03, "stored")
        out += await self._dtcs(0x07, "pending")
        out += await self._dtcs(0x0A, "permanent")
        return out

    async def clear_dtcs(self) -> bool:
        """Mode 04. Blocked by the safety guard on real hardware unless --allow-clear-dtc."""
        msgs = await self._req(b"\x04")
        return any(m.data[:1] == b"\x44" for m in msgs)

    # -- freeze frame ----------------------------------------------------
    async def freeze_frame(self, frame: int = 0) -> list[FreezeFrame]:
        out: list[FreezeFrame] = []
        dtc_msgs = await self._req(bytes([0x02, 0x02, frame]))
        for m in dtc_msgs:
            if len(m.data) < 5:
                continue
            code = decode_dtc(m.data[3:5])
            if code == "P0000":
                continue
            ff = FreezeFrame(code, ecu=m.can_id)
            # which PIDs are stored in this frame?
            sup_msgs = [
                x
                for x in await self._req(bytes([0x02, 0x00, frame]))
                if x.can_id == m.can_id and len(x.data) >= 7
            ]
            pids: list[int] = []
            if sup_msgs:
                bits = int.from_bytes(sup_msgs[0].data[3:7], "big")
                pids = [i + 1 for i in range(32) if bits & (1 << (31 - i)) and i + 1 != 0x02]
            else:
                pids = sorted(p for p in self.supported.get(m.can_id or 0, set()) if p < 0x20)
            for pid in pids:
                if pid in SUPPORT_PIDS or pid == 0x02:
                    continue
                for r in await self._req(bytes([0x02, pid, frame])):
                    if r.can_id == m.can_id and len(r.data) > 3 and r.data[1] == pid:
                        ff.values.append(decode_pid(pid, r.data[3:], r.can_id))
            out.append(ff)
        return out

    # -- mode 09 ---------------------------------------------------------
    async def vehicle_info(self) -> VehicleInfo:
        vi = VehicleInfo()
        for m in await self._req(b"\x09\x02"):
            if len(m.data) >= 3 and m.data[1] == 0x02:
                vin = _ascii(m.data[3:])
                if vin:
                    vi.vin = vin
        for m in await self._req(b"\x09\x04"):
            if len(m.data) >= 3 and m.data[1] == 0x04:
                raw = m.data[3:]
                for i in range(0, len(raw), 16):
                    cal = _ascii(raw[i : i + 16])
                    if cal:
                        vi.calibration_ids.append(cal)
        for m in await self._req(b"\x09\x0a"):
            if len(m.data) >= 3 and m.data[1] == 0x0A and m.can_id is not None:
                vi.ecu_names[m.can_id] = _ascii(m.data[3:]).replace("\x00", " ")
        return vi
