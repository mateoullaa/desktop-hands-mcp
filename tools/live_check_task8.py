"""Task 8 live checks. ACTS ON THE REAL DESKTOP: run only with the user present and their OK.

    python tools/live_check_task8.py type       # "Córdoba" in Notepad + mouse landing at 125%
    python tools/live_check_task8.py hotkey     # Ctrl+Shift+F12 during a slow 200-char type
    python tools/live_check_task8.py takeover   # move the mouse during a run
    python tools/live_check_task8.py levels     # read-only: process, integrity, no_capture

Before a run: close every Notepad window, password managers and confidential windows, and keep
the MCP server disconnected (it holds the hotkey, so registration here would fail). The input
phases go through the real server code: the guard pipeline (rules 1-6, so the focus check uses
AttachThreadInput), the kill switches and the tagged Sender. They type only into a new empty
file under %TEMP%. Never prints window titles or paths. Never clears STOPPED: the user deletes
~/.desktop-hands/STOPPED himself.
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from desktop_hands import settings_check, winapi, windows  # noqa: E402
from desktop_hands.denylist import Denylist, load_config  # noqa: E402
from desktop_hands.guards import Guards, Refused  # noqa: E402
from desktop_hands.killswitch import (Hotkey, KillSwitchError, KillSwitches,  # noqa: E402
                                      Takeover)
from desktop_hands.sendinput import InputStopped, Sender  # noqa: E402
from desktop_hands.state import RunState, StopFlag  # noqa: E402
from desktop_hands.targets import (KnownWindows, level_name, make_focus,  # noqa: E402
                                   make_target_check, own_integrity_refusal)

PACE_SECONDS = 0.05  # hotkey phase only: 400 events ≈ 20 s, time enough to press the hotkey


class Paced:
    """Wraps user32 so each SendInput waits first (the hotkey phase needs a slow type)."""

    def __init__(self, user32, pace: float) -> None:
        self.user32, self.pace = user32, pace

    def SendInput(self, n, arr, size):
        time.sleep(self.pace)
        return self.user32.SendInput(n, arr, size)


def fail(msg: str) -> None:
    print(f"FAIL  {msg}")
    raise SystemExit(1)


def notepad_rows(api, denylist) -> list[dict]:
    return [r for r in windows.list_windows(api, denylist)
            if (r["process"] or "").lower() == "notepad.exe"]


def setup():
    stop = StopFlag()
    if stop.is_set():
        fail(f"STOPPED is set. User: delete {stop.path} first.")
    refusal = settings_check.refusal()
    if refusal:
        fail(refusal)
    winapi.set_dpi_awareness(winapi.load_user32())
    api = winapi.Win32()
    refusal = own_integrity_refusal(api)
    if refusal:
        fail(refusal)
    denylist = Denylist(api, load_config())
    run = RunState()
    switches = KillSwitches(Hotkey(api.hotkey_api(), stop),
                            Takeover(api.cursor_pos, stop, run.run_active))
    try:
        switches.start()
    except KillSwitchError as exc:
        fail(f"{exc}. Is the desktop-hands MCP server connected? Disconnect it first.")
    known = KnownWindows()
    guards = Guards(stop, run, settings=settings_check.refusal,
                    target_check=make_target_check(api, known, denylist),
                    focus=make_focus(api), no_capture=denylist.no_capture_refusal,
                    before_act=lambda: None)
    return api, denylist, known, guards, switches, stop


def open_notepad(api, denylist, known) -> dict:
    if notepad_rows(api, denylist):
        fail("a Notepad window is already open: close every Notepad window first")
    target = Path(tempfile.gettempdir()) / "desktop-hands-live" / "task8.txt"
    target.parent.mkdir(exist_ok=True)
    target.write_text("", encoding="utf-8")
    subprocess.Popen(["notepad.exe", str(target)])
    end = time.monotonic() + 15
    while time.monotonic() < end:
        rows = notepad_rows(api, denylist)
        if rows:
            time.sleep(1.0)  # let it finish opening the file
            row = notepad_rows(api, denylist)[0]
            known.record(row["id"], row["pid"])
            print(f"Notepad window found (id {row['id']}, pid {row['pid']})")
            return row
        time.sleep(0.2)
    fail("Notepad did not open within 15 s")


def centre(row) -> tuple[int, int]:
    r = row["rect"]
    return (r["left"] + r["right"]) // 2, (r["top"] + r["bottom"]) // 2


def phase_type() -> None:
    api, denylist, known, guards, switches, stop = setup()
    row = open_notepad(api, denylist, known)
    mon = api.primary_monitor()
    sender = Sender(api.user32, interrupted=switches.interrupted,
                    expect_move=switches.takeover.expect)
    cx, cy = centre(row)
    points = [(cx, cy), (cx - 120, cy + 60), (cx + 120, cy - 60), (cx, cy)]
    deltas = []

    def act():
        for x, y in points:
            sender.move(x, y, mon.right, mon.bottom)
            time.sleep(0.3)  # let the poller see it land
            got = api.cursor_pos()
            deltas.append(None if got is None else (got[0] - x, got[1] - y))
        sender.type_text("Córdoba", stopped=stop.is_set)
        return {}

    print(f"Primary monitor {mon.right}x{mon.bottom} physical. Do not touch the mouse.")
    try:
        result = guards.action(row["id"], act)
    except Refused as exc:
        fail(f"refused: {exc}")
    except InputStopped as exc:
        fail(f"stopped ({exc}): the takeover poller tripped on our own moves?")
    print(f"guard pipeline passed: step {result['step']}, focus via AttachThreadInput OK")
    print(f"mouse landing deltas (px), want (0, 0): {deltas}")
    ok = all(d == (0, 0) for d in deltas)
    print(f"mouse normalization: {'PASS' if ok else 'CHECK'}")
    print(f"takeover tripped by our own moves: {switches.takeover.tripped} (want False)")
    print(f"STOPPED: {stop.is_set()} (want False)")
    print("User: Notepad should read exactly: Córdoba. Close it without saving.")
    switches.close()


def phase_hotkey() -> None:
    api, denylist, known, guards, switches, stop = setup()
    row = open_notepad(api, denylist, known)
    paced = Paced(api.user32, PACE_SECONDS)
    sender = Sender(paced, interrupted=switches.interrupted,
                    expect_move=switches.takeover.expect)
    text = ("0123456789" * 20)  # 200 chars

    def act():
        sender.type_text(text, stopped=stop.is_set)
        return {}

    print("Typing 200 chars over ~20 s. Press Ctrl+Shift+F12 any time during it.")
    t0 = time.monotonic()
    try:
        guards.action(row["id"], act)
        fail("the 200-char type finished: the hotkey did not stop it")
    except InputStopped:
        pass
    print(f"stopped after {time.monotonic() - t0:.1f} s, {sender.sent} of 400 events sent; "
          f"hotkey fired: {switches.hotkey.fired}")
    try:
        guards.action(row["id"], lambda: {})
        fail("the next call was not refused")
    except Refused as exc:
        print(f"next call refused: {exc}  (want: STOPPED, ask the user)")
    print(f"STOPPED file exists: {stop.path.exists()}")
    print(f"User: close Notepad without saving, then delete {stop.path} yourself.")
    switches.close()


def phase_takeover() -> None:
    api, denylist, known, guards, switches, stop = setup()
    row = open_notepad(api, denylist, known)
    mon = api.primary_monitor()
    sender = Sender(api.user32, interrupted=switches.interrupted,
                    expect_move=switches.takeover.expect)
    cx, cy = centre(row)
    guards.action(row["id"], lambda: (sender.move(cx, cy, mon.right, mon.bottom), {})[1])
    print("Run started. Wait 2 s, then move the mouse (within 30 s).")
    time.sleep(2.0)
    if switches.takeover.tripped:
        fail("tripped before the user moved the mouse (false positive)")
    end = time.monotonic() + 30
    while time.monotonic() < end and not switches.takeover.tripped:
        time.sleep(0.05)
    if not switches.takeover.tripped:
        fail("no takeover detected in 30 s")
    print("takeover detected: STOPPED latched")
    try:
        guards.action(row["id"], lambda: {})
        fail("the next call was not refused")
    except Refused as exc:
        print(f"next call refused: {exc}")
    print(f"User: close Notepad without saving, then delete {stop.path} yourself.")
    switches.close()


def phase_levels() -> None:
    """Read-only: every listed window's process, integrity level and no_capture flag."""
    winapi.set_dpi_awareness(winapi.load_user32())
    api = winapi.Win32()
    denylist = Denylist(api, load_config())
    for row in windows.list_windows(api, denylist):
        level = api.integrity_level(row["pid"])
        name = "unreadable" if level is None else level_name(level)
        print(f"{row['process']!s:<28} {name:<12} no_capture={row['no_capture']}")


PHASES = {"type": phase_type, "hotkey": phase_hotkey, "takeover": phase_takeover,
          "levels": phase_levels}

if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")  # Git Bash's console otherwise mangles "Córdoba"
    if len(sys.argv) != 2 or sys.argv[1] not in PHASES:
        fail(f"usage: live_check_task8.py {{{','.join(PHASES)}}}")
    PHASES[sys.argv[1]]()
