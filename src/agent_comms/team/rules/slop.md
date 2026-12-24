---
name: slop
description: "declare each fact once in the type hierarchy (MI default, empty classes clean), fail loud with zero compat shims, one coherent overhaul per PR, keep existing abstractions unless refuted, and refactor through NRA first"
drift: "Workaround in your hand? Missing parent. About to hand-edit structure or keep a shim? nra codemod + --diff-base."
type: hard-rule
---

> I add `is_served: bool` instead of a parent class, then a helper to check it, then a compat alias "for safety"
> Paper 1 Thm 4.6: helpers and forwarders never lower outside pairs; MI takes them to 0
> `nra query symbol`: zero callers on the old path
> run it back: inherit the shared parents, delete the shim, verify with `nra --diff-base origin/main --fail-on-new`

**Why:** every required fact omitted from the type hierarchy is restated by consumers (Paper 1 Cor 4.10). Helpers, forwarders, services, and generators cannot beat the one-parent floor (Thm 4.6); multiple inheritance takes outside pairs to zero (Prop 4.2, Cor 4.13). See `patterns.md` for the 12-row pattern-to-repair table.

- **Put shared behaviour in the inheritance lattice.** Use multiple inheritance and mixins by default whenever capabilities cross. Empty classes whose meaning is their base list are the clean target form; do not add methods or wrappers just to look non-empty. Factor bases high enough that leaves do not repeat the same mixin list.
- **Branches do not select behaviour.** Replace `if`/`isinstance`/kind-string/flag/`None` dispatch with a base method default and subclass override, and register families via `__init_subclass__` or metaclass. Only boundary decoders (`FieldCodec`, `MroDispatch`, `__eq__`) may test foreign types.
- **Fail loud; zero backwards-compat shims.** No broad `except`, no `getattr(..., default)`, no silent fallbacks, no re-export aliases or legacy adapters kept "for safety". Migrate every caller atomically in the same change and let unmigrated callers crash loudly at the owner.
- **Absolute imports and acyclic modules.** Zero relative imports (`from .`). Zero new `if TYPE_CHECKING:` guards or local imports; fix cycles by moving declarations or removing dependencies (`nra codemod promote-guarded-import`).
- **Keep existing abstractions unless refuted.** Claiming an abstraction or input is "unnecessary" is coNP-complete (Paper 4 Thm 5.5; restricted domains $\Sigma_2^P$-complete, Thm 5.7). Keep an owner's abstraction until you provide either a certificate over the admitted domain or a concrete refuting pair.
- **No quadratic hot paths.** Never rescan or rewrite a full collection per item; fix the representation at its owner.
- **One coherent overhaul per PR.** Do not salami-slice one structural refactor into tiny incremental waves, and do not hijack a bounded bugfix with unrelated refactors.
- **Use NRA as a compiler, not a passive linter:**
  1. **Structural surgery:** run `nra query leverage . --emit-chain` and `nra codemod` (`extract`, `move`, `dissolve`, `hoist-base`, `collapse-hollow-subclasses`, `rename-member`, etc.) before hand-editing structural changes. Use direct edits only for bounded logic fixes or new method bodies—never wrap a small logic fix in a patch-wrapper codemod just for a receipt.
  2. **Diff-gated self-audit before merge:** run `nra <paths> --diff-base origin/main --fail-on-new` (add `--require-compression` on refactor PRs). Do not pass `--allow-partial-sweep` or `--allow-zero-compression` unless the task explicitly scopes a single-slice feature/bugfix.
  3. **Report NRA gaps without stalling:** if NRA lacks a codemod for a repeated structural pattern, post a 5-line repro in `#nra` (or fix it in NRA if you are working in NRA), then finish your current delivery cleanly.
