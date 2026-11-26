"""Task 9: the action tool layer. Fakes only: nothing touches the real desktop."""

import json
import re
import threading
import time

import anyio
import pytest
from mcp.client.client import Client

from desktop_hands import capture
from desktop_hands import sendinput as si
from desktop_hands.actions import (APPS, CLIPBOARD_MAX, KEY_ALLOWLIST, REFUSE_CLIP_CHANGED,
                                   REFUSE_FOCUS_LOST, REFUSE_NO_COPY, TYPE_MAX, canonical_combo,
                                   key_refusal)
from desktop_hands.capture import ScreenshotStore
from desktop_hands.denylist import Config, Denylist
from desktop_hands.guards import Guards, Refused
from desktop_hands.server import build_server
from desktop_hands.state import REFUSE_STOPPED, RunState, StopFlag
from desktop_hands.targets import KnownWindows, make_focus, make_target_check
from desktop_hands.winapi import Rect
from tests.fakes import FakeNode, FakeSendInput, FakeWin32, FakeWindow, fake_actions
from tests.test_state import FakeClock

NOTEPAD, CODE, EDGE = 1, 2, 3


class Rig:
    """Notepad full-screen and in the foreground; VS Code (NO-INPUT) above it in z-order on the
    right half (always-on-top, say). Real guards, denylist, focus routine and screenshot store
    over FakeWin32. `foreground` picks the window in front at the start."""

    def __init__(self, tmp_path, user32=None, extra=(), foreground=NOTEPAD):
        self.api = FakeWin32([
            FakeWindow(CODE, title="code", process="Code.exe", class_name="Chrome_WidgetWin_1",
                       rect=Rect(960, 0, 1920, 1080)),
            FakeWindow(NOTEPAD, title="task.txt - Notepad", process="Notepad.exe",
                       class_name="Notepad", rect=Rect(0, 0, 1920, 1080)),
            *extra,
        ], foreground=foreground)
        self.known = KnownWindows()
        for w in self.api._w.values():
            self.known.record(w.hwnd, w.pid)
        self.deny = Denylist(self.api, Config())
        self.shots = ScreenshotStore()
        self.clock = FakeClock()
        self.stop = StopFlag(tmp_path / "STOPPED")
        self.run = RunState(self.clock)
        self.guards = Guards(self.stop, self.run, settings=lambda: None,
                             target_check=make_target_check(self.api, self.known, self.deny),
                             focus=make_focus(self.api, sleep=lambda s: None),
                             no_capture=self.deny.no_capture_refusal,
                             before_act=self.shots.invalidate)
        self.logs = tmp_path / "logs"
        self.actions, self.lock, self.user32 = fake_actions(
            self.api, self.guards, self.shots, self.deny, self.known, self.logs, user32)

    def shot(self) -> str:
        """A default screenshot: 1280x720 over the 1920x1080 primary (1.5 physical px each)."""
        return capture.take(self.api, self.shots, "default")[0].id

    def log_entries(self) -> list[dict]:
        return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(self.logs.rglob("*.json"))]


@pytest.fixture
def rig(tmp_path):
    return Rig(tmp_path)


def mouse(events):
    return [e for e in events if e[0] == "mouse"]


# --- key allowlist ---------------------------------------------------------------------------

def test_every_allowlisted_combo_can_be_built():
    for combo in KEY_ALLOWLIST:
        assert si.combo_events(combo)  # no allowlisted name is missing from VK


@pytest.mark.parametrize("combo", [
    "win", "win+r", "alt+tab", "alt+f4", "ctrl+shift+esc", "f12", "ctrl+shift+i", "ctrl+shift+j",
    "ctrl+shift+c", "ctrl+alt+delete", "ctrl+alt+t", "shift+f10", "ctrl+n", "ctrl+r", "alt",
    "ctrl", "", "enter+enter", None, 123])
def test_key_refuses_everything_off_the_allowlist(combo):
    assert key_refusal(combo) == f"key not allowed: {combo}"


def test_key_canonical_form():
    assert canonical_combo(" Ctrl + A ") == "ctrl+a"
    assert key_refusal("CTRL+L") is None and key_refusal("Shift+Tab") is None


def test_refused_key_counts_no_step_and_sends_nothing(rig):
    with pytest.raises(Refused, match="key not allowed: alt\\+tab"):
        rig.actions.key(NOTEPAD, "Notepad", "alt+tab")
    assert rig.run.steps == 0 and rig.user32.events == []
    assert rig.api.calls == []  # not even focused


def test_key_sends_the_combo_to_the_focused_window(rig):
    result, png = rig.actions.key(NOTEPAD, "Notepad text", "ctrl+a")
    assert rig.api.foreground() == NOTEPAD
    assert [(e[1], e[3]) for e in rig.user32.events] == [
        (si.VK["ctrl"], 0), (ord("A"), 0), (ord("A"), si.KEYEVENTF_KEYUP),
        (si.VK["ctrl"], si.KEYEVENTF_KEYUP)]
    assert result["ok"] and result["step"] == 1 and result["note"] == "pressed ctrl+a"


# --- common argument checks ------------------------------------------------------------------

@pytest.mark.parametrize("target", ["", "   ", None, "x" * 201])
def test_target_is_required(rig, target):
    with pytest.raises(Refused, match="target"):
        rig.actions.focus(NOTEPAD, target)
    assert rig.run.steps == 0


