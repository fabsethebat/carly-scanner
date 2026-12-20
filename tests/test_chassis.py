"""Chassis selection (--chassis), pre-2007 / G-series warnings, F-series mock scan."""

import asyncio

import pytest
from textual.widgets import DataTable, Static

from carly_scanner import cli
from carly_scanner.core.transport.mock_elm import (
    MOCK_VIN,
    MOCK_VIN_E_PRE2007,
    MOCK_VIN_F,
    MockElm,
    MockVehicle,
)
from carly_scanner.profiles.bmw import E_SERIES, F_SERIES, G_SERIES, BmwDcan
from carly_scanner.profiles.bmw.chassis import PRE_2007_WARNING, assess, vin_model_years
from carly_scanner.profiles.bmw.modules import FULL_SCAN
from carly_scanner.scanner import Scanner
from carly_scanner.ui.app import ScannerApp

NOW = 2026


# -- VIN model year ------------------------------------------------------------
@pytest.mark.parametrize(
    ("code", "years"),
    [
        ("5", [2005]),
        ("7", [2007]),
        ("D", [2013]),
        ("L", [2020]),
        ("W", [1998]),  # 2028 is not a model year yet
        ("T", [1996, 2026]),  # 30-year cycle: ambiguous
        ("0", []),  # not a year code
        ("I", []),  # I/O/Q/U/Z are never used
    ],
)
def test_vin_model_years(code, years):
    vin = "WBA0000000" + "XXXXXXX"
    vin = vin[:9] + code + vin[10:]
    assert vin_model_years(vin, this_year=NOW) == (code, years)


@pytest.mark.parametrize("vin", [None, "", "TOOSHORT"])
def test_vin_missing_or_bad(vin):
    assert vin_model_years(vin)[1] == []


# -- table selection -------------------------------------------------------------
def test_auto_pre_2007_is_clear_e_with_warning():
    ch = assess("auto", MOCK_VIN_E_PRE2007, this_year=NOW)
    assert ch.table is E_SERIES and ch.clear and ch.pre_2007
    assert PRE_2007_WARNING in ch.warnings


def test_auto_2008_is_e_without_fallback_warning():
    ch = assess("auto", "WBA00000081234567", this_year=NOW)
    assert ch.model_years == [2008]
    assert ch.table is E_SERIES and ch.clear and not ch.pre_2007 and ch.warnings == []


def test_auto_f_era_falls_back_to_e_and_says_so():
    ch = assess("auto", MOCK_VIN_F, this_year=NOW)
    assert ch.model_years == [2013]
    assert ch.table is E_SERIES and not ch.clear
    assert any("falling back to the E-series" in w for w in ch.warnings)


def test_auto_unknown_vin_falls_back_to_e():
    for vin in (None, MOCK_VIN):
        ch = assess("auto", vin, this_year=NOW)
        assert ch.table is E_SERIES and not ch.clear and not ch.pre_2007
        assert any("falling back" in w for w in ch.warnings)


def test_auto_recent_year_mentions_g_series():
    ch = assess("auto", "WBA000000L1234567", this_year=NOW)  # L = 2020
    assert ch.g_series and ch.table is E_SERIES
    assert any("DoIP" in w for w in ch.warnings)


def test_explicit_choices():
    assert assess("f", MOCK_VIN_F).table is F_SERIES
    assert assess("E", None).table is E_SERIES
    g = assess("g", None)
    assert g.table is G_SERIES and g.g_series and g.table.quick_scan == []
    assert any("DoIP" in w for w in g.warnings)
    # pre-2007 warning shows regardless of the choice
    assert assess("f", MOCK_VIN_E_PRE2007).pre_2007
    with pytest.raises(ValueError):
        assess("x", None)


def test_tables_only_control_labels_and_quick_scan():
    assert list(range(0x80)) == FULL_SCAN
    assert E_SERIES.name(0x63)[0].startswith("unknown")
    assert F_SERIES.name(0x63)[0].startswith("HU")
    for t in (E_SERIES, F_SERIES):
        for a in FULL_SCAN:
            name, verified = t.name(a)
            assert not verified and "UNVERIFIED" in name


# -- scanner + mock cars ---------------------------------------------------------
async def _scanner(car: str, chassis: str, tmp_path) -> Scanner:
    sc = Scanner(MockElm(vehicle=MockVehicle.preset(car)), log_dir=tmp_path, chassis=chassis)
    await sc.connect()
    return sc


