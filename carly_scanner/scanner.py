"""Application controller: glues session, OBD2 client, BMW profile and session log.

The TUI and the headless CLI both drive this class, so all behaviour can be
tested without a terminal.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from carly_scanner.core.logstore import SessionLog
from carly_scanner.core.obd2 import (
    PIDS,
    SUPPORT_PIDS,
    FreezeFrame,
    Obd2,
    PidValue,
    Readiness,
    VehicleInfo,
)
from carly_scanner.core.safety import BlockedCommand
from carly_scanner.core.session import RawLog, Session, SessionInfo
from carly_scanner.core.transport.base import Transport, TransportError
from carly_scanner.data.dtc_generic import describe
from carly_scanner.profiles.bmw import (
    BmwDcan,
    ChassisInfo,
    ModuleDtcs,
    ModuleProbe,
    assess,
    dtc_texts,
)
from carly_scanner.profiles.bmw.chassis import CHASSIS_CHOICES
from carly_scanner.profiles.bmw.modules import FULL_SCAN

# Gauge order on the live screen (only the ones the car supports are shown).
FAVORITE_PIDS = [
    0x0C,
    0x0D,
    0x05,
    0x04,
    0x11,
    0x10,
    0x0F,
    0x42,
    0x06,
    0x07,
    0x0B,
    0x0E,
    0x5C,
    0x2F,
    0x46,
    0x33,
]


def ecu_label(can_id: int | None) -> str:
    if can_id is None:
        return "?"
    return f"{can_id:03X}"


@dataclass
class DtcView:
    code: str
    status: str
    ecu: str
    text: str
    known: bool


@dataclass
class ScanResult:
    dtcs: list[DtcView] = field(default_factory=list)
    readiness: dict[int, Readiness] = field(default_factory=dict)
    freeze: list[FreezeFrame] = field(default_factory=list)


class Scanner:
    def __init__(
        self,
        transport: Transport,
        *,
        protocol: str = "6",
        allow_clear: bool = False,
        log_dir: Path | None = None,
        raw: RawLog | None = None,
        write_logs: bool = True,
        chassis: str = "auto",
        dtc_texts_path: Path | None = None,
    ) -> None:
        if chassis.lower() not in CHASSIS_CHOICES:
            raise ValueError(f"chassis must be one of {CHASSIS_CHOICES}")
        self.transport = transport
        self.chassis_choice = chassis.lower()
        # Set on connect (needs the VIN); until then the E table is in effect.
        self.chassis: ChassisInfo = assess(self.chassis_choice, None)
        self.session = Session(transport, protocol=protocol, allow_clear=allow_clear, raw=raw)
        self.obd = Obd2(self.session)
        self.bmw = BmwDcan(self.session, table=self.chassis.table)
        self.bmw_modules: list[ModuleProbe] = []
        self.log_dir = log_dir
        self.write_logs = write_logs
        self.log: SessionLog | None = None
        self.vehicle = VehicleInfo()
        self.live_cycle_time = 0.0
        # Optional user-supplied BMW fault texts (~/.config/carly_scanner/bmw_dtc_texts.json)
        self.dtc_texts = dtc_texts.load(dtc_texts_path)

    @property
    def raw(self) -> RawLog:
        return self.session.raw

    @property
    def info(self) -> SessionInfo:
        return self.session.info

    @property
    def is_mock(self) -> bool:
        return not self.transport.is_real

    @property
    def can_clear(self) -> bool:
        return self.is_mock or self.session.allow_clear

    def _log(self, type_: str, **data: object) -> None:
        if self.log is not None:
            try:
                self.log.write(type_, **data)
            except OSError as e:
                self.raw.add("error", f"session log write failed: {e}")

    # -- lifecycle -----------------------------------------------------------
    async def connect(self) -> SessionInfo:
        if self.write_logs:
            self.log = SessionLog(self.log_dir, transport=self.transport.name)
        info = await self.session.connect()
        if self.dtc_texts.error:
            self.raw.add("warning", f"BMW DTC text file ignored: {self.dtc_texts.error}")
        elif len(self.dtc_texts):
            self.raw.add(
                "info", f"{len(self.dtc_texts)} BMW DTC text(s) from {self.dtc_texts.path}"
            )
        await self.obd.discover_pids()
        try:
            await self.obd.calibrate_count_digit()
        except TransportError as e:
            self.raw.add("error", f"count-digit calibration failed: {e}")
        try:
            self.vehicle = await self.obd.vehicle_info()
        except BlockedCommand:
            raise
        except Exception as e:  # mode 09 is optional on older cars
            self.raw.add("error", f"vehicle info failed: {e}")
        self._log(
            "vehicle_info",
            adapter=info.elm_version,
            device=info.device_desc,
            protocol=info.protocol_name,
            voltage=info.voltage,
            vin=self.vehicle.vin,
            calibration_ids=self.vehicle.calibration_ids,
            chassis=self.chassis_choice,
            ecu_names={f"{k:03X}": v for k, v in self.vehicle.ecu_names.items()},
            supported_pids={
                f"{k:03X}": sorted(f"{p:02X}" for p in v) for k, v in self.obd.supported.items()
            },
        )
        self._select_chassis()
        return info

    def _select_chassis(self) -> None:
        """Pick the module table from ``--chassis`` + the VIN's model year."""
        self.chassis = assess(self.chassis_choice, self.vehicle.vin)
        self.bmw.table = self.chassis.table
        self.raw.add("info", f"BMW chassis: {self.chassis.summary()}")
        for n in self.chassis.notes:
            self.raw.add("warning" if n.level == "warning" else "info", n.text)
        self._log(
            "chassis",
            choice=self.chassis.choice,
            table=self.chassis.table.title,
            vin_year_code=self.chassis.year_code,
            model_years=self.chassis.model_years,
            clear=self.chassis.clear,
            pre_2007=self.chassis.pre_2007,
            g_series=self.chassis.g_series,
            notes=[n.text for n in self.chassis.notes],
        )

    async def close(self) -> None:
        self._log("session_end", commands=self.session.stats.commands)
        await self.session.close()

    # -- live data -----------------------------------------------------------
    def gauge_pids(self) -> list[int]:
        sup = self.obd.all_supported()
        return [p for p in FAVORITE_PIDS if p in sup][:12]

    def table_pids(self) -> list[int]:
        sup = self.obd.all_supported()
        gauges = set(self.gauge_pids())
        return sorted(
            p
            for p in sup
            if p not in SUPPORT_PIDS and p not in gauges and p in PIDS and PIDS[p].live
        )

    async def read_live(self, pids: list[int]) -> list[PidValue]:
        t0 = time.perf_counter()
        vals = await self.obd.read_pids(pids)
        self.live_cycle_time = time.perf_counter() - t0
        return vals

    # -- diagnostics ---------------------------------------------------------
    async def read_dtcs(self) -> list[DtcView]:
        entries = await self.obd.read_dtcs()
        out = []
        for e in entries:
            text, known = describe(e.code)
            out.append(DtcView(e.code, e.status, ecu_label(e.ecu), text, known))
        self._log("dtc_snapshot", dtcs=out)
        return out

    async def readiness(self) -> dict[int, Readiness]:
        r = await self.obd.readiness()
        self._log("readiness", ecus={f"{k:03X}": v for k, v in r.items()})
        return r

    async def freeze_frames(self) -> list[FreezeFrame]:
        ff = await self.obd.freeze_frame()
        self._log(
            "freeze_frame",
            frames=[
                {
                    "dtc": f.dtc,
                    "ecu": ecu_label(f.ecu),
                    "values": [
                        {"pid": f"{v.pid:02X}", "name": v.name, "value": v.display(), "raw": v.raw}
                        for v in f.values
                    ],
                }
                for f in ff
            ],
        )
        return ff

    async def full_scan(self) -> ScanResult:
        res = ScanResult()
        res.dtcs = await self.read_dtcs()
        res.readiness = await self.readiness()
        res.freeze = await self.freeze_frames()
        return res

    async def clear_dtcs(self) -> bool:
        """Mode 04. The session's safety guard refuses it on real hardware
        unless the program was started with ``--allow-clear-dtc``."""
        before = await self.read_dtcs()
        self._log("clear_dtc_request", mock=self.is_mock, before=before)
        ok = await self.obd.clear_dtcs()
        after = await self.read_dtcs()
        self._log("clear_dtc", mock=self.is_mock, positive_response=ok, after=after)
        return ok

    # -- BMW D-CAN (UNVERIFIED) ------------------------------------------
    async def bmw_scan(
        self,
        *,
        full: bool = False,
        progress: Callable[[int, int, ModuleProbe], None] | None = None,
    ) -> list[ModuleProbe]:
        addrs = FULL_SCAN if full else self.bmw.table.quick_scan
        if not addrs:
            self.raw.add(
                "warning",
                f"{self.bmw.table.title}: no quick-scan list — use the full scan (0x00-0x7F)",
            )
        probes = await self.bmw.scan(addrs, progress)
        self.bmw_modules = [p for p in probes if p.present]
        self._log(
            "bmw_scan",
            full=full,
            table=self.bmw.table.title,
            note="module names UNVERIFIED",
            present=[
                {"addr": f"{p.addr:02X}", "name": p.name, "response": p.response, "raw": p.raw}
                for p in self.bmw_modules
            ],
        )
        return probes

    async def bmw_read_dtcs(
        self,
        addrs: list[int] | None = None,
        progress: Callable[[int, int, ModuleDtcs], None] | None = None,
    ) -> list[ModuleDtcs]:
        if addrs is None:
            addrs = [p.addr for p in self.bmw_modules]
        res = await self.bmw.read_all(addrs, progress)
        self._log(
            "bmw_dtcs",
            note="BMW trouble codes shown as hex; texts and status meaning UNVERIFIED",
            modules=[
                {
                    "addr": f"{m.addr:02X}",
                    "name": m.name,
                    "dialect": m.dialect,
                    "error": m.error,
                    "dtcs": [
                        {
                            "code": d.code_hex,
                            "status": f"{d.status:02X}",
                            "status_text": d.status_text,
                            "user_text": self.dtc_texts.lookup(m.addr, d.code_hex),
                            "raw": d.raw,
                        }
                        for d in m.dtcs
                    ],
                    "raw": m.raw,
                }
                for m in res
            ],
        )
        return res