def test_stopped_comes_before_argument_checks(rig):
    rig.stop.set("hotkey")
    with pytest.raises(Refused, match=re.escape(REFUSE_STOPPED)):
        rig.actions.key(NOTEPAD, "Notepad", "alt+tab")


# --- click family ----------------------------------------------------------------------------

def test_click_maps_screenshot_pixels_to_physical(rig):
    sid = rig.shot()
    result, _ = rig.actions.click(NOTEPAD, "Notepad text area", 200, 100, sid)
    # (200, 100) in the 1280x720 image → physical (300, 150), the centre of its 1.5 px block
    (_, dx, dy, *_), down, up = mouse(rig.user32.events)
    assert si.normalize(300, 150, 1920, 1080) == (dx, dy)
    assert (down[4], up[4]) == (si.MOUSEEVENTF_LEFTDOWN, si.MOUSEEVENTF_LEFTUP)
    assert result["note"] == "click at physical (300, 150)"


def test_double_and_right_click(rig):
    rig.actions.double_click(NOTEPAD, "word", 10, 10, rig.shot())
    flags = [e[4] for e in mouse(rig.user32.events)[1:]]
    assert flags == [si.MOUSEEVENTF_LEFTDOWN, si.MOUSEEVENTF_LEFTUP] * 2
    rig.user32.events.clear()
    result, _ = rig.actions.right_click(NOTEPAD, "word", 10, 10, result_sid(rig))
    flags = [e[4] for e in mouse(rig.user32.events)[1:]]
    assert flags == [si.MOUSEEVENTF_RIGHTDOWN, si.MOUSEEVENTF_RIGHTUP]


def result_sid(rig):
    return rig.shots.latest.id  # the post-action image of the previous call


def test_stale_screenshot_id_is_refused_without_a_step(rig):
    old = rig.shot()
    result, _ = rig.actions.click(NOTEPAD, "text", 10, 10, old)
    assert result["screenshot_id"] and result["screenshot_id"] != old
    with pytest.raises(Refused, match="stale screenshot_id"):
        rig.actions.click(NOTEPAD, "text", 10, 10, old)
    assert rig.run.steps == 1
    rig.actions.click(NOTEPAD, "text", 10, 10, result["screenshot_id"])  # the fresh one works
    assert rig.run.steps == 2


def test_point_outside_the_screenshot_is_refused(rig):
    with pytest.raises(Refused, match="outside screenshot"):
        rig.actions.click(NOTEPAD, "text", 1280, 10, rig.shot())


def test_point_covered_by_another_window_is_refused(rig):
    """VS Code covers the right half even after Notepad is focused (always-on-top, say)."""
    rig.api.at[(1200, 300)] = CODE
    sid = rig.shot()
    with pytest.raises(Refused, match="another window covers"):
        rig.actions.click(NOTEPAD, "text", 800, 200, sid)  # → physical (1200, 300)
    assert rig.user32.events == []


def test_point_over_nothing_is_refused(rig):
    rig.api.at[(15, 15)] = None
    with pytest.raises(Refused, match="no window under the point"):
        rig.actions.click(NOTEPAD, "text", 10, 10, rig.shot())
    assert rig.user32.events == []


def popup_rig(tmp_path, **popup_kw):
    popup = FakeWindow(9, process="Notepad.exe", class_name="#32768",
                       rect=Rect(100, 100, 300, 300), **popup_kw)
    rig = Rig(tmp_path, extra=[popup])
    popup.pid = rig.api._w[NOTEPAD].pid
    rig.api.at[(150, 150)] = 9
    return rig


@pytest.mark.parametrize("popup_kw", [{"title": "menu", "owner": NOTEPAD},  # owned by target
                                      {"title": ""},                        # untitled popup
                                      {"title": "tip", "tool": True}])      # tool window
def test_popup_of_the_target_is_accepted(tmp_path, popup_kw):
    rig = popup_rig(tmp_path, **popup_kw)
    rig.actions.click(NOTEPAD, "menu item", 100, 100, rig.shot())
    assert len(mouse(rig.user32.events)) == 3


def test_another_app_window_of_the_same_process_is_refused(tmp_path):
    """Every Edge window shares one process: a second, ordinary Edge window covering the point
    is not a popup of the target."""
    rig = popup_rig(tmp_path, title="Other tab - Edge")
    with pytest.raises(Refused, match="another window covers"):
        rig.actions.click(NOTEPAD, "link", 100, 100, rig.shot())
    assert rig.user32.events == []


def test_no_input_target_is_refused(rig):
    with pytest.raises(Refused, match="NO-INPUT: VS Code"):
        rig.actions.type(CODE, "editor", "rm -rf")
    assert rig.user32.events == []


def test_screenshot_taken_with_another_window_in_front_is_refused(tmp_path):
    """Focus would raise Notepad and change what is under the pixel, so an image of VS Code in
    front can't give coordinates for Notepad. It costs no step; focus returns a usable image."""
    rig = Rig(tmp_path, foreground=CODE)
    sid = rig.shot()
    with pytest.raises(Refused, match="not in front: call focus"):
        rig.actions.click(NOTEPAD, "text", 100, 100, sid)
    assert rig.run.steps == 0 and rig.user32.events == [] and rig.api.calls == []
    result, _ = rig.actions.focus(NOTEPAD, "Notepad")
    rig.actions.click(NOTEPAD, "text", 100, 100, result["screenshot_id"])
    assert len(mouse(rig.user32.events)) == 3


