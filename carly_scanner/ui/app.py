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

from carly_scanner.core.logstore import list_sessions, read_session, summarize
from carly_scanner.core.obd2 import PIDS
from carly_scanner.core.safety import BlockedCommand
from carly_scanner.core.session import RawEntry, quiet_raw
from carly_scanner.core.transport.base import TransportError
from carly_scanner.scanner import DtcView, Scanner
from carly_scanner.ui.screens import ConfirmClearScreen, MessageScreen
from carly_scanner.ui.widgets import Gauge

STATUS_STYLE = {"stored": "bold red", "pending": "yellow", "permanent": "magenta"}
RAW_STYLE = {
    "tx": "bold cyan",
    "rx": "green",
    "info": "dim",
    "error": "bold red",
    "blocked": "bold white on red",
}
TABLE_REFRESH_EVERY = 5  # live: non-gauge PIDs are refreshed every N cycles


class ScannerApp(App[None]):
    TITLE = "Carly Scanner"
    SUB_TITLE = "OBD-II · BMW D-CAN · read-only"

    CSS = """
    Screen { layout: vertical; }
    #status { height: 1; padding: 0 1; background: $panel; }
    #status.mock { background: $warning 30%; }
    #status.real { background: $success 25%; }
    #status.down { background: $error 40%; }
    TabbedContent { height: 1fr; }
    #gauges { grid-size: 4; grid-gutter: 0 1; height: auto; }
    #live-table { height: 1fr; }
    .pane-title { text-style: bold; color: $accent; padding: 0 1; }
    .hint { color: $text-muted; padding: 0 1; }
    #dtc-left { width: 3fr; }
    #dtc-right { width: 2fr; }
    #dtc-table { height: 1fr; }
    #ready-table { height: auto; max-height: 16; }
    #ff-table { height: 1fr; }
    #dtc-summary { padding: 0 1; height: auto; }
    #vehicle-info { padding: 0 1; height: auto; }
    #log-list { width: 46; border-right: solid $primary 30%; }
    #log-view { width: 1fr; }
    #console {
        height: 10; border-top: solid $primary 50%; background: $surface-darken-1;
    }
    #console.big { height: 24; }
    #console.hidden { display: none; }
    """

    BINDINGS = [
        Binding("r", "read_dtcs", "Læs koder"),
        Binding("c", "clear_dtcs", "Ryd koder"),
        Binding("p", "toggle_poll", "Pause/start live"),
        Binding("f2", "toggle_console", "Konsol str."),
        Binding("f3", "toggle_quiet", "Vis/skjul polling i konsol"),
        Binding("ctrl+l", "clear_console", "Ryd konsol", show=False),
        Binding("ctrl+r", "reconnect", "Genforbind", show=False),
        Binding("1", "tab('tab-live')", "Live", show=False),
        Binding("2", "tab('tab-dtc')", "Fejlkoder", show=False),
        Binding("3", "tab('tab-vehicle')", "Køretøj", show=False),
        Binding("4", "tab('tab-bmw')", "BMW", show=False),
        Binding("5", "tab('tab-logs')", "Logs", show=False),
        Binding("q", "quit", "Afslut"),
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
        self._status_extra = "forbinder…"

    # -- layout --------------------------------------------------------------
    def compose(self) -> ComposeResult:
        yield Header(show_clock=True)
        yield Static("", id="status")
        with TabbedContent(initial="tab-live"):
            with TabPane("1 Live", id="tab-live"):
                yield Grid(id="gauges")
                yield Label("Øvrige understøttede PIDs (opdateres hver 5. cyklus)", classes="hint")
                yield DataTable(id="live-table", cursor_type="row", zebra_stripes=True)
            with TabPane("2 Fejlkoder", id="tab-dtc"), Horizontal():
                with Vertical(id="dtc-left"):
                    yield Label("Fejlkoder (generisk OBD-II)", classes="pane-title")
                    yield DataTable(id="dtc-table", cursor_type="row", zebra_stripes=True)
                    yield Static("Tryk [b]r[/b] for at læse koder.", id="dtc-summary")
                with Vertical(id="dtc-right"):
                    yield Label("Readiness-monitorer", classes="pane-title")
                    yield DataTable(id="ready-table", cursor_type="none")
                    yield Label("Freeze frame", classes="pane-title")
                    yield DataTable(id="ff-table", cursor_type="none")
            with TabPane("3 Køretøj", id="tab-vehicle"), VerticalScroll():
                yield Static("Ikke forbundet.", id="vehicle-info")
            with TabPane("4 BMW", id="tab-bmw"):
                yield from self.compose_bmw()
            with TabPane("5 Logs", id="tab-logs"), Horizontal():
                yield ListView(id="log-list")
                yield RichLog(id="log-view", wrap=True, markup=False, highlight=False)
        yield RichLog(id="console", max_lines=3000, wrap=False, markup=False)
        yield Footer()

    def compose_bmw(self) -> ComposeResult:
        yield Static("BMW-modul i fase 2.", classes="hint")

    def on_mount(self) -> None:
        lt = self.query_one("#live-table", DataTable)
        lt.add_column("PID", key="pid", width=5)
        lt.add_column("Navn", key="name", width=36)
        lt.add_column("Værdi", key="val", width=26)
        lt.add_column("Rå", key="raw", width=14)
        lt.add_column("ECU", key="ecu", width=5)
        dt = self.query_one("#dtc-table", DataTable)
        dt.add_column("Kode", width=7)
        dt.add_column("Status", width=10)
        dt.add_column("ECU", width=5)
        dt.add_column("Betydning")
        rt = self.query_one("#ready-table", DataTable)
        rt.add_column("ECU", width=5)
        rt.add_column("Monitor", width=24)
        rt.add_column("Status", width=12)
        ft = self.query_one("#ff-table", DataTable)
        ft.add_column("PID", width=4)
        ft.add_column("Navn", width=30)
        ft.add_column("Værdi", width=18)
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

    def action_toggle_console(self) -> None:
        c = self.query_one("#console")
        if c.has_class("hidden"):
            c.remove_class("hidden")
        elif c.has_class("big"):
            c.remove_class("big")
            c.add_class("hidden")
        else:
            c.add_class("big")

    def action_toggle_quiet(self) -> None:
        self.show_poll_in_console = not self.show_poll_in_console
        self.notify(
            "Live-polling vises nu i konsollen"
            if self.show_poll_in_console
            else "Live-polling skjult i konsollen (fejl vises stadig)"
        )

    def action_clear_console(self) -> None:
        self.query_one("#console", RichLog).clear()

    def action_tab(self, tab: str) -> None:
        self.query_one(TabbedContent).active = tab

    # -- status --------------------------------------------------------------
    def _refresh_status(self) -> None:
        s = self.scanner
        st = self.query_one("#status", Static)
        st.set_classes("mock" if s.is_mock else "real")
        if not self.connected:
            st.add_class("down")
        mode = "MOCK (simuleret)" if s.is_mock else f"RIGTIG ADAPTER ({s.transport.name})"
        parts = [f"● {mode}"]
        i = s.info
        if self.connected:
            parts += [i.elm_version, i.protocol_name or "?", i.voltage]
            if s.vehicle.vin:
                parts.append(f"VIN {s.vehicle.vin}")
            if not self.paused and self._poll_hz:
                parts.append(f"live {self._poll_hz:.1f} Hz")
            elif self.paused:
                parts.append("live pauset")
            parts.append(f"{s.session.stats.last_latency * 1000:.0f} ms/kmd")
        if self._status_extra:
            parts.append(self._status_extra)
        st.update("  │  ".join(p for p in parts if p))

    # -- connection ----------------------------------------------------------
    @work(exclusive=True, group="connect")
    async def connect_worker(self) -> None:
        self._status_extra = "forbinder…"
        try:
            await self.scanner.connect()
        except (TransportError, BlockedCommand, Exception) as e:
            self.connected = False
            self._status_extra = f"FORBINDELSE FEJLEDE: {e}"
            self.scanner.raw.add("error", f"connect failed: {e}")
            self.notify(str(e), title="Forbindelse fejlede", severity="error", timeout=10)
            return
        self.connected = True
        self._status_extra = ""
        self._build_gauges()
        self._render_vehicle()
        self.poll_worker()
        self.diag_worker()
        self.on_connected()

    def on_connected(self) -> None:
        """Hook for subclasses / phase-2 features."""

    def action_reconnect(self) -> None:
        self.workers.cancel_group(self, "poll")
        self.connected = False

        async def _go() -> None:
            with contextlib.suppress(Exception):
                await self.scanner.session.close()
            self.connect_worker()

        self.run_worker(_go(), group="reconnect")

    def _build_gauges(self) -> None:
        grid = self.query_one("#gauges", Grid)
        grid.remove_children()
        self._gauges = {p: Gauge(p) for p in self.scanner.gauge_pids()}
        grid.mount_all(self._gauges.values())
        lt = self.query_one("#live-table", DataTable)
        lt.clear()
        self._table_rows = set()
        for p in self.scanner.table_pids():
            lt.add_row(f"{p:02X}", PIDS[p].name, "—", "", "", key=f"{p:02x}")
            self._table_rows.add(p)

    # -- live polling --------------------------------------------------------
    @work(exclusive=True, group="poll")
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
                    self._status_extra = f"FORBINDELSE TABT: {e} (ctrl+r genforbinder)"
                    return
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
        self.notify("Live-data pauset" if self.paused else "Live-data kører")

    # -- diagnostics ---------------------------------------------------------
    def action_read_dtcs(self) -> None:
        if not self.connected:
            self.notify("Ikke forbundet", severity="warning")
            return
        self.diag_worker()

    @work(exclusive=True, group="diag")
    async def diag_worker(self) -> None:
        summary = self.query_one("#dtc-summary", Static)
        summary.update("Læser fejlkoder, readiness og freeze frame …")
        try:
            res = await self.scanner.full_scan()
        except (TransportError, BlockedCommand) as e:
            summary.update(f"[red]Fejl: {e}[/red]")
            return
        self.dtcs = res.dtcs
        self._render_dtcs()
        rt = self.query_one("#ready-table", DataTable)
        rt.clear()
        for ecu, r in res.readiness.items():
            rt.add_row(
                f"{ecu:03X}",
                Text("MIL (motorlampe)", style="bold"),
                Text("TÆNDT" if r.mil_on else "slukket", style="bold red" if r.mil_on else "green"),
            )
            for m in r.monitors:
                style = "dim" if not m.supported else ("green" if m.complete else "yellow")
                rt.add_row("", m.name, Text(m.text, style=style))
        ft = self.query_one("#ff-table", DataTable)
        ft.clear()
        if not res.freeze:
            ft.add_row("", "Ingen freeze frame gemt", "")
        for f in res.freeze:
            ecu_s = f"{f.ecu:03X}" if f.ecu is not None else "?"
            ft.add_row("", Text(f"Udløst af {f.dtc} (ECU {ecu_s})", style="bold"), "")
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
            msg = f"[green]Ingen fejlkoder[/green] (læst {when})"
        else:
            msg = (
                f"[red]{n['stored']} stored[/red] · [yellow]{n['pending']} pending[/yellow] · "
                f"[magenta]{n['permanent']} permanent[/magenta]  (læst {when}) — "
                "snapshot gemt i sessionslog"
            )
        hint = "  [dim]c = ryd koder[/dim]" if self.scanner.can_clear else ""
        self.query_one("#dtc-summary", Static).update(msg + hint)

    def action_clear_dtcs(self) -> None:
        if not self.connected:
            self.notify("Ikke forbundet", severity="warning")
            return
        if not self.scanner.can_clear:
            self.push_screen(
                MessageScreen(
                    "Rydning blokeret",
                    "Rydning af fejlkoder mod en rigtig adapter er slået fra.\n\n"
                    "Start programmet med --allow-clear-dtc hvis du bevidst vil\n"
                    "kunne sende mode 04 til bilen.",
                )
            )
            return
        n = sum(1 for d in self.dtcs if d.status in ("stored", "pending"))

        def _done(ok: bool | None) -> None:
            if ok:
                self.clear_worker()

        self.push_screen(ConfirmClearScreen(mock=self.scanner.is_mock, count=n), _done)

    @work(exclusive=True, group="diag")
    async def clear_worker(self) -> None:
        try:
            ok = await self.scanner.clear_dtcs()
        except BlockedCommand as e:
            self.notify(str(e), title="Blokeret af sikkerhedsvagt", severity="error")
            return
        except TransportError as e:
            self.notify(str(e), title="Fejl", severity="error")
            return
        where = "MOCK" if self.scanner.is_mock else "bil"
        if ok:
            self.notify(f"{where}: mode 04 bekræftet (44). Koder ryddet.", title="Ryddet")
        else:
            self.notify(f"{where}: intet positivt svar på mode 04", severity="warning")
        self.diag_worker()

    # -- vehicle -------------------------------------------------------------
    def _render_vehicle(self) -> None:
        s = self.scanner
        v = s.vehicle
        lines = [
            "[b]Adapter[/b]",
            f"  Version:   {s.info.elm_version}",
            f"  Enhed:     {s.info.device_desc or '—'}",
            f"  Spænding:  {s.info.voltage}",
            f"  Protokol:  {s.info.protocol_name} (#{s.info.protocol})",
            "",
            "[b]Køretøj (OBD mode 09)[/b]",
            f"  VIN:       {v.vin or '— (ikke understøttet)'}",
        ]
        for c in v.calibration_ids:
            lines.append(f"  CALID:     {c}")
        for ecu, name in v.ecu_names.items():
            lines.append(f"  ECU {ecu:03X}:   {name}")
        lines += ["", "[b]Understøttede mode-01 PIDs (cachet)[/b]"]
        for ecu, pids in s.obd.supported.items():
            lines.append(f"  {ecu:03X}: " + " ".join(f"{p:02X}" for p in sorted(pids)))
        self.query_one("#vehicle-info", Static).update("\n".join(lines))

    # -- logs ----------------------------------------------------------------
    @on(TabbedContent.TabActivated)
    def _tab_changed(self, event: TabbedContent.TabActivated) -> None:
        if event.pane.id == "tab-logs":
            self._refresh_logs()

    def _refresh_logs(self) -> None:
        lv = self.query_one("#log-list", ListView)
        lv.clear()
        self._log_paths = list_sessions(self.scanner.log_dir)[:200]
        for p in self._log_paths:
            try:
                summ = summarize(read_session(p))
            except OSError:
                summ = "(kan ikke læses)"
            lv.append(ListItem(Label(f"{p.stem.removeprefix('session-')}\n[dim]{summ}[/dim]")))
        if not self._log_paths:
            lv.append(ListItem(Label("Ingen sessioner endnu")))

    @on(ListView.Highlighted, "#log-list")
    def _log_selected(self, event: ListView.Highlighted) -> None:
        idx = event.list_view.index
        if idx is None or idx >= len(self._log_paths):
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
            out.append("  (ingen fejlkoder)")
        for d in dtcs:
            out.append(f"  {d['code']}  {d['status']:<9} ECU {d['ecu']}  {d['text']}")
        return out
    if t in ("clear_dtc", "clear_dtc_request"):
        out.append(f"  mock={rec.get('mock')}  positivt svar={rec.get('positive_response', '-')}")
        return out
    if t == "freeze_frame":
        for f in rec.get("frames", []):
            out.append(f"  udløst af {f['dtc']} (ECU {f['ecu']})")
            for v in f["values"]:
                out.append(f"    {v['pid']}  {v['name']:<32} {v['value']:<18} [{v['raw']}]")
        return out
    for k, v in rec.items():
        if k in ("ts", "type"):
            continue
        out.append(f"  {k}: {v}")
    return out
