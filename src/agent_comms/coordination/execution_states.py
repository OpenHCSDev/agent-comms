"""Execution lifecycle: attempt ownership, transitions and coupled claim state."""

from __future__ import annotations

from abc import abstractmethod
from dataclasses import dataclass
from typing import Any, TYPE_CHECKING, ClassVar, cast

from agent_comms.coordination.assignment_states import (
    AssignmentState,
    CompletedAssignment,
    DeferredAssignment,
    EngagedAssignment,
    FailedAssignment,
)
from agent_comms.coordination.errors import (
    BlocksFinalResponse,
    IdentityConflict,
    CoordinationError,
)
from agent_comms.coordination.recovery_states import DeferredRecovery, FailedRecovery, RecoveryCondition
from agent_comms.coordination.vocabulary import CoordinatorVocabulary
from agent_comms.nominal.lifecycle import LifecycleState
from agent_comms.nominal.lifecycle_capability import Active, Complete, Failed, Successful, Terminal
from agent_comms.storage.typed_table import (
    MutationCapability,
    RowMutation,
    SQLiteSchemaObject,
    TypedTable,
    sql_literal,
)


class OrdinalTransitions(MutationCapability):
    """Python and SQLite consume each state's same ordinal-rule declaration."""

    ordinal_column: ClassVar[str] = "current_attempt_ordinal"

    @classmethod
    def mutation_guards(cls, row: type[TypedTable]) -> tuple[SQLiteSchemaObject, ...]:
        (state,) = row._fields_named(("lifecycle",))
        (ordinal,) = row._fields_named((row.ordinal_column,))
        family = cast(type[ExecutionState], state.lifecycle_family)
        violations = []
        for member in family.members_with(family):
            rule = member.ordinal_rule
            expected = f"NULLIF(COALESCE({ordinal.reference('OLD')}, 0) + {rule.increment}, 0)"
            allowed = ",".join(sql_literal(previous.declared_name)
                               for previous in family.members_with(rule.predecessors))
            violations.append(
                f"({state.discriminator('NEW')} = {sql_literal(member.declared_name)} AND "
                f"({state.discriminator('OLD')} NOT IN ({allowed}) OR "
                f"{ordinal.reference('NEW')} IS NOT ({expected})))")
        return (RowMutation.UPDATE.abort_trigger(
            row, when=" OR ".join(violations), suffix="_ordinal",
            message="Attempt ordinal violates lifecycle rule"),)


if TYPE_CHECKING:
    from agent_comms.coordination.snapshot import RecoverySnapshot


class OrdinalRule:
    increment: int = 0
    predecessors: type = LifecycleState

    def next_ordinal(self, previous: ExecutionState) -> int:
        return (previous.current_attempt_ordinal or 0) + self.increment

    def accepts(self, following: ExecutionState, previous: ExecutionState) -> bool:
        return (isinstance(previous, self.predecessors)
                and following.current_attempt_ordinal == (self.next_ordinal(previous) or None))


@dataclass(frozen=True)
class AdvancedOrdinal(OrdinalRule):
    predecessors: type
    increment: int = 1


@dataclass(frozen=True)
class ExecutionState(BlocksFinalResponse, CoordinatorVocabulary, LifecycleState, affix="Execution"):
    sql_names_key = "execution_names"
    sql_subset_key: ClassVar[str | None] = None

    @classmethod
    def sql_subset_markers(cls) -> dict[str, type[Any]]:
        markers: dict[str, type[Any]] = {"engaged_execution_names": EngagedExecution}
        for sub in cls.__subclasses__():
            if sub.sql_subset_key is not None:
                markers[sub.sql_subset_key] = sub
        return markers

    def resume_assignments(self, store, snapshot) -> None:
        pass

    def prepare_retry_participant(self, participant) -> None:
        pass

    def settled_recovery(self) -> type[RecoveryCondition]:
        """The recovery audit a settled attempt in this state records: a failure, unless retried."""
        return FailedRecovery

    @property
    def has_attempt_ordinal(self) -> bool:
        return self.current_attempt_ordinal is not None

    def prepare_start(self, store, snapshot):
        return snapshot

    def require_queued(self) -> None:
        raise IdentityConflict("only queued executions can become pending")

    def require_unstarted(self) -> None:
        raise IdentityConflict("unstarted failure requires queued/pending work")

    @property
    def current_attempt_ordinal(self) -> int | None:
        return None

    @property
    def next_attempt_ordinal(self) -> int:
        return ActiveExecution.ordinal_rule.next_ordinal(self)

    def require_attempt_start(self) -> None:
        raise IdentityConflict("execution cannot start an attempt")

    def require_retry_start(self, snapshot: RecoverySnapshot) -> None:
        pass

    @classmethod
    @abstractmethod
    def load(cls, ordinal: int | None) -> ExecutionState: ...

    @classmethod
    @abstractmethod
    def assignment_state(cls) -> type[AssignmentState]: ...

    def validate_budget(self, maximum: int) -> None:
        ordinal = self.current_attempt_ordinal
        if ordinal is not None and not 1 <= ordinal <= maximum:
            raise ValueError("current ordinal exceeds budget")

    def has_retry_budget(self, maximum: int) -> bool:
        ordinal = self.current_attempt_ordinal
        return ordinal is not None and ordinal < maximum

    def can_retry(self, *, authorized: bool, attempt, is_current: bool) -> bool:
        return False

    def accepts_attempt(self, phase) -> bool:
        return False

    ordinal_rule: ClassVar[OrdinalRule] = OrdinalRule()

    def accepts_previous(self, previous: ExecutionState) -> bool:
        return self.ordinal_rule.accepts(self, previous)

    def validate_snapshot(self, snapshot, authorized: bool) -> None:
        """State-specific cross-lifecycle rules, after common identities agree."""


