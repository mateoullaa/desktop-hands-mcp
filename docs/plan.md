# Plan — v1

Owned by the Planner. A task is done when its `task N: ...` commit exists (no `PROGRESS.md`).
"Live" = acts on the real desktop: Mateo present, with his OK.

| # | Task | Success criterion |
|---|---|---|
| 1 | **UIA spike.** Dump Edge's tree with `pywinauto` and with `uiautomation` (30 min budget) | Timing and node count for each, in the commit message; the winner recorded in `docs/spec-tools.md` and `requirements.txt`; the loser not installed |
| 2 | **Venv + server skeleton + `.mcp.json`.** `MCPServer` stdio server (mcp 2.x's FastMCP), DPI awareness at startup, stderr-only logging, `list_windows` (no redaction yet) | `/mcp` shows `desktop-hands` connected on the PC; `list_windows` returns windows; `${USERPROFILE}` expansion works; requirements pinned |
| 3 | **Core state (pure logic):** run window, step counter + latch, STOPPED flag file; the read-only `wait` tool (it had no task) | Unit tests with a fake clock: a run ends after 2 min idle, the limit latches at 40, `wait` doesn't clear the latch, STOPPED blocks every tool and survives a restart |
| 4 | **Guard pipeline + settings check**, in the order from `docs/spec-safety.md`, applied to every action tool | Unit tests: the guard order; a matching `allow` refuses at startup and per call, naming the entry; `init.py` reuses the same checker |
| 5 | **Screenshots + coordinate mapping:** `screenshot`, ids, small/default/full sizes, primary-monitor-only, staleness | Unit tests: scaling at 100/125/150% DPI for each size; a stale id is refused; an off-primary window is refused |
| 6 | **Denylists:** NO-CAPTURE and NO-INPUT detection, `config.toml` loader, redaction in `list_windows` | Unit tests on fake window lists: redaction, `screenshot` refusal, every NO-INPUT class/process, Explorer `LocationURL` match |
| 7 | **Win32 input layer:** tagged `SendInput` (mouse, key, unicode), the focus routine, elevated-target refusal | Unit tests with mocked `user32`: struct packing, unicode events for "Córdoba", focus check refuses without input |
| 8 | **Kill switches:** hotkey thread (fail closed), takeover polling armed only during a run | Unit tests: arming and re-baseline, own moves don't trip it, foreign moves do, a failed `RegisterHotKey` blocks startup. **Live (first live session):** `type` writes "Córdoba" in Notepad; the hotkey during a 200-char `type` stops it and the next call returns STOPPED |
| 9 | **Action tools:** click family, drag, scroll, `type`, `key` (allowlist), `focus`, `launch_app`, `read_clipboard`, post-action small image, action log | Unit tests for the tool layer: the allowlist refuses `win`, `alt+tab` and others; the clipboard sequence rule; the log omits the image under NO-CAPTURE |
| 10 | **`ui_tree` + `click_element`:** limits, ids, staleness, NO-CAPTURE refusal | Unit tests on a fake tree: truncation flag, an id invalidated after an action, a moved element refused |
| 11 | **Permission verification** | **Live:** does `ask` still prompt in auto mode (record in `CLAUDE.md`); a mid-session "don't ask again" makes the next call refuse |
| 12 | **E2E** | **Live:** `/demo` passes 3 of 3 runs within 40 steps; `.mcp.json` expansion verified on the notebook |

## Carried into task 8 (status at 2026-11-21, after task 7)

Tasks 1–7 are done. The guard pipeline is fully wired in `main()` (no placeholders), but no
action tool exists yet (task 9), so nothing can act on the desktop. Unverified until a live run:

- Mouse normalization lands on the intended pixel at 125% (this PC): compare `GetCursorPos`
  after a tagged move. Takeover detection (task 8) needs this expected position anyway.
- `set_foreground` via `AttachThreadInput` actually beats the foreground lock when Claude Code
  (VS Code) is in front. If it doesn't, the spec's other option (a tagged Alt tap) sends a key
  to the front window: propose it to Mateo before using it.
- The browser password-page title patterns (`password`, `contraseña`, `wallet`) match Edge's
  real password page titles on this PC: open it, `list_windows` shows it redacted.
- Reading the integrity level of a real High-integrity process (none was open in task 7).
- The task 8 live checks in the table: "Córdoba" in Notepad; the hotkey during a 200-char
  `type`.

## Task 8 live session (2026-11-22, PC, Mateo present, `tools/live_check_task8.py`)

- `type`: guard pipeline passed; `AttachThreadInput` beat the foreground lock with Claude Code in
  front; 4 of 4 tagged moves landed at (0, 0) px off at 125%; own moves did not trip takeover;
  Notepad read exactly "Córdoba" (Mateo confirmed).
- `hotkey`: Ctrl+Alt+Shift+K during a paced 200-char `type` stopped it at the next event (204 of
  400 sent), latched STOPPED on disk, and the next call returned `STOPPED, ask Mateo`. Only
  digits landed in Notepad: holding the modifiers injected nothing stray.
- `takeover`: no false positive while idle in a run; Mateo's mouse move latched STOPPED and the
  next call was refused.
- Still open: Edge's password-page titles and a real High-integrity process (`levels` phase).

## Planner self-audit — 2026-11-20

- **Scope: PASS.** Cut from v1: multi-monitor support, detecting VS Code's integrated terminal
  (the whole window is NO-INPUT), the `WH_MOUSE_LL` hook (fallback only), and log rotation.
- **Coverage: PASS.** Success criteria → tasks: E2E 12; "Córdoba" 7; kill during `type` 8;
  unit tests 3–10 (scaling 5, STOPPED/takeover 3+8, latch 3, denylists 6+10, focus check 7).  Both open brief items map to a task: the auto-mode check to 11, user-scope settings to 4.
- **Sequencing: PASS.** Pure logic (3–4) comes before Win32 (5–8). Guards (4) come before any
  action tool (9). No live check runs before the kill switches (8) exist.
