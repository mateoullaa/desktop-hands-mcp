"""MCP server entry point (stdio).

stdout belongs to the MCP protocol: nothing in this package may print. Logs go to stderr.
"""

from __future__ import annotations

import logging
import sys

from mcp.server.mcpserver import MCPServer

from desktop_hands import windows

log = logging.getLogger("desktop_hands")


def build_server(api) -> MCPServer:
    server = MCPServer(name="desktop-hands", log_level="WARNING")

    @server.tool(description=(
        "List visible top-level windows: id (use it as target_window), title, process, pid, "
        "class_name, rect in physical pixels, minimized, foreground. Read-only."))
    def list_windows() -> dict:
        return {"windows": windows.list_windows(api)}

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
    server = build_server(winapi.Win32())
    log.info("desktop-hands starting (stdio)")
    server.run("stdio")
