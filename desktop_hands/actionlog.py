"""Action log: one JSON file (plus one screenshot when allowed) per action call.

Contract: docs/spec-safety.md, "Action log". Lives at ~/.desktop-hands/logs/<date>/, outside the
repo and OneDrive. NO-CAPTURE applies: the caller passes no image while one is visible. Entries
hold no window titles. A failed write is logged to stderr and never fails the action: the input
has already been sent, and the log is an audit trail, not a safety control.
"""

from __future__ import annotations

import json
import logging
import threading
from datetime import datetime
from pathlib import Path
from typing import Callable

log = logging.getLogger("desktop_hands")

LOG_ROOT = Path.home() / ".desktop-hands" / "logs"


class ActionLog:
    def __init__(self, root: Path = LOG_ROOT,
                 now: Callable[[], datetime] = datetime.now) -> None:
        self.root = Path(root)
        self.now = now
        self._n = 0
        self._lock = threading.Lock()

    def write(self, entry: dict, png: bytes | None = None) -> Path | None:
        """Returns the JSON path, or None if the write failed."""
        with self._lock:
            self._n += 1
            n = self._n
        try:
            stamp = self.now()
            folder = self.root / stamp.strftime("%Y-%m-%d")
            stem = f"{stamp.strftime('%H%M%S')}-{n:04d}-{entry.get('tool', 'action')}"
            record = {"time": stamp.isoformat(timespec="milliseconds"), **entry,
                      "image": f"{stem}.png" if png else None}
            # Serialize first: if the entry can't encode, no orphan image is left behind.
            data = json.dumps(record, ensure_ascii=False, indent=1, default=repr).encode(
                "utf-8", errors="backslashreplace")
            folder.mkdir(parents=True, exist_ok=True)
            if png:
                (folder / f"{stem}.png").write_bytes(png)
            path = folder / f"{stem}.json"
            path.write_bytes(data)
            return path
        except Exception as exc:  # OSError, or text that can't encode: never fail the action
            log.error("action log write failed: %s", type(exc).__name__)
            return None
