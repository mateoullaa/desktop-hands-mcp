"""PreToolUse hook: Claude never touches ~/.desktop-hands/STOPPED. Only the user resets it.

Wired in .claude/settings.json for Bash, PowerShell, Write and Edit (2026-11-26). Reads the
hook's JSON from stdin; exits 2 (block, the message goes back to Claude) when the command or file
path names both `.desktop-hands` and `STOPPED`. Reading the reason stays possible through the
Read tool, which this hook does not match.

A guard against accidents, not against deliberate evasion: the rule in CLAUDE.md still applies.
The user's own `! rm ...` runs outside the tool layer. Stdlib only.
"""

from __future__ import annotations

import json
import sys

MESSAGE = ("blocked: ~/.desktop-hands/STOPPED is the user's to reset. Ask them to run "
           "`! rm ~/.desktop-hands/STOPPED`.")


def names_stopped(text: str) -> bool:
    t = text.replace("\\", "/").lower()
    return ".desktop-hands" in t and "stopped" in t


def blocked(payload: dict) -> bool:
    tool_input = payload.get("tool_input")
    if not isinstance(tool_input, dict):
        return False
    fields = [tool_input.get(k) for k in ("command", "file_path", "path")]
    return any(isinstance(v, str) and names_stopped(v) for v in fields)


def main() -> int:
    raw = sys.stdin.read()
    try:
        payload = json.loads(raw)
        hit = blocked(payload) if isinstance(payload, dict) else names_stopped(raw)
    except ValueError:
        hit = names_stopped(raw)  # unparsable: decide on the raw text, fail closed
    if hit:
        print(MESSAGE, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
