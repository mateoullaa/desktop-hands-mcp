"""Core safety state (pure logic): STOPPED flag file, run window, step counter + latch.

Contract: docs/spec-safety.md, "Run window and step limit" and "STOPPED". The clock is injected so
tests never sleep.
"""

from __future__ import annotations

import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

STOPPED_PATH = Path.home() / ".desktop-hands" / "STOPPED"
STEP_LIMIT = 40
RUN_IDLE_SECONDS = 120.0

REFUSE_STOPPED = "STOPPED, ask Mateo"
REFUSE_LIMIT = f"step limit reached ({STEP_LIMIT}), reconnect via /mcp"


class StopFlag:
    """`~/.desktop-hands/STOPPED`. Survives restarts and blocks every tool.

    There is deliberately no clear(): only Mateo resets it, by deleting the file. The file is
    the source of truth (Mateo, 2026-11-26): deleting it unlocks this process too, with no
    reconnect. Memory holds the latch only when the file could not be written (fail closed).
    """

    def __init__(self, path: Path = STOPPED_PATH) -> None:
        self.path = Path(path)
        self._set_in_memory = False

    def is_set(self) -> bool:
        if self._set_in_memory:
            return True
        try:
            os.stat(self.path)
            return True
        except FileNotFoundError:
            return False
        except OSError:
            return True  # can't tell: fail closed

    def set(self, reason: str) -> None:
        """Latch STOPPED. `reason` must be technical ("hotkey", "takeover"), never screen content.

        If the write fails, the in-memory latch keeps this process stopped (until a restart),
        and the write error is raised for the caller to log.
        """
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
            self.path.write_text(f"{stamp} {reason}\n", encoding="utf-8")
        except BaseException:
            self._set_in_memory = True
            raise


class RunState:
    """Run window and step limit. In memory only: a new instance (server restart) is unlatched.

    A run starts with the first action call and ends `idle_seconds` after the last one; a run that
    ends normally resets the counter. Reaching `limit` latches until restart, and the latch never
    clears on idle, so waiting out the run window cannot buy more steps.
    """

    def __init__(self, clock: Callable[[], float] = time.monotonic, limit: int = STEP_LIMIT,
                 idle_seconds: float = RUN_IDLE_SECONDS) -> None:
        self._clock = clock
        self.limit = limit
        self.idle_seconds = idle_seconds
        self._last_action: float | None = None
        self._steps = 0
        self.latched = False
        self.run_id = 0  # increments when a new run starts (the clipboard rule is per run)

    def run_active(self) -> bool:
        """True from the first action call until `idle_seconds` after the last one."""
        if self._last_action is None:
            return False
        return self._clock() - self._last_action < self.idle_seconds

    @property
    def steps(self) -> int:
        """Steps counted in the current run (0 once the run has ended)."""
        return self._steps if self.run_active() else 0

    def count_step(self) -> tuple[int, int] | str:
        """Guard rules 3 and 4: refuse if latched, else count the step and start/extend the run.

        Returns `(step, steps_left)` or the refusal string. The `limit`-th step is allowed and
        latches, so every later call is refused.
        """
        if self.latched:
            return REFUSE_LIMIT
        if not self.run_active():
            self._steps = 0
            self.run_id += 1
        self._steps += 1
        self._last_action = self._clock()
        if self._steps == self.limit:
            self.latched = True
        return self._steps, self.limit - self._steps
