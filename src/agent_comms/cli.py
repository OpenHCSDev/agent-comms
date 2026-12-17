"""OpenHCS agent communications.

Commands print their result as compact text, except watch, which streams messages as
JSON lines. With --json a command prints one line of JSON and an error is one JSON line
carrying a declared type and its text: programs that shell out pass it. Commands exit 0
on success or 1 on failure. The CLI is the adapter surface for the Pi extension and other
process-based clients; they do not own orchestration semantics.
"""

from __future__ import annotations

import argparse
import ast
import re
import sys
from collections.abc import Sequence
from functools import singledispatch
from importlib import import_module
from pathlib import Path

CLI_DESCRIPTION = __doc__


@singledispatch
def _base_name(node: ast.expr) -> str | None:
    return None


@_base_name.register
def _(node: ast.Name) -> str:
    return node.id


@_base_name.register
def _(node: ast.Attribute) -> str:
    return node.attr


@_base_name.register
def _(node: ast.Subscript) -> str | None:
    return _base_name(node.value)


def _snake_command_name(class_name: str) -> str:
    stem = class_name[:-10] if class_name.endswith("CliCommand") and len(class_name) > 10 else class_name
    return re.sub(r"(?<!^)(?=[A-Z])", "_", stem).lower()


def discover_cli_verbs() -> dict[str, str]:
    """Scan ``agent_comms/cli_verbs/*.py`` via AST for every concrete ``CliCommand`` verb
    and its help text, matching ``ModuleMembers.validate_module_name``."""
    package_root = Path(__file__).resolve().parent
    verbs_dir = package_root / "cli_verbs"
    support_dir = package_root / "cli_support"
    classes: dict[str, tuple[str, tuple[str, ...], str | None, bool, bool, str | None, bool]] = {}
    for is_verb_dir, directory in ((True, verbs_dir), (False, support_dir)):
        for path in sorted(directory.glob("*.py")):
            tree = ast.parse(path.read_text(), filename=str(path))
            for node in tree.body:
                if not isinstance(node, ast.ClassDef):
                    continue
                bases: list[str] = []
                is_abc = False
                for base in node.bases:
                    if (base_name := _base_name(base)) is not None:
                        bases.append(base_name)
                        if isinstance(base, ast.Name) and base_name == "ABC":
                            is_abc = True
                declared_name: str | None = None
                declared_none = False
                for kw in node.keywords:
                    if kw.arg == "declared_name":
                        if isinstance(kw.value, ast.Constant) and kw.value.value is None:
                            declared_none = True
                        elif isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str):
                            declared_name = kw.value.value
                        else:
                            declared_name = path.stem.replace("_", "-")
                string_attrs: dict[str, str] = {}
                for stmt in node.body:
                    if (
                        isinstance(stmt, ast.Assign)
                        and isinstance(stmt.value, ast.Constant)
                        and isinstance(stmt.value.value, str)
                    ):
                        for target in stmt.targets:
                            if isinstance(target, ast.Name):
                                string_attrs[target.id] = stmt.value.value
                    elif (
                        isinstance(stmt, ast.AnnAssign)
                        and isinstance(stmt.target, ast.Name)
                        and isinstance(stmt.value, ast.Constant)
                        and isinstance(stmt.value.value, str)
                    ):
                        string_attrs[stmt.target.id] = stmt.value.value
                help_text = string_attrs.get("help")
                declared_name = string_attrs.get("declared_name", declared_name)
                classes[node.name] = (
                    path.stem,
                    tuple(bases),
                    declared_name,
                    declared_none,
                    is_abc,
                    help_text,
                    is_verb_dir,
                )

    def resolve_help(class_name: str) -> str:
        seen: set[str] = set()
        queue = [class_name]
        while queue:
            current = queue.pop(0)
            if current in seen or current not in classes:
                continue
            seen.add(current)
            _, bases, _, _, _, text, _ = classes[current]
            if text is not None:
                return text
            queue.extend(bases)
        return ""

    verbs: dict[str, str] = {}
    for class_name, (stem, _, declared_name, declared_none, is_abc, _, is_verb_dir) in classes.items():
        if not is_verb_dir or not class_name.endswith("CliCommand") or class_name == "CliCommand":
            continue
        if declared_none or is_abc:
            continue
        name = declared_name if declared_name is not None else _snake_command_name(class_name)
        if name.replace("-", "_") != stem:
            continue
        verbs[name] = resolve_help(class_name)
    return dict(sorted(verbs.items()))


_TOP_LEVEL_OPTION_STEPS: dict[str, tuple[int, bool]] = {
    "-h": (1, True),
    "--help": (1, True),
    "--root": (2, False),
}


def is_top_level_help(arguments: Sequence[str]) -> bool:
    idx = 0
    saw_help = False
    while idx < len(arguments):
        token = arguments[idx]
        if (entry := _TOP_LEVEL_OPTION_STEPS.get(token)) is not None:
            step, marks_help = entry
            if idx + step > len(arguments):
                return False
            saw_help = saw_help or marks_help
            idx += step
        elif token.startswith("--root="):
            idx += 1
        else:
            return False
    return saw_help


def format_top_level_help() -> str:
    parser = argparse.ArgumentParser(prog="agent-comms", description=CLI_DESCRIPTION)
    parser.add_argument(
        "--root",
        help="Explicit Comms root directory (otherwise uses the published active route)",
    )
    parser.add_argument("--json", action="store_true",
                        help="Print the declared result as one line of JSON, for a program to decode")
    parser.add_argument("--text", action="store_true",
                        help="Print the result as compact text (the default at the command line)")
    subparsers = parser.add_subparsers(required=True)
    for name, help_text in discover_cli_verbs().items():
        subparsers.add_parser(name, help=help_text)
    return parser.format_help()


def main(argv: Sequence[str] | None = None) -> int:
    arguments = argv if isinstance(argv, Sequence) else sys.argv[1:]
    if is_top_level_help(arguments):
        sys.stdout.write(format_top_level_help())
        return 0
    return import_module("agent_comms.cli_support.cli_runtime").main(arguments)


if __name__ == "__main__":
    raise SystemExit(main())