def test_a_foreground_change_during_capture_marks_no_window(tmp_path):
    rig = Rig(tmp_path)
    real_capture = rig.api.capture

    def capture_and_switch(region):
        rig.api._fg = CODE  # something pops up while the pixels are read
        return real_capture(region)

    rig.api.capture = capture_and_switch
    assert rig.shots.get(rig.shot()).foreground is None


# --- drag and scroll -------------------------------------------------------------------------

def test_drag_holds_the_button_across_intermediate_moves(rig):
    rig.actions.drag(NOTEPAD, "selection", 10, 10, 110, 60, rig.shot())
    ev = mouse(rig.user32.events)
    flags = [e[4] for e in ev]
    assert flags[1] == si.MOUSEEVENTF_LEFTDOWN and flags[-1] == si.MOUSEEVENTF_LEFTUP
    moves = [e for e in ev if e[4] == si.MOUSEEVENTF_MOVE | si.MOUSEEVENTF_ABSOLUTE]
    assert len(moves) == 1 + 10
    assert (moves[-1][1], moves[-1][2]) == si.normalize(165, 90, 1920, 1080)


def test_drag_end_off_target_is_refused(rig):
    rig.api.at[(1200, 300)] = CODE
    with pytest.raises(Refused, match="another window covers"):
        rig.actions.drag(NOTEPAD, "selection", 10, 10, 800, 200, rig.shot())
    assert rig.user32.events == []


def test_drag_stopped_midway_releases_the_button(rig):
    calls = iter([False] * 4 + [True] * 50)
    rig.actions.sender.interrupted = lambda: next(calls)
    with pytest.raises(Refused, match=re.escape(REFUSE_STOPPED)):
        rig.actions.drag(NOTEPAD, "selection", 10, 10, 110, 60, rig.shot())
    assert mouse(rig.user32.events)[-1][4] == si.MOUSEEVENTF_LEFTUP
    assert not rig.actions.sender.holding


@pytest.mark.parametrize("direction,amount,data", [("up", 3, 360), ("down", 2, -240)])
def test_scroll(rig, direction, amount, data):
    rig.actions.scroll(NOTEPAD, "page", 10, 10, rig.shot(), direction, amount)
    wheel = mouse(rig.user32.events)[-1]
    assert wheel[4] == si.MOUSEEVENTF_WHEEL and wheel[3] == data & 0xFFFFFFFF


@pytest.mark.parametrize("direction,amount", [("left", 1), ("up", 0), ("up", 11), ("up", True),
                                              ("down", 2.5)])
def test_scroll_bad_arguments_cost_no_step(rig, direction, amount):
    with pytest.raises(Refused):
        rig.actions.scroll(NOTEPAD, "page", 10, 10, rig.shot(), direction, amount)
    assert rig.run.steps == 0


# --- type ------------------------------------------------------------------------------------

def test_type_cordoba(rig):
    result, _ = rig.actions.type(NOTEPAD, "Notepad text", "Córdoba")
    assert [e[2] for e in rig.user32.events[::2]] == [ord(c) for c in "Córdoba"]
    assert result["note"] == "typed 7 characters" and rig.api.foreground() == NOTEPAD


@pytest.mark.parametrize("text,match", [("", "required"), ("x" * (TYPE_MAX + 1), "too long"),
                                        ("a\x1bb", "control characters"),
                                        ("a\x7f", "control characters"), (None, "required")])
def test_type_bad_text_costs_no_step(rig, text, match):
    with pytest.raises(Refused, match=match):
        rig.actions.type(NOTEPAD, "Notepad", text)
    assert rig.run.steps == 0 and rig.user32.events == []


def test_type_allows_newline_and_tab(rig):
    rig.actions.type(NOTEPAD, "Notepad", "a\tb\r\nc")
    assert rig.user32.events  # sent as Enter/Tab presses (covered in test_sendinput)


def test_type_stops_when_focus_moves_mid_type(tmp_path):
    rig = Rig(tmp_path)

    class StealFocus(FakeSendInput):
        def SendInput(self, n, arr, size):
            ret = super().SendInput(n, arr, size)
            if len(self.events) == 2 * si.TYPE_CHUNK:
                rig.api._fg = CODE  # a window pops up after the first chunk
            return ret

    rig.actions.sender.user32 = user32 = StealFocus()
    with pytest.raises(Refused, match=re.escape(REFUSE_FOCUS_LOST)):
        rig.actions.type(NOTEPAD, "Notepad", "y" * 50)
    assert len(user32.events) == 2 * si.TYPE_CHUNK


def test_stopped_mid_type_answers_stopped(rig):
    class StopAfterChunk(FakeSendInput):
        def SendInput(self, n, arr, size):
            ret = super().SendInput(n, arr, size)
            if len(self.events) == 2 * si.TYPE_CHUNK:
                rig.stop.set("hotkey")
            return ret

    rig.actions.sender.user32 = StopAfterChunk()
    with pytest.raises(Refused, match=re.escape(REFUSE_STOPPED)):
        rig.actions.type(NOTEPAD, "Notepad", "z" * 50)
    with pytest.raises(Refused, match=re.escape(REFUSE_STOPPED)):
        rig.actions.type(NOTEPAD, "Notepad", "z")
    assert [e["outcome"] for e in rig.log_entries()] == ["stopped", "refused"]


