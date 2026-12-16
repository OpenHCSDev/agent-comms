from __future__ import annotations

from abc import (
    ABC,
    abstractmethod,
)
from collections.abc import Iterator
from contextlib import (
    ExitStack,
    contextmanager,
)
from dataclasses import (
    dataclass,
    replace,
)
from typing import (
    TYPE_CHECKING,
    ClassVar,
)

from agent_comms.execution import input_attempt
from agent_comms.comms import Comms
from agent_comms.coordination.errors import Refused
from agent_comms.errors import RelationViolationError
from agent_comms.execution.acp_extension import (
    InputStartedUpdate,
    NoQueueScope,
    QueueScope,
    UnidentifiedInputStarted,
)
from agent_comms.execution.acp_failure import ACPFailure, FailedNativeTurnOutcome, RequestFailure
from agent_comms.execution.agent_events import Done, Error
from agent_comms.execution.channel_input_batch import InputBatch, SingleInputBatch
from agent_comms.execution.controller import Controller
from agent_comms.execution.input_attempt import InputAlreadyCleared, MissingInput
from agent_comms.execution.failure_source import UnrecordedFailureSource
from agent_comms.execution.input_disposition import InputDispositions, InputDocument
from agent_comms.execution.input_key import InputKey
from agent_comms.execution.ordinary_turn_rules import (
    UnboundOrdinaryInputRule,
    UnconsumedDependencyRule,
)
from agent_comms.execution.reservation_rules import (
    ClaimedThreadCheck,
    ReservationRule,
    ReservationViolationError,
    RuleCheck,
    WorktreeMatchesRule,
)
from agent_comms.execution.send_outcome import DeferredSend, GrantedSend, RefusedSend, SendOutcome
from agent_comms.execution.started_input import StartedInput
from agent_comms.execution.transcript_routes import DisplayText, NoDisplayText, SentInputText
from agent_comms.execution.turn_goal_permission import TurnGoalPermission
from agent_comms.execution.turn_inbox import BusyInputPolicy, SteerInputPolicy
from agent_comms.messaging.messages import Message
from agent_comms.messaging.routing import NoTurnRouting, TurnRouting
from agent_comms.nominal.field_codec import AcpSessionId, InputId, TurnId
from agent_comms.planning.goal_waits import GoalWait
from agent_comms.planning.goals import GoalDeclaration
from agent_comms.registry.registry_document import RegistrySnapshot
from agent_comms.registry.thread_identity import RecordedThreadIncarnation
from agent_comms.registry.threads import Thread
from agent_comms.transport.runtime_server import RuntimeServer

if TYPE_CHECKING:
    from agent_comms.execution.input_drain import DrainedSession, InputDrain
    from agent_comms.execution.owned_send import OwnedSend


@dataclass(frozen=True, kw_only=True)
class OrdinaryOwnerCheck(ClaimedThreadCheck, RuleCheck):
    expected: Thread
    registry: RegistrySnapshot
    canonical: str
    turn: TurnId

    def worktree_matches(self) -> bool:
        return self.current.worktree == self.expected.worktree


class RunningOrdinaryOwnerCheck(OrdinaryOwnerCheck):
    """The running turn retains its project; a selection is for the next turn."""

    def worktree_matches(self) -> bool:
        return self.current.continues_running_project(self.expected)


class OrdinaryIncarnationRule(ReservationRule):
    check_type = OrdinaryOwnerCheck
    explanation = "The captured ordinary thread incarnation changed."

    def violated(self, check: OrdinaryOwnerCheck) -> bool:
        return not check.expected.incarnation.current(check.registry)


class OrdinaryRunningRule(ReservationRule):
    check_type = OrdinaryOwnerCheck
    explanation = "The ordinary owner is no longer running."

    def violated(self, check: OrdinaryOwnerCheck) -> bool:
        return not check.registry.status(check.canonical).running_items(check.canonical)


class OrdinaryClaimRule(ReservationRule):
    check_type = OrdinaryOwnerCheck
    explanation = "The ordinary owner claim_scope generation changed."

    def violated(self, check: OrdinaryOwnerCheck) -> bool:
        return check.registry.claim_generation(check.canonical) != check.claim_generation


class OrdinaryProcessRule(ReservationRule):
    check_type = OrdinaryOwnerCheck
    explanation = "The ordinary turn belongs to another process incarnation."

    def violated(self, check: OrdinaryOwnerCheck) -> bool:
        return check.current.process_identity != check.expected.process_identity


class OrdinaryWorktreeRule(WorktreeMatchesRule):
    check_type = OrdinaryOwnerCheck
    explanation = "The ordinary owner's worktree changed."


