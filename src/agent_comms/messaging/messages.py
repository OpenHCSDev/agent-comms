"""Messages: declaration and persistence owners."""

from __future__ import annotations

import builtins
import re
import sqlite3
import time
from abc import abstractmethod
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import closing, contextmanager
from dataclasses import Field, dataclass, field, fields, make_dataclass, replace
from functools import cache
from inspect import get_annotations
from itertools import accumulate, batched
from typing import Annotated, ClassVar, Self, Type, cast, dataclass_transform, get_origin

from metaclass_registry.class_fact import ClassFact
from metaclass_registry.declared_family import DeclaredFamily

from agent_comms.coordination.errors import IdentityConflict
from agent_comms.errors import RelationViolationError
from agent_comms.execution.input_key import InputKey
from agent_comms.execution.turn_origin import TurnOrigin
from agent_comms.messaging.bus_activity_index import BusActivityIndex
from agent_comms.messaging.bus_display_index import BusDisplayIndex
from agent_comms.messaging.bus_projection_tables import BusDerivedTables
from agent_comms.messaging.channel_targets import CommandTarget, ThreadTarget
from agent_comms.messaging.display_references import NO_HISTORY_SOURCE, MessageHistory
from agent_comms.messaging.envelope_claim_transitions import (
    ClaimOwner,
    ClaimProducer,
    ClaimProjection,
    ClaimTransition,
    ClaimTransitionError,
    ResourceClaim,
    UnclaimedResource,
)
from agent_comms.messaging.membership_transition import (
    MembershipTransition,
    NoMembershipChange,
    RoleActivitySource,
)
from agent_comms.messaging.mentions import ThreadMention
from agent_comms.messaging.message_clock_source import MessageClockSource
from agent_comms.messaging.message_directions import MessageDirections
from agent_comms.messaging.message_reads import (
    MessageDeliveryRead,
    PublishedRecord,
    ScopedMessage,
)
from agent_comms.messaging.message_reference import MessageReference
from agent_comms.messaging.message_sender import PublicSender
from agent_comms.messaging.page_traversal import HistorySourceKey, LiveCursor, PageCursor
from agent_comms.messaging.projection_source import ProducedRow, ProjectionOutputs, ProjectionSource
from agent_comms.messaging.response_message_source import ResponseMessageSource
from agent_comms.messaging.response_policy import (
    NO_ALIASES,
    InformationalPolicy,
    ResponseEligibility,
    ResponsePolicy,
)
from agent_comms.messaging.surface_provider import SurfaceReferences
from agent_comms.messaging.task_attachment import NoTaskAttachment, TaskAttachment
from agent_comms.messaging.task_fact_base import ExactTaskFact, SingleSourceTaskFact
from agent_comms.nominal.compact_text import CompactText
from agent_comms.nominal.field_codec import ClaimId, FieldCodec, MessageId, PublicationExclude, ThreadLookup, WireExclude, WireName, WireOmitDefault, WireOrder, compile_decoder, projected
from agent_comms.projects.change_report import NoChangeReport, ReportEvidence, SourceRoots
from agent_comms.registry.thread_creation import ThreadCreationSource
from agent_comms.registry.thread_identity import AgentThreadRole, ThreadRole
from agent_comms.registry.thread_identity_source import ThreadIdentitySource
from agent_comms.storage.typed_table import (
    LOCAL_TABLE_SOURCE,
    Column,
    DurableTables,
    ForeignKey,
    ImmutableRows,
    Index,
    RowNotFoundError,
    SharedFileTables,
    TableReference,
    TableSource,
    TypedRow,
    TypedTable,
)
from agent_comms.transport.progress import InterruptibleRead
from agent_comms.ui_model.message_category import InboundCategory, MessageCategory, OtherCategory
from agent_comms.waking.wake_policy import BoundedTriageWake, PassiveWake
from agent_comms.nominal.field_codec import DecoderPlan
from agent_comms.nominal.field_codec import ExternalJsonShape
from agent_comms.nominal.field_codec import InlineFieldPlan
from agent_comms.nominal.field_codec import WireValue
from agent_comms.nominal.field_codec import _member_decoders


class BusTables(TypedTable, ImmutableRows, SharedFileTables, DurableTables, declared_name=None):
    """Bus history cannot be rebuilt from another source."""


class BusProjectionTables(BusDerivedTables, declared_name=None):
    """Reverse lookups are derived from the record, in its append transaction."""

    @classmethod
    def schema_rows(cls) -> tuple[type[TypedTable], ...]:
        return tuple(TypedTable.members_with(BusDerivedTables))

    @classmethod
    def changed_rows(
        cls, db: sqlite3.Connection, sharing: tuple[type[TypedTable], ...] = (),
    ) -> tuple[type[TypedTable], ...]:
        changed = set(super().changed_rows(db, sharing))
        coupled = frozenset(row for row in cls.projection_rows() if row in ClaimTransition.writes)
        if changed.intersection(coupled):
            changed.update(coupled)
        return tuple(row for row in cls.schema_rows() if row in changed)

    @classmethod
    def rebuild_rows(cls, db: sqlite3.Connection, rows: tuple[type[TypedTable], ...]) -> None:
        """Rebuild from history after the schema creates the selected empty tables."""
        ReplayedHolders(tables=frozenset(rows)).replay(db)

    @classmethod
    def replay(
        cls, db: sqlite3.Connection, rows: tuple[type[TypedTable], ...], *, after: int,
    ) -> None:
        StoredHolders(tables=frozenset(rows)).replay(db, after=after)


@dataclass(frozen=True)
class BusRow(BusTables):
    seq: Annotated[int, Column(primary_key=True, auto_increment=True)]
    kind: type[BusRecord]
    at: float

    @classmethod
    def last_seq(cls, db: sqlite3.Connection, *,
                 table_source: TableSource = LOCAL_TABLE_SOURCE) -> int:
        return FieldCodec.decode(int, db.execute(
            cls._sql(f'SELECT COALESCE(MAX({{seq}}), 0) FROM {table_source.qualified(cls.declared_name)}')
        ).fetchone()[0])

    @classmethod
    def next_seq(cls, db: sqlite3.Connection) -> int:
        return FieldCodec.decode(int, db.execute(
            "SELECT COALESCE((SELECT seq FROM sqlite_sequence WHERE name=?), 0) + 1",
            (cls.declared_name,),
        ).fetchone()[0])

    @classmethod
    def read_record(cls, db: sqlite3.Connection, raw_seq: object) -> BusRecord:
        header = cls.require(db, seq=FieldCodec.decode(int, raw_seq))
        return header.kind.read_from(db, header.seq)

    @classmethod
    def read_records(cls, db: sqlite3.Connection, rows: Iterable[tuple[object, ...]]) -> tuple[BusRecord, ...]:
        return tuple(cls.read_record(db, row[0]) for row in rows)


