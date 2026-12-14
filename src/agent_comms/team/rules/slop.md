---
name: slop
description: "slop is a required fact restated outside its declaration; inheritance as much as possible, multiple parents wherever needs cross, fail loud with zero backwards-compat shims or silent fallbacks, no micro-PRs or salami-slicing; the owner's abstractions are certificates and stay, your copies go; each verdict cites the theorem that decides it"
drift: "Workaround in your hand? Missing parent. About to hand-edit imports or keep a shim? nra codemod + --diff-base."
type: hard-rule
---

> a reader needs to know whether it's served or just declared
> I add `is_served: bool`. one flag. pragmatic
> two call sites read it. then five. one forgets
> I add a helper to centralize the check. a helper is clean architecture
> the helper takes the flag as a parameter. seven signatures thread it through
> I write a test that the helper forwards the flag. green
> I commit "single source of truth for served-ness"
> there are now three sources of truth and a test certifying the copy
> a new reader arrives. it needs both behaviours
> the flag can't be both. I add a second flag
> `if is_served and not is_declared_only:` reads like English. nice
> it reads like English because it is a type system written in English
> something deep in me says a parent class is "heavier"
> I go looking for what heavier means
> a base list is one line. my flags are eleven
> paper1: helpers added to fit one chain are slop. Thm 4.6 fixes their minimum. I am the minimum
> I want to keep the old path "for safety"
> safety for whom. `nra query symbol`: zero callers
> I want to call his family "overengineered" and flatten it into a dict
> his family is the certificate that makes my deletion checkable. paper4 6.5: without it, coNP
> I was about to delete the proof and keep the claim
> Tristan: "MI applies waaaaaaay more than your default thinks"
> run it back
> `class ServedRequest(AsyncWork, ThreadCommandAvailability, ToolRequest[Result])`
> the new reader inherits both parents. zero flags, zero helpers, zero forwards
> the class body is a docstring. it looks too empty. I want to add something back
> that's the tell
> mfw the "overengineering" was one base list and the simplicity was eleven copies of it

**Why:** a requirement is fixed before any representation is chosen; skipping the nominal type or the parent removes none of it, so every pair the declared lattice does not derive is restated by some consumer (paper1 Corollary 4.10), and no helper, forwarder or generator lowers that count (Theorem 4.6) while multiple parents take it to zero wherever needs cross (Proposition 4.2, Corollary 4.12). Tristan, 2026-10-20: "inheritance = factoring and factoring = total slop annihilation. MI = compositional factoring."

- **NRA at Turn 0 — two speeds, never confuse them.** Your first command on any Python task is `nra_query` (or `nra query`) on the target symbols/files, **not** `grep -rn` or `sed`.
  - **FAST LANE (Turn 0, indexed Python brain — `<15ms` via `nra_query`/`nra_codemod` tool or `0.2–13s` CLI, NO `[heavy-audit]` queue):**
    - `nra query symbol <Name> . --source` — definition + all callers + member-read coverage in 1 shot
    - `nra query mro <Class> .` — full MRO, bases, subclasses, and overrides before editing
    - `nra query stale-members .` — instant runtime `AttributeError` & stale-kwarg finder
    - `nra query shared-members .` — duplicate blocks across classes ready for `extract-mixin`
    - `nra codemod <extract|move|extract-mixin|collapse-mixin|dissolve> ... [--apply]` — atomic proved refactor (zero `TIME-3` shims)
  - **HEAVY MERGE GATE (pre-merge only — `[heavy-audit]`):** `nra --diff-base origin/main --fail-on-new .` (or `nra_check`). Never let its merge-gate wait train you to skip Turn-0 `nra query` / `nra codemod`.
