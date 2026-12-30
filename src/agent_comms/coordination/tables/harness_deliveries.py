"""Harness delivery attempts: what a bridge did with one bus message for one recipient.

The bus owns the message, so an attempt keeps only its reference. The attempt commits in
the same coordinator write as the claim step it causes, and the inbox reads consumption
from these rows beside the claims, from one store.
"""

from __future__ import annotations

import sqlite3
from abc import ABC, abstractmethod
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, fields
from typing import Annotated, Self

from agent_comms.cli_bridges.delivery_outcome import Outcome, UnconfirmedOutcome
from agent_comms.cli_bridges.harness_delivery_states import MonitorEvidence, UnrecordedMonitor
from agent_comms.coordination.errors import IdentityConflict
from agent_comms.coordination.schema import CoordinatorRow, SequencedMessageReference
from agent_comms.coordination.tables.assignments import AssignmentState, WakeAssignment
from agent_comms.coordination.tables.notification_evidence import BumpsNotificationEvidenceRevision
from agent_comms.coordination.tables.participants import RecipientParticipantTable
from agent_comms.execution.agent_backend import HarnessSession
from agent_comms.execution.input_origin import HarnessAttemptOrigin
from agent_comms.messaging.message_reference import MessageReference
from agent_comms.nominal.field_codec import MessageId, ThreadLookup, TranscriptRecordId
from agent_comms.storage.typed_table import (
    LOCAL_TABLE_SOURCE,
    AttachedPracticeRebuild,
    Column,
    ForeignKey,
    FrozenColumn,
    ImmutableRows,
    Index,
    NoDelete,
    RetainsChildren,
    TableSchema,
    TableSource,
)

_HARNESS_DELIVERY_KEY_COLUMNS: tuple[str, ...] = ("bridge", "recipient_lookup", "message_id")

@dataclass(frozen=True, slots=True)
class HarnessMessageKey(CoordinatorRow, declared_name=None):
    """Primary-key identity of a message attempted in one bridge session for one recipient."""

    bridge: Annotated[type[HarnessSession], FrozenColumn(primary_key=True)]
    recipient_lookup: Annotated[ThreadLookup, FrozenColumn(primary_key=True)]
    message_id: Annotated[MessageId, FrozenColumn(primary_key=True)]

    @classmethod
    def key_mapping(
        cls, bridge: type[HarnessSession], recipient_lookup: ThreadLookup, message_id: MessageId
    ) -> dict[str, object]:
        return dict(
            zip(
                (entry.name for entry in fields(HarnessMessageKey)),
                (bridge, recipient_lookup, message_id),
                strict=True,
            )
        )


class HarnessClaimSettlement(ABC):
    @abstractmethod
    def settle_harness_inputs(
        self,
        db: sqlite3.Connection,
        recipient_lookup: ThreadLookup,
        sources: Sequence[MessageReference],
        steps: Callable[[AssignmentState], tuple[type[AssignmentState], ...]],
    ) -> None: ...