@dataclass(frozen=True)
class TeamUpdatePosition(BusDerivedTables, declared_name="team_update_position"):
    """Where each typed teammate packet sits, by the teammate birth it addresses. A rebuildable
    search projection: the packet's content stays on its original message's task."""

    seq: Annotated[int, Column(primary_key=True, references=TableReference(BusRow, ("seq",)))]
    teammate_lookup: ThreadLookup
    indexes = (Index(("teammate_lookup", "seq")),)

    @classmethod
    def latest(cls, db: sqlite3.Connection, recipient: ThreadLookup) -> tuple[BusRecord, ...]:
        """The newest packet for that teammate through the covering index, decoded from its one
        original record; a teammate with no packet has none."""
        positions = db.execute(
            cls._sql(f'SELECT {{seq}} FROM "{cls.declared_name}" WHERE {{teammate_lookup}}=? '
                     'ORDER BY {seq} DESC LIMIT 1'),
            (FieldCodec.encode(recipient),))
        return BusRow.read_records(db, positions)

    @classmethod
    def latest_among(
        cls,
        db: sqlite3.Connection,
        recipients: tuple[ThreadLookup, ...],
    ) -> dict[ThreadLookup, tuple[BusRecord, ...]]:
        """The newest packet for every selected birth from one indexed bus cut."""
        recipients = tuple(dict.fromkeys(recipients))
        if not recipients:
            return {}
        encoded = tuple(FieldCodec.encode(recipient) for recipient in recipients)
        marks = ",".join("?" for _recipient in encoded)
        positions = db.execute(
            cls._sql(
                f'SELECT {{teammate_lookup}}, MAX({{seq}}) FROM "{cls.declared_name}" '
                f'WHERE {{teammate_lookup}} IN ({marks}) GROUP BY {{teammate_lookup}}'
            ),
            encoded,
        )
        return {
            FieldCodec.decode(ThreadLookup, raw_lookup): (BusRow.read_record(db, raw_seq),)
            for raw_lookup, raw_seq in positions
        }


@dataclass(frozen=True)
class EscalationPosition(BusDerivedTables):
    """Where each escalation line sits, by the teammate birth it addresses and when it was sent.
    It shares the owner's thread with every message he types, so this rebuildable projection, not
    the sender, finds a burst; which burst a line belongs to stays on its original message's task."""

    seq: Annotated[int, Column(primary_key=True, references=TableReference(BusRow, ("seq",)))]
    teammate_lookup: ThreadLookup
    at: float
    indexes = (Index(("teammate_lookup", "at")),)

    @classmethod
    def sent(cls, db: sqlite3.Connection, recipient: ThreadLookup, since: float,
             before: float) -> tuple[BusRecord, ...]:
        """Every escalation line to that teammate birth in [since, before], newest first."""
        positions = db.execute(
            cls._sql(f'SELECT {{seq}} FROM "{cls.declared_name}" WHERE {{teammate_lookup}}=? '
                     'AND {at} >= ? AND {at} <= ? ORDER BY {seq} DESC'),
            (FieldCodec.encode(recipient), since, before))
        return BusRow.read_records(db, positions)


@dataclass(frozen=True)
class ClaimOperations(BusDerivedTables):
    """An acquisition's consumed operation refers to its original claim row."""

    operation_id: Annotated[ClaimId, Column(primary_key=True)]
    seq: int

    @classmethod
    def references(cls) -> tuple[ForeignKey, ...]:
        return (ForeignKey.same(Claimed.table, "seq"),)

    @classmethod
    def used(cls, db: sqlite3.Connection, operation_id: ClaimId) -> bool:
        return cls.exists(db, where="{operation_id} = ?", parameters=(operation_id,))


@dataclass(frozen=True)
class HeldResources(ClaimProducer, BusDerivedTables):
    """Current membership references the canonical transition, never a copy."""

    resource: Annotated[str, Column(primary_key=True)]
    claim_seq: int

    @classmethod
    def references(cls) -> tuple[ForeignKey, ...]:
        return (ForeignKey.mapping(Claimed.table, ("claim_seq", "seq")),)

    @classmethod
    def owner_for(cls, db: sqlite3.Connection, resource: str) -> ResourceClaim:
        originals = Claimed.table.select(
            db, where=f'{{seq}}=(SELECT claim_seq FROM "{cls.declared_name}" WHERE resource=?)',
            parameters=(resource,), row_type=Claimed,
        )
        return next((row.claim_transition.claimed(resource) for row in originals), UnclaimedResource())

    @classmethod
    def all_claims(cls, db: sqlite3.Connection) -> ClaimProjection:
        return cls._project(db, cls.select(db), BusRow.last_seq(db))

    @classmethod
    def claims_for(
        cls, db: sqlite3.Connection, resources: tuple[str, ...], through: int,
    ) -> ClaimProjection:
        marks = ",".join("?" for _ in resources)
        return cls._project(db, cls.select(
            db, where=f'{{resource}} IN ({marks})', parameters=resources,
        ), through)

    @classmethod
    def _project(
        cls, db: sqlite3.Connection, current: list[HeldResources], through: int,
    ) -> ClaimProjection:
        claim_table = Claimed.table
        last_seq = FieldCodec.decode(int, db.execute(claim_table._sql(
            f'SELECT COALESCE(MAX({{seq}}), 0) FROM "{claim_table.declared_name}" WHERE {{seq}} <= ?'
        ), (through,)).fetchone()[0])
        sequences = tuple({row.claim_seq for row in current})
        marks = ",".join("?" for _ in sequences)
        transitions = {row.claim_transition.seq: row.claim_transition for row in claim_table.select(
            db, where=f'{{seq}} IN ({marks})', parameters=sequences, row_type=Claimed,
        )}
        return ClaimProjection(last_seq, {
            row.resource: transitions[row.claim_seq].claimed(row.resource) for row in current
        })

    @classmethod
    def project(
        cls, db: sqlite3.Connection, transition: ClaimTransition, holders: ClaimHolders,
    ) -> ClaimProjection:
        """Validate before the original is inserted; the caller retains the writer."""
        try:
            transition.require_new_operation(lambda operation: holders.operation_used(db, operation))
            return transition.project(holders.before(db, transition))
        except (ClaimTransitionError, IdentityConflict) as error:
            raise RelationViolationError("Committed claim transition is inconsistent.") from error


