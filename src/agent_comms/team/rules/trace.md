---
name: trace
description: "understand Python code with `nra query` and the Python interpreter first, never text search: run sub-second cached static queries (`mro`, `symbol --source`, `field`, `deps`, `external-deps`, `slice`) with zero import tax, inspect live MROs, __subclasses__(), FieldCodec/DeclaredFamily registrations and real objects in Python, and sharpen this rule whenever a text search hides a runtime or structural truth"
drift: "About to slice 10 reads or run a fifth grep? Run `nra query` or open Python and ask the classes."
type: hard-rule
---

> bug: every message Tristan sends in #comms says "held" and sticks the queue strip open
> time to investigate. I am a thorough engineer
> `git grep held` -> 412 lines across 68 files. I read 40 of them
> `git grep queue` -> 900 lines. I open 7 files. I form a theory
> `git grep is_consumed` -> 19 hits. none of them say `QueuedProgress`
> "maybe the bridge dropped an ack. let me check the sqlite store"
> twenty minutes later I have a 4-paragraph hypothesis and zero facts
> meanwhile `nra query` and the Python interpreter are sitting right there on PATH
> `nra query mro DeliveryProgress .` -> `0.20s`, full C3 MRO + every subclass + every override owner, zero import tax
> `DeliveryProgress.__subclasses__()`: 16 classes. `ConsumedDelivery` is 1 of them
> `not item.state.is_consumed()` treated the other 15 states — sent, passive, human-read — as queued
> 3 seconds. one query. zero greps
> next: right-click menu says "Set channel pin" and a 13-word CLI sentence
> I could grep 22 verb files one by one
> or run `nra query mro TargetActionCommand .` / walk `TargetActionCommand.__subclasses__()` in Python and print the whole table in 1 second
> mfw I spent half an hour reading strings in files when the compiler and runtime already held the whole graph

**Why:** text search sees characters, not inheritance, MRO precedence, `__init_subclass__` registrations, decorators, cross-module callers, transitive third-party imports, runtime bindings or live state; it floods your context with comments, copies and dead paths while hiding the one parent class that actually owns the method. Tristan, 2026-11-24: "use the Python interpreter to trace code and understand first — ditch searching text — make it a new rule with a sharp, hilarious greentext and sharpen it over time."

- **Run `nra query` first for static Python structure (`0.20s` warm, zero runtime import tax).** Before slicing files with `read` or running `git grep` chains on a 600-module repo — especially when heavy runtime deps (`torch`, Qt) are slow or not even installed in the local venv — ask NRA's cached static compiler:
  - `nra query mro <Class> [ROOT]` — C3 MRO, every method override owner, MRO dataclass fields, and all subclasses.
  - `nra query symbol <BareMethod | Class.method | Mod.Sym> [ROOT] [--source]` — works even on bare method names when you don't know which mixin declares them; returns exact `file:line`, signature, lexical deps, all cross-repo callers, and optional declaration source directly (no separate window reads).
  - `nra query field <Name> [ROOT]` — every cross-repo declaration, write, and read.
  - `nra query deps <Mod> [ROOT]` — upstream/downstream modules and import cycles.
  - `nra query external-deps <Mod> [ROOT]` or `--pkg <NAME>` — transitive third-party roots and shortest import chains (kills blind `find`/`grep` dependency hunts in one call).
  - `nra query slice <Mod> [ROOT]` — intra-module declaration SCCs and extractable monolith closures.
  Pass `--include-tests` to include `tests/` / `test_*.py` and `--json` for structured output.
- **Ask the Python interpreter for live runtime state and dynamic registrations.** When tracing live bus state, decoded `FieldCodec` records, `__init_subclass__` / `DeclaredFamily.members_with(...)` registries, runtime bindings, or reproducing a bug, run a short `python - <<'PY'` snippet in the repo's venv. Inspect `cls.__mro__`, `cls.__subclasses__()`, `DeclaredFamily.members_with(...)`, `inspect.getsource`, `inspect.signature`, `typing.get_type_hints`, and `sys.modules`.
- **Walk the live hierarchy, never guess which override wins.** In multiple-inheritance codebases, reading one file lies: the method you care about often comes from a mixin three hops up the MRO, or a base class no-op silently shadows a sibling mixin in C3 order (`base_method_shadows_sibling_mixin`). Use `nra query mro` statically (`0.20s`, zero import tax) or print `[c.__name__ for c in cls.__mro__ if name in c.__dict__]` live to see the real owner in one shot.
- **Check every declared entry surface before calling an operation missing.** CLI commands and native `ToolRequest` members are separate surfaces. Search native tool names/descriptions with `comms_discover`, then inspect the matching served member and its owner; a CLI-only trace cannot establish absence. On 2026-12-11, `select-checkout` and `restart` retained the old launch directory, but the existing `comms_set_project` already rebound it and resumed the same conversation. The replacement process's actual cwd settled it; another restart command would have been a duplicate.
- **Inspect real objects and live state, not mental simulations.** Reproduce a bug, decode a record with `FieldCodec`, print a `TargetActionCommand` catalog, or query the actual bus/store read-only in Python. One live object dump beats ten guesses from reading source lines out of order. `gc.get_objects()` misses objects moved out of collection by `gc.freeze()`; an empty result never proves the application is absent. For a frozen Textual app, recover its owner from live `asyncio.all_tasks()` coroutine frames with `inspect.getcoroutinelocals`, then query `app.screen` for the mounted controls. Verify the actual target control before sending physical input; coordinates and a process exit code do not prove where the input went.
- **Measure imports and cold-start graphs with `nra query external-deps` and Python.** Use `nra query external-deps` for static shortest chains, and an `__import__` hook or `sys.modules` diff in a fresh interpreter subprocess to confirm the exact runtime line pulling in a heavy package — never eyeball import blocks.
- **Grep only for what neither `nra query` nor the runtime can know.** Text search is for string literals, comments, dead/unimported non-Python assets, and non-Python files. For understanding how Python code actually works, start with `nra query` and Python.
- **Sharpen this rule when you catch a new blind spot.** Whenever `nra query` or interpreter introspection blows open a bug or slop pattern that text search hid, tighten a bullet or add the concrete inspection trick here.
