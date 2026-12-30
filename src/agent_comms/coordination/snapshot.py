"""Cross-record recovery consistency and retry authorization."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated

from agent_comms.coordination.attempt_states import SucceededAttempt, TerminalAttempt
from agent_comms.coordination.errors import (
    IdentityConflict,
    CoordinationError,
    CoordinationError,
    RecoveryBlocked,
    StaleFence,
)
from agent_comms.coordination.execution_states import CompletedExecution
from agent_comms.coordination.reason_codes import ReasonCode
from agent_comms.coordination.schema import COORDINATION_SNAPSHOT_VERSION
from agent_comms.coordination.session import CoordinationCapture, NativeCapture
from agent_comms.coordination.tables.assignments import ExecutionAssignmentLink, WakeAssignment
from agent_comms.coordination.tables.attempts import (
    AttemptRecord,
    NoPreviousAttempt,
    PreviousAttempt,
)
from agent_comms.coordination.tables.executions import (
    CurrentExecutions,
    ExecutionRecord,
    NoPointedAttempt,
    NoPointedExecution,
    PointerAttempt,
    PointerExecution,
    ReplayAssessment,
    ReplayAssessments,
)
from agent_comms.coordination.tables.publications import PublicationEvidence, PublicationIntents
from agent_comms.coordination.tables.recovery import RecoveryAudit
from agent_comms.coordination.tables.responses import ResponseObligation
from python_introspect.nominal.field_codec import (
    SnapshotExclude,
    SnapshotName,
    WireName,
    boundary_decoder,
    projected,
)
from agent_comms.nominal.field_codec import ThreadLookup
from python_introspect.nominal.lifecycle_capability import Active, Complete

@dataclass(frozen=True, slots=True)
class RecoverySnapshot:
    """Deterministic, token-free primitive projection of one execution."""

    execution: ExecutionRecord
    attempt: AttemptRecord | None
    assignments: Annotated[tuple[WakeAssignment, ...], WireName("claims")]
    links: Annotated[
        tuple[ExecutionAssignmentLink, ...], SnapshotName("execution_claims")
    ]
    replay: ReplayAssessment
    obligations: tuple[ResponseObligation, ...]
    publication_intents: tuple[PublicationIntents, ...]
    publication_evidence: Annotated[
        tuple[PublicationEvidence, ...], WireName("publication_receipts")
    ]
    last_recovery: RecoveryAudit | None
    current_execution_id: PointerExecution
    current_attempt_ordinal: PointerAttempt
    pointer_revision: int
    is_current: bool
    snapshot_version: int = COORDINATION_SNAPSHOT_VERSION

    def require_wire_responses(self) -> tuple[ResponseObligation, ...]:
        if not self.assignments or not self.obligations:
            raise IdentityConflict("wire response requires original claims and obligations")
        return self.obligations

    def require_wire_response(self, exact_target: str) -> ResponseObligation:
        obligation = ResponseObligation.response_record(self.require_wire_responses(), exact_target)
        if obligation is None:
            raise IdentityConflict("response route is absent from original obligations")
        return obligation

    def require_final_response(
        self, recipient_lookup: ThreadLookup, exact_target: str
    ) -> ResponseObligation:
        if self.execution.owner_lookup != recipient_lookup:
            raise StaleFence("response turn belongs to a different SQL recipient")
        self.execution.lifecycle.require_final_response()
        self.require_attempt().lifecycle.require_final_response()
        return self.require_wire_response(exact_target)

    def require_preparation(self, exact_target: str) -> ResponseObligation:
        obligation = self.require_wire_response(exact_target)
        obligation.lifecycle.require_preparation()
        return obligation

    def require_existing_preparation(self, candidate) -> None:
        obligation = self.require_wire_response(candidate.target)
        obligation.lifecycle.require_existing_preparation()
        intent = ResponseObligation.response_record(self.publication_intents, candidate.target)
        if intent is None or not intent.matches_request(self.execution.execution_id, candidate):
            raise IdentityConflict("prepared response envelope conflicts")

    def require_publishing_intent(self, exact_target: str, registry) -> tuple[PublicationIntents, ResponseObligation]:
        if len(self.publication_intents) != len(self.require_wire_responses()):
            raise IdentityConflict("all original response bodies must be frozen before first append")
        obligation = self.require_wire_response(exact_target)
        obligation.lifecycle.require_publishing()
        intent = ResponseObligation.response_record(self.publication_intents, exact_target)
        if intent is None or registry.require(intent.message.sender).incarnation.lookup != self.execution.owner_lookup:
            raise IdentityConflict("no frozen publishing intent for current owner")
        return intent, obligation

    def require_published_evidence(self, exact_target: str):
        intent = ResponseObligation.response_record(self.publication_intents, exact_target)
        acknowledgement = ResponseObligation.response_record(self.publication_evidence, exact_target)
        if intent is None or acknowledgement is None:
            raise StaleFence("response route has no frozen publication evidence")
        return intent, acknowledgement

    def completed_response(self) -> bool:
        return bool(self.execution.lifecycle.items_with(Complete, self))

    @property
    @boundary_decoder
    def previous_attempt(self) -> PreviousAttempt:
        return self.attempt if self.attempt is not None else NoPreviousAttempt()

    def require_attempt(self) -> AttemptRecord:
        return self.previous_attempt.require_attempt()

    def require_current_attempt(self) -> AttemptRecord:
        if not self.is_current:
            raise StaleFence("attempt fence is not current")
        return self.require_attempt()

    def __post_init__(self) -> None:
        if self.pointer_revision < 0:
            raise ValueError("pointer_revision cannot be negative")
        if self.snapshot_version != COORDINATION_SNAPSHOT_VERSION:
            raise ValueError("unsupported snapshot version")
        self.validate_membership()
        self.validate_attempt_identity()
        self.validate_current_pointer()
        self.validate_response_route()
        self.validate_publication_receipt()
        self.execution.lifecycle.validate_snapshot(self, self.retry_authorized)

    def validate_membership(self) -> None:
        execution = self.execution
        execution_id = execution.execution_id
        self.replay.require_execution(execution_id)
        related = (
            *self.obligations,
            *self.publication_intents,
            *self.publication_evidence,
            self.last_recovery,
        )
        if any(
            record is not None and record.execution_id != execution_id for record in related
        ) or any(
            assignment.lifecycle.execution_id != execution_id for assignment in self.assignments
        ):
            raise CoordinationError("snapshot records belong to another execution")
        assignment_ids = tuple(assignment.assignment_id for assignment in self.assignments)
        if (
            tuple(link.assignment_id for link in self.links) != assignment_ids
            or tuple(link.ordinal for link in self.links) != tuple(range(len(self.assignments)))
            or any(link.execution_id != execution_id for link in self.links)
        ):
            raise CoordinationError(
                "snapshot execution-claim links disagree with ordered claims"
            )
        if len(assignment_ids) != len(set(assignment_ids)) or any(
            assignment.recipient_lookup != execution.owner_lookup for assignment in self.assignments
        ):
            raise CoordinationError("snapshot claims have duplicate IDs or wrong owner")
        assignment_kind = execution.lifecycle.assignment_state()
        if any(
            type(assignment.lifecycle) is not assignment_kind for assignment in self.assignments
        ):
            raise CoordinationError("snapshot claims disagree with execution disposition")

    @property
    def has_attempt(self) -> bool:
        return self.attempt is not None

    def validate_attempt_identity(self) -> None:
        execution = self.execution
        execution_id = execution.execution_id
        attempt = self.attempt
        if execution.lifecycle.has_attempt_ordinal != self.has_attempt:
            raise CoordinationError("snapshot attempt does not match execution reference")
        if attempt is not None and (
            (attempt.execution_id, attempt.attempt_ordinal, attempt.owner_lookup)
            != (execution_id, execution.lifecycle.current_attempt_ordinal, execution.owner_lookup)
        ):
            raise CoordinationError("snapshot attempt identity/owner mismatch")
        if attempt is not None and not execution.lifecycle.accepts_attempt(attempt.lifecycle):
            raise CoordinationError("snapshot status/attempt phase mismatch")

    def validate_current_pointer(self) -> None:
        execution = self.execution
        execution_id = execution.execution_id
        attempt = self.attempt
        if self.current_execution_id.is_pointed() != self.current_attempt_ordinal.is_pointed():
            raise CoordinationError("snapshot pointer tuple is incomplete")
        if self.is_current != (
            self.current_execution_id.otherwise(None) == execution_id
            and self.current_attempt_ordinal.otherwise(None) == execution.lifecycle.current_attempt_ordinal
            and bool(execution.lifecycle.items_with(Active, attempt))
            and attempt is not None
            and attempt.lifecycle.accepts_active_execution()
        ):
            raise CoordinationError("snapshot current pointer is inconsistent")

    def validate_response_route(self) -> None:
        self.execution.origin.validate_routes(self.assignments, self.obligations)
        expected = {row.lifecycle.exact_target for row in self.assignments}
        targets = tuple(row.exact_target for row in self.obligations)
        if len(set(targets)) != len(targets) or set(targets) != expected:
            raise CoordinationError("response obligations differ from original claim routes")
        for records in (self.publication_intents, self.publication_evidence):
            routes = tuple(row.exact_target for row in records)
            if len(set(routes)) != len(routes) or not set(routes) <= expected:
                raise CoordinationError("publication routes differ from original obligations")

    def validate_publication_receipt(self) -> None:
        for obligation in self.obligations:
            target = obligation.exact_target
            intent = ResponseObligation.response_record(self.publication_intents, target)
            acknowledgement = ResponseObligation.response_record(self.publication_evidence, target)
            obligation.lifecycle.validate_publication(intent, acknowledgement)

    @projected(view=SnapshotExclude)
    def can_retry(self) -> bool:
        return self.execution.lifecycle.can_retry(
            authorized=self.retry_authorized,
            attempt=self.attempt.lifecycle if self.attempt is not None else None,
            is_current=self.is_current,
        )

    def settle(
        self, session, outcome, reason_code: ReasonCode,
        boundary: CoordinationCapture,
        *, allow_unanswered_broadcast: bool = False,
    ) -> None:
        db = session._connection
        execution, attempt = self.execution, self.attempt
        if not boundary.can_settle_publications(self):
            raise CoordinationError("publication requires bus-keyed acknowledgement resolution")
        if (
            attempt is None
            or not self.is_current
            or not (attempt.lifecycle.backend_done and attempt.lifecycle.process_dead)
        ):
            raise RecoveryBlocked("settlement requires exact final done/death evidence")
        ReplayAssessments.accumulate(db, execution.execution_id, outcome.replay_contribution)
        execution_state, response = outcome.disposition(self, attempt)
        boundary.release_resources(self, outcome)
        now = session.now(max(execution.updated_at_ms, attempt.updated_at_ms))
        AttemptRecord.update(
            db,
            where="execution_id=? AND attempt_ordinal=?",
            parameters=(execution.execution_id, attempt.attempt_ordinal),
            lifecycle=outcome,
            revision=attempt.revision + 1,
            updated_at_ms=now,
            reason_code=reason_code,
        )
        def _update_obligations() -> None:
            for obligation in self.obligations:
                ResponseObligation.update(
                    db,
                    where="execution_id=? AND exact_target=?",
                    parameters=(execution.execution_id, obligation.exact_target),
                    lifecycle=response,
                    revision=obligation.revision + 1,
                    updated_at_ms=session.now(obligation.updated_at_ms),
                    reason_code=reason_code,
                )

        if allow_unanswered_broadcast:
            _update_obligations()
        ExecutionRecord.update(
            db,
            where="execution_id=?",
            parameters=(execution.execution_id,),
            lifecycle=execution_state,
            revision=execution.revision + 1,
            updated_at_ms=now,
            reason_code=reason_code,
        )
        if not allow_unanswered_broadcast:
            _update_obligations()
        for assignment in self.assignments:
            WakeAssignment.update(
                db,
                where="assignment_id=?",
                parameters=(assignment.assignment_id,),
                lifecycle=execution_state.assignment_state().build(
                    assignment.lifecycle.mode,
                    assignment.lifecycle.execution_id,
                    assignment.lifecycle.exact_target,
                ),
                revision=assignment.revision + 1,
                updated_at_ms=session.now(assignment.updated_at_ms),
            )
        CurrentExecutions.update(
            db,
            where="owner_lookup=?",
            parameters=(execution.owner_lookup,),
            execution_id=NoPointedExecution(),
            attempt_ordinal=NoPointedAttempt(),
            pointer_revision=self.pointer_revision + 1,
        )

    def finish_publications(self, session, boundary: NativeCapture) -> None:
        """Release this one native attempt only when every original route settled."""

        if not all(row.lifecycle.is_published() for row in self.require_wire_responses()):
            return
        attempt = self.require_current_attempt()
        outcome = SucceededAttempt()
        boundary.release_resources(self, outcome)
        db, execution = session._connection, self.execution
        AttemptRecord.update(
            db, where="execution_id=? AND attempt_ordinal=? AND revision=?",
            parameters=(execution.execution_id, attempt.attempt_ordinal, attempt.revision),
            lifecycle=outcome, revision=attempt.revision + 1,
            updated_at_ms=session.now(attempt.updated_at_ms),
        )
        ExecutionRecord.update(
            db, where="execution_id=? AND revision=?",
            parameters=(execution.execution_id, execution.revision),
            lifecycle=CompletedExecution(attempt.attempt_ordinal),
            revision=execution.revision + 1, updated_at_ms=session.now(execution.updated_at_ms),
        )
        for assignment in self.assignments:
            WakeAssignment.update(
                db, where="assignment_id=? AND revision=?",
                parameters=(assignment.assignment_id, assignment.revision),
                lifecycle=CompletedExecution.assignment_state().build(
                    assignment.lifecycle.mode, assignment.lifecycle.execution_id,
                    assignment.lifecycle.exact_target,
                ), revision=assignment.revision + 1,
                updated_at_ms=session.now(assignment.updated_at_ms),
            )
        CurrentExecutions.update(
            db, where="owner_lookup=? AND pointer_revision=? AND execution_id=?",
            parameters=(execution.owner_lookup, self.pointer_revision, execution.execution_id),
            execution_id=NoPointedExecution(), attempt_ordinal=NoPointedAttempt(), pointer_revision=self.pointer_revision + 1,
        )

    def release_resources(self, boundary: NativeCapture, outcome: TerminalAttempt) -> None:
        """Release the durable generations acquired by this exact final attempt.

        No live selected turn or in-memory tool claim list is needed. A claim
        belonging to a later attempt (or an unbound manual claim) is untouched.
        The caller retains wire/bus/registry exclusion through terminal commit.
        """
        bus = boundary.bus
        attempt = self.require_attempt()
        current = bus.bus.claim_projection().live_in(boundary.registry)
        owned = tuple(
            claim for claim in current.values()
            if claim.resource_scope.belongs_to(attempt)
        )
        if owned:
            bus.publisher.release_resources(boundary, owned, outcome.release_wording)

    def require_nonpublication_response(self) -> None:
        for obligation in self.obligations:
            obligation.lifecycle.require_nonpublication()

    @property
    def retry_authorized(self) -> bool:
        return self.execution.retry_authorized(self.replay, self.obligations)
