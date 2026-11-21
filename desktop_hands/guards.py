"""Guard pipeline. Pure logic: every check is injected, so tests drive it with fakes.

Contract: docs/spec-safety.md, "Guard order". Every action tool goes through `Guards.action`;
every read-only tool calls `Guards.read_only` first.
"""

from __future__ import annotations

from typing import Callable

from desktop_hands.state import REFUSE_STOPPED, RunState, StopFlag

Check = Callable[..., "str | None"]  # returns a refusal string, or None to pass


class Refused(Exception):
    """A guard said no. `str(exc)` is the plain refusal string for Claude."""


class Guards:
    def __init__(self, stop: StopFlag, run: RunState, settings: Callable[[], str | None],
                 target_check: Check, focus: Check) -> None:
        # target_check (rule 5) and focus (rule 6) have no defaults on purpose: wiring an action
        # tool without them must not be possible.
        self.stop = stop
        self.run = run
        self.settings = settings
        self.target_check = target_check
        self.focus = focus

    def read_only(self) -> None:
        """Rule 1 for read-only tools (NO-CAPTURE is added in task 6)."""
        if self.stop.is_set():
            raise Refused(REFUSE_STOPPED)

    def action(self, target_window, act: Callable[[], dict]) -> dict:
        """Rules 1-6 in spec order, then `act()` (rule 7). The first failing rule refuses."""
        if self.stop.is_set():                                   # 1
            raise Refused(REFUSE_STOPPED)
        _refuse_if(self.settings())                              # 2
        counted = self.run.count_step()                          # 3 (latched) and 4 (count)
        if isinstance(counted, str):
            raise Refused(counted)
        step, steps_left = counted
        _refuse_if(self.target_check(target_window))             # 5
        _refuse_if(self.focus(target_window))                    # 6
        result = act()                                           # 7
        return {"ok": True, "step": step, "steps_left": steps_left, **result}


def _refuse_if(refusal: str | None) -> None:
    if refusal is not None:
        raise Refused(refusal)


def not_built_yet(rule: str) -> Check:
    """Fail-closed placeholder for a rule whose task hasn't landed yet."""
    def check(*_args) -> str:
        return f"{rule}: not implemented yet, refusing"
    return check
