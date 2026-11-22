"""Window listing. Pure logic over an `api` object (real: winapi.Win32; tests: a fake)."""

from __future__ import annotations

from desktop_hands.denylist import REDACTED, Denylist


def is_app_window(api, hwnd: int) -> bool:
    """What list_windows lists: visible, uncloaked, titled, not a tool window. Popups, menus
    and dropdowns usually fail this test; another app window passes it."""
    return (api.is_visible(hwnd) and not api.is_cloaked(hwnd) and not api.is_tool_window(hwnd)
            and bool(api.title(hwnd)))


def list_windows(api, denylist: Denylist) -> list[dict]:
    """Visible, uncloaked, titled top-level windows that are not tool windows.

    NO-CAPTURE windows are listed with the title redacted and `no_capture: true`, so Claude
    knows they exist (and why a screenshot refuses) without reading them. `id` is the HWND;
    callers keep `pid` so a later action can check that the id still belongs to the same process.
    """
    foreground = api.foreground()
    explorer = denylist.explorer_paths()
    out = []
    for hwnd in api.top_level_windows():
        if not is_app_window(api, hwnd):
            continue
        title = api.title(hwnd)
        confidential = denylist.is_confidential(hwnd, explorer)
        pid = api.pid(hwnd)
        r = api.rect(hwnd)
        out.append({
            "id": hwnd,
            "title": REDACTED if confidential else title,
            "no_capture": confidential,
            "process": api.process_name(pid),
            "pid": pid,
            "class_name": api.class_name(hwnd),
            "rect": {"left": r.left, "top": r.top, "right": r.right, "bottom": r.bottom},
            "minimized": api.is_minimized(hwnd),
            "foreground": hwnd == foreground,
        })
    return out
