from __future__ import annotations

from abc import abstractmethod
from collections.abc import (
    Iterable,
    Sequence,
)
from typing import TYPE_CHECKING

from agent_comms.errors import RelationViolationError
from agent_comms.storage.locked_store import DocumentChange
from agent_comms.storage.store_files import StoreOwner

if TYPE_CHECKING:
    from agent_comms.registry.threads import Thread


class ThreadOwnedState(StoreOwner):
    """A store holding state that exists only for its thread declarations.

    Declaring a store here makes its rows part of the thread's lifetime:
    permanent deletion consults every member. The bus and the records of
    uncertain inputs are not members; they outlive the declaration.
    """

    __slots__ = ()

    @abstractmethod
    def remove_threads(self, threads: Sequence[Thread]) -> None:
        """Remove every row these stopped declarations own; idempotent."""

    @classmethod
    def require_complete(cls, held: Iterable[ThreadOwnedState]) -> None:
        """Fail before any removal when a declared owner is not consulted."""
        held = tuple(held)
        missing = sorted(
            owner.__qualname__
            for owner in cls.members_with(cls)
            if not any(isinstance(store, owner) for store in held)
        )
        if missing:
            raise RelationViolationError(
                f"Thread deletion does not consult declared owners: {', '.join(missing)}"
            )


class RenamesThreadState(ThreadOwnedState):
    """Thread-owned stores that rewrite persisted thread-name keys when a thread is renamed."""

    __slots__ = ()

    @abstractmethod
    def rename_thread(self, old_name: str, new_name: str) -> object: ...


class DocumentThreadOwnedState(ThreadOwnedState):
    """A document-backed thread-owned store whose document owns ``without_threads``."""

    __slots__ = ()

    def remove_threads(self, threads: Sequence[Thread]) -> None:
        names = frozenset(thread.name for thread in threads)
        self.update(lambda document: DocumentChange.to(document.without_threads(names)))
