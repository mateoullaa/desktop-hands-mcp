"""MCP server entry point (stdio).

stdout belongs to the MCP protocol: nothing in this package may print. Logs go to stderr.
"""

from __future__ import annotations

import logging
import sys

import anyio
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from desktop_hands import windows
from desktop_hands.state import REFUSE_STOPPED, StopFlag

log = logging.getLogger("desktop_hands")

WAIT_MAX_SECONDS = 10.0


def build_server(api, stop: StopFlag, sleep=anyio.sleep) -> MCPServer:
    server = MCPServer(name="desktop-hands", log_level="WARNING")

    def read_only_guard() -> None:
        # Guard rule 1 for read-only tools (NO-CAPTURE is added in task 6).
        if stop.is_set():
            raise ToolError(REFUSE_STOPPED)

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


def _log_to_stderr() -> None:
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    log.addHandler(handler)
    log.setLevel(logging.INFO)
    log.propagate = False


def main() -> None:
    _log_to_stderr()
    from desktop_hands import winapi

    # Before any screen or coordinate call. Fails closed.
    winapi.set_dpi_awareness(winapi.load_user32())
    server = build_server(winapi.Win32(), StopFlag())
    log.info("desktop-hands starting (stdio)")
    server.run("stdio")
