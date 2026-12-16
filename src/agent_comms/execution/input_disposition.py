"""Typed durable input evidence and notices; never replay authority."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field, replace
from functools import cached_property
from pathlib import Path
from typing import Annotated, ClassVar

import agent_comms.messaging.bus as bus
from agent_comms.coordination.database import CoordinationStore, ReadableStore
from agent_comms.coordination.tables.harness_deliveries import HarnessDelivery
from agent_comms.errors import RelationViolationError
from agent_comms.execution.channel_input_batch import SingleInputBatch
from agent_comms.execution.input_attempt import (
    UNOBSERVED_DELIVERY_SCOPE,
    GoalInputDecision,
    HarnessQueueInputDeliveryScope,
    HistoricalInput,
    InputAttempt,
    InputDeliveryScope,
    MissingInput,
    ReservedInput,
    StartedInput,
    StoredInput,
    UnresolvedInput,
)
from agent_comms.execution.input_key import InputKey, InputKeyText, TurnInputKey
from agent_comms.execution.input_lookup import InputLookup
from agent_comms.execution.input_origin import (
    HarnessAttemptOrigin,
    InputOrigin,
    UnattributedInputOrigin,
)
from agent_comms.execution.native_input_proof import NativeContextProof
from agent_comms.execution.original_inputs import OriginalInputs
from agent_comms.execution.reported_turn import ReportedTurnState
from agent_comms.execution.turn_lease import TurnLeaseFence
from agent_comms.messaging.channel_targets import CommandTarget
from agent_comms.messaging.message_reference import MessageReference
from agent_comms.nominal import field_codec
from agent_comms.nominal.field_codec import GoalId, InputId, RootId, ThreadLookup, TurnId
from agent_comms.nominal.lifecycle_capability import Unresolved
from agent_comms.registry.registry_privacy import RegistryPrivacy
from agent_comms.registry.registry_document import RegistryEntry, RegistrySnapshot
from agent_comms.storage.locked_store import CompleteInputReader, DocumentChange, PublishedProperty
from agent_comms.storage.typed_table import (
    AttachedPracticeRebuild,
    Column,
    DurableStore,
    Generated,
    Index,
    StoreRows,
    TextStorage,
    TypedTable,
    sql_literal,
)
from agent_comms.transport.tool_result import ToolResult


@dataclass(frozen=True)
class DeliveryOverview(ToolResult):
    """Current unresolved inputs and earlier notices; the ``owner_queue`` scope was checked
    against the owner."""

    inputs: tuple[UnresolvedInput, ...]
    historical_count: Annotated[int, field_codec.WireName("historicalCount")]
    dismissed_historical_count: Annotated[
        int, field_codec.WireName("dismissedHistoricalCount")
    ]
    historical_inputs: Annotated[
        tuple[HistoricalInput, ...], field_codec.WireName("historicalInputs")
    ]
    current_scope: Annotated[
        type[InputDeliveryScope], field_codec.WireName("currentScope")
    ]


@dataclass(frozen=True, slots=True)
class InputDocument(OriginalInputs, InputLookup[InputAttempt]):
    """The stored rows one query selected; never the whole store."""

    rows: dict[InputKey, StoredInput] = field(default_factory=dict)

    def __post_init__(self) -> None:
        for key, row in self.rows.items():
            row.require_stored_key(key)

    def lookup(self, key: InputKey | None) -> InputAttempt:
        return self.rows.get(key, MissingInput())

    def record(self, *originals: ReservedInput) -> InputDocument:
        """An existing original cannot be replaced by another reservation."""
        additions = {}
        for row in originals:
            if row.key not in self.rows:
                additions.setdefault(row.key, row)
        return replace(self, rows={**self.rows, **additions}) if additions else self

    def with_harness_attempts(self, attempted: tuple[ReservedInput, ...]) -> InputDocument:
        """Reviews and dismissals annotate a bridge attempt; they don't keep it pending
        after its coordinator row settles. Native rows still win at every matching key."""
        pending = {row.key for row in attempted}
        return InputDocument({
            key: row for key, row in self.record(*attempted).rows.items()
            if key in pending or not row.origin.harness_sources()
        })

    def originals(self, keys: tuple[InputKey, ...]) -> tuple[StoredInput, ...]:
        """Capture ordered originals from their sole durable declaration owner."""
        if len(set(keys)) != len(keys):
            raise ValueError("Original input membership contains duplicate keys")
        try:
            return tuple(self.rows[key] for key in keys)
        except KeyError as error:
            raise ValueError("Original input acknowledgement is unavailable") from error

    def transition(self, keys: tuple[InputKey, ...], change) -> InputDocument:
        """Each original state decides its successor; unchanged rows stay intact."""
        successors = {
            name: row for key in keys for name, row in change(self.lookup(key)).successors(key).items()
        }
        return replace(self, rows={**self.rows, **successors}) if successors else self

    def settle_unbound(self, keys: tuple[InputKey, ...]) -> InputDocument:
        return self.transition(keys, lambda row: row.finish_unbound())

    def started_for_native(
        self, lease: TurnLeaseFence, native_id: InputId, sent_text: str,
        *, snapshot: RegistrySnapshot,
    ) -> tuple[StartedInput, ...]:
        """Original rows for one actual native user, including grouped inputs.

        Corrections and followups may own the final assistant's closest user.
        Look up that producer's exact native ID/text rather than choosing the
        initial turn input, a public event or the first matching row.
        """
        return tuple(row for row in self.rows.values()
                     if row.started_for_native(lease, native_id, sent_text, snapshot=snapshot))

    def shared_state(self, keys: tuple[InputKey, ...]) -> type[InputAttempt] | None:
        """Project only a complete, homogeneous durable observation."""
        stored = tuple(row for key in keys for row in self.lookup(key).stored_items())
        states = {type(row) for row in stored}
        if len(stored) == len(keys) and len(states) == 1:
            return states.pop()
        return None

    def all_started(self, keys) -> bool:
        return all(self.lookup(key).counts_as_started() for key in keys)

    def started_for(self, owners: frozenset[str]) -> frozenset[InputKey]:
        """Keys these owners' turns already took in; a delivered input needs no review."""
        return frozenset(_item for key, row in self.rows.items() for _item in row.started_for_owners(key) if row.owner in owners)

    def unknown(self, owners: frozenset[str]) -> tuple[StoredInput, ...]:
        return tuple(
            sorted(
                (pending for row in self.rows.values()
                 for pending in row.items_with(Unresolved, row) if pending.owner in owners),
                key=lambda row: row.order,
            )
        )


    def answered_by(
        self, lease: TurnLeaseFence, source: bus.BusReader, snapshot: RegistrySnapshot,
        target: str, *, privacy: RegistryPrivacy,
    ) -> tuple[MessageReference, ...]:
        """The bus messages the lease's turn took in that a message to target answers."""
        delivered = tuple(
            reference
            for row in sorted(self.rows.values(), key=lambda item: item.order)
            for reference in row.delivered_in(lease, privacy.namespace, snapshot).references()
        )
        return source.answering(delivered, CommandTarget.named(target), snapshot)

    def unbound_wire_inputs(self, root_id: RootId) -> dict[MessageReference, StoredInput]:
        """Original bus deliveries with positive evidence that Pi never received them."""
        return {
            reference: row
            for row in self.rows.values()
            for reference in row.unbound_delivery(root_id).references()
        }

    def delivery_overview(
        self,
        owners: frozenset[str],
        *,
        include_history: bool = False,
        scope: InputDeliveryScope = UNOBSERVED_DELIVERY_SCOPE,
    ) -> DeliveryOverview:
        current: list[UnresolvedInput] = []
        historical: list[HistoricalInput] = []
        dismissed = historical_count = 0
        for row in self.unknown(owners):
            if scope.historical_notice(row):
                dismissed += int(row.notice_dismissed)
                historical_count += int(not row.notice_dismissed)
                if include_history:
                    historical.append(
                        HistoricalInput.of(row, notice_dismissed=row.notice_dismissed))
            else:
                current.append(UnresolvedInput.of(row, scope=scope))
        return DeliveryOverview(
            tuple(current), historical_count, dismissed, tuple(historical), type(scope))


