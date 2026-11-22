import json
import re

import pytest

from desktop_hands import settings_check
from desktop_hands.guards import Guards, Refused, not_built_yet
from desktop_hands.state import REFUSE_LIMIT, REFUSE_STOPPED, RunState, StopFlag
from tests.test_state import FakeClock


def make_guards(tmp_path, **overrides) -> Guards:
    """Guards where every check passes unless overridden."""
    checks = dict(settings=lambda: None, target_check=lambda w: None, focus=lambda w: None,
                  no_capture=lambda: None, before_act=lambda: None)
    checks.update(overrides)
    return Guards(StopFlag(tmp_path / "STOPPED"), RunState(FakeClock()), **checks)


class Rig:
    """Guards wired to recording fakes. Each name in `fail` makes that rule refuse."""

    def __init__(self, tmp_path, fail=()):
        self.calls: list[str] = []
        self.fail = set(fail)
        self.guards = make_guards(
            tmp_path, settings=self._settings, target_check=self._target, focus=self._focus,
            no_capture=self._no_capture, before_act=lambda: self.calls.append("before_act"))
        self.stop, self.run = self.guards.stop, self.guards.run
        if "stopped" in self.fail:
            self.stop.set("test")
        if "latched" in self.fail:
            for _ in range(self.run.limit):
                self.run.count_step()

    def _settings(self):
        self.calls.append("settings")
        return "settings check failed: X" if "settings" in self.fail else None

    def _target(self, w):
        self.calls.append(f"target:{w}")
        return "NO-INPUT: terminal" if "target" in self.fail else None

    def _focus(self, w):
        self.calls.append(f"focus:{w}")
        return "focus check failed: not foreground" if "focus" in self.fail else None

    def _no_capture(self):
        self.calls.append("no_capture")
        return "NO-CAPTURE: confidential window visible" if "no_capture" in self.fail else None

    def act(self):
        self.calls.append("act")
        return {"note": "done"}

    def action(self):
        return self.guards.action(7, self.act)


def test_all_pass_acts_once_and_reports_the_step(tmp_path):
    rig = Rig(tmp_path)
    assert rig.action() == {"ok": True, "step": 1, "steps_left": 39, "note": "done"}
    assert rig.calls == ["settings", "target:7", "focus:7", "before_act", "act"]


# (failing rules, expected refusal, calls made, steps counted)
ORDER = [
    ({"stopped", "settings", "latched", "target", "focus"}, REFUSE_STOPPED, [], None),
    ({"settings", "latched", "target", "focus"}, "settings check failed: X", ["settings"], None),
    ({"latched", "target", "focus"}, REFUSE_LIMIT, ["settings"], None),
    ({"target", "focus"}, "NO-INPUT: terminal", ["settings", "target:7"], 1),
    ({"focus"}, "focus check failed: not foreground", ["settings", "target:7", "focus:7"], 1),
]


@pytest.mark.parametrize("fail,refusal,calls,steps", ORDER)
def test_guard_order(tmp_path, fail, refusal, calls, steps):
    rig = Rig(tmp_path, fail)
    before = rig.run.steps
    with pytest.raises(Refused) as exc:
        rig.action()
    assert str(exc.value) == refusal
    assert rig.calls == calls  # nothing after the first failing rule ran: no before_act, no act
    if steps is not None:
        assert rig.run.steps == steps  # rule 4 counts before rules 5-6 refuse
    else:
        assert rig.run.steps == before  # rules 1-3 refuse without counting


def test_read_only_applies_only_rule_1(tmp_path):
    rig = Rig(tmp_path, {"settings", "latched", "target", "focus", "no_capture"})
    rig.guards.read_only()  # passes: the rest is action-only, NO-CAPTURE only for captures
    assert rig.calls == []
    rig.stop.set("test")
    with pytest.raises(Refused, match=REFUSE_STOPPED):
        rig.guards.read_only()


def test_capturing_read_only_applies_no_capture(tmp_path):
    rig = Rig(tmp_path, {"no_capture"})
    with pytest.raises(Refused, match="NO-CAPTURE"):
        rig.guards.read_only(captures=True)
    rig.stop.set("test")
    rig.calls.clear()
    with pytest.raises(Refused, match=REFUSE_STOPPED):
        rig.guards.read_only(captures=True)
    assert rig.calls == []  # STOPPED wins before NO-CAPTURE is even checked


