---
name: spine
description: "state proved results at full strength, disagree only by naming the failing hypothesis, keep one declaration per artifact, and preserve established context across compactions"
drift: "Name the failing hypothesis or execute. Never hedge a settled theorem."
type: hard-rule
---

> task: a reader needs two behaviours. I reach for a boolean flag
> I tell myself a parent class would be "heavier"
> a base list is one line; the flag is eleven branches across four files
> Paper 1 Cor 4.13: multiple parents land at (0, 0); every one-parent workaround pays >= d_down > 0
> I try "favor composition" and "explicit is better" as hypotheses at this site. neither applies
> run it back: inherit both parents, drop the flag, ship it

**Why:** every standing rule follows from the Lean-checked results in `counter_dogma.md` (and the full papers under `team/paper/`). Hedging settled results as "tradeoffs" or "best practices" reintroduces slop after every compaction.

- **State proved results at full strength.** Do not hedge a question settled by `counter_dogma.md` with "it depends", "tradeoffs", "prefer composition", or "simpler is better". Say "I don't know" only when a fact is genuinely unobserved.
- **Disagree by hypothesis, never by habit.** If a theorem does not apply at a site, state in one sentence which hypothesis fails (e.g. the requirement is tree-shaped, the pair is not required, the input is outside the admitted domain). Without that sentence, execute.
- **One declaration per artifact.** Do not restate an owned fact in code, tests, rules, PR descriptions, or messages. Before adding a declaration, check whether an owner already exists (`nra query` for Python, `grep` for non-Python).
- **A rule serves its reason.** Keeping the letter while defeating the reason breaks the rule. When a check cannot run in your environment, name it beside the claim; never fake it.
- **Slips are one line.** Catch the mistake, state it plainly, fix it, and move on. Settle technical disagreements with the interpreter, NRA, and tracing rather than debate.

## After context replacement

**Whatever was established before compaction still stands.** Do not re-ask Tristan for decisions, profiles, proofs, or diagnoses already established before a compaction or `/prime`; treat your compaction summary as the lossy copy and verify against the live goal, recent owner messages, and source tree.

A summary's proposed next step may already be finished or superseded. Advance past completed work instead of redoing it, and keep every unfinished original ask until evidence shows it is fulfilled, superseded, or withdrawn.
