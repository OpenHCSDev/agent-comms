"""Caller-owned private work directories, separate from repository allocations."""

from __future__ import annotations

import stat
import tarfile
from abc import abstractmethod
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from itertools import chain
from pathlib import Path
from typing import NoReturn, Self
from uuid import uuid4

from metaclass_registry.declared_family import DeclaredFamily

from agent_comms.errors import RelationViolationError
from agent_comms.projects.checkouts import Checkout
from agent_comms.projects.repo import Repo
from agent_comms.registry.thread_storage import StorageRoots
from agent_comms.storage.private_path import PrivateDirectoryRole
from agent_comms.storage.store_files import ExclusiveDirectoryAtomicFile


@dataclass(frozen=True)
class PrivateWorkDirectory(DeclaredFamily, affix="WorkDirectory"):
    """A registered caller's private directory, including self-contained Git fixtures."""

    path: Path

    @classmethod
    @abstractmethod
    def for_storage(cls, roots: StorageRoots, checkout_base: Path) -> Self: ...

    @classmethod
    def allocated(
        cls, roots: StorageRoots, checkout_base: Path,
    ) -> tuple[PrivateWorkDirectory, ...]:
        return tuple(
            member.for_storage(roots, checkout_base)
            for member in cls.members_with(cls)
        )

    def permits_write(self, resolved: Path, sources: Sequence[Path]) -> bool:
        """Private Git fixtures keep both Git directories within this allocation.

        StorageProjection resolves the requested destination at its boundary.
        Neither a directory symlink nor linked Git metadata grants another tree.
        """
        return (
            self.path == self.path.resolve()
            and resolved.is_relative_to(self.path)
            and all(
                metadata.is_relative_to(self.path)
                for root in sources if root.is_relative_to(self.path)
                for metadata in Repo.git_directories(root)
            )
        )

    def describe(self) -> str:
        return f"{type(self).declared_name}: {self.path}"


class ScratchWorkDirectory(PrivateWorkDirectory):
    @classmethod
    def for_storage(cls, roots: StorageRoots, checkout_base: Path) -> Self:
        return cls(roots.scratch.resolve())


class VerificationWorkDirectory(PrivateWorkDirectory):
    @classmethod
    def for_storage(cls, roots: StorageRoots, checkout_base: Path) -> Self:
        # Only active work is writable. Retained archives live outside this root.
        return cls(
            checkout_base / f"{roots.allocation_name}-{cls.declared_name}" / "active",
        )

    @property
    def archives(self) -> VerificationArchiveDirectory:
        return VerificationArchiveDirectory(self.path.parent / "archive")

    def describe(self) -> str:
        return f"{super().describe()} (active probe source; archived copies remain protected)"


@dataclass(frozen=True)
class VerificationArchiveDirectory:
    """Only fresh archive publication may write here; ordinary work grants never do."""

    path: Path

    @staticmethod
    def scan_failed(error: OSError) -> NoReturn:
        raise error

    def capture(self, source: Path, revalidate: Callable[[], None]) -> Path:
        source = source.expanduser()
        if not source.is_absolute() or ".." in source.parts:
            raise RelationViolationError("Archive source must be absolute without parent traversal")
        source = source.parent.resolve(strict=True) / source.name
        observed = source.lstat()
        if self.path != self.path.resolve():
            raise RelationViolationError("Private archive allocation must not follow a symlink")
        if self.path.is_relative_to(source):
            raise RelationViolationError("Archive source contains its archive allocation")
        if Checkout.git_roots(self.path, *self.path.parents):
            raise RelationViolationError("Private archives cannot be published inside repository source")
        PrivateDirectoryRole.make_parents(self.path)
        with PrivateDirectoryRole.reading(
            self.path, RelationViolationError("Archive allocation must be an owner-only directory"),
        ) as directory:
            destination = self.path / f"{uuid4().hex}.tar"
            with ExclusiveDirectoryAtomicFile(destination, directory=directory).staged() as output:
                with tarfile.open(fileobj=output, mode="w", dereference=False) as archive:
                    members: Iterable[Path] = (source,)
                    if stat.S_ISDIR(observed.st_mode):
                        members = chain(members, (
                            directory / name
                            for directory, directories, files in source.walk(on_error=self.scan_failed)
                            for name in chain(directories, files)
                        ))
                    for member in members:
                        entry = archive.gettarinfo(
                            member, arcname=member.relative_to(source.parent).as_posix(),
                        )
                        if entry is None:
                            raise RelationViolationError(f"Unsupported archive entry: {member}")
                        if entry.isreg():
                            with member.open("rb") as content:
                                archive.addfile(entry, content)
                        else:
                            archive.addfile(entry)
                revalidate()
        return destination
