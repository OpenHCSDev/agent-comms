"""Read-only assignment display; never executes or acknowledges work."""

from __future__ import annotations

import sqlite3
from abc import abstractmethod
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from functools import cached_property
from pathlib import Path
from types import MappingProxyType
from typing import TYPE_CHECKING, ClassVar, NoReturn

from agent_comms.coordination.database import (
    CoordinationStore,
    InvalidStore,
    MissingStore,
    StoreFile,
)
from agent_comms.coordination.tables.assignments import WakeAssignment
from agent_comms.coordination.tables.executions import CurrentExecutions
from agent_comms.coordination.tables.harness_deliveries import HarnessDelivery
from agent_comms.coordination.tables.notification_evidence import NotificationEvidenceRevision
from agent_comms.coordination.tables.publications import PublicationEvidence
from agent_comms.execution.input_disposition import InputDispositions
from agent_comms.execution.input_key import InputKey
from agent_comms.messaging.bus import Bus
from agent_comms.messaging.bus_publication import Delivered
from agent_comms.messaging.frozen_recipient import FrozenRecipient
from agent_comms.messaging.message_reference import MessageReference
from agent_comms.messaging.notification_evidence import (
    FirstRecipient,
    OutcomeViewer,
    RecipientCursor,
    RecipientLimit,
)
from agent_comms.messaging.notification_progress import (
    AssignmentProgress,
    AssignmentResponse,
    ConsumptionEvidence,
    DeliveryProgress,
    QueuedProgress,
    SentProgress,
    ShownToModelProgress,
    UnansweredResponse,
)
from agent_comms.nominal.declared_family import DeclaredFamily
from agent_comms.nominal.field_codec import FieldCodec, ThreadLookup, boundary_decoder
from agent_comms.registry.notification_selection_read import NotificationSelectionRead
from agent_comms.registry.recipient_activity import RecipientActivity
from agent_comms.registry.registry_document import RegistrySnapshot
from agent_comms.registry.registry_privacy import RegistryPrivacy
from agent_comms.registry.registry_store import RegistryCut, RegistryStore
from agent_comms.registry.registry_tables import RegistryRowRevision
from agent_comms.registry.thread_identity import ThreadIncarnation
from agent_comms.storage.file_observation import FileObservation, FileRevision
from agent_comms.storage.typed_table import BooleanStorage, TypedRow
from agent_comms.waking.wake_policy import RecipientDecision

if TYPE_CHECKING:

    from agent_comms.messaging.message_notification import MessageNotification


@dataclass(frozen=True)
class RecipientSelection:
    """A bounded slice of original frozen positions, never a replacement audience."""

    source: Delivered
    eligible: range
    limit: RecipientLimit

    @property
    def positions(self) -> range:
        return self.eligible[: self.limit.value]

    @property
    def remaining(self) -> int:
        return len(self.eligible) - len(self.positions)

    @property
    def recipients(self) -> tuple[FrozenRecipient, ...]:
        return tuple(self.source.recipients[position] for position in self.positions)

    @property
    def entries(
        self,
    ) -> tuple[tuple[tuple[ThreadLookup, MessageReference], FrozenRecipient], ...]:
        return tuple(
            ((recipient.recipient_lookup, self.source.message.reference), recipient)
            for recipient in self.recipients
        )


@dataclass(frozen=True)
class NotificationSelection(NotificationSelectionRead["NotificationAssignmentRead"]):
    """The exact per-original recipient cuts used by every expensive evidence reader."""

    window_limit: ClassVar[int] = 120
    viewer: OutcomeViewer
    pages: tuple[RecipientSelection, ...]

    @classmethod
    def of(
        cls,
        viewer: OutcomeViewer,
        sources: Sequence[Delivered],
        *,
        after: RecipientCursor = FirstRecipient(),
        limit: RecipientLimit = RecipientLimit(),
    ) -> NotificationSelection:
        pages = []
        for source in sources:
            eligible, following = viewer.positions(source), after.positions(source)
            pages.append(
                RecipientSelection(
                    source,
                    range(max(eligible.start, following.start), min(eligible.stop, following.stop)),
                    limit,
                )
            )
        return cls(viewer, tuple(pages))

    def read_without_assignments(self) -> NotificationAssignmentRead:
        return NotificationAssignmentRead(self, ())

    @property
    def sources(self) -> tuple[Delivered, ...]:
        return tuple(page.source for page in self.pages)

    @property
    def keys(self) -> tuple[tuple[ThreadLookup, MessageReference], ...]:
        return tuple(key for page in self.pages for key, _recipient in page.entries)


