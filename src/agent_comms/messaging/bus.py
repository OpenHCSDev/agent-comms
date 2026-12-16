"""Append-only database history and capability-declared record queries."""

from __future__ import annotations

import sqlite3
import threading
from collections import OrderedDict
from collections.abc import Callable, Generator, Iterable, Iterator, Mapping
from contextlib import ExitStack, closing, contextmanager
from dataclasses import dataclass, field, replace
from itertools import islice
from pathlib import Path
from typing import ClassVar, Self

from agent_comms.errors import RelationViolationError, UnclaimedError
from agent_comms.execution.build_observation import FileIdentity
from agent_comms.messaging.claim_registry_read import ClaimRegistryRead
from agent_comms.registry.presence_reads import PresenceThread
from agent_comms.registry.registry_names import RegistryNames
from agent_comms.registry.thread_identity_source import ThreadIdentitySource
from agent_comms.messaging.activity_clocks import ActivityClocks
from agent_comms.messaging.bus_activity_index import BusActivityIndex
from agent_comms.messaging.bus_publication import Delivered, KeyedPublication
from agent_comms.messaging.bus_tables import (
    AnsweredSource,
    BusSchema,
    DirectReplySource,
    MessageIdentitySource,
    ParticipantSource,
    ReceivedSource,
    RecipientReply,
    RecordedAnswers,
    SentSource,
)
from agent_comms.messaging.channel_targets import NamedTarget
from agent_comms.messaging.unread_query_source import NO_UNREAD_SELECTION, UnreadQuerySource
from agent_comms.messaging.envelope_claim_transitions import (
    ClaimOwner,
    ClaimProjection,
    ClaimTransition,
    RecordedScope,
    ResourceClaim,
)
from agent_comms.messaging.message_reads import (
    ConversationRead,
    MessageIdentityRead,
    MessageReferencesRead,
)
from agent_comms.messaging.message_reference import MessageReference
from agent_comms.messaging.messages import (
    Addressed,
    BusCapability,
    BusRecord,
    BusRow,
    Claimed,
    ClaimMessage,
    ClaimOperations,
    CommittedMessageError,
    HeldResources,
    Message,
    MessageInput,
    MessageKind,
    PublicRecord,
    StoredWireHistory,
)
from agent_comms.messaging.message_reads import MessageWriter, RecordBuilder
from agent_comms.messaging.read_basis import (
    RepliesDisplayScope,
    UnreadQuery,
    execute_unread_queries,
)
from agent_comms.messaging.watched import Watched
from agent_comms.nominal.field_codec import ClaimId, FieldCodec, MessageId, ThreadLookup
from agent_comms.storage.file_observation import FileRevision
from agent_comms.storage.locked_store import (
    BusStoreFile,
    CompleteInputReader,
    FileStore,
    OpenSQLiteReadConnection,
    SQLiteReader,
    StoreCommittedError,
)
from agent_comms.storage.private_path import PresentPath
from agent_comms.storage.store_files import DEFAULT_STORE_CONTENTION
from agent_comms.storage.typed_table import (
    CarriedWriter,
    PracticeRebuild,
    ReconciledFile,
    SchemaRebuild,
    SQLiteDatabase,
    WalStore,
)
from contextlib import AbstractContextManager
from agent_comms.messaging.bus_tables import BusRecipientRouteCounts
from agent_comms.messaging.bus_route_counts import BusRouteCounts
from agent_comms.messaging.bus_route_counts import BusRouteKeys
from agent_comms.messaging.routing import DeliveryScope
from agent_comms.messaging.bus_route_counts import HeldUnseenCounts
from agent_comms.messaging.page_traversal import PageTraversal
from agent_comms.messaging.read_basis import ReadCursor
from agent_comms.messaging.bus_route_counts import RouteInputs
from agent_comms.messaging.bus_route_counts import RouteUnread
from agent_comms.storage.typed_table import TypedRow
from agent_comms.messaging.bus_route_counts import UnseenDelivery
from abc import abstractmethod
import json


class ClaimRecord(PublicRecord, ClaimMessage):
    pass


class PrivateRecord(Delivered):
    pass


class KeyedPrivateRecord(PrivateRecord, KeyedPublication):
    pass


@dataclass(frozen=True, slots=True)
class AddressedEventSource:
    """One addressed event's ordered bus identity and its source-supplied time."""

    seq: int
    timestamp: float


@dataclass(frozen=True)
class AddressedRow(Addressed, BusRow, declared_name=None):
    """A read-only join of the declared address and sequence; never another table."""

    @classmethod
    def matching(
        cls, db: sqlite3.Connection, predicate: str, parameters: tuple[object, ...],
    ) -> list[Self]:
        addresses = Addressed.table
        return cls.read(db.execute(
            f'SELECT {Addressed._select_list(addresses)}, {BusRow._select_list(BusRow)} '
            f'FROM "{addresses.declared_name}" '
            f'JOIN "{BusRow.declared_name}" USING(seq) '
            f'WHERE {addresses._sql(predicate)}', parameters))


    @classmethod
    def latest(
        cls, db: sqlite3.Connection, senders: frozenset[str], targets: frozenset[str],
    ) -> tuple[Message, ...]:
        """The newest message between any sender and any target: one covering-index query
        over the whole selection; an empty selection stays empty."""
        positions = db.execute(
            f'SELECT seq FROM "{Addressed.table.declared_name}" WHERE seq = ('
            f'SELECT MAX(seq) FROM "{Addressed.table.declared_name}" '
            f'WHERE sender IN ({", ".join("?" * len(senders))}) '
            f'AND target IN ({", ".join("?" * len(targets))}))',
            (*senders, *targets))
        return BusCapability.at_sequences(db, tuple(FieldCodec.decode(int, seq) for seq, in positions))

    @classmethod
    def latest_sources(
        cls, db: sqlite3.Connection, senders: frozenset[str], targets: frozenset[str],
    ) -> dict[str, AddressedEventSource]:
        """The greatest bus position and its original time for every target in one cut."""
        if not senders or not targets:
            return {}
        addresses = Addressed.table
        inputs = MessageInput.table
        target = addresses._sql("{target}")
        sender = addresses._sql("{sender}")
        sequence = addresses._sql("{seq}")
        timestamp = inputs._sql("{timestamp}")
        rows = db.execute(
            f'SELECT selected.{target}, selected.{sequence}, message.{timestamp} '
            f'FROM "{addresses.declared_name}" selected '
            f'JOIN "{inputs.declared_name}" message USING({sequence}) '
            f'JOIN (SELECT {target}, MAX({sequence}) AS {sequence} '
            f'FROM "{addresses.declared_name}" '
            f'WHERE {sender} IN ({", ".join("?" * len(senders))}) '
            f'AND {target} IN ({", ".join("?" * len(targets))}) '
            f'GROUP BY {target}) latest USING({target}, {sequence})',
            (*senders, *targets),
        )
        return {
            FieldCodec.decode(str, target): AddressedEventSource(
                FieldCodec.decode(int, seq), FieldCodec.decode(float, at),
            )
            for target, seq, at in rows
        }


