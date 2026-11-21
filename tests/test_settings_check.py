import json
from pathlib import Path

import pytest

import init
from desktop_hands import server, settings_check
from desktop_hands.settings_check import allow_matches, findings, refusal

ROOT = Path(__file__).resolve().parent.parent


def _settings(path: Path, allow=None, raw: str | None = None, encoding="utf-8") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = raw if raw is not None else json.dumps({"permissions": {"allow": allow or []}})
    path.write_text(text, encoding=encoding)
    return path


@pytest.mark.parametrize("entry", [
    "mcp__desktop-hands",
    "mcp__desktop-hands__type",
    "mcp__desktop-hands__click_element",
    "mcp__desktop-hands__*",
    "mcp__desktop-hands__c*",
    "mcp__*",
    "*",
])
def test_matching_allow_entries(entry):
    assert allow_matches(entry)


@pytest.mark.parametrize("entry", [
    "mcp__desktop-hands__list_windows",
    "mcp__desktop-hands__screenshot",
    "mcp__desktop-hands__ui_tree",
    "mcp__desktop-hands__wait",
    "mcp__desktop-handsX",
    "mcp__other__type",
    "Bash(git status)",
])
def test_non_matching_allow_entries(entry):
    assert not allow_matches(entry)


def test_finding_names_entry_and_file(tmp_path):
    path = _settings(tmp_path / "settings.json", ["mcp__desktop-hands__wait", "mcp__desktop-hands__*"])
    assert findings([path]) == [
        f"allow entry 'mcp__desktop-hands__*' in {path} matches a desktop-hands action tool"]
    assert "'mcp__desktop-hands__*'" in refusal([path])


def test_missing_files_are_clean(tmp_path):
    assert refusal([tmp_path / "nope.json"]) is None


def test_bom_is_accepted(tmp_path):
    path = _settings(tmp_path / "s.json", ["mcp__desktop-hands__type"], encoding="utf-8-sig")
    assert "mcp__desktop-hands__type" in refusal([path])


@pytest.mark.parametrize("raw", [
    "{not json",
    "[]",
    '{"permissions": []}',
    '{"permissions": {"allow": "mcp__desktop-hands__type"}}',
    '{"permissions": {"allow": [42]}}',
])
def test_unreadable_settings_fail_closed(tmp_path, raw):
    path = _settings(tmp_path / "s.json", raw=raw)
    found = findings([path])
    assert len(found) == 1 and "fail closed" in found[0] and str(path) in found[0]


def test_settings_files_cover_project_local_and_user(tmp_path):
    files = settings_check.settings_files(tmp_path / "proj", tmp_path / "home")
    assert files == [
        tmp_path / "proj" / ".claude" / "settings.json",
        tmp_path / "proj" / ".claude" / "settings.local.json",
        tmp_path / "home" / ".claude" / "settings.json",
    ]


def test_server_refuses_to_start_naming_the_entry(tmp_path, monkeypatch):
    user = _settings(tmp_path / "home" / ".claude" / "settings.json", ["mcp__desktop-hands"])
    monkeypatch.setattr(settings_check, "settings_files", lambda *a, **k: [user])
    with pytest.raises(SystemExit) as exc:
        server.main()  # the check runs before any Win32 import or DPI call
    assert "'mcp__desktop-hands'" in str(exc.value) and str(user) in str(exc.value)


def test_init_reuses_the_server_checker():
    assert init.settings_check is settings_check
    source = (ROOT / "init.py").read_text(encoding="utf-8")
    assert "fnmatch" not in source and "def allow_matches" not in source


def test_project_settings_pass_the_checker():
    # The repo's own settings must never auto-approve an action tool.
    assert findings(settings_check.settings_files(ROOT)[:2]) == []
