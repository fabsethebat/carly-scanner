"""TUI layout at small terminal sizes, console toggle, status bar, user DTC texts."""

import asyncio
import json

import pytest
from textual.widgets import DataTable

from carly_scanner.core.transport.mock_elm import MockElm
from carly_scanner.profiles.bmw import dtc_texts
from carly_scanner.scanner import Scanner
from carly_scanner.ui.app import ScannerApp, short_protocol, uds_status_short
from carly_scanner.ui.widgets import fit_title


async def _wait(cond, timeout=5.0):
    for _ in range(int(timeout / 0.05)):
        if cond():
            return True
        await asyncio.sleep(0.05)
    return False


@pytest.mark.parametrize("size", [(100, 30), (80, 24), (140, 45)])
async def test_bmw_tables_visible(tmp_path, size):
    app = ScannerApp(Scanner(MockElm(), log_dir=tmp_path, dtc_texts_path=tmp_path / "none"))
    async with app.run_test(size=size) as pilot:
        assert await _wait(lambda: app.connected)
        await pilot.press("s")
        mt = app.query_one("#bmw-mod-table", DataTable)
        assert await _wait(lambda: mt.row_count == 5)
        await pilot.press("m")
        bt = app.query_one("#bmw-dtc-table", DataTable)
        assert await _wait(lambda: bt.row_count >= 6)
        await pilot.pause()
        assert mt.region.height > 0
        assert bt.region.height > 0
        # header + at least one row in each
        assert mt.region.height >= 2 and bt.region.height >= 2
        # no column wider than the table's visible area (nothing cut off)
        for t in (mt, bt):
            cols = sum(c.get_render_width(t) for c in t.columns.values())
            assert cols <= t.scrollable_content_region.width + 1, (size, t.id)


async def test_live_table_visible_at_100x30(tmp_path):
    app = ScannerApp(Scanner(MockElm(), log_dir=tmp_path))
    async with app.run_test(size=(100, 30)):
        assert await _wait(lambda: app.connected and app._poll_hz > 0)
        await asyncio.sleep(0.2)
        assert app.query_one("#live-table", DataTable).region.height >= 5


async def test_f2_cycles_and_fully_hides_console(tmp_path):
    app = ScannerApp(Scanner(MockElm(), log_dir=tmp_path))
    async with app.run_test(size=(100, 30)) as pilot:
        assert await _wait(lambda: app.connected)
        console = app.query_one("#console")
        states = []
        for _ in range(3):
            await pilot.press("f2")
            await pilot.pause()
            states.append(app.console_state)
            if app.console_state == "hidden":
                assert console.display is False and console.region.height == 0
        assert states == ["big", "hidden", "normal"]


async def test_status_bar_keeps_vin_and_rate_when_narrow(tmp_path):
    app = ScannerApp(Scanner(MockElm(), log_dir=tmp_path))
    async with app.run_test(size=(80, 24)):
        assert await _wait(lambda: app.connected and app._poll_hz > 0)
        text = app.status_text(60)
        assert "VIN MOCK0VIN000E87001" in text and "live" in text and "Hz" in text
        assert "CAN" not in text  # protocol dropped first
        wide = app.status_text(200)
        assert "CAN 11/500" in wide and "cmd " in wide and " ms" in wide


def test_title_has_no_em_dash():
    app = ScannerApp(Scanner(MockElm(), write_logs=False))
    assert str(app.format_title("Carly Scanner", "x")) == "Carly Scanner · x"


def test_small_helpers():
    assert short_protocol("ISO 15765-4 CAN (11 bit, 500 kbaud)") == "CAN 11/500"
    assert uds_status_short(0x09, "UDS 0x19") == "09 failed+confirmed"
    assert uds_status_short(0x24, "KWP 0x18") == "24"
    assert fit_title("Calculated engine load", "Engine load", 30) == "Calculated engine load"
    assert fit_title("Calculated engine load", "Engine load", 12) == "Engine load"
    assert fit_title("Calculated engine load", "Engine load", 6) == "Engin…"


# -- user DTC texts --------------------------------------------------------
def test_dtc_texts_missing_file_is_empty(tmp_path):
    t = dtc_texts.load(tmp_path / "nope.json")
    assert len(t) == 0 and t.error is None and t.lookup(0x12, "2A8F") is None


def test_dtc_texts_module_wins_over_global(tmp_path):
    f = tmp_path / "t.json"
    f.write_text(
        json.dumps(
            {
                "global": {"2a8f": "global text", "0x930000": "kombi global"},
                "modules": {"0x12": {"2A 8F": "DME text"}},
            }
        )
    )
    t = dtc_texts.load(f)
    assert t.lookup(0x12, "2A8F") == "DME text"
    assert t.lookup(0x40, "2A8F") == "global text"
    assert t.lookup(0x60, "930000") == "kombi global"
    assert t.lookup(0x60, "931100") is None


@pytest.mark.parametrize("content", ["{not json", "[1, 2]", '{"global": {"XYZ": "t"}}'])
def test_dtc_texts_broken_file_is_ignored(tmp_path, content):
    f = tmp_path / "t.json"
    f.write_text(content)
    t = dtc_texts.load(f)
    assert len(t) == 0 and t.error


def test_shipped_template_is_empty_and_valid():
    from importlib.resources import files

    data = json.loads(files("carly_scanner.data").joinpath("bmw_dtc_texts.json").read_text())
    t = dtc_texts.DtcTexts.parse(data)
    assert len(t) == 0


def test_default_path_respects_xdg(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    assert dtc_texts.default_path() == tmp_path / "carly_scanner" / "bmw_dtc_texts.json"


async def test_user_text_shown_in_tui_and_log(tmp_path):
    f = tmp_path / "t.json"
    f.write_text(json.dumps({"modules": {"60": {"930000": "MOCK user text"}}}))
    sc = Scanner(MockElm(), log_dir=tmp_path, dtc_texts_path=f)
    app = ScannerApp(sc)
    async with app.run_test(size=(140, 45)) as pilot:
        assert await _wait(lambda: app.connected)
        await pilot.press("s")
        assert await _wait(lambda: len(sc.bmw_modules) == 5)
        await pilot.press("m")
        bt = app.query_one("#bmw-dtc-table", DataTable)
        assert await _wait(lambda: bt.row_count >= 6)
        texts = [str(bt.get_row_at(i)[-1]) for i in range(bt.row_count)]
        assert "MOCK user text" in texts
        assert "93 11 00 01" in texts  # no text → raw bytes stay
    log = next(tmp_path.glob("*.jsonl")).read_text()
    assert '"user_text": "MOCK user text"' in log