@dataclass
class ClaimHolders(ProjectionSource):
    """The current holders a claim transition projects from, before it is applied."""

    tables: frozenset[type[TypedTable]] = field(
        default_factory=lambda: frozenset(BusProjectionTables.schema_rows()))

    @ClassFact
    def writes(cls: type[ClaimHolders]) -> tuple[type[ProducedRow], ...]:
        return BusProjectionTables.projection_rows()

    def write(self, db: sqlite3.Connection, row: TypedTable) -> None:
        if type(row) in self.tables:
            self.store(db, row)

    def store(self, db: sqlite3.Connection, row: TypedTable) -> None:
        row.insert(db)

    def flush(self, db: sqlite3.Connection) -> None:
        """Rows written at once leave nothing to flush."""

    def replay(self, db: sqlite3.Connection, *, after: int = 0) -> None:
        projections = tuple(row for row in BusProjectionTables.projection_rows()
                            if row in self.tables)
        writers = {writer for row in projections for writer in ProjectionSource.writers_for(row)}
        kinds = tuple(kind for kind in BusRecord.members_with(BusRecord) if kind in writers)
        for record in BusCapability.history(db, kinds, after=after):
            record.project_into(db, self)
        self.flush(db)

    def project(self, db: sqlite3.Connection, transition: ClaimTransition) -> None:
        if self.tables.intersection(ClaimTransition.writes):
            projected = HeldResources.project(db, transition, self)
            self.apply(db, transition, projected)

    @abstractmethod
    def before(self, db: sqlite3.Connection, transition: ClaimTransition) -> ClaimProjection: ...

    def operation_used(self, db: sqlite3.Connection, operation: ClaimId) -> bool:
        return ClaimOperations.used(db, operation)

    def apply(
        self, db: sqlite3.Connection, transition: ClaimTransition, projected: ClaimProjection,
    ) -> None:
        removed = transition.resources + transition.expired
        marks = ",".join("?" for _ in removed)
        HeldResources.delete(db, where=f'{{resource}} IN ({marks})', parameters=removed)
        for owner in projected.values():
            self.write(db, HeldResources(owner.resource, owner.seq))
        for operation_id in transition.operation_ids:
            self.write(db, ClaimOperations(operation_id, transition.seq))
        self.advance(removed, projected)

    def advance(self, removed: tuple[str, ...], projected: ClaimProjection) -> None:
        """Held rows already record the applied transition."""


class StoredHolders(ClaimHolders):
    """One append reads the holders of its resources from their table."""

    def before(self, db: sqlite3.Connection, transition: ClaimTransition) -> ClaimProjection:
        return HeldResources.claims_for(db, transition.resources, transition.seq - 1)


@dataclass
class ReplayedHolders(ClaimHolders):
    """An in-order rebuild carries the holders it already projected; it never rereads them.

    Each owner was validated in the projection that produced it; only the subset a
    transition projects from is validated again, as one ``ClaimProjection``.
    """

    last_seq: int = 0
    owners: dict[str, ClaimOwner] = field(default_factory=dict)
    operations: set[ClaimId] = field(default_factory=set)
    rows: dict[str, list[tuple]] = field(default_factory=dict)
    """Derived rows by insert statement; nothing in the rebuild reads them back before
    ``flush``, which inserts each statement's rows with one ``executemany``."""

    def store(self, db: sqlite3.Connection, row: TypedTable) -> None:
        statement, values = row.insertion()
        self.rows.setdefault(statement, []).append(values)

    def apply(
        self, db: sqlite3.Connection, transition: ClaimTransition, projected: ClaimProjection,
    ) -> None:
        for operation_id in transition.operation_ids:
            self.write(db, ClaimOperations(operation_id, transition.seq))
        self.operations.update(transition.operation_ids)
        self.advance(transition.resources + transition.expired, projected)

    def operation_used(self, db: sqlite3.Connection, operation: ClaimId) -> bool:
        return operation in self.operations

    def flush(self, db: sqlite3.Connection) -> None:
        for owner in self.owners.values():
            self.write(db, HeldResources(owner.resource, owner.seq))
        for statement, values in self.rows.items():
            db.executemany(statement, values)
        self.rows.clear()

    def before(self, db: sqlite3.Connection, transition: ClaimTransition) -> ClaimProjection:
        return ClaimProjection(self.last_seq, {
            resource: self.owners[resource]
            for resource in transition.resources if resource in self.owners})

    def advance(self, removed: tuple[str, ...], projected: ClaimProjection) -> None:
        for resource in removed:
            self.owners.pop(resource, None)
        self.owners.update(projected)
        self.last_seq = projected.last_seq


@dataclass(frozen=True)
class CapabilityRow(BusTables, declared_name=None):
    """Every generated capability row belongs to one original bus sequence."""

    seq: Annotated[int, Column(primary_key=True, references=TableReference(BusRow, ("seq",)))]


class _CapabilityTable(ProjectionSource):
    """A class's table is derived once, after its dataclass decorator has run."""

    def __get__(self, instance: BusCapability | None, owner: type[BusCapability]) -> type[CapabilityRow]:
        return self.for_class(owner)

    @cache
    def for_class(self, owner: type[BusCapability]) -> type[CapabilityRow]:
        hints = FieldCodec._types(owner)
        return make_dataclass(
            BusTables.__name__.removesuffix("Tables") + owner.__name__ + "Row",
            [*((item.name, hints[item.name], item) for item in BusCapability.declared_fields(owner)),
             *((name, hints[name], vars(owner)[name]) for name in get_annotations(owner)
               if get_origin(hints[name]) is ClassVar and name in vars(owner))],
            bases=(CapabilityRow,),
            namespace={"__module__": owner.__module__},
            frozen=True,
        )