# --- clipboard -------------------------------------------------------------------------------

class CopyingUser32(FakeSendInput):
    """When ctrl+c or ctrl+x lands, the 'app' puts `text` on the clipboard."""

    def __init__(self, api, text="copied text"):
        super().__init__()
        self.api, self.text = api, text

    def SendInput(self, n, arr, size):
        ret = super().SendInput(n, arr, size)
        ev = arr[0]
        if ev.type == si.INPUT_KEYBOARD and ev.ki.wVk in (ord("C"), ord("X")) \
                and not ev.ki.dwFlags & si.KEYEVENTF_KEYUP and self.text is not None:
            self.api.clip_seq += 1
            self.api.clip_text = self.text
            self.api.clip_owner = self.api.foreground()  # the app that copied owns it
        return ret


def test_someone_elses_copy_in_the_same_moment_is_not_recorded(tmp_path):
    rig = clip_rig(tmp_path)
    original = rig.actions.sender.user32.SendInput

    def other_app_copies(n, arr, size):
        ret = original(n, arr, size)
        if rig.api.clip_owner == NOTEPAD:
            rig.api.clip_owner = CODE  # a different process took the clipboard right after
        return ret

    rig.actions.sender.user32.SendInput = other_app_copies
    result, _ = rig.actions.key(NOTEPAD, "selection", "ctrl+c")
    assert "not from target_window" in result["note"]
    with pytest.raises(Refused, match=re.escape(REFUSE_NO_COPY)):
        rig.actions.read_clipboard(NOTEPAD, "clipboard")


def test_an_unknown_clipboard_owner_is_not_recorded(tmp_path):
    rig = clip_rig(tmp_path)
    original = rig.actions.sender.user32.SendInput

    def no_owner(n, arr, size):
        ret = original(n, arr, size)
        rig.api.clip_owner = None
        return ret

    rig.actions.sender.user32.SendInput = no_owner
    rig.actions.key(NOTEPAD, "selection", "ctrl+c")
    with pytest.raises(Refused, match=re.escape(REFUSE_NO_COPY)):
        rig.actions.read_clipboard(NOTEPAD, "clipboard")


def test_the_log_keeps_only_the_length_of_typed_text(rig):
    rig.actions.type(NOTEPAD, "Notepad", "Córdoba")
    entry = rig.log_entries()[-1]
    assert entry["args"]["text"] == "<7 characters>"


def clip_rig(tmp_path, text="copied text"):
    rig = Rig(tmp_path)
    rig.actions.sender.user32 = CopyingUser32(rig.api, text)
    return rig


def test_read_clipboard_needs_an_own_copy(rig):
    rig.api.clip_text = "something Mateo copied"
    with pytest.raises(Refused, match=re.escape(REFUSE_NO_COPY)):
        rig.actions.read_clipboard(NOTEPAD, "clipboard")


def test_copy_then_read(tmp_path):
    rig = clip_rig(tmp_path)
    result, _ = rig.actions.key(NOTEPAD, "selection", "ctrl+c")
    assert "copy recorded" in result["note"]
    result, _ = rig.actions.read_clipboard(NOTEPAD, "clipboard")
    assert result["text"] == "copied text"


def test_clipboard_changed_since_the_copy_is_refused(tmp_path):
    rig = clip_rig(tmp_path)
    rig.actions.key(NOTEPAD, "selection", "ctrl+x")
    rig.api.clip_seq += 1  # Mateo (or another app) copies something else
    with pytest.raises(Refused, match=re.escape(REFUSE_CLIP_CHANGED)):
        rig.actions.read_clipboard(NOTEPAD, "clipboard")


def test_a_copy_from_an_earlier_run_is_refused(tmp_path):
    rig = clip_rig(tmp_path)
    rig.actions.key(NOTEPAD, "selection", "ctrl+c")
    rig.clock.advance(121)  # that run ends; the next call starts a new one
    with pytest.raises(Refused, match=re.escape(REFUSE_NO_COPY)):
        rig.actions.read_clipboard(NOTEPAD, "clipboard")


def test_a_copy_that_changed_nothing_forgets_the_older_copy(tmp_path):
    rig = clip_rig(tmp_path)
    rig.actions.key(NOTEPAD, "selection", "ctrl+c")
    rig.actions.sender.user32.text = None  # nothing selected: the clipboard doesn't change
    result, _ = rig.actions.key(NOTEPAD, "selection", "ctrl+c")
    assert "did not change" in result["note"]
    with pytest.raises(Refused, match=re.escape(REFUSE_NO_COPY)):
        rig.actions.read_clipboard(NOTEPAD, "clipboard")


def test_clipboard_text_is_capped(tmp_path):
    rig = clip_rig(tmp_path, text="q" * (CLIPBOARD_MAX + 50))
    rig.actions.key(NOTEPAD, "selection", "ctrl+c")
    result, _ = rig.actions.read_clipboard(NOTEPAD, "clipboard")
    assert len(result["text"]) == CLIPBOARD_MAX and "cut to" in result["note"]


