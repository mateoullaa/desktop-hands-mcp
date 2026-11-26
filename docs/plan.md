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
| 12 | **E2E** | **Live:** `/demo` passes 3 of 3 runs within 40 steps; `.mcp.json` expansion verified on the other machine, the desktop PC |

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

## Live session 2026-11-22 (notebook, Mateo present): stopped after step 1

- Done: `/mcp` reconnect showed all 15 tools (4 `allow`, 11 `ask`); `list_windows` worked.
- `launch_app` notepad (step 1 of the run) returned a window restored from Notepad's previous
  session, showing an old file. The run stopped; with Mateo's OK both copies of the image were
  deleted. Fix in 71e5118 (spec rule + code + tests, lesson in `memory.md`). Mateo set Notepad to
  start a new session.
- Takeover latched STOPPED 10 s later: Mateo moved the mouse (not a false positive). He deleted
  the file, but the server also latches in memory: a `/mcp` reconnect is still needed.
- The fix has not run live yet.

## Next live session (needs Mateo present): START HERE

0. Before anything: Mateo switches out of auto mode (live runs never run in it), then `/mcp`
   reconnect (clears the in-memory STOPPED latch and loads 71e5118). Confirm no
   `~/.desktop-hands/STOPPED` file.
1. Measure the Notepad blank check first, read-only: with an empty Notepad open, `ui_tree` on it.
   Expect at most one `TabItem` and a `Document` or `Edit` editor whose value reads `""`. If the
   editor's value is unreadable (no ValuePattern), the check would always refuse: fix it (e.g.
   TextPattern) before `launch_app`.
2. Leftover from task 7: `tools/live_check_task8.py levels` with the MCP server disconnected, an
   elevated window open and Edge's password page open (expect High for the elevated one;
   `no_capture=True` for Edge). Can run at the end of the session instead.
3. First supervised tool calls, keyboard-only approvals: `launch_app` Notepad → `type`
   "Córdoba" → `key ctrl+a` → `key ctrl+c` → `read_clipboard`. Then `ui_tree` on Notepad and a
   `click_element`. Kill hotkey once mid-`type`, then Mateo deletes STOPPED.
   Measure `click_element`'s centre check on Edge and Notepad buttons (read-only part first):
   on VS Code it accepted 5 of 10 visible buttons; the rest fall back to a screenshot `click`.
   Check too that Edge's `ctrl+c` is recorded (the clipboard owner must be Edge's process).
4. Task 11: does `ask` still prompt in auto mode (record the answer in `CLAUDE.md`); a mid-session
   "don't ask again" makes the next call refuse (the settings check).
5. Before `/demo`: Edge can restore old tabs too. Check what Edge's startup setting opens
   (Mateo reads it out, no screenshot), and propose an Edge rule to Mateo if a new window can
   show old pages. No Edge `launch_app` until then.
6. Task 12: `/demo` 3 of 3 within 40 steps; `.mcp.json` expansion on the desktop PC.

### Live session 2026-11-26 (desktop PC:Windows 10, 100% DPI, Medium integrity)

