"""An append-only record of every change to the twin, so a restart can rebuild exactly the same state.

The engine is deterministic: the same scenario and the same sequence of disruptions and commits always give
the same plans. So the journal stores *what happened* (a few hundred bytes per event) and not the plans.
This is event sourcing. Lines are JSON, one per record:

    {"op": "scenario", "network": "india", "trains": 400, "seed": 1}
    {"op": "disrupt",  "at": 134000, "close": {"KOTA-RTM": 2400}, "note": "signal failure", "source": "feed"}
    {"op": "commit",   "method": "reroute", "frozen": 134900}
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from threading import Lock

VERSION = 1


class Journal:
    def __init__(self, path: Path | None):
        self.path, self._lock = path, Lock()
        if path:
            path.parent.mkdir(parents=True, exist_ok=True)

    def read(self) -> list[dict]:
        if not self.path or not self.path.exists():
            return []
        out = []
        with self.path.open(encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    try:
                        out.append(json.loads(line))
                    except json.JSONDecodeError:
                        break  # a torn last line after a crash: keep everything before it
        return out

    def start(self, scenario: dict) -> None:
        """Begins a new history, keeping the old file as `.old` so nothing is lost by accident."""
        if not self.path:
            return
        with self._lock:
            if self.path.exists() and self.path.stat().st_size:
                os.replace(self.path, self.path.with_suffix(".old"))
            self._write({"op": "scenario", "v": VERSION, **scenario}, "w")

    def append(self, record: dict) -> None:
        if self.path:
            with self._lock:
                self._write(record, "a")

    def discard(self) -> None:
        """Sets aside a journal that can no longer be replayed."""
        if self.path and self.path.exists():
            os.replace(self.path, self.path.with_suffix(".bad"))

    def _write(self, record: dict, mode: str) -> None:
        with self.path.open(mode, encoding="utf-8") as f:
            f.write(json.dumps(record, separators=(",", ":")) + "\n")
            f.flush()
            os.fsync(f.fileno())
