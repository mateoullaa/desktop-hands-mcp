# Spec — safety

The controls are: `ask` on action tools, the `launch_app` allowlist, the focus check, the step limit
and the kill switches. The denylists are defense in depth, accepted as imperfect.

## Guard order (every action call, before anything else)

1. STOPPED is set? Refuse: `STOPPED, ask Mateo`.
2. Settings check (below) finds a match? Refuse, naming the entry.
3. Step limit is latched? Refuse.
4. Count the step (steps 41 and later latch and refuse). Start or extend the run.
5. `target_window` not handed out by `list_windows`, gone, or now owned by another process?
   Refuse. NO-INPUT target? Refuse. Elevated target (or its integrity level can't be read)?
   Refuse. Not on the primary monitor? Refuse.
6. Focus `target_window` and verify it is the foreground window. If not: refuse, no input sent.
7. Act, checking the kill hotkey state before each event and STOPPED between `type` chunks.

Read-only tools apply only rule 1 and NO-CAPTURE.

**Startup (Mateo, 2026-11-21):** the server refuses to start if its own token is High or System
integrity, or if the level can't be read. It also refuses on a settings match or a malformed
`config.toml` (below).

## Run window and step limit

- A run starts with the first action call and ends 2 minutes after the last action call.
- At most **40 action calls per run**. Reaching the limit latches "step limit reached" **in memory**
  until the server restarts (`/mcp` reconnect). A latch never clears on idle, so a 2-minute `wait`
  cannot bypass it. A run that ends normally resets the counter.

## STOPPED (both kill switches latch it)

- A flag file at `~/.desktop-hands/STOPPED`. It survives restarts and blocks every tool. Only
  Mateo resets it, by deleting the file. Never a tool, never Claude.
- **The file is the source of truth (Mateo, 2026-11-26):** deleting it unlocks the running
  server on its next call, with no reconnect. Memory holds the latch only when the file could
  not be written (fail closed until restart). A kill-switch thread that died stays locked
  until a reconnect.
- **Claude can't reset it:** a `PreToolUse` hook (`tools/guard_stopped.py`, wired in
  `.claude/settings.json`) blocks any Bash, PowerShell, Write or Edit call that names the file.
  It guards against accidents, not deliberate evasion; the rule above still binds Claude.
- **Hotkey:** `Ctrl+Shift+F12` (Mateo, 2026-11-26; it was `Ctrl+Alt+Shift+K`, which Handy's Ctrl+Alt dictation shortcut swallowed), registered with `RegisterHotKey` on a background thread with its
  own message loop. If registration fails, the server refuses to start (fail closed).
- **Takeover detection:** a thread polls `GetCursorPos` about every 50 ms, armed **only while an action
  acts** (from the guards to the end of the act; Mateo, 2026-11-26: armed for the whole run, it
  latched STOPPED three times while Mateo used the mouse between calls). Each time it arms it takes a new baseline. After each of its own `SendInput` moves, the
  server records the expected cursor position. Movement it didn't cause (beyond a few px of
  tolerance) writes STOPPED. A `WH_MOUSE_LL` hook (`LLMHF_INJECTED`) is the fallback only if tests
  show false positives.
- **Kill switches fail closed (Mateo, 2026-11-22):**
  - A hotkey or takeover thread that dies (outside a clean shutdown) writes STOPPED.
  - A cursor position that can't be read during a run (UAC prompt, lock screen) writes STOPPED.
  - No input event is sent while either kill switch is not running.
  - **The only exception: releasing what is held (Mateo, 2026-11-22).** An action cut short by a
    kill switch, a blocked `SendInput` or lost focus sends key-up and button-up for everything it
    still holds, newest first, so Ctrl or a mouse button is never left down. If a mouse button is
    held, one Esc press goes first, so an interrupted drag is cancelled instead of dropped into
    whatever window is now under the cursor. Nothing else is sent.

## Input integrity

- All input goes through `SendInput` via `ctypes`, with each event tagged in `dwExtraInfo`.
  No pyautogui.
- `type` uses `KEYEVENTF_UNICODE`, sent in chunks of 20 characters, and checks STOPPED between
  chunks. Newlines and tabs go as Enter/Tab presses. Events go one at a time, with the kill
  hotkey state checked before each.
