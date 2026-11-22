import ctypes
import struct

import pytest

from desktop_hands import sendinput as si
from desktop_hands.sendinput import (TAG, InputError, InputStopped, combo_events,
                                     normalize, unicode_events)
from tests.fakes import FakeSendInput, fake_sender

U, UP, EXT = si.KEYEVENTF_UNICODE, si.KEYEVENTF_KEYUP, si.KEYEVENTF_EXTENDEDKEY


def _keys(events):
    """INPUT list → (vk, scan, flags) tuples, checking every event is tagged keyboard input."""
    out = []
    for ev in events:
        assert ev.type == si.INPUT_KEYBOARD and ev.ki.dwExtraInfo == TAG and ev.ki.time == 0
        out.append((ev.ki.wVk, ev.ki.wScan, ev.ki.dwFlags))
    return out


# --- struct packing (x64) -----------------------------------------------------------------

def test_struct_sizes_match_win64():
    assert ctypes.sizeof(ctypes.c_void_p) == 8, "the venv must be 64-bit Python"
    assert ctypes.sizeof(si.KEYBDINPUT) == 24
    assert ctypes.sizeof(si.MOUSEINPUT) == 32
    assert ctypes.sizeof(si.INPUT) == 40


def test_keyboard_event_bytes():
    ev = unicode_events("ó")[0]
    raw = bytes(ev)
    # type DWORD, 4 pad, wVk WORD, wScan WORD, dwFlags DWORD, time DWORD, 4 pad, dwExtraInfo QWORD
    t, vk, scan, flags, time_, extra = struct.unpack_from("<I4xHHII4xQ", raw)
    assert (t, vk, scan, flags, time_, extra) == (si.INPUT_KEYBOARD, 0, 0x00F3, U, 0, TAG)


def test_mouse_event_bytes():
    ev = si.move_events(959, 539, 1920, 1080)[0]
    t, dx, dy, data, flags, time_, extra = struct.unpack_from("<I4xiiIII4xQ", bytes(ev))
    assert t == si.INPUT_MOUSE and data == 0 and time_ == 0 and extra == TAG
    assert flags == si.MOUSEEVENTF_MOVE | si.MOUSEEVENTF_ABSOLUTE
    assert (dx, dy) == normalize(959, 539, 1920, 1080)


# --- unicode typing -----------------------------------------------------------------------

def test_cordoba_is_sent_as_unicode_events():
    keys = _keys(unicode_events("Córdoba"))
    expected = []
    for ch in "Córdoba":
        expected += [(0, ord(ch), U), (0, ord(ch), U | UP)]
    assert keys == expected
    assert (0, 0x00F3, U) in keys  # ó goes as U+00F3, not as a dead-key sequence


def test_non_bmp_char_uses_surrogate_pairs():
    keys = _keys(unicode_events("😀"))
    assert [k[1] for k in keys] == [0xD83D, 0xD83D, 0xDE00, 0xDE00]


def test_newlines_and_tabs_are_key_presses():
    keys = _keys(unicode_events("a\r\nb\tc\rd"))
    enter, tab = si.VK["enter"], si.VK["tab"]
    assert (enter, 0, 0) in keys and (tab, 0, 0) in keys
    assert sum(1 for k in keys if k == (enter, 0, 0)) == 2  # \r\n and \r → one Enter each
    assert all(k[1] not in (0x0A, 0x0D) for k in keys)


# --- key combos ---------------------------------------------------------------------------

def test_combo_order():
    ctrl, shift, tab = si.VK["ctrl"], si.VK["shift"], si.VK["tab"]
    assert _keys(combo_events("ctrl+shift+tab")) == [
        (ctrl, 0, 0), (shift, 0, 0), (tab, 0, 0), (tab, 0, UP), (shift, 0, UP), (ctrl, 0, UP)]


def test_letter_and_extended_keys():
    assert _keys(combo_events("ctrl+a"))[1] == (0x41, 0, 0)
    assert _keys(combo_events("left")) == [(0x25, 0, EXT), (0x25, 0, EXT | UP)]


@pytest.mark.parametrize("combo", ["win+r", "ctrl+f12", "a+ctrl", "ctrl+ctrl+a", ""])
def test_unknown_or_malformed_combos_raise(combo):
    with pytest.raises(ValueError):
        combo_events(combo)


# --- mouse --------------------------------------------------------------------------------