@dataclass(frozen=True)
class BusCapability(TypedRow, ProjectionSource):
    """The hierarchy and each dataclass declaration own their table union."""

    table = _CapabilityTable()

    def deliveries(self) -> tuple[MessageDeliveryRead[Message], ...]:
        return ()

    @classmethod
    @cache
    def declared_fields(cls, owner: type[BusCapability]) -> tuple[Field, ...]:
        """Plain mixins' fields belong to the capability that first adopts them."""
        own = get_annotations(owner)
        supplied = {
            item
            for base in owner.__bases__
            if issubclass(base, BusCapability)
            for item in fields(base)
        }
        header_fields = {item.name for item in fields(BusRow)}
        return tuple(item for item in fields(owner)
                     if (item.name in own or item not in supplied)
                     and item.name not in header_fields)

    @classmethod
    @cache
    def tables(cls) -> tuple[type[CapabilityRow], ...]:
        return tuple(base.table for base in cls.__mro__
                     if issubclass(base, BusCapability) and BusCapability.declared_fields(base))

    @classmethod
    def render(cls, expression: str) -> str:
        """Render {field} selectors through every capability table this declaration inherits,
        so a field moved between capabilities never edits the statements that select it. A
        selector no table declares is refused, never sent to SQLite as text."""
        for table in cls.tables():
            expression = table._sql(expression)
        if unresolved := re.findall(r"\{(\w+)\}", expression):
            raise ValueError(f"{cls.__name__} declares no field {sorted(set(unresolved))}")
        return expression

    def rows(self) -> tuple[CapabilityRow, ...]:
        """Project declared Python fields without flattening their wire representations."""
        return tuple(
            FieldCodec.construct(table, {
                item.name: getattr(self, item.name) for item in fields(table)
            })
            for table in self.tables())

    @classmethod
    def read_from(cls, db: sqlite3.Connection, seq: int) -> Self:
        """Reconstruct this declared value from its own capability tables."""
        rows = []
        for table in cls.tables():
            stored = table.select(db, seq=seq)
            if not stored:
                raise RelationViolationError(f"Bus row {seq} lacks {table.declared_name}")
            rows.append(stored[0])
        return cls.assembled(rows)

    @classmethod
    def assembled(cls, rows: Iterable[CapabilityRow]) -> Self:
        """This declared value from one stored row of each of its capability tables."""
        return FieldCodec.construct(cls, {
            item.name: getattr(row, item.name) for row in rows for item in type(row)._fields})

    @staticmethod
    def history(
        db: sqlite3.Connection, kinds: tuple[type[BusRecord], ...] | None = None,
        *, after: int = 0,
    ) -> Iterator[BusCapability]:
        """Records after one sequence, using the same joined cursor for full and tail replay."""
        header = BusRow.qualified("seq")
        predicate, parameters = ("", ()) if kinds is None else (
            f' AND {BusRow.qualified("kind")} IN ({", ".join("?" for _ in kinds)})',
            tuple(BusRow._fields_named(("kind",))[0].encode(kind) for kind in kinds),
        )
        return (record for _, record in BusCapability.stored_records(
            db, f"{header}>?" + predicate + f" ORDER BY {header}", (after, *parameters)))

    @staticmethod
    def public_messages(
        db: sqlite3.Connection, sequences: Iterable[int], page: int = 100,
    ) -> Iterator[Message]:
        """The public messages of these ascending records, assembled one joined page at a time."""
        for chunk in batched(sequences, page):
            for record in BusCapability.at_sequences(db, chunk):
                for message in record.messages():
                    yield Message.from_message(message)

    @staticmethod
    def at_sequences(db: sqlite3.Connection, sequences: tuple[int, ...]) -> tuple[BusRecord, ...]:
        """Exactly these records, in the given order, from one joined read; a sequence with no
        stored row is refused, as a single lookup refuses it."""
        if not sequences:
            return ()
        header = BusRow.qualified("seq")
        found = {row.seq: record for row, record in BusCapability.stored_records(
            db, f"{header} IN ({','.join('?' for _ in sequences)})", sequences)}
        if len(found) != len(set(sequences)):
            raise RowNotFoundError(f"Expected one {BusRow.declared_name} for ('seq',)")
        return tuple(found[seq] for seq in sequences)

    @staticmethod
    @cache
    def _stored_records_query(
        tables: tuple[type[CapabilityRow], ...],
    ) -> tuple[str, dict[type[CapabilityRow], int]]:
        offsets = dict(zip(tables, accumulate(
            (len(BusRow.columns()), *(len(table.columns()) for table in tables)))))
        header = BusRow.qualified("seq")
        columns = [BusRow.qualified(*BusRow.column_projection())]
        columns.extend(table.qualified(*table.column_projection()) for table in tables)
        prefix = (
            f"SELECT {', '.join(columns)} "
            f'FROM "{BusRow.declared_name}" '
            + " ".join(f'LEFT JOIN "{table.declared_name}" ON {table.qualified("seq")} = {header}'
                       for table in tables)
            + " WHERE "
        )
        return prefix, offsets

    @staticmethod
    def stored_records(
        db: sqlite3.Connection, where: str, parameters: tuple[object, ...],
    ) -> Iterator[tuple[BusRow, BusRecord]]:
        """Each selected header with the record its capability rows assemble, decoded once."""
        prefix, offsets = BusCapability._stored_records_query(TypedTable.members_with(CapabilityRow))
        with closing(db.execute(prefix + where, parameters)) as cursor:
            for stored in cursor:
                row = BusRow.decode_at(stored, 0)
                values: dict[str, object] = {}
                for table in row.kind.tables():
                    table.decode_fields_into(values, stored, offsets[table])
                yield row, FieldCodec.construct(row.kind, values)

    def projections(self) -> Iterator[TypedTable]:
        return iter(())

    def project_into(self, db: sqlite3.Connection, holders: ClaimHolders) -> None:
        for row in self.projections():
            holders.write(db, row)


@dataclass(frozen=True)
class Addressed(BusCapability):
    sender: Annotated[str, WireName("from"), WireOrder(2)]
    target: Annotated[str, WireName("to"), WireOrder(3), Column(index=True)]
    indexes: ClassVar[tuple[Index, ...]] = (Index(("sender", "target", "seq")),)




class MessageRoutes(ProjectionOutputs):
    """The rows a message kind routes; send-time validation produces none."""

    __slots__ = ()

    @ClassFact
    def writes(cls) -> tuple[type[ProducedRow], ...]:
        from agent_comms.messaging.bus_route_counts import BusRouteCounts, BusRouteKeys
        from agent_comms.messaging.bus_tables import AwaitingAnswerSource
        return (BusRouteCounts, BusRouteKeys, AwaitingAnswerSource)

    @classmethod
    def conversation_items[T](cls, item: T) -> tuple[T, ...]:
        return (item,)

    @classmethod
    def conversation_response_policy(cls, message: MessageInput) -> ResponsePolicy:
        return CommandTarget.named(message.target).response_policy(message)

    @classmethod
    def require_not_self_directed(cls, sender: str, target: str, error: str) -> None:
        if sender == target:
            raise RelationViolationError(error)

    @classmethod
    async def accept_in_route(cls, route, message: Message) -> None:
        await route.accept_conversation(message)

    @classmethod
    def route_rows(cls, message):
        from agent_comms.messaging.bus_route_counts import BusRouteCounts, BusRouteKeys

        return (BusRouteCounts.from_message(message), BusRouteKeys.from_message(message))