- **Focus routine:** restore the window if minimized → `SetForegroundWindow` (with a tagged
  synthetic Alt tap or `AttachThreadInput` to beat the foreground lock) → verify with
  `GetForegroundWindow`, retrying once. **v1 uses `AttachThreadInput` only:** an Alt tap would
  land in whatever window is in front, which may be a NO-INPUT terminal.
- **`key` allowlist** (anything else is refused, including every `win` combo, `alt+tab`,
  `alt+f4`, `ctrl+shift+esc`, `f12`, `ctrl+shift+i/j/c`, `ctrl+alt+*` and `shift+f10`):
  - single keys: `enter`, `tab`, `shift+tab`, `esc`, `backspace`, `delete`, `up`, `down`, `left`,
    `right`, `home`, `end`, `pageup`, `pagedown`, `space`, `f5`
  - `ctrl+`: `a c v x z y f l t w enter home end left right backspace`
  - `alt+`: `left right`
- `launch_app` allowlist: Edge and Notepad. It is the only way to open an app.
- **Clipboard:** after the agent's own `ctrl+c`/`ctrl+x` in a run, record
  `GetClipboardSequenceNumber`. `read_clipboard` returns text only (max 2,000 characters) and
  refuses if nothing was recorded in this run or the number has changed since.

## Action-tool rules (Mateo, 2026-11-22)

Each of these only adds refusals to the rules above.

**Arguments, launch, concurrency**
- Arguments are validated before rule 1, so a bad argument refuses without counting a step.
  `type`: at most 1,000 characters, no control characters except newline and tab, and the text
  must encode as UTF-16 (a lone surrogate refuses). `scroll`: 1–10 notches, `up`/`down` only.
  `target`: required, at most 200 characters.
- `launch_app` checks that both kill switches are running, then runs rules 1–4 only (there is no
  window yet). It starts apps by absolute path only: Notepad from `%SystemRoot%\System32`, and
  Edge from its App Paths entry, which must end in `msedge.exe`. It waits up to 10 s for a new
  window of that app and returns its id.
- **A new Notepad window must be empty (Mateo, 2026-11-22).** Windows 11 Notepad can restore
  an old session. Before the id is handed out and before any image is taken, UIA must show at
  most one tab and an on-screen editor holding only whitespace, in two consecutive checks
  within about 3 s. Text, a second tab, or no confirmation means `launch_app` refuses with no
  image, and the window stays unknown to the action tools.
- Action and capture calls share one lock and never run concurrently.

**Coordinates**
- A click, drag or scroll refuses a `screenshot_id` taken while `target_window` was not the
  foreground (focus could raise the window and change what is under the pixel), and no step is
  counted. If the foreground changes during the capture, the image matches no window. `focus`
  returns a usable image.
- After focus, the window under a click point, a drag end or a scroll point must be
  `target_window`. A popup of the same process also passes, but only if it is not NO-INPUT and
  `target_window` owns it (`GA_ROOTOWNER`) or it is not an ordinary app window. A second window
  of the same app does not pass. Anything else refuses, with no input sent.

**Typing**
- `type` checks that `target_window` is still the foreground before every event. If it isn't,
  `type` refuses with `focus check failed`.

**Clipboard**
- A copy is recorded only if the clipboard owner is `target_window`'s process, and only once the
  sequence number has held for 150 ms. `read_clipboard` reads at most 2,001 characters and checks
  the sequence number again after the read.

**`ui_tree` and `click_element`**
- `ui_tree` refuses an unlisted window, any visible NO-CAPTURE window, and a confidential target,
  even a minimized one. After the walk it checks NO-CAPTURE again, on the window and anywhere on
  screen. Limits: depth ≤ 15, nodes ≤ 600, at most 5,000 nodes visited, at most 2,000 siblings
  per node, 10 s per walk. Every UIA call runs on a worker thread that is replaced if a call
  hangs. A timed-out walk is cancelled and issues no more ids.
- `ui_tree` never shows the value of a password field, or of a field whose name looks secret
  (password, PIN, CVV, clave...).
- No element id is issued for an empty runtime id, and ids from a failed walk are dropped.
- After focus, `click_element` re-resolves the element by runtime id. The element is stale if it
  is gone or offscreen, has moved more than 2 px, or has a different name or type. The UIA hit
  test at its centre must return the element, a descendant, the same element through another
  provider (same type and rect), or one of its ancestors. Otherwise it refuses and suggests a
  screenshot `click`. The point check from `click` then applies as well.

