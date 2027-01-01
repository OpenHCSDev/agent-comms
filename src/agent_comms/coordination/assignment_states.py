"""Claim decisions carry only the data valid before or after engagement."""

from __future__ import annotations

from abc import abstractmethod
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, ClassVar

from python_introspect.nominal.field_codec import FieldCodec
from python_introspect.nominal.lifecycle import LifecycleState
from python_introspect.nominal.lifecycle_capability import (
    Active,
    Complete,
    Deferred,
    Failed,
    Pending,
    Terminal,
)

from agent_comms.coordination.errors import CoordinationError, IdentityConflict
from agent_comms.coordination.vocabulary import CoordinatorVocabulary
from agent_comms.messaging.bus_publication import Delivered
from agent_comms.messaging.frozen_recipient import FrozenRecipient
from agent_comms.messaging.notification_progress import (
    CompletedProgress,
    ContextualProgress,
    FailedProgress,
    IgnoredProgress,
    InterruptedProgress,
    PassiveProgress,
    PendingProgress,
    UnrecordedProgress,
)
from agent_comms.nominal.field_codec import AssignmentId, ThreadLookup
from agent_comms.registry.recipient_activity import RecipientActivity
from agent_comms.storage.typed_table import sql_literal
from agent_comms.waking.source_proof_requirement import (
    ProvedByInput,
    SettledWithoutInput,
    SourceSettlement,
    Unproved,
)
from agent_comms.waking.wake_policy import (
    BoundedTriageWake,
    Engagement,
    FullWake,
    PassiveWake,
    WakePolicy,
)

if TYPE_CHECKING:
    from collections.abc import Iterable
    from typing import Self

    from agent_comms.coordination.tables.assignments import WakeAssignment
    from agent_comms.coordination.tables.responses import ResponseObligation
    from agent_comms.execution.historical_native_inputs import (
        FailedTriageHistoricalNativeInput,
        HistoricalNativeInput,
    )
    from agent_comms.execution.native_input_record import TriageNativeExecution
    from agent_comms.messaging.message_notification import MessageNotification
    from agent_comms.messaging.notification_assignment import AssignmentActivity


class UnengagedDefaults:
    """The 3 pre-engagement answers: no verdict, no execution, no target. Declared once;
    both PendingDecision and AssignmentState inherit them."""

    @property
    def verdict(self):
        return None

    @property
    def execution_id(self):
        return None

    @property
    def exact_target(self):
        return None


@dataclass(frozen=True)
class PendingDecision(UnengagedDefaults):
    mode: WakePolicy

    def __post_init__(self):
        if not self.mode.items_with(Active, self.mode):
            raise CoordinationError("passive decision cannot be deferred or failed")