class OrdinaryTurnRule(ReservationRule):
    check_type = OrdinaryOwnerCheck
    explanation = "The captured ordinary turn is no longer the active turn."

    def violated(self, check: OrdinaryOwnerCheck) -> bool:
        return (
            not check.current.turn_record.read().matches(check.turn)
        )


class TurnAcceptance(ABC):
    """The live ACP acknowledgement, when this turn has one."""

    def controller(self, state: DrainedSession, runtime: RuntimeServer) -> Controller:
        return runtime.controller.get()

    @abstractmethod
    def require_current(
        self, inputs: InputDrain, session_id: AcpSessionId, source: TurnInputSource,
        current: Thread, claim_generation: int,
    ) -> None: ...

    async def started_update(
        self, source: TurnInputSource, inputs: InputDrain, session_id: AcpSessionId,
        row: input_attempt.StartedInput, scope: QueueScope,
    ) -> InputStartedUpdate:
        current = await inputs.queue_binding(session_id)
        if not scope.current_for(current):
            current = NoQueueScope()
        update = UnidentifiedInputStarted(
            source.notice_text, current, current.start_revision(inputs, session_id), row.native_id,
        )
        accepted = await self.accepted_start(update, inputs, session_id)
        return source.started_update_of(row, accepted)

    async def accepted_start(
        self, update: InputStartedUpdate, inputs: InputDrain, session_id: AcpSessionId,
    ) -> InputStartedUpdate:
        return update

    def require_following_source(
        self, inputs: InputDrain, session_id: AcpSessionId, source: TurnInputSource,
    ) -> None:
        raise RelationViolationError("An input without an acceptance cannot own following context")

    @abstractmethod
    def release(self, inputs: InputDrain, session_id: AcpSessionId) -> None: ...


class NoTurnAcceptance(TurnAcceptance):
    """A scheduled or selected turn has no queued ACP acceptance."""

    def require_current(
        self, inputs: InputDrain, session_id: AcpSessionId, source: TurnInputSource,
        current: Thread, claim_generation: int,
    ) -> None:
        return

    def release(self, inputs: InputDrain, session_id: AcpSessionId) -> None:
        return


@dataclass(frozen=True, kw_only=True)
class TurnInputSource(StartedInput, ABC):
    acceptance: TurnAcceptance
    goal_permission: TurnGoalPermission
    def require_goal_permit(self, goal_permit: object, goal_store: object) -> None:
        """Check the goal permit; members that bypass it override."""
        goal_permit.check_grant(goal_store)
    owner_check: ClassVar[type[OrdinaryOwnerCheck]] = OrdinaryOwnerCheck
    origins: ClassVar[tuple[Message, ...]] = ()

    if TYPE_CHECKING:
        keys: tuple[InputKey, ...]

    @contextmanager
    def prepare_send(
        self, sender: OwnedSend, native_id: InputId, sent_text: str,
        *, already_bound: bool = False,
    ) -> Iterator[SendOutcome]:
        try:
            decision = self._prepare(sender, native_id, sent_text, already_bound=already_bound)
        except InputAlreadyCleared:
            decision = RefusedSend()
        yield decision

    def _prepare(
        self, sender: OwnedSend, native_id: InputId, sent_text: str,
        *, already_bound: bool = False,
    ) -> SendOutcome:
        # Backend input handling holds shared locks through this check and write.
        snapshot = sender.comms.registry.snapshot()
        canonical = snapshot.canonical_name(sender.thread.name)
        try:
            current = sender.require_owner(snapshot, canonical)
            sender._check_owner(
                current, snapshot, canonical, self, sent_text, check_type=self.owner_check,
            )
            # The queue grants a send, not a running tool's lifetime. Once Pi
            # starts this exact input, StartedInput removes its queue entry.
            self.acceptance.require_current(
                sender.inputs, sender.session_id, self, current, sender.claim_generation,
            )
        except ReservationViolationError as error:
            return sender._refusal(error)
        if self.defers_send(sender, current):
            return DeferredSend()
        wait = sender.comms.goals.goal_wait(canonical)
        try:
            sender._require_context(self, current, wait)
            # The launch claim gates admission, not tools of an already-started input.
            self.require_goal_permit(sender.goal_permit, sender.goal_store)
        except ReservationViolationError as error:
            return sender._refusal(error)
        # Binding failures may be uncertain. Exceptions here still propagate;
        # never reinterpret a failed durable operation as a retryable policy refusal.
        if not sender.inputs.dispositions.bind_turn_input(
            self.keys,
            claim_scope=sender.claim_generation,
            turn_id=sender.turn,
            native_id=native_id,
            text=sent_text,
            already_bound=already_bound,
        ):
            return sender._refusal(ReservationViolationError(UnboundOrdinaryInputRule()))
        if not self.consume_wait(sender.comms, canonical, wait):
            return sender._refusal(ReservationViolationError(UnconsumedDependencyRule()))
        sender.comms.transcripts.routes.record_input_display(
            native_id,
            self.display(sender.inputs.dispositions, sent_text),
            sent_text=SentInputText(sent_text),
            routing=TurnRouting(
                tuple(origin.reference for origin in self.origins)
            ) if self.origins else NoTurnRouting(),
        )
        return GrantedSend()

    def require_context_source(self, sender: OwnedSend) -> None:
        """An original's lease and durable binding fence its retained context."""

    def valid_keys(self, text: str) -> bool:
        return len(self.keys) <= 1

    def dependency_current(self, wait: GoalWait) -> bool:
        return True

    def allows_wait(self, wait: GoalWait, comms: Comms,
                    owner: RecordedThreadIncarnation) -> bool:
        return True

    @abstractmethod
    def allows_goal_input(self, goal: GoalDeclaration) -> bool: ...

    @abstractmethod
    def display(self, dispositions: InputDispositions, text: str) -> DisplayText | NoDisplayText: ...

    @abstractmethod
    def display_for(self, row: input_attempt.StartedInput) -> DisplayText | NoDisplayText: ...

    def consume_wait(self, comms: Comms, canonical: str, wait: GoalWait) -> bool:
        return True

    def defers_send(self, sender: OwnedSend, current: Thread) -> bool:
        return False


