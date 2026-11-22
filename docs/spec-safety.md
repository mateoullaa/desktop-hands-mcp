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
- **Hotkey:** `Ctrl+Alt+Shift+K`, registered with `RegisterHotKey` on a background thread with its
  own message loop. If registration fails, the server refuses to start (fail closed).
- **Takeover detection:** a thread polls `GetCursorPos` about every 50 ms, armed **only during a
  run**. Each time it arms it takes a new baseline. After each of its own `SendInput` moves, the
  server records the expected cursor position. Movement it didn't cause (beyond a few px of
  tolerance) writes STOPPED. A `WH_MOUSE_LL` hook (`LLMHF_INJECTED`) is the fallback only if tests
  show false positives.
- **Kill switches fail closed (Mateo, 2026-11-22):**
  - A hotkey or takeover thread that dies (outside a clean shutdown) writes STOPPED.
  - A cursor position that can't be read during a run (UAC prompt, lock screen) writes STOPPED.
  - No input event is sent while either kill switch is not running.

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

One JSON file plus one screenshot per action at `~/.desktop-hands/logs/<date>/`, outside the repo and
OneDrive. NO-CAPTURE applies to the log as well. There is no automatic rotation in v1.