@dataclass(frozen=True)
class DisplayUnread:
    """Unread counts keyed by the query that counted them, through one bus revision. A query
    seen before counts only the rows appended since; a query never seen counts its whole
    interval; a query no longer selected is dropped."""

    through: int = -1
    counted: Mapping[UnreadQuery, int] = field(default_factory=dict)
    selection: UnreadQuerySource = field(default=NO_UNREAD_SELECTION, compare=False)

    @property
    def counts(self) -> dict[str, int]:
        return {query.channel: count for query, count in self.counted.items()}

    def matches_cut(self, through: int, selection: UnreadQuerySource) -> bool:
        return through == self.through and selection == self.selection

    def advanced(self, source: BusReader, selection: UnreadQuerySource) -> DisplayUnread:
        through = source.revision()
        if self.matches_cut(through, selection):
            return self
        queries = selection.queries()
        if through == self.through and tuple(self.counted) == queries:
            return DisplayUnread(through, self.counted, selection)
        earlier = {query.counting: query for query in self.counted}
        kept = {query: query for query in queries if query in self.counted}
        moved = {query: (earlier[query.counting], parts) for query in queries
                 if query not in kept and query.counting in earlier
                 and (parts := query.moved(earlier[query.counting]))}
        progressed = (*kept, *(previous for previous, _ in moved.values()))
        appended = source.count_unread(
            progressed if through != self.through else (), through=through, after=self.through)
        corrections = source.count_unread(
            tuple(part for _, parts in moved.values() for part in parts), through=through)
        fresh = source.count_unread(
            tuple(query for query in queries if query not in kept and query not in moved),
            through=through)
        counted = {
            **fresh,
            **{query: self.counted[query] + appended.get(query, 0) for query in kept},
            **{query: self.counted[previous] + appended.get(previous, 0)
               - corrections[before] + corrections[after]
               for query, (previous, (before, after)) in moved.items()},
        }
        return DisplayUnread(through, {query: counted[query] for query in queries}, selection)


class DecodedRecords(OpenSQLiteReadConnection):
    """One bus file's records as this process decoded them, on a handle that keeps the file.

    A deleted file's inode goes to the next file created. Kept by device, inode and sequence
    alone, a deleted bus's records answered for the bus that got its inode: the new root read
    another root's message at the same sequence, with that root's recipients. While this
    handle is open no other file has the inode, and a handle that no longer serves the path
    is retired with its records.
    """

    limit: ClassVar[int] = 4096
    held: ClassVar[dict[Path, DecodedRecords]] = {}
    opening: ClassVar[threading.Lock] = threading.Lock()

    def __init__(self, path: Path, revision: FileRevision) -> None:
        super().__init__(Bus(path), revision, DEFAULT_STORE_CONTENTION)
        self.records: OrderedDict[int, BusRecord] = OrderedDict()
        self._lock = threading.Lock()

    def fetch(
        self,
        sequences: tuple[int, ...],
        load: Callable[[tuple[int, ...]], Iterable[tuple[int, BusRecord]]],
    ) -> dict[int, BusRecord]:
        """Return requested records without racing concurrent readers or evicting hits before return."""
        found: dict[int, BusRecord] = {}
        missing: list[int] = []
        seen_missing: set[int] = set()
        with self._lock:
            for seq in sequences:
                record = self.records.get(seq)
                if record is not None:
                    self.records.move_to_end(seq)
                    found[seq] = record
                elif seq not in seen_missing:
                    seen_missing.add(seq)
                    missing.append(seq)
        if not missing:
            return found
        loaded = tuple(load(tuple(missing)))
        with self._lock:
            for seq, record in loaded:
                self.records[seq] = record
                self.records.move_to_end(seq)
                found[seq] = record
            while len(self.records) > self.limit:
                self.records.popitem(last=False)
        return found

    @classmethod
    def of(cls, path: Path) -> DecodedRecords:
        revision = FileRevision.capture(path)
        with cls.opening:
            current = cls.held.get(path)
            if current is None or not current.serves(revision):
                for gone in [known for known in cls.held if known == path or not known.exists()]:
                    cls.held.pop(gone).retire()
                current = cls.held[path] = cls(path, revision)
        return current


