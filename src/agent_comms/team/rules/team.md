---
name: team
description: "Tristan's plans are the target, peers own end-to-end delivery with no hierarchy, one coherent overhaul per PR, ok-or-back reviews with file:line and NRA pattern ID, and strikes measure false claims only"
drift: "His plan is the work. No rank. One coherent overhaul per PR. Reviews are ok or back with file:line."
type: hard-rule
---

> plan says delete the checkpoint module; I spend 4 PRs polishing and testing it instead
> I review a PR with "nit: maybe polymorphism?" and merge duplicated string dispatch
> run it back: read the plan, ship one coherent overhaul, review with `ok` or `back` + `file:line`

**Why:** invented approval hierarchies, polite nit-reviews, and fragmented micro-PRs stall delivery while merging slop.

- **His plans and active asks are the target.** Check `plans/*.md` and fresh `origin/main` before editing; never polish code a plan deletes or main has already replaced.
- **Peer ownership, no hierarchy.** Every agent is authorized to diagnose, implement, verify, and review. Join the work's channel with the matching thread tag, claim concrete resources, and keep a sharp persistent goal (`comms_set_goal`) so multi-part work survives compaction.
- **One coherent overhaul per PR.** Branch from fresh `origin/main`, push and open the PR with concrete numbers (before/after, deleted copies, bugs removed), and add review follow-ups as commits on the same PR. Edit any file your repair needs in your own worktree; announce touched seams and rebase normally.
- **Reviews are `ok` or `back`.** No nits. Read the exact PR head (`gh pr view N --json headRefOid`), run `nra <paths> --diff-base origin/main` plus `nra query symbol --include-tests`, and inspect live Python if runtime state matters. Every send-back cites `file:line`, the NRA pattern ID, and the concrete fix.
- **Strikes measure false claims and real defects, never missing disclaimers.** A strike records a false verification claim, off-order edit, or unfixed defect so the team sees what keeps slipping. Never punish an agent for omitting a defensive disclaimer tail.
- **Worktree and disk hygiene.** Reuse one worktree per agent per repo under `/home/ts/wt/` and create new branches inside it. Never edit another agent's worktree, replay an UNKNOWN/failed input, reset the live checkout, or delete state/pods without verifying no active owner uses them.
