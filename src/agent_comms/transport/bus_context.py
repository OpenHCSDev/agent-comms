"""Nominal bus context contracts inherited by Comms and its subsystem owners.

Client-imported modules declare the bus capabilities they accept through these
ABCs instead of importing the concrete Comms composition root or its server-side
stores, readers, and managers.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

from agent_comms.messaging.historical_views import HistoricalBusReader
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
from agent_comms.registry.relationship_file import RelationshipCatalogSource
from agent_comms.registry.thread_presentation import ThreadPresentation
from agent_comms.transcript.transcripts import Transcripts
from agent_comms.transport.bus_contracts import TeamBusContext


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


class BusContext(
    TeamBusContext,
    NotificationEvidenceSource[CapturedNotificationEvidence],
):
    """Shared bus capability contract inherited by Comms."""

    __slots__ = ()

    transcripts: Transcripts
    views: BusViews
    channels: RelationshipCatalogSource

    @property
    @abstractmethod
    def bus(self) -> HistoricalBusReader: ...


@dataclass(frozen=True)
class BusBackedStore:
    """Own the comms, root declarations."""

    __slots__ = ()

    comms: BusContext

    @property
    def root(self) -> Path:
        return Path(self.comms.root)
