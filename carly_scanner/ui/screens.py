"""Modal screens."""

from __future__ import annotations

from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Label, Static


class ConfirmClearScreen(ModalScreen[bool]):
    """Explicit user confirmation before sending OBD mode 04."""

    DEFAULT_CSS = """
    ConfirmClearScreen { align: center middle; }
    #dlg {
        width: 72; height: auto; padding: 1 2;
        border: thick $error; background: $surface;
    }
    #dlg .title { text-style: bold; color: $error; margin-bottom: 1; }
    #dlg Horizontal { height: auto; margin-top: 1; align-horizontal: right; }
    #dlg Button { margin-left: 2; }
    """

    BINDINGS = [("escape", "cancel", "Cancel")]

    def __init__(self, *, mock: bool, count: int) -> None:
        super().__init__()
        self.mock = mock
        self.count = count

    def compose(self) -> ComposeResult:
        target = "the MOCK adapter (simulated car)" if self.mock else "the REAL car"
        with Vertical(id="dlg"):
            yield Label("Clear trouble codes (OBD mode 04)?", classes="title")
            yield Static(
                f"Sends mode 04 to {target}.\n\n"
                f"• {self.count} code(s) will be erased from the engine ECU's fault memory\n"
                "• Freeze frame and readiness monitors are reset (the car must complete\n"
                "  a drive cycle before it is ready for inspection again)\n"
                "• Permanent codes (0A) can NOT be cleared with mode 04\n\n"
                "A snapshot of the codes is saved to the session log before clearing."
            )
            with Horizontal():
                yield Button("Cancel", id="no", variant="primary")
                yield Button("Clear codes", id="yes", variant="error")

    def on_mount(self) -> None:
        self.query_one("#no", Button).focus()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        self.dismiss(event.button.id == "yes")

    def action_cancel(self) -> None:
        self.dismiss(False)


class MessageScreen(ModalScreen[None]):
    DEFAULT_CSS = """
    MessageScreen { align: center middle; }
    #msg { width: 72; height: auto; padding: 1 2; border: thick $warning; background: $surface; }
    #msg .title { text-style: bold; margin-bottom: 1; }
    #msg Button { margin-top: 1; }
    """
    BINDINGS = [("escape", "close", "Close"), ("enter", "close", "Close")]

    def __init__(self, title: str, body: str) -> None:
        super().__init__()
        self.title_text = title
        self.body = body

    def compose(self) -> ComposeResult:
        with Vertical(id="msg"):
            yield Label(self.title_text, classes="title")
            yield Static(self.body)
            yield Button("OK", id="ok")

    def on_button_pressed(self, _event: Button.Pressed) -> None:
        self.dismiss(None)

    def action_close(self) -> None:
        self.dismiss(None)
