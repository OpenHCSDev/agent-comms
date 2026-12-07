"""Read operations used by thread declarations, independent of their storage owners."""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path
from typing import Self

from agent_comms.nominal.declared_family import DeclaredFamily
from agent_comms.registry.thread_presentation import ThreadOwnerBinding


class ThreadCheckoutSource[Owner](ABC):
    __slots__ = ()

    @abstractmethod
    def checkouts_of(self, thread: Owner, reads: object = None) -> tuple[Path, ...]: ...


class CheckoutSelectionRule(ABC):
    """Contract satisfied by ``StorageRule`` for thread/registry checkout validation and
    storage-root assignment, keeping ``projects.storage_rules`` off client startup."""

    __slots__ = ()

    @abstractmethod
    def initial_roots(self, name: str): ...

    @abstractmethod
    def roots_of(self, owner): ...

    @abstractmethod
    def require_selectable_checkout(
        self, owner, path: Path, repository, reads: object = None
    ) -> Path: ...

    @abstractmethod
    def require_physical_allocation(self, path: Path) -> None: ...

    @abstractmethod
    def owns_present_checkout(self, owner, path: Path, reads: object = None) -> bool: ...

    @abstractmethod
    def owns_checkout(self, owner, path: Path, repository, reads: object = None) -> bool: ...

    @abstractmethod
    def require_transfer_source(self, owner, source: Path, threads, repository) -> None: ...

    @abstractmethod
    def require_completed_transfer(
        self, owner, source: Path, destination: Path, threads, repository
    ) -> None: ...


class StorageRuleLoader(
    DeclaredFamily,
    affix="StorageRuleLoader",
    discovery_package="agent_comms.projects.storage_rules",
):
    """Server-side loader for ``StorageRule``, discovered on first server checkout operation."""

    @classmethod
    @abstractmethod
    def load(cls, root: Path) -> CheckoutSelectionRule: ...

    @classmethod
    def active(cls) -> type[StorageRuleLoader]:
        return next(iter(cls.members_with(cls)))


class ThreadOwnerStatus[Snapshot, Owner](ABC):
    __slots__ = ()

    @abstractmethod
    def native_owner_binding(self, snapshot: Snapshot, thread: Owner) -> ThreadOwnerBinding: ...


class ThreadOwnerSource[Owner](ABC):
    __slots__ = ()

    @abstractmethod
    def status(self, name: str) -> ThreadOwnerStatus[Self, Owner]: ...
