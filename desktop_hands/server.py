"""MCP server entry point (stdio).

stdout belongs to the MCP protocol: nothing in this package may print. Logs go to stderr.
"""

from __future__ import annotations

import logging
import sys

import anyio
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from desktop_hands import settings_check, windows
from desktop_hands.guards import Guards, Refused, not_built_yet
from desktop_hands.state import RunState, StopFlag

log = logging.getLogger("desktop_hands")

WAIT_MAX_SECONDS = 10.0


def build_server(api, guards: Guards, sleep=anyio.sleep) -> MCPServer:
    server = MCPServer(name="desktop-hands", log_level="WARNING")

    def read_only_guard() -> None:
        try:
            guards.read_only()
        except Refused as exc:
            raise ToolError(str(exc)) from None

    @server.tool(description=(
        "List visible top-level windows: id (use it as target_window), title, process, pid, "
        "class_name, rect in physical pixels, minimized, foreground. Read-only."))
    def list_windows() -> dict:
        read_only_guard()
        return {"windows": windows.list_windows(api)}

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


def main() -> None:
    _log_to_stderr()
    startup_settings_check()
    from desktop_hands import winapi

    # Before any screen or coordinate call. Fails closed.
    winapi.set_dpi_awareness(winapi.load_user32())
    guards = Guards(
        StopFlag(), RunState(), settings_check.refusal,
        target_check=not_built_yet("NO-INPUT/elevation check (task 6-7)"),
        focus=not_built_yet("focus check (task 7)"),
    )
    server = build_server(winapi.Win32(), guards)
    log.info("desktop-hands starting (stdio)")
    server.run("stdio")