class BusReader(
    ConversationRead[Delivered],
    MessageReferencesRead[Message],
    MessageIdentityRead,
):
    """One query implementation for individual reads and a held read snapshot."""

    def answering(self, references: tuple[MessageReference, ...], route: NamedTarget,
                  snapshot: RegistryNames[ThreadIdentitySource]) -> tuple[MessageReference, ...]:
        """Select answer links on this reader's own connection."""
        with self.observing() as connection:
            return MessageIdentitySource.answering(connection, references, route, snapshot)

    @contextmanager
    def reading(self) -> Iterator[BusSnapshot]:
        """Keep queries and their physical identity on one held snapshot."""
        with self.observing() as db:
            yield BusSnapshot.from_connection(db)

    def contains_message_identity(self, sender: str, message_id: MessageId) -> bool:
        with self.observing() as db:
            return MessageIdentitySource.exists(db, sender=sender, message_id=message_id)

    def revision(self) -> int:
        with self.observing() as db:
            return BusRow.last_seq(db)

    def activity_clocks(self) -> ActivityClocks:
        with self.observing() as db:
            return BusActivityIndex.clocks(db)

    def channel_clocks(self, target: str) -> ActivityClocks:
        with self.observing() as db:
            return BusActivityIndex.clocks_of(db, target)

    def claim_projection(self) -> ClaimProjection:
        with self.observing() as db:
            return HeldResources.all_claims(db)

    def resource_owner(self, resource: str) -> ResourceClaim:
        with self.observing() as db:
            return HeldResources.owner_for(db, resource)

    def claim_operation_used(self, operation_id: ClaimId) -> bool:
        with self.observing() as db:
            return ClaimOperations.exists(db, where='{operation_id} = ?', parameters=(operation_id,))

    def claim(self, seq: int) -> ClaimTransition:
        """Read attestation from the row's capability, never a retained-history floor."""
        with self.observing() as db:
            rows = Claimed.read(db.execute(
                f'SELECT {Claimed._select_list(Claimed.table)} '
                f'FROM "{Claimed.table.declared_name}" WHERE seq=?', (seq,)))
            if not rows:
                raise UnclaimedError(seq)
            return rows[0].claim_transition

    def _at_sequences(
        self, db: sqlite3.Connection, sequences: tuple[int, ...],
    ) -> tuple[BusRecord, ...]:
        """Read immutable committed records through this process's per-file decoded cache."""
        if not sequences:
            return ()
        found = DecodedRecords.of(self.path).fetch(
            sequences,
            lambda missing: zip(missing, BusCapability.at_sequences(db, missing), strict=True),
        )
        return tuple(found[seq] for seq in sequences)

    def records(self, sequences: Iterable[int]) -> tuple[BusRecord, ...]:
        """These records in order from one joined read, never one query per table per row.

        Every capability row is keyed by the sequence it was appended with, so a stored record
        never changes; each process decodes it once per bus file. A channel message reaches
        every native session in the worker, and each decoded the same records again."""
        wanted = tuple(sequences)
        if not wanted:
            return ()
        with self.observing() as db:
            header = BusRow.qualified("seq")
            found = DecodedRecords.of(self.path).fetch(
                wanted,
                lambda missing: (
                    (row.seq, record)
                    for row, record in BusCapability.stored_records(
                        db, f"{header} IN ({','.join('?' for _ in missing)})", missing,
                    )
                ),
            )
            return tuple(found[seq] for seq in wanted if seq in found)

    def lookup(self, seq: int) -> BusRecord:
        for record in self.records((seq,)):
            return record
        raise RelationViolationError(f"Unknown bus sequence: {seq}")

    def deliveries_at(self, sequences: Iterable[int]) -> tuple[Delivered, ...]:
        """A public history row cannot stand in for a frozen delivery."""
        return tuple(self.frozen_delivery(record) for record in self.records(sequences))

    @staticmethod
    def frozen_delivery(record: BusRecord) -> Delivered:
        for delivery in record.deliveries():
            return delivery
        raise RelationViolationError("Bus sequence has no frozen delivery")

    def delivery(self, seq: int) -> Delivered:
        return self.frozen_delivery(self.lookup(seq))

    def message_reference(self, message_id: MessageId) -> MessageReference:
        """Resolve one content identity; absent or ambiguous identities are refused."""
        with self.observing() as db:
            identity = MessageIdentitySource.require(db, message_id=message_id)
            return MessageReference(identity.seq, identity.message_id)

    def lookup_message(self, message_id: MessageId) -> BusRecord:
        with self.reading() as source:
            return source.lookup(source.message_reference(message_id).seq)

    def keyed_messages(self, publication_key: str) -> tuple[BusRecord, ...]:
        """Read at most the one original bound to this publication key."""
        with self.observing() as db:
            return self._at_sequences(
                db, tuple(KeyedPublication.publication_sequences(db, publication_key)))

    def page(self, before: int, limit: int) -> tuple[BusRecord, ...]:
        with self.observing() as db:
            return self._at_sequences(db, tuple(row.seq for row in BusRow.select(
                db, where="{seq} < ?", parameters=(before,),
                order_by=("seq",), descending=True, limit=limit)))

    @contextmanager
    def stored_message_history(
        self, predicate: str = "1", parameters: tuple[object, ...] = (),
        *, through: int,
    ) -> Iterator[StoredWireHistory]:
        """The public history selected on one read snapshot; each format reads its own rows."""
        with self.observing() as db:
            rendered = MessageInput.render(predicate)
            query = Message.stored_wire_query(db, MessageIdentitySource)
            query = (f'SELECT seq, timestamp, wire FROM ({query}) '
                     f'WHERE seq <= ? AND ({rendered})')
            yield StoredWireHistory(db, query, (through, *parameters))

    def message_history(self) -> Iterator[Message]:
        """Public bulk export, paged within one committed SQLite snapshot."""
        with self.observing() as db:
            yield from BusCapability.public_messages(
                db, (row.seq for row in BusRow.stream(db, order_by=("seq",))))

    def since(self, after: int, limit: int) -> tuple[BusRecord, ...]:
        """One ascending keyset page after the last scanned bus sequence."""
        with self.observing() as db:
            return self._at_sequences(db, tuple(row.seq for row in BusRow.select(
                db, where="{seq} > ?", parameters=(after,),
                order_by=("seq",), limit=limit)))

    def inbox(self, target: str, after: int, limit: int) -> tuple[BusRecord, ...]:
        with self.observing() as db:
            rows = db.execute(
                f'SELECT seq FROM "{Addressed.table.declared_name}" '
                'WHERE target=? AND seq>? ORDER BY seq LIMIT ?', (target, after, limit))
            return self._at_sequences(db, tuple(row[0] for row in rows))

    def _scoped_sequences(
        self, db: sqlite3.Connection, predicate: str, parameters: tuple[object, ...], *,
        lower: int = 0, upper: int | None = None, descending: bool = False,
        limit: int = 100, kinds: tuple[type[MessageKind], ...] = (),
    ) -> tuple[int, ...]:
        rendered = MessageInput.render(predicate)
        upper = BusRow.last_seq(db) + 1 if upper is None else upper
        order = "DESC" if descending else "ASC"
        members = ""
        if kinds:
            members = MessageInput.render(' AND {type} IN (') + ','.join('?' for _ in kinds) + ')'
        rows = db.execute(
            f'SELECT seq FROM "{Addressed.table.declared_name}" '
            f'JOIN "{MessageInput.table.declared_name}" USING(seq) '
            f'WHERE ({rendered}) AND seq > ? AND seq < ?{members} '
            f'ORDER BY seq {order} LIMIT ?',
            (*parameters, lower, upper, *(kind.declared_name for kind in kinds), limit),
        )
        return tuple(row[0] for row in rows)

    def scoped_sequences(
        self, predicate: str, parameters: tuple[object, ...], *, lower: int = 0,
        upper: int | None = None, descending: bool = False, limit: int = 100,
        kinds: tuple[type[MessageKind], ...] = (),
    ) -> tuple[int, ...]:
        """Matching sequences in display order without decoding capability rows."""
        with self.observing() as db:
            return self._scoped_sequences(
                db, predicate, parameters, lower=lower, upper=upper,
                descending=descending, limit=limit, kinds=kinds,
            )

    def scoped_page(
        self, predicate: str, parameters: tuple[object, ...], *, lower: int = 0,
        upper: int | None = None, descending: bool = False, limit: int = 100,
        kinds: tuple[type[MessageKind], ...] = (),
    ) -> tuple[Message, ...]:
        """A captured display scope narrows the addressed table before decoding."""
        with self.observing() as db:
            return self._at_sequences(db, self._scoped_sequences(
                db, predicate, parameters, lower=lower, upper=upper,
                descending=descending, limit=limit, kinds=kinds,
            ))

    def scoped_window(
        self, predicate: str, parameters: tuple[object, ...], *, lower: int = 0,
        upper: int | None = None, descending: bool = False, limit: int = 100,
        kinds: tuple[type[MessageKind], ...] = (),
    ) -> tuple[tuple[Message, ...], bool]:
        """Decode at most ``limit`` matching records while probing ``limit + 1`` for continuation."""
        with self.observing() as db:
            sequences = self._scoped_sequences(
                db, predicate, parameters, lower=lower, upper=upper,
                descending=descending, limit=limit + 1, kinds=kinds,
            )
            more = len(sequences) > limit
            return self._at_sequences(db, sequences[:limit]), more

    def newest_per_conversation(
        self, predicate: str, parameters: tuple[object, ...], *, after: int, through: int,
    ) -> tuple[BusRecord, ...]:
        """The newest matching record of each addressed conversation inside one sequence window,
        oldest first: one row per conversation is read, never the window."""
        with self.observing() as db:
            rendered = MessageInput.render(predicate)
            rows = db.execute(
                f'SELECT MAX(seq) FROM "{Addressed.table.declared_name}" '
                f'JOIN "{MessageInput.table.declared_name}" USING(seq) '
                f'WHERE ({rendered}) AND seq > ? AND seq <= ? '
                f'GROUP BY sender, target ORDER BY MAX(seq) ASC',
                (*parameters, after, through),
            )
            return self._at_sequences(db, tuple(row[0] for row in rows))

    def _addressed_where(
        self, predicate: str, parameters: tuple[object, ...], through: int,
        *, select_expr: str, group_clause: str = "",
    ) -> list[AddressedRow]:
        with self.observing() as db:
            rendered = MessageInput.render(predicate)
            return AddressedRow.matching(
                db, (f'{{seq}} IN (SELECT {select_expr} FROM '
                     f'"{Addressed.table.declared_name}" '
                     f'JOIN "{MessageInput.table.declared_name}" USING(seq) '
                     f'WHERE ({rendered}) AND seq <= ?{group_clause})'),
                (*parameters, through),
            )

    def latest_conversations(
        self, predicate: str, parameters: tuple[object, ...], through: int,
    ) -> list[AddressedRow]:
        """One prefix per addressed conversation, without materializing its history."""
        return self._addressed_where(
            predicate, parameters, through, select_expr="MAX(seq)", group_clause=" GROUP BY sender, target"
        )

    def latest_addressed(
        self, senders: frozenset[str], targets: frozenset[str],
    ) -> tuple[Message, ...]:
        with self.observing() as db:
            return AddressedRow.latest(db, senders, targets)

    def latest_addressed_sources(
        self, senders: frozenset[str], targets: frozenset[str],
    ) -> dict[str, AddressedEventSource]:
        with self.observing() as db:
            return AddressedRow.latest_sources(db, senders, targets)

    def messages_for_references(
        self, references: Iterable[MessageReference],
    ) -> tuple[Message, ...]:
        references = tuple(references)
        reference_set = frozenset(references)
        with self.reading() as source:
            records = source.records(reference.seq for reference in references)
            messages = tuple(message for record in records for message in record.messages())
        return tuple(m for m in messages if m.reference in reference_set)

    def input_messages_for_references(
        self, references: Iterable[MessageReference],
    ) -> tuple[MessageInput, ...]:
        """The input facts of exactly these recorded messages, in order, duplicates kept,
        from one read cut; their attachments, reports and answers are never decoded."""
        references = tuple(references)
        with self.observing() as db:
            MessageIdentitySource.require_references(db, references)
            return tuple(MessageInput.read_from(db, reference.seq) for reference in references)

    def deliveries_for_references(
        self, references: Iterable[MessageReference],
    ) -> tuple[Delivered, ...]:
        return tuple(delivery for record in self.messages_for_references(references)
                     for delivery in record.deliveries())

    def _source_sequences(
        self, query: str, parameters: tuple[object, ...], *, after: int = 0,
        before: int | None = None, limit: int = 100, descending: bool = True,
        sequences: tuple[int, ...] = (),
    ) -> Generator[int]:
        """Stream selected frozen participant positions on the held snapshot."""
        with self.observing() as db:
            before = BusRow.last_seq(db) + 1 if before is None else before
            selected = ""
            if sequences:
                selected = " AND seq IN (" + ",".join("?" for _ in sequences) + ")"
            order = "DESC" if descending else "ASC"
            with closing(db.execute(
                f"SELECT seq FROM ({query}) WHERE seq > ? AND seq < ?{selected} "
                f"ORDER BY seq {order} LIMIT ?",
                (*parameters, after, before, *sequences, limit),
            )) as rows:
                for row in rows:
                    yield FieldCodec.decode(int, row[0])

    def conversation(
        self, lookup: ThreadLookup, *, after: int = 0, before: int | None = None, limit: int = 100,
        descending: bool = True, sequences: tuple[int, ...] = (),
    ) -> tuple[Delivered, ...]:
        with self.reading() as source:
            positions: set[int] = set()
            for participant in ParticipantSource.schema_rows():
                with closing(source._source_sequences(
                    *participant.query(lookup), after=after, before=before, descending=descending,
                    sequences=sequences, limit=limit,
                )) as selected:
                    positions.update(selected)
            return source.deliveries_at(islice(sorted(positions, reverse=descending), limit))

    def _deliveries_from(
        self, source_query: tuple[str, tuple[object, ...]], *,
        after: int = 0, before: int | None = None, limit: int = 100,
        descending: bool = True, sequences: tuple[int, ...] = (),
    ) -> tuple[Delivered, ...]:
        with self.reading() as source, closing(source._source_sequences(
            *source_query, after=after, before=before, descending=descending,
            sequences=sequences, limit=limit,
        )) as positions:
            return source.deliveries_at(positions)

    def sent(
        self, lookup: ThreadLookup, *, after: int = 0, before: int | None = None,
        limit: int = 100, descending: bool = True,
    ) -> tuple[Delivered, ...]:
        return self._deliveries_from(
            SentSource.query(lookup), after=after, before=before, descending=descending, limit=limit,
        )

    def received(
        self, lookup: ThreadLookup, *, after: int = 0, before: int | None = None, limit: int = 100,
        sender_lookups: tuple[ThreadLookup, ...] = (), descending: bool = True,
        sequences: tuple[int, ...] = (),
    ) -> tuple[Delivered, ...]:
        return self._deliveries_from(
            ReceivedSource.query(lookup, sender_lookups), after=after, before=before,
            descending=descending, sequences=sequences, limit=limit,
        )

    def direct_replies(
        self, lookup: ThreadLookup, *, after: int = 0, limit: int = 100,
        sender_lookups: tuple[ThreadLookup, ...] = (), descending: bool = True,
        sequences: tuple[int, ...] = (),
    ) -> tuple[Delivered, ...]:
        """Read the bounded append-time policy index before loading deliveries."""
        return self._deliveries_from(
            DirectReplySource.query(lookup, sender_lookups), after=after,
            descending=descending, sequences=sequences, limit=limit,
        )

    def unreceived(self, lookups: tuple[ThreadLookup, ...],
                   references: Iterable[MessageReference]) -> tuple[MessageReference, ...]:
        """The references outside every one of these participants' frozen delivery audiences."""
        with self.observing() as db:
            return tuple(reference for reference in references if not any(
                ReceivedSource.exists(db, where="{seq} = ?", parameters=(reference.seq,),
                                      lookup=lookup) for lookup in lookups))

    def unanswered_references(
        self, sequences: tuple[int, ...], answers: RecordedAnswers = RecordedAnswers(),
    ) -> tuple[MessageReference, ...]:
        with self.observing() as db:
            return AnsweredSource.unanswered_references(db, sequences, answers)

    def unanswered_page(
        self, scope: RepliesDisplayScope, *,
        since: float, before: float, upper: int, limit: int = 100,
        kinds: tuple[type[MessageKind], ...] = (),
    ) -> tuple[BusRecord, ...]:
        with self.observing() as db:
            return AnsweredSource.unanswered(
                db, scope, since, before, upper, limit, kinds,
            )

    def unanswered_for_debtors(
        self,
        debtors: tuple[tuple[str, tuple[str, ...]], ...],
        requesters: tuple[str, ...],
        *,
        since: float,
        before: float,
        upper: int,
        limit: int = 100,
        kinds: tuple[type[MessageKind], ...] = (),
    ) -> tuple[tuple[tuple[str, BusRecord], ...], bool]:
        with self.observing() as db:
            return AnsweredSource.unanswered_for_debtors(
                db, debtors, requesters, since, before, upper, limit, kinds,
            )

    def latest_reply(self, references: tuple[MessageReference, ...],
                     responders: frozenset[str]) -> tuple[BusRecord, ...]:
        with self.observing() as db:
            return AnsweredSource.latest_reply(db, tuple(reference.seq for reference in references), responders)

    def replies(self, references: tuple[MessageReference, ...]) -> tuple[BusRecord, ...]:
        with self.observing() as db:
            sequences = {row.seq for original in references
                         for row in AnsweredSource.select(db, original=original.seq)}
            return self._at_sequences(db, tuple(sorted(sequences)))

    def recipient_replies(
        self, keys: tuple[tuple[ThreadLookup, MessageReference], ...],
    ) -> tuple[RecipientReply, ...]:
        """Read only indexed evidence for each bounded original/frozen-recipient pair."""
        with self.observing() as db:
            return AnsweredSource.first_for_recipients(db, keys)

    def changed_names(self, after: int) -> frozenset[str]:
        with self.observing() as db:
            return frozenset(FieldCodec.decode(str, row[0]) for row in db.execute(
                f'SELECT sender FROM "{Addressed.table.declared_name}" WHERE seq>? UNION '
                f'SELECT target FROM "{Addressed.table.declared_name}" WHERE seq>?', (after, after),
            ))

    def display_unread(
        self, selection: UnreadQuerySource, *, through: int,
    ) -> DisplayUnread:
        """Count every selected scope's whole interval through one revision."""
        return DisplayUnread(through, self.count_unread(selection.queries(), through=through))

    def count_unread(
        self, queries: tuple[UnreadQuery, ...], *, through: int, after: int = -1,
    ) -> dict[UnreadQuery, int]:
        """Count each query's unread rows in (max(after, its lower bound), through]."""
        if not queries:
            return {}
        with self.observing() as db:
            return execute_unread_queries(
                db,
                queries,
                through=through,
                after=after,
                addressed=Addressed.table.declared_name,
                message_input=MessageInput.table.declared_name,
                render=MessageInput.render,
            )

    def selected_sequences(
        self, predicate: str, parameters: tuple[object, ...], through: int,
    ) -> list[AddressedRow]:
        """An explicit bulk read mark projects positions, not message bodies."""
        return self._addressed_where(predicate, parameters, through, select_expr="seq")

    @abstractmethod
    def observing(self) -> AbstractContextManager[sqlite3.Connection]:
        """Borrow one read snapshot through the reader's declared lifetime."""

    _route_sources = f'''arguments AS MATERIALIZED (
        SELECT ? AS targets,? AS recipients,? AS senders,? AS unrecorded,? AS through,? AS after,
            ? AS births,? AS aliases,? AS unaddressed,? AS addressed
    ), recipients AS MATERIALIZED (
        SELECT member.key,member.value
        FROM arguments,json_each(arguments.recipients) AS member
    ), births AS MATERIALIZED (
        SELECT member.key AS name,member.value AS since
        FROM arguments,json_each(arguments.births) AS member
    ), aliases AS MATERIALIZED (
        SELECT member.key AS name,member.value AS canonical
        FROM arguments,json_each(arguments.aliases) AS member
    ), unaddressed_since AS MATERIALIZED (
        SELECT member.key AS name,member.value AS since
        FROM arguments,json_each(arguments.unaddressed) AS member
    ), addressed_since AS MATERIALIZED (
        SELECT member.key AS name,member.value AS since
        FROM arguments,json_each(arguments.addressed) AS member
    ), actor_targets AS MATERIALIZED (
        SELECT owner.key AS actor,target.value AS target
        FROM arguments,json_each(arguments.targets) AS owner,json_each(owner.value) AS target
    ), request_targets AS MATERIALIZED (
        SELECT DISTINCT target FROM actor_targets
    ), sender_keys AS MATERIALIZED (
        SELECT sender.key AS sender,lookup.value AS sender_lookup,birth.since
        FROM arguments,json_each(arguments.senders) AS sender,json_each(sender.value) AS lookup
        JOIN births AS birth ON birth.name=sender.key
    ), unrecorded AS MATERIALIZED (
        SELECT target.target,source.value AS sender,
            (SELECT sender_lookup FROM "{BusRouteCounts.declared_name}" AS route
             WHERE route.target=target.target AND route.sender=source.value
                 AND route.seq<=(SELECT through FROM arguments) AND route.sender_lookup IS NOT NULL
             ORDER BY route.seq LIMIT 1) AS sender_lookup
        FROM request_targets AS target,arguments,json_each(arguments.unrecorded) AS source
    ), route_keys AS MATERIALIZED (
        SELECT route.target,route.sender,route.sender_lookup,sender.since
        FROM arguments
        CROSS JOIN sender_keys AS sender
        CROSS JOIN "{BusRouteKeys.declared_name}" AS route
            ON route.sender=sender.sender AND route.sender_lookup IS sender.sender_lookup
                AND route.first_seq<=arguments.through
        CROSS JOIN request_targets AS target ON target.target=route.target
        WHERE arguments.after=0 OR EXISTS (SELECT 1 FROM "{BusRouteCounts.declared_name}" AS row
            WHERE row.target=route.target AND row.sender=route.sender
                AND row.sender_lookup IS route.sender_lookup
                AND row.seq>arguments.after AND row.seq<=arguments.through)
        UNION ALL
        SELECT route.*,birth.since FROM unrecorded AS route
        JOIN births AS birth ON birth.name=route.sender WHERE route.sender_lookup IS NOT NULL
    ), route_since AS MATERIALIZED (
        SELECT target.actor,recipient.value AS recipient_lookup,
            route.target,route.sender,route.sender_lookup,
            max(route.since,unaddressed.since) AS unaddressed
        FROM actor_targets AS target
        JOIN route_keys AS route ON route.target=target.target
        JOIN recipients AS recipient ON recipient.key=target.actor
        LEFT JOIN aliases AS alias ON alias.name=route.sender
        JOIN unaddressed_since AS unaddressed ON unaddressed.name=target.actor
            AND unaddressed.since IS NOT NULL
        WHERE {DeliveryScope.delivers_sql("target.actor", "route.sender", "alias.canonical")}
    ), actor_all_floor AS MATERIALIZED (
        SELECT actor,max(high_water) AS hw FROM actor_floor WHERE target='' GROUP BY actor
    ), actor_target_floor AS MATERIALIZED (
        SELECT target.actor,target.target,
            max(coalesce(target_floor.high_water,0),coalesce(all_floor.hw,0)) AS hw
        FROM actor_targets AS target
        LEFT JOIN actor_floor AS target_floor
            ON target_floor.actor=target.actor AND target_floor.target=target.target
        LEFT JOIN actor_all_floor AS all_floor ON all_floor.actor=target.actor
    ), actor_min_floor AS MATERIALIZED (
        SELECT recipient.key AS actor,recipient.value AS lookup,
            coalesce(min(floor.hw),0) AS min_hw,viewer.since AS viewer_since
        FROM recipients AS recipient
        JOIN addressed_since AS viewer ON viewer.name=recipient.key
        LEFT JOIN actor_target_floor AS floor ON floor.actor=recipient.key
        GROUP BY recipient.key
    ), addressed_rows AS MATERIALIZED (
        SELECT row.seq,row.target,row.sender,row.timestamp,alias.canonical
        FROM "{BusRouteCounts.declared_name}" AS row
        JOIN route_keys AS route ON route.target=row.target
            AND route.sender=row.sender AND route.sender_lookup IS row.sender_lookup
        LEFT JOIN aliases AS alias ON alias.name=row.sender
        WHERE row.seq>(SELECT after FROM arguments) AND row.seq<=(SELECT through FROM arguments)
            AND row.timestamp>=route.since
    )'''

    _requests = f'''requests AS NOT MATERIALIZED (
        SELECT viewer_floor.actor,row.seq,row.target,row.sender
        FROM actor_min_floor AS viewer_floor
        CROSS JOIN "{ReceivedSource.declared_name}" AS addressed
            ON addressed.lookup=viewer_floor.lookup
                AND addressed.seq>max(viewer_floor.min_hw,(SELECT after FROM arguments))
                AND addressed.seq<=(SELECT through FROM arguments)
        CROSS JOIN addressed_rows AS row ON row.seq=addressed.seq
        CROSS JOIN actor_target_floor AS target_floor
            ON target_floor.actor=viewer_floor.actor AND target_floor.target=row.target
        WHERE row.seq>target_floor.hw
            AND row.timestamp>=viewer_floor.viewer_since
            AND {DeliveryScope.delivers_sql("viewer_floor.actor", "row.sender", "row.canonical")}
        UNION ALL
        SELECT route.actor,row.seq,row.target,row.sender
        FROM route_since AS route
        CROSS JOIN actor_target_floor AS target_floor
            ON target_floor.actor=route.actor AND target_floor.target=route.target
        CROSS JOIN "{BusRouteCounts.declared_name}" AS row ON row.target=route.target
            AND row.sender=route.sender AND row.sender_lookup IS route.sender_lookup
        WHERE route.unaddressed IS NOT NULL AND row.timestamp>=route.unaddressed
            AND row.seq>max(target_floor.hw,(SELECT after FROM arguments))
            AND row.seq<=(SELECT through FROM arguments)
            AND NOT EXISTS (SELECT 1 FROM "{ReceivedSource.declared_name}" AS addressed
                WHERE addressed.lookup=route.recipient_lookup AND addressed.seq=row.seq)
    )'''

    @staticmethod
    def _route_inputs(db: sqlite3.Connection, registry, deliveries: Mapping[str, DeliveryScope],
                      seen: Mapping[str, ReadCursor], through: int) -> RouteInputs:
        targets = sorted({target for delivery in deliveries.values()
                          for target in delivery.index_targets})
        bindings = registry.sender_bindings
        senders, unrecorded, births = bindings.bound(
            BusRouteKeys.senders_reaching(db, targets, through, senders=bindings.senders))
        return RouteInputs((
            *ReadCursor.sql_bindings(registry,
                {actor: seen[actor].counted(delivery, registry)
                 for actor, delivery in deliveries.items()}).values(),
            json.dumps({actor: sorted(delivery.index_targets)
                        for actor, delivery in deliveries.items()}),
            json.dumps({actor: registry.require(actor).incarnation.require_recorded().lookup
                        for actor in deliveries}),
            senders, unrecorded,
        ), (
            births, json.dumps(dict(registry.aliases)),
            json.dumps({actor: registry.unread_since(
                actor, registry.require(actor).incarnation.wire_birth, False,
            ) for actor in deliveries}),
            json.dumps({actor: registry.unread_since(
                actor, registry.require(actor).incarnation.wire_birth, True,
            ) for actor in deliveries}),
        ))

    def _route_query[Row: TypedRow](self, db: sqlite3.Connection, row_type: type[Row],
                                    inputs: RouteInputs, through: int, after: int, query: str,
                                    parameters: tuple[object, ...] = (), *,
                                    requests: str = _requests) -> list[Row]:
        return row_type.read(db.execute(
            f'''WITH {ReadCursor.sql("?")}, {ReadCursor.floor_sql},
            {self._route_sources}, {requests}, {ReadCursor.joined_sql} {query}''',
            (*inputs.bindings(through, after), *parameters)))

    def _route_rows[Row: TypedRow](self, row_type: type[Row], registry,
                                  deliveries: Mapping[str, DeliveryScope], seen: Mapping[str, ReadCursor],
                                  after: int, query: str,
                                  parameters: tuple[object, ...] = ()) -> list[Row]:
        with self.observing() as db:
            through = BusRow.last_seq(db)
            inputs = self._route_inputs(db, registry, deliveries, seen, through)
            return self._route_query(db, row_type, inputs, through, after, query, parameters)

    _summary_unseen_sql = f'''rc_dm AS MATERIALIZED (
        SELECT actor,target,sender,high_water FROM read_cursors WHERE sender!=''
    ), actor_routes AS MATERIALIZED (
        SELECT tf.actor,vf.lookup,rk.target,rk.sender,rk.sender_lookup,
               coalesce(rk.sender_lookup,'') AS sl,
               max(tf.hw,coalesce(dm.high_water,0),(SELECT after FROM arguments)) AS min_seq,
               max(vf.viewer_since,rk.since) AS min_ts
        FROM actor_target_floor AS tf
        JOIN actor_min_floor AS vf ON vf.actor=tf.actor
        JOIN route_keys AS rk ON rk.target=tf.target
        LEFT JOIN aliases AS alias ON alias.name=rk.sender
        LEFT JOIN rc_dm AS dm ON dm.actor=tf.actor AND dm.target=tf.target AND dm.sender=rk.sender
        WHERE {DeliveryScope.delivers_sql("tf.actor", "rk.sender", "alias.canonical")}
    ), recipient_routes AS MATERIALIZED (
        SELECT ar.actor,ar.lookup,ar.target,ar.sender,ar.min_seq,ar.min_ts,
               br.sender_lookup,br.deliveries,br.min_seq AS r_min_seq,
               br.max_seq AS r_max_seq,br.min_timestamp AS r_min_ts
        FROM actor_routes AS ar
        CROSS JOIN "{BusRecipientRouteCounts.declared_name}" AS br
            ON br.lookup=ar.lookup AND br.target=ar.target
                AND br.sender=ar.sender AND br.sender_lookup IS ar.sender_lookup
                AND br.max_seq>ar.min_seq
        WHERE ar.min_seq<(SELECT through FROM arguments)
    ), half1_whole AS (
        SELECT actor,target,sender,deliveries AS cnt
        FROM recipient_routes
        WHERE r_min_seq>min_seq
            AND r_max_seq<=(SELECT through FROM arguments)
            AND r_min_ts>=min_ts
    ), half1_split AS (
        SELECT rr.actor,rr.target,rr.sender,count(*) AS cnt
        FROM recipient_routes AS rr
        CROSS JOIN "{BusRouteCounts.declared_name}" AS row
            ON row.target=rr.target AND row.sender=rr.sender
                AND row.sender_lookup IS rr.sender_lookup
                AND row.seq>rr.min_seq AND row.seq<=(SELECT through FROM arguments)
        WHERE NOT (rr.r_min_seq>rr.min_seq
                AND rr.r_max_seq<=(SELECT through FROM arguments)
                AND rr.r_min_ts>=rr.min_ts)
            AND row.timestamp>=rr.min_ts
            AND EXISTS (SELECT 1 FROM "{ReceivedSource.declared_name}" AS addressed
                WHERE addressed.lookup=rr.lookup AND addressed.seq=row.seq)
        GROUP BY rr.actor,rr.target,rr.sender
    ), half2_raw AS (
        SELECT route.actor,row.target,row.sender,count(*) AS cnt
        FROM route_since AS route
        CROSS JOIN actor_target_floor AS tf
            ON tf.actor=route.actor AND tf.target=route.target
        LEFT JOIN rc_dm AS dm
            ON dm.actor=route.actor AND dm.target=route.target AND dm.sender=route.sender
        CROSS JOIN "{BusRouteCounts.declared_name}" AS row ON row.target=route.target
            AND row.sender=route.sender AND row.sender_lookup IS route.sender_lookup
        WHERE route.unaddressed IS NOT NULL AND row.timestamp>=route.unaddressed
            AND row.seq>max(tf.hw,coalesce(dm.high_water,0),(SELECT after FROM arguments))
            AND row.seq<=(SELECT through FROM arguments)
            AND NOT EXISTS (SELECT 1 FROM "{ReceivedSource.declared_name}" AS addressed
                WHERE addressed.lookup=route.recipient_lookup AND addressed.seq=row.seq)
        GROUP BY route.actor,row.target,row.sender
    ), ex_addressed AS (
        SELECT ex.ex_actor AS actor,row.target,row.sender,-count(*) AS cnt
        FROM cursor_exceptions AS ex
        CROSS JOIN "{BusRouteCounts.declared_name}" AS row ON row.seq=ex.ex_seq
        CROSS JOIN actor_routes AS ar
            ON ar.actor=ex.ex_actor AND ar.target=row.target
                AND ar.sender=row.sender AND ar.sl=coalesce(row.sender_lookup,'')
        WHERE row.target=ex.ex_target
            AND (ex.ex_sender='' OR ex.ex_sender=row.sender)
            AND ex.ex_seq>ar.min_seq AND ex.ex_seq<=(SELECT through FROM arguments)
            AND row.timestamp>=ar.min_ts
            AND EXISTS (SELECT 1 FROM "{ReceivedSource.declared_name}" AS addressed
                WHERE addressed.lookup=ar.lookup AND addressed.seq=ex.ex_seq)
        GROUP BY ex.ex_actor,row.target,row.sender
    ), ex_unaddressed AS (
        SELECT ex.ex_actor AS actor,row.target,row.sender,-count(*) AS cnt
        FROM route_since AS rs
        CROSS JOIN cursor_exceptions AS ex
            ON ex.ex_actor=rs.actor AND ex.ex_target=rs.target
                AND (ex.ex_sender='' OR ex.ex_sender=rs.sender)
        CROSS JOIN "{BusRouteCounts.declared_name}" AS row ON row.seq=ex.ex_seq
        CROSS JOIN actor_target_floor AS tf
            ON tf.actor=rs.actor AND tf.target=rs.target
        LEFT JOIN rc_dm AS dm
            ON dm.actor=rs.actor AND dm.target=rs.target AND dm.sender=rs.sender
        WHERE rs.unaddressed IS NOT NULL
            AND row.target=rs.target AND row.sender=rs.sender
            AND row.sender_lookup IS rs.sender_lookup
            AND row.timestamp>=rs.unaddressed
            AND ex.ex_seq>max(tf.hw,coalesce(dm.high_water,0),(SELECT after FROM arguments))
            AND ex.ex_seq<=(SELECT through FROM arguments)
            AND NOT EXISTS (SELECT 1 FROM "{ReceivedSource.declared_name}" AS addressed
                WHERE addressed.lookup=rs.recipient_lookup AND addressed.seq=ex.ex_seq)
        GROUP BY ex.ex_actor,row.target,row.sender
    )
    SELECT actor,target,sender,sum(cnt) AS count
    FROM (
        SELECT * FROM half1_whole
        UNION ALL SELECT * FROM half1_split
        UNION ALL SELECT * FROM half2_raw
        UNION ALL SELECT * FROM ex_addressed
        UNION ALL SELECT * FROM ex_unaddressed
    )
    GROUP BY actor,target,sender
    HAVING sum(cnt)>0'''

    def summary_unseen_counts(
        self, db: sqlite3.Connection, inputs: RouteInputs, through: int, after: int,
    ) -> list[RouteUnread]:
        return RouteUnread.read(db.execute(
            f'''WITH {ReadCursor.sql("?")}, {ReadCursor.floor_sql},
            {self._route_sources}, {self._summary_unseen_sql}''',
            inputs.bindings(through, after),
        ))

    def per_row_unseen_counts(
        self, db: sqlite3.Connection, inputs: RouteInputs, through: int, after: int,
        unread_rule: str,
    ) -> list[RouteUnread]:
        return self._route_query(
            db, RouteUnread, inputs, through, after,
            f'''SELECT actor,target,sender,count(*) AS count FROM cursors AS request
                WHERE {unread_rule} GROUP BY actor,target,sender''',
        )

    @staticmethod
    def _grouped(deliveries: Mapping[str, DeliveryScope], rows: Iterable[RouteUnread],
                 counted: Mapping[str, Mapping[str, int]]) -> dict[str, dict[str, int]]:
        counts = {actor: dict(counted.get(actor, {})) for actor in deliveries}
        for row in rows:
            conversation = deliveries[row.actor].conversation(row.sender, row.target)
            counts[row.actor][conversation] = counts[row.actor].get(conversation, 0) + row.count
        return counts

    def unseen_counts(self, registry, deliveries: Mapping[str, DeliveryScope], seen: Mapping[str, ReadCursor], *,
                      after: int = 0) -> dict[str, dict[str, int]]:
        cursor = ReadCursor.counts_cursor(seen.values())
        with self.observing() as db:
            through = BusRow.last_seq(db)
            inputs = self._route_inputs(db, registry, deliveries, seen, through)
            rows = cursor.unseen_counts(self, db, inputs, through, after)
        return self._grouped(deliveries, rows, {})

    def advanced_unseen_counts(self, held: HeldUnseenCounts, registry,
                               deliveries: Mapping[str, DeliveryScope], seen: Mapping[str, ReadCursor]) -> HeldUnseenCounts:
        """The unseen counts through this reader's revision, counting only the rows appended
        since ``held`` when every value the count reads is unchanged. A delivered row's
        audience is frozen at append, so an older row's count cannot change under equal inputs."""
        cursor = ReadCursor.counts_cursor(seen.values())
        with self.observing() as db:
            through = BusRow.last_seq(db)
            inputs = self._route_inputs(db, registry, deliveries, seen, through)
            if inputs == held.inputs and held.through == through:
                return held
            start = held if inputs == held.inputs and held.through <= through else HeldUnseenCounts(inputs)
            rows = cursor.unseen_counts(self, db, inputs, through, start.through)
            return HeldUnseenCounts(inputs, through, self._grouped(deliveries, rows, start.counts))

    def unseen_deliveries(self, registry, delivery, seen, *, after: int = 0, scope=None, limit: int = 100,
                          traversal: PageTraversal):
        if limit <= 0:
            raise ValueError("Unread delivery limit must be positive.")
        scope = delivery if scope is None else scope
        predicate, values = scope.condition
        rendered = MessageInput.render(predicate)
        return tuple(self._route_rows(UnseenDelivery, registry, {delivery.actor: delivery},
            {delivery.actor: seen}, after,
            f''', unread AS (
                SELECT request.seq,request.target,request.sender,{MessageInput.render('message.{mentions}')}
                FROM cursors AS request CROSS JOIN "{MessageInput.table.declared_name}" AS message USING(seq)
                WHERE actor=? AND {seen.unread_rule()}
            ) SELECT seq,target FROM unread WHERE ({rendered}) AND (? IS NULL OR seq < ?)
            ORDER BY seq {traversal.seq_order} LIMIT ?''',
            (delivery.actor, *values, traversal.upper, traversal.upper, limit)))


