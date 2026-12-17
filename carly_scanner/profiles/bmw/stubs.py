"""Write-type BMW functions — deliberately NOT implemented.

Each of these would need writes (UDS 0x2E / 0x31 / 0x27 or KWP equivalents),
which the safety guard refuses. They exist only so the UI can show what is
planned and why it is unavailable.
"""

from __future__ import annotations

NOT_IMPLEMENTED = "IKKE IMPLEMENTERET — kræver test + backup"


class NotImplementedWrite(NotImplementedError):
    pass


STUBS = {
    "cbs_reset": "Service/CBS-reset (olie, bremser, mikrofilter …)",
    "coding_write": "Kodning (skriv FA/VO/kodedata)",
    "coding_backup": "Backup af kodedata (læsning — kræver BMW-data for at fortolke)",
    "adaptation_reset": "Nulstil adaptioner",
}


def _stub(name: str) -> None:
    raise NotImplementedWrite(f"{STUBS[name]}: {NOT_IMPLEMENTED}")


def cbs_reset(*_args: object) -> None:
    _stub("cbs_reset")


def coding_write(*_args: object) -> None:
    _stub("coding_write")


def coding_backup(*_args: object) -> None:
    _stub("coding_backup")


def adaptation_reset(*_args: object) -> None:
    _stub("adaptation_reset")
