"""Textual TUI for the scanner."""

from __future__ import annotations

import asyncio
import contextlib
import time
from pathlib import Path

from rich.text import Text
from textual import on, work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Grid, Horizontal, Vertical, VerticalScroll
from textual.content import Content
from textual.css.query import NoMatches
from textual.widgets import (
    DataTable,
    Footer,
    Header,
    Label,
    ListItem,
    ListView,
    RichLog,
    Static,
    TabbedContent,
    TabPane,
)
from textual.worker import Worker, WorkerState

from carly_scanner.core.logstore import list_sessions, read_session, summarize
from carly_scanner.core.obd2 import PIDS
from carly_scanner.core.safety import BlockedCommand
from carly_scanner.core.session import RawEntry, quiet_raw
from carly_scanner.core.transport.base import TransportError
from carly_scanner.profiles.bmw.modules import UNVERIFIED
from carly_scanner.scanner import DtcView, Scanner
from carly_scanner.ui.screens import ConfirmClearScreen, MessageScreen
from carly_scanner.ui.widgets import Gauge

STATUS_STYLE = {"stored": "bold red", "pending": "yellow", "permanent": "magenta"}
RAW_STYLE = {
    "tx": "bold cyan",
    "rx": "green",
    "info": "dim",
    "warning": "bold yellow",
    "error": "bold red",
    "blocked": "bold white on red",
}
TABLE_REFRESH_EVERY = 5  # live: non-gauge PIDs are refreshed every N cycles
UNVERIFIED_MARK = Text("?", style="bold yellow")  # per-row marker; banner explains it
CONSOLE_STATES = ("normal", "big", "hidden")


def short_module_name(name: str) -> str:
    """Module label without the trailing UNVERIFIED (the row marker shows it)."""
    return name.removesuffix(f" — {UNVERIFIED}")


def module_abbrev(name: str) -> str:
    """'DME / DDE (engine) — UNVERIFIED' → 'DME / DDE'."""
    return short_module_name(name).split(" (", 1)[0]


def short_protocol(name: str) -> str:
    """'ISO 15765-4 CAN (11 bit, 500 kbaud)' → 'CAN 11/500'."""
    if "CAN (" in name:
        bits = name.split("(", 1)[1].split(" bit", 1)[0]
        rate = name.rsplit(", ", 1)[-1].split(" kbaud", 1)[0]
        return f"CAN {bits}/{rate}"
    return name


def uds_status_short(status: int, dialect: str) -> str:
    """Compact DTC status: hex + the three bits people act on (UDS only;
    the KWP status meaning is UNVERIFIED, so only the hex is shown)."""
    if not dialect.startswith("UDS"):
        return f"{status:02X}"
    flags = [
        n for bit, n in ((0x01, "failed"), (0x04, "pending"), (0x08, "confirmed")) if status & bit
    ]
    return f"{status:02X} " + "+".join(flags) if flags else f"{status:02X}"


