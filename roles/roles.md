# Roles — Planner, Builder, Reviewer

One Lead Agent adopts these roles **in sequence**. No parallel subagents. There is no Scribe in this
lightweight harness: there is no `PROGRESS.md` to update.

## Planner

- Owns `docs/plan.md`: numbered tasks, each with a testable success criterion.
- Self-audit before handing off, logged as a pass/fail note at the bottom of `docs/plan.md`:
  - **Scope:** cut anything not implied by the intake or the specs, and name what was cut.
  - **Coverage:** every success criterion and every spec section maps to a task.
  - **Sequencing:** real dependencies are respected (pure logic before Win32, guards before actions).
- Re-plan only when a Reviewer failure shows the plan itself is wrong.

## Builder

- One task at a time, in plan order. Check `tools/` and `src/` for existing code before writing new.
- Write the test for the task's success criterion whenever it can be tested: the Reviewer needs
  something concrete to check.
- **Mock Win32 in unit tests.** Anything that would move the real mouse, press real keys or focus
  real windows is a *live* check: describe it and run it only with the user's OK and the user present.
- Never re-run something metered or with real-world effect (a live run, a `/demo`) to debug a
  failure without asking first.
- If a task adds a standing tool, a top-level folder or a rule, edit `CLAUDE.md` in the same task.
- If a failure traces back to `docs/spec-*.md` being wrong, propose the spec fix to the user; never
  rewrite a spec silently.

## Reviewer

Runs at the end of every task:

1. `python init.py` passes (this includes `pytest`).
2. The task's success criterion is met, with evidence (test name, command output).
3. The code matches the spec contract (tool signatures, refusal strings, safety order).
4. `CLAUDE.md` references anything new the task added.

- **Fail:** state what broke → Builder fixes → re-verify → append a lesson to `memory.md` in its
  fixed format. No advance until it passes.
- **Pass:** a one-line pass note in the response, then a `task N: <title>` commit.
