"""Rule 5 (target checks), rule 6 (focus) and the server's own integrity check.

Contract: docs/spec-safety.md, "Guard order" and "Input integrity"; docs/spec-tools.md for the
target_window id. Pure logic over an `api` object.
"""

from __future__ import annotations

import time
from typing import Callable

from desktop_hands import capture
from desktop_hands.denylist import Denylist

INTEGRITY_HIGH = 0x3000  # SECURITY_MANDATORY_HIGH_RID; System is 0x4000
LEVEL_NAMES = {0x0000: "Untrusted", 0x1000: "Low", 0x2000: "Medium", 0x2100: "Medium Plus",
               0x3000: "High", 0x4000: "System", 0x5000: "Protected"}


def level_name(level: int) -> str:
    return LEVEL_NAMES.get(level, hex(level))


class KnownWindows:
    """target_window ids the server has handed out (via list_windows), with their pid. An id
    that was never listed, or whose HWND now belongs to another process, is refused."""

    def __init__(self) -> None:
        self._pids: dict[int, int] = {}

    def record(self, hwnd: int, pid: int) -> None:
        self._pids[hwnd] = pid

    def refusal(self, api, hwnd) -> str | None:
        if not isinstance(hwnd, int) or isinstance(hwnd, bool) or hwnd not in self._pids:
            return f"unknown target_window {hwnd!r}, call list_windows"
        if not api.is_window(hwnd):
            return f"target_window {hwnd} is gone, call list_windows"
        if api.pid(hwnd) != self._pids[hwnd]:
            return f"target_window {hwnd} now belongs to another process, call list_windows"
        return None


def elevation_refusal(api, hwnd: int) -> str | None:
    """Rule 5: refuse an elevated target, or one whose integrity level can't be read. Windows
    would silently drop our input to it anyway (UIPI)."""
    level = api.integrity_level(api.pid(hwnd))
    if level is None:
        return "target integrity level can't be read, refusing"
    if level >= INTEGRITY_HIGH:
        return f"target is elevated ({level_name(level)} integrity), refusing"
    return None


def make_target_check(api, known: KnownWindows, denylist: Denylist) -> Callable:
    """Rule 5 in order: the id is valid → NO-INPUT → elevation → primary monitor."""
    def check(hwnd) -> str | None:
        return (known.refusal(api, hwnd)
                or denylist.no_input_refusal(hwnd)
                or elevation_refusal(api, hwnd)
                or capture.primary_refusal(api, hwnd))
    return check


def make_focus(api, sleep: Callable[[float], None] = time.sleep,
               settle: float = 0.05) -> Callable:
    """Rule 6: restore if minimized → bring to the foreground → verify, retrying once.
    Sends no keyboard or mouse input (api.set_foreground uses AttachThreadInput, not an Alt
    tap, so nothing reaches whatever window is in front now)."""
    def focus(hwnd: int) -> str | None:
        if api.is_minimized(hwnd):
            api.restore(hwnd)
        for _ in range(2):
            if api.foreground() == hwnd:
                return None
            api.set_foreground(hwnd)
            sleep(settle)
        if api.foreground() == hwnd:
            return None
        return "focus check failed: the window did not come to the foreground"
    return focus


def own_integrity_refusal(api) -> str | None:
    """Startup (Mateo, 2026-11-21): the server must not run elevated. Unreadable fails closed."""
    level = api.own_integrity_level()
    if level is None:
        return "can't read the server's own integrity level"
    if level >= INTEGRITY_HIGH:
        return (f"the server runs at {level_name(level)} integrity; start Claude Code "
                "from an unelevated (Medium) session")
    return None
