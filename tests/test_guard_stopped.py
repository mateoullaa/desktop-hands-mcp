"""tools/guard_stopped.py, the PreToolUse hook that keeps Claude away from STOPPED (2026-11-26).
Runs the script as Claude Code does: hook JSON on stdin, exit 2 = blocked."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "tools" / "guard_stopped.py"


def run(payload) -> subprocess.CompletedProcess:
    data = payload if isinstance(payload, str) else json.dumps(payload)
    return subprocess.run([sys.executable, str(SCRIPT)], input=data, capture_output=True,
                          text=True, timeout=30)


@pytest.mark.parametrize("tool, field, value", [
    ("Bash", "command", "rm ~/.desktop-hands/STOPPED"),
    ("Bash", "command", "rm -f $HOME/.desktop-hands/stopped && echo ok"),
    ("PowerShell", "command", r"Remove-Item $env:USERPROFILE\.desktop-hands\STOPPED"),
    ("Write", "file_path", r"C:\Users\someone\.desktop-hands\STOPPED"),
    ("Edit", "file_path", "C:/Users/someone/.desktop-hands/STOPPED"),
])
def test_blocks_anything_naming_the_stopped_file(tool, field, value):
    result = run({"tool_name": tool, "tool_input": {field: value}})
    assert result.returncode == 2 and "the user's to reset" in result.stderr


@pytest.mark.parametrize("payload", [
    {"tool_name": "Bash", "tool_input": {"command": "git status"}},
    {"tool_name": "Bash", "tool_input": {"command": "ls ~/.desktop-hands/logs"}},
    {"tool_name": "Write", "tool_input": {"file_path": "docs/plan.md", "content": "STOPPED"}},
    {"tool_name": "Bash"},
])
def test_allows_everything_else(payload):
    assert run(payload).returncode == 0


def test_unparsable_input_fails_closed_on_the_raw_text():
    assert run("not json ~/.desktop-hands/STOPPED").returncode == 2
    assert run("not json at all").returncode == 0