class InputDependency(ABC):
    def authorizes(self, wait: GoalWait, owner_input: bool) -> bool:
        return self.current(wait)

    def original_type(self) -> type[OriginalTurnInput]:
        return RoutedOriginalInput

    @abstractmethod
    def current(self, wait: GoalWait) -> bool: ...

    @abstractmethod
    def allows(self, wait: GoalWait, comms: Comms, origins: tuple[Message, ...],
               owner: RecordedThreadIncarnation) -> bool: ...

    @abstractmethod
    def consume(self, comms: Comms, canonical: str, wait: GoalWait) -> bool: ...


class NoInputDependency(InputDependency):
    def authorizes(self, wait: GoalWait, owner_input: bool) -> bool:
        return owner_input or wait.allows_routed_input()

    def current(self, wait: GoalWait) -> bool:
        return True

    def allows(self, wait: GoalWait, comms: Comms, origins: tuple[Message, ...],
               owner: RecordedThreadIncarnation) -> bool:
        return wait.allows_routed_input()

    def consume(self, comms: Comms, canonical: str, wait: GoalWait) -> bool:
        return True


@dataclass(frozen=True, kw_only=True)
class OriginalTurnInput(TurnInputSource):

    def failed_outcome(
        self, terminal: Done, error: Error | None, document: InputDocument,
    ) -> FailedNativeTurnOutcome:
        """The failed outcome of a turn this input started, read from its own document."""
        failure = replace(
            ACPFailure.from_detail(Refused.INTERNAL_ERROR, terminal.text or "Backend failed",
                                  diagnostics=error.diagnostics if error is not None else ()),
            input_state=self.failure_state(document),
            retry_result=terminal.retry_result,
        )
        return FailedNativeTurnOutcome(
            request=RequestFailure(failure, False),
            source=error.source if error is not None else UnrecordedFailureSource(),
            failed_input_text=self.failed_input_text(document),
        )
    prompt: str
    original_display: DisplayText | NoDisplayText
    origins: tuple[Message, ...]
    dependency: InputDependency
    batch: InputBatch

    @property
    def keys(self) -> tuple[InputKey, ...]:
        return self.batch.keys

    def valid_keys(self, text: str) -> bool:
        return super().valid_keys(text) or (self.batch.allows_multiple and text == self.prompt)

    def reserve(
        self, dispositions: InputDispositions, owner: Thread, turn: TurnId,
        claim_scope: int,
        *, ownership: ExitStack,
    ) -> OriginalTurnInput:
        """Every original uses the same durable input authority before native preparation.

        ACP and bus inputs already own ingress keys. A scheduled original has no
        external ingress; its authorized turn supplies identity, never replay authority.
        """
        if self.keys:
            return self
        batch = dispositions.reserve_turn(
            owner.name, turn, claim_scope, self.prompt, ownership=ownership,
        )
        return replace(self, batch=batch)

    def display(self, dispositions: InputDispositions, text: str) -> DisplayText | NoDisplayText:
        return self.original_display

    def display_for(self, row: input_attempt.StartedInput) -> DisplayText | NoDisplayText:
        del row
        return self.original_display

    def consume_wait(self, comms: Comms, canonical: str, wait: GoalWait) -> bool:
        return self.dependency.consume(comms, canonical, wait)

    def dependency_current(self, wait: GoalWait) -> bool:
        return self.goal_permission.dependency_current(self.dependency, wait)


