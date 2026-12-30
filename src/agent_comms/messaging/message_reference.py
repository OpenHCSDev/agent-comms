"""Bus position and content identity are one reference; neither alone is proof."""

from __future__ import annotations

from abc import abstractmethod
from dataclasses import dataclass
from typing import Annotated, TYPE_CHECKING

from metaclass_registry.class_fact import ClassFact

from agent_comms.messaging.page_traversal import LiveCursor, NewestCursor, PageCursor, PageTraversal
from agent_comms.messaging.projection_source import ProducedRow, ProjectionSource
from agent_comms.nominal.compact_text import NamedCompactText
from python_introspect.nominal.field_codec import (
    FieldCodec,
    FieldRepresentation,
    JsonValue,
    MalformedRecord,
    NullMember,
    RecordMember,
    SingleFieldValue,
    SubclassUnion,
)
from agent_comms.nominal.field_codec import MessageId, MessageIdText
from agent_comms.storage.typed_table import TypedRow

if TYPE_CHECKING:
    from agent_comms.messaging.read_basis import ReadCursor
    from agent_comms.messaging.read_ledger import ReadDocument, ReadLedger
    from agent_comms.registry.registry_document import RegistrySnapshot


@dataclass(frozen=True, slots=True)
class MessageReference(NamedCompactText, TypedRow, ProjectionSource):

    @ClassFact
    def writes(cls) -> tuple[type[ProducedRow], ...]:
        from agent_comms.messaging.bus_tables import AnsweredSource, MessageIdentitySource
        return (MessageIdentitySource, AnsweredSource)

    seq: int
    message_id: MessageId

    @property
    def name(self) -> str:
        """How a reader names this message: its bus position, then its identity."""
        return f"{self.seq}-{self.message_id}"

    @classmethod
    def named(cls, name: str) -> MessageReference:
        """The reference a name reads back as; anything else is a malformed name."""
        seq, sep, identity = name.partition("-")
        if not sep or not seq.isdecimal():
            raise MalformedRecord(f"A message reference has the form seq-message_id: {name!r}")
        return cls(int(seq), FieldCodec.decode(MessageId, identity))


@dataclass(frozen=True)
class SingleMessageReference:
    """Own the reference, references declarations."""

    __slots__ = ()

    reference: MessageReference

    def references(self) -> tuple[MessageReference, ...]:
        return (self.reference,)


class MessageReferenceName(FieldRepresentation[MessageReference]):
    """The tool-boundary codec for a `MessageReference`: encodes and decodes the displayed
    ``seq-message_id`` spelling (`MessageReference.name`) so the spelling the bus shows in
    headers, awareness pointers, and reply hints is the exact spelling every tool accepts."""

    @classmethod
    def encode(cls, value: MessageReference) -> str:
        return value.name

    @classmethod
    def decode(cls, value: object) -> MessageReference:
        if not isinstance(value, str):
            raise MalformedRecord(
                f"A message reference must be a 'seq-message_id' string: {value!r}"
            )
        return MessageReference.named(value)

    @classmethod
    def schema(cls) -> dict[str, JsonValue]:
        return {"type": "string", "pattern": rf"^[0-9]+-[0-9a-f]{{{MessageIdText.digits}}}$"}


NamedMessageReference = Annotated[MessageReference, MessageReferenceName]


class InboxStart(SubclassUnion, affix="Start"):
    """Where an unread read begins: after a message already taken, or at the first unread."""

    @abstractmethod
    def references(self) -> tuple[MessageReference, ...]:
        """The references the read must load to check its starting point."""

    def cursor(self) -> int:
        """The exclusive bus sequence the read starts after."""
        return 0

    def traversal(self) -> PageTraversal:
        """Unread messages are taken in delivery order, oldest first after the start."""
        return LiveCursor(self.cursor()).newer()

    def read_basis(self, reads: ReadLedger, actor: str, snapshot: RegistrySnapshot
                   ) -> tuple[ReadDocument, ReadCursor]:
        document = reads.read_shared()
        return document, reads.cursor(actor, snapshot, document=document)

    def advanced(self, reference: MessageReference) -> AfterMessageStart:
        return AfterMessageStart(reference)


@dataclass(frozen=True, slots=True)
class AfterMessageStart(SingleMessageReference, SingleFieldValue, InboxStart):
    def cursor(self) -> int:
        return self.reference.seq


class NoMessageReferences:
    """Carries no message reference, so there is nothing to load."""

    __slots__ = ()

    def references(self) -> tuple[MessageReference, ...]:
        return ()


class StreamBeginning(NoMessageReferences, InboxStart, declared_name=None):
    """Before the first message, there is no reference and the sequence is zero."""


class BridgePosition(InboxStart, declared_name=None):
    """The binding and journal own delivery position; human reads do not."""

    def advanced(self, reference: MessageReference) -> BridgeStart:
        return BridgeStart(reference)

    def read_basis(self, reads: ReadLedger, actor: str, snapshot: RegistrySnapshot
                   ) -> tuple[ReadDocument, ReadCursor]:
        document = reads.empty()
        return document, reads.cursor(actor, snapshot, document=document)


@dataclass(frozen=True, slots=True)
class BridgeStart(RecordMember, AfterMessageStart, BridgePosition):
    """A bridge position backed by a real, validated bus reference."""


@dataclass(frozen=True, slots=True)
class BridgeBeginning(RecordMember, StreamBeginning, BridgePosition):
    """An empty bus starts the bridge stream before its first message."""


@dataclass(frozen=True, slots=True)
class FirstUnreadStart(NullMember, StreamBeginning):
    """The first unread message is selected by the user's read ledger."""


class OlderFromCursor:
    """Pages older from its ``before`` cursor."""

    __slots__ = ()
    before: PageCursor

    def traversal(self) -> PageTraversal:
        return self.before.older()


@dataclass(frozen=True, slots=True)
class NewestUnreadStart(OlderFromCursor, NoMessageReferences, RecordMember, InboxStart):
    """A glance at the inbox: the newest unread page, paging older from there."""

    before: PageCursor = NewestCursor()
