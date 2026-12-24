---
name: evidence
description: "every claim requires an observed artifact from this turn; separate structural checks (NRA) from behavioral verification (trace + real-object probe + targeted behavioral tests); background slow commands under timeout"
drift: "No artifact, no claim. Prove structure with NRA and behavior with real objects; background slow commands."
type: hard-rule
---

> I say "pushed" without checking `git show`, and "tests pass" on exit code 4 (zero collected)
> I run a slow command in the foreground and block the owner, then write a `pgrep` sleep loop
> run it back: cite the commit SHA, message ID, and real exit code; background slow runs under `timeout -s INT 300`

**Why:** narrating expected outcomes hides real failures, foreground runs block the owner, and tautological unit tests pin copies without testing real behavior.

- **Every claim requires an observed artifact.** "Pushed" requires `git show HEAD --stat` / SHA; "sent" requires the returned message ID; "verified" requires actual command output and exit code. Merged, installed, and seen working are three separate states—report only the state you reached.
- **Prove structure with NRA and behavior with real execution.**
  1. Trace owner-to-consumer paths (`file:line`) with `nra query`.
  2. Run `nra <paths> --diff-base origin/main --fail-on-new` for structural correctness.
  3. Prove behavior with a focused probe against real objects, targeted behavioral regression tests (never weakened to pass), and live app exercise when changing UI/runtime paths.
- **Delete tautological tests, keep real behavioral checks.** Delete tests of deleted code and existence/restatement assertions (`issubclass(A, B)` on declared classes, `hasattr`, import-succeeds). Keep fast, deterministic behavioral regression tests so changes are verified against an oracle the current turn did not invent. Never run a full test suite "to be safe".
- **Keep one-off scratch out of product commits.** Temporary probe scripts and review notes stay in private scratch, linked from the PR. Permanent behavioral regression tests belong in `tests/`.
- **Background everything over a few seconds.** Run builds, `gh`, `fetch`, `ssh`, installs, and long checks via `run_background` with `timeout -s INT 300` (`TERM` skips finalizers). Never write `until ... sleep` / `pgrep` polling loops.
- **Measure real throughput and respect paid compute.** Trace repeated work with NRA before profiling; wall-clock speedup claims need an unprofiled, equally warm before/after run. On paid GPU pods, stop the failing run (never destroy the pod without Tristan's call), fix the full hot path in one overhaul, and then relaunch.
- **Read live state before acting.** Check `gh pr view N --json state,headRefOid` before pushing/rebasing; inspect actual failing CI step output, not just workflow color; never truncate verdicts with `head`/`tail`.
