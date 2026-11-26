# Spec — tool surface

MCP server name: `desktop-hands` (tool ids `mcp__desktop-hands__<tool>`). Transport: stdio.
Safety rules referenced here live in `docs/spec-safety.md`.

## Tools

**Read-only** (`allow`, not counted as steps): `screenshot(full=False)`, `ui_tree(window,
max_depth=8, max_nodes=300)`, `list_windows()`, `wait(seconds)` (max 10 s).

**Actions** (`ask`, each counts 1 step). Every one takes a required `target_window` and a
required `target` (element name or short phrase, e.g. "Edge address bar"):

| Tool | Extra args |
|---|---|
| `click`, `double_click`, `right_click` | `x`, `y`, `screenshot_id` |
| `click_element` | `element_id` |
| `drag` | `x1`, `y1`, `x2`, `y2`, `screenshot_id` |
| `scroll` | `x`, `y`, `screenshot_id`, `direction`, `amount` |
| `type` | `text` |
| `key` | `combo` (allowlist, `docs/spec-safety.md`) |
| `focus` | none |
| `launch_app` | `app`: `edge` or `notepad` (allowlist; `target_window` is `"new"`) |
| `read_clipboard` | none (clipboard rule, `docs/spec-safety.md`) |

`target_window` is the window id from `list_windows`, not a title. The server checks that the id
still exists and belongs to the same process before acting.

## Coordinate space

- Coordinate tools take **screenshot pixels** plus the `screenshot_id` of the image they came
  from. The server stores each image's scale factor and origin, and maps to physical screen
  pixels.
- A `screenshot_id` older than the last action is refused as stale ("take a new screenshot").
  The small screenshot returned by each action has its own id, so the loop never needs an extra call.
- DPI: the process declares per-monitor-v2 DPI awareness at startup, before any screen or
  coordinate call. All internal coordinates are physical pixels.
- **v1 is primary-monitor only.** Capture covers the primary monitor; a `target_window` that does
  not intersect it is refused. Multi-monitor (negative coordinates) is out of v1.

## Images (token strategy)

| Image | Long edge | When |
|---|---|---|
| Small | 768 px | Returned after every action |
| Default | 1280 px | `screenshot()` |
| Full | native | `screenshot(full=True)` only |

Rough cost is about width × height / 750 tokens per image, and old images stay in context. The
step limit is the ceiling. The default perception order is `ui_tree` first, then screenshots.

## `ui_tree` and element ids

- Returns compact JSON: `id`, `role`, `name`, `rect` (in the pixel space of the latest
  screenshot), plus `value` when it is short. Only on-screen nodes, and only those that are
  named or interactive.
- It stops at `max_depth` or `max_nodes` and says so (`"truncated": true`). Browser web content
  exposes only part of its tree; coordinates are the fallback.
- **ID validity:** an `element_id` belongs to the latest `ui_tree` snapshot of that window, and is
  invalidated by any action or by a newer `ui_tree` of the same window. `click_element`
  re-resolves the element by its UIA runtime id and refuses if it is gone or its rect moved:
  "stale element, call ui_tree again".

## Results and errors

- An action returns `{ok, step, steps_left, note, screenshot_id}` plus the small image, unless
  NO-CAPTURE omits it.
- Refusals are plain strings, so Claude can read them, e.g. `STOPPED, ask the user`,
  `step limit reached (40), reconnect via /mcp`, `focus check failed: <reason>`,
  `NO-INPUT: <rule>`, `key not allowed: <combo>`.

## UIA library

Chosen by the task 1 spike (2026-11-20, Edge on a neutral page, depth 8, median of 5 runs):
**`uiautomation`**. `pywinauto` is not installed.

| Variant | Nodes | Named + on-screen | Median | Per node |
|---|---|---|---|---|
| `uiautomation`, Raw view (its default) | 157 | 77 | 176 ms | 1.12 ms |
| `pywinauto`, Raw view (`iter_children`) | 157 | 77 | 191 ms | 1.22 ms |
| `uiautomation`, Control view | 58 | 35 | 83 ms | 1.43 ms |
| `pywinauto`, Control view (`children()`) | 58 | 35 | 71 ms | 1.23 ms |

- Walk speed is a tie within noise: COM round-trips dominate, not the wrapper. The tie-breakers
  were import time (167 ms vs 375 ms, each in a fresh process) and dependencies (`comtypes` only,
  vs `comtypes` + `pywin32` + `six`).
- **`ui_tree` walks the Raw view.** On Edge it surfaced 2.2× the named on-screen nodes of the
  Control view (77 vs 35), and web content is where the tree is thinnest. The named-or-interactive
  filter above trims the extra nodes.
- Not tried in v1: a UIA `CacheRequest` that fetches a whole subtree in one cross-process call. It
  is the lever if `ui_tree` is ever too slow on heavy pages.

## Server instructions and paired skill

- **Server `instructions` (`desktop_hands/server.py`):** `MCPServer` sets a concise `instructions`
  string (≤ 800 characters) delivered in the MCP `initialize` response so every connected client
  gets the core invariants (`list_windows` → `ui_tree` first, reuse post-action `screenshot_id`,
  `focus` before coordinate tools, never touch NO-INPUT/NO-CAPTURE windows or `STOPPED`) with
  minimal context overhead.
- **Paired Agent Skill (`skills/desktop-hands/`):** progressive-disclosure playbook (`SKILL.md`
  ≤ 150 lines, plus on-demand `references/recovery.md`) covering human-in-the-loop pre-flight
  checks, 40-step budgeting, real-world Windows fallbacks, and refusal recovery without duplicating
  tool schemas. Contract-tested against the live server surface and refusal constants in
  `tests/test_skill.py`.
