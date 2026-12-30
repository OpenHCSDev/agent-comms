"""Assignment store: owned coordinator state and transitions."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Sequence
from dataclasses import replace

from agent_comms.coordination.assignment_states import AssignmentState, DeferredAssignment
from agent_comms.coordination.errors import IdentityConflict, StaleRevision
from agent_comms.coordination.results import AlreadyApplied, Applied
from agent_comms.coordination.session import CoordinationSession
from agent_comms.coordination.tables.assignments import WakeAssignment
from agent_comms.coordination.tables.harness_deliveries import HarnessClaimSettlement
from agent_comms.execution.native_runtime_input import NativeRuntimeInput
from agent_comms.messaging.message_reference import MessageReference
from agent_comms.nominal.field_codec import AssignmentId, ThreadLookup
from agent_comms.storage.typed_table import sql_literal


class AssignmentStore(HarnessClaimSettlement):
    def __init__(self, session: CoordinationSession) -> None:
        self.session = session

    def get(self, assignment_id: AssignmentId) -> WakeAssignment:
        row = WakeAssignment.one(self.session._connection, assignment_id=assignment_id)
        if row is None:
            raise IdentityConflict("unknown claim")
        return row

    def accept(
        self, assignment: WakeAssignment
    ) -> Applied[WakeAssignment] | AlreadyApplied[WakeAssignment]:
        assignment.require_initial_decision()
        with self.session.writing() as db:
            rows = WakeAssignment.read(
                db.execute(
                    (
                        "SELECT * FROM wake_claims WHERE assignment_id=? OR (recipient_lookup="
                        "? AND wire_seq=?) LIMIT 1"
                    ),
                    (assignment.assignment_id, assignment.recipient_lookup, assignment.wire_seq),
                )
            )
            row = next(iter(rows), None)
            if row is not None:
                current = row
                current.require_same_acceptance(assignment)
                return AlreadyApplied(current)
            assignment.insert(db)
            return Applied(assignment)

    def recoverable_unbound_deliveries(
        self, recipient_lookup: ThreadLookup, sources: frozenset[MessageReference],
    ) -> tuple[WakeAssignment, ...]:
        """Paused following deliveries with neither send binding nor native source."""

        if not sources:
            return ()
        with self.session.read():
            db = self.session._connection
            deferred = WakeAssignment.read(db.execute(
                "SELECT * FROM wake_claims claims WHERE recipient_lookup=? "
                f"AND disposition={sql_literal(DeferredAssignment)} AND execution_id IS NULL "
                f"AND NOT EXISTS (SELECT 1 FROM ({NativeRuntimeInput.source_membership_sql()}) "
                "sources WHERE sources.assignment_id=claims.assignment_id)",
                (recipient_lookup,),
            ))
            return tuple(
                current for current in deferred
                if current.source in sources
                and current.lifecycle
                == DeferredAssignment.build(current.lifecycle.mode, None, None)
            )

    def restore_unbound_delivery(self, captured: WakeAssignment) -> WakeAssignment:
        """Return one proved-not-sent following delivery to its declared initial state."""
        current = self.get(captured.assignment_id)
        if current != captured:
            raise StaleRevision("unbound delivery assignment changed")
        return self.transition_preengagement(
            current.assignment_id,
            current.lifecycle.mode.initial_state(),
            expected_revision=current.revision,
        ).value

    def settle_harness_inputs(
        self,
        db: sqlite3.Connection,
        recipient_lookup: ThreadLookup,
        sources: Sequence[MessageReference],
        steps: Callable[[AssignmentState], tuple[type[AssignmentState], ...]],
    ) -> None:
        """Record on the recipient's own claims what a harness outside Core did.

        The claim is the thread's one record of delivery, so it survives a move
        to another execution; each claim walks the steps its own state declares.
        Every step runs in the caller's coordinator write, so the harness attempt
        and its claim consequence commit together or not at all.
        """
        claims = WakeAssignment.for_harness_sources(db, recipient_lookup, sources)
        for claim in claims:
            for disposition in steps(claim.lifecycle):
                # The revision fence refuses a step if the native owner moved the claim meanwhile.
                claim = self.transition_in(
                    db, claim.assignment_id, disposition, expected_revision=claim.revision,
                ).value

    def transition_preengagement(
        self,
        assignment_id: AssignmentId,
        disposition: type[AssignmentState],
        *,
        expected_revision: int,
    ) -> Applied[WakeAssignment]:
        with self.session.writing() as db:
            return self.transition_in(db, assignment_id, disposition, expected_revision=expected_revision)

    def transition_in(
        self,
        db: sqlite3.Connection,
        assignment_id: AssignmentId,
        disposition: type[AssignmentState],
        *,
        expected_revision: int,
    ) -> Applied[WakeAssignment]:
        """One preengagement step inside the caller's coordinator write."""
        current = self.get(assignment_id)
        if current.revision != expected_revision:
            raise StaleRevision("claim revision changed")
        lifecycle = current.lifecycle.preengagement(disposition)
        after = replace(
            current,
            updated_at_ms=self.session.now(current.updated_at_ms),
            revision=current.revision + 1,
            lifecycle=lifecycle,
        )
        WakeAssignment.update(
            db,
            where="assignment_id=? AND revision=?",
            parameters=(assignment_id, expected_revision),
            lifecycle=after.lifecycle,
            updated_at_ms=after.updated_at_ms,
            revision=after.revision,
        )
        return Applied(after)