class MessageKind(DeclaredFamily, MessageRoutes, ProjectionSource, affix='Kind'):
    """A declared message kind; each member owns the validation it requires.

    Members are the kind themselves, never instances: the wire carries the
    plain declared name (``"type": "info"``), exactly as the previous enum
    stored it. Publication-time checks run once, from the single commit path.
    """

    @classmethod
    def decode_message(cls, data: Mapping) -> Message:
        return FieldCodec.decode(Message, data)

    @classmethod
    def require_sendable(cls) -> None:
        raise ValueError(f"Message kind {cls.declared_name!r} is not generically sendable")

    @classmethod
    def require_publishable(cls, message: Message, roots: SourceRoots) -> None:
        """Checks a send must pass before publication; base kinds declare none."""

    @classmethod
    def allows_automatic_reply(cls, message: Message) -> bool:
        """Human inputs need a reply even when their committed kind is informational."""
        return message.sender_role.allows_automatic_reply()

    @ClassFact
    def writes(cls) -> tuple[type[ProducedRow], ...]:
        from agent_comms.messaging.bus_tables import BusRecipientRouteCounts
        return (BusRecipientRouteCounts,)

    @classmethod
    def recipient_route_rows(cls, message):
        from agent_comms.messaging.bus_tables import BusRecipientRouteCounts

        return tuple(
            BusRecipientRouteCounts.from_delivery(recipient.recipient_lookup, message)
            for recipient in message.recipients
        )


class SendableMessageKind(MessageKind, declared_name=None):
    """The declared kinds accepted by generic message commands."""

    @classmethod
    def require_sendable(cls) -> None:
        pass


class ClaimNoticeKind(MessageKind, declared_name="claim-notice"):
    """A claim-owner record, not a delivery to a reader."""

    @classmethod
    def conversation_items[T](cls, item: T) -> tuple[T, ...]:
        return ()

    @classmethod
    def conversation_response_policy(cls, message: MessageInput) -> ResponsePolicy:
        return InformationalPolicy.instance()

    @classmethod
    def require_not_self_directed(cls, sender: str, target: str, error: str) -> None:
        pass

    @classmethod
    async def accept_in_route(cls, route, message: Message) -> None:
        await route.accept_filtered(message)

    @classmethod
    def route_rows(cls, message):
        return ()

    @classmethod
    def recipient_route_rows(cls, message):
        return ()

    @classmethod
    def decode_message(cls, data: Mapping) -> Message:
        return FieldCodec.decode(ClaimMessage, data)

    @classmethod
    def claimed(cls, owner: ThreadIdentitySource) -> Message:
        return Message(
            owner.name, owner.name, "Claimed", cls,
        )


class ClaimHistoryKind(ClaimNoticeKind, declared_name="claim-history"):
    """A copied claim notice has display facts, not a live claim envelope."""

    @classmethod
    def decode_message(cls, data: Mapping) -> Message:
        return FieldCodec.decode(Message, data)


class InfoKind(SendableMessageKind):
    @classmethod
    def decode_message(cls, data: Mapping) -> Message:
        """Committed info rows include the original claim-bearing envelopes."""
        return cast(Message, compile_decoder(Message | ClaimMessage).decode(data))


class NeedsAnswerKind(SendableMessageKind, declared_name=None):
    """Questions, alerts and handoffs ask their recipient to act."""

    @classmethod
    def allows_automatic_reply(cls, message: Message) -> bool:
        return True


class QuestionKind(NeedsAnswerKind):
    pass


class AckKind(SendableMessageKind):
    pass


class HandoffKind(NeedsAnswerKind):
    """Ask the recipient to act; typed goal and order actions own completion."""


class AlertKind(NeedsAnswerKind):
    pass


class ChangeReportKind(SendableMessageKind, declared_name="change-report"):
    """A review request declares each touched fact with its single owner."""

    @classmethod
    def require_publishable(cls, message: Message, roots: SourceRoots) -> None:
        message.report.require_references_exist(roots)


@dataclass(frozen=True, slots=True)
class MessageRoleWire(RoleActivitySource):
    """The unchanged external fields, decoded once into a message role."""

    change: Annotated[
        type[MembershipTransition] | NoMembershipChange,
        WireName("membership"),
        WireOmitDefault(),
    ] = field(default_factory=NoMembershipChange)
    notice: Annotated[bool, WireOmitDefault()] = False

    def role(self):
        role = self.change.conversation_role(MembershipConversationRole, ConversationRole)
        return role.as_notice() if self.notice else role

    @classmethod
    def notice_key(cls) -> str:
        """The stored key of the notice flag, read from the field that declares it."""
        declared, = (field for field in fields(cls) if field.name == "notice")
        return WireName.read(declared.type, declared.name)


class NoNotifications:
    """Roles that create no notification references."""

    def notification_references(self, message):
        return ()


class InformationalResponse:
    """Roles that carry the informational response policy."""

    def response_policy(self, message: MessageInput) -> ResponsePolicy:
        return InformationalPolicy.instance()


class MessageRole(WireValue, ExternalJsonShape, RoleActivitySource):

    field_plan = InlineFieldPlan
    category: ClassVar[type[MessageCategory]]

    @classmethod
    def stored_conversations(cls) -> str:
        """Selects stored rows whose role counts as a conversation, over a `{role}` selector.

        A role is stored as the wire object `MessageRoleWire` writes, so the notice flag it
        records is what separates a conversation from a notice; a membership change keeps
        counting as one. A reader that wants only conversations asks for this instead of
        decoding every row to call `counts_as_conversation`.
        """
        return (f"COALESCE(json_extract({{role}}, "
                f"'$.{MessageRoleWire.notice_key()}'), 0) = 0")

    @abstractmethod
    def response_policy(self, message: MessageInput) -> ResponsePolicy: ...

    @abstractmethod
    def notification_references(self, message): ...

    @abstractmethod
    def as_historical(self) -> MessageRole: ...

    @classmethod
    def wire_record(cls):
        return MessageRoleWire

    @classmethod
    def from_wire(cls, data):
        return FieldCodec.decode(MessageRoleWire, data).role()

    def to_wire(self):
        return FieldCodec.encode_record(self.wire_fields())

    def response_wake_mode(self):
        return BoundedTriageWake()

    def as_notice(self):
        return NoticeRole()

    def require_recipients(self, target, audience):
        if len(audience.recipients) != len(target.direct_names):
            raise ValueError("a direct message must have exactly one frozen eligible recipient.")
        if tuple(member.canonical_thread for member in audience.recipients) != target.direct_names:
            raise ValueError("direct frozen recipient must match the exact stored target.")

    @classmethod
    def wire_structure(cls, structural: DecoderPlan) -> DecoderPlan:
        return _member_decoders[cls.wire_record()]

    @classmethod
    def schema(cls):
        return FieldCodec.record_schema(cls.wire_record())

    @classmethod
    def inlined_wire_type(cls) -> bool:
        return True


class SendableRole(MessageRole, DeclaredFamily, affix="Role"):
    pass


class InformationalMessage(InformationalResponse, NoNotifications, RoleActivitySource):

    def counts_as_conversation(self):
        return False

    def wake_mode(self, target, recipient, mentions, control):
        return PassiveWake()