- PC setup: venv created, `init.py` OK; `/mcp` connected, so `.mcp.json`'s `${USERPROFILE}`
  expansion works on this machine (task 12's machine check).
- Step 1 passed: `list_windows`; `ui_tree` on classic Notepad shows one `Edit`, no tabs.
- Step 3 partly: `launch_app` notepad passed the blank check on classic Notepad; `type`
  "Córdoba" (accent correct); `ctrl+a`, `ctrl+c`, `read_clipboard` worked. The clipboard read
  `"\r\nCórdoba"`: a stray Enter from approving via Alt+Tab. Fixed with the "Focus return" rule
  in `docs/spec-safety.md` (Mateo's OK, 2026-11-26). Run paused at step 5 of 40.
- Edge was on the second monitor: off-primary, so the server won't act on it there.
- After `/mcp` reconnect (new code): focus return passed on every action (Enter only, no
  Alt+Tab); clipboard read exactly `Córdoba`; `click_element` on the editor passed; screenshot
  `click` at 100% DPI landed exactly and opened the Edit menu, which stayed open after focus
  returned. A takeover (mouse moved within 2 min of the last call) latched STOPPED once, as
  designed.
- **Known limit (Mateo OK, 2026-11-26):** `click_element` on classic Notepad's menu items
  (Win32 menu bar) always refuses as stale, though nothing moved. Hypothesis, unverified: the
  MSAA proxy hands out a new runtime id per query, so re-resolving never matches. The spec's
  fallback (screenshot `click`) works. Not fixed: the demo runs on Edge. Verify with a
  read-only probe if it shows up on Edge.
- **Kill hotkey vs. Handy:** with Handy running (its dictation shortcut is Left Ctrl + Left
  Alt), Ctrl+Alt+Shift+K latched nothing. With Handy closed, the hotkey latched STOPPED
  (`hotkey`) at once. A 952-character `type` finishes in about a second, too fast to hit the
  hotkey mid-type by hand; the mid-type stop stays covered by unit tests.

**v1 DONE (2026-11-26, desktop PC).** Task 11 passed: `ask` prompts in auto mode; "don't ask
again" adds an `allow` entry and the next call refuses, naming it. Task 12 passed: `/demo` in 5
of 40 steps (Mateo: 1 run is enough), Edge set to open the new tab page, result typed into a
fresh Notepad. Ctrl+Shift+F12 latched STOPPED (`hotkey`) with Handy running. Takeover now
arms only while an action acts. The action log no longer saves screenshots (2026-11-26).
STOPPED now resets by deleting the file, no reconnect; a hook keeps Claude off it. Verified
live 2026-11-26: the hook blocked a probe, Mateo's `!` command passed it, Ctrl+Shift+F12 →
refused → file deleted → `list_windows` and a `key` worked with no reconnect; the log held
only `.json`.
**Notebook to-do:** delete the old PNGs in `%USERPROFILE%\.desktop-hands\logs\` there.

Earlier finish plan (kept for history):
**Resume here (short finish, Mateo 2026-11-26: keep it fast).** Step 3 is done. Kill hotkey
moved to **Ctrl+Shift+F12** so Handy can keep running. Remaining, in one sitting:
1. Task 11 (auto mode `ask` + "don't ask again" refusal).
2. Task 12: Edge on the primary monitor, its startup setting checked, then `/demo`.
3. Last: press Ctrl+Shift+F12 once with Handy running; pass = STOPPED with reason `hotkey`.
Step 2 (`live_check_task8.py levels`) is optional.

Machine names (Mateo, 2026-11-22): the notebook and the desktop PC are the two machines.
Earlier entries that say "PC" mean the notebook.

## Proposed spec additions (task 9; already in code, refusals only)

**2026-11-22:** Mateo approved all 22 rules and they are now in `docs/spec-safety.md`. Rules 3
and 10 are the explicit exception under "Kill switches fail closed"; the rest are under
"Action-tool rules", with 2 merged into 9. History:

1. **Point on target:** after focus, the window under a click, a drag end or a scroll point must be
   `target_window`, or a popup of the same process that is not NO-INPUT. Otherwise refuse, with
   no input sent.
2. **Focus re-check mid-`type`:** before every 20-character chunk; if another window took the
   foreground, refuse (`focus check failed: ...`).
3. **Release on interruption:** an action cut short (kill switch, blocked `SendInput`) sends
   key-up/button-up for whatever it still holds, so Ctrl or the mouse button is never left down.
4. **Argument limits:** `type` max 1,000 characters, no control characters except newline/tab;
   `scroll` 1-10 notches, `up`/`down` only; `target` required, max 200 characters. Bad arguments
   refuse before the step is counted.
5. **`launch_app`** runs rules 1-4 only (there is no window yet), then waits up to 10 s for a new
   window of that app and returns its id.
6. **One lock:** action and capture calls never run concurrently (mcp runs sync tools in worker
   threads).

Added after the independent review of task 9 (2026-11-22):

7. **Coordinates need an image of the right arrangement:** a click/drag/scroll refuses a
   `screenshot_id` taken while `target_window` was not the foreground (focus could raise the
   window and change what is under the pixel). No step is counted; `focus` returns a usable
   image. A foreground change during the capture marks the image as matching no window.
8. **Popups, tightened:** a covering window of the same process passes only if `target_window`
   owns it (`GA_ROOTOWNER`) or it is not an ordinary app window. A second Edge window does not.
9. **Focus checked before every typed event**, not only every 20 characters.
10. **An interrupted drag (or click) sends Esc before the button-up**, so a drag is cancelled, not
    dropped into whatever window is now under the cursor.
11. **Clipboard:** the copy is recorded once the sequence number holds for 150 ms; the number is
    checked again after the read; at most 2,001 characters are read; the log keeps only the
    clipboard text's length.
12. **`launch_app`** checks the kill switches first and starts apps by absolute path only
    (Notepad from `%SystemRoot%\System32`, Edge from its App Paths registration).
13. **`type` refuses text that can't be encoded** (a lone surrogate); the log never raises.

Task 10 (`ui_tree`, `click_element`), also code-only:

14. `ui_tree` refuses an unlisted window, any visible NO-CAPTURE window and a confidential
    target (even minimized). Never reads a password field's value. Limits: depth ≤ 15,
    nodes ≤ 600, at most 5,000 nodes visited, 10 s per walk.
15. `click_element` re-resolves the element by runtime id after focus (gone, offscreen, moved
    more than 2 px, or a different name or type: stale), then runs the same point check as
    `click`.

Added after the independent review of task 10 (2026-11-22):

16. UIA walks: sibling lists capped at 2,000 per node; every UIA call runs on a daemon worker
    that is replaced if a call hangs; a timed-out walk is cancelled and issues no more ids.
17. No element id for an empty runtime id; ids from a failed walk are dropped.
18. `ui_tree` re-checks NO-CAPTURE (anywhere and on the window) after the walk.
19. `click_element` hit-tests the element's centre: it must find the element, a descendant,
    the same element via another provider (same type and rect), or one of its ancestors.
    Otherwise it refuses and suggests a screenshot `click`.
20. Values of fields whose name looks secret (password, PIN, CVV, clave...) are never shown.
21. A copy is recorded only if the clipboard owner is target_window's process.
22. The log keeps only the length of `type` text; Edge's App Paths entry must end in
    `msedge.exe`.

Commit note: tasks 9 and 10 share `actions.py` and `server.py`, so they landed in one commit
whose subject names both.

## Planner self-audit — 2026-11-20

- **Scope: PASS.** Cut from v1: multi-monitor support, detecting VS Code's integrated terminal
  (the whole window is NO-INPUT), the `WH_MOUSE_LL` hook (fallback only), and log rotation.
- **Coverage: PASS.** Success criteria → tasks: E2E 12; "Córdoba" 7; kill during `type` 8;
  unit tests 3–10 (scaling 5, STOPPED/takeover 3+8, latch 3, denylists 6+10, focus check 7).  Both open brief items map to a task: the auto-mode check to 11, user-scope settings to 4.
- **Sequencing: PASS.** Pure logic (3–4) comes before Win32 (5–8). Guards (4) come before any
  action tool (9). No live check runs before the kill switches (8) exist.