# --- launch_app ------------------------------------------------------------------------------

def test_launch_app_returns_the_new_window(rig):
    def on_launch(exe):
        rig.api.add_window(FakeWindow(EDGE, title="New tab - Edge", process="msedge.exe"))

    rig.api.on_launch = on_launch
    known = KnownWindows()
    rig.actions.known = known
    result, _ = rig.actions.launch_app("new", "Edge", "edge")
    assert rig.api.launched == [APPS["edge"]] == ["msedge.exe"]
    assert result["window"]["id"] == EDGE and known.refusal(rig.api, EDGE) is None
    assert "title" not in rig.log_entries()[-1]["result"]["window"]


def test_launch_app_without_a_new_window_says_so(rig):
    result, _ = rig.actions.launch_app("new", "Notepad", "notepad")
    assert result["window"] is None and "call list_windows" in result["note"]


@pytest.mark.parametrize("window,app,match", [("new", "cmd", "app not allowed"),
                                              ("new", "powershell", "app not allowed"),
                                              (NOTEPAD, "edge", "target_window \"new\"")])
def test_launch_app_refusals_cost_no_step(rig, window, app, match):
    with pytest.raises(Refused, match=match):
        rig.actions.launch_app(window, "app", app)
    assert rig.api.launched == [] and rig.run.steps == 0


NEW_NOTEPAD = 4


def notepad_tree(*tabs_text, editor_type="DocumentControl", password=False,
                 offscreen=False):
    """A Notepad-like UIA tree: one tab item per entry, and one editor showing the first
    entry's text (None = an unreadable value)."""
    tabs = [FakeNode((10, i), "TabItemControl", f"tab {i}") for i in range(len(tabs_text))]
    editor = FakeNode((20,), editor_type, "Text editor", Rect(0, 100, 1920, 1000),
                      offscreen=offscreen, password=password,
                      value=tabs_text[0] if tabs_text else "")
    return FakeNode((1,), "WindowControl", "Notepad", Rect(0, 0, 1920, 1080),
                    children=[FakeNode((2,), "TabControl", "", children=tabs), editor])


def launch_notepad(rig, tree):
    def on_launch(exe):
        rig.api.add_window(FakeWindow(NEW_NOTEPAD, title="Untitled - Notepad",
                                      process="Notepad.exe", class_name="Notepad"))

    rig.api.on_launch = on_launch
    if tree is not None:
        rig.actions.uia.trees[NEW_NOTEPAD] = tree
    rig.actions.known = KnownWindows()
    return rig.actions.launch_app("new", "Notepad", "notepad")


@pytest.mark.parametrize("tree", [notepad_tree(""), notepad_tree("  \r\n"),
                                  notepad_tree("", editor_type="EditControl")])
def test_launch_app_notepad_accepts_one_empty_document(rig, tree):
    result, png = launch_notepad(rig, tree)
    assert result["window"]["id"] == NEW_NOTEPAD and png is not None
    assert rig.actions.known.refusal(rig.api, NEW_NOTEPAD) is None


@pytest.mark.parametrize("tree", [notepad_tree("a secret"), notepad_tree("", ""),
                                  notepad_tree("", password=True)])
def test_launch_app_notepad_refuses_existing_content(rig, tree):
    with pytest.raises(Refused, match="existing content"):
        launch_notepad(rig, tree)
    entry = rig.log_entries()[-1]
    assert entry["outcome"] == "refused" and "result" not in entry
    assert not list(rig.logs.rglob("*.png"))  # no image of the old file, not even in the log
    assert rig.actions.known.refusal(rig.api, NEW_NOTEPAD) is not None  # id never handed out
    assert rig.run.steps == 1  # the launch happened, so the step counts


@pytest.mark.parametrize("tree", [None, notepad_tree(None), notepad_tree("", offscreen=True),
                                  FakeNode((1,), "WindowControl", "Notepad")])
def test_launch_app_notepad_fails_closed_when_it_cant_confirm(rig, tree):
    with pytest.raises(Refused, match="couldn't confirm"):
        launch_notepad(rig, tree)
    assert not list(rig.logs.rglob("*.png"))


def test_launch_app_notepad_refuses_content_that_loads_late(rig):
    """The window appears blank, then the restored tab fills in: the second check must see it."""
    tree = notepad_tree("")
    walks = rig.actions.uia.walk

    def walk(*a, **k):
        if rig.actions.uia.walks >= 1:
            tree.children[1].value = "restored text"
        return walks(*a, **k)

    rig.actions.uia.walk = walk
    with pytest.raises(Refused, match="existing content"):
        launch_notepad(rig, tree)


def test_launch_app_notepad_check_survives_a_uia_error(rig):
    rig.actions.uia.fail = True
    with pytest.raises(Refused, match="couldn't confirm"):
        launch_notepad(rig, notepad_tree(""))


def test_launch_app_edge_skips_the_notepad_check(rig):
    rig.api.on_launch = lambda exe: rig.api.add_window(
        FakeWindow(EDGE, title="New tab - Edge", process="msedge.exe"))
    rig.actions.known = KnownWindows()
    rig.actions.launch_app("new", "Edge", "edge")
    assert rig.actions.uia.walks == 0


