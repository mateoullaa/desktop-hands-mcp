"""MCP server entry point (stdio).

stdout belongs to the MCP protocol: nothing in this package may print. Logs go to stderr.
"""

from __future__ import annotations

import json
import logging
import sys

import anyio
from mcp.server.mcpserver import Image, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import TextContent

from desktop_hands import capture, settings_check, windows
from desktop_hands.capture import ScreenshotStore
from desktop_hands.denylist import Config, ConfigError, Denylist, load_config
from desktop_hands.guards import Guards, Refused
from desktop_hands.killswitch import Hotkey, KillSwitches, KillSwitchError, Takeover
from desktop_hands.state import RunState, StopFlag
from desktop_hands.targets import (KnownWindows, make_focus, make_target_check,
                                   own_integrity_refusal)

log = logging.getLogger("desktop_hands")

WAIT_MAX_SECONDS = 10.0


def build_server(api, guards: Guards, shots: ScreenshotStore, denylist: Denylist,
                 known: KnownWindows, sleep=anyio.sleep) -> MCPServer:
    server = MCPServer(name="desktop-hands", log_level="WARNING")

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
        read_only_guard(captures=True)
        shot, png = capture.take(api, shots, "full" if full else "default")
        meta = {"screenshot_id": shot.id, "width": shot.img_w, "height": shot.img_h}
        return [TextContent(type="text", text=json.dumps(meta)), Image(data=png, format="png")]

    @server.tool(description=(
        "List visible top-level windows: id (use it as target_window), title, no_capture, "
        "process, pid, class_name, rect in physical pixels, minimized, foreground. Titles of "
        "no_capture windows (password managers, confidential) are redacted. Read-only."))
    def list_windows() -> dict:
        read_only_guard()
        rows = windows.list_windows(api, denylist)
        for row in rows:
            known.record(row["id"], row["pid"])  # only listed ids are valid target_windows
        return {"windows": rows}

    @server.tool(description=(
        f"Wait for the screen to settle, at most {WAIT_MAX_SECONDS:g} s. Read-only. "
        "Waiting never resets the step limit."))
    async def wait(seconds: float) -> dict:
        read_only_guard()
        seconds = min(max(float(seconds), 0.0), WAIT_MAX_SECONDS)
        await sleep(seconds)
        return {"waited": seconds}

    return server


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


def make_kill_switches(api, stop: StopFlag, run: RunState) -> KillSwitches:
    return KillSwitches(Hotkey(api.hotkey_api(), stop),
                        Takeover(api.cursor_pos, stop, run.run_active))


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
    # Task 9's Sender takes interrupted=switches.interrupted, expect_move=switches.takeover.expect.
    switches = make_kill_switches(api, stop, run)
    startup_kill_switches(switches)
    denylist = Denylist(api, config)
    shots = ScreenshotStore()
    known = KnownWindows()
    guards = Guards(
        stop, run,
        settings=settings_check.refusal,
        target_check=make_target_check(api, known, denylist),
        focus=make_focus(api),
        no_capture=denylist.no_capture_refusal,
        before_act=shots.invalidate,
    )
    server = build_server(api, guards, shots, denylist, known)
    log.info("desktop-hands starting (stdio)")
    server.run("stdio")
