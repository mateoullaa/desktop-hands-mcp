"""Window listing. Pure logic over an `api` object (real: winapi.Win32; tests: a fake)."""

from __future__ import annotations


def list_windows(api) -> list[dict]:
    """Visible, uncloaked, titled top-level windows that are not tool windows.

    No redaction yet (task 6 adds NO-CAPTURE). `id` is the HWND; callers keep `pid` so a later
    action can check that the id still belongs to the same process.
    """
    foreground = api.foreground()
    out = []
    for hwnd in api.top_level_windows():
        if not api.is_visible(hwnd) or api.is_cloaked(hwnd) or api.is_tool_window(hwnd):
            continue
        title = api.title(hwnd)
        if not title:
            continue
        pid = api.pid(hwnd)
        r = api.rect(hwnd)
        out.append({
            "id": hwnd,
            "title": title,
            "process": api.process_name(pid),
            "pid": pid,
            "class_name": api.class_name(hwnd),
            "rect": {"left": r.left, "top": r.top, "right": r.right, "bottom": r.bottom},
            "minimized": api.is_minimized(hwnd),
            "foreground": hwnd == foreground,
        })
    return out
