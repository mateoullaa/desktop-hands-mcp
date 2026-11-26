# memory.md — lessons log

Written by the review loop (and the user's corrections), never filled in by hand. Read at the start of
every session. Technical lessons only — never screen content or window titles.

Format:

```
## [date] — <short title>
- What failed:
- Root cause:
- Fix:
- How to avoid it next time:
```

## 2026-11-21 — Falsy defaults hide wrong types in fail-closed parsing
- What failed: the settings checker passed a JSON top level of `[]` and `{"permissions": []}` as
  clean (no allow entries) instead of failing closed.
- Root cause: `x if isinstance(...) else None` → `None → {}`, and then `data.get(k) or {}`, both
  turn a falsy value of the wrong type into a valid empty default.
- Fix: check the type first (`isinstance(data, dict)`, raise otherwise); only `None` defaults to
  `{}`.
- How to avoid it next time: in any fail-closed parser, never use `or <default>` on untrusted
  data. Type-check, then default only on an explicit `None`/missing key. Test with empty values
  of the wrong type (`[]`, `""`, `0`), not only with garbage.

## 2026-11-22 — Coordinates outlive the window arrangement they were read from
- What failed: the task 9 review found that a click could use a screenshot taken while another
  window was in front; rule 6 then raised the target, so the pixel hit something never seen.
- Root cause: screenshot ids were invalidated only by actions, not by the focus change that
  rule 6 itself makes.
- Fix: each Shot records the foreground at capture; coordinate tools refuse when it isn't
  `target_window` (a change during the capture matches no window).
- How to avoid it next time: when a guard can change the state an argument was derived from
  (focus, z-order, scroll), tie the argument to that state and check it, not only its age.

## 2026-11-22 — Validate that input can be encoded, not only its characters
- What failed: a lone surrogate (valid in JSON) passed `type` validation, then crashed
  mid-type and crashed the action log write.
- Root cause: the checks looked at code points (control chars) but never tried the encodings the
  code later uses (UTF-16 for SendInput, UTF-8 for the log).
- Fix: `text.encode("utf-16-le")` in validation; the log serializes with `backslashreplace`
  before writing anything and catches every exception.
- How to avoid it next time: validate untrusted strings by encoding them the way they'll be
  used, and test with `chr(0xD800)`.

## 2026-11-22 — Measure a new safety check on real data before trusting it
- What failed: the task 10 review's "element at its own centre" check, implemented as a strict
  runtime-id match, accepted only 3 of 10 visible buttons on a real window (read-only probe).
- Root cause: UIA hit-testing often stops at a container, and some apps expose one control
  under two runtime ids. Fakes modelled the ideal provider.
- Fix: also accept the same element via another provider (type + rect) and any recorded
  ancestor; anything else still refuses, with a screenshot `click` as the fallback.
- How to avoid it next time: for any check that depends on how a real app behaves, run a
  read-only count on a real window before committing, and model the quirks in the fakes.

## 2026-11-22 — A "new" app window can open with old content
- What failed: in the first live run, `launch_app` notepad returned a window showing a file
  restored from a previous session, and the post-action image captured its text (a secret).
  The next planned steps (`type`, `ctrl+a`, `ctrl+c`) would have edited and copied it.
- Root cause: Windows 11 Notepad restores the previous session's tabs on start. The spec and
  the fakes assumed a launched app opens empty.
- Fix: run stopped; both copies of the image deleted with the user's OK; Notepad set to start a new
  session. Code (approved): `launch_app` notepad refuses unless UIA shows one empty document in
  two consecutive checks, before the id is recorded and before any image.
- How to avoid it next time: never assume an app's starting state. Check it (empty document,
  known page) before capturing or acting, and model restore-on-start in the fakes.

## 2026-11-26 — The human's keystrokes are part of the input path
- What failed: in the first live run on the desktop PC, `read_clipboard` returned a stray
  leading CRLF before the typed text.
- Root cause: every action left the target in front, but the approval prompt lives in Claude
  Code. Approving took Alt+Tab + Enter, and an Enter reached Notepad. The design treated the
  person approving as outside the input path.
- Fix: the server hands focus back to the window that was in front when the call started (spec
  "Focus return"), after the post-action image; never after STOPPED.
- How to avoid it next time: when a safety flow needs the human to press keys (approvals, kill
  hotkey), check which window has the keyboard at that moment. Verify typed text by reading it
  back exactly (clipboard), not by the status bar or a glance.

## 2026-11-26 — A registered hotkey can still be swallowed by another app
- What failed: Ctrl+Alt+Shift+K latched nothing on the desktop PC, although `RegisterHotKey`
  had succeeded (the server started).
- Root cause: Handy (dictation) listens system-wide for Left Ctrl + Left Alt, the first two
  keys of the kill combo, and takes the keypress before Windows dispatches the hotkey.
  Successful registration doesn't prove delivery.
- Fix: confirmed by quitting Handy (the hotkey then latched at once).
- How to avoid it next time: test the kill hotkey live at the start of every session and on
  every machine, before the first action call, and after installing any app with global
  shortcuts.

## 2026-11-26 — An app can show the clipboard on screen
- What failed: in the demo, `ctrl+l` in Edge opened the address-bar dropdown, which suggests
  the clipboard's text; the post-action image captured a personal note the user had copied.
- Root cause: the NO-CAPTURE rules look at windows, not at what an app chooses to display.
  The clipboard is screen content once an app shows it.
- Fix: none in code yet; the image was reported to the user.
- How to avoid it next time: before a live run, nothing sensitive in the clipboard. When an
  action opens a dropdown or suggestion list, expect it to show history or clipboard data.

## 2026-11-26 — One latch, one place
- What failed: resetting STOPPED took two steps (delete the file, then `/mcp` reconnect), five
  times in one session.
- Root cause: the latch lived in three places (the file, `StopFlag` memory, and the switches'
  `fired`/`tripped` flags), and only one of them was the user's to clear.
- Fix: the file is the source of truth; memory only backs a failed write; `interrupted()`
  reads the flag; a hook keeps Claude's tools off the file.
- How to avoid it next time: give a safety latch a single owner and a single reset path, and
  write the record before raising the in-memory signal that other threads read.

## 2026-11-22 — Tooling: write Python files with the Write/Edit tools, not shell heredocs
- What failed: a `"\\0"` inside a bash heredoc reached the file as a real NUL byte; a long
  heredoc lost its terminator; `Path.write_text` turned LF files into CRLF on Windows.
- Root cause: shell and tool-layer escaping, and Windows newline translation.
- Fix: patch scripts go through the Write tool; byte-level edits use `read_bytes`/`write_bytes`.
- How to avoid it next time: never generate source code through a heredoc; check
  `python -c "compile(open(f).read(), f, 'exec')"` after any scripted edit.
