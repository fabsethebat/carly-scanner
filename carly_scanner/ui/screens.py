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

    BINDINGS = [("escape", "cancel", "Annullér")]

    def __init__(self, *, mock: bool, count: int) -> None:
        super().__init__()
        self.mock = mock
        self.count = count

    def compose(self) -> ComposeResult:
        target = "MOCK-adapteren (simuleret bil)" if self.mock else "den RIGTIGE bil"
        with Vertical(id="dlg"):
            yield Label("Ryd fejlkoder (OBD mode 04)?", classes="title")
            yield Static(
                f"Sender mode 04 til {target}.\n\n"
                f"• {self.count} kode(r) slettes fra motorstyringens fejlhukommelse\n"
                "• Freeze frame og readiness-monitorer nulstilles (bilen skal køre\n"
                "  en køre-cyklus før den er klar til syn igen)\n"
                "• Permanente koder (0A) kan IKKE ryddes med mode 04\n\n"
                "Et snapshot af koderne gemmes i sessionsloggen før sletning."
            )
            with Horizontal():
                yield Button("Annullér", id="no", variant="primary")
                yield Button("Ryd koder", id="yes", variant="error")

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
    BINDINGS = [("escape", "close", "Luk"), ("enter", "close", "Luk")]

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
