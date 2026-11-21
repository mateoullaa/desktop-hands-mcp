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
