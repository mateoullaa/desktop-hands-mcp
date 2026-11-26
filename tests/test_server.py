import base64
import io
import json
import re
from pathlib import Path

import anyio
import pytest
from mcp.client.client import Client
from PIL import Image as PILImage

from desktop_hands.capture import ScreenshotStore
from desktop_hands.denylist import Config, Denylist
from desktop_hands.guards import Guards, not_built_yet
from desktop_hands.server import SERVER_INSTRUCTIONS, build_server
from desktop_hands.state import REFUSE_STOPPED, RunState, StopFlag
from desktop_hands.targets import KnownWindows
from tests.fakes import FakeWin32, FakeWindow, fake_actions

PKG = Path(__file__).resolve().parent.parent / "desktop_hands"
READ_ONLY_CALLS = [("list_windows", {}), ("wait", {"seconds": 1}), ("screenshot", {})]


class FakeSleep:
    def __init__(self) -> None:
        self.calls: list[float] = []

    async def __call__(self, seconds: float) -> None:
        self.calls.append(seconds)


def _server(tmp_path, sleep=None, no_capture=lambda: None):
    api = FakeWin32([FakeWindow(42, title="w")], foreground=42)
    stop = StopFlag(tmp_path / "STOPPED")
    shots = ScreenshotStore()
    refuse = not_built_yet("test")
    guards = Guards(stop, RunState(), settings=refuse, target_check=refuse, focus=refuse,
                    no_capture=no_capture, before_act=shots.invalidate)
    deny, known = Denylist(api, Config()), KnownWindows()
    actions, lock, _ = fake_actions(api, guards, shots, deny, known, tmp_path / "logs")
    server = build_server(api, guards, shots, deny, known, actions=actions, lock=lock,
                          sleep=sleep or FakeSleep())
    return server, stop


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
    from desktop_hands import settings_check
    read_only = ["list_windows", "screenshot", "ui_tree", "wait"]
    assert sorted(names) == sorted(read_only + list(settings_check.ACTION_TOOLS))


def test_server_exposes_concise_instructions(tmp_path):
    async def go():
        async with Client(_server(tmp_path)[0]) as client:
            return client.instructions

    instructions = anyio.run(go)
    assert instructions == SERVER_INSTRUCTIONS
    assert 0 < len(instructions) <= 800
    for term in ("list_windows", "ui_tree", "screenshot_id", "STOPPED"):
        assert term in instructions


def test_every_exposed_action_tool_is_gated_by_ask(tmp_path):
    """The project settings must gate every action tool the server exposes with `ask`."""
    from desktop_hands import settings_check
    root = Path(__file__).resolve().parent.parent
    perms = settings_check.load_permissions(root / ".claude" / "settings.json")
    names, _ = _call(_server(tmp_path)[0], "wait", {"seconds": 0})
    exposed_actions = set(names) - {"list_windows", "screenshot", "ui_tree", "wait"}
    assert exposed_actions == set(settings_check.ACTION_TOOLS)
    assert {f"mcp__desktop-hands__{t}" for t in exposed_actions} <= set(perms["ask"])
    assert not {f"mcp__desktop-hands__{t}" for t in exposed_actions} & set(perms["allow"])


@pytest.mark.parametrize("full,size", [(False, (1280, 720)), (True, (1920, 1080))])
def test_screenshot_over_mcp(tmp_path, full, size):
    _, result = _call(_server(tmp_path)[0], "screenshot", {"full": full})
    assert not result.is_error
    meta, image = result.content
    assert json.loads(meta.text) == {"screenshot_id": "s1", "width": size[0], "height": size[1]}
    assert image.type == "image" and image.mime_type == "image/png"
    assert PILImage.open(io.BytesIO(base64.b64decode(image.data))).size == size


def test_screenshot_refused_under_no_capture(tmp_path):
    server, _ = _server(tmp_path, no_capture=lambda: "NO-CAPTURE: confidential window visible")
    _, result = _call(server, "screenshot")
    assert result.is_error and result.content[0].text.endswith("NO-CAPTURE: confidential window visible")
    assert len(result.content) == 1  # no image leaks out with the refusal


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
