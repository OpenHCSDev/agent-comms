"""Worktree HEAD decoding and cached checkout status."""

from __future__ import annotations

import os
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, ClassVar, Self

from python_introspect.nominal.field_codec import GitCommitText

from agent_comms.projects.checkouts import Checkout
from agent_comms.projects.git_errors import UnavailableCommitError
from agent_comms.projects.repo import Repo
from agent_comms.storage.native_changes import (
    ChangedSources,
    DirectorySource,
    FileSource,
    SourceChanges,
)


@dataclass(frozen=True)
class GitHead(ABC):
    """A worktree's own HEAD, decoded independently of the repository's shared refs."""

    checkout: Checkout
    reference: ClassVar[str] = "HEAD"

    @classmethod
    def listed(cls, record: str) -> GitHead:
        # Git's porcelain record opens with "worktree PATH" and "HEAD SHA", in that order;
        # the attribute lines after them declare the branch or the detached state.
        worktree, head, *attributes = record.split("\0")
        path = worktree.removeprefix("worktree ")
        sha = head.removeprefix(f"{cls.reference} ")
        symbolic = next((line.removeprefix("branch ") for line in attributes
                         if line.startswith("branch ")), "")
        checkout = Checkout(Path(path).resolve())
        commit = GitCommitText.from_text(sha)
        if not commit.strip("0"):
            return UnbornGitHead(checkout, symbolic)
        if symbolic:
            return AttachedGitHead(checkout, sha=commit, symbolic=symbolic)
        if "detached" not in attributes:
            raise ValueError(f"Git HEAD in {path} has neither a branch nor a detached declaration")
        return DetachedGitHead(checkout, commit)

    @property
    @abstractmethod
    def branch(self) -> str: ...

    @abstractmethod
    def revision(self) -> str: ...

    def required(self) -> tuple[str, ...]:
        return ()

    def checked_branch(self) -> tuple[str, ...]:
        return ()


@dataclass(frozen=True)
class SymbolicGitHead(GitHead):
    symbolic: str

    @property
    def branch(self) -> str:
        return self.symbolic.removeprefix("refs/heads/")


@dataclass(frozen=True)
class UnbornGitHead(SymbolicGitHead):
    def revision(self) -> str:
        raise UnavailableCommitError(self.checkout.path, (self.reference,))


@dataclass(frozen=True)
class CommittedGitHead(GitHead):
    sha: Annotated[str, GitCommitText]

    def revision(self) -> str:
        return self.sha

    def required(self) -> tuple[str, ...]:
        return (self.sha,)


@dataclass(frozen=True)
class AttachedGitHead(CommittedGitHead, SymbolicGitHead):
    def checked_branch(self) -> tuple[str, ...]:
        return (self.branch,)


@dataclass(frozen=True)
class DetachedGitHead(CommittedGitHead):
    @property
    def branch(self) -> str:
        return self.reference


