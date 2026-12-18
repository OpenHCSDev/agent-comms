"""Caller-owned private work directories, separate from repository allocations."""

from __future__ import annotations

from abc import abstractmethod
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Self

from metaclass_registry.declared_family import DeclaredFamily

from agent_comms.registry.thread_storage import StorageRoots


@dataclass(frozen=True)
class PrivateWorkDirectory(DeclaredFamily, affix="WorkDirectory"):
    """A registered caller's private directory, without a Git-source grant."""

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
        """Accept canonical private work, but never a repository nested within it.

        StorageProjection resolves the requested destination at its boundary.
        An occupied directory symlink cannot redirect this allocation elsewhere.
        """
        return (
            self.path == self.path.resolve()
            and resolved.is_relative_to(self.path)
            and not any(root.is_relative_to(self.path) for root in sources)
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

    def describe(self) -> str:
        return f"{super().describe()} (active probe source; keep archives outside)"