@dataclass(frozen=True)
class AssignmentState(CoordinatorVocabulary, LifecycleState, UnengagedDefaults, affix="Assignment"):
    def source_settlement(
        self, evidence: tuple[HistoricalNativeInput, ...], policy: WakePolicy, claim_id: AssignmentId,
    ) -> SourceSettlement:
        if not policy.items_with(Active, policy):
            return SettledWithoutInput()
        if policy.proves_source(evidence) and all(
            proof.assignment_id == claim_id for proof in evidence
        ):
            return ProvedByInput()
        return Unproved()

    sql_names_key = "assignment_names"

    @classmethod
    def sql_vocabulary(cls) -> dict[str, str]:
        members = cls.members_with(cls)

        def case(subject: str, arms: Iterable[tuple[type[AssignmentState], str]]) -> str:
            return (
                f"CASE {subject} "
                + " ".join(
                    f"WHEN {sql_literal(member.declared_name)} THEN {arm}" for member, arm in arms
                )
                + " END"
            )

        vocabulary = dict(
            **super().sql_vocabulary(),
            assignment_binding=case(
                "disposition", ((member, f"({member.binding_expression()})") for member in members)
            ),
            pending_assignments=cls.selection(PendingNotification),
        )
        for suffix, expression in (
            ("", "lifecycle"),
            ("_new", "NEW.lifecycle"),
            ("_old", "OLD.lifecycle"),
        ):
            kind = f"json_extract({expression}, '$.kind')"
            vocabulary["assignment_mode" + suffix] = case(
                kind, ((member, member.mode_expression(expression)) for member in members)
            )
            vocabulary["assignment_verdict" + suffix] = case(
                kind, ((member, member.verdict_expression(expression)) for member in members)
            )
        return vocabulary

    @classmethod
    def selection(cls, capability: type, qualifier: str = "") -> str:
        """The claims whose state has ``capability``, their columns named after ``qualifier``
        (a query's ``c.``, or nothing in the table's own index). The names are an SQL IN
        domain, sorted, so an index's stored text does not depend on declaration order."""
        states = cls.sql_members(cls.members_with(capability))
        return capability.extend_selection(f"{qualifier}disposition IN ({states})", qualifier)

    @classmethod
    def extend_selection(cls, predicate: str, qualifier: str) -> str:
        return predicate

    def rejected_triage_history(self, execution: TriageNativeExecution, **source) -> FailedTriageHistoricalNativeInput:
        raise ValueError("Recorded triage lacks a decision or a terminal failed claim")

    def wake_frame(self, source: Delivered, obligation: ResponseObligation | None) -> tuple[str, str]:
        raise IdentityConflict("full wake frame requires the current response obligation")

    def requires_selected_triage(self) -> bool:
        self.mode.require_not_triage()
        return False

    def require_engagement(self) -> Engagement:
        raise IdentityConflict("wake assignment is not engaged")

    def require_engageable(self) -> None:
        raise IdentityConflict("claim cannot engage this execution")

    def require_completion(self) -> Engagement:
        raise IdentityConflict("wake assignment is not completed")

    notification_state: ClassVar[type[ContextualProgress]] = ContextualProgress
    def notification(
        self,
        recipient: FrozenRecipient,
        sender_lookup: ThreadLookup,
        *,
        observation: RecipientActivity,
        activity: AssignmentActivity | None = None,
        updated_at_ms: int = 0,
        triage_inflight: bool = False,
    ) -> MessageNotification:
        from agent_comms.messaging.message_notification import MessageNotification

        return MessageNotification(
            recipient,
            sender_lookup,
            self.notification_state(UnrecordedProgress() if activity is None else activity.progress),
        )


    @classmethod
    def mode_expression(cls, expression: str) -> str:
        return sql_literal(type(cls().mode))

    @classmethod
    def verdict_expression(cls, expression: str) -> str:
        return sql_literal(cls().verdict)

    @classmethod
    def binding_expression(cls) -> str:
        return "execution_id IS NULL AND exact_target IS NULL"

    def writable_pending_assignments(self, assignment: WakeAssignment) -> tuple[WakeAssignment, ...]:
        return ()

    @property
    @abstractmethod
    def mode(self) -> WakePolicy: ...

    @classmethod
    def build(cls, mode: WakePolicy, execution_id: str | None, target: str | None) -> Self:
        return cls()

    @classmethod
    def load(
        cls, mode: WakePolicy, verdict: str | None, execution_id: str | None, target: str | None,
    ) -> Self:
        state = cls.build(mode, execution_id, target)
        if (state.mode, state.verdict, state.execution_id) != (mode, verdict, execution_id):
            raise CoordinationError("claim decision relation is inconsistent")
        if state.exact_target != target:
            raise CoordinationError("claim decision target is inconsistent")
        return state

    @classmethod
    def build_preengagement(cls, mode: WakePolicy) -> AssignmentState:
        raise IdentityConflict("preengagement transition is not declared")

    def harness_handoff(self) -> tuple[type[AssignmentState], ...]:
        """Steps when a harness outside Core takes the message; a settled claim keeps its state."""
        return ()

    def harness_delivery(self) -> tuple[type[AssignmentState], ...]:
        """Steps when that harness confirms the message started; a settled claim keeps its state."""
        return ()

    def harness_ignore(self) -> tuple[type[AssignmentState], ...]:
        """Steps when a direct-inbox backend dismisses a non-waking message without running a turn."""
        return ()

    def preengagement(self, disposition: type[AssignmentState]) -> AssignmentState:
        if self.execution_id is not None or disposition not in self.successors():
            raise IdentityConflict("preengagement transition is not declared")
        after = disposition.build_preengagement(self.mode)
        if after.mode != self.mode:
            raise IdentityConflict("preengagement cannot change frozen wake policy")
        return after

    def require_unengaged_for(self) -> None:
        """Reject an assignment whose recipient differs or that already holds an execution."""
        if self.execution_id is not None:
            raise IdentityConflict('claim cannot engage this execution')


class PassiveAssignment(Terminal, AssignmentState):
    notification_state = PassiveProgress

    @property
    def mode(self):
        return PassiveWake()


class EngageableAssignment:
    def require_engageable(self) -> None:
        pass


class PreengagementTarget:
    @classmethod
    def build_preengagement(cls, mode: WakePolicy) -> AssignmentState:
        return cls.build(mode, None, None)


