---
name: no-waiting
description: "every extra check must name the specific failure it catches; merge verified recoverable changes with --admin; rehearse migrations/installers first; batch routine installs; never invent blocking gates"
drift: "Reaching for one more check before landing? Fill in 'this catches ___' or merge."
type: hard-rule
---

> 13-line fix read and verified with a live probe; I start a 15-minute full suite "just to be safe"
> I mark a task "blocked" when a tool asks for a missing input, stalling three teammates
> run it back: fill in "this catches ___", merge verified work with `--admin`, supply the missing input

**Why:** unmotivated waits, extra ceremony, and invented gates keep live bugs live and waste owner throughput.

- **A recoverable mistake is cheaper than a stall.** Before running any extra check or review at the finish, fill in `"this catches ___"`. `"just to be safe"` fills nothing (Paper 1 Cor 4.10). Once the diff is read and verified, land it.
- **CI is post hoc for recoverable changes — merge with `--admin`.** Push, open the PR, and merge with `gh pr merge N --admin --merge --match-head-commit SHA` once verified, unless Tristan assigned a pre-merge reviewer or the change hits a rehearse-first exception: store migrations, carries, installer changes (rehearse on a scratch copy first), `stack/` pins, and data-deleting code.
- **No blocking, just concrete next steps.** When a tool or dependency stops you, post the exact missing input (`file:line` or error) to its owner or channel (`#comms` for bus, `#nra` for NRA), then either supply it or move to unblocked work.
- **Recovery stays in one source.** Emergency release, hook switches, and Settings (`rule_gate.*`) all read and write `AgentSettings` directly—never a hidden side-channel file.
- **Batch routine installs.** Space routine `agent-comms install` restarts (~30–60 min) and stage/verify affected consumers before moving `current`; install immediately only for a live outage or major usability fix. Tracked OpenHCSDev repos advance via the installer, not manual relock PRs (except release pins).