def _unresolved_kinds() -> str:
    """The unresolved members' stored names, derived from their declarations."""
    return "(" + ", ".join(
        sql_literal(member) for member in InputAttempt.members_with(Unresolved)
    ) + ")"


class InputDispositionsRows(StoreRows):
    """The tables of InputDispositions; each row declares itself one."""


@dataclass(frozen=True)
class InputDispositionRow(InputDispositionsRows, TypedTable):
    """One stored input; its lookup columns are generated from the stored row."""

    key: Annotated[InputKey, InputKeyText, Column(primary_key=True, storage=TextStorage)]
    attempt: StoredInput
    owner: ClassVar[Generated] = Generated(str, Column(generated="json_extract(attempt,'$.owner')"))
    turn_id: ClassVar[Generated] = Generated(
        str,
        Column(generated="json_extract(attempt,'$.turn_id')", nullable=True),
    )
    sequence: ClassVar[Generated] = Generated(
        int,
        Column(generated="json_extract(attempt,'$.sequence')", nullable=True),
    )
    unresolved: ClassVar[Generated] = Generated(
        bool,
        Column(generated=f"json_extract(attempt,'$.kind') IN {_unresolved_kinds()}"),
    )
    checks = ("key = json_extract(attempt,'$.key')",)
    indexes = (
        Index(("owner", "unresolved")),
        Index(("turn_id",), where="turn_id IS NOT NULL"),
    )