@dataclass(frozen=True, slots=True)
class HarnessDelivery(
    BumpsNotificationEvidenceRevision,
    RetainsChildren,
    NoDelete,
    SequencedMessageReference,
    RecipientParticipantTable,
    HarnessMessageKey,
    declared_name="harness_deliveries",
):
    """One original attempt to put a bus message into a recipient's harness session."""

    seq: Annotated[int, FrozenColumn(check="seq > 0")]
    outcome: Annotated[type[Outcome], Column(index=True)]
    monitor: MonitorEvidence = field(default_factory=UnrecordedMonitor)

    unique = (("bridge", "recipient_lookup", "seq"),)
    indexes = (Index(("recipient_lookup", "seq", "message_id"), unique=False, where=None),)
    """The inbox asks per delivered message whether any bridge attempted it for this recipient."""

    @classmethod
    def retain_attempt(
        cls, original: AttachedPracticeRebuild, recipient: ThreadLookup,
        attempt: HarnessAttemptOrigin,
    ) -> int:
        """Keep the original keyed attempt and reject a different full message reference."""
        key = cls.key_mapping(attempt.bridge, recipient, attempt.reference.message_id)
        changed = original.retain_keys(cls, (key,))
        retained = cls.require(original.destination, table_source=LOCAL_TABLE_SOURCE, **key)
        if retained.reference != attempt.reference:
            raise IdentityConflict("Retained harness attempt names another message sequence")
        return changed

    @classmethod
    def retain_required_rows(
        cls, original: AttachedPracticeRebuild, schema: type[TableSchema],
    ) -> int:
        """Keep original observation parts and every existing claim on these attempts."""
        changed = super().retain_required_rows(original, schema)
        for delivery in cls.select(original.destination):
            claims = WakeAssignment.for_harness_sources(
                original.destination, delivery.recipient_lookup, (delivery.reference,),
                table_source=original.source,
            )
            changed += original.retain_keys(WakeAssignment, tuple(
                {"assignment_id": claim.assignment_id} for claim in claims
            ))
        return changed

    def identity(self) -> tuple[type[HarnessSession], ThreadLookup, MessageId]:
        return self.bridge, self.recipient_lookup, self.message_id

    def stored(self, db: sqlite3.Connection) -> tuple[Self, ...]:
        """This attempt as stored; one stored at another sequence is another message."""
        rows = type(self).select(db, bridge=self.bridge, recipient_lookup=self.recipient_lookup,
                                 message_id=self.message_id)
        if rows and rows[0].seq != self.seq:
            raise IdentityConflict(
                f"message {self.message_id} was attempted at {rows[0].seq}, not {self.seq}")
        return tuple(rows)

    def write(self, db: sqlite3.Connection) -> None:
        self.stored(db)
        self.upsert(db)

    def first_write(self, db: sqlite3.Connection) -> bool:
        """Store a new attempt; False when this message was already attempted."""
        if self.stored(db):
            return False
        self.insert(db)
        return True

    def settle_claims(self, assignments: HarnessClaimSettlement, db: sqlite3.Connection) -> None:
        """What this attempt means for the recipient's claim on its message: the claim left the
        native queue, then took the steps this outcome proves. Each phase reads the claim as it
        stands, so a claim accepted after the attempt ends where one that existed before it
        would; a claim already settled keeps its state."""
        for steps in (self.monitor.claim_handoff, self.monitor.claim_steps):
            assignments.settle_harness_inputs(db, self.recipient_lookup, (self.reference,), steps)

    def begin(self, assignments: HarnessClaimSettlement, db: sqlite3.Connection) -> bool:
        """The claim leaves the native queue in the same write that stores the attempt, so no
        crash lets a later native owner replay it. False when it was already attempted."""
        self.settle_claims(assignments, db)
        return self.first_write(db)

    def record(self, assignments: HarnessClaimSettlement, db: sqlite3.Connection) -> None:
        """The attempt's outcome and the claim steps it declares commit together."""
        self.settle_claims(assignments, db)
        self.write(db)

    def apply(self, change: Callable[[HarnessDelivery], HarnessDelivery],
              assignments: HarnessClaimSettlement, db: sqlite3.Connection) -> HarnessDelivery:
        """Change the attempt as stored inside this write, never the copy a caller read
        earlier: a confirmation landing between that read and this write stays recorded."""
        stored, = self.stored(db)
        return stored.outcome.settle(change(stored), assignments, db)

    @classmethod
    def for_recipients(cls, db: sqlite3.Connection,
                       keys: Sequence[tuple[ThreadLookup, MessageReference]]) -> tuple[Self, ...]:
        """Every bridge's attempt on exactly these (recipient, original) keys, probed through
        the recipient/seq/message index; no read walks the attempt history."""
        return tuple(sorted(
            cls.select_keys(db, tuple(
                {"recipient_lookup": lookup, "seq": reference.seq, "message_id": reference.message_id}
                for lookup, reference in keys)),
            key=lambda row: (row.seq, row.recipient_lookup, row.bridge.declared_name),
        ))

    @classmethod
    def unconfirmed_for(
        cls, db: sqlite3.Connection, owners: tuple[ThreadLookup, ...], *,
        table_source: TableSource = LOCAL_TABLE_SOURCE,
    ) -> tuple[Self, ...]:
        """Original uncertain attempts for these incarnations, in message order.

        The outcome family owns membership; declared columns own query encoding.
        A source attachment changes location, not the stored outcome or identity.
        """
        outcomes = Outcome.members_with(UnconfirmedOutcome)
        keys = tuple(
            {"recipient_lookup": owner, "outcome": outcome}
            for owner in owners for outcome in outcomes
        )
        return tuple(sorted(cls.select_keys(db, keys, table_source=table_source),
                            key=lambda row: row.seq))

    @classmethod
    def latest(cls, db: sqlite3.Connection, bridge: type[HarnessSession],
               recipient_lookup: ThreadLookup) -> tuple[MessageReference, ...]:
        """The newest attempt of this bridge for this recipient, uncertain emissions included."""
        return tuple(row.reference for row in cls.select(
            db, bridge=bridge, recipient_lookup=recipient_lookup,
            order_by=("seq",), descending=True, limit=1))


@dataclass(frozen=True, slots=True)
class HarnessObservedPart(ImmutableRows, HarnessMessageKey, declared_name="harness_observed_parts"):
    """One part of an attempted message as the harness transcript showed it."""

    number: Annotated[int, FrozenColumn(primary_key=True, check="number > 0")]
    sender: str
    body: str
    record_id: TranscriptRecordId
    timestamp: float

    @classmethod
    def references(cls) -> tuple[ForeignKey, ...]:
        return (ForeignKey.same(HarnessDelivery, *_HARNESS_DELIVERY_KEY_COLUMNS),)

    def identity(self) -> tuple[type[HarnessSession], ThreadLookup, MessageId, int]:
        return self.bridge, self.recipient_lookup, self.message_id, self.number

    def stored(self, db: sqlite3.Connection) -> tuple[Self, ...]:
        return tuple(type(self).select(db, bridge=self.bridge, recipient_lookup=self.recipient_lookup,
                                       message_id=self.message_id, number=self.number))

    @classmethod
    def of(cls, db: sqlite3.Connection, delivery: HarnessDelivery) -> tuple[Self, ...]:
        return tuple(cls.select(db, bridge=delivery.bridge, recipient_lookup=delivery.recipient_lookup,
                                message_id=delivery.message_id, order_by=("number",)))