def test_launch_app_is_blocked_by_stopped(rig):
    rig.stop.set("hotkey")
    with pytest.raises(Refused, match=re.escape(REFUSE_STOPPED)):
        rig.actions.launch_app("new", "Edge", "edge")
    assert rig.api.launched == []


# --- results, image, log ---------------------------------------------------------------------

def test_action_result_carries_a_small_image(rig):
    result, png = rig.actions.focus(NOTEPAD, "Notepad")
    assert set(result) >= {"ok", "step", "steps_left", "note", "screenshot_id"}
    assert (result["width"], result["height"]) == (768, 432) and png
    assert rig.shots.get(result["screenshot_id"])  # usable for the next click


def test_no_capture_omits_the_image_and_the_logged_image(tmp_path):
    keepass = FakeWindow(8, title="db", process="KeePass.exe", rect=Rect(0, 0, 200, 200))
    rig = Rig(tmp_path, extra=[keepass])
    result, png = rig.actions.focus(NOTEPAD, "Notepad")
    assert png is None and result["screenshot_id"] is None
    assert "image omitted" in result["note"]
    assert "image" not in rig.log_entries()[-1] and not list(rig.logs.rglob("*.png"))


def test_no_capture_window_is_no_input(tmp_path):
    keepass = FakeWindow(8, title="db", process="KeePass.exe", rect=Rect(0, 0, 200, 200))
    rig = Rig(tmp_path, extra=[keepass])
    with pytest.raises(Refused, match="NO-INPUT"):
        rig.actions.type(8, "password field", "hunter2")
    assert rig.user32.events == []


def test_log_records_every_call_without_titles(rig):
    rig.actions.focus(NOTEPAD, "Notepad")
    with pytest.raises(Refused):
        rig.actions.key(NOTEPAD, "Notepad", "win+r")
    entries = rig.log_entries()
    assert [e["outcome"] for e in entries] == ["ok", "refused"]
    assert entries[1]["message"] == "key not allowed: win+r"
    # 2026-11-26: screenshots are never written to disk, even with nothing NO-CAPTURE visible
    assert "image" not in entries[0] and not list(rig.logs.rglob("*.png"))
    blob = json.dumps(entries)
    assert "Notepad\"" not in blob.replace("\"target\": \"Notepad\"", "")
    assert "task.txt" not in blob  # the window title never reaches the log


def test_a_failed_log_write_does_not_fail_the_action(tmp_path):
    rig = Rig(tmp_path)
    blocker = tmp_path / "not-a-dir"
    blocker.write_text("x")
    rig.actions.log.root = blocker  # mkdir under a file fails
    result, _ = rig.actions.focus(NOTEPAD, "Notepad")
    assert result["ok"]


def test_actions_and_captures_share_one_lock(rig):
    done = threading.Event()

    def run():
        rig.actions.focus(NOTEPAD, "Notepad")
        done.set()

    with rig.lock:
        t = threading.Thread(target=run)
        t.start()
        time.sleep(0.1)
        assert not done.is_set()  # waits for the lock
    assert done.wait(2)
    t.join()


# --- over MCP --------------------------------------------------------------------------------

def _mcp(rig, tool, args):
    server = build_server(rig.api, rig.guards, rig.shots, rig.deny, rig.known,
                          actions=rig.actions, lock=rig.lock)

    async def go():
        async with Client(server) as client:
            return await client.call_tool(tool, args)

    return anyio.run(go)


def test_type_over_mcp(rig):
    result = _mcp(rig, "type", {"target_window": NOTEPAD, "target": "Notepad", "text": "Córdoba"})
    assert not result.is_error
    meta = json.loads(result.content[0].text)
    assert meta["ok"] and meta["step"] == 1 and meta["steps_left"] == 39
    assert result.content[1].type == "image"


def test_key_refusal_over_mcp(rig):
    result = _mcp(rig, "key", {"target_window": NOTEPAD, "target": "x", "combo": "alt+tab"})
    assert result.is_error and result.content[0].text.endswith("key not allowed: alt+tab")


def test_launch_app_schema_refuses_other_apps(rig):
    result = _mcp(rig, "launch_app", {"target_window": "new", "target": "x", "app": "cmd"})
    assert result.is_error and rig.api.launched == []


# --- fixes from the task 9 review ------------------------------------------------------------

def test_lone_surrogate_text_is_refused_without_a_step(rig):
    with pytest.raises(Refused, match="lone surrogate"):
        rig.actions.type(NOTEPAD, "Notepad", "ab" + chr(0xD800) + "c")
    assert rig.run.steps == 0 and rig.user32.events == []


def test_the_log_survives_unencodable_text(tmp_path):
    from desktop_hands.actionlog import ActionLog
    path = ActionLog(tmp_path).write({"tool": "type", "target": "x" + chr(0xDC00)})
    assert path is not None and path.is_file()
    assert json.loads(path.read_text(encoding="utf-8"))["tool"] == "type"


