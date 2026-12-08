"""Git source, graph, and history revision fingerprints."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Self

from agent_comms.projects.checkouts import Checkout
from agent_comms.projects.repo import Repo
from agent_comms.storage.file_observation import FileObservation, FileRevision


@dataclass(frozen=True)
class GitSourceRevision:
    """One captured set of filesystem sources that must remain a single Git cut."""

    sources: tuple[tuple[Path, FileObservation], ...]

    @staticmethod
    def _tree_paths(root: Path) -> tuple[Path, ...]:
        if not root.is_dir():
            return (root,)
        paths: list[Path] = [root]
        for directory, names, files in os.walk(root):
            parent = Path(directory)
            paths.extend(parent / name for name in names)
            paths.extend(parent / name for name in files)
        return tuple(paths)

    @classmethod
    def source_paths(cls, checkout: Checkout) -> tuple[Path, ...]:
        raise NotImplementedError

    @classmethod
    def capture(cls, checkout: Checkout) -> Self:
        return cls(tuple(
            (path, FileRevision.capture(path))
            for path in cls.source_paths(checkout)
        ))

    def current(self) -> bool:
        return all(FileRevision.capture(path) == observed
                   for path, observed in self.sources)


@dataclass(frozen=True)
class GitGraphRevision(GitSourceRevision):
    """The replacement and boundary sources a lazy graph command still reads."""

    @classmethod
    def source_paths(cls, checkout: Checkout) -> tuple[Path, ...]:
        common = checkout.common_dir
        return tuple(dict.fromkeys((
            *cls._tree_paths(common / "refs" / "replace"),
            common / "packed-refs",
            common / "shallow",
            common / "info" / "grafts",
            Path(Repo.git(
                checkout.path,
                "rev-parse",
                "--path-format=absolute",
                "--git-path",
                "config.worktree",
            ).strip()),
            *Repo.configuration_files(checkout.path),
        )))


@dataclass(frozen=True)
class GitHistoryRevision(GitSourceRevision):
    """The filesystem sources of one Git refs, worktree-head and walk-policy cut."""

    graph: GitGraphRevision
    ref_sources: tuple[tuple[Path, FileObservation], ...]
    head_sources: tuple[tuple[Path, FileObservation], ...]

    @classmethod
    def ref_paths(cls, checkout: Checkout) -> tuple[Path, ...]:
        common = checkout.common_dir
        return tuple(dict.fromkeys((
            *cls._tree_paths(common / "refs"),
            common / "packed-refs",
        )))

    @staticmethod
    def _worktree_head_paths(worktrees: Path) -> tuple[Path, ...]:
        """Watch only the files ``git worktree list`` reads, never submodule trees or logs."""
        if not worktrees.is_dir():
            return (worktrees,)
        paths: list[Path] = [worktrees]
        with os.scandir(worktrees) as entries:
            for entry in sorted(entries, key=lambda item: item.name):
                if entry.is_dir(follow_symlinks=False):
                    directory = Path(entry.path)
                    paths.extend((directory, directory / "HEAD", directory / "gitdir"))
        return tuple(paths)

    @classmethod
    def head_paths(cls, checkout: Checkout) -> tuple[Path, ...]:
        common = checkout.common_dir
        return tuple(dict.fromkeys((
            *cls._worktree_head_paths(common / "worktrees"),
            common / "HEAD",
        )))

    @classmethod
    def source_paths(cls, checkout: Checkout) -> tuple[Path, ...]:
        return tuple(dict.fromkeys((
            *cls.ref_paths(checkout),
            *cls.head_paths(checkout),
            *GitGraphRevision.source_paths(checkout),
        )))

    @classmethod
    def capture(cls, checkout: Checkout, previous: Self | None = None) -> Self:
        """Refresh refs, worktree heads and graph policy as separate source families.

        A linked worktree HEAD moves whenever an agent commits.  That does not change Git's
        configuration topology or replacement policy, so rediscovering that family with Git
        commands on every heartbeat rebuilt an unchanged source.  Reuse the exact graph cut
        while it remains current; refs and worktree heads still recapture completely.
        """
        graph = (
            previous.graph
            if previous is not None and previous.graph.current()
            else GitGraphRevision.capture(checkout)
        )
        ref_sources = tuple(
            (path, FileRevision.capture(path)) for path in cls.ref_paths(checkout)
        )
        head_sources = tuple(
            (path, FileRevision.capture(path)) for path in cls.head_paths(checkout)
        )
        observed = dict((*graph.sources, *ref_sources, *head_sources))
        return cls(
            tuple((path, observed[path]) for path in dict.fromkeys(observed)),
            graph,
            ref_sources,
            head_sources,
        )

    def same_refs(self, other: Self) -> bool:
        # Local branch upstreams are configuration-owned fields of GitReference.
        return self.ref_sources == other.ref_sources and self.graph == other.graph

    def same_heads(self, other: Self) -> bool:
        # An attached worktree's reported commit moves with its branch ref.
        return self.ref_sources == other.ref_sources and self.head_sources == other.head_sources

    def graph_revision(self, checkout: Checkout) -> GitGraphRevision:
        """Select the exact captured files a lazy graph command can still consult."""
        return self.graph
