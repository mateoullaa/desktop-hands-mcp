"""MCP server entry point (stdio).

stdout belongs to the MCP protocol: nothing in this package may print. Logs go to stderr.
"""

from __future__ import annotations

import json
import logging
import sys
import threading
from typing import Literal

import anyio
from mcp.server.mcpserver import Image, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import TextContent

from desktop_hands import capture, settings_check, windows
from desktop_hands.actionlog import ActionLog
from desktop_hands.actions import Actions
from desktop_hands.capture import ScreenshotStore
from desktop_hands.denylist import Config, ConfigError, Denylist, load_config
from desktop_hands.guards import Guards, Refused
from desktop_hands.killswitch import Hotkey, KillSwitches, KillSwitchError, Takeover
from desktop_hands.sendinput import Sender
from desktop_hands.state import RunState, StopFlag
from desktop_hands.targets import (KnownWindows, make_focus, make_target_check,
                                   own_integrity_refusal)
from desktop_hands.uitree import ElementStore

log = logging.getLogger("desktop_hands")

WAIT_MAX_SECONDS = 10.0

SERVER_INSTRUCTIONS = (
    "Windows desktop control (primary monitor only, 40 actions/run). "
    "Order: list_windows for numeric target_window -> ui_tree before screenshot -> reuse each "
    "action's returned screenshot_id instead of calling screenshot() again. "
    "Coordinate tools require a screenshot_id captured with target_window in front (call focus "
    "first if needed). Never act on NO-INPUT/no_capture windows and never touch "
    "~/.desktop-hands/STOPPED (only the user deletes STOPPED). Always pass a clear, "
    "human-readable target description."
)


def build_server(api, guards: Guards, shots: ScreenshotStore, denylist: Denylist,
                 known: KnownWindows, *, actions: Actions, lock: threading.Lock,
                 sleep=anyio.sleep) -> MCPServer:
    """`lock` is the one Actions holds: captures and window listings never interleave with an
    action (sync tools run in worker threads, so calls can arrive concurrently)."""
    server = MCPServer(
        name="desktop-hands",
        instructions=SERVER_INSTRUCTIONS,
        log_level="WARNING",
    )

    def read_only_guard(captures: bool = False) -> None:
        try:
            guards.read_only(captures)
        except Refused as exc:
            raise ToolError(str(exc)) from None

    @server.tool(description=(
        "Screenshot of the primary monitor. Default: long edge 1280 px; full=True: native size "
        "(costs more tokens). Returns screenshot_id, width, height, and the image. Pass the "
        "screenshot_id with any x/y you take from this image; it goes stale after any action. "
        "Read-only."))
    def screenshot(full: bool = False) -> list[TextContent | Image]:
        with lock:
            read_only_guard(captures=True)
            shot, png = capture.take(api, shots, "full" if full else "default")
        meta = {"screenshot_id": shot.id, "width": shot.img_w, "height": shot.img_h}
        return [TextContent(type="text", text=json.dumps(meta)), Image(data=png, format="png")]

    @server.tool(description=(
        "List visible top-level windows: id (use it as target_window), title, no_capture, "
        "process, pid, class_name, rect in physical pixels, minimized, foreground. Titles of "
        "no_capture windows (password managers, confidential) are redacted. Read-only."))
    def list_windows() -> dict:
        with lock:
            read_only_guard()
            rows = windows.list_windows(api, denylist)
            for row in rows:
                known.record(row["id"], row["pid"])  # only listed ids are valid target_windows
        return {"windows": rows}

    @server.tool(description=(
        "UI Automation tree of one window (Raw view): compact nodes with id (use as "
        "element_id), role, name, rect in the latest screenshot's pixels, and value when short. "
        "Only on-screen nodes that are named or interactive. Stops at max_depth (max 15) or "
        "max_nodes (max 600) and says truncated. Ids go stale after any action or a newer "
        "ui_tree of the same window. Try this before screenshots. Read-only."))
    def ui_tree(window: int, max_depth: int = 8, max_nodes: int = 300) -> dict:
        try:
            return actions.ui_tree(window, max_depth, max_nodes)
        except Refused as exc:
            raise ToolError(str(exc)) from None

    @server.tool(description=(
        f"Wait for the screen to settle, at most {WAIT_MAX_SECONDS:g} s. Read-only. "
        "Waiting never resets the step limit."))
    async def wait(seconds: float) -> dict:
        read_only_guard()
        seconds = min(max(float(seconds), 0.0), WAIT_MAX_SECONDS)
        await sleep(seconds)
        return {"waited": seconds}

    register_actions(server, actions)
    return server


