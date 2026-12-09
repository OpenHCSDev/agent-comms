"""Assignment rows own their SQL constraints and lifecycle relations."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, replace
from typing import Annotated, ClassVar, Self

from agent_comms.coordination.assignment_states import AssignmentState, EngagedAssignment
from agent_comms.coordination.contracts import (
    MAX_IDENTIFIER_CHARS,
    POLICY_VERSION,
    RESOLVER_VERSION,
    require_bounded,
    require_nonempty,
    validate_execution_id,
)
from agent_comms.coordination.errors import IdentityConflict
from agent_comms.coordination.schema import CoordinatorRow
from agent_comms.coordination.tables.notification_evidence import BumpsNotificationEvidenceRevision
from agent_comms.coordination.tables.executions import ExecutionRecord
from agent_comms.coordination.tables.participants import Participants
from agent_comms.coordination.tables.responses import ResponseObligation
from agent_comms.messaging.envelope_claim_transitions import AssignmentBinding
from agent_comms.messaging.frozen_recipient import FrozenRecipient
from agent_comms.messaging.message_reference import MessageReference
from agent_comms.nominal.field_codec import (
    AssignmentId,
    MessageId,
    SnapshotExclude,
    ThreadLookup,
    WireName,
    projected,
)
from agent_comms.storage.typed_table import (
    LOCAL_TABLE_SOURCE,
    Column,
    FirstValueState,
    ForeignKey,
    FrozenColumn,
    Generated,
    GuardedInserts,
    ImmutableRows,
    IncrementingColumn,
    Index,
    LifecycleChanges,
    LifecycleTransitions,
    MonotoneColumns,
    NoDelete,
    NonDecreasing,
    RequiredColumn,
    TableSource,
    WriteOnceColumns,
)
from agent_comms.waking.wake_policy import (
    MessageAudience,
    WakeDecision,
)


@dataclass(frozen=True, slots=True)
class WakeAssignment(
    BumpsNotificationEvidenceRevision,
    WriteOnceColumns,
    FirstValueState,
    RequiredColumn,
    LifecycleTransitions,
    LifecycleChanges,
    IncrementingColumn,
    MonotoneColumns,
    NoDelete,
    CoordinatorRow,
    declared_name="wake_claims",
):
    write_once_columns = ('triage_verdict', 'execution_id', 'exact_target')
    initial_value_column = 'execution_id'
    initial_value_state = EngagedAssignment
    dependent_column = 'exact_target'
    required_column = 'execution_id'

    column_orders = (NonDecreasing(('updated_at_ms',)),)

    @property
    def recipient_identity(self):
        return FrozenRecipient(self.recipient_lookup, self.recipient)

    def require_selected_source(self, initial, owner) -> None:
        if self.recipient_identity != FrozenRecipient(
            owner.incarnation.lookup, owner.name
        ):
            raise IdentityConflict("wake frame does not match a committed recipient")
        self.require_committed_source(initial)

    def require_committed_source(self, initial) -> None:
        if self.source != MessageReference(initial.message.seq, initial.message.message_id):
            raise IdentityConflict("wake frame does not match a committed source")
        expected = WakeDecision(self.recipient_lookup, self.audience, self.lifecycle.mode)
        selected = sum(
            recipient == self.recipient_identity and decision == expected
            for recipient, decision in zip(
                initial.recipients, initial.decisions, strict=True
            )
        )
        if selected != 1:
            raise IdentityConflict("wake frame requires one selected N/K recipient")

    def require_initial_decision(self) -> None:
        initial = replace(
            self,
            lifecycle=self.lifecycle.mode.initial_state()(),
            updated_at_ms=self.accepted_at_ms,
            revision=1,
        )
        if (
            self != initial
            or self.resolver_version != RESOLVER_VERSION
            or self.policy_version != POLICY_VERSION
        ):

            raise IdentityConflict("claim acceptance requires initial frozen decision")

    def require_same_acceptance(self, candidate: WakeAssignment) -> None:
        # Only lifecycle progress may differ from the original accepted row.
        progress = replace(
            candidate,
            lifecycle=self.lifecycle,
            updated_at_ms=self.updated_at_ms,
            revision=self.revision,
        )
        if self != progress or self.lifecycle.mode != candidate.lifecycle.mode:

            raise IdentityConflict("accepted claim identity conflicts")

    @property
    def source(self) -> MessageReference:
        return MessageReference(self.wire_seq, self.message_id)

    @classmethod
    def for_harness_sources(
        cls, db: sqlite3.Connection, recipient_lookup: ThreadLookup,
        sources: Sequence[MessageReference], *,
        table_source: TableSource = LOCAL_TABLE_SOURCE,
    ) -> Iterator[Self]:
        """Existing claims for these original messages, including settled claims.

        Sequence finds candidates through the declared unique key; the complete
        reference must still agree. A conflicting message refuses rather than
        disappearing from selection. An attempt need not already have a claim.
        """
        claims = cls.select_keys(db, tuple(
            {"recipient_lookup": recipient_lookup, "wire_seq": source.seq} for source in sources
        ), table_source=table_source)
        for claim in claims:
            if claim.source not in sources:
                raise IdentityConflict("harness delivery names another message at this sequence")
            yield claim

    def require_engaged_binding(self) -> AssignmentBinding:
        engagement = self.lifecycle.require_engagement()
        return AssignmentBinding(
            self.assignment_id,
            self.revision,
            self.recipient_lookup,
            self.source,
            engagement.execution_id,
        )

    assignment_id: Annotated[
        AssignmentId,
        WireName("claim_id"),
        FrozenColumn(primary_key=True),
    ]
    recipient: Annotated[str, FrozenColumn(check="length(recipient) BETWEEN 1 AND 256")]
    recipient_lookup: Annotated[ThreadLookup, FrozenColumn()]
    wire_seq: Annotated[int, FrozenColumn(check="wire_seq > 0", index=True)]
    message_id: Annotated[MessageId, FrozenColumn()]
    audience: Annotated[MessageAudience, FrozenColumn()]
    lifecycle: Annotated[AssignmentState, SnapshotExclude()]
    accepted_at_ms: Annotated[int, FrozenColumn(check="accepted_at_ms >= 0")]
    updated_at_ms: Annotated[int, Column(check="updated_at_ms >= accepted_at_ms")]
    revision: Annotated[int, Column(check="revision > 0")] = 1
    resolver_version: Annotated[
        str, FrozenColumn(check="length(resolver_version) BETWEEN 1 AND 256")
    ] = RESOLVER_VERSION
    policy_version: Annotated[
        str, FrozenColumn(check="length(policy_version) BETWEEN 1 AND 256")
    ] = POLICY_VERSION

    @projected(view=SnapshotExclude, name="disposition")
    def snapshot_disposition(self):
        return type(self.lifecycle)

    @projected(view=SnapshotExclude, name="wake_mode")
    def snapshot_wake_mode(self):
        return type(self.lifecycle.mode)

    @projected(view=SnapshotExclude, name="triage_verdict")
    def snapshot_triage_verdict(self):
        verdict = self.lifecycle.verdict
        return verdict

    @projected(view=SnapshotExclude, name="execution_id")
    def snapshot_execution_id(self):
        return self.lifecycle.execution_id

    @projected(view=SnapshotExclude, name="exact_target")
    def snapshot_exact_target(self):
        return self.lifecycle.exact_target

    def __post_init__(self) -> None:
        for field, value in (
            ("claim_id", self.assignment_id),
            ("recipient", self.recipient),
            ("recipient_lookup", self.recipient_lookup),
            ("message_id", self.message_id),
            ("resolver_version", self.resolver_version),
            ("policy_version", self.policy_version),
        ):
            require_nonempty(value, field)
            require_bounded(value, field, MAX_IDENTIFIER_CHARS)
        if self.lifecycle.exact_target is not None:
            require_nonempty(self.lifecycle.exact_target, "exact_target")
            require_bounded(self.lifecycle.exact_target, "exact_target", MAX_IDENTIFIER_CHARS)
        if self.lifecycle.execution_id is not None:
            validate_execution_id(self.lifecycle.execution_id)
        if self.wire_seq <= 0 or self.revision <= 0:
            raise ValueError("wire_seq and revision must be positive")
        if self.accepted_at_ms < 0 or self.updated_at_ms < self.accepted_at_ms:
            raise ValueError("claim timestamps are inconsistent")

    exact_target: ClassVar[Generated] = Generated(
        str,
        Column(
            generated="json_extract(lifecycle, '$.decision.exact_target')",
            check="exact_target IS NULL OR length(exact_target) BETWEEN 1 AND 256",
            nullable=True,
        ),
    )
    wake_mode: ClassVar[Generated] = Generated(
        str,
        FrozenColumn(generated="({assignment_mode})", check="wake_mode IN ({wake_names})"),
    )
    triage_verdict: ClassVar[Generated] = Generated(
        str,
        Column(
            generated="({assignment_verdict})",
            check="triage_verdict IS NULL OR triage_verdict IN ('ignore', 'engage')",
            nullable=True,
        ),
    )
    disposition: ClassVar[Generated] = Generated(
        str,
        Column(
            generated="json_extract(lifecycle, '$.kind')",
            check="disposition IN ({assignment_names})",
        ),
    )
    execution_id: ClassVar[Generated] = Generated(
        str,
        Column(
            generated="json_extract(lifecycle, '$.decision.execution_id')",
            nullable=True,
        ),
    )
    claim_status_kind: ClassVar[Generated] = Generated(
        str,
        Column(generated="CASE WHEN execution_id IS NOT NULL THEN disposition END", nullable=True),
    )
    checks = ("COALESCE(({assignment_binding}), 0)",)
    unique = (("recipient_lookup", "wire_seq"), ("assignment_id", "execution_id"))
    pending_index: ClassVar[Index] = Index(
        ("recipient_lookup", "wire_seq", "assignment_id"), where="{pending_assignments}")
    """A recipient's pending claims in wire order. Every drain asks for the next one; scanned
    through (recipient_lookup, wire_seq) the ask read each claim the recipient ever had after
    its cursor, up to 3,700 rows and 5 ms, to find none or one (2026-11-13)."""
    indexes = (Index(("execution_id",), unique=False, where=None), pending_index)

    @classmethod
    def references(cls):
        return (
            ForeignKey(columns=("recipient_lookup",), target=Participants, target_columns=("participant_lookup",)),
            ForeignKey(columns=("execution_id",), target=ExecutionRecord, target_columns=("execution_id",)),
            ForeignKey(
                columns=("execution_id", "exact_target"), target=ResponseObligation,
                target_columns=("execution_id", "exact_target"), deferred=True,
            ),
            ForeignKey(
                columns=("execution_id", "assignment_id"),
                target=ExecutionAssignmentLink,
                target_columns=("execution_id", "assignment_id"),
                deferred=True,
            ),
            ForeignKey(
                columns=("execution_id", "claim_status_kind"),
                target=ExecutionRecord,
                target_columns=("execution_id", "claim_status_kind"),
                deferred=True,
            ),
        )

@dataclass(frozen=True, slots=True)
class ExecutionAssignmentLink(
    BumpsNotificationEvidenceRevision,
    GuardedInserts, ImmutableRows, CoordinatorRow, declared_name="execution_claims"
):

    insert_condition = """(NOT EXISTS (SELECT 1 FROM executions e
        WHERE e.execution_id = NEW.execution_id AND e.status IN ({unstarted_execution_names}))
        OR NEW.ordinal != (SELECT count(*) FROM execution_claims
        WHERE execution_id = NEW.execution_id)) OR (NOT EXISTS (
        SELECT 1 FROM executions e JOIN wake_claims c ON c.execution_id = e.execution_id
        WHERE e.execution_id = NEW.execution_id AND c.assignment_id = NEW.assignment_id
        AND c.exact_target IS NOT NULL AND c.recipient_lookup = e.owner_lookup ))"""

    execution_id: Annotated[str, Column(primary_key=True)]
    assignment_id: Annotated[AssignmentId, WireName("claim_id"), Column(unique=True)]
    ordinal: Annotated[int, Column(primary_key=True, check="ordinal>=0")]
    unique = (("execution_id", "assignment_id"),)

    def __post_init__(self) -> None:
        validate_execution_id(self.execution_id)
        require_nonempty(self.assignment_id, "claim_id")
        require_bounded(self.assignment_id, "claim_id", MAX_IDENTIFIER_CHARS)
        if self.ordinal < 0:
            raise ValueError("execution claim ordinal cannot be negative")

    @classmethod
    def references(cls):
        return (
            ForeignKey(columns=("execution_id",), target=ExecutionRecord, target_columns=("execution_id",), on_delete="RESTRICT"),
            ForeignKey(
                columns=("assignment_id", "execution_id"), target=WakeAssignment, target_columns=("assignment_id", "execution_id")
            ),
        )
