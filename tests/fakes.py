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
    owner: int | None = None        # GA_ROOTOWNER (None: the window owns itself)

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
        self.at: dict[tuple[int, int], int | None] = {}  # window_at overrides by point
        self.clip_seq = 1
        self.clip_text: str | None = None
        self.clip_reads: list[int] = []
        self.clip_owner: int | None = None
        self.on_copy = None        # called by tests' SendInput fakes when ctrl+c lands
        self.launched: list[str] = []
        self.on_launch = None      # callable(exe): e.g. add a window

    def cursor_pos(self): return self.cursor()
    def hotkey_api(self): return self.hotkey

    def add_window(self, w: FakeWindow, top: bool = True) -> None:
        self._w[w.hwnd] = w
        self._order.insert(0 if top else len(self._order), w.hwnd)

    def window_at(self, x, y):
        """Topmost visible, non-minimized window whose rect holds (x, y), unless overridden."""
        if (x, y) in self.at:
            return self.at[(x, y)]
        for h in self._order:
            w = self._w[h]
            r = w.rect
            if w.visible and not w.minimized and r.left <= x < r.right and r.top <= y < r.bottom:
                return h
        return None

    def clipboard_sequence(self): return self.clip_seq
    def clipboard_owner(self): return self.clip_owner
    def clipboard_text(self, max_chars):
        self.clip_reads.append(max_chars)
        return None if self.clip_text is None else self.clip_text[:max_chars]

    def launch(self, exe):
        self.launched.append(exe)
        if self.on_launch:
            self.on_launch(exe)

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
    def root_owner(self, h): return self._w[h].owner or h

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


def fake_actions(api, guards, shots, denylist, known, log_root, user32=None, uia=None,
                 elements=None):
    """Actions over fakes (no sleeping, no real input). Returns (actions, lock, user32)."""
    import threading

    from desktop_hands.actionlog import ActionLog
    from desktop_hands.actions import Actions
    from desktop_hands.uitree import ElementStore

    user32 = user32 if user32 is not None else FakeSendInput()
    lock = threading.Lock()
    actions = Actions(api, guards, shots, fake_sender(user32), denylist, known,
                      ActionLog(log_root), uia=uia if uia is not None else FakeUia(),
                      elements=elements if elements is not None else ElementStore(),
                      lock=lock, sleep=lambda s: None, settle=0)
    return actions, lock, user32


@dataclass
class FakeNode:
    """A UIA element for FakeUia. `rect` in physical pixels."""
    rid: tuple
    ctype: str = "ButtonControl"
    name: str = ""
    rect: Rect = field(default_factory=lambda: Rect(10, 10, 50, 30))
    offscreen: bool = False
    password: bool = False
    value: str | None = None
    children: list = field(default_factory=list)


class FakeUia:
    """uia.UiaBackend over FakeNode trees (hwnd -> root). Same walk contract, no COM.
    `value_reads` records which nodes had their value read (password nodes must never)."""

    def __init__(self, trees: dict | None = None) -> None:
        self.trees = trees or {}
        self.fail = False
        self.walks = 0
        self.value_reads: list[tuple] = []
        self.at: dict[tuple[int, int], list[tuple]] = {}  # ancestry_at overrides

    def walk(self, hwnd, max_depth, visit, seconds, visit_cap=5000, cancel=None):
        from desktop_hands.uitree import RawNode

        self.walks += 1
        if self.fail:
            raise RuntimeError("COM error")
        root = self.trees.get(hwnd)
        if root is None:
            raise RuntimeError("no UIA element for that window")
        stack, count = [(root, 0)], 0
        while stack:
            if count >= visit_cap or (cancel is not None and cancel.is_set()):
                return False
            node, depth = stack.pop()
            count += 1

            def value(node=node):
                self.value_reads.append(node.rid)
                return node.value

            raw = RawNode(node.rid, node.ctype, node.name, node.rect, node.offscreen,
                          node.password, depth, depth >= max_depth and bool(node.children),
                          value)
            if not visit(raw):
                return False
            if depth < max_depth:
                stack.extend((c, depth + 1) for c in reversed(node.children))
        return True

    def hit_at(self, x, y):
        """Hit-testing like uia.UiaBackend.hit_at: the deepest on-screen node holding (x, y) in
        the first tree that holds the point (unless overridden in `at`)."""
        if self.fail:
            raise RuntimeError("COM error")
        if (x, y) in self.at:
            return self.at[(x, y)]

        def inside(n):
            r = n.rect
            return not n.offscreen and r.left <= x < r.right and r.top <= y < r.bottom

        for root in self.trees.values():
            if not inside(root):
                continue
            chain, node = [root], root
            while True:
                nxt = next((c for c in reversed(node.children) if inside(c)), None)
                if nxt is None:
                    break
                chain.append(nxt)
                node = nxt
            return {"chain": [n.rid for n in reversed(chain)], "type": node.ctype,
                    "rect": node.rect}
        return {"chain": [], "type": "", "rect": None}
