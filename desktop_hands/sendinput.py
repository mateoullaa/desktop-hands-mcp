"""Tagged SendInput events: structs, pure event builders, and a Sender over an injected `user32`.

Contract: docs/spec-safety.md, "Input integrity". Every event carries TAG in dwExtraInfo. The
real `user32` comes from winapi.load_user32(); tests pass a fake, so nothing here touches the
desktop on its own.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
from typing import Callable, Iterable

TAG = 0x44484E44  # "DHND": marks our own events (takeover detection and the log rely on it)

INPUT_MOUSE, INPUT_KEYBOARD = 0, 1
KEYEVENTF_EXTENDEDKEY, KEYEVENTF_KEYUP, KEYEVENTF_UNICODE = 0x0001, 0x0002, 0x0004
MOUSEEVENTF_MOVE, MOUSEEVENTF_ABSOLUTE = 0x0001, 0x8000
MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP = 0x0002, 0x0004
MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP = 0x0008, 0x0010
MOUSEEVENTF_WHEEL = 0x0800
WHEEL_DELTA = 120
TYPE_CHUNK = 20

# Virtual-key codes for the names the `key` allowlist uses (the allowlist itself is task 9).
VK = {
    "backspace": 0x08, "tab": 0x09, "enter": 0x0D, "shift": 0x10, "ctrl": 0x11, "alt": 0x12,
    "esc": 0x1B, "space": 0x20, "pageup": 0x21, "pagedown": 0x22, "end": 0x23, "home": 0x24,
    "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28, "delete": 0x2E, "f5": 0x74,
    **{chr(c): c - 32 for c in range(ord("a"), ord("z") + 1)},  # 'a' → 0x41 ('A')
}
# Keys that need KEYEVENTF_EXTENDEDKEY when sent by virtual key.
EXTENDED = {VK[k] for k in ("pageup", "pagedown", "end", "home", "left", "up", "right", "down",
                            "delete")}
MODIFIERS = ("ctrl", "alt", "shift")


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wt.LONG), ("dy", wt.LONG), ("mouseData", wt.DWORD),
                ("dwFlags", wt.DWORD), ("time", wt.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wt.WORD), ("wScan", wt.WORD), ("dwFlags", wt.DWORD),
                ("time", wt.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", wt.DWORD), ("wParamL", wt.WORD), ("wParamH", wt.WORD)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", wt.DWORD), ("u", _INPUTUNION)]


class InputStopped(Exception):
    """The kill hotkey fired or STOPPED was set mid-action. The tool must answer STOPPED."""


class FocusLost(Exception):
    """The target window stopped being the foreground window mid-action."""


class InputError(Exception):
    """SendInput inserted fewer events than asked (e.g. blocked by UIPI)."""


# --- pure builders ------------------------------------------------------------------------

def _key(vk: int = 0, scan: int = 0, flags: int = 0) -> INPUT:
    ev = INPUT(type=INPUT_KEYBOARD)
    ev.ki = KEYBDINPUT(wVk=vk, wScan=scan, dwFlags=flags, time=0, dwExtraInfo=TAG)
    return ev


def _mouse(flags: int, dx: int = 0, dy: int = 0, data: int = 0) -> INPUT:
    ev = INPUT(type=INPUT_MOUSE)
    ev.mi = MOUSEINPUT(dx=dx, dy=dy, mouseData=data & 0xFFFFFFFF, dwFlags=flags, time=0,
                       dwExtraInfo=TAG)
    return ev


def _newlines(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def vk_press(vk: int) -> list[INPUT]:
    ext = KEYEVENTF_EXTENDEDKEY if vk in EXTENDED else 0
    return [_key(vk, flags=ext), _key(vk, flags=ext | KEYEVENTF_KEYUP)]


def unicode_events(text: str) -> list[INPUT]:
    """KEYEVENTF_UNICODE down/up per UTF-16 code unit (so surrogate pairs work).
    Newlines and tabs go as Enter/Tab presses: apps don't treat U+000A as a key."""
    events: list[INPUT] = []
    for ch in _newlines(text):
        if ch == "\n":
            events += vk_press(VK["enter"])
        elif ch == "\t":
            events += vk_press(VK["tab"])
        else:
            data = ch.encode("utf-16-le")
            for i in range(0, len(data), 2):
                unit = int.from_bytes(data[i:i + 2], "little")
                events += [_key(scan=unit, flags=KEYEVENTF_UNICODE),
                           _key(scan=unit, flags=KEYEVENTF_UNICODE | KEYEVENTF_KEYUP)]
    return events


def combo_events(combo: str) -> list[INPUT]:
    """'ctrl+shift+tab' → modifiers down, key down/up, modifiers up (reverse). Any name missing
    from VK raises ValueError; which combos are *allowed* is the allowlist's job (task 9)."""
    parts = [p.strip().lower() for p in combo.split("+")]
    if not parts or any(p not in VK for p in parts):
        raise ValueError(f"unknown key in combo: {combo}")
    *mods, key = parts
    if any(m not in MODIFIERS for m in mods) or len(set(mods)) != len(mods):
        raise ValueError(f"bad modifiers in combo: {combo}")
    down = [_key(VK[m]) for m in mods]
    up = [_key(VK[m], flags=KEYEVENTF_KEYUP) for m in reversed(mods)]
    return down + vk_press(VK[key]) + up


