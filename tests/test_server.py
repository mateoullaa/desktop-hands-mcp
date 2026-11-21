import json
import re
from pathlib import Path

import anyio
import pytest
from mcp.client.client import Client

from desktop_hands.guards import Guards, not_built_yet
from desktop_hands.server import build_server
from desktop_hands.state import REFUSE_STOPPED, RunState, StopFlag
from tests.fakes import FakeWin32, FakeWindow

PKG = Path(__file__).resolve().parent.parent / "desktop_hands"
READ_ONLY_CALLS = [("list_windows", {}), ("wait", {"seconds": 1})]


class FakeSleep:
    def __init__(self) -> None:
        self.calls: list[float] = []

    async def __call__(self, seconds: float) -> None:
        self.calls.append(seconds)


def _server(tmp_path, sleep=None):
    api = FakeWin32([FakeWindow(42, title="w")], foreground=42)
    stop = StopFlag(tmp_path / "STOPPED")
    refuse = not_built_yet("test")
    guards = Guards(stop, RunState(), refuse, refuse, refuse)
    return build_server(api, guards, sleep=sleep or FakeSleep()), stop


def _call(server, tool, args=None):
    async def go():
        async with Client(server) as client:
            names = [t.name for t in (await client.list_tools()).tools]
            result = await client.call_tool(tool, args or {})
            return names, result

    return anyio.run(go)


def _data(result):
    return result.structured_content or json.loads(result.content[0].text)


def test_tool_surface(tmp_path):
    names, _ = _call(_server(tmp_path)[0], "list_windows")
    assert sorted(names) == ["list_windows", "wait"]


def test_list_windows_tool_over_mcp(tmp_path):
    _, result = _call(_server(tmp_path)[0], "list_windows")
    assert not result.is_error
    assert [w["id"] for w in _data(result)["windows"]] == [42]


def test_wait_is_capped_at_10_seconds(tmp_path):
    sleep = FakeSleep()
    server, _ = _server(tmp_path, sleep)
    _, result = _call(server, "wait", {"seconds": 600})
    assert not result.is_error
    assert _data(result) == {"waited": 10.0}
    assert sleep.calls == [10.0]


@pytest.mark.parametrize("tool,args", READ_ONLY_CALLS)
def test_stopped_blocks_every_tool(tmp_path, tool, args):
    server, stop = _server(tmp_path)
    stop.set("hotkey")
    _, result = _call(server, tool, args)
    assert result.is_error
    assert result.content[0].text.endswith(REFUSE_STOPPED)


def test_stopped_blocks_after_a_restart(tmp_path):
    _server(tmp_path)[1].set("hotkey")
    server, _ = _server(tmp_path)  # fresh server, same flag file
    _, result = _call(server, "list_windows")
    assert result.is_error and result.content[0].text.endswith(REFUSE_STOPPED)


def test_package_never_writes_to_stdout():
    # stdout is the MCP channel: a stray print breaks the protocol.
    pattern = re.compile(r"\bprint\(|sys\.stdout")
    offenders = [p.name for p in PKG.rglob("*.py") if pattern.search(p.read_text(encoding="utf-8"))]
    assert offenders == []