class PendingNotification(PreengagementTarget, EngageableAssignment, Pending):
    """Pending relevance/full execution membership, not another display state."""

    notification_state: ClassVar[type[ContextualProgress]] = PendingProgress

    def harness_handoff(self) -> tuple[type[AssignmentState], ...]:
        # Unbound DEFERRED is UNKNOWN input: never selected, so never replayed natively.
        return (DeferredAssignment,)

    def harness_delivery(self) -> tuple[type[AssignmentState], ...]:
        return (DeferredAssignment, DeliveredAssignment)

    @classmethod
    def extend_selection(cls, predicate: str, qualifier: str) -> str:
        # A deferred assignment already linked to an execution may be selected
        # for that execution's next attempt after replay was checked. UNKNOWN
        # input without an execution link is never selected.
        deferred = sql_literal(DeferredAssignment)
        return (
            f"({predicate} OR ({qualifier}disposition={deferred} "
            f"AND {qualifier}execution_id IS NOT NULL))"
        )

    def notification(
        self,
        recipient: FrozenRecipient,
        sender_lookup: ThreadLookup,
        *,
        observation: RecipientActivity,
        activity: AssignmentActivity | None = None,
        updated_at_ms: int = 0,
        triage_inflight: bool = False,
    ) -> MessageNotification:
        notification = super().notification(
            recipient, sender_lookup, observation=observation, activity=activity
        )
        return (
            notification
            if activity is None
            else activity.pending_notification(notification, updated_at_ms)
        )


class SelectedResponseNotification:
    """An engaged or deferred decision shows its selected response's progress."""

    def notification(
        self,
        recipient: FrozenRecipient,
        sender_lookup: ThreadLookup,
        *,
        observation: RecipientActivity,
        activity: AssignmentActivity,
        updated_at_ms: int = 0,
        triage_inflight: bool = False,
    ) -> MessageNotification:
        notification = super().notification(
            recipient, sender_lookup, observation=observation, activity=activity
        )
        return observation.selected_response(
            notification, updated_at_ms, activity.progress
        )


class ChangedNotification(AssignmentState, declared_name=None):
    def notification(
        self, recipient: FrozenRecipient, sender_lookup: ThreadLookup, **kwargs
    ) -> MessageNotification:
        return replace(
            super().notification(recipient, sender_lookup, **kwargs), changed=True
        )


class PreengagementChangedNotification(
    PreengagementTarget, ChangedNotification, declared_name=None
):
    """A changed notification state reachable before engagement."""


class BoundedTriageAssignment(AssignmentState, declared_name=None):
    """An assignment state whose wake mode is BoundedTriageWake."""

    @property
    def mode(self):
        return BoundedTriageWake()


class TriagePendingAssignment(
    PendingNotification,
    BoundedTriageAssignment,
):
    def wake_frame(self, source: Delivered, obligation: ResponseObligation | None) -> tuple[str, str]:
        if obligation is not None:
            raise IdentityConflict("bounded triage cannot inherit a response obligation")
        return self.mode.triage_expectation(), "No response obligation exists until triage engages."


    def requires_selected_triage(self) -> bool:
        return True

    def harness_ignore(self) -> tuple[type[AssignmentState], ...]:
        return (IgnoredAssignment,)

    @classmethod
    def successors(cls):
        return IgnoredAssignment, EngagedAssignment, DeferredAssignment, FailedAssignment


class FullPendingAssignment(PendingNotification, AssignmentState):
    def writable_pending_assignments(self, assignment: WakeAssignment) -> tuple[WakeAssignment, ...]:
        return (assignment,)

    @property
    def mode(self):
        return FullWake()

    @classmethod
    def successors(cls):
        return EngagedAssignment, DeferredAssignment, FailedAssignment


class IgnoredAssignment(
    PreengagementChangedNotification,
    Terminal,
    BoundedTriageAssignment,
):
    notification_state = IgnoredProgress

    @property
    def verdict(self):
        return "ignore"


class AssignmentDecision(AssignmentState, declared_name=None):
    """One projection of a decision's mode, verdict and binding."""

    decision: PendingDecision | Engagement

    @classmethod
    def mode_expression(cls, expression: str) -> str:
        return (
            f"coalesce(json_extract({expression}, '$.decision.mode.kind'), "
            f"json_extract({expression}, '$.decision.kind'))"
        )

    @classmethod
    def verdict_expression(cls, expression: str) -> str:
        return Engagement.verdict_expression(f"json_extract({expression}, '$.decision')")

    @classmethod
    def binding_expression(cls) -> str:
        active = ",".join(
            sql_literal(member)
            for member in WakePolicy.members_with(Active)
        )
        return (
            f"wake_mode IN ({active}) AND ((execution_id IS NULL AND exact_target IS NULL) "
            "OR (execution_id IS NOT NULL AND exact_target IS NOT NULL))"
        )

    @property
    def mode(self):
        return self.decision.mode

    @property
    def verdict(self):
        return self.decision.verdict

    @property
    def execution_id(self):
        return self.decision.execution_id

    @property
    def exact_target(self):
        return self.decision.exact_target


