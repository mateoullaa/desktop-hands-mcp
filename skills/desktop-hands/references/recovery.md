# Recovery Runbook — `desktop-hands` Refusals

Load this file only when a tool returns a refusal or unexpected state. Do not
retry the same failing call in a loop.

## Refusal table

| Refusal prefix / condition | Cause | Next step |
|---|---|---|
| `STOPPED, ask the user` | Kill hotkey (`Ctrl+Shift+F12`), mid-action mouse takeover, or a dead kill-switch thread latched `~/.desktop-hands/STOPPED`. | Stop acting immediately. Ask the user to clear it (`rm ~/.desktop-hands/STOPPED` in Git Bash). Never touch the file yourself. No MCP reconnect is needed unless the refusal persists after deletion (dead watcher thread). |
| `settings check failed` | A Claude Code settings file has an `allow` rule matching an action tool (e.g., after clicking "don't ask again"). | Report the exact file and entry named in the refusal so the user can remove it. The check runs on every call; reconnect only if startup itself failed. |
| `step limit reached (40), reconnect via /mcp` | The run hit its 40-action ceiling; the latch stays set in memory. | Stop and ask the user to reconnect the MCP server (`/mcp`). Do not call `wait`—idle time never clears the latch. |
| `NO-CAPTURE: a password manager or confidential window is visible` | A password manager, browser password page, or user-configured confidential window/Explorer path is visible. | Stop capturing. Ask the user to close or minimize that window, then resume. |
| `NO-INPUT:` | Target is a terminal, VS Code, File Explorer, Task Manager, desktop, taskbar, or NO-CAPTURE window. | Do not retry with `desktop-hands`. Switch to native shell/file tools or ask the user to perform the step. |
| `screenshot_id was taken while target_window was not in front` | The image came from a moment when another window was foreground. | Call `focus` on `target_window` once, then use the `screenshot_id` returned by `focus`. |
| `stale element, call ui_tree again` | The UIA element moved (>2 px), disappeared, or uses dynamic Win32/MSAA runtime ids (common on classic Win32 menu bars). | Refresh `ui_tree` once if the UI changed. If it refuses again on a visible static control, fall back to `click` with coordinates from the latest foreground image. |
| `click_element: something else is at the element's centre` | Control is covered, scrolled under, or UIA hit-testing could not confirm it. | Fall back to `click` using coordinates from the latest foreground `screenshot_id` (or `screenshot` if needed). |
| `launch_app: Notepad opened with existing content` | Windows 11 Notepad restored a previous session or file. | Do **not** inspect or act on that window. Ask the user to close it and set Notepad's startup setting to "Start a new session". |
| `read_clipboard: no ctrl+c or ctrl+x by the agent in this run` / `clipboard changed` | Clipboard was not populated by this run's own `ctrl+c`/`ctrl+x` from `target_window`, or changed afterwards. | Select and copy in `target_window` via `key` (`ctrl+c` or `ctrl+x`), confirm the note says copy recorded, then call `read_clipboard`. |
| `focus check failed` | Another window took the foreground before or mid-action (e.g., popup or user click). | Call `list_windows` to inspect what took focus. Pause and ask the user before retrying. |
| Window off primary monitor / point check failed | Target window is on a secondary monitor or covered at the click point. | Ask the user to move the window onto the primary monitor or uncover it before continuing. |

## Reset vs reconnect quick reference

- **No reconnect needed:** user clears `~/.desktop-hands/STOPPED` (normal hotkey or takeover stop), or user removes an accidental `allow` entry from `.claude/settings.local.json`.
- **Reconnect (`/mcp`) required:** 40-step limit latched, server code changed, or `STOPPED` persists after the file is deleted (meaning a kill-switch thread died).
