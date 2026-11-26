"""Contract tests for the paired Agent Skill in skills/desktop-hands/.

Keeps SKILL.md and references/recovery.md synchronized with the MCP server's exposed
tool surface and refusal strings, and enforces progressive-disclosure size limits.
"""

from __future__ import annotations

import re
from pathlib import Path

import anyio
from mcp.client.client import Client

from desktop_hands import actions as act_mod
from desktop_hands import denylist as deny_mod
from desktop_hands import settings_check, state, uitree
from desktop_hands.capture import ScreenshotStore
from desktop_hands.denylist import Config, Denylist
from desktop_hands.guards import Guards, not_built_yet
from desktop_hands.server import build_server
from desktop_hands.state import RunState, StopFlag
from desktop_hands.targets import KnownWindows
from tests.fakes import FakeWin32, FakeWindow, fake_actions

ROOT = Path(__file__).resolve().parent.parent
SKILL_DIR = ROOT / "skills" / "desktop-hands"
SKILL_MD = SKILL_DIR / "SKILL.md"
RECOVERY_MD = SKILL_DIR / "references" / "recovery.md"

MAX_SKILL_LINES = 150
MAX_DESCRIPTION_CHARS = 1024


def _parse_frontmatter(text: str) -> dict[str, str]:
    """Minimal stdlib YAML frontmatter parser for scalar and folded (>/-) fields."""
    match = re.match(r"\A---\r?\n(.*?)\r?\n---\r?\n", text, re.DOTALL)
    assert match is not None, "SKILL.md must begin with YAML frontmatter delimited by ---"
    fields: dict[str, str] = {}
    current_key: str | None = None
    folded: list[str] = []

    def flush() -> None:
        nonlocal current_key, folded
        if current_key is not None and folded:
            fields[current_key] = " ".join(folded).strip()
            folded = []

    for line in match.group(1).splitlines():
        if line.startswith((" ", "\t")) and current_key is not None:
            folded.append(line.strip())
            continue
        flush()
        if ":" not in line:
            continue
        key, raw_val = line.split(":", 1)
        key, val = key.strip(), raw_val.strip()
        current_key = key
        if val in (">", ">-", "|", "|-"):
            folded = []
        else:
            fields[key] = val.strip("\"'")
            current_key = None
    flush()
    return fields


def _exposed_tool_names(tmp_path: Path) -> set[str]:
    api = FakeWin32([FakeWindow(42, title="w")], foreground=42)
    stop = StopFlag(tmp_path / "STOPPED")
    shots = ScreenshotStore()
    refuse = not_built_yet("test")
    guards = Guards(stop, RunState(), settings=refuse, target_check=refuse, focus=refuse,
                    no_capture=lambda: None, before_act=shots.invalidate)
    deny, known = Denylist(api, Config()), KnownWindows()
    actions, lock, _ = fake_actions(api, guards, shots, deny, known, tmp_path / "logs")
    server = build_server(api, guards, shots, deny, known, actions=actions, lock=lock)

    async def go() -> set[str]:
        async with Client(server) as client:
            return {t.name for t in (await client.list_tools()).tools}

    return anyio.run(go)


def test_skill_frontmatter_valid():
    text = SKILL_MD.read_text(encoding="utf-8")
    fm = _parse_frontmatter(text)
    assert fm.get("name") == "desktop-hands"
    desc = fm.get("description", "")
    assert 40 <= len(desc) <= MAX_DESCRIPTION_CHARS
    assert "do not use" in desc.lower()


def test_skill_progressive_disclosure_and_links():
    text = SKILL_MD.read_text(encoding="utf-8")
    lines = text.splitlines()
    assert len(lines) <= MAX_SKILL_LINES, f"SKILL.md is {len(lines)} lines (max {MAX_SKILL_LINES})"
    assert RECOVERY_MD.is_file()

    rel_links = re.findall(r"\[[^\]]+\]\((\./[^)]+|references/[^)]+)\)", text)
    assert rel_links, "SKILL.md should link to at least one on-demand reference file"
    for rel in rel_links:
        target = (SKILL_DIR / rel).resolve()
        assert target.is_file(), f"broken relative link in SKILL.md: {rel}"
        assert SKILL_DIR.resolve() in target.parents


def test_skill_tool_references_stay_synced_with_server(tmp_path):
    exposed = _exposed_tool_names(tmp_path)
    combined = SKILL_MD.read_text(encoding="utf-8") + "\n" + RECOVERY_MD.read_text(encoding="utf-8")

    # Every explicit mcp__desktop-hands__<tool> reference must exist on the live server.
    for tool in re.findall(r"mcp__desktop-hands__([a-z0-9_]+)", combined):
        assert tool in exposed, f"skill references unknown MCP tool: {tool}"

    # Core workflow tools named in the skill must exist on the live server.
    expected_mentioned = {
        "list_windows", "ui_tree", "screenshot", "wait",
        "click", "click_element", "focus", "key", "launch_app", "read_clipboard",
    }
    assert expected_mentioned <= exposed
    for tool in expected_mentioned:
        assert f"`{tool}`" in combined, f"expected tool `{tool}` to be referenced in the skill"

    # Server action tools stay aligned with settings_check.
    assert set(settings_check.ACTION_TOOLS) <= exposed


def test_recovery_runbook_tracks_real_refusal_strings():
    recovery = RECOVERY_MD.read_text(encoding="utf-8")
    expected_prefixes = [
        state.REFUSE_STOPPED,
        state.REFUSE_LIMIT,
        deny_mod.REFUSE_NO_CAPTURE.split(";")[0],
        "NO-INPUT:",
        "settings check failed",
        act_mod.REFUSE_NOT_IN_FRONT.split(":")[0],
        uitree.REFUSE_STALE,
        uitree.REFUSE_NOT_AT_CENTRE.split("(")[0].strip(),
        act_mod.REFUSE_NOTEPAD_CONTENT.split("(")[0].strip(),
        act_mod.REFUSE_NO_COPY,
        act_mod.REFUSE_FOCUS_LOST.split(":")[0],
    ]
    for prefix in expected_prefixes:
        assert prefix in recovery, f"recovery.md is missing refusal coverage for: {prefix!r}"


def test_skill_contains_no_personal_paths():
    forbidden = ("C:\\Users\\", "D:\\OneDrive", "/c/Users/", "@gmail.com")
    for path in (SKILL_MD, RECOVERY_MD):
        text = path.read_text(encoding="utf-8")
        for token in forbidden:
            assert token not in text, f"{path.name} leaked local/personal token: {token}"