ACTION_NOTE = (" Action: asks the user first, counts 1 step. target_window: an id from list_windows. "
               "target: what you are acting on, e.g. \"Edge address bar\". Returns ok, step, "
               "steps_left, note, screenshot_id and a small image (omitted under NO-CAPTURE).")
POINT_NOTE = (" x, y: pixels in the image of screenshot_id (stale after any action; every "
              "action returns a fresh one). The point must be on target_window.")


def _respond(call) -> list[TextContent | Image]:
    try:
        result, png = call()
    except Refused as exc:
        raise ToolError(str(exc)) from None
    out: list[TextContent | Image] = [
        TextContent(type="text", text=json.dumps(result, ensure_ascii=False))]
    if png:
        out.append(Image(data=png, format="png"))
    return out


def register_actions(server: MCPServer, actions: Actions) -> None:
    """The action tools of docs/spec-tools.md. Thin wrappers: the logic is in actions.py."""

    @server.tool(description="Left click." + POINT_NOTE + ACTION_NOTE)
    def click(target_window: int, target: str, x: float, y: float,
              screenshot_id: str) -> list[TextContent | Image]:
        return _respond(lambda: actions.click(target_window, target, x, y, screenshot_id))

    @server.tool(description=(
        "Left click the centre of an element from the latest ui_tree of target_window. "
        "Refused as stale if the element is gone or moved: call ui_tree again." + ACTION_NOTE))
    def click_element(target_window: int, target: str,
                      element_id: str) -> list[TextContent | Image]:
        return _respond(lambda: actions.click_element(target_window, target, element_id))

    @server.tool(description="Double left click." + POINT_NOTE + ACTION_NOTE)
    def double_click(target_window: int, target: str, x: float, y: float,
                     screenshot_id: str) -> list[TextContent | Image]:
        return _respond(lambda: actions.double_click(target_window, target, x, y,
                                                     screenshot_id))

    @server.tool(description="Right click." + POINT_NOTE + ACTION_NOTE)
    def right_click(target_window: int, target: str, x: float, y: float,
                    screenshot_id: str) -> list[TextContent | Image]:
        return _respond(lambda: actions.right_click(target_window, target, x, y,
                                                    screenshot_id))

    @server.tool(description=("Left-button drag from (x1, y1) to (x2, y2), both from the same "
                              "screenshot." + POINT_NOTE + ACTION_NOTE))
    def drag(target_window: int, target: str, x1: float, y1: float, x2: float, y2: float,
             screenshot_id: str) -> list[TextContent | Image]:
        return _respond(lambda: actions.drag(target_window, target, x1, y1, x2, y2,
                                             screenshot_id))

    @server.tool(description=("Mouse wheel at (x, y): direction up or down, amount 1-10 "
                              "notches." + POINT_NOTE + ACTION_NOTE))
    def scroll(target_window: int, target: str, x: float, y: float, screenshot_id: str,
               direction: Literal["up", "down"], amount: int) -> list[TextContent | Image]:
        return _respond(lambda: actions.scroll(target_window, target, x, y, screenshot_id,
                                               direction, amount))

    @server.tool(description=("Type text (max 1000 characters; newline = Enter, tab = Tab) "
                              "into target_window, which is focused first." + ACTION_NOTE))
    def type(target_window: int, target: str, text: str) -> list[TextContent | Image]:  # noqa: A001
        return _respond(lambda: actions.type(target_window, target, text))

    @server.tool(description=(
        "Press one key or combo from the allowlist: enter tab shift+tab esc backspace delete "
        "up down left right home end pageup pagedown space f5; ctrl+ a c v x z y f l t w enter "
        "home end left right backspace; alt+left alt+right. Anything else is refused."
        + ACTION_NOTE))
    def key(target_window: int, target: str, combo: str) -> list[TextContent | Image]:
        return _respond(lambda: actions.key(target_window, target, combo))

    @server.tool(description="Bring target_window to the foreground." + ACTION_NOTE)
    def focus(target_window: int, target: str) -> list[TextContent | Image]:
        return _respond(lambda: actions.focus(target_window, target))

    @server.tool(description=(
        "Open an allowed app (edge or notepad); target_window must be \"new\". Returns the new "
        "window's id when one appears. The only way to open an app." + ACTION_NOTE))
    def launch_app(target_window: Literal["new"], target: str,
                   app: Literal["edge", "notepad"]) -> list[TextContent | Image]:
        return _respond(lambda: actions.launch_app(target_window, target, app))

    @server.tool(description=(
        "Return the clipboard text (max 2000 characters), only if your own ctrl+c or ctrl+x "
        "in this run put it there and nothing changed it since." + ACTION_NOTE))
    def read_clipboard(target_window: int, target: str) -> list[TextContent | Image]:
        return _respond(lambda: actions.read_clipboard(target_window, target))


