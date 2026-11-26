"""Task 8: the kill switches. Fakes only: no real hotkey, no real cursor."""

import inspect
import threading
import time

import pytest

from desktop_hands import server
from desktop_hands import sendinput as si
from desktop_hands.guards import Refused
from desktop_hands.killswitch import (HOTKEY_ID, MOD_ALT, MOD_CONTROL, MOD_NOREPEAT, MOD_SHIFT,
                                      TOLERANCE_PX, VK_F12, WM_HOTKEY, Hotkey, KillSwitches,
                                      KillSwitchError, Takeover)
from desktop_hands.sendinput import InputStopped, Sender
from desktop_hands.state import REFUSE_STOPPED, RunState, StopFlag
from tests.fakes import FakeCursor, FakeHotkeyApi, FakeSendInput, FakeWin32, FakeWindow
from tests.test_guards import make_guards
from tests.test_state import FakeClock

W, H = 1920, 1080


def wait_for(cond, timeout=2.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.005)
    return cond()


class TakeoverRig:
    def __init__(self, tmp_path):
        self.clock = FakeClock()
        self.run = RunState(self.clock)
        self.stop = StopFlag(tmp_path / "STOPPED")
        self.cursor = FakeCursor(100, 100)
        self.t = Takeover(self.cursor, self.stop, self.run.run_active)

    def start_run(self):
        assert not isinstance(self.run.count_step(), str)

    def reason(self):
        return self.stop.path.read_text(encoding="utf-8").split(" ", 1)[1].strip()


@pytest.fixture
def rig(tmp_path):
    return TakeoverRig(tmp_path)


# --- takeover: arming and baseline -----------------------------------------------------------

def test_not_armed_outside_a_run(rig):
    for pos in [(0, 0), (900, 500), None]:  # free movement, even an unreadable cursor
        rig.cursor.pos = pos
        rig.t.poll_once()
    assert not rig.t.armed and not rig.t.tripped and not rig.stop.is_set()


def test_arms_with_a_baseline_then_a_foreign_move_trips(rig):
    rig.cursor.pos = (640, 360)
    rig.start_run()
    rig.t.poll_once()
    assert rig.t.armed and not rig.t.tripped
    rig.t.poll_once()  # still where it was: fine
    rig.cursor.pos = (700, 360)  # the user moves the mouse
    rig.t.poll_once()
    assert rig.t.tripped and rig.stop.is_set() and rig.reason() == "takeover"


def test_rebaselines_each_time_it_arms(rig):
    rig.start_run()
    rig.t.poll_once()
    rig.clock.advance(121)  # the run ends
    rig.t.poll_once()
    assert not rig.t.armed
    rig.cursor.pos = (1500, 900)  # the user uses the mouse between runs
    rig.t.poll_once()
    rig.start_run()
    rig.t.poll_once()  # arms at the new position
    rig.t.poll_once()
    assert rig.t.armed and not rig.t.tripped


def test_tolerance_is_a_few_pixels(rig):
    rig.start_run()
    rig.t.poll_once()
    rig.cursor.pos = (100 + TOLERANCE_PX, 100 - TOLERANCE_PX)
    rig.t.poll_once()
    assert not rig.t.tripped
    rig.cursor.pos = (100 + TOLERANCE_PX + 1, 100)
    rig.t.poll_once()
    assert rig.t.tripped


# --- takeover: our own moves --------------------------------------------------------------

def test_own_move_does_not_trip(rig):
    rig.start_run()
    rig.t.poll_once()
    rig.t.expect(800, 400)
    rig.t.poll_once()  # announced but not landed yet: the old position is still fine
    rig.cursor.pos = (800, 400)
    rig.t.poll_once()
    rig.t.poll_once()
    assert not rig.t.tripped


def test_after_an_own_move_lands_the_old_position_is_foreign(rig):
    rig.start_run()
    rig.t.poll_once()
    rig.t.expect(800, 400)
    rig.cursor.pos = (800, 400)
    rig.t.poll_once()
    rig.cursor.pos = (100, 100)  # someone drags it back
    rig.t.poll_once()
    assert rig.t.tripped


def test_several_own_moves_between_polls(rig):
    rig.start_run()
    rig.t.poll_once()
    for x in (200, 300, 400):  # a drag: three moves inside one poll interval
        rig.t.expect(x, 100)
    rig.cursor.pos = (400, 100)
    rig.t.poll_once()
    assert not rig.t.tripped


