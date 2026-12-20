"""Optional user-supplied BMW fault code texts.

The program ships no BMW fault texts (they would be unverifiable). A user who
has confirmed texts — e.g. from ISTA or the Carly app for *their* car — can put
them in ``~/.config/carly_scanner/bmw_dtc_texts.json`` (``$XDG_CONFIG_HOME``
is respected)::

    {
      "global":  {"2A8F": "text for this code in any module"},
      "modules": {"12": {"2A8F": "text for this code in module 0x12 only"}}
    }

Module-specific texts win over global ones. Codes and addresses are hex,
case-insensitive, with or without ``0x`` and spaces. A code without a text
keeps being shown as hex. An empty template ships as
``carly_scanner/data/bmw_dtc_texts.json``.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

FILE_NAME = "bmw_dtc_texts.json"


def default_path() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return Path(base) / "carly_scanner" / FILE_NAME


def _hex_key(k: object) -> str:
    s = str(k).strip().upper().replace(" ", "")
    if s.startswith("0X"):
        s = s[2:]
    int(s, 16)  # validate
    return s


@dataclass
class DtcTexts:
    global_: dict[str, str] = field(default_factory=dict)
    modules: dict[int, dict[str, str]] = field(default_factory=dict)
    path: Path | None = None
    error: str | None = None  # why the file was ignored, if it was

    def __len__(self) -> int:
        return len(self.global_) + sum(len(v) for v in self.modules.values())

    def lookup(self, addr: int, code_hex: str) -> str | None:
        code = code_hex.upper()
        mod = self.modules.get(addr, {})
        return mod.get(code) or self.global_.get(code)

    @classmethod
    def parse(cls, data: object, path: Path | None = None) -> DtcTexts:
        if not isinstance(data, dict):
            raise ValueError("top level must be an object with 'global' / 'modules'")
        out = cls(path=path)
        g = data.get("global", {})
        m = data.get("modules", {})
        if not isinstance(g, dict) or not isinstance(m, dict):
            raise ValueError("'global' and 'modules' must be objects")
        for code, text in g.items():
            out.global_[_hex_key(code)] = str(text)
        for addr, codes in m.items():
            if not isinstance(codes, dict):
                raise ValueError(f"modules[{addr!r}] must be an object of code → text")
            a = int(_hex_key(addr), 16)
            out.modules[a] = {_hex_key(c): str(t) for c, t in codes.items()}
        return out


def load(path: Path | None = None) -> DtcTexts:
    """Load the user file. A missing file gives empty texts; a broken file
    gives empty texts with ``error`` set (never raises)."""
    p = path or default_path()
    if not p.exists():
        return DtcTexts(path=p)
    try:
        return DtcTexts.parse(json.loads(p.read_text(encoding="utf-8")), p)
    except (OSError, ValueError) as e:  # JSONDecodeError is a ValueError
        return DtcTexts(path=p, error=f"{p}: {e}")
