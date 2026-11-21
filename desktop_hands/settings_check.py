"""Settings check (fail closed): no `allow` entry may auto-approve a desktop-hands action tool.

Contract: docs/spec-safety.md, "Settings check". Stdlib only: `init.py` imports this module with
the system Python, outside the venv.
"""

from __future__ import annotations

import fnmatch
import json
from pathlib import Path

SERVER = "mcp__desktop-hands"
ACTION_TOOLS = (
    "click", "click_element", "double_click", "right_click", "drag", "type",
    "key", "scroll", "focus", "launch_app", "read_clipboard",
)
PROJECT_ROOT = Path(__file__).resolve().parent.parent


class UnreadableSettings(Exception):
    pass


def settings_files(root: Path = PROJECT_ROOT, home: Path | None = None) -> list[Path]:
    home = Path.home() if home is None else home
    return [
        root / ".claude" / "settings.json",
        root / ".claude" / "settings.local.json",
        home / ".claude" / "settings.json",
    ]


def load_permissions(path: Path) -> dict:
    """The file's `permissions` object; {} if the file doesn't exist. Anything malformed raises."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        raise UnreadableSettings(f"unreadable settings {path} ({exc})") from exc
    if not isinstance(data, dict):
        raise UnreadableSettings(f"unreadable settings {path} (top level is not an object)")
    perms = data.get("permissions", {})
    if perms is None:
        perms = {}
    if not isinstance(perms, dict):
        raise UnreadableSettings(f"unreadable settings {path} ('permissions' is not an object)")
    for key in ("allow", "ask", "deny"):
        rules = perms.get(key, [])
        if not isinstance(rules, list) or not all(isinstance(r, str) for r in rules):
            raise UnreadableSettings(f"unreadable settings {path} ('{key}' is not a list of strings)")
    return perms


def allow_matches(entry: str) -> bool:
    """Exact tool name, the bare server name, or any glob that covers an action tool."""
    if entry == SERVER:
        return True
    return any(fnmatch.fnmatchcase(f"{SERVER}__{tool}", entry) for tool in ACTION_TOOLS)


def findings(files: list[Path]) -> list[str]:
    """Every problem across `files`. An unreadable file is a finding (fail closed)."""
    out = []
    for path in files:
        try:
            allow = load_permissions(path).get("allow", [])
        except UnreadableSettings as exc:
            out.append(f"{exc}, fail closed")
            continue
        out += [f"allow entry '{e}' in {path} matches a desktop-hands action tool"
                for e in allow if allow_matches(e)]
    return out


def refusal(files: list[Path] | None = None) -> str | None:
    """Guard rule 2: the refusal string naming the first finding, or None."""
    found = findings(settings_files() if files is None else files)
    if not found:
        return None
    return f"settings check failed: {found[0]}. Remove it, then reconnect via /mcp"