def test_a_move_announced_before_arming_is_kept(rig):
    """The run starts, the Sender announces a move, and the poller arms before it lands."""
    rig.start_run()
    rig.t.expect(800, 400)
    rig.t.poll_once()  # arms at (100, 100)
    rig.cursor.pos = (800, 400)
    rig.t.poll_once()
    assert not rig.t.tripped


def test_unreadable_cursor_during_a_run_trips(rig):
    rig.start_run()
    rig.t.poll_once()
    rig.cursor.pos = None
    rig.t.poll_once()
    assert rig.t.tripped and rig.reason().startswith("takeover: cursor position unreadable")


def test_trip_survives_a_restart(rig):
    rig.start_run()
    rig.t.poll_once()
    rig.cursor.pos = (0, 0)
    rig.t.poll_once()
    assert StopFlag(rig.stop.path).is_set()  # a new process sees it


# --- takeover: the thread --------------------------------------------------------------------

def test_takeover_thread_trips_on_a_foreign_move(rig):
    rig.t.interval = 0.005
    rig.start_run()
    rig.t.start()
    try:
        assert wait_for(lambda: rig.t.armed)
        rig.cursor.pos = (5, 5)
        assert wait_for(lambda: rig.t.tripped)
        assert rig.stop.is_set()
    finally:
        rig.t.close()


def test_takeover_thread_close_does_not_stop(rig):
    rig.t.interval = 0.005
    rig.t.start()
    rig.t.close()
    assert not rig.t.alive() and not rig.stop.is_set()


def test_takeover_thread_death_stops(rig):
    def broken():
        raise RuntimeError("boom")

    rig.t.cursor_pos = broken
    rig.t.interval = 0.005
    rig.start_run()
    rig.t.start()
    assert wait_for(lambda: not rig.t.alive())
    assert rig.t.tripped and rig.reason() == "takeover thread died"


# --- hotkey ----------------------------------------------------------------------------------

@pytest.fixture
def stop(tmp_path):
    return StopFlag(tmp_path / "STOPPED")


def test_hotkey_registers_ctrl_alt_shift_k(stop):
    api = FakeHotkeyApi()
    hk = Hotkey(api, stop)
    hk.start()
    try:
        assert api.registered == [(HOTKEY_ID, MOD_CONTROL | MOD_SHIFT | MOD_NOREPEAT,
                                   VK_F12)]
        assert hk.alive()
    finally:
        hk.close()
    assert not hk.alive() and api.unregistered == [HOTKEY_ID]
    assert not stop.is_set()  # a clean shutdown is not a kill


def test_failed_registration_raises_and_does_not_stop(stop):
    hk = Hotkey(FakeHotkeyApi(register_ok=False), stop)
    with pytest.raises(KillSwitchError, match="Ctrl\\+Shift\\+F12"):
        hk.start()
    assert wait_for(lambda: not hk.alive())
    assert not stop.is_set()


def test_registration_that_never_answers_raises(stop):
    api = FakeHotkeyApi()
    gate = threading.Event()
    api.register = lambda *a: gate.wait(5) or True  # hangs until released
    hk = Hotkey(api, stop)
    with pytest.raises(KillSwitchError):
        hk.start(timeout=0.05)
    gate.set()


def test_hotkey_latches_stopped(stop):
    api = FakeHotkeyApi()
    hk = Hotkey(api, stop)
    hk.start()
    try:
        api.push(1, WM_HOTKEY, HOTKEY_ID + 1)  # someone else's hotkey id: ignored
        api.push(1, 0x0113, 0)                 # WM_TIMER: ignored
        api.push(1, WM_HOTKEY, HOTKEY_ID)
        assert wait_for(lambda: hk.fired)
        assert stop.is_set()  # in memory at once: input stops before the file is even written
        # `fired` is set before the flag file is written, so wait for the write to land.
        assert wait_for(lambda: stop.path.is_file()
                        and stop.path.read_text(encoding="utf-8").strip() != "")
        assert stop.path.read_text(encoding="utf-8").split(" ", 1)[1].strip() == "hotkey"
        assert hk.alive()  # keeps listening
    finally:
        hk.close()