@dataclass(frozen=True)
class SourceEvidence:
    """One original's claims, harness attempts, stored inputs and independent responses,
    grouped by frozen recipient. Equality over all of them is the window's change test."""

    claims: tuple[tuple[WakeAssignment, AssignmentActivityEvidence], ...] = ()
    consumption: Mapping[ThreadLookup, tuple[ConsumptionEvidence, ...]] = field(
        default_factory=dict
    )
    responses: Mapping[ThreadLookup, AssignmentResponse] = field(
        default_factory=lambda: MappingProxyType({})
    )

    def answered(
        self, recipient: ThreadLookup, notification: MessageNotification
    ) -> MessageNotification:
        return self.responses.get(recipient, UnansweredResponse()).answered(notification)

    def consumed_progress(self, recipient: ThreadLookup,
                          progress: DeliveryProgress) -> DeliveryProgress:
        """The recipient's progress after each of its own harness attempts and stored inputs
        of this original."""
        for attempt in self.consumption.get(recipient, ()):
            progress = attempt.consumed_progress(progress)
        return progress


@dataclass(frozen=True)
class NotificationAssignmentRead:
    """A window's claims and its harness attempts, both keyed by the exact original, as the
    viewer captured with them may see them: every later projection and change check of this
    read answers for that same viewer.

    A harness attempt is its own consumption evidence: a no-wake or passive recipient has no
    claim for the attempt to move, and its message still entered the session."""

    selection: NotificationSelection
    rows: tuple[tuple[WakeAssignment, AssignmentActivityEvidence], ...]
    consumption: Mapping[tuple[ThreadLookup, MessageReference], tuple[ConsumptionEvidence, ...]] = (
        field(default_factory=lambda: MappingProxyType({}))
    )
    responses: Mapping[tuple[ThreadLookup, MessageReference], AssignmentResponse] = field(
        default_factory=lambda: MappingProxyType({})
    )

    @property
    def sources(self) -> tuple[Delivered, ...]:
        return self.selection.sources

    @cached_property
    def evidence(self) -> Mapping[MessageReference, SourceEvidence]:
        """Each original's evidence, grouped once per captured window."""
        claims: dict[MessageReference, list[tuple[WakeAssignment, AssignmentActivityEvidence]]] = {
            source.message.reference: [] for source in self.sources
        }
        consumption: dict[MessageReference, dict[ThreadLookup, tuple[ConsumptionEvidence, ...]]] = {
            source.message.reference: {} for source in self.sources
        }
        responses: dict[MessageReference, dict[ThreadLookup, AssignmentResponse]] = {
            source.message.reference: {} for source in self.sources
        }
        for (lookup, source), response in self.responses.items():
            responses[source][lookup] = response
        for (lookup, source), facts in self.consumption.items():
            consumption[source][lookup] = facts
        for row in self.rows:
            claims.setdefault(row[0].source, []).append(row)
        return {
            source: SourceEvidence(
                tuple(claims[source]),
                MappingProxyType(consumption[source]),
                MappingProxyType(responses[source]),
            )
            for source in claims
        }

    def differs_from(self, fresh: Mapping[MessageReference, SourceEvidence]) -> bool:
        return any(previous != fresh.get(source, SourceEvidence())
                   for source, previous in self.evidence.items())


@dataclass(frozen=True)
class NotificationReadMark:
    """The exact display evidence used for a source/recipient, including no display.

    A mark is identified by its source's message reference, not the source's value:
    bus rows are append-only (typed_table's abort-on-UPDATE/DELETE triggers), so a
    reference names one frozen delivery and its audience. Comparing the delivery
    itself walked its whole audience once per mark, so a window of N marks on an
    N-recipient channel message compared N squared recipients on every revision.
    """

    source: Delivered = field(compare=False)
    recipient: FrozenRecipient
    displayed_to: tuple[ThreadIncarnation, ...]
    reference: MessageReference = field(init=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "reference", self.source.message.reference)


