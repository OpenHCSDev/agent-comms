"""Nominal bus context contracts inherited by Comms and its subsystem owners.

Client-imported modules declare the bus capabilities they accept through these
ABCs instead of importing the concrete Comms composition root or its server-side
stores, readers, and managers.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterable, Sequence

from agent_comms.bus_contracts import (
    BusAgents,
    BusGoals,
    BusMessages,
    BusMessaging,
    BusRegistry,
    BusRoot,
    BusTranscripts,
    RegistryBus,
)
from agent_comms.messaging.message_notification import (
    CapturedNotificationEvidence,
    NotificationWindow,
)
from agent_comms.messaging.message_reference import MessageReference
from agent_comms.messaging.notification_contracts import NotificationEvidenceSource
from agent_comms.messaging.notification_evidence import (
    FirstRecipient,
    OutcomeViewer,
    RecipientCursor,
    RecipientLimit,
)
from agent_comms.presentation import ChannelView, WireRevision
from agent_comms.registry.activity import ObservedActivity
from agent_comms.registry.registry_names import DeletedThread
from agent_comms.registry.relationship_catalog_source import RelationshipCatalogSource
from agent_comms.registry.thread_presentation import ThreadPresentation


class ThreadPresentationBatch(ABC):
    """One captured batch of thread presentations, implemented by ThreadPresentations."""

    __slots__ = ()

    @abstractmethod
    def view(self, name: str) -> ThreadPresentation: ...

    @abstractmethod
    def require(self, name: str) -> ThreadPresentation: ...


class BusViews(ABC):
    """Read-side view queries, implemented by HistoryViews."""

    __slots__ = ()

    @abstractmethod
    def observed_activity(
        self, revision: WireRevision, names: Iterable[str],
    ) -> dict[str, ObservedActivity | DeletedThread]: ...

    @abstractmethod
    def message_notifications_for_references(
        self,
        viewer: OutcomeViewer,
        references: Sequence[MessageReference],
        *,
        after: RecipientCursor = FirstRecipient(),
        limit: RecipientLimit = RecipientLimit(),
    ) -> NotificationWindow: ...

    @abstractmethod
    def thread_presentations(
        self, names: Iterable[str], *, sent_source_limit: int = 5,
    ) -> ThreadPresentationBatch: ...

    @abstractmethod
    def channel_views(self) -> tuple[ChannelView, ...]: ...


class BusThreads(ABC):
    """Thread lifecycle operations needed by caller retirement, implemented by ThreadManagement."""

    __slots__ = ()

    @abstractmethod
    def archive(self, name: str) -> None: ...


class BusContext(
    RegistryBus,
    NotificationEvidenceSource[CapturedNotificationEvidence],
):
    """Shared bus capability contract inherited by Comms."""

    __slots__ = ()

    agents: BusAgents
    bus: BusMessages
    goals: BusGoals
    messaging: BusMessaging
    transcripts: BusTranscripts
    views: BusViews
    threads: BusThreads
    channels: RelationshipCatalogSource
