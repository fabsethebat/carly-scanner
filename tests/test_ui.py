import asyncio

from textual.widgets import DataTable, ListView

from carly_scanner.core.transport.mock_elm import MockElm
from carly_scanner.scanner import Scanner
from carly_scanner.ui.app import ScannerApp
from carly_scanner.ui.screens import ConfirmClearScreen, MessageScreen
from tests.conftest import RealLikeMock


async def _wait(cond, timeout=5.0):
    for _ in range(int(timeout / 0.05)):
        if cond():
            return True
        await asyncio.sleep(0.05)
    return False


async def test_tui_mock_flow(tmp_path):
    app = ScannerApp(Scanner(MockElm(), log_dir=tmp_path))
    async with app.run_test(size=(140, 45)) as pilot:
        assert await _wait(lambda: app.connected and app._poll_hz > 0)
        assert app._gauges
        await pilot.press("2")
        assert await _wait(lambda: app.query_one("#dtc-table", DataTable).row_count == 5)
        await pilot.press("c")
        assert await _wait(lambda: isinstance(app.screen, ConfirmClearScreen))
        await pilot.click("#yes")
        assert await _wait(lambda: app.query_one("#dtc-table", DataTable).row_count == 1)
        await pilot.press("5")
        assert await _wait(lambda: len(app.query_one("#log-list", ListView).children) >= 1)
        await pilot.press("p")
        assert app.paused


async def test_tui_real_clear_blocked(tmp_path):
    m = RealLikeMock()
    app = ScannerApp(Scanner(m, log_dir=tmp_path))
    async with app.run_test(size=(140, 45)) as pilot:
        assert await _wait(lambda: app.connected)
        await pilot.press("c")
        assert await _wait(lambda: isinstance(app.screen, MessageScreen))
    assert "04" not in m.sent


async def test_tui_bmw_tab(tmp_path):
    app = ScannerApp(Scanner(MockElm(), log_dir=tmp_path))
    async with app.run_test(size=(160, 45)) as pilot:
        assert await _wait(lambda: app.connected)
        await pilot.press("s")
        assert await _wait(lambda: app.query_one("#bmw-mod-table", DataTable).row_count == 5)
        await pilot.press("m")
        assert await _wait(lambda: app.query_one("#bmw-dtc-table", DataTable).row_count >= 6)
        assert not app.paused  # live polling resumed afterwards