def _names(entries: tuple[RegistryEntry, ...]) -> frozenset[str]:
    return frozenset().union(*(entry.names for entry in entries))


def _members(column: str, values) -> tuple[str, tuple]:
    plan, = InputDispositionRow._fields_named((column,))
    values = tuple(plan.encode(value) for value in values)
    return f'"{column}" IN ({", ".join("?" for _ in values)})', values


@dataclass(frozen=True, slots=True)
class InputDispositions(DurableStore, CompleteInputReader, InputLookup[InputAttempt]):
    """Indexed durable input rows; each operation reads only the rows it names."""

    root: Path
    filename: ClassVar[str] = "input_dispositions.sqlite3"
    tables = InputDispositionsRows

    @staticmethod
    def _document(connection: sqlite3.Connection, where: str, parameters: tuple) -> InputDocument:
        return InputDocument({row.key: row.attempt for row in InputDispositionRow.select(
            connection, where=where, parameters=parameters)})

    def _select(self, where: str, parameters: tuple = ()) -> InputDocument:
        with self.snapshot() as connection:
            return self._document(connection, where, parameters)

    def _update[R](
        self, where: str, parameters: tuple,
        change: Callable[[InputDocument], DocumentChange[InputDocument, R]],
    ) -> R:
        """Change only the selected rows; the callback returns the original to skip writing."""
        with self.writing() as connection:
            original = self._document(connection, where, parameters)
            changed = change(original)
            for key, row in changed.document.rows.items():
                if original.rows.get(key) is not row:
                    InputDispositionRow(key, row).upsert(connection)
            return changed.result

    def read(self, keys: tuple[InputKey, ...]) -> InputDocument:
        return self._select(*_members("key", keys))

    def lookup(self, key: InputKey) -> InputAttempt:
        return self.read((key,)).lookup(key)

    @PublishedProperty
    def coordinator_reader(self) -> ReadableStore:
        return ReadableStore(CoordinationStore.path_in(self.root))

    def _harness_deliveries(self, owners: tuple[ThreadLookup, ...]) -> tuple[HarnessDelivery, ...]:
        with self.coordinator_reader.reader_snapshot() as db:
            return HarnessDelivery.unconfirmed_for(db, owners)

    def harness_attempts(self, entries: tuple[RegistryEntry, ...]) -> tuple[ReservedInput, ...]:
        """Uncertain harness attempts for these entries' frozen incarnations, as the inputs
        they are. Derived on every read and never stored by reading."""
        return tuple(row for row, _ in self._harness_inputs(entries))

    def _harness_inputs(
        self, entries: tuple[RegistryEntry, ...],
    ) -> tuple[tuple[ReservedInput, HarnessDelivery], ...]:
        """Keep the coordinator evidence beside its reservation for the duration of this read."""
        owners = {entry.thread.incarnation.require_recorded().lookup: entry for entry in entries}
        attempts = self._harness_deliveries(tuple(owners))
        messages = bus.Bus(bus.Bus.path_in(self.root)).input_messages_for_references(
            attempt.reference for attempt in attempts)
        return tuple(
            (ReservedInput(
                message.bus_key(entry.thread), message.seq, entry.thread.name,
                entry.claimed_generation, message.target, message.body,
                origin=HarnessAttemptOrigin(attempt.bridge, attempt.reference),
            ), attempt)
            for attempt, message in zip(attempts, messages, strict=True)
            for entry in (owners[attempt.recipient_lookup],)
        )

    @staticmethod
    def _owned_or_attempted(
        owners: frozenset[str], attempted: tuple[ReservedInput, ...],
    ) -> tuple[str, tuple]:
        """Stored unresolved rows, and every stored row of an attempted key in any state."""
        owned, owner_parameters = _members("owner", sorted(owners))
        keys, key_parameters = _members("key", tuple(row.key for row in attempted))
        return (f"(unresolved = 1 AND {owned}) OR {keys}",
                (*owner_parameters, *key_parameters))

    def unresolved(self, entries: tuple[RegistryEntry, ...]) -> InputDocument:
        """Stored unresolved inputs plus uncertain harness attempts with no stored row.
        A stored row wins in every state, so a completed input is never resurrected."""
        return self._pending(_names(entries), self.harness_attempts(entries))

    def delivery_overview(
        self, entry: RegistryEntry, *, include_history: bool, scope: InputDeliveryScope,
    ) -> DeliveryOverview:
        """A live reader and a recorded attempt establish the bridge queue. A process
        alone cannot classify old native notices as history. A settled queue stays visible."""
        queue = self._harness_inputs((entry,))
        attempted = tuple(row for row, _ in queue)
        for _ in entry.status.claimed_readers(entry.thread.name):
            lookup = entry.thread.incarnation.require_recorded().lookup
            with self.coordinator_reader.reader_snapshot() as db:
                if attempted or HarnessDelivery.select(db, recipient_lookup=lookup, limit=1):
                    scope = HarnessQueueInputDeliveryScope(
                        frozenset(row.key for row in attempted),
                        {source: delivery.outcome for row, delivery in queue
                         for source in row.origin.harness_sources()},
                    )
        return self._pending(entry.names, attempted).delivery_overview(
            entry.names, include_history=include_history, scope=scope,
        )

    def stored_unresolved(self, entries: tuple[RegistryEntry, ...]) -> InputDocument:
        """Stored unresolved inputs only. Native recovery asks this: a harness attempt supplies
        no native-recoverable reference, so recovery never reads the coordinator for one."""
        owners = _names(entries)
        return self._select(*self._owned_or_attempted(owners, ()))

    def _pending(self, owners: frozenset[str], attempted: tuple[ReservedInput, ...]) -> InputDocument:
        document = self._select(*self._owned_or_attempted(owners, attempted)).with_harness_attempts(attempted)
        return InputDocument({row.key: row for row in document.unknown(owners)})

    def in_turn(self, turn_id: TurnId) -> InputDocument:
        return self._select('"turn_id" = ?', (turn_id,))

    def record(
        self, key: InputKey, *, seq: int | None, owner: str, claim_scope: int,
        target: str, text: str,
        origin: InputOrigin = UnattributedInputOrigin(), ownership: ExitStack | None = None,
    ) -> bool:
        """Register supplied reservation rollback before publishing acceptance."""
        row = ReservedInput(key, seq, owner, claim_scope, target, text,
                            origin=origin)
        document = self.record_originals(row, ownership=ownership)
        return document.rows[key] is row

    def record_originals(
        self, *originals: ReservedInput, ownership: ExitStack | None = None,
    ) -> InputDocument:
        """Publish one original cohort; return its exact captured document."""
        def reserve(original: InputDocument) -> DocumentChange[InputDocument, InputDocument]:
            changed = original.record(*originals)
            if changed is not original and ownership is not None:
                ownership.callback(
                    self.settle_unbound,
                    tuple(key for key in changed.rows if key not in original.rows),
                )
            return DocumentChange.to(changed)

        return self._update(
            *_members("key", (row.key for row in originals)), reserve,
        )

    def reserve_turn(
        self, owner: str, turn: TurnId, claim_scope: int, text: str,
        *, ownership: ExitStack,
    ) -> SingleInputBatch:
        """Enlist rollback before publication; caller retains the original wire scope."""
        row = ReservedInput(TurnInputKey(turn), None, owner, claim_scope, owner, text)

        document = self.reserve_originals(row, ownership=ownership)
        return SingleInputBatch(document.originals((row.key,)))

    def reserve_originals(
        self, *originals: ReservedInput, ownership: ExitStack,
    ) -> InputDocument:
        """Require fresh originals, retaining the exact publication and rollback."""
        document = self.record_originals(*originals, ownership=ownership)
        if any(document.rows[row.key] is not row for row in originals):
            raise RelationViolationError("Input reservation already exists")
        return document

    def _transition(self, key: InputKey, change) -> bool:
        def update(document: InputDocument) -> DocumentChange[InputDocument, bool]:
            successor = document.transition((key,), change)
            return DocumentChange(successor, successor is not document)

        return self._update(*_members("key", (key,)), update)

    def clear_unbound(self, keys: tuple[InputKey, ...]) -> InputDocument:
        return self._update(
            *_members("key", keys),
            lambda document: DocumentChange.to(
                document.transition(keys, lambda row: row.clear_unbound())
            ),
        )

    def clear_native(self, key: InputKey, native_id: InputId, text: str) -> None:
        """Clear only the matching native input; publish nothing if it differs."""
        refusal = "Native clear differs from its original input"
        self._transition(key, lambda row: row.clear_native(native_id, text).require_moved(refusal))

    def bind(
        self, key: InputKey, *, claim_scope: int, turn_id: TurnId, native_id: InputId, text: str
    ) -> bool:
        return self.bind_originals(
            (key,), claim_scope=claim_scope, turn_id=turn_id, native_id=native_id, text=text
        )

    def bind_turn_input(
        self, keys: tuple[InputKey, ...], *, claim_scope: int, turn_id: TurnId,
        native_id: InputId, text: str,
        already_bound: bool,
    ) -> bool:
        """Bind a turn's unresolved inputs to the native input carrying them.

        ``already_bound`` (a send-now re-send) requires the existing binding to match.
        """
        document = self.read(keys)
        for row in document.rows.values():
            row.require_not_cleared()
        if any(not document.lookup(key).unresolved_claim(claim_scope) for key in keys):
            return False
        if already_bound:
            return all(document.lookup(key).matches_native(
                native_id=native_id, turn_id=turn_id, text=text
            ) for key in keys)
        return self.bind_originals(
            keys, claim_scope=claim_scope, turn_id=turn_id, native_id=native_id, text=text
        )

    def bind_originals(
        self, keys: tuple[InputKey, ...], *, claim_scope: int, turn_id: TurnId,
        native_id: InputId, text: str,
    ) -> bool:
        """Bind the complete captured original atomically; no partial batch grant."""
        def change(document: InputDocument) -> DocumentChange[InputDocument, bool]:
            if not keys or len(set(keys)) != len(keys):
                return DocumentChange(document, False)
            successors = {name: row for key in keys for name, row in document.lookup(key).bind(
                claim_scope=claim_scope, turn_id=turn_id, native_id=native_id, text=text
            ).successors(key).items()}
            if successors.keys() != set(keys):
                return DocumentChange(document, False)
            return DocumentChange(replace(document, rows={**document.rows, **successors}), True)

        return self._update(*_members("key", keys), change)

    def started(self, key: InputKey, *, turn_id: TurnId, native_id: InputId, text: str) -> bool:
        return self._transition(
            key, lambda row: row.started(turn_id=turn_id, native_id=native_id, text=text)
        )

    def context_committed(
        self,
        keys: tuple[InputKey, ...],
        *,
        lease: TurnLeaseFence,
        sent_text: str,
        context: NativeContextProof,
        snapshot: RegistrySnapshot,
    ) -> InputDocument:
        """A corroborated input proves only its exact original key batch, atomically.

        The live caller holds its registry lease and native evidence scope. Missing,
        unstarted or differently bound members refuse the complete batch before writes.
        """
        if not keys:
            raise RelationViolationError("Context acknowledgement has no original input keys")

        def acknowledge(document: InputDocument) -> DocumentChange[InputDocument, InputDocument]:
            owner = snapshot.require(lease.identity.incarnation.name)
            if (
                owner.require_turn_lease() != lease
                or snapshot.claim_generation(owner.name) != lease.claimed_generation
            ):
                raise RelationViolationError(
                    "Context acknowledgement lost its original live turn lease"
                )
            document.originals(keys)
            return DocumentChange.to(
                document.transition(
                    keys,
                    lambda row: row.context_committed(
                        lease,
                        sent_text,
                        context,
                        snapshot=snapshot,
                    ),
                )
            )

        return self._update(*_members("key", keys), acknowledge)

    def settle_unbound(self, keys: tuple[InputKey, ...]) -> InputDocument:
        """Publish one complete retirement and return that exact document cut."""
        return self._update(
            *_members("key", keys),
            lambda document: DocumentChange.to(document.settle_unbound(keys)),
        )

    def review_for_goal(
        self,
        keys: tuple[InputKey, ...],
        *,
        owners: frozenset[str],
        goal_id: GoalId,
        goal_revision: int,
        turn_id: ReportedTurnState,
        observed: tuple[InputAttempt, ...] = (),
    ) -> None:
        decision = GoalInputDecision(goal_revision, turn_id)

        def review(document: InputDocument) -> DocumentChange[InputDocument, InputDocument]:
            rows = dict(document.rows)
            for row in observed:
                if row.key not in keys or (row.key in rows and rows[row.key] != row):
                    raise ValueError("Reviewed inputs changed; inspect them again.")
                rows.setdefault(row.key, row)
            if any(
                key not in rows or rows[key].owner not in owners
                for key in keys
            ):
                raise ValueError("Reviewed inputs changed; inspect them again.")
            if not keys:
                return DocumentChange.to(document)
            return DocumentChange.to(replace(
                document,
                rows={**rows, **{key: rows[key].review(goal_id, decision) for key in keys}},
            ))

        self._update(*_members("key", keys), review)

    def dismiss_historical(
        self,
        entries: tuple[RegistryEntry, ...],
        *,
        scope: InputDeliveryScope = UNOBSERVED_DELIVERY_SCOPE,
    ) -> DeliveryOverview:
        """Dismissing an uncertain harness attempt stores it, dismissed; nothing else is stored."""
        owners = _names(entries)
        attempted = self.harness_attempts(entries)

        def dismiss(document: InputDocument) -> DocumentChange[InputDocument, InputDocument]:
            changed = {
                row.key: replace(row, notice_dismissed=True)
                for row in document.with_harness_attempts(attempted).unknown(owners)
                if scope.historical_notice(row) and not row.notice_dismissed
            }
            return DocumentChange.to(
                replace(document, rows={**document.rows, **changed}) if changed else document
            )

        return self._update(*self._owned_or_attempted(owners, attempted), dismiss).with_harness_attempts(
            attempted).delivery_overview(owners, scope=scope)


