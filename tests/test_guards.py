import json

import pytest

from desktop_hands import settings_check
from desktop_hands.guards import Guards, Refused, not_built_yet
from desktop_hands.state import REFUSE_LIMIT, REFUSE_STOPPED, RunState, StopFlag
from tests.test_state import FakeClock


class Rig:
    """Guards wired to recording fakes. Each `fail_*` makes that rule refuse."""

    def __init__(self, tmp_path, fail=()):
        self.calls: list[str] = []
        self.fail = set(fail)
        self.stop = StopFlag(tmp_path / "STOPPED")
        if "stopped" in self.fail:
            self.stop.set("test")
        self.run = RunState(FakeClock())
        if "latched" in self.fail:
            for _ in range(self.run.limit):
                self.run.count_step()
        self.guards = Guards(self.stop, self.run, self._settings, self._target, self._focus)

    def _settings(self):
        self.calls.append("settings")
        return "settings check failed: X" if "settings" in self.fail else None

    def _target(self, w):
        self.calls.append(f"target:{w}")
        return "NO-INPUT: terminal" if "target" in self.fail else None

    def _focus(self, w):
        self.calls.append(f"focus:{w}")
        return "focus check failed: not foreground" if "focus" in self.fail else None

    def act(self):
        self.calls.append("act")
        return {"note": "done"}

    def action(self):
        return self.guards.action(7, self.act)


def test_all_pass_acts_once_and_reports_the_step(tmp_path):
    rig = Rig(tmp_path)
    assert rig.action() == {"ok": True, "step": 1, "steps_left": 39, "note": "done"}
    assert rig.calls == ["settings", "target:7", "focus:7", "act"]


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
    assert rig.calls == calls  # nothing after the first failing rule ran, and never act()
    if steps is not None:
        assert rig.run.steps == steps  # rule 4 counts before rules 5-6 refuse
    else:
        assert rig.run.steps == before  # rules 1-3 refuse without counting


def test_read_only_applies_only_rule_1(tmp_path):
    rig = Rig(tmp_path, {"settings", "latched", "target", "focus"})
    rig.guards.read_only()  # passes: settings, latch and targets are action-only
    assert rig.calls == []
    rig.stop.set("test")
    with pytest.raises(Refused, match=REFUSE_STOPPED):
        rig.guards.read_only()


def test_allow_entry_added_mid_session_refuses_the_next_call(tmp_path):
    local = tmp_path / ".claude" / "settings.local.json"
    files = [local]
    guards = Guards(StopFlag(tmp_path / "STOPPED"), RunState(FakeClock()),
                    lambda: settings_check.refusal(files), lambda w: None, lambda w: None)
    assert guards.action(1, lambda: {})["step"] == 1
    local.parent.mkdir(parents=True)
    local.write_text(json.dumps({"permissions": {"allow": ["mcp__desktop-hands__key"]}}))
    with pytest.raises(Refused) as exc:
        guards.action(1, lambda: {})
    assert "'mcp__desktop-hands__key'" in str(exc.value) and str(local) in str(exc.value)


def test_not_built_yet_refuses(tmp_path):
    guards = Guards(StopFlag(tmp_path / "STOPPED"), RunState(FakeClock()), lambda: None,
                    not_built_yet("rule 5"), not_built_yet("rule 6"))
    with pytest.raises(Refused, match="rule 5: not implemented yet"):
        guards.action(1, lambda: {})