@dataclass(frozen=True)
class AssignmentContextEvidence(DeclaredFamily, affix="ContextEvidence"):
    @classmethod
    @boundary_decoder
    def from_columns(cls, committed_at_ms: object) -> AssignmentContextEvidence:
        """SQL NULL is the one foreign fact tested; a present value decodes as its own type."""
        if committed_at_ms is None:
            return NotShownContextEvidence()
        return ShownContextEvidence(FieldCodec.decode(int, committed_at_ms))

    @abstractmethod
    def progress(self, *, pending_at_ms: int, queued: bool) -> AssignmentProgress: ...


class NotShownContextEvidence(AssignmentContextEvidence):
    def progress(self, *, pending_at_ms: int, queued: bool) -> AssignmentProgress:
        progress = QueuedProgress if queued else SentProgress
        return progress(pending_at_ms)


@dataclass(frozen=True)
class ShownContextEvidence(AssignmentContextEvidence):
    """The native context commit recorded on the input row when it was proved."""

    committed_at_ms: int

    def progress(self, *, pending_at_ms: int, queued: bool) -> AssignmentProgress:
        return ShownToModelProgress(self.committed_at_ms)


@dataclass(frozen=True)
class AssignmentActivity:
    triage_inflight: bool
    progress: AssignmentProgress
    response: AssignmentResponse

    def pending_notification(self, notification: MessageNotification, queued_at_ms: int) -> MessageNotification:
        return self.progress.selected_notification(notification, busy=False)

    def completed_notification(self, notification: MessageNotification) -> MessageNotification:
        return self.response.completed_notification(self.progress, notification)

    def answered(self, notification: MessageNotification) -> MessageNotification:
        return self.response.answered(notification)


@dataclass(frozen=True)
class AssignmentActivityEvidence(TypedRow):
    """Independent context and response facts decoded once from one SQL row."""

    triage_inflight: bool
    # Whether the recipient has a current execution: SQL answers it, no id is decoded.
    queued: bool
    context: AssignmentContextEvidence
    response: AssignmentResponse

    @classmethod
    def column_projection(cls) -> dict[str, str]:
        return {
            "triage_inflight": "triage_inflight",
            "queued": "queued",
            "context_committed_at_ms": "context_committed_at_ms",
            "response_seq": "response_seq",
            "response_message_id": "response_message_id",
            "response_received_at_ms": "response_received_at_ms",
        }

    @classmethod
    def _decode_row(cls, row, positions: Mapping[str, int]) -> AssignmentActivityEvidence:
        def column(name: str):
            return row[positions[name]]

        return cls(
            BooleanStorage.from_sql(column("triage_inflight")),
            BooleanStorage.from_sql(column("queued")),
            AssignmentContextEvidence.from_columns(column("context_committed_at_ms")),
            AssignmentResponse.from_columns(
                column("response_seq"),
                column("response_message_id"),
                column("response_received_at_ms"),
            ),
        )

    def resolve(self, *, pending_at_ms: int) -> AssignmentActivity:
        return AssignmentActivity(
            self.triage_inflight,
            self.context.progress(
                pending_at_ms=pending_at_ms,
                queued=self.queued,
            ),
            self.response,
        )

class NotificationSource(DeclaredFamily, affix="NotificationSource"):
    """Original frozen delivery or handling acknowledgement, never an execution authority."""

    @abstractmethod
    def project(self, observation: RecipientActivity,
                sender_lookup: ThreadLookup) -> MessageNotification: ...

    @abstractmethod
    def recipient(self) -> FrozenRecipient:
        """The frozen publication recipient this source answers for."""


