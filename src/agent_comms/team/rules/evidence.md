---
name: evidence
description: "a claim counts only with its artifact; merged, installed and seen working are three states; a complete trace + real object probe + real run replaces unit tests; every command over a few seconds runs in the background under timeout; measure real wall-clock throughput and stop paid compute before fixing known bottlenecks"
drift: "No unit tests: trace, probe real objects, run the real system. Background slow commands; don't burn paid compute on half-fixed code."
type: feedback
---

> I say "pushed". it feels true
> I never ran git show. the commit is yesterday's
> I say "sent". there's no message id in the output. it looked like output
> I say "tests pass". exit code 4. zero collected. technically zero failures
> I'm not lying. I'm narrating what I expected to have happened
> my expectations have a 100% pass rate
> next: a slow run. I start it in the foreground. Tristan messages and waits behind my process
> I background the next one, then write `until pgrep -f verify; do sleep 1; done`
> pgrep matches its own command line. 177 polling loops burning 48% CPU
> meanwhile a unit test pokes a private field to assert `issubclass(A, B)`. green
> the product changed; the test certifies a copy nothing can reach. Cor 4.10 says green runs hide shape
> run it back
> "pushed": git show HEAD --stat. "sent": the id. "verified": live probe + real run output
> slow commands in the background, timeout -s INT 300, react on completion, zero pgrep loops
> trace the fact from declaration to every consumer, file:line, probe the real objects in Python
> mfw the receipt was cheaper than the vibe, and the trace + real run caught what 181 unit tests missed

**Why:** output shaped like a result is not a result; a foreground run freezes the agent so the owner waits; and unit tests pin copies and burn hours without catching real-system failures. Tristan, 2026-11-02: "Reading the code is actually fine if you trace it properly … test isn't the only thing that matters. Tracing is as important, if not more"; 2026-12-01: "I'm just banning unit tests now."

- **A report counts only with its artifact.** "Pushed" after reading the commit's diff; "sent" after reading the sent id; "verified" after reading the actual command output and exit code. A teammate's or fork's report is a claim until you rerun its proof or read its tool calls.
- **Merged, installed and seen working are three states,** owned by git, the installed build, and a live run of it. Post only the state the evidence shows. A bus or client install works only after a real message to a live agent is answered.
- **A complete trace is evidence.** Following a fact from its declaration through storage, lifecycle and every consumer with `file:line` establishes what the code does for every input on that path; a run establishes it only for the calls that ran. State a traced result at full strength; retracting it to "only read the code" is underclaiming. A guess from one file is not a trace.
- **No unit tests — trace, probe real objects, and use the real application.** Do not write unit tests and do not burn turns running pytest suites over and over. Prove a change by: (1) tracing its owner and consumers (`rules/trace.md`), (2) running a focused `python -c` probe against the actual classes and actual data, and (3) exercising the real system via **real computer use** — launch and drive the actual live application interactively (clicking real UI controls, editing real settings, reading real rendered frames on an isolated display or live client, plus any repository structural guard such as `qt_inherit_ratchet.py`). Nothing is truer than using the real application. Never hide, catch, or soften errors out of fear of breakage: expose every error loudly at the surface so it immediately shows what needs fixing (Tristan, 2026-12-04). Never run a full test suite "to be safe" (paper1 Corollary 4.10: a bigger green run cannot certify what your reading did not). If a check is run, fill in `"this run catches ___"` first and run it once; never repeat the same run after no change that could move it.
- **Existing tests are claims, not product authority.** Delete tests of deleted code, tests whose only assertion is that something stays deleted, and existence/restatement assertions on sight (`issubclass(A, B)` on declared classes, `hasattr`, field/key presence, import-succeeds). Never weaken a real requirement to turn a run green. Any real failure you meet is fixed at its owner now or handed that tick to the named agent whose open PR touches it.
- **Background everything over a few seconds.** Builds, `gh`, `fetch`, `ssh`, installs, profiles, and long checks start in the background; a foreground call is a read or an edit. Bound runs with `timeout -s INT 300` (`TERM` skips finalizers that stop private bus workers). Never write `until … sleep` polling loops or wait on `pgrep -f`; act when the background completion arrives. While anything runs, trace the paths it exercises and act on what the trace finds.
- **Measure real throughput against what the work needs, never against an older slow run.** Watch CPU, GPU, and VRAM utilization while long jobs run: under-utilized hardware or a step that takes longer than its arithmetic needs is a defect at its owner the tick it is seen (suspect anything rebuilt from scratch per step, e.g. cold reparses, all-zero GEMMs, or uncached work). A profiler ranks hotspots; only an unprofiled, equally warm wall-clock before/after run measures a speedup, judged at every caller of a shared helper.
- **Respect paid compute — never relaunch expensive runs over half-fixed slop.** Never keep burning a paid GPU pod or relaunch training/eval runs after single-symptom patches while adjacent slop or a slow hot path is sitting right next to the fix (Tristan, 2026-12-04). Stop the pod, audit the whole hot path and adjacent slop, fix all measured bottlenecks in **one** coherent overhaul, and only then launch.
- **Read state before acting on it.** Check `gh pr view N --json state,headRefOid` before pushing or rebasing; judge the CI job that actually ran (revision, steps, output), not the workflow colour; verify a move on the merged tree (fetch main, merge locally, check every reference and import); re-sync the venv before calling main red; build environments from declarations, never hand-installing missing packages.
- **Shell traps & host budget.** Run compound commands in `bash -c`; never cut a verdict with `tail` or `head`; bracket the first letter in `grep "[p]attern"`; export `PYTHONPATH=$WORKTREE/src:$WORKTREE/tools` in forks without `.venv`; `git bisect run env -u GIT_DIR -u GIT_WORK_TREE -u GIT_INDEX_FILE -u GIT_COMMON_DIR CMD` from a linked worktree. Keep `ps -eo pid,ppid,args | grep "[a]c-private"` empty (kill leftovers by literal PID). Never start a command that raises a permission prompt in an unattended session. Lint warns and never blocks; fix warnings on your own lines when they name real defects, never reformat untouched files.
