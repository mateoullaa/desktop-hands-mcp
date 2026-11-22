"""Guard pipeline. Pure logic: every check is injected, so tests drive it with fakes.

Contract: docs/spec-safety.md, "Guard order". Every action tool goes through `Guards.action`;
every read-only tool calls `Guards.read_only` first.
"""

from __future__ import annotations

from typing import Callable

from desktop_hands.state import REFUSE_LIMIT, REFUSE_STOPPED, RunState, StopFlag

Check = Callable[..., "str | None"]  # returns a refusal string, or None to pass


class Refused(Exception):
    """A guard said no. `str(exc)` is the plain refusal string for Claude."""


class Guards:
    def __init__(self, stop: StopFlag, run: RunState, *, settings: Check, target_check: Check,
                 focus: Check, no_capture: Check, before_act: Callable[[], None]) -> None:
        # No defaults on purpose: wiring a tool without one of these checks must not be possible.
        # before_act runs right before every act (it makes older screenshot ids stale).
        self.stop = stop
        self.run = run
        self.settings = settings
        self.target_check = target_check
        self.focus = focus
        self.no_capture = no_capture
        self.before_act = before_act

    def read_only(self, captures: bool = False) -> None:
        """Rule 1, plus the NO-CAPTURE refusal for tools that return screen pixels."""
        if self.stop.is_set():
            raise Refused(REFUSE_STOPPED)
        if captures:
            _refuse_if(self.no_capture())

    def action(self, target_window, act: Callable, *, validate: Callable | None = None,
               prepare: Callable | None = None) -> dict:
        """Rules 1-6 in spec order, then `act()` (rule 7). The first failing rule refuses.

        Optional hooks, for the tool layer:
        - `validate()` runs after rule 3 and before the step is counted: bad arguments (a key
          off the allowlist, a stale screenshot_id) refuse without costing a step. Its return
          value is passed to `prepare` and `act`.
        - `prepare(ctx)` runs after rule 6 (the window is in front) and before anything is
          sent: e.g. the point under a click must be on the target window.
        """
        ctx = self._rules_1_to_4(validate)
        step, steps_left = ctx.pop("_counted")
        _refuse_if(self.target_check(target_window))             # 5
        _refuse_if(self.focus(target_window))                    # 6
        if prepare is not None:
            _refuse_if(prepare(ctx["value"]))
        self.before_act()
        result = act(ctx["value"]) if validate is not None else act()   # 7
        return {"ok": True, "step": step, "steps_left": steps_left, **result}

    def launch(self, act: Callable, *, validate: Callable) -> dict:
        """`launch_app` (target_window "new"): rules 1-4 only, since there is no window yet to
        check or focus. The app allowlist is `validate`'s job."""
        ctx = self._rules_1_to_4(validate)
        step, steps_left = ctx.pop("_counted")
        self.before_act()
        result = act(ctx["value"])
        return {"ok": True, "step": step, "steps_left": steps_left, **result}

    def _rules_1_to_4(self, validate: Callable | None) -> dict:
        if self.stop.is_set():                                   # 1
            raise Refused(REFUSE_STOPPED)
        _refuse_if(self.settings())                              # 2
        if self.run.latched:                                     # 3
            raise Refused(REFUSE_LIMIT)
        value = validate() if validate is not None else None    # arguments: no step yet
        counted = self.run.count_step()                          # 4 (count; re-checks 3)
        if isinstance(counted, str):
            raise Refused(counted)
        return {"value": value, "_counted": counted}


def _refuse_if(refusal: str | None) -> None:
    if refusal is not None:
        raise Refused(refusal)


def not_built_yet(rule: str) -> Check:
    """Fail-closed placeholder for a rule whose task hasn't landed yet."""
    def check(*_args) -> str:
        return f"{rule}: not implemented yet, refusing"
    return check
