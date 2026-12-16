"""The existing relationship and human-selection scopes a history reader needs."""

from agent_comms.execution.input_ingress import InputIngressContext
from agent_comms.registry.threads import Thread
from agent_comms.messaging.published_bus import BusResources
from collections.abc import Iterable
from pathlib import Path
from agent_comms.registry.registration import Registration
from agent_comms.registry.registry_document import RegistrySnapshot
from agent_comms.registry.relationship_catalog_source import RelationshipCatalogSource
from agent_comms.registry.roster_visibility import RosterVisibility
from agent_comms.messaging.display_sources import SentHistorySource
from agent_comms.registry.thread_views import ThreadView
from abc import abstractmethod
from agent_comms import presentation


class HistoryReadSource(
    SentHistorySource[RegistrySnapshot],
    InputIngressContext[Thread],
):
    """Read relationships and select a human without depending on the views facade."""

    root: Path
    registry: Registration
    bus: BusResources
    channels: RelationshipCatalogSource

    @abstractmethod
    def revision(self) -> presentation.WireRevision: ...

    @abstractmethod
    def thread_views(
        self, visibility: RosterVisibility,
    ) -> tuple[ThreadView, ...]: ...

    @abstractmethod
    def thread_views_from(
        self,
        snapshot: RegistrySnapshot,
        visibility: RosterVisibility,
        *,
        names: Iterable[str] | None = None,
    ) -> tuple[ThreadView, ...]: ...