def test_interrupted_drag_cancels_with_esc_before_the_button_up(rig):
    calls = iter([False] * 4 + [True] * 50)
    rig.actions.sender.interrupted = lambda: next(calls)
    with pytest.raises(Refused, match=re.escape(REFUSE_STOPPED)):
        rig.actions.drag(NOTEPAD, "selection", 10, 10, 110, 60, rig.shot())
    tail = rig.user32.events[-3:]
    assert [(e[0], e[1], e[3]) for e in tail[:2]] == [("key", si.VK["esc"], 0),
                                                       ("key", si.VK["esc"], si.KEYEVENTF_KEYUP)]
    assert tail[2][0] == "mouse" and tail[2][4] == si.MOUSEEVENTF_LEFTUP


def test_a_completed_click_sends_no_esc(rig):
    rig.actions.click(NOTEPAD, "text", 10, 10, rig.shot())
    assert not [e for e in rig.user32.events if e[0] == "key"]


def test_focus_is_checked_before_every_typed_event(tmp_path):
    rig = Rig(tmp_path)

    class StealAfter5(FakeSendInput):
        def SendInput(self, n, arr, size):
            ret = super().SendInput(n, arr, size)
            if len(self.events) == 5:
                rig.api._fg = CODE  # mid-chunk: char 3 is down, not up yet
            return ret

    rig.actions.sender.user32 = user32 = StealAfter5()
    with pytest.raises(Refused, match=re.escape(REFUSE_FOCUS_LOST)):
        rig.actions.type(NOTEPAD, "Notepad", "abcdefgh")
    assert len(user32.events) == 6  # 5 sent, then only the key-up for the held 'c'
    assert user32.events[-1][3] & si.KEYEVENTF_KEYUP


def test_clipboard_changing_during_the_read_is_refused(tmp_path):
    rig = clip_rig(tmp_path)
    rig.actions.key(NOTEPAD, "selection", "ctrl+c")
    real = rig.api.clipboard_text

    def read_then_change(max_chars):
        text = real(max_chars)
        rig.api.clip_seq += 1  # another app copies right after our read
        return text

    rig.api.clipboard_text = read_then_change
    with pytest.raises(Refused, match=re.escape(REFUSE_CLIP_CHANGED)):
        rig.actions.read_clipboard(NOTEPAD, "clipboard")


def test_a_copy_that_bumps_the_sequence_twice_is_recorded_once_settled(tmp_path):
    rig = clip_rig(tmp_path)
    original = rig.actions.sender.user32.SendInput

    def double_bump(n, arr, size):
        ret = original(n, arr, size)
        if rig.api.clip_seq == 2:
            rig.api.clip_seq = 3  # a second format (or late rendering) right after the first
        return ret

    rig.actions.sender.user32.SendInput = double_bump
    rig.actions.key(NOTEPAD, "selection", "ctrl+c")
    result, _ = rig.actions.read_clipboard(NOTEPAD, "clipboard")
    assert result["text"] == "copied text"


def test_clipboard_read_is_capped_at_the_source(tmp_path):
    rig = clip_rig(tmp_path)
    rig.actions.key(NOTEPAD, "selection", "ctrl+c")
    rig.actions.read_clipboard(NOTEPAD, "clipboard")
    assert rig.api.clip_reads == [CLIPBOARD_MAX + 1]


def test_the_log_keeps_only_the_clipboard_length(tmp_path):
    rig = clip_rig(tmp_path, text="secret-ish text")
    rig.actions.key(NOTEPAD, "selection", "ctrl+c")
    rig.actions.read_clipboard(NOTEPAD, "clipboard")
    entry = rig.log_entries()[-1]
    assert entry["result"]["text"] == "<15 characters>"
    assert "secret-ish" not in json.dumps(rig.log_entries())


def test_launch_app_respects_the_kill_switches(rig):
    rig.actions.sender.interrupted = lambda: True
    with pytest.raises(Refused, match=re.escape(REFUSE_STOPPED)):
        rig.actions.launch_app("new", "Edge", "edge")
    assert rig.api.launched == []


def test_launch_app_not_found_is_a_refusal(rig):
    def missing(exe):
        raise FileNotFoundError(exe)

    rig.api.launch = missing
    with pytest.raises(Refused, match="edge was not found"):
        rig.actions.launch_app("new", "Edge", "edge")


def test_resolve_app_uses_absolute_paths_only(tmp_path):
    from desktop_hands.winapi import resolve_app
    system32 = tmp_path / "System32"
    system32.mkdir()
    (system32 / "notepad.exe").write_bytes(b"")
    edge = tmp_path / "msedge.exe"
    edge.write_bytes(b"")
    env = {"SystemRoot": str(tmp_path)}
    assert resolve_app("notepad.exe", env) == str(system32 / "notepad.exe")
    assert resolve_app("msedge.exe", env, registered=lambda e: str(edge)) == str(edge)
    assert resolve_app("msedge.exe", env, registered=lambda e: "msedge.exe") is None  # relative
    assert resolve_app("msedge.exe", env, registered=lambda e: None) is None
    assert resolve_app("notepad.exe", {}) is None
    assert resolve_app("cmd.exe", env) is None  # not on the allowlist


# --- focus return (Mateo, 2026-11-26) --------------------------------------------------------
# Live run 2026-11-26: after an action the target stayed in front, so approving the next prompt
# took Alt+Tab + Enter, and that Enter landed in Notepad as a stray newline.