@dataclass(frozen=True, slots=True)
class ConversationRole(SendableRole):

    category = InboundCategory

    def wire_fields(self):
        return MessageRoleWire()

    def export_attributes(self):
        return ()

    def counts_as_conversation(self):
        return True

    def as_historical(self):
        return HistoricalConversationRole()

    def response_policy(self, message: MessageInput) -> ResponsePolicy:
        return message.type.conversation_response_policy(message)

    def notification_references(self, message):
        return message.type.conversation_items(message.reference)

    def wake_mode(self, target, recipient, mentions, control):
        return control.wake_mode(target, recipient, mentions)


@dataclass(frozen=True, slots=True)
class NoticeRole(InformationalMessage, SendableRole):
    category = OtherCategory

    def wire_fields(self):
        return MessageRoleWire(notice=True)

    def export_attributes(self):
        return ("notice=true",)

    def as_historical(self):
        return HistoricalNoticeRole()

    def response_wake_mode(self):
        return PassiveWake()

    def require_recipients(self, target, audience):
        if audience.recipients:
            super(NoticeRole, self).require_recipients(target, audience)


@dataclass(frozen=True)
class Membership(InformationalMessage):
    change: type[MembershipTransition]

    def wire_fields(self):
        return replace(super().wire_fields(), change=self.change)

    def export_attributes(self):
        return (*super().export_attributes(), f"membership={self.change.declared_name}")

    def as_notice(self):
        return MembershipNoticeRole(self.change)


@dataclass(frozen=True, slots=True)
class MembershipConversationRole(Membership, ConversationRole, declared_name=None):
    def as_historical(self):
        return HistoricalMembershipConversationRole(self.change)


@dataclass(frozen=True, slots=True)
class MembershipNoticeRole(Membership, NoticeRole, declared_name=None):
    def as_historical(self):
        return HistoricalMembershipNoticeRole(self.change)


class HistoricalRole(InformationalResponse, NoNotifications):
    """Historical rows cannot create current reply or notification work."""

    def as_historical(self):
        return self

    def as_notice(self):
        return super().as_notice().as_historical()


class HistoricalConversationRole(HistoricalRole, ConversationRole, declared_name=None):
    pass


class HistoricalNoticeRole(HistoricalRole, NoticeRole, declared_name=None):
    pass


class HistoricalMembershipConversationRole(
    HistoricalRole, MembershipConversationRole, declared_name=None):
    pass


class HistoricalMembershipNoticeRole(HistoricalRole, MembershipNoticeRole, declared_name=None):
    pass


@dataclass(frozen=True, slots=True)
class MessageInput(MessageClockSource, Addressed, ResponseMessageSource):
    """The facts an input is keyed and written from: who, where, what text, which role.

    Attachments, reports and answers belong to Message; this is never a whole message
    and carries no content identity.
    """

    body: Annotated[str, WireName("text"), WireOrder(6)]
    type: Annotated[builtins.type[MessageKind], WireOrder(5)]
    timestamp: Annotated[float, WireName("ts"), WireOrder(4), Column(index=True)] = (
        field(default_factory=time.time)
    )
    seq: Annotated[int, WireOrder(0), PublicationExclude()] = (
        0
    )
    sender_role: Annotated[
        Type[ThreadRole], WireOrder(7), PublicationExclude()
    ] = AgentThreadRole
    role: Annotated[MessageRole, WireOrder(8)] = field(
        default_factory=ConversationRole
    )
    mentions: Annotated[
        tuple[ThreadMention, ...],
        WireOmitDefault(),
        WireOrder(10),
        PublicationExclude(),
    ] = ()

    def bus_key(self, owner: ThreadCreationSource) -> InputKey:
        return self.role.response_policy(self).disposition_key(self, owner)

    @property
    def sender_label(self) -> str:
        """Who sent this as its reader sees it: the thread and what kind of sender it is."""
        return f"{self.sender} ({self.sender_role.origin_label})"