class StoredBusReader(BusReader, SQLiteReader):
    """File-backed readers use SQLite snapshots; held snapshots need no connection."""

    @contextmanager
    def observing(self) -> Iterator[sqlite3.Connection]:
        with self.reader_snapshot() as db:
            yield db

    @contextmanager
    def reading(self) -> Iterator[BusSnapshot]:
        """A file-backed reader knows the file its handle was opened and verified against;
        asking SQLite for it cost a pragma and a row decode on every read."""
        with self.observing() as db:
            yield BusSnapshot(
                identity=FileIdentity.from_stat(self.path.stat()), path=self.path, _connection=db)


class Bus(
    FileStore, StoredBusReader, ReconciledFile, WalStore, CarriedWriter, BusStoreFile,
    CompleteInputReader, Watched, MessageWriter[BusRecord],
):
    """One SQLite transaction owns the sequence and all of a record's fields."""

    def received_after(self, lookup: ThreadLookup, after: int) -> bool:
        """Whether this recipient has a newer candidate; read one indexed metadata row."""
        with self.observing() as db:
            return ReceivedSource.exists(db, where="{seq} > ?", parameters=(after,), lookup=lookup)

    @classmethod
    def install(cls, path: Path, *, history: Iterable[BusRecord] = ()) -> Self:
        """Install declared schemas and commit optional copied history atomically.

        Original sequences and frozen deliveries survive; resource claims do not.
        Existing-file migrations still belong to declared carries and their backups.
        """
        bus = cls(path)
        with bus.writer_connection() as db:
            BusSchema.install_schema(db, cls.schema_change(path))
            with bus.write_transaction(db):
                BusSchema.require_installed(db)
                for message in history:
                    message.history_record.append_to(db, message.seq)
        return bus

    @classmethod
    def table_schema(cls) -> type[BusSchema]:
        return BusSchema

    @classmethod
    def practice_rebuild(cls, path: Path, practice_root: Path) -> SchemaRebuild:
        return PracticeRebuild(practice_root / path.relative_to(cls.bus_root(path)))

    def backup(self, destination: Path) -> None:
        """Copy a consistent SQLite snapshot, never replace an existing destination."""
        destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        destination.touch(mode=0o600, exist_ok=False)
        try:
            with self.observing() as source, closing(
                self.writer(destination, isolation_level=None)
            ) as target:
                source.backup(target)
        except BaseException:
            destination.unlink()
            raise

    def _publish(self, operation: Callable[[sqlite3.Connection], int]) -> BusRecord:
        """One commit and notification lifetime for inserts and conditional claims."""
        with ExitStack() as writes:
            db = writes.enter_context(self.writing())
            header = BusRow.require(db, seq=operation(db))
            committed = header.kind.read_from(db, header.seq)
            try:
                writes.close()
            except StoreCommittedError as error:
                raise CommittedMessageError(committed) from error
            return committed

    def _insert(self, db: sqlite3.Connection, build: RecordBuilder[BusRecord]) -> int:
        seq, record = self._built(db, build)
        return record.append_to(db, seq)

    @staticmethod
    def _built(db: sqlite3.Connection, build: RecordBuilder[BusRecord]) -> tuple[int, BusRecord]:
        seq = BusRow.next_seq(db)
        record = build(seq, db)
        FieldCodec.require_fields(record)
        return seq, record

    def append(self, build: RecordBuilder[BusRecord]) -> BusRecord:
        return self._publish(lambda db: self._insert(db, build))

    def append_original(self, build: RecordBuilder[BusRecord]) -> BusRecord:
        """Publish a sender's original message once, decided inside the same write.

        The proposed record is built once with its final identity. A committed record with
        that sender and message identity and the same publication content is the answer,
        with its original sequence and frozen audience; different content, or an identity
        naming more than one record, is refused. Otherwise the proposal is appended."""
        def insert(db: sqlite3.Connection) -> int:
            seq, record = self._built(db, build)
            match MessageIdentitySource.select(
                    db, sender=record.sender, message_id=record.message_id, limit=2):
                case []:
                    return record.append_to(db, seq)
                case [identity]:
                    original = BusRow.require(db, seq=identity.seq).kind.read_from(db, identity.seq)
                    if original.publication_snapshot != record.publication_snapshot:
                        raise RelationViolationError(
                            "A resend under this message identity has different content.")
                    return identity.seq
                case _:
                    raise RelationViolationError(
                        "This message identity names more than one recorded message.")
        return self._publish(insert)

    def resource_claim(self, db: sqlite3.Connection, resource: str) -> ResourceClaim:
        return HeldResources.owner_for(db, resource)

    def prepare_claim[Change: ClaimTransition, Owner: PresenceThread](
        self, db: sqlite3.Connection, transition: Change, registry: ClaimRegistryRead[Owner],
    ) -> Change:
        previous = HeldResources.all_claims(db)
        projected = transition.apply(previous, registry)
        transition.require_new_operation(lambda operation: ClaimOperations.exists(db, where='{operation_id} = ?', parameters=(operation,)))
        return replace(transition, expired=tuple(
            resource for resource in previous
            if resource not in projected and resource not in transition.resources
        ))

    def acquire_resource_claim[Owner: PresenceThread](
        self, resource: str, claim: RecordedScope, registry: ClaimRegistryRead[Owner], build: RecordBuilder[BusRecord],
    ) -> ClaimOwner:
        def acquire(db: sqlite3.Connection) -> int:
            def publish() -> ClaimOwner:
                seq = self._insert(db, build)
                header = BusRow.require(db, seq=seq)
                return header.kind.read_from(db, seq).require_claim_transition().claimed(resource)

            return self.resource_claim(db, resource).acquire(claim, registry, publish).seq

        return self._publish(acquire).require_claim_transition().claimed(resource)


@dataclass(frozen=True, slots=True)
class BusSnapshot(PresentPath, BusReader):
    """One held connection owns both its source cut and captured file identity."""

    path: Path
    _connection: sqlite3.Connection

    @classmethod
    def from_connection(cls, connection: sqlite3.Connection) -> Self:
        database = SQLiteDatabase.read(connection.execute(
            "SELECT * FROM pragma_database_list WHERE name='main'",
        ))[0]
        path = Path(database.file)
        return cls(identity=FileIdentity.from_stat(path.stat()), path=path, _connection=connection)

    @contextmanager
    def observing(self) -> Iterator[sqlite3.Connection]:
        """The held snapshot is already attached, so it takes no lock."""
        yield self._connection

    @contextmanager
    def reading(self) -> Iterator[BusSnapshot]:
        yield self