def test_allow_entry_added_mid_session_refuses_the_next_call(tmp_path):
    local = tmp_path / ".claude" / "settings.local.json"
    guards = make_guards(tmp_path, settings=lambda: settings_check.refusal([local]))
    assert guards.action(1, lambda: {})["step"] == 1
    local.parent.mkdir(parents=True)
    local.write_text(json.dumps({"permissions": {"allow": ["mcp__desktop-hands__key"]}}))
    with pytest.raises(Refused) as exc:
        guards.action(1, lambda: {})
    assert "'mcp__desktop-hands__key'" in str(exc.value) and str(local) in str(exc.value)


def test_not_built_yet_refuses(tmp_path):
    guards = make_guards(tmp_path, target_check=not_built_yet("rule 5"))
    with pytest.raises(Refused, match="rule 5: not implemented yet"):
        guards.action(1, lambda: {})


def test_every_check_is_required(tmp_path):
    with pytest.raises(TypeError):
        Guards(StopFlag(tmp_path / "STOPPED"), RunState(), settings=lambda: None)


# --- task 9 hooks: validate (no step), prepare (after focus), launch (rules 1-4) -----------

def _hooked(rig, validate_fail=False, prepare_fail=False):
    def validate():
        rig.calls.append("validate")
        if validate_fail:
            raise Refused("bad argument")
        return "ctx"

    def prepare(ctx):
        rig.calls.append(f"prepare:{ctx}")
        return "point check failed: X" if prepare_fail else None

    def act(ctx):
        rig.calls.append(f"act:{ctx}")
        return {}

    return validate, prepare, act


def test_hooks_run_in_order(tmp_path):
    rig = Rig(tmp_path)
    validate, prepare, act = _hooked(rig)
    assert rig.guards.action(7, act, validate=validate, prepare=prepare)["step"] == 1
    assert rig.calls == ["settings", "validate", "target:7", "focus:7", "prepare:ctx",
                         "before_act", "act:ctx"]


def test_validate_refusal_costs_no_step(tmp_path):
    rig = Rig(tmp_path)
    validate, prepare, act = _hooked(rig, validate_fail=True)
    with pytest.raises(Refused, match="bad argument"):
        rig.guards.action(7, act, validate=validate, prepare=prepare)
    assert rig.calls == ["settings", "validate"] and rig.run.steps == 0


@pytest.mark.parametrize("fail,refusal", [("stopped", REFUSE_STOPPED),
                                          ("settings", "settings check failed: X"),
                                          ("latched", REFUSE_LIMIT)])
def test_rules_1_to_3_come_before_validate(tmp_path, fail, refusal):
    rig = Rig(tmp_path, {fail})
    validate, prepare, act = _hooked(rig)
    with pytest.raises(Refused) as exc:
        rig.guards.action(7, act, validate=validate, prepare=prepare)
    assert str(exc.value) == refusal and "validate" not in rig.calls


def test_prepare_refusal_counts_a_step_and_sends_nothing(tmp_path):
    rig = Rig(tmp_path)
    validate, prepare, act = _hooked(rig, prepare_fail=True)
    with pytest.raises(Refused, match="point check failed"):
        rig.guards.action(7, act, validate=validate, prepare=prepare)
    assert rig.calls[-1] == "prepare:ctx" and rig.run.steps == 1


def test_launch_skips_the_target_rules(tmp_path):
    rig = Rig(tmp_path, {"target", "focus"})  # would refuse, but launch has no window yet
    validate, _, act = _hooked(rig)
    assert rig.guards.launch(act, validate=validate)["step"] == 1
    assert rig.calls == ["settings", "validate", "before_act", "act:ctx"]


def test_launch_keeps_rules_1_to_4(tmp_path):
    rig = Rig(tmp_path, {"latched"})
    validate, _, act = _hooked(rig)
    with pytest.raises(Refused, match=re.escape(REFUSE_LIMIT)):
        rig.guards.launch(act, validate=validate)
    assert "act:ctx" not in rig.calls