def normalize(x: int, y: int, width: int, height: int) -> tuple[int, int]:
    """Primary-monitor pixel → SendInput absolute coordinates (0..65535). Aims at the pixel
    centre, so either Windows rounding (÷65536 or ÷65535) lands on the same pixel."""
    if not (0 <= x < width and 0 <= y < height):
        raise ValueError(f"({x}, {y}) is outside the primary monitor ({width}x{height})")
    nx = min(65535, int((x + 0.5) * 65536 / width))
    ny = min(65535, int((y + 0.5) * 65536 / height))
    return nx, ny


def move_events(x: int, y: int, width: int, height: int) -> list[INPUT]:
    nx, ny = normalize(x, y, width, height)
    return [_mouse(MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE, nx, ny)]


_BUTTONS = {"left": (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP),
            "right": (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP)}


def button_events(button: str, count: int = 1) -> list[INPUT]:
    down, up = _BUTTONS[button]
    return [_mouse(down), _mouse(up)] * count


def button_down(button: str) -> list[INPUT]:
    return [_mouse(_BUTTONS[button][0])]


def button_up(button: str) -> list[INPUT]:
    return [_mouse(_BUTTONS[button][1])]


def wheel_events(notches: int) -> list[INPUT]:
    """Positive = away from the user (scroll up)."""
    return [_mouse(MOUSEEVENTF_WHEEL, data=notches * WHEEL_DELTA)]


# --- sending ------------------------------------------------------------------------------

def _track(held: dict, ev: INPUT) -> None:
    """Update the held-down map after `ev` was sent."""
    if ev.type == INPUT_KEYBOARD:
        k = ev.ki
        unicode = bool(k.dwFlags & KEYEVENTF_UNICODE)
        ident = ("u", k.wScan) if unicode else ("vk", k.wVk)
        if k.dwFlags & KEYEVENTF_KEYUP:
            held.pop(ident, None)
        else:
            held[ident] = _key(k.wVk, k.wScan, k.dwFlags | KEYEVENTF_KEYUP)
        return
    flags = ev.mi.dwFlags
    for down, up in _BUTTONS.values():
        if flags & down:
            held[("button", down)] = _mouse(up)
        if flags & up:
            held.pop(("button", down), None)


class Sender:
    """Sends events one at a time, asking `interrupted()` (the kill switches) before each.

    `expect_move(x, y)` (killswitch.Takeover.expect) is told every cursor move before it is sent,
    so takeover detection never mistakes our own moves for the user's. No default on purpose.
    """

    def __init__(self, user32, *, interrupted: Callable[[], bool],
                 expect_move: Callable[[int, int], None]) -> None:
        self.user32 = user32
        self.interrupted = interrupted
        self.expect_move = expect_move
        self.sent = 0
        self.released = 0
        self._held: dict[tuple, INPUT] = {}  # key/button held down → the event that releases it

    def move(self, x: int, y: int, width: int, height: int) -> None:
        """Absolute move to primary-monitor pixel (x, y), announced to takeover detection first."""
        events = move_events(x, y, width, height)  # validates the point before announcing it
        if self.interrupted():
            raise InputStopped("kill switch")
        self.expect_move(x, y)
        self.send(events)

    def send(self, events: Iterable[INPUT], still_focused: Callable[[], bool] | None = None
             ) -> None:
        """Any failure (kill switch, blocked SendInput, lost focus) first releases every key and
        button this Sender still holds down, so a stop mid-combo or mid-drag never leaves Ctrl
        or the mouse button stuck for the user. `still_focused`, when given, is checked before
        every event too."""
        try:
            for ev in events:
                if self.interrupted():
                    raise InputStopped("kill switch")
                if still_focused is not None and not still_focused():
                    raise FocusLost("the target window lost the foreground")
                arr = (INPUT * 1)(ev)
                if self.user32.SendInput(1, arr, ctypes.sizeof(INPUT)) != 1:
                    raise InputError("SendInput was blocked (UIPI or a secure desktop)")
                self.sent += 1
                _track(self._held, ev)
        except BaseException:
            self.release_held()
            raise

    @property
    def holding(self) -> bool:
        return bool(self._held)

    def release_held(self) -> None:
        """Key-up / button-up for everything still held, newest first. Release only, so it skips
        the kill-switch check on purpose; errors are swallowed (best effort).

        If a mouse button is held (a drag or a click cut short), Esc goes first: it cancels a
        drag in progress, so the button-up can't drop the dragged thing into whatever window
        is under the cursor now (the user may have moved it onto a terminal)."""
        held, self._held = list(self._held.values()), {}
        if any(ev.type == INPUT_MOUSE for ev in held):
            held = held + vk_press(VK["esc"])[::-1]  # sent reversed: esc down, esc up, then rest
        for ev in reversed(held):
            try:
                self.user32.SendInput(1, (INPUT * 1)(ev), ctypes.sizeof(INPUT))
                self.released += 1
            except Exception:
                pass

    def type_text(self, text: str, stopped: Callable[[], bool],
                  still_focused: Callable[[], bool] | None = None) -> None:
        """Unicode typing in chunks of TYPE_CHUNK characters, checking STOPPED between chunks.
        `still_focused`, when given, is checked before every event: if another window took the
        foreground (a dialog, a notification), no further character may land there."""
        text = _newlines(text)
        for i in range(0, len(text), TYPE_CHUNK):
            if i and stopped():
                raise InputStopped("STOPPED")
            self.send(unicode_events(text[i:i + TYPE_CHUNK]), still_focused)
