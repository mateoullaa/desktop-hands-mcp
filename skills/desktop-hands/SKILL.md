---
name: desktop-hands
description: >-
  Operate a live Windows desktop safely and efficiently through the desktop-hands
  MCP server. Use when the user asks to inspect or control Windows desktop apps
  (launch Edge or Notepad, navigate UI, click, type, scroll, or copy/paste) with
  desktop-hands tools. Do not use for tasks that can be solved directly with
  shell commands, file tools, or APIs.
---

# desktop-hands — Live Desktop Operator Playbook

This skill pairs with the `desktop-hands` MCP server. Tool schemas and allowlists
come from the server itself; this playbook covers the human-in-the-loop safety
flow, step budgeting, and real-world Windows quirks that schemas cannot enforce.

## 1. Pre-flight check (before step 1)

1. Verify the server is connected by calling `list_windows` (read-only, 0 steps).
2. Before calling the **first action tool**, confirm with the user:
   - Password managers and confidential windows are closed or minimized.
   - Nothing sensitive is on the clipboard (browser address bars such as Edge's
     `ctrl+l` dropdown can display clipboard text in the post-action image).
   - They will approve prompts with the **keyboard only** and keep the mouse
     still while an action runs (mid-action mouse movement trips takeover
     detection; `Ctrl+Shift+F12` is the emergency kill switch).
3. Inspect the target window in `list_windows`:
   - Never target a `no_capture: true` window or a NO-INPUT app (terminals,
     VS Code, File Explorer, Task Manager, desktop, taskbar). Use native shell
     or file tools, or ask the user instead.
   - v1 is **primary-monitor only**. If the target's `rect` does not intersect
     the primary monitor, ask the user to move it there before spending a step.

## 2. Perception and step budget

Every action costs **1 of 40 steps**, **1 manual approval**, and **1 post-action
image** (768 px long edge, ~440 tokens at 16:9). Plan the shortest sequence
before acting.

1. **Discover windows first:** `list_windows` gives the numeric `target_window`
   id. Never guess or reuse ids from an earlier session.
2. **Try UI Automation before pixels:** call `ui_tree` (0 steps, text only) and
   use `click_element` when the target control has a clear name and role.
3. **Reuse post-action images:** every successful action already returns a fresh
   `screenshot_id` and small image taken with `target_window` in front. Do not
   call `screenshot` right after an action unless you genuinely need higher
   detail.
4. **Escalate image size last:** `screenshot` (1280 px, ~1,230 tokens at 16:9)
   is the fallback; reserve `screenshot` with `full=True` for tiny or unreadable
   text only.
5. **Respect the foreground rule for coordinates:** `click`, `double_click`,
   `right_click`, `drag`, and `scroll` refuse any `screenshot_id` captured while
   another window was foreground. If `target_window` was not in front, call
   `focus` once and use the `screenshot_id` it returns.

## 3. Acting cleanly

- **Open apps only via `launch_app`:** Edge and Notepad are launched through
  `launch_app` (`target_window="new"`). Never try to launch apps through the
  Start menu, taskbar, Run dialog, or File Explorer—all of them are NO-INPUT.
- **Prefer allowlisted shortcuts over pixel clicks:** `key` combos like `ctrl+l`,
  `ctrl+a`, `ctrl+c`, `ctrl+v`, `tab`, `enter`, and `esc` are faster and immune
  to scroll or DPI shifts. Keep the Edge address-bar clipboard caveat in mind
  before pressing `ctrl+l`.
- **One-strike fallback from `click_element`:** if `click_element` refuses as
  stale or not-at-centre on a static control (known on classic Win32 menu bars
  and thin web DOMs), do **not** loop on `click_element`—switch immediately to
  `click` using coordinates from the latest foreground image.
- **Write auditable `target` strings:** the `target` argument is what the user
  reads on the approval prompt. Name the exact control (e.g., `"Edge address
  bar"`, `"Notepad editor"`, `"Search button"`), never generic labels like
  `"window"` or `"button"`.
- **Verify exact text via clipboard:** when you need to confirm typed or copied
  text accurately, use `key` (`ctrl+a`, then `ctrl+c`) followed by
  `read_clipboard` instead of guessing from a 768 px image.
- **Let slow pages settle without burning steps:** use `wait` (read-only, max
  10 s) when a page or app is still loading.

## 4. Safety boundaries (all MCP clients)

- **Never touch `~/.desktop-hands/STOPPED`** with shell, file, or script tools.
  Only the human clears that file.
- **Never ask the user to auto-approve action tools** or click "don't ask
  again". Note: the server's `settings_check` and `PreToolUse` guard hook only
  cover Claude Code configs; on other MCP clients (Antigravity, Gemini CLI,
  Codex), Win32 guards still run, and you must still wait for explicit human
  approval before every action.
- **Never persist screen content:** do not copy window titles, page text, or
  clipboard values into repo files, commit messages, or memory logs.

## 5. Refusals and recovery

Do not load the recovery runbook up front. If any tool returns a refusal,
unexpected state, or `STOPPED`, read [references/recovery.md](./references/recovery.md)
and follow the matching entry before retrying.