**Log**
- The action log keeps only the length of `type` text and of clipboard text. A log write never
  raises.

## Focus return (Mateo, 2026-11-26)

After an action call (after its post-action image), and after a refusal or error, the server
brings back the window that was in front when the call started, normally Claude Code. That way
the next approval prompt has the keyboard, and a key Mateo presses for it can't land in the
target. Found in the first live run on the desktop PC: the target stayed in front, approving
took Alt+Tab + Enter, and a stray Enter reached Notepad.

- It uses the focus routine's `AttachThreadInput` path only: **no input event is sent**, so it
  is allowed even when that window is NO-INPUT.
- Skipped when STOPPED is set (no focus change after a kill switch), when that window is gone
  or minimized, or when it is still in front. A failed return never fails the action; the
  result's `note` says whether focus was returned.
- The post-action image is taken before the return, so its `screenshot_id` was taken with
  `target_window` in front and stays usable for the next click (rule 6 raises the target
  again).

## Denylists

- **NO-CAPTURE** (password managers, confidential windows): `screenshot` refuses while one is
  visible (not minimized) anywhere. The post-action image is omitted with a note. `list_windows`
  redacts the title. `ui_tree` refuses. The action log saves no image either.
- **NO-INPUT** (every action tool): terminals (PowerShell, pwsh, cmd, Windows Terminal, conhost),
  the whole VS Code window, the Run dialog, Start and search, **the whole Explorer window** (v1;
  detecting focus on the address bar has the same UIA problem as VS Code's terminal), Task Manager,
  the desktop and the taskbar. Match by process and window class, never by localized title alone.
- Terminals are NO-INPUT only: Claude Code runs in one and must stay visible.
- **Every NO-CAPTURE window is NO-INPUT too** (Mateo, 2026-11-21): no typing or clicking into a
  password manager, a browser password page or a confidential window.
- **Confidential detection:** Explorer windows by real path (`Shell.Application` → `LocationURL`),
  other windows by a title match on `private-folder`, plus extra patterns from
  `~/.desktop-hands/config.toml` (not versioned, outside OneDrive).
- **Password managers** (Mateo, 2026-11-21: usable by anyone, whatever manager they run). By
  process: KeePass, KeePassXC, Bitwarden, 1Password. By case-insensitive title/path substring:
  `password`, `contraseña`, `wallet` (browser password pages, which have no process of their own)
  and the common product names (KeePass, Bitwarden, 1Password, LastPass, Dashlane, NordPass,
  Proton Pass, Enpass, RoboForm, Keeper). The lists live in `desktop_hands/denylist.py`.
- **Explorer fails closed:** a tab with no file path (Home and This PC list recent files), a
  window the Shell doesn't list, or a Shell that can't be read counts as confidential.
- **`config.toml` only adds** to the defaults, never removes. Unknown sections or keys, wrong
  types or empty strings make the server refuse to start (`init.py` reports it too):

  ```toml
  [no_capture]
  patterns = ["mybank"]        # title and Explorer path substrings
  processes = ["Enpass.exe"]
  [no_input]
  processes = ["Slack.exe"]
  ```
- Refusals name the rule, never the title or path they matched.
- **Residual risk (accepted, v1):** text typed into Edge's address bar can trigger protocol
  handlers. Windows shows its own confirmation, and `ask` gates every `type`.

## Settings check (fail closed)

Scan `.claude/settings.json`, `.claude/settings.local.json` and `~/.claude/settings.json` for an
`allow` entry that matches any action tool: an exact name, `mcp__desktop-hands`, or any glob such
as `mcp__desktop-hands__*`. Run it at startup (a match means the server refuses to start) and
before every action call (a match means the call refuses). Either way, name the matched entry.

## Action log

One JSON file per action at `~/.desktop-hands/logs/<date>/`, outside the repo and OneDrive.
**Screenshots are never written to disk (Mateo, 2026-11-26):** an app can show private data on
screen (Edge's address bar shows the clipboard), and a saved image would keep it. The image still
goes to Claude in the tool result. There is no automatic rotation in v1.