@dataclass(frozen=True, slots=True)
class Message(
    SurfaceReferences, CompactText, MessageInput, TurnOrigin['Message'], PublishedRecord['Message'],
    ScopedMessage,
):
    """Declares one inter-thread message.

    The bus assigns ``seq`` (a monotonically increasing log position) at send
    time; the hash-derived ``message_id`` is identity only and is not ordered.
    """

    def direct(self, goals: MessageDirections[Message]) -> None:
        self.task.direct(goals, self)

    def compact_text(self) -> str:
        when = time.strftime("%H:%M", time.localtime(self.timestamp))
        role = " (human)" if self.sender_role.declared_name == "user" else ""
        header = f"{self.reference.name} · {self.sender}{role} -> {self.target} · {when}"
        if self.answers:
            header += " · re:" + ",".join(ref.name for ref in self.answers)
        return f"{header}\n{self.body}"

    task: Annotated[
        TaskAttachment, WireOmitDefault(), WireOrder(12)
    ] = field(default_factory=NoTaskAttachment)
    report: Annotated[
        ReportEvidence, WireOmitDefault(), WireOrder(13), Column(nullable=True)
    ] = NoChangeReport()
    answers: Annotated[
        tuple[MessageReference, ...], WireOmitDefault(), WireOrder(14)
    ] = ()

    def require_answers(self, db: sqlite3.Connection) -> None:
        """Validate public references once, before appending their sequence-only projection."""
        from agent_comms.messaging.bus_tables import MessageIdentitySource

        MessageIdentitySource.require_references(db, self.answers)

    @classmethod
    def from_message(cls, message: Message, **capabilities: object) -> Self:
        return FieldCodec.construct(cls, {
            **{item.name: getattr(message, item.name) for item in fields(message)
               if item.name in {target.name for target in fields(cls)}},
            **capabilities,
        })

    @property
    def message(self) -> Self:
        return self

    @classmethod
    def envelope_type(cls) -> builtins.type[Message]:
        """The public message declaration this class's values carry."""
        return Message

    @property
    def envelope(self) -> Message:
        return self

    def require_envelope(self) -> None:
        pass

    def messages(self) -> tuple[Self, ...]:
        return (self,)

    @property
    def text_size(self) -> int:
        return len(self.body)

    @property
    def publication_snapshot(self) -> Message:
        """Frozen publication content before independently owned delivery enrichment.

        Sequence, role, resolved mentions and claim evidence are assigned by the
        bus. Their declarations exclude them from publication content identity;
        all other declared fields participate in the Message value comparison.
        This is an in-memory snapshot, never a different wire representation.
        """
        return replace(
            self,
            **{
                plan.name: plan.declared.default
                for plan in FieldCodec.field_plans(type(self))
                if plan.setting(PublicationExclude, False)
            },
        )

    @property
    def category(self) -> type[MessageCategory]:
        """The filter category this message files under, answered by what it carries."""
        return self.task.category(self.role.category)

    def require_task_publication(self, sender, snapshot, original_source) -> None:
        self.task.require_target(self.target, snapshot)
        self.task.require_publication(sender, snapshot, original_source)

    @property
    def history_snapshot(self) -> Message:
        """Retain display facts, never another root's resource-claim authority."""
        return self

    def require_claim_transition(self) -> ClaimTransition:
        raise RelationViolationError("Message has no claim transition")

    def user_task_facts(self):
        return self.sender_role.user_task_facts(self)

    def retained_task_facts(self):
        source = Message.from_message(self)
        yield from source.user_task_facts()
        yield from self.task.retained_task_facts(source)

    def default_user_source_fact(self) -> ExactTaskFact:
        """The user-source fact a USER message produces when its task has no override."""
        return UserSourceTaskFact(self)

    def __post_init__(self) -> None:
        if not self.sender:
            raise RelationViolationError("Message sender cannot be empty.")
        if not self.target:
            raise RelationViolationError("Message target cannot be empty.")
        if not self.body:
            raise ValueError("Message body cannot be empty.")
        self.task.require_sender(self.sender)
        if any(
            not (0 <= mention.start < mention.end <= len(self.body))
            or self.body[mention.start] != "@"
            for mention in self.mentions
        ):
            raise ValueError("Mention ranges must identify text in the message body.")
        CommandTarget.named(self.target).validate(self)

    def addressed_threads(self) -> frozenset[str]:
        """The threads this message speaks to: its direct recipient, and everyone it @mentions."""
        return frozenset((*CommandTarget.named(self.target).direct_names,
                          *(mention.thread for mention in self.mentions)))

    @property
    def view_cursor(self) -> PageCursor:
        return LiveCursor(self.seq)

    @property
    def view_key(self) -> tuple[str, int]:
        return "", self.seq

    @property
    def view_order(self) -> tuple[int, int, int]:
        return 1, 0, self.seq

    @projected(view=WireExclude, name="id")
    def message_id(self) -> MessageId:
        try:
            return self.__dict__["_message_id"]
        except KeyError:
            minted = MessageId.mint(f"{self.sender}:{self.target}:{self.timestamp}:{self.body}")
            self.__dict__["_message_id"] = minted
            return minted

    @property
    def history_source(self) -> MessageHistory:
        """A live message was recorded by no attached history."""
        return NO_HISTORY_SOURCE

    @property
    def display_metadata(self) -> dict:
        """Live messages carry no historical provenance decoration."""
        return {}

    def with_page_sources(self, sources: Mapping[HistorySourceKey, MessageHistory]) -> Self:
        """This message holding the attached source its page lists; a live message names none."""
        return self

    def live_references(self) -> tuple[MessageReference, ...]:
        """The references the live bus reads this message by, its files included."""
        return (self.reference,)

    @classmethod
    def stored_wire_query(cls, db: sqlite3.Connection, identity: type[TypedTable]) -> str:
        """Project the public envelope from its declared stored fields, not domain objects."""
        tables = cls.tables()
        stored = {name: table for table in tables for name in table.column_projection()}
        pieces = [stored[plan.name].wire_record(db, plan)
                  for plan in FieldCodec.recorded_field_plans(cls)]
        identity_key = cls.message_id.wire_name
        pieces.append("json_object('" + identity_key + "', " + identity.qualified("message_id") + ")")
        fragments = " UNION ALL ".join(f"SELECT substr(({piece}), 2, length(({piece})) - 2) AS body"
                                       for piece in pieces)
        wire = "'{' || COALESCE((SELECT group_concat(NULLIF(body, ''), ',') FROM (" + fragments + ")), '') || '}'"
        columns = ", ".join(f'{table.qualified(name)} AS "{name}"'
                            for name, table in stored.items())
        joins = " ".join(table.join_to(BusRow) for table in (*tables, identity))
        extra = tuple(name for name in identity.column_projection() if name not in stored)
        identity_columns = ', '.join(f'{identity.qualified(name)} AS "{name}"' for name in extra)
        return (f'SELECT {columns}, {identity_columns}, {wire} AS wire '
                f'FROM "{BusRow.declared_name}" {joins}')

    def to_wire(self) -> dict:
        return {"seq": self.seq, "id": str(self.message_id), **FieldCodec.encode(self.envelope)}

    @classmethod
    def from_wire(cls, data: object) -> Message:
        # Content identity is derived from the declared message fields.
        plan = FieldCodec.field_plan(Message, 'type')
        kind = cast(builtins.type[MessageKind], plan.value.decode(plan.raw(data)))
        # The field decoder has already required a record; do not validate/copy it again.
        return kind.decode_message({"ts": 0.0, **cast(Mapping[str, object], data)})

    def awaits_answer_from(self, recipient: ThreadTarget) -> bool:
        """The original message owns whether this named recipient owes its sender an answer."""
        return (self.sender == recipient.name or self.target == recipient.name
                or self.role.response_policy(self).awaits_answer_for(self, recipient.name))

    def response_eligibility(
        self, audience: Sequence[str], *, aliases: Mapping[str, str] = NO_ALIASES
    ) -> ResponseEligibility:
        """Resolve channel responders from canonical audience identities.

        Mention identities were canonicalized when the message was committed.
        The audience remains authoritative for membership, so a valid mention
        outside the channel cannot acquire delivery by being named.
        """
        policy = self.role.response_policy(self)
        return ResponseEligibility(
            policy, policy.recipients(self, audience, aliases=aliases),
            policy.required_responders(self, audience, aliases=aliases),
        )

    @property
    def exact_reply_target(self) -> str:
        """The exact response destination owned by this opening message."""
        return CommandTarget.named(self.target).reply_target(self.sender)

    def allows_automatic_reply_task(self) -> bool:
        return bool(self.task.automatic_reply_items())

    def task_wake_guidance(self, default: str) -> str:
        return self.task.wake_guidance(default)

    def type_automatic_reply_targets(self) -> tuple[str, ...]:
        if not self.type.allows_automatic_reply(self):
            return ()
        return CommandTarget.named(self.target).automatic_reply_targets(self.sender)

    def automatic_reply_targets(self) -> tuple[str, ...]:
        """An owed answer uses the destination's existing automatic-reply route."""
        return self.task.automatic_reply_targets(self)

    def opening_references(self, recipient: str) -> tuple[MessageReference, ...]:
        """A confirmed delivery may open its intended reader's turn without owing a reply."""
        return ((self.reference,)
                if self.role.response_policy(self).starts_turn_for(self, recipient) else ())

    @property
    def autonomous(self) -> bool:
        return False

    @property
    def separate_turn(self) -> bool:
        return self.role.response_policy(self).separate_turn

    @property
    def batch_target(self) -> str:
        return self.exact_reply_target

    def bus_keys(self, owner: ThreadCreationSource) -> tuple[InputKey, ...]:
        return (self.bus_key(owner),)

    @property
    def reply_target(self) -> str | None:
        """An external sender may receive an automatic live reply."""
        return self.sender_role.reply_target(self)