class ScannerApp(App[None]):
    TITLE = "Carly Scanner"
    SUB_TITLE = "OBD-II · BMW D-CAN · read-only"
    # Size classes on the Screen, used by the CSS below.
    HORIZONTAL_BREAKPOINTS = [(0, "-narrow"), (90, "-medium"), (120, "-wide")]
    VERTICAL_BREAKPOINTS = [(0, "-short"), (36, "-tall")]

    CSS = """
    Screen { layout: vertical; }
    #status { height: 1; padding: 0 1; background: $panel; }
    #status.mock { background: $warning 30%; }
    #status.real { background: $success 25%; }
    #status.down { background: $error 40%; }
    TabbedContent { height: 1fr; }
    #gauges { grid-size: 4; grid-gutter: 0 1; height: auto; max-height: 60%; }
    Screen.-medium #gauges, Screen.-narrow #gauges { grid-size: 3; }
    Screen.-short Gauge { height: 2; border: none; }
    Screen.-short #gauges { max-height: 8; }
    Screen.-short #live-hint { display: none; }
    #live-table { height: 1fr; min-height: 5; }
    .pane-title { text-style: bold; color: $accent; padding: 0 1; }
    .hint { color: $text-muted; padding: 0 1; }
    #dtc-left { width: 3fr; }
    #dtc-right { width: 2fr; }
    Screen.-narrow #dtc-left, Screen.-narrow #dtc-right { width: 1fr; }
    #dtc-table { height: 1fr; }
    #ready-table { height: auto; max-height: 16; }
    #ff-table { height: 1fr; }
    #dtc-summary { padding: 0 1; height: auto; }
    #vehicle-info { padding: 0 1; height: auto; }
    #bmw-hint { padding: 0 1; height: auto; }
    #bmw-keys { padding: 0 1; height: auto; color: $text-muted; }
    Screen.-short #bmw-keys { display: none; }
    #bmw-chassis { padding: 0 1; height: auto; max-height: 3; }
    #bmw-body { height: 1fr; }
    #bmw-left { width: 1fr; }
    #bmw-right { width: 1fr; }
    #bmw-mod-table { height: 1fr; min-height: 4; }
    #bmw-dtc-table { height: 1fr; min-height: 4; }
    /* the write-functions panel gives way first: one line on short screens */
    #bmw-stubs { height: auto; max-height: 6; padding: 0 1; color: $text-muted; }
    #bmw-stubs-short { height: 1; padding: 0 1; color: $text-muted; display: none; }
    Screen.-short #bmw-stubs, Screen.-short #bmw-stubs-title { display: none; }
    Screen.-short #bmw-stubs-short { display: block; }
    /* narrow terminals: stack the two panels */
    Screen.-narrow #bmw-body, Screen.-medium #bmw-body { layout: vertical; }
    Screen.-narrow #bmw-left, Screen.-narrow #bmw-right,
    Screen.-medium #bmw-left, Screen.-medium #bmw-right { width: 100%; height: 1fr; }
    #bmw-progress { height: 1; padding: 0 1; }
    #log-list { width: 46; border-right: solid $primary 30%; }
    Screen.-narrow #log-list { width: 30; }
    #log-view { width: 1fr; }
    #console {
        height: 10; border-top: solid $primary 50%; background: $surface-darken-1;
    }
    Screen.-short #console { height: 6; }
    #console.big, Screen.-short #console.big { height: 50%; }
    #console.hidden { display: none; }
    """

    BINDINGS = [
        Binding("r", "read_dtcs", "Read codes"),
        Binding("c", "clear_dtcs", "Clear codes"),
        Binding("p", "toggle_poll", "Pause/start live"),
        Binding("f2", "toggle_console", "Console: size/off"),
        Binding("f3", "toggle_quiet", "Show/hide polling in console"),
        Binding("ctrl+l", "clear_console", "Clear console", show=False),
        Binding("ctrl+r", "reconnect", "Reconnect", show=False),
        Binding("1", "tab('tab-live')", "Live", show=False),
        Binding("2", "tab('tab-dtc')", "Trouble codes", show=False),
        Binding("3", "tab('tab-vehicle')", "Vehicle", show=False),
        Binding("4", "tab('tab-bmw')", "BMW", show=False),
        Binding("5", "tab('tab-logs')", "Logs", show=False),
        Binding("s", "bmw_scan(False)", "BMW scan", show=False),
        Binding("S", "bmw_scan(True)", "BMW full scan", show=False),
        Binding("m", "bmw_dtcs", "BMW trouble codes", show=False),
        Binding("q", "quit", "Quit"),
    ]

    def __init__(self, scanner: Scanner) -> None:
        super().__init__()
        self.scanner = scanner
        self.connected = False
        self.paused = False
        self.show_poll_in_console = False
        self.dtcs: list[DtcView] = []
        self._poll_hz = 0.0
        self._gauges: dict[int, Gauge] = {}
        self._table_rows: set[int] = set()
        self._log_paths: list[Path] = []
        self._status_extra = "connecting…"
        self._summary_cache: dict[Path, tuple[float, str]] = {}

    def format_title(self, title: str, sub_title: str) -> Content:
        # Textual joins with " — "; the em dash is ambiguous-width and some
        # terminals draw it over the space before it ("Carly Scanner—").
        if not sub_title:
            return Content(title)
        return Content.assemble(title, (" · ", "dim"), Content(sub_title).stylize("dim"))

    # -- layout --------------------------------------------------------------
    def compose(self) -> ComposeResult:
        yield Header(show_clock=True)
        yield Static("", id="status")
        with TabbedContent(initial="tab-live"):
            with TabPane("1 Live", id="tab-live"):
                yield Grid(id="gauges")
                yield Label(
                    "Other supported PIDs (refreshed every 5th cycle)",
                    classes="hint",
                    id="live-hint",
                )
                yield DataTable(id="live-table", cursor_type="row", zebra_stripes=True)
            with TabPane("2 Trouble codes", id="tab-dtc"), Horizontal():
                with Vertical(id="dtc-left"):
                    yield Label("Trouble codes (generic OBD-II)", classes="pane-title")
                    yield DataTable(id="dtc-table", cursor_type="row", zebra_stripes=True)
                    yield Static("Press [b]r[/b] to read codes.", id="dtc-summary")
                with Vertical(id="dtc-right"):
                    yield Label("Readiness monitors", classes="pane-title")
                    yield DataTable(id="ready-table", cursor_type="none")
                    yield Label("Freeze frame", classes="pane-title")
                    yield DataTable(id="ff-table", cursor_type="none")
            with TabPane("3 Vehicle", id="tab-vehicle"), VerticalScroll():
                yield Static("Not connected.", id="vehicle-info")
            with TabPane("4 BMW", id="tab-bmw"):
                yield from self.compose_bmw()
            with TabPane("5 Logs", id="tab-logs"), Horizontal():
                yield ListView(id="log-list")
                yield RichLog(id="log-view", wrap=True, markup=False, highlight=False)
        yield RichLog(id="console", max_lines=3000, wrap=False, markup=False)
        yield Footer()

    def compose_bmw(self) -> ComposeResult:
        yield Static(
            "[b yellow]?[/] = UNVERIFIED: not confirmed on a real car (names, addresses, codes)",
            id="bmw-hint",
        )
        yield Static(
            "s quick scan · S full scan 0x00-0x7F · m fault memory (pauses live data)",
            id="bmw-keys",
        )
        yield Static("Chassis: (connect to read the VIN)", id="bmw-chassis")
        with Horizontal(id="bmw-body"):
            with Vertical(id="bmw-left"):
                yield Label("Modules", classes="pane-title")
                yield DataTable(id="bmw-mod-table", cursor_type="row", zebra_stripes=True)
                yield Label("Write functions", classes="pane-title", id="bmw-stubs-title")
                yield Static(stub_text(), id="bmw-stubs")
                yield Static(stub_text(short=True), id="bmw-stubs-short")
            with Vertical(id="bmw-right"):
                yield Label("Fault memory", classes="pane-title")
                yield DataTable(id="bmw-dtc-table", cursor_type="row", zebra_stripes=True)
        yield Static("", id="bmw-progress")

    def on_mount(self) -> None:
        lt = self.query_one("#live-table", DataTable)
        lt.add_column("PID", key="pid", width=3)
        lt.add_column("Name", key="name", width=28)
        lt.add_column("Value", key="val", width=22)
        lt.add_column("ECU", key="ecu", width=3)
        lt.add_column("Raw", key="raw")  # auto width, last
        dt = self.query_one("#dtc-table", DataTable)
        dt.add_column("Code", width=7)
        dt.add_column("Status", width=10)
        dt.add_column("ECU", width=5)
        dt.add_column("Meaning")
        rt = self.query_one("#ready-table", DataTable)
        rt.add_column("ECU", width=3)
        rt.add_column("Monitor", width=20)
        rt.add_column("Status", width=10)
        ft = self.query_one("#ff-table", DataTable)
        ft.add_column("PID", width=4)
        ft.add_column("Name", width=30)
        ft.add_column("Value", width=18)
        mt = self.query_one("#bmw-mod-table", DataTable)
        mt.add_column("Ad", width=2, key="addr")
        mt.add_column("", width=1, key="mark")
        mt.add_column("Name", width=28, key="name")
        mt.add_column("Probe", width=8, key="probe")
        mt.add_column("Dialect", width=8, key="dialect")
        mt.add_column("DTCs", width=4, key="dtcs")
        mt.add_column("Error", key="error")  # auto width, last
        bt = self.query_one("#bmw-dtc-table", DataTable)
        bt.add_column("", width=1)
        bt.add_column("Module", width=14)
        bt.add_column("Code", width=6)
        bt.add_column("Status", width=22)
        bt.add_column("Text")  # auto width, last: user text or raw bytes
        self.scanner.raw.observers.append(self._on_raw)
        self._refresh_status()
        self.set_interval(0.5, self._refresh_status)
        self.connect_worker()

    # -- raw console ---------------------------------------------------------
    def _on_raw(self, e: RawEntry) -> None:
        if e.quiet and not self.show_poll_in_console:
            return
        ts = time.strftime("%H:%M:%S", time.localtime(e.ts)) + f".{int(e.ts * 1000) % 1000:03d}"
        arrow = {"tx": "→", "rx": "←", "blocked": "✖"}.get(e.kind, "·")
        line = Text(f"{ts} {arrow} ", style="dim")
        line.append(e.text, style=RAW_STYLE.get(e.kind, ""))
        # widget may not be mounted yet / app shutting down
        with contextlib.suppress(Exception):
            self.query_one("#console", RichLog).write(line)

    @property
    def console_state(self) -> str:
        c = self.query_one("#console")
        return "hidden" if c.has_class("hidden") else "big" if c.has_class("big") else "normal"

    def action_toggle_console(self) -> None:
        """F2 cycles the raw console: normal → big → hidden (fully off) → normal."""
        nxt = CONSOLE_STATES[(CONSOLE_STATES.index(self.console_state) + 1) % 3]
        c = self.query_one("#console")
        c.set_class(nxt == "big", "big")
        c.set_class(nxt == "hidden", "hidden")
        self.notify(f"Raw console: {nxt}" + (" (F2 to show)" if nxt == "hidden" else ""))

    def action_toggle_quiet(self) -> None:
        self.show_poll_in_console = not self.show_poll_in_console
        self.notify(
            "Live polling now shown in the console"
            if self.show_poll_in_console
            else "Live polling hidden in the console (errors still shown)"
        )

    def action_clear_console(self) -> None:
        self.query_one("#console", RichLog).clear()

    def action_tab(self, tab: str) -> None:
        self.query_one(TabbedContent).active = tab

    # -- status --------------------------------------------------------------
    def _refresh_status(self) -> None:
        s = self.scanner
        try:
            st = self.query_one("#status", Static)
        except NoMatches:  # timer can fire while the screen is being torn down
            return
        st.set_classes("mock" if s.is_mock else "real")
        if not self.connected:
            st.add_class("down")
        width = st.content_size.width or (self.size.width - 2)
        st.update(self.status_text(max(20, width)))

    def status_text(self, width: int) -> str:
        """Status line that fits ``width``. Items are dropped in a fixed order
        when narrow — the protocol first; the mode, VIN and live rate stay."""
        s = self.scanner
        mode = "MOCK" if s.is_mock else f"REAL {s.transport.describe()}"
        i = s.info
        # (drop rank: higher is dropped earlier, 0 = never, text)
        items: list[tuple[int, str]] = [(0, f"● {mode}")]
        if self.connected:
            items.append((5, i.elm_version))
            items.append((7, short_protocol(i.protocol_name or "?")))
            items.append((3, i.voltage))
            if s.vehicle.vin:
                items.append((0, f"VIN {s.vehicle.vin}"))
            if self.paused:
                items.append((0, "live paused"))
            elif self._poll_hz:
                items.append((0, f"live {self._poll_hz:.1f} Hz"))
            items.append((4, f"cmd {s.session.stats.last_latency * 1000:.0f} ms"))
        if self._status_extra:
            items.append((0, self._status_extra))
        sep = " │ "
        items = [it for it in items if it[1]]
        while len(sep.join(t for _, t in items)) > width:
            rank = max(r for r, _ in items)
            if rank == 0:
                break
            items.remove(next(it for it in items if it[0] == rank))
        return sep.join(t for _, t in items)

    # -- connection ----------------------------------------------------------
    @work(exclusive=True, exit_on_error=False, group="connect")
    async def connect_worker(self) -> None:
        self._status_extra = "connecting…"
        try:
            await self.scanner.connect()
        except (TransportError, BlockedCommand, Exception) as e:
            self.connected = False
            self._status_extra = f"CONNECTION FAILED: {e}"
            self.scanner.raw.add("error", f"connect failed: {e}")
            self.notify(str(e), title="Connection failed", severity="error", timeout=10)
            return
        self.connected = True
        self._status_extra = ""
        await self._build_gauges()
        self._render_vehicle()
        self._render_chassis()
        self.poll_worker()
        self.diag_worker()
        self.on_connected()

    def on_worker_state_changed(self, event: Worker.StateChanged) -> None:
        """Workers run with exit_on_error=False; surface failures instead of crashing."""
        if event.state == WorkerState.ERROR:
            err = event.worker.error
            msg = f"{type(err).__name__}: {err}"
            self.scanner.raw.add("error", f"{event.worker.name}: {msg}")
            self.notify(msg, title="Unexpected error (see console)", severity="error", timeout=8)

    def on_connected(self) -> None:
        """Hook for subclasses / phase-2 features."""

    ADAPTER_WORKER_GROUPS = ("poll", "diag", "bmw", "connect")

    def action_reconnect(self) -> None:
        self.connected = False
        # Cancel everything that talks to the adapter and *wait* for it to
        # finish before closing: a worker still inside a command would
        # otherwise keep the session lock and read the old link's bytes.
        stopping = [
            w for w in self.workers if w.group in self.ADAPTER_WORKER_GROUPS and not w.is_finished
        ]
        for w in stopping:
            w.cancel()

        async def _go() -> None:
            for w in stopping:
                with contextlib.suppress(Exception, asyncio.CancelledError):
                    async with asyncio.timeout(5.0):
                        await w.wait()
            with contextlib.suppress(Exception):
                await self.scanner.session.close()
            self.connect_worker()

        self.run_worker(_go(), group="reconnect", exclusive=True)

    async def _build_gauges(self) -> None:
        grid = self.query_one("#gauges", Grid)
        await grid.remove_children()  # must finish before re-mounting the same ids
        self._gauges = {p: Gauge(p) for p in self.scanner.gauge_pids()}
        await grid.mount_all(self._gauges.values())
        lt = self.query_one("#live-table", DataTable)
        lt.clear()
        self._table_rows = set()
        for p in self.scanner.table_pids():
            lt.add_row(f"{p:02X}", PIDS[p].name, "—", "", "", key=f"{p:02x}")
            self._table_rows.add(p)

    # -- live polling --------------------------------------------------------
    @work(exclusive=True, exit_on_error=False, group="poll")
    async def poll_worker(self) -> None:
        quiet_raw.set(True)  # tag this task's traffic so the console can filter it
        gauges = list(self._gauges)
        table = sorted(self._table_rows)
        cycle = 0
        t_last = time.perf_counter()
        errors = 0
        while True:
            if self.paused or not self.connected:
                await asyncio.sleep(0.2)
                continue
            pids = list(gauges)
            if cycle % TABLE_REFRESH_EVERY == 0:
                pids += table
            try:
                values = await self.scanner.read_live(pids)
                errors = 0
            except TransportError as e:
                errors += 1
                for g in self._gauges.values():
                    g.mark_stale()
                if self.scanner.transport.closed or errors >= 5:
                    self.connected = False
                    self._status_extra = f"CONNECTION LOST: {e} (ctrl+r reconnects)"
                    return
                await asyncio.sleep(0.5)
                continue
            except Exception as e:  # unexpected data must never kill the live view
                self.scanner.raw.add("error", f"live poll: {type(e).__name__}: {e}")
                await asyncio.sleep(0.5)
                continue
            self._apply_values(values)
            cycle += 1
            now = time.perf_counter()
            dt = now - t_last
            t_last = now
            if dt > 0:
                hz = 1 / dt
                self._poll_hz = hz if not self._poll_hz else self._poll_hz * 0.8 + hz * 0.2
            # yield so queued user commands (DTC read etc.) get the adapter promptly
            await asyncio.sleep(0.01)

    def _apply_values(self, values: list) -> None:
        lt = self.query_one("#live-table", DataTable)
        seen: set[int] = set()
        for v in values:
            if v.pid in seen:  # several ECUs answering the same PID: show first
                continue
            seen.add(v.pid)
            g = self._gauges.get(v.pid)
            if g is not None:
                g.update_value(v)
            elif v.pid in self._table_rows:
                key = f"{v.pid:02x}"
                lt.update_cell(key, "val", v.display())
                lt.update_cell(key, "raw", v.raw.hex(" ").upper())
                lt.update_cell(key, "ecu", f"{v.ecu:03X}" if v.ecu is not None else "?")

    def action_toggle_poll(self) -> None:
        self.paused = not self.paused
        self.notify("Live data paused" if self.paused else "Live data running")

    # -- diagnostics ---------------------------------------------------------
    def action_read_dtcs(self) -> None:
        if not self.connected:
            self.notify("Not connected", severity="warning")
            return
        self.diag_worker()

    @work(exclusive=True, exit_on_error=False, group="diag")
    async def diag_worker(self) -> None:
        summary = self.query_one("#dtc-summary", Static)
        summary.update("Reading trouble codes, readiness and freeze frame …")
        try:
            res = await self.scanner.full_scan()
        except (TransportError, BlockedCommand) as e:
            summary.update(f"[red]Error: {e}[/red]")
            return
        self.dtcs = res.dtcs
        self._render_dtcs()
        rt = self.query_one("#ready-table", DataTable)
        rt.clear()
        for ecu, r in res.readiness.items():
            rt.add_row(
                f"{ecu:03X}",
                Text("MIL (check engine light)", style="bold"),
                Text("ON" if r.mil_on else "off", style="bold red" if r.mil_on else "green"),
            )
            for m in r.monitors:
                style = "dim" if not m.supported else ("green" if m.complete else "yellow")
                rt.add_row("", m.name, Text(m.text, style=style))
        ft = self.query_one("#ff-table", DataTable)
        ft.clear()
        if not res.freeze:
            ft.add_row("", "No freeze frame stored", "")
        for f in res.freeze:
            ecu_s = f"{f.ecu:03X}" if f.ecu is not None else "?"
            ft.add_row("", Text(f"Triggered by {f.dtc} (ECU {ecu_s})", style="bold"), "")
            for v in f.values:
                ft.add_row(f"{v.pid:02X}", v.name, v.display())

    def _render_dtcs(self) -> None:
        dt = self.query_one("#dtc-table", DataTable)
        dt.clear()
        order = {"stored": 0, "pending": 1, "permanent": 2}
        for d in sorted(self.dtcs, key=lambda d: (order.get(d.status, 9), d.code)):
            text = Text(d.text, style="" if d.known else "dim italic")
            dt.add_row(
                Text(d.code, style="bold"),
                Text(d.status, style=STATUS_STYLE.get(d.status, "")),
                d.ecu,
                text,
            )
        n = {k: sum(1 for d in self.dtcs if d.status == k) for k in order}
        when = time.strftime("%H:%M:%S")
        if not self.dtcs:
            parts = ["[green]No trouble codes[/green]", f"read {when}"]
        else:
            parts = [
                f"[red]{n['stored']} stored[/red]",
                f"[yellow]{n['pending']} pending[/yellow]",
                f"[magenta]{n['permanent']} permanent[/magenta]",
                f"read {when}, saved to session log",
            ]
        if self.scanner.can_clear:
            parts.append("[dim]c = clear[/dim]")
        self.query_one("#dtc-summary", Static).update(" · ".join(parts))

    def action_clear_dtcs(self) -> None:
        if not self.connected:
            self.notify("Not connected", severity="warning")
            return
        if not self.scanner.can_clear:
            self.push_screen(
                MessageScreen(
                    "Clearing blocked",
                    "Clearing trouble codes against a real adapter is disabled.\n\n"
                    "Start the program with --allow-clear-dtc if you deliberately want\n"
                    "to be able to send mode 04 to the car.",
                )
            )
            return
        n = sum(1 for d in self.dtcs if d.status in ("stored", "pending"))

        def _done(ok: bool | None) -> None:
            if ok:
                self.clear_worker()

        self.push_screen(ConfirmClearScreen(mock=self.scanner.is_mock, count=n), _done)

    @work(exclusive=True, exit_on_error=False, group="diag")
    async def clear_worker(self) -> None:
        try:
            ok = await self.scanner.clear_dtcs()
        except BlockedCommand as e:
            self.notify(str(e), title="Blocked by safety guard", severity="error")
            return
        except TransportError as e:
            self.notify(str(e), title="Error", severity="error")
            return
        where = "MOCK" if self.scanner.is_mock else "car"
        if ok:
            self.notify(f"{where}: mode 04 confirmed (44). Codes cleared.", title="Cleared")
        else:
            self.notify(f"{where}: no positive response to mode 04", severity="warning")
        self.diag_worker()

    # -- BMW -----------------------------------------------------------------
    def _render_chassis(self) -> None:
        ch = self.scanner.chassis
        lines = [f"[b]Chassis:[/b] {ch.summary()}"]
        for w in ch.banner_warnings():
            lines.append(f"[b red]⚠ {w}[/b red]")
        self.query_one("#bmw-chassis", Static).update("\n".join(lines))
        if ch.pre_2007:
            self.notify(
                "Pre-03/2007 E-series: modules are on K-line — only engine OBD-II will work.",
                title="BMW modules not reachable",
                severity="warning",
                timeout=12,
            )
        elif ch.g_series:
            self.notify(
                "G-series: module access expected to be limited (DoIP).",
                title="BMW G-series",
                severity="warning",
                timeout=12,
            )

    def action_bmw_scan(self, full: bool) -> None:
        if not self.connected:
            self.notify("Not connected", severity="warning")
            return
        self.action_tab("tab-bmw")
        self.bmw_scan_worker(full)

    def action_bmw_dtcs(self) -> None:
        if not self.connected:
            self.notify("Not connected", severity="warning")
            return
        if not self.scanner.bmw_modules:
            self.notify("Scan modules first (s)", severity="warning")
            return
        self.action_tab("tab-bmw")
        self.bmw_dtc_worker()

    def _bmw_progress(self, text: str) -> None:
        self.query_one("#bmw-progress", Static).update(text)

    @work(exclusive=True, exit_on_error=False, group="bmw")
    async def bmw_scan_worker(self, full: bool) -> None:
        was_paused, self.paused = self.paused, True
        mt = self.query_one("#bmw-mod-table", DataTable)
        mt.clear()

        def prog(i: int, n: int, p: object) -> None:
            self._bmw_progress(f"Scanning {i}/{n} …")

        try:
            probes = await self.scanner.bmw_scan(full=full, progress=prog)
        except (TransportError, BlockedCommand) as e:
            self._bmw_progress(f"[red]Error: {e}[/red]")
            return
        finally:
            self.paused = was_paused
        for p in probes:
            if not p.present:
                continue
            mt.add_row(
                f"{p.addr:02X}",
                "" if p.verified else UNVERIFIED_MARK,
                short_module_name(p.name),
                p.short,
                "",
                "",
                "",
                key=f"{p.addr:02X}",
            )
        n = len(self.scanner.bmw_modules)
        self._bmw_progress(
            f"{n} module(s) answered out of {len(probes)} addresses. "
            "Press [b]m[/b] for fault memory."
            if n
            else "[yellow]No modules answered on D-CAN (car before 03/2007? ignition on?)[/yellow]"
        )

    @work(exclusive=True, exit_on_error=False, group="bmw")
    async def bmw_dtc_worker(self) -> None:
        was_paused, self.paused = self.paused, True
        bt = self.query_one("#bmw-dtc-table", DataTable)
        bt.clear()

        def prog(i: int, n: int, m: object) -> None:
            self._bmw_progress(f"Reading fault memory {i}/{n} …")

        try:
            mods = await self.scanner.bmw_read_dtcs(progress=prog)
        except (TransportError, BlockedCommand) as e:
            self._bmw_progress(f"[red]Error: {e}[/red]")
            return
        finally:
            self.paused = was_paused
        total = 0
        mt = self.query_one("#bmw-mod-table", DataTable)
        for m in mods:
            # per-module summary in the module table: dialect, DTC count, error
            with contextlib.suppress(Exception):  # row may be gone after a rescan
                key = f"{m.addr:02X}"
                mt.update_cell(key, "dialect", m.dialect)
                mt.update_cell(key, "dtcs", "—" if m.error else str(len(m.dtcs)))
                mt.update_cell(key, "error", Text(m.error or "", style="red"))
            mark = "" if m.verified else UNVERIFIED_MARK
            module = f"{m.addr:02X} {module_abbrev(m.name)}"
            if m.error:
                bt.add_row(
                    mark, module, "—", Text("error", style="red"), Text(m.error, style="red")
                )
                continue
            if not m.dtcs:
                bt.add_row(mark, module, "—", Text("no faults", style="green"), "")
            for d in m.dtcs:
                total += 1
                user = self.scanner.dtc_texts.lookup(m.addr, d.code_hex)
                bt.add_row(
                    mark,
                    module,
                    Text(d.code_hex, style="bold"),
                    uds_status_short(d.status, m.dialect),
                    Text(user) if user else Text(d.raw.hex(" ").upper(), style="dim"),
                )
        self._bmw_progress(
            f"{total} trouble code(s) in {len(mods)} module(s) — saved to session log"
        )

    # -- vehicle -------------------------------------------------------------
    def _render_vehicle(self) -> None:
        s = self.scanner
        v = s.vehicle
        lines = [
            "[b]Adapter[/b]",
            f"  Version:   {s.info.elm_version}",
            f"  Device:    {s.info.device_desc or '—'}",
            f"  Voltage:   {s.info.voltage}",
            f"  Protocol:  {s.info.protocol_name} (#{s.info.protocol})",
            "",
            "[b]Vehicle (OBD mode 09)[/b]",
            f"  VIN:       {v.vin or '— (not supported)'}",
        ]
        for c in v.calibration_ids:
            lines.append(f"  CALID:     {c}")
        for ecu, name in v.ecu_names.items():
            lines.append(f"  ECU {ecu:03X}:   {name}")
        lines += ["", "[b]Supported mode 01 PIDs (cached)[/b]"]
        for ecu, pids in s.obd.supported.items():
            lines.append(f"  {ecu:03X}: " + " ".join(f"{p:02X}" for p in sorted(pids)))
        self.query_one("#vehicle-info", Static).update("\n".join(lines))

    # -- logs ----------------------------------------------------------------
    @on(TabbedContent.TabActivated)
    def _tab_changed(self, event: TabbedContent.TabActivated) -> None:
        if event.pane.id == "tab-logs":
            self.run_worker(self._refresh_logs(), group="logs", exclusive=True)

    async def _refresh_logs(self) -> None:
        lv = self.query_one("#log-list", ListView)
        await lv.clear()
        self._log_paths = list_sessions(self.scanner.log_dir)[:200]
        items = []
        for p in self._log_paths:
            summ = self._summary_cache.get(p)
            # the current session is still growing; others are cached by mtime
            try:
                mtime = p.stat().st_mtime
                if summ is None or summ[0] != mtime:
                    summ = (mtime, summarize(read_session(p)))
                    self._summary_cache[p] = summ
                text = summ[1]
            except OSError:
                text = "(unreadable)"
            label = Label(f"{p.stem.removeprefix('session-')}\n[dim]{text}[/dim]")
            items.append(ListItem(label))
        if not items:
            items.append(ListItem(Label("No sessions yet")))
        await lv.extend(items)
        if self._log_paths:
            lv.index = 0
            self._show_log(0)

    @on(ListView.Highlighted, "#log-list")
    def _log_selected(self, event: ListView.Highlighted) -> None:
        idx = event.list_view.index
        if idx is not None:
            self._show_log(idx)

    def _show_log(self, idx: int) -> None:
        if idx >= len(self._log_paths):
            return
        view = self.query_one("#log-view", RichLog)
        view.clear()
        path = self._log_paths[idx]
        view.write(Text(str(path), style="bold"))
        for rec in read_session(path):
            ts = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(rec.get("ts", 0)))
            view.write(Text(f"\n{ts}  {rec.get('type', '?')}", style="bold cyan"))
            for line in format_record(rec):
                view.write(line)

    async def on_unmount(self) -> None:
        with contextlib.suppress(Exception):
            await self.scanner.close()


