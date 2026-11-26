"""Action tools (task 9): click family, drag, scroll, type, key, focus, launch_app,
read_clipboard. Pure logic over injected parts; server.py only registers thin MCP wrappers.

Contract: docs/spec-tools.md ("Tools", "Results and errors") and docs/spec-safety.md ("Guard
order", "Input integrity"). Every call goes through Guards in spec order, under one lock shared
with the capture tools, so two calls never interleave their input or their screenshot ids.

Beyond the spec text, and only ever adding refusals:
- the point under a click, drag end or scroll must be on target_window (or a popup of the same
  process that is not NO-INPUT), checked after focus and before any input;
- `type` re-checks the foreground before every chunk;
- an interrupted action releases any key or mouse button it still holds (Sender.send).

Not a refusal, and no input: after each call, focus goes back to the window that was in front
when it started (spec "Focus return", 2026-11-26; `_give_focus_back`).
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Callable

from desktop_hands import capture, uitree, windows
from desktop_hands.actionlog import ActionLog
from desktop_hands.capture import ScreenshotStore
from desktop_hands.denylist import REFUSE_NO_CAPTURE, Denylist
from desktop_hands.guards import Guards, Refused
from desktop_hands.sendinput import (FocusLost, InputError, InputStopped, Sender, button_down,
                                     button_events, button_up, combo_events, wheel_events)
from desktop_hands.state import REFUSE_STOPPED
from desktop_hands.targets import KnownWindows
from desktop_hands.uitree import Element, ElementStore

log = logging.getLogger("desktop_hands")

KEY_ALLOWLIST = frozenset(
    ["enter", "tab", "shift+tab", "esc", "backspace", "delete", "up", "down", "left", "right",
     "home", "end", "pageup", "pagedown", "space", "f5"]
    + [f"ctrl+{k}" for k in
       "a c v x z y f l t w enter home end left right backspace".split()]
    + ["alt+left", "alt+right"])
COPY_COMBOS = frozenset({"ctrl+c", "ctrl+x"})
APPS = {"edge": "msedge.exe", "notepad": "notepad.exe"}

TARGET_MAX = 200          # the `target` description
TYPE_MAX = 1000           # characters per `type` call
SCROLL_MAX = 10           # wheel notches per `scroll` call
DRAG_STEPS = 10           # intermediate moves, so apps register a drag
CLIPBOARD_MAX = 2000
CLIPBOARD_WAIT = 1.0      # seconds to wait for the app to update the clipboard after ctrl+c
LAUNCH_WAIT = 10.0
LAUNCH_POLL = 0.25
POLL_SECONDS = 0.05       # clipboard polling
STABLE_POLLS = 3          # the copy counts once the sequence number holds for 150 ms
SETTLE_SECONDS = 0.3      # before the post-action image

REFUSE_FOCUS_LOST = "focus check failed: the window lost the foreground mid-action"
REFUSE_NOT_IN_FRONT = ("screenshot_id was taken while target_window was not in front: call "
                       "focus on target_window, then use the image it returns")
REFUSE_NO_COPY = "read_clipboard: no ctrl+c or ctrl+x by the agent in this run"
REFUSE_CLIP_CHANGED = "read_clipboard: the clipboard changed since the agent's copy"
REFUSE_NOTEPAD_CONTENT = ("launch_app: Notepad opened with existing content (a restored session "
                          "or file). Don't touch that window: ask Mateo to close it and set "
                          "Notepad to start a new session")
REFUSE_NOTEPAD_UNKNOWN = ("launch_app: couldn't confirm that Notepad opened an empty document. "
                          "Don't touch that window: ask Mateo to check it")
BLANK_POLLS = 12          # editor checks after a Notepad launch, LAUNCH_POLL apart
BLANK_NEEDED = 2          # consecutive blank results before the window counts as empty


def canonical_combo(combo) -> str | None:
    if not isinstance(combo, str):
        return None
    return "+".join(p.strip().lower() for p in combo.split("+"))


def key_refusal(combo) -> str | None:
    if canonical_combo(combo) not in KEY_ALLOWLIST:
        return f"key not allowed: {combo}"
    return None


def _target_refusal(target) -> str | None:
    if not isinstance(target, str) or not target.strip():
        return "target is required: name the element, e.g. \"Edge address bar\""
    if len(target) > TARGET_MAX:
        return f"target too long (max {TARGET_MAX} characters)"
    return None


def _text_refusal(text) -> str | None:
    if not isinstance(text, str) or not text:
        return "text is required"
    if len(text) > TYPE_MAX:
        return f"text too long ({len(text)} > {TYPE_MAX} characters): split it"
    bad = [c for c in text if (ord(c) < 32 and c not in "\n\r\t") or ord(c) == 127]
    if bad:
        return "text contains control characters (only newline and tab are allowed)"
    try:
        text.encode("utf-16-le")  # a lone surrogate (valid JSON "\ud800") can't be typed
    except UnicodeEncodeError:
        return "text contains an invalid character (a lone surrogate)"
    return None


def _refuse(refusal: str | None) -> None:
    if refusal is not None:
        raise Refused(refusal)


class ClipboardRule:
    """read_clipboard returns only what the agent's own ctrl+c/ctrl+x copied in this run."""

    def __init__(self) -> None:
        self._run: int | None = None
        self._seq: int | None = None

    def record(self, run_id: int, seq: int) -> None:
        self._run, self._seq = run_id, seq

    def forget(self) -> None:
        self._run = self._seq = None

    def refusal(self, run_id: int, seq: int) -> str | None:
        if self._seq is None or self._run != run_id:
            return REFUSE_NO_COPY
        if seq != self._seq:
            return REFUSE_CLIP_CHANGED
        return None


