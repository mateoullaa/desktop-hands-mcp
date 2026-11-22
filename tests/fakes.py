"""Fake Win32 layers for unit tests. Nothing here touches the real desktop."""

from __future__ import annotations

import ctypes
from dataclasses import dataclass, field

from desktop_hands.sendinput import INPUT, INPUT_KEYBOARD
from desktop_hands.winapi import Rect


@dataclass
class FakeWindow:
    hwnd: int
    title: str = "window"
    pid: int | None = None  # default: unique per window (hwnd + 10000)
    process: str | None = "app.exe"
    class_name: str = "AppClass"
    rect: Rect = field(default_factory=lambda: Rect(0, 0, 800, 600))
    visible: bool = True
    cloaked: bool = False
    tool: bool = False
    minimized: bool = False
    integrity: int | None = 0x2000  # Medium; None = unreadable
    exists: bool = True
    takes_focus: bool = True        # False: SetForegroundWindow is ignored (foreground lock)

    def __post_init__(self) -> None:
        if self.pid is None:
            self.pid = self.hwnd + 10000


class FakeWin32:
    """`primary`: the primary monitor in physical pixels. `capture` returns a synthetic gradient,
    never real screen content."""

    def __init__(self, windows: list[FakeWindow], foreground: int | None = None,
                 primary: Rect = Rect(0, 0, 1920, 1080),
                 explorer: dict[int, list[str]] | None = None) -> None:
        self._w = {w.hwnd: w for w in windows}
        self._order = [w.hwnd for w in windows]
        self._fg = foreground
        self.primary = primary
        self.captures: list[Rect] = []
        # Explorer HWND → LocationURLs; None simulates a Shell.Application failure.
        self.explorer = {} if explorer is None else explorer
        self.shell_fails = False
        self.own_integrity: int | None = 0x2000  # the server's own level (Medium)
        self.calls: list[str] = []               # focus calls, in order
        self.cursor = FakeCursor()
        self.hotkey = FakeHotkeyApi()

    def cursor_pos(self): return self.cursor()
    def hotkey_api(self): return self.hotkey

    def explorer_locations(self):
        return None if self.shell_fails else self.explorer

    def primary_monitor(self): return self.primary

    def capture(self, region: Rect) -> bytes:
        self.captures.append(region)
        w, h = region.right - region.left, region.bottom - region.top
        row = bytes(v for x in range(w) for v in (x % 256, 0, 0))
        return row * h

    def top_level_windows(self): return list(self._order)
    def is_visible(self, h): return self._w[h].visible
    def is_cloaked(self, h): return self._w[h].cloaked
    def is_tool_window(self, h): return self._w[h].tool
    def is_minimized(self, h): return self._w[h].minimized
    def title(self, h): return self._w[h].title
    def class_name(self, h): return self._w[h].class_name
    def pid(self, h): return self._w[h].pid
    def process_name(self, pid):
        return next(w.process for w in self._w.values() if w.pid == pid)
    def rect(self, h): return self._w[h].rect
    def foreground(self): return self._fg

    # --- focus and integrity ---
    def _log(self, entry: str) -> None:
        self.calls.append(entry)

    def is_window(self, h): return h in self._w and self._w[h].exists
    def restore(self, h):
        self._log(f"restore:{h}")
        self._w[h].minimized = False
    def set_foreground(self, h):
        self._log(f"set_foreground:{h}")
        if self._w[h].takes_focus:
            self._fg = h
    def integrity_level(self, pid):
        return next(w.integrity for w in self._w.values() if w.pid == pid)
    def own_integrity_level(self): return self.own_integrity


class FakeSendInput:
    """A `user32` stand-in for Sender: records each event as a plain tuple, never sends."""

    def __init__(self, accept: int = 1) -> None:
        self.accept = accept  # SendInput's return value per call (1 = inserted)
        self.events: list[tuple] = []

    def SendInput(self, n, arr, size):
        assert n == 1 and size == ctypes.sizeof(INPUT)
        ev = arr[0]
        if ev.type == INPUT_KEYBOARD:
            k = ev.ki
            self.events.append(("key", k.wVk, k.wScan, k.dwFlags, k.dwExtraInfo))
        else:
            m = ev.mi
            self.events.append(("mouse", m.dx, m.dy, m.mouseData, m.dwFlags, m.dwExtraInfo))
        return self.accept


class FakeHotkeyApi:
    """killswitch.Hotkey's api: `register_ok` is RegisterHotKey's result; push() queues what
    GetMessageW would return, and get_message() blocks on that queue like the real loop."""

    def __init__(self, register_ok: bool = True) -> None:
        import queue

        self.register_ok = register_ok
        self.registered: list[tuple[int, int, int]] = []
        self.unregistered: list[int] = []
        self._q: queue.Queue = queue.Queue()

    def thread_id(self): return 7
    def register(self, hotkey_id, mods, vk):
        self.registered.append((hotkey_id, mods, vk))
        return self.register_ok
    def unregister(self, hotkey_id): self.unregistered.append(hotkey_id)
    def push(self, ret: int, message: int = 0, wparam: int = 0) -> None:
        self._q.put((ret, message, wparam))
    def get_message(self):
        item = self._q.get(timeout=5)
        if isinstance(item, BaseException):
            raise item
        return item
    def post_quit(self, thread_id): self.push(0)


class FakeCursor:
    """The cursor for killswitch.Takeover. `pos = None` simulates GetCursorPos failing."""

    def __init__(self, x: int = 100, y: int = 100) -> None:
        self.pos: tuple[int, int] | None = (x, y)

    def __call__(self): return self.pos


class FakeUser32:
    """Records DPI calls. `set_ok`: SetProcessDpiAwarenessContext result; `already`: whether the
    current context already equals per-monitor-v2."""

    def __init__(self, set_ok: bool, already: bool = False) -> None:
        self.set_ok = set_ok
        self.already = already
        self.calls: list[str] = []

    def SetProcessDpiAwarenessContext(self, ctx):
        self.calls.append(f"set:{ctx.value}")
        return self.set_ok

    def GetThreadDpiAwarenessContext(self):
        self.calls.append("get")
        return "current"

    def AreDpiAwarenessContextsEqual(self, a, b):
        self.calls.append("equal")
        return self.already


def fake_sender(user32, interrupted=lambda: False):
    """A Sender over a fake user32 whose moves need no takeover bookkeeping."""
    from desktop_hands.sendinput import Sender

    return Sender(user32, interrupted=interrupted, expect_move=lambda x, y: None)