class EngagedExecution:
    @classmethod
    def assignment_state(cls) -> type[AssignmentState]:
        return EngagedAssignment


class UnstartedExecution(EngagedExecution, ExecutionState):
    sql_subset_key = "unstarted_execution_names"
    def require_unstarted(self) -> None:
        pass

    @classmethod
    def load(cls, ordinal: int | None) -> ExecutionState:
        if ordinal is not None:
            raise CoordinationError("unstarted execution cannot reference an attempt")
        return cls()


class QueuedExecution(UnstartedExecution):
    def prepare_start(self, store, snapshot: RecoverySnapshot):
        return store.mark_pending(
            snapshot.execution.execution_id,
            expected_revision=snapshot.execution.revision,
        ).value

    def require_queued(self) -> None:
        pass

    @classmethod
    def successors(cls):
        return PendingExecution, FailedExecution


class StartsAttempt:
    def require_attempt_start(self) -> None:
        pass


class PendingExecution(StartsAttempt, UnstartedExecution):

    @classmethod
    def successors(cls):
        return ActiveExecution, DeferredExecution, FailedExecution


class AttemptReference:
    """Shared ordinal projection for required and optional attempt references."""

    ordinal: int | None

    @property
    def current_attempt_ordinal(self) -> int | None:
        return self.ordinal

    @classmethod
    def load(cls, ordinal: int | None) -> ExecutionState:
        return cls(ordinal)


class AttemptReferencedExecution(AttemptReference, ExecutionState, declared_name=None):
    """Execution state referencing an attempt."""


@dataclass(frozen=True)
class AttemptExecution(AttemptReferencedExecution):
    sql_subset_key = "required_attempt_execution_names"
    ordinal: int

    def __post_init__(self):
        if self.ordinal < 1:
            raise CoordinationError("active/completed execution requires an attempt")


class ActiveExecution(Active, EngagedExecution, AttemptExecution):
    ordinal_rule = AdvancedOrdinal(StartsAttempt)

    def require_final_response(self) -> None:
        pass

    @classmethod
    def successors(cls):
        return DeferredExecution, CompletedExecution, FailedExecution

    def accepts_attempt(self, phase):
        return phase.accepts_active_execution()

    def validate_snapshot(self, snapshot, authorized):
        if not snapshot.is_current:
            raise CoordinationError("active snapshot must carry exact owner pointer")


class CompletedExecution(Complete, Terminal, AttemptExecution):

    @classmethod
    def assignment_state(cls) -> type[AssignmentState]:
        return CompletedAssignment

    def accepts_attempt(self, phase):
        return phase.is_succeeded()

    def validate_snapshot(self, snapshot, authorized):
        for row in snapshot.obligations:
            row.lifecycle.require(Successful,
                CoordinationError("completed wire execution requires terminal obligation")
            )


@dataclass(frozen=True)
class InterruptedExecution(AttemptReferencedExecution):
    sql_subset_key = "optional_attempt_execution_names"
    ordinal: int | None = None

    def accepts_attempt(self, phase):
        return bool(phase.items_with(Failed, phase))


class DeferredExecution(StartsAttempt, InterruptedExecution):
    def resume_assignments(self, store, snapshot) -> None:
        store.reengage_assignments(snapshot)

    def prepare_retry_participant(self, participant) -> None:
        participant.advance_for_retry()

    def settled_recovery(self) -> type[RecoveryCondition]:
        return DeferredRecovery

    def require_retry_start(self, snapshot: RecoverySnapshot) -> None:
        snapshot.previous_attempt.require_retry(snapshot)

    @classmethod
    def assignment_state(cls) -> type[AssignmentState]:
        return DeferredAssignment

    @classmethod
    def successors(cls):
        return ActiveExecution, FailedExecution

    def validate_budget(self, maximum: int) -> None:
        super().validate_budget(maximum)
        if self.ordinal is not None and self.ordinal >= maximum:
            raise CoordinationError("post-attempt deferral requires retry budget")

    def validate_snapshot(self, snapshot, authorized):
        if snapshot.has_attempt and not authorized:
            raise CoordinationError("post-attempt deferral requires authorized retry")

    def can_retry(self, *, authorized: bool, attempt, is_current: bool) -> bool:
        if self.ordinal is None or attempt is None:
            return False
        # Outcome-owned permission is separate from final done/death evidence.
        return authorized and attempt.permits_retry() and not is_current


class FailedExecution(Failed, Terminal, InterruptedExecution):

    @classmethod
    def assignment_state(cls) -> type[AssignmentState]:
        return FailedAssignment

    def validate_snapshot(self, snapshot, authorized):
        if bool(snapshot.publication_evidence):
            raise CoordinationError("failed execution cannot erase a publication acknowledgement")
        if snapshot.has_attempt and authorized:
            raise CoordinationError("authorized retry cannot settle failed")
