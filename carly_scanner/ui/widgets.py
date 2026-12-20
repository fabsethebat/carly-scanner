"""Small custom widgets for the TUI."""

from __future__ import annotations

from textual import events
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.widgets import Label, ProgressBar, Static

from carly_scanner.core.obd2 import PIDS, PidValue

# Shorter gauge titles, used when the full PID name doesn't fit the card.
SHORT_NAMES = {
    0x04: "Engine load",
    0x05: "Coolant temp",
    0x06: "STFT B1",
    0x07: "LTFT B1",
    0x0B: "Manifold press.",
    0x0C: "RPM",
    0x0D: "Speed",
    0x0E: "Timing adv.",
    0x0F: "Intake air temp",
    0x10: "MAF",
    0x11: "Throttle",
    0x2F: "Fuel level",
    0x33: "Baro pressure",
    0x42: "Module voltage",
    0x46: "Ambient temp",
    0x5C: "Oil temp",
}


def fit_title(full: str, short: str | None, width: int) -> str:
    """Full name if it fits, else the short name, else an ellipsis-cut name."""
    if len(full) <= width:
        return full
    if short and len(short) <= width:
        return short
    best = short or full
    return best[: max(1, width - 1)] + "…" if width > 1 else best[:1]


class Gauge(Vertical):
    """A live value card: name, then big number + unit with a bar for the PID's range.

    Height 4 with a border; on short screens the app CSS drops the border and
    makes the card 2 lines high (DEFAULT_CSS is scoped, so it can't see Screen).
    """

    DEFAULT_CSS = """
    Gauge {
        width: 1fr;
        height: 4;
        border: round $primary 40%;
        padding: 0 1;
    }
    Gauge .g-name { color: $text-muted; text-style: bold; width: 100%; }
    Gauge .g-row { height: 1; }
    Gauge .g-value { text-style: bold; color: $accent; width: auto; min-width: 10; }
    Gauge ProgressBar { width: 1fr; padding-left: 1; }
    Gauge ProgressBar Bar { width: 1fr; }
    Gauge.stale .g-value { color: $text-disabled; }
    """

    def __init__(self, pid: int) -> None:
        super().__init__(id=f"gauge-{pid:02x}")
        self.pid = pid
        p = PIDS[pid]
        self.label = p.name
        self.short_label = SHORT_NAMES.get(pid)
        self.unit = p.unit
        self.lo = p.lo if p.lo is not None else 0.0
        self.hi = p.hi if p.hi is not None else 100.0
        self._last: str | None = None

    def compose(self) -> ComposeResult:
        yield Label(self.label, classes="g-name")
        with Horizontal(classes="g-row"):
            yield Static("—", classes="g-value")
            yield ProgressBar(total=100, show_eta=False, show_percentage=False)

    def on_resize(self, event: events.Resize) -> None:
        # content width excludes border + padding
        title = fit_title(self.label, self.short_label, self.content_size.width)
        self.query_one(".g-name", Label).update(title)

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