def test_hotkey_loop_error_stops(stop):
    api = FakeHotkeyApi()
    hk = Hotkey(api, stop)
    hk.start()
    api.push(-1)  # GetMessageW failed
    assert wait_for(lambda: not hk.alive())
    assert stop.path.read_text(encoding="utf-8").split(" ", 1)[1].strip() == "hotkey thread died"


def test_hotkey_loop_exception_stops(stop):
    api = FakeHotkeyApi()
    hk = Hotkey(api, stop)
    hk.start()
    api._q.put(RuntimeError("boom"))
    assert wait_for(lambda: not hk.alive())
    assert stop.is_set()


# --- KillSwitches + Sender -------------------------------------------------------------------

class CursorUser32(FakeSendInput):
    """SendInput that also moves a FakeCursor for absolute moves, the way Windows would."""

    def __init__(self, cursor, on_event=None):
        super().__init__()
        self.cursor = cursor
        self.on_event = on_event

    def SendInput(self, n, arr, size):
        ret = super().SendInput(n, arr, size)
        ev = arr[0]
        if ev.type == si.INPUT_MOUSE and ev.mi.dwFlags & si.MOUSEEVENTF_ABSOLUTE:
            self.cursor.pos = (ev.mi.dx * W // 65536, ev.mi.dy * H // 65536)
        if self.on_event:
            self.on_event(len(self.events))
        return ret


def switches_rig(tmp_path):
    r = TakeoverRig(tmp_path)
    api = FakeHotkeyApi()
    ks = KillSwitches(Hotkey(api, r.stop), r.t, r.stop)
    r.t.interval = 0.005
    return r, api, ks


def test_interrupted_reflects_each_switch(tmp_path):
    r, api, ks = switches_rig(tmp_path)
    assert ks.interrupted()  # not started: no kill switch, so no input
    ks.start()
    try:
        assert not ks.interrupted()
        api.push(1, WM_HOTKEY, HOTKEY_ID)
        assert wait_for(ks.interrupted)
    finally:
        ks.close()


def test_sender_moves_never_trip_takeover(tmp_path):
    r = TakeoverRig(tmp_path)
    user32 = CursorUser32(r.cursor)
    sender = Sender(user32, interrupted=lambda: r.t.tripped, expect_move=r.t.expect)
    r.start_run()
    r.t.poll_once()
    for x, y in [(10, 10), (1919, 1079), (960, 540), (333, 777)]:
        sender.move(x, y, W, H)
        r.t.poll_once()
        assert r.cursor.pos == (x, y)  # the move lands on the pixel it aimed at
    sender.send(si.button_events("left"))
    r.t.poll_once()
    assert not r.t.tripped


def test_foreign_move_stops_the_sender(tmp_path):
    r = TakeoverRig(tmp_path)
    user32 = CursorUser32(r.cursor)
    sender = Sender(user32, interrupted=lambda: r.t.tripped, expect_move=r.t.expect)
    r.start_run()
    r.t.poll_once()
    sender.move(500, 500, W, H)
    r.cursor.pos = (520, 480)  # the user grabs the mouse
    r.t.poll_once()
    with pytest.raises(InputStopped):
        sender.send(si.button_events("left"))
    assert len(user32.events) == 1  # the move only: the click never went out


def test_move_outside_the_monitor_announces_nothing(tmp_path):
    seen = []
    sender = Sender(FakeSendInput(), interrupted=lambda: False,
                    expect_move=lambda x, y: seen.append((x, y)))
    with pytest.raises(ValueError):
        sender.move(W, 0, W, H)
    assert seen == []


def test_hotkey_during_a_200_char_type_stops_it_and_the_next_call_is_stopped(tmp_path):
    """The unit version of task 8's live check."""
    r, api, ks = switches_rig(tmp_path)
    guards = make_guards(tmp_path)
    assert guards.stop.path == r.stop.path

    def press_hotkey_at(sent):
        if sent == 50:
            api.push(1, WM_HOTKEY, HOTKEY_ID)
            assert wait_for(lambda: ks.hotkey.fired)

    user32 = CursorUser32(r.cursor, on_event=press_hotkey_at)
    sender = Sender(user32, interrupted=ks.interrupted, expect_move=ks.takeover.expect)

    def act():
        sender.type_text("x" * 200, stopped=guards.stop.is_set)
        return {}

    ks.start()
    try:
        with pytest.raises(InputStopped):
            guards.action(1, act)
        assert len(user32.events) == 50  # stopped at the very next event, not the next chunk
        with pytest.raises(Refused, match=REFUSE_STOPPED):
            guards.action(1, act)
        assert len(user32.events) == 50
    finally:
        ks.close()


# --- server wiring ---------------------------------------------------------------------------

def test_startup_refuses_when_the_hotkey_cannot_be_registered(tmp_path):
    api = FakeWin32([FakeWindow(1)])
    api.hotkey = FakeHotkeyApi(register_ok=False)
    stop = StopFlag(tmp_path / "STOPPED")
    switches = server.make_kill_switches(api, stop, threading.Event())
    with pytest.raises(SystemExit, match="refuses to start: could not register the kill hotkey"):
        server.startup_kill_switches(switches)
    assert not stop.is_set()


def test_startup_starts_both_switches(tmp_path):
    api = FakeWin32([FakeWindow(1)])
    switches = server.make_kill_switches(api, StopFlag(tmp_path / "STOPPED"), threading.Event())
    server.startup_kill_switches(switches)
    try:
        assert switches.hotkey.alive() and switches.takeover.alive()
        assert not switches.interrupted()
    finally:
        switches.close()


def test_main_wires_the_kill_switches_before_serving():
    source = inspect.getsource(server.main)
    assert "make_kill_switches(api, stop, acting)" in source
    assert "acting=acting" in source  # Actions arms the takeover poller while it acts
    assert source.index("startup_kill_switches") < source.index("server.run")
    assert "Guards(\n        stop, run," in source  # the guards share the switches' STOPPED/run
    # The real Sender asks the kill switches before every event and announces every move.
    assert "interrupted=switches.interrupted" in source
    assert "expect_move=switches.takeover.expect" in source


# --- armed only while acting (2026-11-26) ---------------------------------------------
# Live 2026-11-26: the run-long arming latched STOPPED three times while the user read a reply
# between calls, when the server was sending nothing.

def test_mouse_moves_between_actions_do_not_trip(tmp_path):
    acting = threading.Event()
    stop = StopFlag(tmp_path / "STOPPED")
    cursor = FakeCursor(100, 100)
    t = Takeover(cursor, stop, acting.is_set)
    acting.set()                      # an action runs: armed
    t.poll_once()
    assert t.armed
    acting.clear()                    # the action ended
    t.poll_once()
    cursor.pos = (900, 500)           # the user uses the mouse between calls
    t.poll_once()
    assert not t.armed and not stop.is_set()
    acting.set()                      # next action: a new baseline, no trip
    t.poll_once()
    assert t.armed and not t.tripped
    cursor.pos = (950, 500)           # a move during the action still trips
    t.poll_once()
    assert t.tripped and stop.is_set()


# --- reset by deleting the file, no reconnect (2026-11-26) ----------------------------

def test_deleting_stopped_unlocks_the_switches_without_a_restart(tmp_path):
    r, api, ks = switches_rig(tmp_path)
    ks.start()
    try:
        api.push(1, WM_HOTKEY, HOTKEY_ID)
        assert wait_for(ks.interrupted)
        r.stop.path.unlink()             # what the user does
        assert wait_for(lambda: not ks.interrupted())
    finally:
        ks.close()


def test_takeover_rearms_fresh_after_the_file_is_deleted(tmp_path):
    acting = threading.Event()
    stop = StopFlag(tmp_path / "STOPPED")
    cursor = FakeCursor(100, 100)
    t = Takeover(cursor, stop, acting.is_set)
    acting.set()
    t.poll_once()
    cursor.pos = (300, 300)              # a foreign move during an action
    t.poll_once()
    assert t.tripped and stop.is_set()
    t.poll_once()                        # still stopped: disarmed, nothing more happens
    assert not t.armed
    stop.path.unlink()
    t.poll_once()                        # file gone: a new baseline here, no trip
    t.poll_once()
    assert t.armed and not t.tripped and not stop.is_set()


def test_a_dead_switch_thread_stays_interrupted_after_the_file_is_deleted(tmp_path):
    r, api, ks = switches_rig(tmp_path)

    def broken():
        raise RuntimeError("boom")

    r.t.cursor_pos = broken
    r.start_run()
    ks.start()
    try:
        assert wait_for(lambda: not r.t.alive())
        r.stop.path.unlink()
        assert ks.interrupted()          # a dead switch never unlocks: reconnect needed
    finally:
        ks.close()