@dataclass
class CheckoutStatus:
    """One exact worktree-status cut, retained until one of its native sources changes.

    Git owns path classification.  The filesystem owns edit clocks.  The native
    registration keeps that joined answer valid without rebuilding every pathname
    and restatting every dirty file on every heartbeat.
    """

    checkout: Checkout
    head: GitHead
    paths: tuple[Path, ...]
    modified: tuple[tuple[Path, float], ...]
    directories: tuple[Path, ...]
    git_sources: tuple[Path, ...]
    changes: ChangedSources

    @property
    def edits(self) -> tuple[float, ...]:
        newest = max((modified for _path, modified in self.modified), default=None)
        return () if newest is None else (newest,)

    @staticmethod
    def _excluded_directories(checkout: Checkout) -> frozenset[Path]:
        ignored = Repo.git_bytes(
            checkout.path,
            "--no-optional-locks",
            "ls-files",
            "--others",
            "--ignored",
            "--exclude-standard",
            "--directory",
            "-z",
        )
        gitlinks = Repo.git_bytes(checkout.path, "ls-files", "--stage", "-z")
        return frozenset((
            Path(os.fsdecode(name[:-1]))
            for name in ignored.split(b"\0")
            if name.endswith(b"/")
        )).union(
            Path(os.fsdecode(entry.split(b"\t", 1)[1]))
            for entry in gitlinks.split(b"\0")
            if entry.startswith(b"160000 ")
        )

    @classmethod
    def _directories(cls, checkout: Checkout) -> tuple[Path, ...]:
        excluded = cls._excluded_directories(checkout)
        directories: list[Path] = []
        for root, names, _files in os.walk(checkout.path):
            root_path = Path(root)
            relative = root_path.relative_to(checkout.path)
            names[:] = [
                name
                for name in names
                if name != ".git" and relative / name not in excluded
            ]
            directories.append(root_path)
        return tuple(directories)

    @staticmethod
    def _git_sources(checkout: Checkout) -> tuple[Path, ...]:
        common = checkout.common_dir
        paths = [
            checkout.path / ".git",
            Path(Repo.git(
                checkout.path, "rev-parse", "--path-format=absolute", "--git-path", "HEAD",
            ).strip()),
            Path(Repo.git(
                checkout.path, "rev-parse", "--path-format=absolute", "--git-path", "index",
            ).strip()),
            Path(Repo.git(
                checkout.path,
                "rev-parse",
                "--path-format=absolute",
                "--git-path",
                "config.worktree",
            ).strip()),
            common / "config",
            common / "info" / "exclude",
            *Repo.configuration_files(checkout.path),
        ]
        sparse = Path(
            Repo.git(
                checkout.path,
                "rev-parse",
                "--path-format=absolute",
                "--git-path",
                "info/sparse-checkout",
            ).strip()
        )
        paths.append(sparse)
        excludes = Repo._run(
            checkout.path, "config", "--path", "--get", "core.excludesfile",
        )
        if excludes.returncode not in (0, 1):
            Repo._output(checkout.path, excludes)
        configured = excludes.stdout.decode().strip()
        if configured:
            paths.append(Path(configured).expanduser().resolve())
        return tuple(dict.fromkeys(paths))

    @staticmethod
    def _status(
        checkout: Checkout, paths: tuple[Path, ...] = (),
    ) -> tuple[tuple[Path, ...], tuple[tuple[Path, float], ...]]:
        pathspec = (() if not paths else (
            "--", *(os.fspath(path.relative_to(checkout.path)) for path in paths),
        ))
        fields = iter(
            Repo.git_bytes(
                checkout.path,
                "--no-optional-locks",
                "status",
                "--porcelain=v1",
                "-z",
                "--untracked-files=all",
                "--ignore-submodules=all",
                *pathspec,
            ).split(b"\0")
        )
        names: list[str] = []
        for entry in fields:
            if entry:
                names.append(os.fsdecode(entry[3:]))
                if {b"R", b"C"} & {entry[:1], entry[1:2]}:
                    names.append(os.fsdecode(next(fields)))
        status_paths = tuple(sorted(
            dict.fromkeys(checkout.path / name for name in names), key=os.fspath,
        ))
        modified: list[tuple[Path, float]] = []
        descriptor = os.open(checkout.path, os.O_RDONLY | os.O_DIRECTORY)
        try:
            for path in status_paths:
                try:
                    timestamp = os.stat(
                        path.relative_to(checkout.path), dir_fd=descriptor,
                    ).st_mtime
                except (FileNotFoundError, NotADirectoryError):
                    continue
                modified.append((path, timestamp))
        finally:
            os.close(descriptor)
        return status_paths, tuple(modified)

    @classmethod
    def capture(cls, checkout: Checkout, head: GitHead) -> Self:
        checkout = checkout.resolved()
        for _attempt in range(ChangedSources.reconcile_attempts):
            directories = cls._directories(checkout)
            git_sources = cls._git_sources(checkout)
            changes = ChangedSources(
                *(DirectorySource(path) for path in directories),
                *(FileSource(path) for path in git_sources),
            )
            try:
                paths, modified = cls._status(checkout)
                if (
                    directories == cls._directories(checkout)
                    and git_sources == cls._git_sources(checkout)
                    and not changes.changed_paths()
                ):
                    return cls(
                        checkout, head, paths, modified, directories, git_sources, changes,
                    )
            except BaseException:
                changes.close()
                raise
            changes.close()
        raise OSError("Worktree sources did not stabilize while reading status")

    def following(self, head: GitHead) -> Self | None:
        """Advance an exact worktree-status cut from complete native path events.

        Git metadata, directory topology and lost events still reacquire the
        complete answer. Ordinary file events ask Git only for those paths and
        reuse this registration after proving no event raced the projection.
        """
        if self.head != head:
            return None
        events: set[Path] = set()
        for _attempt in range(ChangedSources.reconcile_attempts):
            changed = self.changes.changes()
            if not changed.declared:
                return self if not events else self._following_paths(tuple(events))
            following = self.incremental_paths(changed)
            if following is None:
                return None
            events.update(following)
            projected = self._following_paths(tuple(events))
            raced = self.changes.changes()
            if not raced.declared:
                return projected
            following = self.incremental_paths(raced)
            if following is None:
                return None
            events.update(following)
        return None

    def incremental_paths(self, changed: SourceChanges) -> frozenset[Path] | None:
        """Exact ordinary-file events whose Git classification is path-local."""
        if (
            not changed.complete
            or not changed.events
            or changed.declared.intersection(self.git_sources)
            or any(
                event in self.directories
                or event.is_dir()
                or event.name == ".gitignore"
                for event in changed.events
            )
        ):
            return None
        return changed.events

    def _following_paths(self, events: tuple[Path, ...]) -> Self:
        selected = tuple(sorted(
            (event for event in events if event.is_relative_to(self.checkout.path)),
            key=os.fspath,
        ))
        if len(selected) != len(events):
            raise ValueError("Worktree event lies outside its checkout")
        paths, modified = self._status(self.checkout, selected)
        affected = set(selected).union(paths)
        retained_paths = set(self.paths).difference(selected)
        retained_modified = dict(self.modified)
        for path in affected:
            retained_modified.pop(path, None)
        retained_modified.update(modified)
        return type(self)(
            self.checkout,
            self.head,
            tuple(sorted(retained_paths.union(paths), key=os.fspath)),
            tuple(sorted(retained_modified.items(), key=lambda item: os.fspath(item[0]))),
            self.directories,
            self.git_sources,
            self.changes,
        )

    def close(self) -> None:
        self.changes.close()
