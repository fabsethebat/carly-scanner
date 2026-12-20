"""Capture SVG screenshots of every TUI tab against the mock.

    .venv/bin/python docs/screenshots/capture.py OUT_DIR

Writes OUT_DIR/<width>x<height>-<n>-<tab>.svg for 140x45, 100x30 and 80x24.
The BMW tab is captured after a quick scan + fault-memory read. Session logs
go to a temporary directory. Mock only — never touches real hardware.
"""

from __future__ import annotations

import asyncio
import sys
import tempfile
from pathlib import Path

from textual.widgets import DataTable

from carly_scanner.core.transport.mock_elm import MockElm
from carly_scanner.scanner import Scanner
from carly_scanner.ui.app import ScannerApp

SIZES = [(140, 45), (100, 30), (80, 24)]
TABS = [("1", "live"), ("2", "dtc"), ("3", "vehicle"), ("4", "bmw"), ("5", "logs")]


async def _wait(cond, timeout: float = 8.0) -> bool:
    for _ in range(int(timeout / 0.05)):
        if cond():
            return True
        await asyncio.sleep(0.05)
    return False


async def capture(out: Path, size: tuple[int, int], log_dir: Path) -> None:
    app = ScannerApp(Scanner(MockElm(), log_dir=log_dir))
    async with app.run_test(size=size) as pilot:
        await _wait(lambda: app.connected and app._poll_hz > 0)
        dtc = app.query_one("#dtc-table", DataTable)
        await _wait(lambda: dtc.row_count > 0)
        await pilot.press("s")
        await _wait(lambda: bool(app.scanner.bmw_modules))
        await pilot.press("m")
        bt = app.query_one("#bmw-dtc-table", DataTable)
        await _wait(lambda: bt.row_count > 0)
        await asyncio.sleep(0.5)
        for key, name in TABS:
            await pilot.press(key)
            await asyncio.sleep(0.4)
            await pilot.pause()
            w, h = size
            app.save_screenshot(f"{w}x{h}-{key}-{name}.svg", path=str(out))


async def main(out: Path) -> None:
    with tempfile.TemporaryDirectory() as td:
        for size in SIZES:
            await capture(out, size, Path(td))


if __name__ == "__main__":
    target = Path(sys.argv[1] if len(sys.argv) > 1 else "docs/screenshots/after")
    target.mkdir(parents=True, exist_ok=True)
    asyncio.run(main(target))