def startup_settings_check() -> None:
    """Refuse to start while any `allow` entry covers an action tool. Fails closed."""
    refusal = settings_check.refusal()
    if refusal is not None:
        log.error("refusing to start: %s", refusal)
        raise SystemExit(f"desktop-hands refuses to start: {refusal}")


def _log_to_stderr() -> None:
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    log.addHandler(handler)
    log.setLevel(logging.INFO)
    log.propagate = False


def startup_config() -> Config:
    """Load ~/.desktop-hands/config.toml (defaults if missing). Malformed: refuse to start."""
    try:
        return load_config()
    except ConfigError as exc:
        log.error("refusing to start: %s", exc)
        raise SystemExit(f"desktop-hands refuses to start: {exc}") from None


def startup_integrity_check(api) -> None:
    """Refuse to start while the server itself runs elevated, or its level can't be read."""
    refusal = own_integrity_refusal(api)
    if refusal is not None:
        log.error("refusing to start: %s", refusal)
        raise SystemExit(f"desktop-hands refuses to start: {refusal}")


def make_kill_switches(api, stop: StopFlag, acting: threading.Event) -> KillSwitches:
    """Takeover is armed only while an action is acting (2026-11-26), not for the whole run."""
    return KillSwitches(Hotkey(api.hotkey_api(), stop),
                        Takeover(api.cursor_pos, stop, acting.is_set), stop)


def invalidate_ids(shots: ScreenshotStore, elements: ElementStore):
    """before_act: any action makes every screenshot id and every element id stale."""
    def before_act() -> None:
        shots.invalidate()
        elements.invalidate()
    return before_act


def startup_kill_switches(switches: KillSwitches) -> None:
    """Register the kill hotkey and start the takeover poller. Fails closed."""
    try:
        switches.start()
    except KillSwitchError as exc:
        log.error("refusing to start: %s", exc)
        raise SystemExit(f"desktop-hands refuses to start: {exc}") from None


def main() -> None:
    _log_to_stderr()
    startup_settings_check()
    config = startup_config()
    from desktop_hands import winapi

    # Before any screen or coordinate call. Fails closed.
    winapi.set_dpi_awareness(winapi.load_user32())
    api = winapi.Win32()
    startup_integrity_check(api)
    stop, run = StopFlag(), RunState()
    acting = threading.Event()  # set by Actions while an action runs; arms takeover
    switches = make_kill_switches(api, stop, acting)
    startup_kill_switches(switches)
    denylist = Denylist(api, config)
    shots = ScreenshotStore()
    elements = ElementStore()
    known = KnownWindows()
    guards = Guards(
        stop, run,
        settings=settings_check.refusal,
        target_check=make_target_check(api, known, denylist),
        focus=make_focus(api),
        no_capture=denylist.no_capture_refusal,
        before_act=invalidate_ids(shots, elements),
    )
    sender = Sender(api.user32, interrupted=switches.interrupted,
                    expect_move=switches.takeover.expect)
    lock = threading.Lock()
    from desktop_hands.uia import UiaBackend

    actions = Actions(api, guards, shots, sender, denylist, known, ActionLog(),
                      uia=UiaBackend(), elements=elements, lock=lock, acting=acting)
    server = build_server(api, guards, shots, denylist, known, actions=actions, lock=lock)
    log.info("desktop-hands starting (stdio)")
    server.run("stdio")