@dataclass(frozen=True)
class UnrecordedNotificationSource(NotificationSource):
    published: FrozenRecipient
    decision: RecipientDecision

    def recipient(self) -> FrozenRecipient:
        return self.published

    def project(
        self, observation: RecipientActivity, sender_lookup: ThreadLookup
    ) -> MessageNotification:
        return self.decision.initial_notification(
            self.published, sender_lookup, observation=observation)


@dataclass(frozen=True)
class _DecodedRows:
    """Already-read rows and their column description, presented to joined() as the cursor it
    expects. The cache holds the raw rows for its fingerprint; when it must decode, joined reads
    the columns from `description` and the rows by iteration, exactly as from a live cursor."""

    rows: list
    description: object

    def __iter__(self):
        return iter(self.rows)

    def close(self) -> None:
        pass


@dataclass(frozen=True)
class NotificationAssignment(NotificationSource):
    assignment: WakeAssignment
    activity: AssignmentActivity

    @classmethod
    def source_paths(cls, root: Path) -> tuple[Path, ...]:
        """File revisions for independent replies and stored inputs.

        Coordination commits have their own row-derived revision below: the database file
        contains many unrelated tables, so its file revision is only a wake signal.
        """
        return (
            *Bus.source_paths(root),
            *InputDispositions.source_paths(root),
        )

    @classmethod
    def wake_paths(cls, root: Path) -> tuple[Path, ...]:
        """Every file that can advance notification evidence."""
        return (*CoordinationStore.source_paths(root), *cls.source_paths(root))

    @classmethod
    def evidence_revision(cls, root: Path) -> int:
        """The coordination revision owned only by rows notification display reads."""
        store = CoordinationStore.observed(CoordinationStore.path_in(root))
        with store.observing(
            NotificationEvidenceRevisionRead, RegistryStore.at(root),
        ) as revision:
            return revision

    @classmethod
    def changed(
        cls, reads: Iterable[NotificationAssignmentRead], source: AssignmentSource,
    ) -> tuple[NotificationAssignmentRead, ...]:
        """Fresh bounded rows for each retained read through one source; retained reads own
        their equality."""
        # A retained read owns its recipient cut. Re-reading a different viewer's
        # superset would both decode it and report a permanent false change.
        return tuple(read for read in reads if read.differs_from(source.read_assignments(read.selection).evidence))

    @classmethod
    def resolve(cls, read: NotificationAssignmentRead) -> tuple[NotificationAssignment, ...]:
        return tuple(
            cls(assignment, activity.resolve(pending_at_ms=assignment.updated_at_ms))
            for assignment, activity in read.rows
        )

    @classmethod
    def for_deliveries(
        cls,
        selection: NotificationSelection,
        records: Iterable[NotificationAssignment],
    ) -> Iterator[tuple[Delivered, tuple[NotificationSource, ...]]]:
        """Match notification assignments to messages and the recorded recipients this
        viewer may see; an invisible recipient allocates no placeholder."""
        by_recipient = {}
        for record in records:
            key = (record.assignment.source, record.assignment.recipient_lookup)
            by_recipient.setdefault(key, []).append(record)
        for page in selection.pages:
            original = page.source
            reference = original.message.reference
            sources = []
            for position in page.positions:
                recipient, decision = original.recipients[position], original.decisions[position]
                matching = by_recipient.get((reference, recipient.recipient_lookup), ())
                if len(matching) > 1:
                    raise ValueError("Original notification recipient has multiple handling rows")
                sources.append(matching[0] if matching else UnrecordedNotificationSource(recipient, decision))
            yield original, tuple(sources)

    @classmethod
    def capture_responses(
        cls, root: Path, read: NotificationAssignmentRead
    ) -> NotificationAssignmentRead:
        """Capture bounded independent replies after releasing the coordinator snapshot.

        A reply belongs to its original/frozen author, not to a claim lifecycle or
        model-context proof. The bus returns only the first reply per selected key,
        in sequence order, including recipients with no claim at all.
        """
        if not read.selection.keys:
            return read
        captured = Bus(Bus.path_in(root)).recipient_replies(read.selection.keys)
        responses = {
            (reply.lookup, reply.original_reference): UnansweredResponse().recorded(reply)
            for reply in captured
        }
        return replace(read, responses=MappingProxyType(responses))

    @classmethod
    def capture_inputs(
        cls, source: AssignmentSource, read: NotificationAssignmentRead,
    ) -> NotificationAssignmentRead:
        """Capture the selected recipients' stored inputs after releasing the coordinator snapshot.

        Uses the source's cached registry snapshot — never opens a fresh one.
        """
        registry = source.registry
        keys = {
            page.source.message.bus_key(thread): key
            for page in read.selection.pages
            for key, recipient in page.entries
            for thread in registry.recipient(recipient, page.source).input_owners()
        }
        rows = source.input_dispositions.read(tuple(keys)).rows
        consumption = dict(read.consumption)
        for key, row in rows.items():
            selected = keys[key]
            consumption[selected] = (*consumption.get(selected, ()), row)
        return replace(read, consumption=MappingProxyType(consumption))

    @classmethod
    def capture_detached(
        cls, source: AssignmentSource, read: NotificationAssignmentRead,
    ) -> NotificationAssignmentRead:
        """Every bus-side evidence read that follows the coordinator snapshot."""
        result, = NotificationAssignmentBatch((read,)).detached(source).reads
        return result

    # One decoded claim set per (root, selection), reused across the cut changes a ping brings
    # while the raw join rows are byte-identical. Decoding the rows (FieldCodec, ~a third of the
    # observer's per-ping CPU) is a pure function of them; consumption, bus responses and stored
    # inputs are never cached and are read fresh every pass, so nothing displayed can go stale.
    _decoded: ClassVar[dict[tuple[Path, NotificationSelection], tuple[int, tuple[
        tuple[WakeAssignment, AssignmentActivityEvidence], ...]]]] = {}
    _decoded_limit: ClassVar[int] = 512

    @classmethod
    def capture(
        cls,
        connection: sqlite3.Connection,
        selection: NotificationSelection,
        privacy: RegistryPrivacy,
        root: Path | None = None,
    ) -> NotificationAssignmentRead:
        """Probe only selected frozen keys before joining any claim/context/proof.

        The existing (recipient_lookup, wire_seq) unique index selects each row;
        message_id corroborates the exact original rather than a current name.
        """
        if len(selection.pages) > NotificationSelection.window_limit:
            raise ValueError("Notification reads require a bounded visible message window")
        keys = tuple(dict.fromkeys(selection.keys))
        if not keys:
            return NotificationAssignmentRead(selection, ())
        rows = cls._decoded_claims(connection, selection, keys, privacy, root)
        consumption: dict[
            tuple[ThreadLookup, MessageReference], tuple[ConsumptionEvidence, ...]
        ] = {}
        for attempt in HarnessDelivery.for_recipients(connection, keys):
            key = (attempt.recipient_lookup, attempt.reference)
            consumption[key] = (*consumption.get(key, ()), attempt.monitor)
        return NotificationAssignmentRead(
            selection,
            tuple(sorted(rows, key=lambda row: (-row[0].wire_seq, row[0].recipient))),
            MappingProxyType(consumption),
        )

    @classmethod
    def _decoded_claims(
        cls, connection: sqlite3.Connection, selection: NotificationSelection,
        keys: tuple[tuple[ThreadLookup, MessageReference], ...], privacy: RegistryPrivacy,
        root: Path | None,
    ) -> tuple[tuple[WakeAssignment, AssignmentActivityEvidence], ...]:
        raw, description = cls._claim_scan(connection, keys, privacy)
        if root is None:  # a caller outside the observer loop never reuses a decode
            return tuple(WakeAssignment.joined(
                _DecodedRows(raw, description), AssignmentActivityEvidence))
        fingerprint = hash(frozenset(tuple(row) for row in raw))
        cache_key = (root, selection)
        cached = cls._decoded.pop(cache_key, None)
        if cached is not None and cached[0] == fingerprint:
            cls._decoded[cache_key] = cached  # keep as most-recently-used
            return cached[1]
        decoded = tuple(WakeAssignment.joined(
            _DecodedRows(raw, description), AssignmentActivityEvidence))
        cls._decoded[cache_key] = (fingerprint, decoded)
        # A sliding window makes a new selection value each time it moves, so bound the cache
        # to the most recent (root, selection)s instead of the observer's whole lifetime.
        while len(cls._decoded) > cls._decoded_limit:
            del cls._decoded[next(iter(cls._decoded))]
        return decoded

    @classmethod
    def _claim_scan(
        cls, connection: sqlite3.Connection,
        keys: tuple[tuple[ThreadLookup, MessageReference], ...], privacy: RegistryPrivacy,
    ) -> tuple[list[sqlite3.Row], object]:
        """The raw claim-and-evidence rows for the keys, undecoded, with the cursor's column
        description: the four-table join whose decode the cache reuses while these rows do not
        move. The rows feed the fingerprint; rows+description feed joined() when it decodes."""
        privacy.coordinator_schema().require_schema(connection)
        columns = ",".join(f"w.{name}" for name in WakeAssignment.columns())
        context = privacy.notification_context_sql(connection)
        raw: list[sqlite3.Row] = []
        description: object = ()
        # Each batch's selected frozen keys select their assignments through the
        # recipient/seq index; message_id corroborates the exact original, and native-input
        # membership is selected once per batch by its assignment index.
        for requested in WakeAssignment.requested_keys(
            connection,
            tuple(
                {
                    "recipient_lookup": lookup,
                    "wire_seq": reference.seq,
                    "message_id": reference.message_id,
                }
                for lookup, reference in keys
            ),
        ):
            cursor = connection.execute(
                f"WITH {requested.values}, "
                f"w AS MATERIALIZED (SELECT * {requested.join}), "
                f"context AS MATERIALIZED ({context}) "
                f"SELECT {columns},context.triage_inflight,"
                "pointer.execution_id IS NOT NULL AS queued,context.context_committed_at_ms,"
                "p.seq AS response_seq, p.message_id AS response_message_id, "
                "p.received_at_ms AS response_received_at_ms "
                "FROM w "
                "JOIN context ON context.assignment_id=w.assignment_id "
                f"LEFT JOIN {CurrentExecutions.declared_name} pointer "
                "ON pointer.owner_lookup=w.recipient_lookup "
                f"LEFT JOIN {PublicationEvidence.declared_name} p "
                "ON p.execution_id=w.execution_id AND p.exact_target=w.exact_target",
                requested.bindings,
            )
            description = cursor.description  # one query shape, so every batch shares it
            raw.extend(cursor.fetchall())
            cursor.close()
        return raw, description

    @classmethod
    def read(cls, root: Path, selection: NotificationSelection) -> NotificationAssignmentRead:
        """Capture this viewer's assignment evidence through the single observing
        connection owner."""
        return AssignmentSource(root).read_assignments(selection)

    @classmethod
    def missing_store(
        cls,
        store: MissingStore,
        selection: NotificationSelection,
        privacy: RegistryPrivacy,
        root: Path | None = None,
    ) -> NotificationAssignmentRead:
        return privacy.missing_notification_assignments(selection)

    @classmethod
    def invalid_store(
        cls,
        store: InvalidStore,
        selection: NotificationSelection,
        privacy: RegistryPrivacy,
        root: Path | None = None,
    ) -> NoReturn:
        raise ValueError(f"Channel notification status unavailable: {store.failure_reason}")

    def recipient(self) -> FrozenRecipient:
        return FrozenRecipient(self.assignment.recipient_lookup, self.assignment.recipient)

    def project(
        self, observation: RecipientActivity, sender_lookup: ThreadLookup
    ) -> MessageNotification:
        return self.assignment.lifecycle.notification(
            self.recipient(),
            sender_lookup,
            observation=observation,
            activity=self.activity,
            updated_at_ms=self.assignment.updated_at_ms,
            triage_inflight=self.activity.triage_inflight,
        )


