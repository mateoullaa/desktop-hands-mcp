"""Fake Win32 layers for unit tests. Nothing here touches the real desktop."""

from __future__ import annotations

from dataclasses import dataclass, field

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