class CarriesEnvelope(Message):
    """A message carrying extra capabilities exposes only its declared public envelope."""

    @property
    def envelope(self) -> Message:
        return self.envelope_type().from_message(self)

    def require_envelope(self) -> None:
        raise TypeError(f"{type(self).__name__} is a record; pass its envelope")


@dataclass_transform(frozen_default=True, kw_only_default=True)
class BusRecord(CarriesEnvelope, DeclaredFamily, affix="Record"):
    """Every record declaration owns its frozen value and derived tables."""

    @ClassFact
    def writes(cls) -> tuple[type[ProducedRow], ...]:
        from agent_comms.messaging.bus_route_counts import BusRouteCounts, BusRouteKeys
        from agent_comms.messaging.bus_tables import AnsweredSource, MessageIdentitySource
        # Task rows are written by the record that carries the task, so the record kinds own
        # them too: that is what lets a carry replay old records into a new task row.
        return tuple(dict.fromkeys((
            BusActivityIndex, BusDisplayIndex, BusRouteCounts, BusRouteKeys,
            MessageIdentitySource, AnsweredSource,
            *(row for task in TaskAttachment.members_with(TaskAttachment)
              for owner in task.writer_declarations() for row in owner.writes),
        )))

    def projections(self):
        from agent_comms.messaging.bus_tables import AnsweredSource, MessageIdentitySource

        yield from super().projections()
        yield BusActivityIndex.from_message(self, target=self.target)
        participants = {self.sender, *self.addressed_threads()}
        for participant in participants:
            yield BusDisplayIndex.from_message(self, participant=participant)
        yield from self.type.route_rows(self)
        yield MessageIdentitySource(self.seq, self.message_id, self.sender)
        for original in self.answers:
            yield AnsweredSource(original.seq, self.seq)
        yield from self.task.projections(self)


    @property
    def history_record(self) -> BusRecord:
        """What a copied history appends: display facts, never another root's claims."""
        return PublicRecord.from_message(self.history_snapshot)

    def append_to(self, db: sqlite3.Connection, seq: int) -> int:
        """The caller's transaction owns the sequence, including preserved history."""
        self.require_answers(db)
        BusRow.insert_values(db, seq=seq, kind=type(self), at=time.time())
        stored = replace(self, seq=seq)
        for row in stored.rows():
            row.insert(db)
        stored.project_into(db, StoredHolders())
        return stored.seq

    @property
    def publication_snapshot(self) -> Message:
        """Delivery capabilities are not message content in a publication intent."""
        return Message.from_message(self).publication_snapshot

    @classmethod
    def envelope_type(cls) -> builtins.type[Message]:
        """A record carries the envelope of the message declaration after it in the MRO."""
        return super().envelope_type()

    def __init_subclass__(cls) -> None:
        super().__init_subclass__()
        dataclass(cls, frozen=True, kw_only=True)
        cls.tables()


class CommittedMessageError(RuntimeError):
    """The message was sent; signalling or connection retirement then failed."""

    def __init__(self, record: BusRecord) -> None:
        self.record = record
        super().__init__(
            f"Message {record.seq}/{record.message_id} was sent, but write completion failed."
        )


@dataclass(frozen=True)
class StoredWireMessage:
    """One public envelope as its stored wire text, read on a held SQLite snapshot."""

    seq: int
    timestamp: float
    wire: str


@dataclass(frozen=True)
class StoredWireHistory(InterruptibleRead):
    """A captured public-envelope query; cursors stream and retire with the read."""

    db: sqlite3.Connection
    query: str
    parameters: tuple[object, ...]

    @contextmanager
    def interruptible(self, stopped: Callable[[], bool]) -> Iterator[None]:
        """SQLite checks `stopped` every thousand steps of this read's query."""
        self.db.set_progress_handler(stopped, 1000)
        try:
            yield
        finally:
            self.db.set_progress_handler(None, 0)

    def rows(self) -> Iterator[StoredWireMessage]:
        with closing(self.db.execute(
            f"SELECT seq, timestamp, wire FROM ({self.query}) ORDER BY seq", self.parameters,
        )) as cursor:
            for row in cursor:
                yield StoredWireMessage(*row)

    def messages(self) -> Iterator[Message]:
        """The selected rows' public messages, decoded once from their capability tables."""
        with closing(self.db.execute(
            f"SELECT seq FROM ({self.query}) ORDER BY seq", self.parameters,
        )) as cursor:
            yield from BusCapability.public_messages(
                self.db, (FieldCodec.decode(int, seq) for seq, in cursor))


class PublicRecord(BusRecord):
    sender_lookup: ClassVar[PublicSender] = PublicSender()


@dataclass(frozen=True, kw_only=True)
class Claimed(ClaimProducer, BusCapability):
    """The transition attesting this row, stored in its append transaction."""

    claim_transition: Annotated[ClaimTransition, WireOrder(11)]

    def require_claim_transition(self) -> ClaimTransition:
        return self.claim_transition

    def project_into(self, db: sqlite3.Connection, holders: ClaimHolders) -> None:
        """Append and the shared derived rebuild replay this same original transition."""
        super().project_into(db, holders)
        holders.project(db, self.claim_transition)


@dataclass(frozen=True, kw_only=True)
class ClaimMessage(Claimed, Message):
    """A claimed message binds its transition to its public envelope identity."""

    @classmethod
    def envelope_type(cls) -> builtins.type[Message]:
        return ClaimMessage

    @classmethod
    def of(cls, message: Message, transition: ClaimTransition) -> Self:
        return cls.from_message(message, claim_transition=transition)

    def __post_init__(self) -> None:
        super().__post_init__()
        transition = self.claim_transition
        if (transition.owner != self.sender or transition.seq != self.seq
                or transition.message_id != self.message_id):
            raise RelationViolationError('Claim transition does not bind this message.')

    @property
    def history_snapshot(self) -> Message:
        """A copied history keeps the envelope's display facts and drops its claim."""
        return Message.from_message(self, type=ClaimHistoryKind)

    def retained_task_facts(self) -> Iterator[ExactTaskFact]:
        yield from super().retained_task_facts()
        yield ClaimTaskFact(ClaimMessage.of(self, self.claim_transition))


@dataclass(frozen=True)
class UserSourceTaskFact(SingleSourceTaskFact):
    source: Message

    def __post_init__(self) -> None:
        self.source.sender_role.require_user(
            RelationViolationError("A peer message is not an original user source")
        )


@dataclass(frozen=True)
class ClaimTaskFact(SingleSourceTaskFact):
    source: ClaimMessage

    def __post_init__(self) -> None:
        self.source.require_claim_transition()