class DirectInput(TurnInputSource):
    def allows_goal_input(self, goal: GoalDeclaration) -> bool:
        return True


class DirectOriginalTurnInput(OriginalTurnInput, DirectInput):
    """Direct original turn input."""


class OwnerOriginalInput(DirectOriginalTurnInput):
    def started_update_of(
        self, row: input_attempt.StartedInput, update: InputStartedUpdate,
    ) -> InputStartedUpdate:
        return row.key.identify(update)

    def failure_state(self, document):
        return document.shared_state(self.keys)

    def failed_input_text(self, document) -> str | None:
        return self.notice_text if not document.all_started(self.keys) else None

    @property
    def notice_text(self) -> str:
        return self.original_display.prompt_or(self.prompt)


class RoutedInput(TurnInputSource):
    def allows_goal_input(self, goal: GoalDeclaration) -> bool:
        return not self.keys or self.goal_permission.allows_routed(goal)


class RoutedOriginalInput(OriginalTurnInput, RoutedInput):
    def consume_wait(self, comms: Comms, canonical: str, wait: GoalWait) -> bool:
        wait.recover_for_routed_input(comms.goals, canonical)
        return True


class SelectedOriginalInput(RoutedOriginalInput):
    """The messages a selected turn answers: their assignments record them, not input rows."""

    @classmethod
    def answering(cls, prompt: str, permission: TurnGoalPermission) -> SelectedOriginalInput:
        return cls(
            acceptance=NoTurnAcceptance(),
            goal_permission=permission,
            prompt=prompt,
            original_display=NoDisplayText(),
            origins=(),
            dependency=NoInputDependency(),
            batch=SingleInputBatch(()),
        )


class ResumedOriginalInput(DirectOriginalTurnInput):
    """An already-authorized outgoing turn resumed across a host restart.

    ``OwnedTurn.authorize`` and ``_prepare_goal_permit`` already exempt
    ``resumed_routing.outgoing`` from dependency waits and autonomous goal permits, so a
    standby wait recorded before the restart cannot revoke its resumed send.
    """


class ScheduledOriginalInput(DirectOriginalTurnInput):
    """Captured goal permission and a launch permit authorize an internal input.

    Having a durable input key cannot turn it into an unsolicited routed message.
    """

    def allows_wait(self, wait: GoalWait, comms: Comms,
                    owner: RecordedThreadIncarnation) -> bool:
        return self.dependency.allows(wait, comms, self.origins, owner)


@dataclass(frozen=True, kw_only=True)
class FollowingTurnInput(TurnInputSource):
    keys: tuple[InputKey, ...]
    when_busy: ClassVar[type[BusyInputPolicy]] = SteerInputPolicy
    owner_check = RunningOrdinaryOwnerCheck

    def require_context_source(self, sender: OwnedSend) -> None:
        self.acceptance.require_following_source(sender.inputs, sender.session_id, self)

    def continue_response(self, response, parts):
        """An actual following request may revise the turn's automatic answer."""
        return response.later_input(parts)

    def display(self, dispositions: InputDispositions, text: str) -> DisplayText:
        row = next((dispositions.lookup(key) for key in self.keys), MissingInput())
        return DisplayText(row.source_text_or(text))

    def display_for(self, row: input_attempt.StartedInput) -> DisplayText:
        return DisplayText(row.source_text)

    def defers_send(self, sender: OwnedSend, current: Thread) -> bool:
        """Keep unwritten input for a fresh turn when the thread switched projects."""
        return sender.thread.worktree != current.worktree


class AcceptedFollowingInput(FollowingTurnInput, DirectInput):
    def require_goal_permit(self, goal_permit: object, goal_store: object) -> None:
        pass


@dataclass(frozen=True, kw_only=True)
class DeliveredFollowingInput(AcceptedFollowingInput):
    """A pending bus message handed to the recipient's running turn."""

    origins: tuple[Message, ...]

    def continue_response(self, response, parts):
        """Background handling has no automatic reply of its own."""
        return response.notification(parts)
