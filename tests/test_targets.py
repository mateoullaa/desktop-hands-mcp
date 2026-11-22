import pytest

from desktop_hands import server
from desktop_hands.denylist import Config, Denylist
from desktop_hands.guards import Refused
from desktop_hands.targets import (KnownWindows, elevation_refusal, make_focus,
                                   make_target_check, own_integrity_refusal)
from desktop_hands.winapi import Rect
from tests.fakes import (FakeSendInput, FakeWin32, FakeWindow, fake_actions,
                         fake_sender)
from tests.test_guards import make_guards


def _rig(*windows, foreground=None):
    api = FakeWin32(list(windows), foreground=foreground)
    known = KnownWindows()
    for w in windows:
        known.record(w.hwnd, w.pid)
    return api, known, make_target_check(api, known, Denylist(api, Config()))


# --- elevation ----------------------------------------------------------------------------

@pytest.mark.parametrize("level,refused", [
    (0x1000, False), (0x2000, False), (0x2100, False),
    (0x3000, True), (0x4000, True), (None, True),
])
def test_elevated_or_unreadable_target_is_refused(level, refused):
    api = FakeWin32([FakeWindow(1, integrity=level)])
    result = elevation_refusal(api, 1)
    assert (result is not None) == refused
    if level is None:
        assert result == "target integrity level can't be read, refusing"


@pytest.mark.parametrize("level,refused", [(0x2000, False), (0x3000, True), (0x4000, True),
                                           (None, True)])
def test_server_refuses_to_run_elevated(level, refused):
    api = FakeWin32([])
    api.own_integrity = level
    assert (own_integrity_refusal(api) is not None) == refused


def test_startup_exits_when_elevated():
    api = FakeWin32([])
    api.own_integrity = 0x3000
    with pytest.raises(SystemExit, match="High integrity"):
        server.startup_integrity_check(api)


# --- rule 5 composition -------------------------------------------------------------------

def test_valid_target_passes():
    _, _, check = _rig(FakeWindow(1, process="notepad.exe"))
    assert check(1) is None


def test_unknown_target_window_is_refused():
    _, _, check = _rig(FakeWindow(1, process="notepad.exe"))
    assert check(2).startswith("unknown target_window 2")
    assert check("1").startswith("unknown target_window")
    assert check(True).startswith("unknown target_window")


def test_gone_window_is_refused():
    _, _, check = _rig(FakeWindow(1, process="notepad.exe", exists=False))
    assert check(1) == "target_window 1 is gone, call list_windows"


def test_reused_hwnd_is_refused():
    api, known, check = _rig(FakeWindow(1, process="notepad.exe", pid=50))
    known.record(1, 49)  # listed when it belonged to another process
    assert "now belongs to another process" in check(1)


def test_rule_5_order_no_input_before_elevation_before_primary():
    w = FakeWindow(1, process="WindowsTerminal.exe", integrity=0x3000, rect=Rect(1920, 0, 2600, 500))
    _, _, check = _rig(w)
    assert check(1).startswith("NO-INPUT: terminal")
    w.process = "notepad.exe"
    assert check(1).startswith("target is elevated")
    w.integrity = 0x2000
    assert check(1).startswith("window not on the primary monitor")


# --- rule 6: focus ------------------------------------------------------------------------

def test_already_foreground_does_nothing():
    api = FakeWin32([FakeWindow(1)], foreground=1)
    assert make_focus(api, sleep=lambda s: None)(1) is None
    assert api.calls == []


def test_minimized_window_is_restored_then_focused():
    api = FakeWin32([FakeWindow(1, minimized=True), FakeWindow(2)], foreground=2)
    assert make_focus(api, sleep=lambda s: None)(1) is None
    assert api.calls == ["restore:1", "set_foreground:1"]
    assert api.foreground() == 1


def test_focus_retries_once_then_refuses():
    api = FakeWin32([FakeWindow(1, takes_focus=False), FakeWindow(2)], foreground=2)
    assert make_focus(api, sleep=lambda s: None)(1) == (
        "focus check failed: the window did not come to the foreground")
    assert api.calls == ["set_foreground:1", "set_foreground:1"]


def test_focus_succeeds_on_the_retry():
    w = FakeWindow(1, takes_focus=False)
    api = FakeWin32([w, FakeWindow(2)], foreground=2)

    def sleep(_):
        w.takes_focus = True  # the foreground lock lifts after the first try

    assert make_focus(api, sleep=sleep)(1) is None
    assert api.calls == ["set_foreground:1", "set_foreground:1"]


def test_focus_check_refuses_without_input(tmp_path):
    """The whole pipeline: a window that won't take focus gets no SendInput event at all."""
    api, known, check = _rig(FakeWindow(1, process="notepad.exe", takes_focus=False),
                             FakeWindow(2, process="msedge.exe"), foreground=2)
    user32 = FakeSendInput()
    sender = fake_sender(user32)
    guards = make_guards(tmp_path, target_check=check, focus=make_focus(api, sleep=lambda s: None))

    def act():
        sender.type_text("Córdoba", stopped=lambda: False)
        return {}

    with pytest.raises(Refused, match="focus check failed"):
        guards.action(1, act)
    assert user32.events == []

    api._w[1].takes_focus = True  # once focus works, the same call types
    assert guards.action(1, act)["ok"] is True
    assert len(user32.events) == 14


def test_main_wires_real_checks():
    # No placeholder may survive into the real server once task 7 lands.
    import inspect
    source = inspect.getsource(server.main)
    assert "not_built_yet" not in source
    assert "make_target_check" in source and "make_focus" in source
    assert "startup_integrity_check" in source


def test_list_windows_registers_target_ids(tmp_path):
    import anyio
    from mcp.client.client import Client

    from desktop_hands.capture import ScreenshotStore
    from desktop_hands.state import RunState, StopFlag
    from desktop_hands.guards import Guards

    api = FakeWin32([FakeWindow(42, title="w", process="notepad.exe")])
    known, shots = KnownWindows(), ScreenshotStore()
    ok = lambda *a: None  # noqa: E731
    guards = Guards(StopFlag(tmp_path / "STOPPED"), RunState(), settings=ok, target_check=ok,
                    focus=ok, no_capture=ok, before_act=shots.invalidate)
    deny = Denylist(api, Config())
    actions, lock, _ = fake_actions(api, guards, shots, deny, known, tmp_path / "logs")
    srv = server.build_server(api, guards, shots, deny, known, actions=actions, lock=lock)
    assert known.refusal(api, 42) is not None  # not listed yet

    async def go():
        async with Client(srv) as client:
            await client.call_tool("list_windows", {})

    anyio.run(go)
    assert known.refusal(api, 42) is None
