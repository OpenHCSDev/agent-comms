"""The current channel catalog document and its canonical transaction lock."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from copy import deepcopy
from dataclasses import dataclass
from typing import ClassVar

from agent_comms.messaging.activity_clocks import ActivityClocks
from agent_comms.registry.catalog_document import CatalogDocument
from agent_comms.registry.thread_identity_source import ThreadIdentitySource
from agent_comms.registry.thread_owned_state import ThreadOwnedState
from agent_comms.storage.locked_store import DocumentChange
from agent_comms.storage.maintenance_barrier import CarriedDocument
from agent_comms.storage.store_files import CatalogTier, SingleFileStore

@dataclass(frozen=True, slots=True)
class ChannelCatalog(SingleFileStore, ThreadOwnedState, CarriedDocument[CatalogDocument], CatalogTier):
    filename: ClassVar[str] = "catalog.json"
    json_indent = 2

    record_type = CatalogDocument

    def empty(self) -> CatalogDocument:
        return CatalogDocument()

    def change[R](self, mutation: Callable[[CatalogDocument], R]) -> R:
        """Copy and validate one catalog mutation through the shared document transaction."""
        def apply(original: CatalogDocument) -> DocumentChange[CatalogDocument, R]:
            document = deepcopy(original)
            result = mutation(document)
            if document != original or not self.path.exists():
                document.validate()
                return DocumentChange(document, result)
            return DocumentChange(original, result)

        return self.update(apply)

    def remove_threads(self, threads: Sequence[ThreadIdentitySource]) -> None:
        """Deleted threads leave no pin and no own-channel preferences behind."""
        def remove(document: CatalogDocument) -> None:
            for thread in threads:
                document.remove_thread(thread.name)
        self.change(remove)

    def restore_missing(self, source: CatalogDocument, activity: ActivityClocks) -> tuple[str, ...]:
        """The current transaction owns whether destination preferences already existed."""
        return self.change(lambda document: document.restore_missing(
            source, activity, existing=self.path.exists()))
