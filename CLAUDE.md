# desktop-hands-mcp

A local stdio MCP server that gives Claude Code eyes and hands on Windows 11 (UIA tree +
screenshots + Win32 `SendInput`). Claude Code is the brain; there is no separate LLM loop.
Personal hobby project. Specs: `docs/spec-tools.md`, `docs/spec-safety.md`. Plan: `docs/plan.md`.

## Session start (in this order)

1. `python init.py`. If it fails: **stop, don't continue, ask Mateo.**
2. Read `memory.md` and apply its lessons.
3. Where we left off: `git log --oneline -15` plus `docs/plan.md`. This is a lightweight harness
   (no `PROGRESS.md`): a task is done when its `task N:` commit exists.

## Layout

- `desktop_hands/`: the server package. `winapi.py` is the only module that calls Win32; the rest
  takes an `api` object. Entry point `python -m desktop_hands`. `state.py` holds the safety
  state (STOPPED flag, run window, step latch), with an injected clock. `guards.py` is the guard
  pipeline every tool goes through, in spec order. `settings_check.py` (stdlib only) is the one
  `allow`-entry checker: the server runs it at startup and per action call, and `init.py`
  imports it. `capture.py` handles screenshots (primary monitor, in memory only), ids, staleness
  and the screenshot-pixel → physical-pixel mapping. `denylist.py` holds NO-CAPTURE and
  NO-INPUT plus the `~/.desktop-hands/config.toml` loader (stdlib only; `init.py` validates it).
  `sendinput.py` builds tagged `SendInput` events and sends them through an injected `user32`.
  `targets.py` holds rule 5 (known id, NO-INPUT, elevation, primary), rule 6 (focus) and the
  startup self-integrity check. `killswitch.py` holds the hotkey thread and the takeover poller;
  both latch STOPPED, and the Sender asks `KillSwitches.interrupted()` before every event.
  `actions.py` is the action tool layer (key allowlist, clipboard rule, point-on-target check,
  post-action image), all under one lock shared with the capture tools; `server.py` only wraps
  it. `actionlog.py` writes `~/.desktop-hands/logs/<date>/` (JSON only: no titles,
  never a screenshot). `uitree.py` is the pure `ui_tree` / element-id logic; `uia.py` is the only module
  that imports `uiautomation`, and runs every walk on one dedicated COM thread.
- `tools/guard_stopped.py`: the `PreToolUse` hook (wired in `.claude/settings.json`, checked by
  `init.py`) that blocks Claude's shell and file tools from touching the STOPPED file.
- `tools/`: live-check scripts (`live_check_task8.py`). They act on the real desktop: run them
  only with Mateo present and his OK, with the MCP server disconnected.
- `tests/`: pytest, with the Win32 fakes in `tests/fakes.py`. `init.py` runs them with the venv's
  Python.
- `.mcp.json`: launches the venv's Python with `-m desktop_hands`, so start Claude Code from the
  project root. SDK: `mcp` 2.x, where FastMCP is `MCPServer` (`mcp.server.mcpserver`).

## Roles (sequential, one agent)

Planner → Builder → Reviewer, as defined in `roles/roles.md`. Reviewer runs at the end of every
task. A failure means a fix loop plus a lesson appended to `memory.md`, and no advance.

## Rules

- **English everywhere:** conversation, code, comments, `.md` files, commits.
- **The server never writes to stdout** (it breaks stdio MCP). Log to stderr or to a file.
- **Unit tests never touch the real desktop.** Win32 calls are mocked. A live run (the server
  acting on the real screen) happens only with Mateo present and after his OK.
- **Never store screen content.** No window titles, page text or screenshots in `memory.md`,
  commits or any repo file. Lessons are technical only.
- **Specs are the source of truth.** Changing a safety rule in `docs/spec-safety.md` needs
  Mateo's OK first.

## Live runs (Mateo's rules)

- Never run with `--dangerously-skip-permissions`. Auto mode is fine: `ask` still prompts on
  every action tool in auto mode (verified 2026-11-26, task 11).
- Never pick "don't ask again" on a `desktop-hands` prompt. Verified 2026-11-26 (task 11): it adds
  an `allow` entry to `.claude/settings.local.json`, and the next action call refuses, naming
  it. Remove the entry; the check runs on every call, so no reconnect is needed.
- Approve prompts **with the keyboard**. The mouse is free between calls; moving it while an
  action is running trips STOPPED (takeover is armed only then, since 2026-11-26).
  After each action the server gives focus back to Claude Code (spec "Focus return"), so the
  prompt already has the keyboard: just press Enter, no Alt+Tab.
- Close password managers and confidential windows before a run.
- Nothing sensitive in the clipboard: Edge's address bar shows it, and the post-action image
  (sent to Claude, never saved to disk) would capture it.
- Kill hotkey: **Ctrl+Shift+F12** (was Ctrl+Alt+Shift+K until 2026-11-26: Handy swallowed it).
- **Reset STOPPED: Mateo runs `! rm ~/.desktop-hands/STOPPED`. No reconnect** (since
  2026-11-26). Claude never resets it; a `PreToolUse` hook (`tools/guard_stopped.py`) blocks
  Claude's shell and file tools from touching it.
- `/mcp` reconnect is needed only for: the 40-step limit, a code change, or a kill-switch
  thread that died (the refusal says STOPPED even after the file is deleted).
- Notepad's startup setting must be "start a new session": `launch_app` refuses a Notepad window
  that opens with old content.
- Demo: `/demo` (`.claude/commands/demo.md`).

## Skills, agents, MCP: on demand only

- MCP know-how: the global skill `anthropic-skills:mcp-builder`.
- Local catalog (Claude-Plugins), resolved on the notebook as
  `<local path>`. On another machine, re-resolve in this
  order, first hit wins, never guess: `$CLAUDE_PLUGINS_DIR`; the first ancestor holding
  `<catalog dir>`; `<local path>`;
  `<local path>`.
- Install only a matched item, project-scoped (`.claude/skills/` or `.claude/agents/`), after OK.
- Non-Markdown documents (PDF, DOCX, XLSX) are converted with MarkItDown through
  `tools/convert_to_markdown.py` (create it the first time one appears), never read as raw bytes.

## Maintenance

- Edit this file in place (a targeted addition, not a rewrite) whenever a task adds a `roles/`
  file, a standing tool, a top-level folder or a rule change. The Reviewer fails the task if the
  reference is missing. Push detail into the referenced file to keep this one short.

## Git and machines

- No Stop hook: commit by hand, one `task N: ...` commit per task that passes the Reviewer.
- At the end of every session: propose `git push origin main` (private remote) and run it only with
  Mateo's OK.
- Two machines: the notebook and the desktop PC. Venv:
  `%USERPROFILE%\.venvs\desktop-hands-mcp`, outside OneDrive, one per machine.
