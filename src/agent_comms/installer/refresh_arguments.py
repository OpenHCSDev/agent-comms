"""Print the ``uv lock`` arguments that refresh a project's branch-tracking packages.

Run by path before anything is installed, so CI and lock-floating workflows can refresh every
sibling to its live ``main`` branch without first running a ``--locked`` sync that deadlocks
whenever ``pyproject.toml`` changes:

    uv lock --project stack \
      $(python -I src/agent_comms/installer/refresh_arguments.py stack/uv.lock)

Imports only the standard library so it works on a bare interpreter before bootstrap.
"""

from __future__ import annotations

import sys
import tomllib
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

MAIN_BRANCH = "main"


def _require_main_branch(name: str, branches: tuple[str, ...]) -> None:
    if branches not in ((), (MAIN_BRANCH,)):
        raise ValueError(f"{name} tracks {branches}, not {MAIN_BRANCH}")


def _tracked_from_lock(lock: Path) -> tuple[str, ...]:
    if not lock.is_file():
        return ()
    document = tomllib.loads(lock.read_text(encoding="utf-8"))
    names: list[str] = []
    for entry in document.get("package", ()):
        if not isinstance(entry, dict):
            continue
        name = entry.get("name")
        source = entry.get("source")
        if not isinstance(name, str) or not isinstance(source, dict):
            continue
        git_url = source.get("git")
        if not isinstance(git_url, str):
            continue
        branches = tuple(
            value for key, value in parse_qsl(urlsplit(git_url).query) if key == "branch"
        )
        _require_main_branch(name, branches)
        if branches:
            names.append(name)
    return tuple(names)


def _tracked_from_pyproject(pyproject: Path) -> tuple[str, ...]:
    if not pyproject.is_file():
        return ()
    document = tomllib.loads(pyproject.read_text(encoding="utf-8"))
    sources = document.get("tool", {}).get("uv", {}).get("sources", {})
    if not isinstance(sources, dict):
        return ()
    names: list[str] = []
    for name, spec in sources.items():
        if not isinstance(name, str):
            continue
        entries = spec if isinstance(spec, list) else [spec]
        for item in entries:
            if not isinstance(item, dict) or "git" not in item:
                continue
            branch = item.get("branch")
            if isinstance(branch, str):
                _require_main_branch(name, (branch,))
                names.append(name)
    return tuple(names)


def tracked_names(lock: Path) -> tuple[str, ...]:
    """Every package declared or locked as tracking ``main``, each named once."""
    combined = (
        *_tracked_from_lock(lock),
        *_tracked_from_pyproject(lock.with_name("pyproject.toml")),
    )
    return tuple(dict.fromkeys(combined))


def refresh_arguments(lock: Path) -> tuple[str, ...]:
    """``uv lock`` flags moving every branch-tracking package to its live ``main`` HEAD."""
    return tuple(
        argument
        for name in tracked_names(lock)
        for argument in ("--upgrade-package", name, "--refresh-package", name)
    )


if __name__ == "__main__":
    print(" ".join(refresh_arguments(Path(sys.argv[1]))))