class Actions:
    def __init__(self, api, guards: Guards, shots: ScreenshotStore, sender: Sender,
                 denylist: Denylist, known: KnownWindows, action_log: ActionLog, *,
                 uia, elements: ElementStore, lock: threading.Lock,
                 sleep: Callable[[float], None] = time.sleep,
                 settle: float = SETTLE_SECONDS,
                 acting: threading.Event | None = None) -> None:
        self.api = api
        self.guards = guards
        self.shots = shots
        self.sender = sender
        self.denylist = denylist
        self.known = known
        self.log = action_log
        self.uia = uia            # uia.UiaBackend (real) or a fake
        self.elements = elements  # invalidated with the screenshot ids before every act
        self.lock = lock
        self.sleep = sleep
        self.settle = settle
        # Set from the guards until the act ends: the takeover poller is armed only then
        # (Mateo, 2026-11-26), so Mateo can use the mouse between calls.
        self.acting = acting if acting is not None else threading.Event()
        self.clipboard = ClipboardRule()

    # --- the shared wrapper ---------------------------------------------------------------

    def _run(self, tool: str, target_window, target, args: dict, act: Callable, *,
             validate: Callable | None = None, prepare: Callable | None = None,
             launch: bool = False) -> tuple[dict, bytes | None]:
        """Guards → act → release anything held → post-action image → log. Returns the result
        dict and the small PNG (None under NO-CAPTURE). Refusals raise Refused."""
        entry = {"tool": tool, "target_window": target_window, "target": target, "args": args}

        def full_validate():
            _refuse(_target_refusal(target))
            return validate() if validate is not None else None

        with self.lock:
            before = self._foreground_or_none()
            self.acting.set()
            try:
                try:
                    if launch:
                        result = self.guards.launch(act, validate=full_validate)
                    else:
                        result = self.guards.action(target_window, act, validate=full_validate,
                                                    prepare=prepare)
                finally:
                    self.sender.release_held()  # no-op unless an act was cut short
                    self.acting.clear()
            except Refused as exc:
                self._log_refusal(entry, "refused", str(exc))
                self._give_focus_back(before)
                raise
            except InputStopped:
                self._log_refusal(entry, "stopped", REFUSE_STOPPED)
                raise Refused(REFUSE_STOPPED) from None  # stopped: no focus change at all
            except FocusLost:
                self._log_refusal(entry, "refused", REFUSE_FOCUS_LOST)
                self._give_focus_back(before)
                raise Refused(REFUSE_FOCUS_LOST) from None
            except InputError as exc:
                msg = f"input blocked: {exc}"
                self._log_refusal(entry, "refused", msg)
                self._give_focus_back(before)
                raise Refused(msg) from None
            except Exception as exc:
                self._log_refusal(entry, "error", type(exc).__name__)
                self._give_focus_back(before)
                raise
            shot, png, image_note = self._after_image()
            result.setdefault("note", "")
            for note in (image_note, self._give_focus_back(before)):
                if note:
                    result["note"] = f"{result['note']}; {note}".lstrip("; ")
            result["screenshot_id"] = shot.id if shot else None
            if shot:
                result["width"], result["height"] = shot.img_w, shot.img_h
            self.log.write({**entry, "outcome": "ok", "result": _loggable(result)}, png)
            return result, png

    def _foreground_or_none(self) -> int | None:
        try:
            return self.api.foreground() or None
        except Exception:
            return None

    def _give_focus_back(self, before: int | None) -> str | None:
        """Focus return (Mateo, 2026-11-26): after an action (and its post-action image), put
        back the window that was in front when the call started, normally Claude Code, so the
        next approval prompt has the keyboard and a keystroke meant for it can't land in the
        target. Uses set_foreground only (AttachThreadInput): no input event is sent. Skipped
        when STOPPED is set, when that window is gone or minimized, or when it is still in
        front. Never raises; returns a note for the result, or None."""
        if before is None:
            return None
        try:
            if self.guards.stop.is_set():
                return None
            if self.api.foreground() == before:
                return None
            if not self.api.is_window(before) or self.api.is_minimized(before):
                return "focus not returned: the previous window is gone or minimized"
            self.api.set_foreground(before)
            if self.api.foreground() != before:
                return "focus not returned: the previous window didn't come to the front"
            return "focus returned to the previous window"
        except Exception as exc:
            log.warning("focus return failed: %s", type(exc).__name__)
            return "focus not returned"

    def _log_refusal(self, entry: dict, outcome: str, message: str) -> None:
        self.log.write({**entry, "outcome": outcome, "message": message})

    def _after_image(self):
        """The small post-action image, or a note saying why there is none."""
        self.sleep(self.settle)
        try:
            if self.guards.no_capture() is not None:
                return None, None, "image omitted: a NO-CAPTURE window is visible"
            shot, png = capture.take(self.api, self.shots, "small")
            return shot, png, None
        except Exception:
            log.exception("post-action screenshot failed")
            return None, None, "image unavailable"

    # --- coordinates ----------------------------------------------------------------------

    def _map(self, screenshot_id, points, target_window) -> list[tuple[int, int]]:
        """Screenshot pixels → physical. The image must have been taken with target_window in
        front: focus can raise the window and change what is under a pixel, so coordinates
        read from an image of another arrangement could hit something the agent never saw."""
        shot = self.shots.get(screenshot_id)
        if shot.foreground != target_window:
            raise Refused(REFUSE_NOT_IN_FRONT)
        return [self.shots.to_physical(screenshot_id, x, y) for x, y in points]

    def _points_on_target(self, hwnd: int, points) -> str | None:
        """After focus: each physical point must be on target_window, or on a popup of it (a
        menu, an autocomplete list): same process, not NO-INPUT, and either owned by
        target_window or not an ordinary app window (another Edge window shares Edge's
        process, so the process alone is not enough)."""
        for x, y in points:
            owner = self.api.window_at(x, y)
            if owner is None:
                return "point check failed: no window under the point"
            if owner == hwnd:
                continue
            if self.api.pid(owner) != self.api.pid(hwnd):
                return "point check failed: another window covers that point of target_window"
            if self.api.root_owner(owner) != hwnd and windows.is_app_window(self.api, owner):
                return "point check failed: another window covers that point of target_window"
            refusal = self.denylist.no_input_refusal(owner)
            if refusal:
                return refusal
        return None

    def _monitor(self) -> tuple[int, int]:
        mon = self.api.primary_monitor()
        return mon.right, mon.bottom  # the primary monitor's origin is always (0, 0)

    # --- tools ----------------------------------------------------------------------------

    def click(self, target_window, target, x, y, screenshot_id, *, button: str = "left",
              count: int = 1, tool: str = "click"):
        def act(points):
            (px, py), = points
            self.sender.move(px, py, *self._monitor())
            self.sender.send(button_events(button, count))
            return {"note": f"{tool} at physical ({px}, {py})"}

        return self._run(tool, target_window, target,
                         {"x": x, "y": y, "screenshot_id": screenshot_id}, act,
                         validate=lambda: self._map(screenshot_id, [(x, y)], target_window),
                         prepare=lambda pts: self._points_on_target(target_window, pts))

    def double_click(self, target_window, target, x, y, screenshot_id):
        return self.click(target_window, target, x, y, screenshot_id, count=2,
                          tool="double_click")

    def right_click(self, target_window, target, x, y, screenshot_id):
        return self.click(target_window, target, x, y, screenshot_id, button="right",
                          tool="right_click")

    def drag(self, target_window, target, x1, y1, x2, y2, screenshot_id):
        def act(points):
            (ax, ay), (bx, by) = points
            w, h = self._monitor()
            self.sender.move(ax, ay, w, h)
            self.sender.send(button_down("left"))
            for i in range(1, DRAG_STEPS + 1):
                self.sleep(0.01)
                self.sender.move(round(ax + (bx - ax) * i / DRAG_STEPS),
                                 round(ay + (by - ay) * i / DRAG_STEPS), w, h)
            self.sender.send(button_up("left"))
            return {"note": f"drag from physical ({ax}, {ay}) to ({bx}, {by})"}

        return self._run("drag", target_window, target,
                         {"x1": x1, "y1": y1, "x2": x2, "y2": y2,
                          "screenshot_id": screenshot_id}, act,
                         validate=lambda: self._map(screenshot_id, [(x1, y1), (x2, y2)],
                                                    target_window),
                         prepare=lambda pts: self._points_on_target(target_window, pts))

    def scroll(self, target_window, target, x, y, screenshot_id, direction, amount):
        def validate():
            if direction not in ("up", "down"):
                raise Refused("direction must be \"up\" or \"down\"")
            if isinstance(amount, bool) or not isinstance(amount, int) \
                    or not 1 <= amount <= SCROLL_MAX:
                raise Refused(f"amount must be a whole number from 1 to {SCROLL_MAX}")
            return self._map(screenshot_id, [(x, y)], target_window)

        def act(points):
            (px, py), = points
            self.sender.move(px, py, *self._monitor())
            self.sender.send(wheel_events(amount if direction == "up" else -amount))
            return {"note": f"scrolled {direction} {amount} at physical ({px}, {py})"}

        return self._run("scroll", target_window, target,
                         {"x": x, "y": y, "screenshot_id": screenshot_id,
                          "direction": direction, "amount": amount}, act,
                         validate=validate,
                         prepare=lambda pts: self._points_on_target(target_window, pts))

    def type(self, target_window, target, text):
        def act(_):
            self.sender.type_text(text, stopped=self.guards.stop.is_set,
                                  still_focused=lambda: self.api.foreground() == target_window)
            return {"note": f"typed {len(text)} characters"}

        # The log keeps only the length: the text may be screen content (e.g. pasted from
        # read_clipboard), and the log is no place for it.
        return self._run("type", target_window, target,
                         {"text": f"<{len(text)} characters>" if isinstance(text, str) else None},
                         act, validate=lambda: _refuse(_text_refusal(text)))

    def key(self, target_window, target, combo):
        def validate():
            _refuse(key_refusal(combo))
            return canonical_combo(combo)

        def act(canon):
            copying = canon in COPY_COMBOS
            before = self.api.clipboard_sequence() if copying else None
            if copying:
                self.clipboard.forget()  # a failed copy must not leave an older copy readable
            self.sender.send(combo_events(canon))
            note = f"pressed {canon}"
            if copying:
                seq = self._wait_clipboard_change(before)
                if seq is None:
                    note += "; the clipboard did not change (nothing selected?)"
                elif not self._clipboard_owned_by(target_window):
                    # Someone else copied in the same moment (Mateo, a password manager): that
                    # content is not the agent's copy, so read_clipboard won't return it.
                    note += "; the clipboard changed, but not from target_window: not recorded"
                else:
                    self.clipboard.record(self.guards.run.run_id, seq)
                    note += "; copy recorded for read_clipboard"
            return {"note": note}

        return self._run("key", target_window, target, {"combo": combo}, act, validate=validate)

    def _clipboard_owned_by(self, target_window: int) -> bool:
        """The clipboard's owner window belongs to target_window's process. An unknown owner
        fails closed."""
        owner = self.api.clipboard_owner()
        if not owner:
            return False
        try:
            return self.api.pid(owner) == self.api.pid(target_window)
        except Exception:
            return False

    def _wait_clipboard_change(self, before: int) -> int | None:
        """The sequence number once the copy has settled: apps write several formats (or render
        late), bumping it more than once, so wait until it holds still for STABLE_POLLS polls.
        None if it never changed. Bounded by poll count, not by the clock."""
        seq, stable = before, 0
        for _ in range(int(CLIPBOARD_WAIT / POLL_SECONDS) + STABLE_POLLS + 1):
            self.sleep(POLL_SECONDS)
            now = self.api.clipboard_sequence()
            if now != seq:
                seq, stable = now, 0
            elif seq != before:
                stable += 1
                if stable >= STABLE_POLLS:
                    return seq
        return seq if seq != before else None

    def focus(self, target_window, target):
        return self._run("focus", target_window, target, {},
                         lambda _: {"note": "target_window is in the foreground"})

    def launch_app(self, target_window, target, app):
        def validate():
            if target_window != "new":
                raise Refused("launch_app takes target_window \"new\"")
            if app not in APPS:
                raise Refused(f"app not allowed: {app} (allowed: {', '.join(APPS)})")
            return APPS[app]

        def act(exe):
            before = {row["id"] for row in windows.list_windows(self.api, self.denylist)}
            if self.sender.interrupted():  # launching is acting: the kill switches apply
                raise InputStopped("kill switch")
            try:
                self.api.launch(exe)
            except OSError:
                raise Refused(f"launch_app: {app} was not found on this PC") from None
            for _ in range(int(LAUNCH_WAIT / LAUNCH_POLL)):  # bounded by count, not clock
                self.sleep(LAUNCH_POLL)
                for row in windows.list_windows(self.api, self.denylist):
                    if (row["process"] or "").lower() == exe and row["id"] not in before:
                        if app == "notepad":
                            # Before the window is known and before any image: a restored
                            # session would show an old file (it did, 2026-11-22).
                            self._require_blank_notepad(row["id"])
                        self.known.record(row["id"], row["pid"])
                        return {"note": f"launched {app}",
                                "window": {k: row[k] for k in
                                           ("id", "title", "no_capture", "process", "pid")}}
            return {"note": f"launched {app}, but no new window appeared within "
                            f"{LAUNCH_WAIT:g} s: call list_windows", "window": None}

        return self._run("launch_app", target_window, target, {"app": app}, act,
                         validate=validate, launch=True)

    def _require_blank_notepad(self, hwnd: int) -> None:
        """Refuse unless the new Notepad window shows one empty document, confirmed by
        BLANK_NEEDED consecutive checks (a restored tab may load a moment after the window
        appears). Text, a second tab, or no confirmation within BLANK_POLLS checks refuses:
        fail closed. Raising Refused here means no image is taken and the id is not recorded."""
        blanks = 0
        for _ in range(BLANK_POLLS):  # bounded by count, not clock
            self.sleep(LAUNCH_POLL)
            try:
                state = uitree.editor_state(self.uia, hwnd)
            except Exception as exc:
                log.warning("notepad blank check failed: %s", type(exc).__name__)
                state = uitree.UNKNOWN
            if state == uitree.CONTENT:
                raise Refused(REFUSE_NOTEPAD_CONTENT)
            blanks = blanks + 1 if state == uitree.BLANK else 0
            if blanks >= BLANK_NEEDED:
                return
        raise Refused(REFUSE_NOTEPAD_UNKNOWN)

    def click_element(self, target_window, target, element_id):
        """Click the centre of an element from the latest ui_tree of target_window, after
        re-resolving it by runtime id (gone or moved: stale)."""
        def validate():
            return self.elements.get(element_id, target_window)

        def prepare(el: Element):
            try:
                rect = uitree.resolve(self.uia, el)
            except Exception as exc:
                log.warning("click_element lookup failed: %s", type(exc).__name__)
                return f"click_element: UIA lookup failed ({type(exc).__name__})"
            if rect is None or uitree.moved(rect, el.rect):
                return uitree.REFUSE_STALE
            x, y = uitree.centre(el.rect)
            w, h = self._monitor()
            if not (0 <= x < w and 0 <= y < h):
                return "element centre is off the primary monitor"
            refusal = self._points_on_target(target_window, [(x, y)])
            if refusal:
                return refusal
            try:
                if not uitree.at_centre(self.uia, el):
                    return uitree.REFUSE_NOT_AT_CENTRE
            except Exception as exc:
                return f"click_element: UIA lookup failed ({type(exc).__name__})"
            return None

        def act(el: Element):
            x, y = uitree.centre(el.rect)
            self.sender.move(x, y, *self._monitor())
            self.sender.send(button_events("left"))
            return {"note": f"clicked {element_id} at physical ({x}, {y})"}

        return self._run("click_element", target_window, target, {"element_id": element_id},
                         act, validate=validate, prepare=prepare)

    def ui_tree(self, window, max_depth=uitree.DEFAULT_DEPTH,
                max_nodes=uitree.DEFAULT_NODES) -> dict:
        """Read-only: rule 1 and NO-CAPTURE (anywhere, and the window itself), then the walk."""
        with self.lock:
            self.guards.read_only(captures=True)
            _refuse(self.known.refusal(self.api, window))
            if self.denylist.is_confidential(window, self.denylist.explorer_paths()):
                raise Refused(REFUSE_NO_CAPTURE)
            try:
                tree = uitree.build_tree(self.uia, window, self.shots, self.elements,
                                         max_depth, max_nodes)
            except Exception as exc:
                log.warning("ui_tree failed: %s", type(exc).__name__)
                raise Refused(f"ui_tree failed ({type(exc).__name__}); use a screenshot "
                              "instead") from None
            # The walk takes time: the window may have navigated to a confidential page, or a
            # password manager may have opened, meanwhile. Check again before returning anything.
            if (self.guards.no_capture() is not None
                    or self.denylist.is_confidential(window, self.denylist.explorer_paths())):
                self.elements.new_snapshot(window)
                raise Refused(REFUSE_NO_CAPTURE)
            return tree

    def read_clipboard(self, target_window, target):
        def prepare(_):
            return self.clipboard.refusal(self.guards.run.run_id, self.api.clipboard_sequence())

        def act(_):
            text = self.api.clipboard_text(CLIPBOARD_MAX + 1)
            # Re-check after reading: the clipboard could change between prepare and the read.
            refusal = self.clipboard.refusal(self.guards.run.run_id,
                                             self.api.clipboard_sequence())
            if refusal:
                raise Refused(refusal)
            if text is None:
                return {"note": "the clipboard holds no text", "text": None}
            note = "clipboard text"
            if len(text) > CLIPBOARD_MAX:
                text, note = text[:CLIPBOARD_MAX], f"clipboard text, cut to {CLIPBOARD_MAX}"
            return {"note": note, "text": text}

        return self._run("read_clipboard", target_window, target, {}, act, prepare=prepare)


def _loggable(result: dict) -> dict:
    """The log keeps the result minus screen content: no window titles, and clipboard text only
    as its length (it was copied from the screen)."""
    out = dict(result)
    window = out.get("window")
    if isinstance(window, dict):
        out["window"] = {k: v for k, v in window.items() if k != "title"}
    if isinstance(out.get("text"), str):
        out["text"] = f"<{len(out['text'])} characters>"
    return out