@dataclass(frozen=True)
class BoundAssignment(ChangedNotification, AssignmentDecision):
    decision: Engagement

    @classmethod
    def binding_expression(cls) -> str:
        return "execution_id IS NOT NULL AND exact_target IS NOT NULL"

    @classmethod
    def build(cls, mode: WakePolicy, execution_id: str | None, target: str | None) -> Self:
        return cls(mode.engage(execution_id, target))


class EngagedAssignment(SelectedResponseNotification, BoundAssignment):
    def wake_frame(self, source: Delivered, obligation: ResponseObligation | None) -> tuple[str, str]:
        if obligation is None:
            raise IdentityConflict("full wake frame requires the current response obligation")
        obligation.lifecycle.require_preparation()
        if (obligation.execution_id, obligation.exact_target) != (
            self.decision.execution_id,
            source.exact_reply_target,
        ):
            raise IdentityConflict("full wake frame requires the current response obligation")
        return self.mode.full_expectation(), "source for this turn: " + FieldCodec.compact(
            {
                "target": obligation.exact_target,
                "source_seq": source.seq,
                "execution_id": obligation.execution_id,
            }, ensure_ascii=True,
        )

    def require_engagement(self) -> Engagement:
        return self.decision


    @classmethod
    def successors(cls):
        return CompletedAssignment, DeferredAssignment, FailedAssignment


class CompletedAssignment(Complete, Terminal, BoundAssignment):
    def notification(
        self,
        recipient: FrozenRecipient,
        sender_lookup: ThreadLookup,
        *,
        observation: RecipientActivity,
        activity: AssignmentActivity,
        updated_at_ms: int = 0,
        triage_inflight: bool = False,
    ) -> MessageNotification:
        notification = super().notification(
            recipient, sender_lookup, observation=observation, activity=activity
        )
        return activity.completed_notification(notification)

    def require_completion(self) -> Engagement:
        return self.decision

    notification_state = CompletedProgress


@dataclass(frozen=True)
class InterruptedAssignment(
    PreengagementChangedNotification, AssignmentDecision
):
    decision: PendingDecision | Engagement

    @classmethod
    def build(cls, mode: WakePolicy, execution_id: str | None, target: str | None) -> Self:
        return cls(
            PendingDecision(mode=mode) if execution_id is None else mode.engage(execution_id, target)
        )


class DeferredAssignment(
    EngageableAssignment, Deferred, SelectedResponseNotification, InterruptedAssignment
):
    def requires_selected_triage(self) -> bool:
        if self.execution_id is not None:
            return False
        return super().requires_selected_triage()

    notification_state = InterruptedProgress

    def harness_delivery(self) -> tuple[type[AssignmentState], ...]:
        return (DeliveredAssignment,)

    @classmethod
    def successors(cls):
        return (
            TriagePendingAssignment,
            FullPendingAssignment,
            EngagedAssignment,
            DeliveredAssignment,
            FailedAssignment,
        )


@dataclass(frozen=True)
class DeliveredAssignment(
    PreengagementChangedNotification, Terminal, AssignmentDecision
):
    """The recipient's running turn took this message as one of its inputs.

    No execution answers it: the agent replies with its own tools. Only the
    proved start of that input reaches this state: the native turn's own
    record, or the confirmed outcome of the external harness that took it.
    """

    decision: PendingDecision
    def notification(
        self,
        recipient: FrozenRecipient,
        sender_lookup: ThreadLookup,
        *,
        observation: RecipientActivity,
        activity: AssignmentActivity,
        updated_at_ms: int = 0,
        triage_inflight: bool = False,
    ) -> MessageNotification:
        notification = super().notification(
            recipient, sender_lookup, observation=observation, activity=activity
        )
        return activity.answered(observation.taken_response(notification, activity.progress))

    @classmethod
    def binding_expression(cls) -> str:
        return AssignmentState.binding_expression()

    @classmethod
    def build(cls, mode: WakePolicy, execution_id: str | None, target: str | None) -> Self:
        return cls(PendingDecision(mode=mode))


class FailedAssignment(Failed, Terminal, InterruptedAssignment):
    def source_settlement(
        self, evidence: tuple[HistoricalNativeInput, ...], policy: WakePolicy, claim_id: AssignmentId,
    ) -> SourceSettlement:
        return (super().source_settlement(evidence, policy, claim_id)
                if evidence else SettledWithoutInput())


    def rejected_triage_history(self, execution: TriageNativeExecution, **source) -> FailedTriageHistoricalNativeInput:
        """A proved rejected result is delivered source, never an IGNORE decision."""
        from agent_comms.execution.historical_native_inputs import FailedTriageHistoricalNativeInput

        return FailedTriageHistoricalNativeInput(execution=execution, **source)

    notification_state = FailedProgress
