# memory.md — lessons log

Written by the review loop (and Mateo's corrections), never filled in by hand. Read at the start of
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