@dataclass(frozen=True)
class ScopedInputDispositions(InputDispositions, declared_name=None):
    """One lazy input snapshot, closed by the original presentation batch."""

    scope: ExitStack

    @cached_property
    def connection(self) -> sqlite3.Connection:
        return self.scope.enter_context(super().snapshot())

    @contextmanager
    def snapshot(self):
        yield self.connection


@dataclass(frozen=True, slots=True)
class SnapshotInputDispositions(InputDispositions, declared_name=None):
    """The same unresolved projection, with harness rows from an active source cut.

    ``root`` names the retained bus and complete suppression ledger. The caller
    owns their consistent capture and this attachment's lifetime. This transient
    view declares no file/schema, writes no synthetic attempt and grants no replay.
    """

    original: AttachedPracticeRebuild

    def _harness_deliveries(self, owners: tuple[ThreadLookup, ...]) -> tuple[HarnessDelivery, ...]:
        return HarnessDelivery.unconfirmed_for(
            self.original.destination, owners, table_source=self.original.source,
        )

    def retain_unresolved(self, entries: tuple[RegistryEntry, ...]) -> InputDocument:
        """Seed original attempt groups selected by the ordinary unresolved reader.

        The complete copied ledger owns suppression in every state. This offline
        selection reuses the same attachment and producer a second time, rather
        than restating its key/outcome/suppression decisions. An unresolved ledger
        row may keep an additional original attempt witness at its key; it still
        wins the projection. No native association is inferred from a scalar id.
        """
        selected = self.unresolved(entries)
        recipients = {entry.thread.name: entry.thread.incarnation.require_recorded().lookup
                      for entry in entries}
        for attempted in self.harness_attempts(entries):
            if attempted.key in selected.rows:
                for source in attempted.origin.harness_sources():
                    HarnessDelivery.retain_attempt(
                        self.original, recipients[attempted.owner], source,
                    )
        return selected
