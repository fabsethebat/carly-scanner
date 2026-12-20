"""Command line entry point.

python -m carly_scanner                    # TUI against the mock (safe default)
python -m carly_scanner --ble              # TUI, Carly adapter (auto-scan)
python -m carly_scanner --ble AA:BB:..     # TUI, specific BLE address
python -m carly_scanner --serial /dev/rfcomm0
python -m carly_scanner --tcp 192.168.0.10:35000
python -m carly_scanner dump [--ble ...]   # headless report, no TUI
python -m carly_scanner dump --bmw --chassis f   # + BMW modules, F-series labels
python -m carly_scanner scan-ble           # list nearby BLE adapters
python -m carly_scanner bench              # speed benchmark (mock only)
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from carly_scanner.core.transport.base import Transport

if TYPE_CHECKING:
    from carly_scanner.scanner import Scanner


def build_transport(args: argparse.Namespace) -> Transport:
    if args.ble is not None:
        from carly_scanner.core.transport.carly_ble import CarlyBleTransport

        return CarlyBleTransport(args.ble or None)
    if args.serial:
        from carly_scanner.core.transport.generic_elm import SerialElmTransport

        return SerialElmTransport(args.serial, args.baud)
    if args.tcp:
        from carly_scanner.core.transport.generic_elm import TcpElmTransport

        host, _, port = args.tcp.partition(":")
        return TcpElmTransport(host, int(port or 35000))
    from carly_scanner.core.transport.mock_elm import MockElm, MockVehicle

    car = args.mock_car or ("f" if args.chassis == "f" else "e")
    return MockElm(
        latency=args.mock_latency, tail_wait=args.mock_tail, vehicle=MockVehicle.preset(car)
    )


def _protocol(v: str) -> str:
    v = v.strip().upper()
    if v == "AUTO" or (len(v) == 1 and v in "0123456789ABC"):
        return v
    raise argparse.ArgumentTypeError("expected 0-9, A-C or 'auto'")


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="carly_scanner",
        description="Read-only OBD-II + BMW D-CAN scanner for ELM327 adapters (Carly BLE).",
    )
    p.add_argument(
        "command", nargs="?", default="tui", choices=["tui", "dump", "scan-ble", "bench"]
    )
    t = p.add_mutually_exclusive_group()
    t.add_argument("--mock", action="store_true", help="simulated adapter + car (default)")
    t.add_argument(
        "--ble",
        nargs="?",
        const="",
        metavar="ADDRESS",
        help="Carly BLE adapter; omit address to auto-scan",
    )
    t.add_argument(
        "--serial", metavar="PORT", help="serial ELM327 (e.g. /dev/rfcomm0, /dev/ttyUSB0)"
    )
    t.add_argument("--tcp", metavar="HOST[:PORT]", help="WiFi ELM327 (default port 35000)")
    p.add_argument("--baud", type=int, default=38400)
    p.add_argument(
        "--protocol",
        default="6",
        type=_protocol,
        help="ELM protocol number (6 = ISO 15765-4 CAN 11/500, BMW E87) or 'auto'",
    )
    p.add_argument(
        "--allow-clear-dtc",
        action="store_true",
        help="permit OBD mode 04 (clear DTCs) against REAL hardware (always confirmed)",
    )
    p.add_argument(
        "--log-dir",
        type=Path,
        default=None,
        help="session log directory (default ~/.local/share/carly_scanner/sessions)",
    )
    p.add_argument("--no-log", action="store_true", help="don't write session logs")
    p.add_argument(
        "--mock-latency",
        type=float,
        default=0.03,
        help="mock: simulated round-trip per request in seconds",
    )
    p.add_argument(
        "--mock-tail",
        type=float,
        default=0.05,
        help="mock: simulated ELM wait for extra ECUs when no response count given",
    )
    p.add_argument("--bmw", action="store_true", help="dump: also scan BMW D-CAN modules")
    p.add_argument(
        "--full-scan",
        action="store_true",
        help="dump --bmw: probe every address 0x00-0x7F instead of the quick-scan list",
    )
    p.add_argument(
        "--chassis",
        default="auto",
        type=str.lower,
        choices=["auto", "e", "f", "g"],
        help="BMW module table: auto (model year from the VIN, else E), e = E-series "
        "D-CAN 03/2007+, f = F-series, g = G-series (warning only, no table)",
    )
    p.add_argument(
        "--mock-car",
        choices=["e", "e-pre2007", "f"],
        default=None,
        help="mock: simulated car (default: f with --chassis f, else e)",
    )
    return p


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.command == "scan-ble":
        return asyncio.run(_scan_ble())
    if args.command == "bench":
        from carly_scanner.bench import run_bench

        return asyncio.run(run_bench())

    from carly_scanner.scanner import Scanner

    transport = build_transport(args)
    scanner = Scanner(
        transport,
        protocol=args.protocol,
        allow_clear=args.allow_clear_dtc,
        log_dir=args.log_dir,
        write_logs=not args.no_log,
        chassis=args.chassis,
    )
    if args.command == "dump":
        return asyncio.run(_dump(scanner, bmw=args.bmw, full=args.full_scan))

    from carly_scanner.ui.app import ScannerApp

    ScannerApp(scanner).run()
    return 0


async def _scan_ble() -> int:
    from carly_scanner.core.transport.carly_ble import scan

    print("Scanning 6 s for BLE adapters (service 0xFFE0 or ELM/Carly-like names)…")
    devs = await scan()
    if not devs:
        print("Nothing found.")
        return 1
    for addr, name, rssi in devs:
        print(f"  {addr}  {name or '(no name)':<24} RSSI {rssi}")
    return 0


async def _dump(scanner: Scanner, *, bmw: bool, full: bool = False) -> int:
    from carly_scanner.core.obd2 import PIDS

    try:
        info = await scanner.connect()
    except Exception as e:
        print(f"connect failed: {e}", file=sys.stderr)
        return 2
    try:
        print(f"Adapter:  {info.elm_version}  {info.device_desc}")
        print(f"Protocol: {info.protocol_name}   Voltage: {info.voltage}")
        print(f"VIN:      {scanner.vehicle.vin or '-'}")
        _print_chassis(scanner)
        for ecu, pids in scanner.obd.supported.items():
            print(f"PIDs {ecu:03X}: " + " ".join(f"{p:02X}" for p in sorted(pids)))
        print("\nLive:")
        for v in await scanner.read_live(scanner.gauge_pids() + scanner.table_pids()):
            name = PIDS[v.pid].name if v.pid in PIDS else f"PID {v.pid:02X}"
            print(f"  {v.ecu or 0:03X} {v.pid:02X} {name:<36} {v.display()}")
        res = await scanner.full_scan()
        print("\nDTCs:")
        for d in res.dtcs or []:
            print(f"  {d.code}  {d.status:<9} ECU {d.ecu}  {d.text}")
        if not res.dtcs:
            print("  none")
        print("\nReadiness:")
        for ecu, r in res.readiness.items():
            print(f"  {ecu:03X} MIL {'ON' if r.mil_on else 'off'}, {r.dtc_count} DTC(s)")
            for m in r.monitors:
                print(f"      {m.name:<24} {m.text}")
        print("\nFreeze frames:")
        for f in res.freeze:
            print(f"  {f.dtc}:")
            for v in f.values:
                print(f"      {v.name:<32} {v.display()}")
        if bmw:
            await _dump_bmw(scanner, full=full)
        st = scanner.session.stats
        print(f"\n{st.commands} commands, {st.total_time:.2f} s adapter time")
        if scanner.log:
            print(f"Session log: {scanner.log.path}")
    finally:
        await scanner.close()
    return 0


def _print_chassis(scanner: Scanner) -> None:
    ch = scanner.chassis
    print(f"Chassis:  {ch.summary()}")
    for n in ch.notes:
        if n.level == "warning":
            print(f"  !! WARNING: {n.text}")
        else:
            print(f"  - {n.text}")


async def _dump_bmw(scanner: Scanner, *, full: bool = False) -> None:
    table = scanner.bmw.table
    print(f"\nBMW D-CAN modules — {table.title} table (names/addresses UNVERIFIED):")
    for w in scanner.chassis.warnings:
        print(f"  !! WARNING: {w}")
    for p in await scanner.bmw_scan(full=full):
        if full and not p.present:
            continue  # 128 addresses: list only the ones that answered
        mark = "ANSWER" if p.present else "-"
        print(f"  0x{p.addr:02X}  {mark:<6} {p.name:<56} {p.response}  {' | '.join(p.raw)}")
    if not full and not table.quick_scan:
        print("  (no quick-scan list for this chassis — add --full-scan to probe 0x00-0x7F)")
    mods = await scanner.bmw_read_dtcs()
    print("\nBMW module summary (address, label, dialect, DTCs, error):")
    for m in mods:
        print(f"  {m.summary_line()}")
    if not mods:
        print("  no modules answered")
    for m in mods:
        print(f"\n  0x{m.addr:02X} {m.name}  [{m.dialect}]  {m.error or ''}")
        for d in m.dtcs:
            print(
                f"      {d.code_hex}  status {d.status:02X} ({d.status_text})  "
                f"raw {d.raw.hex(' ').upper()}  — "
                + (
                    f"text (your file): {t}"
                    if (t := scanner.dtc_texts.lookup(m.addr, d.code_hex))
                    else "text UNVERIFIED"
                )
            )
        for r in m.raw:
            print(f"      raw: {r}")
