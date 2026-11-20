import json
import re
from pathlib import Path

import anyio
from mcp.client.client import Client

from desktop_hands.server import build_server
from tests.fakes import FakeWin32, FakeWindow

PKG = Path(__file__).resolve().parent.parent / "desktop_hands"


def _call(server, tool):
    async def go():
        async with Client(server) as client:
            names = [t.name for t in (await client.list_tools()).tools]
            result = await client.call_tool(tool, {})
            return names, result

    return anyio.run(go)


def test_list_windows_tool_over_mcp():
    server = build_server(FakeWin32([FakeWindow(42, title="w")], foreground=42))
    names, result = _call(server, "list_windows")
    assert names == ["list_windows"]  # task 2 exposes only this tool
    assert not result.is_error
    data = result.structured_content or json.loads(result.content[0].text)
    assert [w["id"] for w in data["windows"]] == [42]


def test_package_never_writes_to_stdout():
    # stdout is the MCP channel: a stray print breaks the protocol.
    pattern = re.compile(r"\bprint\(|sys\.stdout")
    offenders = [p.name for p in PKG.rglob("*.py") if pattern.search(p.read_text(encoding="utf-8"))]
    assert offenders == []