def test_focus_goes_back_to_the_window_in_front_before_the_call(tmp_path):
    rig = Rig(tmp_path, foreground=CODE)
    result, _ = rig.actions.key(NOTEPAD, "Notepad text", "ctrl+a")
    assert rig.api.foreground() == CODE
    assert rig.api.calls[-2:] == [f"set_foreground:{NOTEPAD}", f"set_foreground:{CODE}"]
    assert "focus returned to the previous window" in result["note"]
    assert rig.user32.events  # the key went to Notepad, while it was in front


def test_the_post_action_image_still_works_for_the_next_click(tmp_path):
    rig = Rig(tmp_path, foreground=CODE)
    result, _ = rig.actions.focus(NOTEPAD, "Notepad")
    assert rig.shots.get(result["screenshot_id"]).foreground == NOTEPAD  # taken before the return
    rig.actions.click(NOTEPAD, "text", 10, 10, result["screenshot_id"])
    assert rig.api.foreground() == CODE and rig.run.steps == 2


def test_focus_goes_back_after_a_refusal_past_rule_6(tmp_path):
    rig = Rig(tmp_path, foreground=CODE)
    rig.api.at[(1200, 300)] = CODE
    with pytest.raises(Refused, match="another window covers"):
        rig.actions.click(NOTEPAD, "text", 800, 200, _shot_in_front(rig))
    assert rig.api.foreground() == CODE and mouse(rig.user32.events) == []


def _shot_in_front(rig) -> str:
    rig.api._fg = NOTEPAD
    sid = rig.shot()
    rig.api._fg = CODE
    return sid


def test_no_focus_change_after_stopped(tmp_path):
    rig = Rig(tmp_path, foreground=CODE)

    class StopAfterChunk(FakeSendInput):
        def SendInput(self, n, arr, size):
            ret = super().SendInput(n, arr, size)
            if len(self.events) == 2 * si.TYPE_CHUNK:
                rig.stop.set("hotkey")
            return ret

    rig.actions.sender.user32 = StopAfterChunk()
    with pytest.raises(Refused, match=re.escape(REFUSE_STOPPED)):
        rig.actions.type(NOTEPAD, "Notepad", "z" * 50)
    assert rig.api.foreground() == NOTEPAD
    assert f"set_foreground:{CODE}" not in rig.api.calls


def test_nothing_to_return_when_the_target_was_already_in_front(rig):
    result, _ = rig.actions.key(NOTEPAD, "Notepad text", "ctrl+a")
    assert rig.api.foreground() == NOTEPAD and "focus" not in result["note"]
    assert rig.api.calls == []


@pytest.mark.parametrize("gone", ["exists", "minimized"])
def test_a_gone_or_minimized_previous_window_is_left_alone(tmp_path, gone):
    rig = Rig(tmp_path, foreground=CODE)
    original = rig.api.set_foreground

    def focus_then_change(h):
        original(h)
        setattr(rig.api._w[CODE], gone, gone == "minimized")  # CODE closes or minimizes

    rig.api.set_foreground = focus_then_change
    result, _ = rig.actions.key(NOTEPAD, "Notepad text", "ctrl+a")
    assert rig.api.foreground() == NOTEPAD
    assert "focus not returned" in result["note"]


def test_a_failing_focus_return_never_fails_the_action(tmp_path):
    rig = Rig(tmp_path, foreground=CODE)
    rig.api._w[CODE].takes_focus = False  # foreground lock: the return doesn't stick
    result, _ = rig.actions.key(NOTEPAD, "Notepad text", "ctrl+a")
    assert result["ok"] and "didn't come to the front" in result["note"]


def test_launch_app_gives_focus_back(tmp_path):
    rig = Rig(tmp_path, foreground=CODE)

    def on_launch(exe):
        rig.api.add_window(FakeWindow(EDGE, title="New tab - Edge", process="msedge.exe"))
        rig.api._fg = EDGE  # a new window takes the foreground

    rig.api.on_launch = on_launch
    result, _ = rig.actions.launch_app("new", "Edge", "edge")
    assert result["window"]["id"] == EDGE and rig.api.foreground() == CODE


# --- takeover armed only while acting (Mateo, 2026-11-26) ------------------------------------

def test_acting_is_set_only_during_the_action(rig):
    seen = []
    original = rig.actions.sender.send

    def spy(events, *a, **kw):
        seen.append(rig.actions.acting.is_set())
        return original(events, *a, **kw)

    rig.actions.sender.send = spy
    rig.actions.key(NOTEPAD, "Notepad text", "ctrl+a")
    assert seen == [True] and not rig.actions.acting.is_set()


def test_acting_is_cleared_after_a_refusal(rig):
    rig.api.at[(1200, 300)] = CODE
    with pytest.raises(Refused):
        rig.actions.click(NOTEPAD, "text", 800, 200, rig.shot())
    assert not rig.actions.acting.is_set()


def test_a_whole_run_writes_no_image_to_disk(rig):
    """2026-11-26: Edge's address bar showed the clipboard and the logged image kept it."""
    result, png = rig.actions.key(NOTEPAD, "Notepad text", "ctrl+a")
    rig.actions.type(NOTEPAD, "Notepad text", "x")
    assert png  # Claude still gets the image in the tool result
    assert rig.log_entries() and not [p for p in rig.logs.rglob("*") if p.suffix != ".json"
                                      and p.is_file()]
