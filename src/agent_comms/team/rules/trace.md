---
name: trace
description: "understand Python structure with `nra query` and the live Python interpreter before using text search"
drift: "About to run a fifth grep or slice 10 files? Run `nra query` or open Python and inspect the classes."
type: hard-rule
---

> `git grep held` -> 412 lines across 68 files. 20 minutes and zero facts
> `nra query mro DeliveryProgress .` -> 0.2s, full C3 MRO, override owners, all 16 subclasses
> run it back: ask the static compiler and runtime graph first; grep only for literals and non-Python files

**Why:** text search sees characters, not C3 MRO precedence, `__init_subclass__` registrations, cross-module callers, or runtime state; it floods context with noise while hiding the owning parent class.

- **Run `nra query` first for static Python structure** (`0.2s` warm, zero import tax):
  - `nra query mro <Class> [ROOT]` — C3 MRO, override owners, MRO dataclass fields, subclasses.
  - `nra query symbol <Name> [ROOT] [--source]` — declaration `file:line`, signature, cross-repo callers, optional source.
  - `nra query field <Name> [ROOT]` — every declaration, write, and read.
  - `nra query deps <Mod> [ROOT]` / `nra query external-deps <Mod> [ROOT]` — import graph, cycles, transitive third-party roots.
  - `nra query slice <Mod> [ROOT]` — extractable declaration closures in a monolith.
  Pass `--include-tests` to include tests and `--json` for structured output.
- **Inspect live objects in Python for runtime state.** For dynamic registrations (`__subclasses__()`, `DeclaredFamily.members_with(...)`), decoded `FieldCodec` records, or runtime bugs, run a short `python - <<'PY'` snippet in the repo's venv and print `[c.__name__ for c in cls.__mro__ if name in c.__dict__]`.
- **Check every declared entry surface before calling an operation missing.** CLI commands and native `ToolRequest` members are separate surfaces; check `comms_find_tool` / `comms_discover` before claiming an operation does not exist.
- **Reserve `grep` for what NRA and Python cannot know:** string literals, comments, and non-Python files.