@pytest.mark.parametrize("width,height", [(1920, 1080), (2560, 1440), (2880, 1800), (3840, 2160)])
def test_normalize_lands_on_the_same_pixel_under_both_roundings(width, height):
    for x in list(range(0, 50)) + list(range(width - 50, width)) + [width // 2]:
        nx, _ = normalize(x, 0, width, height)
        assert 0 <= nx <= 65535
        assert nx * width // 65536 == x
        assert nx * width // 65535 == x
    for y in [0, 1, height // 2, height - 2, height - 1]:
        _, ny = normalize(0, y, width, height)
        assert ny * height // 65536 == y and ny * height // 65535 == y


@pytest.mark.parametrize("x,y", [(-1, 0), (0, -1), (1920, 0), (0, 1080)])
def test_normalize_refuses_off_monitor(x, y):
    with pytest.raises(ValueError):
        normalize(x, y, 1920, 1080)


def test_buttons_and_wheel():
    flags = [e.mi.dwFlags for e in si.button_events("left", count=2)]
    assert flags == [si.MOUSEEVENTF_LEFTDOWN, si.MOUSEEVENTF_LEFTUP] * 2
    right = [e.mi.dwFlags for e in si.button_events("right")]
    assert right == [si.MOUSEEVENTF_RIGHTDOWN, si.MOUSEEVENTF_RIGHTUP]
    down = si.wheel_events(-3)[0].mi
    assert down.dwFlags == si.MOUSEEVENTF_WHEEL and down.mouseData == (-360) & 0xFFFFFFFF
    assert all(e.mi.dwExtraInfo == TAG for e in si.button_events("left") + si.wheel_events(1))


# --- Sender -------------------------------------------------------------------------------

def test_sender_sends_each_event_tagged():
    user32 = FakeSendInput()
    fake_sender(user32).type_text("Córdoba", stopped=lambda: False)
    assert len(user32.events) == 14
    assert all(e[-1] == TAG for e in user32.events)
    assert [e[2] for e in user32.events[::2]] == [ord(c) for c in "Córdoba"]


def test_type_checks_stopped_between_chunks_only():
    user32, checks = FakeSendInput(), []

    def stopped():
        checks.append(len(user32.events))
        return False

    fake_sender(user32).type_text("x" * 45, stopped)
    assert checks == [40, 80]  # before chunk 2 (20 chars = 40 events) and chunk 3


def test_stopped_mid_type_halts_at_the_chunk_boundary():
    user32 = FakeSendInput()
    with pytest.raises(InputStopped):
        fake_sender(user32).type_text("y" * 200, stopped=lambda: True)
    assert len(user32.events) == 2 * si.TYPE_CHUNK  # only the first chunk went out


def test_hotkey_is_checked_before_every_event():
    user32 = FakeSendInput()
    budget = iter([False] * 5 + [True])
    sender = fake_sender(user32, lambda: next(budget))
    with pytest.raises(InputStopped):
        sender.type_text("abcdef", lambda: False)
    assert sender.sent == 5  # a, a-up, b, b-up, c: stopped before c-up...
    assert user32.events[-1][1:4] == (0, ord("c"), si.KEYEVENTF_UNICODE | si.KEYEVENTF_KEYUP)
    assert len(user32.events) == 6 and not sender.holding  # ...which the release sends


def test_stop_mid_combo_releases_the_modifiers():
    user32 = FakeSendInput()
    budget = iter([False] * 2 + [True] * 10)  # ctrl down, a down, then STOPPED
    sender = fake_sender(user32, lambda: next(budget))
    with pytest.raises(InputStopped):
        sender.send(combo_events("ctrl+a"))
    ups = [(e[1], e[3]) for e in user32.events[2:]]
    assert ups == [(ord("A"), si.KEYEVENTF_KEYUP), (si.VK["ctrl"], si.KEYEVENTF_KEYUP)]
    assert not sender.holding


def test_blocked_sendinput_releases_a_held_button():
    class BlockAfter(FakeSendInput):
        def SendInput(self, n, arr, size):
            super().SendInput(n, arr, size)
            return 1 if len(self.events) <= 1 else 0  # the 2nd event is blocked

    user32 = BlockAfter()
    sender = fake_sender(user32)
    sender.send(si.button_down("left"))
    with pytest.raises(InputError):
        sender.move(5, 5, 100, 100)
    assert user32.events[-1][4] == si.MOUSEEVENTF_LEFTUP and not sender.holding


def test_completed_events_hold_nothing():
    sender = fake_sender(FakeSendInput())
    sender.send(combo_events("ctrl+shift+tab") + si.button_events("right", 2))
    sender.type_text("Córdoba\n", lambda: False)
    assert not sender.holding and sender.released == 0


def test_blocked_sendinput_raises():
    with pytest.raises(InputError):
        fake_sender(FakeSendInput(accept=0)).send(combo_events("enter"))
