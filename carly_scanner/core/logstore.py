"""Session log persistence: one JSON-lines file per connection session.

Each line is ``{"ts": ..., "type": ..., ...}``. Types: ``session_start``,
``vehicle_info``, ``dtc_snapshot``, ``freeze_frame``, ``readiness``,
``bmw_scan``, ``bmw_dtcs``, ``clear_dtc``, ``note``, ``session_end``.
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import asdict, is_dataclass
from pathlib import Path
from typing import Any


def default_log_dir() -> Path:
    base = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    return Path(base) / "carly_scanner" / "sessions"


def _jsonable(o: Any) -> Any:
    if is_dataclass(o) and not isinstance(o, type):
        return _jsonable(asdict(o))
    if isinstance(o, bytes):
        return o.hex(" ").upper()
    if isinstance(o, dict):
        return {str(k): _jsonable(v) for k, v in o.items()}
    if isinstance(o, list | tuple | set):
        return [_jsonable(v) for v in o]
    return o


class SessionLog:
    def __init__(self, directory: Path | None = None, *, transport: str = "?") -> None:
        self.dir = Path(directory) if directory else default_log_dir()
        self.dir.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        self.path = self.dir / f"session-{stamp}-{transport}.jsonl"
        n = 1
        while self.path.exists():
            self.path = self.dir / f"session-{stamp}-{transport}-{n}.jsonl"
            n += 1
        self.write("session_start", transport=transport)

    def write(self, type_: str, **data: Any) -> None:
        rec = {"ts": time.time(), "type": type_, **_jsonable(data)}
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def list_sessions(directory: Path | None = None) -> list[Path]:
    d = Path(directory) if directory else default_log_dir()
    if not d.exists():
        return []
    return sorted(d.glob("session-*.jsonl"), reverse=True)


def read_session(path: Path) -> list[dict[str, Any]]:
    out = []
    with path.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                out.append({"type": "corrupt", "raw": line})
    return out


def summarize(records: list[dict[str, Any]]) -> str:
    types: dict[str, int] = {}
    for r in records:
        types[r.get("type", "?")] = types.get(r.get("type", "?"), 0) + 1
    return ", ".join(f"{k}×{v}" for k, v in types.items() if k not in ("session_start",))