def format_record(rec: dict) -> list[str]:
    t = rec.get("type")
    out: list[str] = []
    if t in ("dtc_snapshot",):
        dtcs = rec.get("dtcs", [])
        if not dtcs:
            out.append("  (no trouble codes)")
        for d in dtcs:
            out.append(f"  {d['code']}  {d['status']:<9} ECU {d['ecu']}  {d['text']}")
        return out
    if t in ("clear_dtc", "clear_dtc_request"):
        positive = rec.get("positive_response", "-")
        out.append(f"  mock={rec.get('mock')}  positive response={positive}")
        return out
    if t == "readiness":
        for ecu, r in rec.get("ecus", {}).items():
            out.append(
                f"  ECU {ecu}: MIL {'ON' if r['mil_on'] else 'off'}, "
                f"{r['dtc_count']} DTC(s), raw {r['raw']}"
            )
            for m in r["monitors"]:
                if m["supported"]:
                    out.append(
                        f"      {m['name']:<24} {'complete' if m['complete'] else 'INCOMPLETE'}"
                    )
        return out
    if t == "chassis":
        out.append(
            f"  {rec.get('table')} (choice {rec.get('choice')}), "
            f"model year {rec.get('model_years') or 'unknown'}"
        )
        for n in rec.get("notes", []):
            out.append(f"    {n}")
        return out
    if t == "bmw_scan":
        for m in rec.get("present", []):
            out.append(f"  0x{m['addr']}  {m['name']:<44} {m['response']}")
        return out or ["  (no modules answered)"]
    if t == "bmw_dtcs":
        for m in rec.get("modules", []):
            n = "—" if m.get("error") else f"{len(m['dtcs'])} DTC(s)"
            err = f"  error: {m['error']}" if m.get("error") else ""
            out.append(f"  0x{m['addr']} {m['name']} [{m['dialect']}] {n}{err}")
            for d in m["dtcs"]:
                out.append(
                    f"      {d['code']}  status {d['status']} ({d['status_text']})  "
                    f"raw {d['raw']}  — "
                    + (
                        f"text (your file): {d['user_text']}"
                        if d.get("user_text")
                        else "text UNVERIFIED"
                    )
                )
        return out
    if t == "freeze_frame":
        for f in rec.get("frames", []):
            out.append(f"  triggered by {f['dtc']} (ECU {f['ecu']})")
            for v in f["values"]:
                out.append(f"    {v['pid']}  {v['name']:<32} {v['value']:<18} [{v['raw']}]")
        return out
    for k, v in rec.items():
        if k in ("ts", "type"):
            continue
        out.append(f"  {k}: {v}")
    return out


def stub_text(short: bool = False) -> str:
    from carly_scanner.profiles.bmw.stubs import NOT_IMPLEMENTED, STUBS

    if short:
        return f"Write functions ({len(STUBS)}): [red]not implemented[/red]"
    lines = [f"✖ {label}" for label in STUBS.values()]
    return "\n".join(lines) + f"\n[red]All: {NOT_IMPLEMENTED}[/red]"
