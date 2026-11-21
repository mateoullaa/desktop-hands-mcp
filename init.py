"""Pre-flight check. Run `python init.py` before any change. Non-zero exit = stop and ask Mateo."""

import subprocess
import sys
from pathlib import Path

# The same checkers the server runs at startup (stdlib only).
from desktop_hands import denylist, settings_check

ROOT = Path(__file__).resolve().parent
REQUIRED = [
    "CLAUDE.md", "memory.md", "init.py", "roles/roles.md", "docs/plan.md",
    "docs/spec-tools.md", "docs/spec-safety.md", ".claude/settings.json",
    ".claude/commands/demo.md", "requirements.txt", ".gitignore", ".mcp.json",
    "desktop_hands/server.py", "desktop_hands/settings_check.py",
]
VENV_PYTHON = Path.home() / ".venvs" / "desktop-hands-mcp" / "Scripts" / "python.exe"


def main() -> int:
    errors = []

    for rel in REQUIRED:
        if not (ROOT / rel).is_file():
            errors.append(f"missing {rel}")
    claude_md = ROOT / "CLAUDE.md"
    if claude_md.is_file() and not claude_md.read_text(encoding="utf-8").strip():
        errors.append("CLAUDE.md is empty")

    errors += settings_check.findings(settings_check.settings_files(ROOT))
    try:
        denylist.load_config()  # ~/.desktop-hands/config.toml; missing is fine
    except denylist.ConfigError as exc:
        errors.append(f"config.toml: {exc} (the server would refuse to start)")

    try:
        ask = set(settings_check.load_permissions(ROOT / ".claude" / "settings.json").get("ask", []))
    except settings_check.UnreadableSettings:
        ask = set()  # already reported by findings()
    missing_ask = [t for t in settings_check.ACTION_TOOLS
                   if f"{settings_check.SERVER}__{t}" not in ask]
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