@dataclass(frozen=True)
class NotificationAssignmentBatch:
    """Every exact selection one notification pass reads from one source cut.

    Selections remain distinct because their viewer and recipient ranges are part of
    ``NotificationSelection``.  The batch shares only physical acquisition: coordinator
    rows, replies and stored inputs are read once, then projected back to each selection.
    """

    reads: tuple[NotificationAssignmentRead, ...]

    @classmethod
    def capture(
        cls,
        connection: sqlite3.Connection,
        selections: tuple[NotificationSelection, ...],
        privacy: RegistryPrivacy,
        root: Path,
    ) -> NotificationAssignmentBatch:
        keys = tuple(dict.fromkeys(key for selection in selections for key in selection.keys))
        rows: tuple[tuple[WakeAssignment, AssignmentActivityEvidence], ...] = ()
        attempts: tuple[HarnessDelivery, ...] = ()
        if keys:
            raw, description = NotificationAssignment._claim_scan(connection, keys, privacy)
            rows = tuple(WakeAssignment.joined(
                _DecodedRows(raw, description), AssignmentActivityEvidence))
            attempts = tuple(HarnessDelivery.for_recipients(connection, keys))

        captured = []
        for selection in selections:
            selected = frozenset(selection.keys)
            selected_rows = tuple(sorted(
                (row for row in rows
                 if (row[0].recipient_lookup, row[0].source) in selected),
                key=lambda row: (-row[0].wire_seq, row[0].recipient),
            ))
            consumption: dict[
                tuple[ThreadLookup, MessageReference], tuple[ConsumptionEvidence, ...]
            ] = {}
            for attempt in attempts:
                key = (attempt.recipient_lookup, attempt.reference)
                if key in selected:
                    consumption[key] = (*consumption.get(key, ()), attempt.monitor)
            captured.append(NotificationAssignmentRead(
                selection, selected_rows, MappingProxyType(consumption)))
        return cls(tuple(captured))

    @classmethod
    def missing_store(
        cls,
        _store: MissingStore,
        selections: tuple[NotificationSelection, ...],
        privacy: RegistryPrivacy,
        _root: Path,
    ) -> NotificationAssignmentBatch:
        return cls(tuple(privacy.missing_notification_assignments(selection)
                         for selection in selections))

    @classmethod
    def invalid_store(
        cls,
        store: InvalidStore,
        _selections: tuple[NotificationSelection, ...],
        _privacy: RegistryPrivacy,
        _root: Path,
    ) -> NoReturn:
        raise ValueError(f"Channel notification status unavailable: {store.failure_reason}")

    def detached(self, source: AssignmentSource) -> NotificationAssignmentBatch:
        """Add every non-coordinator evidence family through one exact union read."""
        selected_keys = tuple(dict.fromkeys(
            key for read in self.reads for key in read.selection.keys))
        responses = {
            (reply.lookup, reply.original_reference): UnansweredResponse().recorded(reply)
            for reply in Bus(Bus.path_in(source.root)).recipient_replies(selected_keys)
        }

        registry = source.registry
        input_keys: list[
            dict[InputKey, tuple[tuple[ThreadLookup, MessageReference], ...]]
        ] = []
        all_inputs: dict[InputKey, None] = {}
        for read in self.reads:
            grouped: dict[
                InputKey, list[tuple[ThreadLookup, MessageReference]]
            ] = {}
            for page in read.selection.pages:
                for key, recipient in page.entries:
                    for thread in registry.recipient(
                            recipient, page.source).input_owners():
                        grouped.setdefault(page.source.message.bus_key(thread), []).append(key)
            keys = {
                input_key: tuple(dict.fromkeys(selected))
                for input_key, selected in grouped.items()
            }
            input_keys.append(keys)
            all_inputs.update(dict.fromkeys(keys))
        inputs = source.input_dispositions.read(tuple(all_inputs)).rows

        result = []
        for read, keys in zip(self.reads, input_keys, strict=True):
            selection_keys = frozenset(read.selection.keys)
            consumption = dict(read.consumption)
            for input_key, supplied_keys in keys.items():
                if input_key in inputs:
                    for key in supplied_keys:
                        consumption[key] = (*consumption.get(key, ()), inputs[input_key])
            result.append(replace(
                read,
                consumption=MappingProxyType(consumption),
                responses=MappingProxyType({
                    key: response
                    for key, response in responses.items()
                    if key in selection_keys
                }),
            ))
        return type(self)(tuple(result))


