"""Pre-flight check. Run `python init.py` before any change. Non-zero exit = stop and ask Mateo."""

import fnmatch
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SERVER = "mcp__desktop-hands"
ACTION_TOOLS = [
    "click", "click_element", "double_click", "right_click", "drag", "type",
    "key", "scroll", "focus", "launch_app", "read_clipboard",
]
REQUIRED = [
    "CLAUDE.md", "memory.md", "init.py", "roles/roles.md", "docs/plan.md",
    "docs/spec-tools.md", "docs/spec-safety.md", ".claude/settings.json",
    ".claude/commands/demo.md", "requirements.txt", ".gitignore", ".mcp.json",
    "desktop_hands/server.py",
]
VENV_PYTHON = Path.home() / ".venvs" / "desktop-hands-mcp" / "Scripts" / "python.exe"
SETTINGS_FILES = [
    ROOT / ".claude" / "settings.json",
    ROOT / ".claude" / "settings.local.json",
    Path.home() / ".claude" / "settings.json",
]


def load_permissions(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8")).get("permissions", {}) or {}
    except FileNotFoundError:
        return {}
    except (json.JSONDecodeError, AttributeError) as exc:
        raise SystemExit(f"FAIL  {path}: unreadable settings ({exc}) — fail closed")


def allow_matches(entry: str) -> bool:
    if entry == SERVER:
        return True
    return any(fnmatch.fnmatchcase(f"{SERVER}__{tool}", entry) for tool in ACTION_TOOLS)


def main() -> int:
    errors = []

    for rel in REQUIRED:
        if not (ROOT / rel).is_file():
            errors.append(f"missing {rel}")
    claude_md = ROOT / "CLAUDE.md"
    if claude_md.is_file() and not claude_md.read_text(encoding="utf-8").strip():
        errors.append("CLAUDE.md is empty")

    for path in SETTINGS_FILES:
        for entry in load_permissions(path).get("allow", []):
            if allow_matches(entry):
                errors.append(f"allow entry '{entry}' in {path} matches a desktop-hands action tool")

    ask = set(load_permissions(ROOT / ".claude" / "settings.json").get("ask", []))
    missing_ask = [t for t in ACTION_TOOLS if f"{SERVER}__{t}" not in ask]
    if missing_ask:
        errors.append(f"project settings.json lacks 'ask' for: {', '.join(missing_ask)}")

    tests = ROOT / "tests"
    if tests.is_dir() and any(tests.rglob("test_*.py")):
        if not VENV_PYTHON.is_file():
            errors.append(f"venv missing: {VENV_PYTHON} (create it and pip install -r requirements.txt)")
        else:
            result = subprocess.run([str(VENV_PYTHON), "-m", "pytest", "-q", str(tests)], cwd=ROOT)
            if result.returncode != 0:
                errors.append(f"pytest failed (exit {result.returncode})")

    if errors:
        for err in errors:
            print(f"FAIL  {err}")
        print("init.py FAILED — stop and ask Mateo.")
        return 1
    print("init.py OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