async def test_scanner_auto_selects_and_logs(tmp_path):
    sc = await _scanner("e-pre2007", "auto", tmp_path)
    assert sc.chassis.pre_2007 and sc.bmw.table is E_SERIES
    assert any(e.kind == "warning" and "K-line" in e.text for e in sc.raw.entries)
    # no K-line attempt: never switches to a K-line protocol (ATSP3/4/5)
    sent = sc.transport.sent  # type: ignore[attr-defined]
    assert not any(c.startswith(("ATSP3", "ATSP4", "ATSP5")) for c in sent)
    # engine OBD-II still works, the D-CAN scan finds nothing
    assert sc.vehicle.vin == MOCK_VIN_E_PRE2007
    assert await sc.read_dtcs()
    assert [p for p in await sc.bmw_scan() if p.present] == []
    await sc.close()
    assert '"chassis"' in next(tmp_path.glob("*.jsonl")).read_text()


async def test_f_series_mock_scan(tmp_path):
    sc = await _scanner("f", "f", tmp_path)
    assert sc.bmw.table is F_SERIES and sc.chassis.model_years == [2013]
    present = [p for p in await sc.bmw_scan() if p.present]
    assert [p.addr for p in present] == [0x10, 0x12, 0x29, 0x30, 0x40, 0x60, 0x63]
    labels = {p.addr: p.name for p in present}
    assert labels[0x10].startswith("ZGW") and labels[0x63].startswith("HU")
    mods = {m.addr: m for m in await sc.bmw_read_dtcs()}
    assert {m.dialect for m in mods.values()} == {"UDS 0x19"}  # UDS-only, no KWP fallback
    assert [d.code_hex for d in mods[0x63].dtcs] == ["B7F3A2", "B7F3A3"]
    assert mods[0x10].dtcs == [] and mods[0x10].error is None
    line = mods[0x30].summary_line()
    assert line.startswith("0x30  EPS") and "UDS 0x19" in line and "1 DTC(s)" in line
    await sc.close()


async def test_full_scan_independent_of_table(tmp_path):
    """F-series car scanned with the E table: the full scan still finds every module."""
    sc = await _scanner("f", "e", tmp_path)
    present = [p.addr for p in await sc.bmw_scan(full=True) if p.present]
    assert present == [0x10, 0x12, 0x29, 0x30, 0x40, 0x60, 0x63]
    await sc.close()


async def test_g_series_quick_scan_is_empty_full_scan_runs(tmp_path):
    sc = await _scanner("f", "g", tmp_path)
    assert await sc.bmw_scan() == []
    assert any(e.kind == "warning" and "full scan" in e.text for e in sc.raw.entries)
    assert len([p for p in await sc.bmw_scan(full=True) if p.present]) == 7
    await sc.close()


async def test_summary_line_shows_error(session):
    m = await BmwDcan(session).read_dtcs(0x55)  # nothing at 0x55
    assert m.error and "error:" in m.summary_line() and "—" in m.summary_line()


# -- dump + TUI ----------------------------------------------------------------
def _dump(capsys, *args):
    rc = cli.main(["dump", "--no-log", "--mock-latency", "0", "--mock-tail", "0", *args])
    assert rc == 0
    return capsys.readouterr().out


def test_dump_pre_2007_warning(capsys):
    out = _dump(capsys, "--bmw", "--mock-car", "e-pre2007")
    assert "WARNING" in out and "K-line" in out and "model year 2005" in out
    assert "no modules answered" in out


def test_dump_chassis_f(capsys):
    out = _dump(capsys, "--bmw", "--chassis", "f")
    assert "F-series table (chosen)" in out
    assert "0x63  HU (head unit CIC / NBT)" in out
    assert "BMW module summary" in out


def test_dump_g_full_scan(capsys):
    out = _dump(capsys, "--bmw", "--chassis", "g", "--mock-car", "f", "--full-scan")
    assert "DoIP" in out and "0x63  unknown module" in out


async def _wait(cond, timeout=5.0):
    for _ in range(int(timeout / 0.05)):
        if cond():
            return True
        await asyncio.sleep(0.05)
    return False


async def test_tui_pre_2007_warning(tmp_path):
    sc = Scanner(MockElm(vehicle=MockVehicle.preset("e-pre2007")), log_dir=tmp_path)
    app = ScannerApp(sc)
    async with app.run_test(size=(160, 45)):
        assert await _wait(lambda: app.connected)
        await asyncio.sleep(0.1)
        text = str(app.query_one("#bmw-chassis", Static).render())
        assert "K-line" in text


async def test_tui_module_summary_columns(tmp_path):
    sc = Scanner(MockElm(vehicle=MockVehicle.preset("f")), log_dir=tmp_path, chassis="f")
    app = ScannerApp(sc)
    async with app.run_test(size=(160, 45)) as pilot:
        assert await _wait(lambda: app.connected)
        await pilot.press("s")
        mt = app.query_one("#bmw-mod-table", DataTable)
        assert await _wait(lambda: mt.row_count == 7)
        await pilot.press("m")
        assert await _wait(lambda: str(mt.get_cell("63", "dtcs")) == "2")
        assert str(mt.get_cell("63", "dialect")) == "UDS 0x19"