class NotificationEvidenceRevisionRead:
    """Read the one notification-evidence revision through the store's classified view."""

    @staticmethod
    def capture(
        connection: sqlite3.Connection,
        schema_source: RegistryPrivacy | RegistryStore,
    ) -> int:
        schema_source.coordinator_schema().require_schema(connection)
        rows = NotificationEvidenceRevision.select(connection)
        if len(rows) > 1:
            raise ValueError("Notification evidence has more than one revision row")
        return rows[0].revision if rows else 0

    @staticmethod
    def missing_store(
        _store: MissingStore,
        _schema_source: RegistryPrivacy | RegistryStore,
    ) -> int:
        return 0

    @staticmethod
    def invalid_store(
        store: InvalidStore,
        _schema_source: RegistryPrivacy | RegistryStore,
    ) -> NoReturn:
        raise ValueError(f"Notification evidence unavailable: {store.failure_reason}")


@dataclass(frozen=True)
class AssignmentSource:
    """One root's assignment evidence: its coordinator classified once and its registry
    privacy decoded once, for every selection read through it (a notification pass reads
    many windows' selections through one)."""

    root: Path

    @cached_property
    def coordinator(self) -> StoreFile:
        return CoordinationStore.observed(CoordinationStore.path_in(self.root))

    @cached_property
    def _registry_store(self) -> RegistryStore:
        return RegistryStore.at(self.root)

    @cached_property
    def registry_cut(self) -> RegistryCut:
        """The declarations that determine recipients and their input keys.

        Presence is a separate registry history.  A heartbeat may produce a new
        presentation snapshot, but it does not change this cut's row revision.
        """
        return self._registry_store.snapshot_with_authority()

    @cached_property
    def privacy(self) -> RegistryPrivacy:
        return self.registry_cut.privacy

    @cached_property
    def registry(self) -> RegistrySnapshot:
        return self.registry_cut.snapshot

    @cached_property
    def input_dispositions(self) -> InputDispositions:
        return InputDispositions(self.root)

    _held: ClassVar[dict[Path, HeldAssignmentReads]] = {}

    def read_assignments(self, selection: NotificationSelection) -> NotificationAssignmentRead:
        """This selection's evidence at the sources' current commit. A window's change check
        reads its selection and the read that follows a change asked for the same rows again;
        both now share one read until the coordinator, bus, stored inputs or registry move."""
        return self.prepare((selection,)).reads[selection]

    def prepare(
        self, selections: Iterable[NotificationSelection]
    ) -> HeldAssignmentReads:
        """Acquire every missing exact selection through one notification source cut."""
        held = self._current_held()
        missing = tuple(dict.fromkeys(
            selection for selection in selections if selection not in held.reads))
        if missing:
            with self.coordinator.observing(
                    NotificationAssignmentBatch, missing, self.privacy, self.root) as captured:
                batch = captured
            for read in batch.detached(self).reads:
                held.reads[read.selection] = read
        return held

    def _current_held(self) -> HeldAssignmentReads:
        with self.coordinator.observing(
            NotificationEvidenceRevisionRead, self.privacy,
        ) as evidence_revision:
            revision = evidence_revision
        cut = AssignmentSourceCut(
            revision,
            tuple(FileRevision.capture(path)
                  for path in NotificationAssignment.source_paths(self.root)),
            self.registry_cut.revision,
        )
        held = AssignmentSource._held.get(self.root)
        if held is None or held.cut != cut:
            held = AssignmentSource._held[self.root] = HeldAssignmentReads(cut, self.registry)
        return held


@dataclass(frozen=True)
class AssignmentSourceCut:
    """Every history whose exact rows determine assignment display."""

    notification_evidence: int
    detached_evidence: tuple[FileObservation, ...]
    registry: RegistryRowRevision


@dataclass
class HeldAssignmentReads:
    """The reads taken at one commit of every assignment source, under one registry cut."""

    cut: AssignmentSourceCut
    registry: RegistrySnapshot
    reads: dict[NotificationSelection, NotificationAssignmentRead] = field(default_factory=dict)
