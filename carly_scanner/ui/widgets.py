"""Small custom widgets for the TUI."""

from __future__ import annotations

from textual.app import ComposeResult
from textual.containers import Vertical
from textual.widgets import Label, ProgressBar, Static

from carly_scanner.core.obd2 import PIDS, PidValue


class Gauge(Vertical):
    """A live value card: name, big number + unit, bar for the PID's range."""

    DEFAULT_CSS = """
    Gauge {
        width: 1fr;
        height: 6;
        border: round $primary 40%;
        padding: 0 1;
    }
    Gauge .g-name { color: $text-muted; text-style: bold; }
    Gauge .g-value { text-style: bold; color: $accent; height: 1; }
    Gauge ProgressBar { width: 100%; }
    Gauge ProgressBar Bar { width: 1fr; }
    Gauge.stale .g-value { color: $text-disabled; }
    """

    def __init__(self, pid: int) -> None:
        super().__init__(id=f"gauge-{pid:02x}")
        self.pid = pid
        p = PIDS[pid]
        self.label = p.name
        self.unit = p.unit
        self.lo = p.lo if p.lo is not None else 0.0
        self.hi = p.hi if p.hi is not None else 100.0
        self._last: str | None = None

    def compose(self) -> ComposeResult:
        yield Label(self.label, classes="g-name")
        yield Static("—", classes="g-value")
        yield ProgressBar(total=100, show_eta=False, show_percentage=False)

    def update_value(self, v: PidValue) -> None:
        text = v.display()
        if text == self._last:
            return
        self._last = text
        self.remove_class("stale")
        self.query_one(".g-value", Static).update(text)
        if isinstance(v.value, float):
            span = (self.hi - self.lo) or 1.0
            pct = max(0.0, min(100.0, (v.value - self.lo) * 100 / span))
            self.query_one(ProgressBar).update(progress=pct)

    def mark_stale(self) -> None:
        self.add_class("stale")
