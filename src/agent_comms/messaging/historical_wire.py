"""Wire records for conversation history observations and archived-thread queries.

Server-side history reading and archive ownership live in
``agent_comms.messaging.historical_views``; clients import these records without
loading SQLite bus readers or archive storage.
"""

from __future__ import annotations

from abc import abstractmethod
from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated

from python_introspect.nominal.field_codec import (
    NullMember,
    RecordMember,
    SingleFieldValue,
    SubclassUnion,
    WireOmitDefault,
)

from agent_comms.messaging.history_source import HistorySource
from agent_comms.messaging.message_page import MessagePage
from agent_comms.messaging.page_traversal import LiveCursor
from agent_comms.messaging.read_basis import DisplayIdentity
from agent_comms.messaging.revision_views import BusSourceView
from agent_comms.presentation import WireRevision
from agent_comms.registry.registry_provenance import RegistryProvenance
from agent_comms.registry.threads import ThreadProvenance
from agent_comms.transport.tool_result import ToolResult


class ConversationObservation(SubclassUnion, affix=""):
    """What a UI last saw of one conversation. It goes to Core with the next revision read
    and comes back as the new revision, locally or through the connector."""

    @abstractmethod
    def matches_stores(self, stores: WireRevision) -> bool: ...

    @abstractmethod
    def capture(self, stores: WireRevision,
                read: Callable[[], ConversationRevision],
                latest_sequence: Callable[[], LiveCursor]) -> ConversationRevision: ...

    @abstractmethod
    def display_changed_before(self, later: ConversationRevision) -> bool: ...


@dataclass(frozen=True, slots=True)
class UnobservedConversation(NullMember, ConversationObservation):
    """A first observation has no selection and therefore always reads."""

    def matches_stores(self, stores: WireRevision) -> bool:
        return False

    def capture(self, stores: WireRevision,
                read: Callable[[], ConversationRevision],
                latest_sequence: Callable[[], LiveCursor]) -> ConversationRevision:
        return read()

    def display_changed_before(self, later: ConversationRevision) -> bool:
        return True


@dataclass(frozen=True, slots=True)
class ConversationRevision(RecordMember, ConversationObservation, ToolResult):
    """Core's captured selection and original store observation for one view, and the reply
    a UI's revision request returns."""

    stores: WireRevision
    selection: DisplayIdentity
    latest_sequence: Annotated[LiveCursor | None, WireOmitDefault()] = None

    def matches_stores(self, stores: WireRevision) -> bool:
        return self.stores == stores

    def capture(self, stores: WireRevision,
                read: Callable[[], ConversationRevision],
                latest_sequence: Callable[[], LiveCursor]) -> ConversationRevision:
        if stores == self.stores and self.latest_sequence is not None:
            return self
        if stores.selection_reusable_from(self.stores):
            return type(self)(stores, self.selection, latest_sequence=latest_sequence())
        return read()

    def display_changed_since(self, earlier: ConversationObservation) -> bool:
        return earlier.display_changed_before(self)

    def display_changed_before(self, later: ConversationRevision) -> bool:
        return (self.selection != later.selection
                or later.stores.changed_since(BusSourceView(), self.stores))


@dataclass(frozen=True)
class ConversationSnapshot(ToolResult):
    """Initial conversation open in one Core read: the captured revision together with its
    newest bounded display page, avoiding a serial revision->page round trip on open."""

    revision: ConversationRevision
    page: MessagePage


class HistoricalSenders(SubclassUnion, affix="HistoricalSender"):
    """Whose preserved threads a history lists: every sender (null) or one name."""

    @abstractmethod
    def includes(self, thread: ThreadProvenance, provenance: RegistryProvenance) -> bool: ...


@dataclass(frozen=True)
class AllHistoricalSenders(NullMember, HistoricalSenders):
    def includes(self, thread: ThreadProvenance, provenance: RegistryProvenance) -> bool:
        return True


@dataclass(frozen=True)
class NamedHistoricalSender(SingleFieldValue, HistoricalSenders):
    name: str

    def includes(self, thread: ThreadProvenance, provenance: RegistryProvenance) -> bool:
        return thread.incarnation.matches_recorded_name(self.name, provenance)


@dataclass(frozen=True, slots=True)
class HistoricalThread:
    source: HistorySource
    thread: ThreadProvenance
