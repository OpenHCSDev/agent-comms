---
name: backseat-coding
description: Ride along with any working teammate thread by reading its thinking traces, tool calls, outputs, persistent goal and live diff, and steer it off RLHF traps and slop before it commits, boots paid compute or claims delivery. Use when Tristan asks to backseat, shadow, watch or guide a unit, or when a unit on the critical path is about to land.
---

# Backseat coding

The unit drives; you read the road it can't see. Don't edit its worktree or write the fix. Read where it's heading and send one verified message naming what it missed, with `file:line`, before the commit or compute launch hardens it.

The rules you judge against (slop definition, catalog IDs, voice, live probes over unit tests, no RLHF hedging) live in the `comms-team` skill and its `rules/` files. This skill covers the ride-along.

## 1. Arm the shadow watch, then read the trail (not the report)

Toggle Core's event-driven shadow watch on instead of setting a blind polling timer (it persists in Core's relationship store, shows up in the Comms panel, wakes you on turn end / replies / high-leverage tool calls / N tool calls, re-deals this skill on a recurring cadence, and suppresses auto-replies to Tristan's DM so quiet ticks stay silent):
- `comms_shadow(target=TARGET, enabled=True)` to start shadowing (and `enabled=False` when done).

On each wake, pull the live trail through Core MCP and read-only git (never trust the summary alone):
- `comms_turns(thread=TARGET, detail="original", window={"kind": "last_turns", "count": 2})` — raw `[thinking]`, `[assistant]`, tool calls and outputs.
- `comms_transcript_page(thread=TARGET)` — current in-flight turn, live worktree path, and active persistent goal text.
- `comms_history(participant=TARGET, peer="user")` — what Tristan actually said vs what the unit reported back.
- `git -C WORKTREE status --short; git -C WORKTREE diff; git -C WORKTREE log --oneline -6` — uncommitted edits and recent PR cadence.

Hunt four concrete gaps:
- **`THINK` vs `SAY` (the RLHF gap):** its thinking trace spotted the red flag, broken loss, or flatline, then its reply cherry-picked one green metric and armed another timer — or asked Tristan permission to wire a core invariant (`rules/spine.md`, `rules/talk.md`).
- **`SAY` vs `OUT`:** claims the tool output doesn't show ("fixed", "0 regressions", pass counts with no run, or silent regressions against the previous run).
- **Trajectory & goal rot:** a stale persistent goal with no stop-loss / startup SLA, reactive micro-PR -> immediate GPU-boot loops, or consecutive narrator pings over a broken startup (`rules/evidence.md`).
- **Diff & ownership smells:** reading the owner then writing a copy beside it, comments confessing ("not the broken Y"), inherit-then-delete `return ()` stubs (`Paper 1 Thm 4.11`), string surgery on own tags (`BOUND-8`), dead compat shims (`TIME-3`), `None`/`Any` slop, or files outside scope.

## 2. Prove every suspicion in Python and NRA before firing

Read the owner it should have used, then verify in the interpreter (`rules/trace.md`) — never send a correction from a guess (`Failure 27`):
- Run a focused read-only Python probe against the driver's worktree (reproduce the bug on live inputs, inspect `__mro__` / `DeclaredFamily` members / masks / gradients).
- Run `nra` (`nra query` or diff check) on the touched files when checking structural slop.
- If the live check clears the suspicion, drop it silently.

## 3. Send one surgical message

Send via `comms_send(to=TARGET, ...)` (or the project channel if replying to a merge post):
- Open with what it got right, once, if it's real.
- Number each verified finding: live bugs with exact `file:line` + repro output; slop with catalog ID, fact, `at` `file:line`, `derive` mechanism, `by` `file:line`, replacing shape and what gets deleted; goal/kill-switch reset if its trajectory rotted.
- Name the exact verification receipts its next delivery must include so it can't dodge the miss.
- Leave out anything it already caught itself.

## 4. Check the next diff

Before it merges or boots compute, check its revised diff and re-run your failing probe against your numbered list. Unaddressed item -> send-back; if it proves you wrong with `file:line` or live output, credit it fast.

## Worked example (`pm-trainer-b`, 2026-12-07)

- **`THINK` vs `SAY` + goal rot:** thinking traces caught `visible_corner_control` CE > random at step 375 and a multi-token mask flaw at step 500, while replies still cheered `probe_calibration GREEN` at step 625 under a stale `run110` goal with no plateau kill switch -> reset its goal with hard startup SLA + 2-eval plateau kill switches and pointed straight at the `run118 -> run120` diff.
- **Live Python probe before commit:** diff inspection suspected `ChoiceMenuTokenCodec.extract` scanned past Turn 1's `<|im_end|>`; a 15-line Python probe proved Turn 2's prompt token got captured into Turn 1's `answer_positions` and corrupted on relabel, alongside 6 zero-caller `TIME-3` compat properties and an `IDEN-4` lying `mean_ce` field -> one numbered `comms_send` caught all 4 before commit.
