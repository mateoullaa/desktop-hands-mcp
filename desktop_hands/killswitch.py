"""Kill switches: the Ctrl+Shift+F12 hotkey thread and the takeover poller. Both latch STOPPED.

Contract: docs/spec-safety.md, "STOPPED (both kill switches latch it)". Pure logic over injected
APIs (winapi.HotkeyApi and winapi.Win32.cursor_pos for real; tests/fakes.py for tests), so the
unit tests never register a real hotkey or read the real cursor.

Fail closed throughout: a hotkey that can't be registered blocks startup; a kill-switch thread
that dies, or a cursor that can't be read during a run, latches STOPPED.
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Callable

from desktop_hands.state import StopFlag

log = logging.getLogger("desktop_hands")

MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_NOREPEAT = 0x0001, 0x0002, 0x0004, 0x4000
VK_F12 = 0x7B
HOTKEY_NAME = "Ctrl+Shift+F12"  # no Alt: Handy (dictation) grabs Left Ctrl + Left Alt (2026-11-26)
WM_HOTKEY = 0x0312
HOTKEY_ID = 0x4448  # any id in 0x0000-0xBFFF works for a thread hotkey
HOTKEY_MODS = MOD_CONTROL | MOD_SHIFT | MOD_NOREPEAT
REGISTER_TIMEOUT = 5.0

POLL_SECONDS = 0.05
TOLERANCE_PX = 4  # a move we sent may land a pixel or two off after Windows' rounding


class KillSwitchError(RuntimeError):
    """The hotkey could not be registered. The server must refuse to start."""


def _latch(stop: StopFlag, reason: str) -> None:
    """stop.set() keeps the in-memory latch even if the file write fails; log, never raise."""
    try:
        stop.set(reason)
    except OSError as exc:
        log.error("STOPPED (%s) latched in memory, but the flag file write failed: %s",
                  reason, exc)


class Hotkey:
    """RegisterHotKey(Ctrl+Shift+F12) on its own thread, with its own message loop.

    `api` is used only from that thread (a thread hotkey posts WM_HOTKEY to the queue of the
    thread that registered it). WM_HOTKEY latches STOPPED and `fired`.
    """

    def __init__(self, api, stop: StopFlag) -> None:
        self.api = api
        self.stop = stop
        self.fired = False
        self._registered = threading.Event()
        self._ok = False
        self._closing = False
        self._thread_id: int | None = None
        self._thread = threading.Thread(target=self._run, name="desktop-hands-hotkey",
                                        daemon=True)

    def start(self, timeout: float = REGISTER_TIMEOUT) -> None:
        """Start the thread and wait for registration. Raises KillSwitchError on failure."""
        self._thread.start()
        if not self._registered.wait(timeout) or not self._ok:
            self._closing = True  # the thread exits (or never looped): that is not a death
            raise KillSwitchError(f"could not register the kill hotkey {HOTKEY_NAME} "
                                  "(another program, or another desktop-hands, holds it)")

    def alive(self) -> bool:
        return self._thread.is_alive()

    def close(self) -> None:
        """Shutdown only (tests, server exit): ends the loop without latching STOPPED."""
        self._closing = True
        if self._thread_id is not None:
            self.api.post_quit(self._thread_id)
        self._thread.join(timeout=2.0)

    def _run(self) -> None:
        try:
            self._thread_id = self.api.thread_id()
            self._ok = bool(self.api.register(HOTKEY_ID, HOTKEY_MODS, VK_F12))
        except Exception:
            log.exception("kill hotkey registration raised")
            self._ok = False
        finally:
            self._registered.set()
        if not self._ok:
            return
        try:
            while True:
                ret, message, wparam = self.api.get_message()
                if ret == 0:          # WM_QUIT
                    break
                if ret == -1:         # GetMessage error
                    raise OSError("GetMessageW failed")
                if message == WM_HOTKEY and wparam == HOTKEY_ID:
                    _latch(self.stop, "hotkey")  # the file first: interrupted() reads it
                    self.fired = True
                    log.warning("kill hotkey pressed: STOPPED")
        except Exception:
            log.exception("kill hotkey loop failed")
        finally:
            try:
                self.api.unregister(HOTKEY_ID)
            except Exception:
                pass
            if not self._closing:
                _latch(self.stop, "hotkey thread died")


class Takeover:
    """Polls the cursor about every 50 ms, armed only while `run_active()` is true.

    Each time it arms it takes a new baseline. The Sender calls expect(x, y) *before* each of its
    own moves, so a poll that lands between SendInput and the next poll accepts both the old
    position and the new one. Any other position (beyond TOLERANCE_PX) latches STOPPED.
    """

    def __init__(self, cursor_pos: Callable[[], "tuple[int, int] | None"], stop: StopFlag,
                 run_active: Callable[[], bool], interval: float = POLL_SECONDS,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self.cursor_pos = cursor_pos
        self.stop = stop
        self.run_active = run_active
        self.interval = interval
        self.sleep = sleep
        self.tripped = False
        self.armed = False
        self._lock = threading.Lock()
        self._accepted: list[tuple[int, int]] = []  # current reference + pending own moves
        self._closing = False
        self._thread = threading.Thread(target=self._loop, name="desktop-hands-takeover",
                                        daemon=True)

    # --- called by the Sender (tool thread) ---
    def expect(self, x: int, y: int) -> None:
        with self._lock:
            self._accepted.append((x, y))

    # --- the poll, one tick (tests drive this directly) ---
    def poll_once(self) -> None:
        if self.stop.is_set():
            # Stopped (by either switch): stay disarmed until Mateo deletes the file.
            if self.armed:
                with self._lock:
                    self.armed = False
                    self._accepted = []
            return
        if self.tripped:
            self.tripped = False  # Mateo deleted STOPPED: start fresh, next arming re-baselines
        if not self.run_active():
            if self.armed:
                with self._lock:
                    self.armed = False
                    self._accepted = []
            return
        pos = self.cursor_pos()
        if pos is None:
            self._trip("takeover: cursor position unreadable during a run")
            return
        with self._lock:
            if not self.armed:
                # Arming: new baseline. Keep moves expected since the run started: one may have
                # been announced but not sent yet when this poll read the cursor.
                self.armed = True
                self._accepted = [pos] + self._accepted
                return
            for i in range(len(self._accepted) - 1, -1, -1):  # newest first
                ax, ay = self._accepted[i]
                if abs(pos[0] - ax) <= TOLERANCE_PX and abs(pos[1] - ay) <= TOLERANCE_PX:
                    self._accepted = self._accepted[i:]  # older references are behind us
                    return
        self._trip("takeover")

    def _trip(self, reason: str) -> None:
        _latch(self.stop, reason)
        self.tripped = True
        log.warning("%s: STOPPED", reason)

    # --- the thread ---
    def start(self) -> None:
        self._thread.start()

    def alive(self) -> bool:
        return self._thread.is_alive()

    def close(self) -> None:
        self._closing = True
        self._thread.join(timeout=2.0)

    def _loop(self) -> None:
        try:
            while not self._closing:
                self.poll_once()
                self.sleep(self.interval)
        except Exception:
            log.exception("takeover poller failed")
        finally:
            if not self._closing:
                self.tripped = True
                _latch(self.stop, "takeover thread died")


class KillSwitches:
    """Both switches. `interrupted()` is what the Sender asks before every event.

    STOPPED (the file, or memory if it couldn't be written) is the latch: deleting the file
    unlocks without a reconnect (Mateo, 2026-11-26). A dead switch thread never unlocks."""

    def __init__(self, hotkey: Hotkey, takeover: Takeover, stop: StopFlag) -> None:
        self.hotkey = hotkey
        self.takeover = takeover
        self.stop = stop

    def start(self) -> None:
        self.hotkey.start()   # raises KillSwitchError: refuse to start
        self.takeover.start()

    def interrupted(self) -> bool:
        return (self.stop.is_set()
                or not self.hotkey.alive() or not self.takeover.alive())

    def close(self) -> None:
        self.hotkey.close()
        self.takeover.close()