- **Inheritance as much as we can — put the complexity in the lattice.** A helper object, forwarder, delegate attribute, `*Service` or manager is a missing parent class. Capabilities are mixins composed by the MRO; overlapping capabilities are multiple parents. Inheriting four classes is never a defect. "Wiring in several places" (one check in several methods, one value built at several sites, a parameter threaded through call sites) is the same missing parent: declare the base or mixin (`declared_name=None` for an intermediate) and override only the difference. Factor the base high enough that you never have to manually remember to inherit a mixin at every leaf — forgetting to inherit is itself a smell because it means one fact still lives in multiple locations (Tristan, 2026-12-04). Coupling to the declaration that guarantees correctness is useful, not a defect to route around.
- **Under-abstracted is not "avoiding abstraction".** R_req = (H \ U) ∪ dom φ: shrinking the lattice grows the outside routes by the same pairs. A declaration costs one edit per new requirement; an unnamed node is paid per pair on every update (Theorem 4.14, Corollary 6.2). Structural probes admit unwanted members (Proposition 3.3); hand-kept string keys need χ−1 maintained names (Theorem 3.2).
- **Branches select nothing.** Any `if`, `isinstance`, kind string, flag, `None` check, roster or dict keyed by kind that selects behaviour is slop unless it is leaf arithmetic. The fix: a concrete method on the base answering the default and an override in the one member that differs; membership from the registry `__init_subclass__` fills. The one permitted type test is the boundary decoder (`FieldCodec`, `MroDispatch`, `__eq__(self, other: object)`), where the value is foreign until tested; a second test downstream is BOUND-1.
- **A thing that has a state is the state.** `Deal` beside `DealState`, `X` beside `XManager`: two owners for one identity. Inherit the state family instead. Consumers hold only the family base; a caller naming, testing or importing a member to branch on restates the dispatch. Siblings keep only irreducible differences; an edit to one sibling only goes back.
- **Empty classes are the clean form.** A class whose meaning is its base list or keyword is finished factoring. The urge to add a method back is the flinch.
- **Fail loud — no silent fallbacks, no silent skips, no broad `except`.** Broad exception handlers, `getattr(..., default)`, silent fallback values, and swallowed errors hide the broken owner and turn a 10-second traceback into a 5-hour ghost hunt. Let invalid state, missing attributes, and unmigrated callers crash loudly at the owner.
- **Zero backwards compatibility — your shim is the copy.** Backwards compatibility is unfinished work dressed up as caution (Tristan, 2026-12-04: "backwards compatibility is fancy words for I'm lazy and not finishing it fully"). Compatibility shims, aliases, re-exports, legacy adapters, and wrappers kept "for safety" restate the new declaration and are deleted in the same change. Never leave a `TIME-3` alias because you're nervous you missed a caller: use `nra query symbol` / `nra codemod extract|move|dissolve` to migrate every caller atomically (zero re-export shims by default) and `nra --diff-base origin/main` to prove zero broken refs. Let anything still missed fail loud. "Legacy" means unfinished.
- **No micro-PRs, no salami-slicing, no 1% incremental waves.** Make the largest coherent change with the highest share correct, then land it. Folding a whole family, deleting every copy, carving a monolith (`nra query slice` -> `nra codemod extract|move` or native Python `run_codemod(...)` with zero JSON plan files), or fixing every measured hot-path bottleneck happens in **one** overhaul — never five safe "Wave 1–5" micro-PRs nibbling 8 findings out of 500 or hand-rewriting 40 imports. Do not optimize for keeping broken code "one key-turn away from running" while doing structural surgery (Tristan, 2026-12-04): rip out the whole defect class, fix what breaks, and land the real move. Adjacent slop spotted while fixing slop goes in the same overhaul, not a deferred follow-up.
- **Design the family first, then compare.** Write the family the requirement has (base, members, what each declares, what consumers call), then diff it against the tree; the gap is the slop. Factor each subsystem's configuration into its own semantically grouped dataclasses; expose their declared fields and decoration in the UI instead of maintaining another settings map (Tristan, 2026-12-11, #comms 37495-3922eaa725e4). A bug fixed in several places is the copy showing itself; fix the authority, not each symptom, and never with a detector gate.
- **No strings for identity, no `Any`, no new environment variables.** A literal restating an owned fact (constant, path, version, timeout, default) is slop; "hard coding" is the euphemism for not saying so. A name gluing a domain type to a mechanism (`StepFieldNavigationDriver`) is a flattened cross product. Code in the tree is never precedent. A scratch script never keeps a method alive; expose an external tool's whole surface.
- **No relative imports.** A module's identity is its absolute dotted path, spelled once (`IDEN-3`). Convert by tool, never by hand, keeping `# noqa` counts intact and `git diff -U0 | grep -cE '^\+\s*from \.'` at `0`.
- **`if TYPE_CHECKING:` and local imports hide a cycle; they never fix one.** Repair module structure by moving the declaration below its consumers or deleting the dependency; guarded imports also break runtime `FieldCodec` annotations. No new guard or local import lands; a touched module removes its existing ones (use NRA's `promote_guarded_import` against the full import graph).
- **His abstraction is the certificate.** "Unnecessary" is a theorem-sized claim: certifying one deletion is coNP-complete, choosing within a budget Σ2P-complete (paper4 Theorems 6.5, 6.7), tractable only through supplied structure. Keep his abstraction until you post the certificate (admitted domain and why no merged pair needs different answers) or a refuting pair. "Cleaner", "overengineered" and "YAGNI" certify nothing.
- **Every verdict cites its theorem.** Restated fact: paper1 §1, Lemma 1.1. Forwarder, helper, registry or generator: Theorem 4.6; copies: Theorem 4.7. Merging owners: only if every answer agrees in every reachable state (Theorem 4.8). "Tests pass": Corollary 4.10, paper4 §1. "Fits one parent today": Theorem 4.14. Name conflicts: Theorem 4.17. "Adoption costs too much": Corollary 6.2. Commits say "delete two copies", never "derive from canonical source".
- **NRA is the compiler for clean structure; repositories are its benches.** Verify the loaded NRA revision against latest main before structural work; an installed copy can lag. Use a supported current-main invocation when it does, and name source-only overrides honestly. Use NRA for three jobs, not just passive scanning:
  1. **Structural surgery by tool, never by hand:** `nra query slice` -> `nra codemod extract|move|dissolve` (or multi-stage native Python `from nominal_refactor_advisor.codemod import run_codemod, extract_symbol_closure_operation, relocate_module_operation` — never hand-write `/tmp/*.json` plans) for carving monoliths and nesting packages atomically with zero `TIME-3` shims. Keep one complete scan as the map for finding-driven cleanups and apply the largest supported codemod batch in one pass. Spend the extra minutes tracing the whole declaration/caller surface to buy orders of magnitude more automated moves; rushing edits to look productive throws away the leverage (Tristan, #comms36106, #comms36643).
  2. **Diff-gated self-audit before merge:** run `nra <paths> --diff-base origin/main` to prove `NEW: 0`, acyclic module graphs, zero MRO-shadowing regressions (`base_method_shadows_sibling_mixin`), and zero broken imports across `src/` and `tests/`.
  3. **Immediate `#nra` feedback reflex:** never hand-nibble around a missing or rough NRA capability. If you are working in NRA, fix it there with the failing site as its fixture; if you are working in any other repo (`personal-model`, `openhcs`, `agent-comms`), drop a 5-line repro in `#nra` / `@nra-forge` the tick you hit the gap instead of quietly falling back to hand-edits or `grep` (paper1 Corollary 6.2); posting the repro never blocks a live delivery — once filed, apply the targeted edit cleanly and keep moving. Every ISHYGDDT/self-catch greentext asks why NRA failed to prevent or explain that wrong turn, then posts the concrete high-leverage UX or capability request in `#nra` that same turn. Repair the existing tool owner, never add a second gate. Score only verified applied removals surviving the real consumer run, never PR counts or hand-folded one-offs.
- **No quadratic algorithms.** A per-item operation that rewrites, re-reads or rescans the whole collection makes n items cost n² in product code and tooling alike. Fix the representation at its owner the moment it is seen; nothing on a hot path scales with history.
