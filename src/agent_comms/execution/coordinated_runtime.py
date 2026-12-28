"""One captured batch, one exact lease, no automatic native input replay.

Preparation owns registry/participant/source identity; session enrollment owns
first-start authority; each reserved stage owns its settlement. The runner only
orders those lifetimes and cannot represent a half-initialized native attempt.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import ClassVar

from metaclass_registry.mro_dispatch import MroDispatch

from agent_comms.comms import wire
from agent_comms.coordination.assignment_states import FailedAssignment, IgnoredAssignment
from agent_comms.coordination.coordinator import Coordination
from agent_comms.coordination.database import CoordinationStore
from agent_comms.coordination.errors import (
    IdentityConflict,
    PublicationActivationBlocked,
    RetryScheduled,
)
from agent_comms.coordination.snapshot import RecoverySnapshot
from agent_comms.coordination.work import CoordinationWork
from agent_comms.execution.following_inputs import FollowingInputs
from agent_comms.execution.native_execution import PackagedNativeExecution
from agent_comms.execution.native_failures import NativePiUnavailable
from agent_comms.execution.native_pi import NativePiRpcLaunch
from agent_comms.execution.native_session_files import NativeSessionFiles
from agent_comms.execution.persistent_pi_session import PersistentPiSession
from agent_comms.execution.selected.actions import (
    CodingSelectedAction,
    NoSelectedWritePlans,
    SelectedAction,
    SelectedWriteAuthority,
)
from agent_comms.execution.selected.participant import (
    ConsidersSelectedWork,
    NoLivePublication,
    SelectedParticipant,
)
from agent_comms.execution.selected.result import CoordinatedTurn, publish_native_failure
from agent_comms.execution.selected.session import SelectedSession
from agent_comms.execution.selected.triage import TriageContinuation
from agent_comms.execution.selected.turn import SelectedAttempt
from agent_comms.execution.turn_failure import RetryableModelRequestFailure
from agent_comms.installer.native_package import VerifiedNativePackage
from agent_comms.nominal.field_codec import InputId, RootId
from agent_comms.team.pi_rule_gate import PiRuleGate
from agent_comms.execution.coding_child import CodingChild
from agent_comms.execution.native_pi import NativeTurnResult
from agent_comms.execution.turn_phase import PreparingPhase
from agent_comms.execution.turn_phase import PromptAcceptancePhase
from agent_comms.execution.turn_phase import PublishingPhase
from agent_comms.execution.selected.triage import RejectedTriageOutcome
from agent_comms.execution.selected.turn import SelectedPrompt
from agent_comms.execution.selected.turn import SelectedRequest
from agent_comms.execution.selected.triage import SelectedTriageOutcome
from agent_comms.execution.coding_child import ToollessMode
from agent_comms.execution.selected.turn import TriageAnswer
from agent_comms.execution.private_send_stage import TriageNativeSend
from agent_comms.coordination.tables.executions import WireOrigin
from agent_comms.coordination.owner_fence import prepare_fence_token
from dataclasses import replace


class SessionSetupFailed(ValueError):
    """Native session setup is invalid; stop without retrying its input."""


@dataclass(kw_only=True)
class ExecutionRoot:
    """The private root a coordinated execution runs in and that root's wire id."""

    __slots__ = ()

    root: Path
    wire_root_id: RootId


@dataclass(kw_only=True)
class SelectedExecution(
    ExecutionRoot,
    PackagedNativeExecution,
    ConsidersSelectedWork,
    TriageContinuation[SelectedParticipant, SelectedSession, CoordinatedTurn],
):
    max_attempts: ClassVar[int] = RetryableModelRequestFailure.max_retries + 1

    owner_name: str
    opt_in: bool = True
    after_seq: int = 0
    session_file: Path | None = None
    session_directory: Path = field(init=False)
    action: SelectedAction = field(default_factory=CodingSelectedAction)
    write_authority: SelectedWriteAuthority = field(default_factory=NoSelectedWritePlans)
    _run_permit: threading.Lock = field(init=False, default_factory=threading.Lock)
    following: FollowingInputs = field(default_factory=FollowingInputs, init=False, compare=False)
    def tracked_launch(self, package: VerifiedNativePackage, **options) -> NativePiRpcLaunch:
        """Every stage derives its complete launch from the original acquired artifact."""
        if package != self.native_package:
            raise IdentityConflict("Selected launch differs from its execution package")

        comms = wire(self.root)
        delivery = PiRuleGate.of(comms, comms.registry.require(self.owner_name)).delivery()
        return NativePiRpcLaunch.tracked(package, delivery=delivery, **options)

    def retained_source(self, session_file: Path):
        """The owner's idle child on this saved source with this package, if still current."""
        try:
            retained = self.pi_session.child_state.idle()
        except NativePiUnavailable:
            return None
        if retained.identity.session_file != str(session_file) or retained.child.key[0].package != self.native_package:
            return None
        return retained

    def validate(self) -> None:
        """Check execution authority; the process already owns its acquired package."""
        if not self.opt_in:
            raise PublicationActivationBlocked("coordinated runtime requires explicit activation")
        try:
            NativeSessionFiles.require_private_directory(self.root)
            owner = wire(self.root).registry.require(self.owner_name)
            if not owner.worktree.path.is_dir():
                raise ValueError("registered participant worktree is unavailable")
            directory = owner.native_session_directory(self.root)
            directory.mkdir(parents=True, mode=0o700, exist_ok=True)
            NativeSessionFiles.require_private_directory(directory)
            paths = ((self.session_file,) if self.session_file is not None
                     else owner.runtime.read_keys())
            for path in paths:
                NativeSessionFiles.require_private_directory(Path(path).absolute().parent)
        except NativePiUnavailable as error:
            raise SessionSetupFailed(f"Native session setup failed: {error}") from error
        self.session_directory = directory

    async def full(self, participant: SelectedParticipant, session: SelectedSession,
                   snapshot: RecoverySnapshot) -> CoordinatedTurn:
        """Direct work and a FULL verdict share one attempt and tool selection."""
        attempt = await SelectedAttempt.engage(participant, snapshot)
        return await attempt.run(self, session, self.action, self.write_authority)

    async def ignored(self, participant: SelectedParticipant, input_id: InputId) -> CoordinatedTurn:
        await CoordinationWork.run_worker(participant.consume_reply_wait)
        return await CoordinatedTurn.capture(participant, input_id, IgnoredAssignment)

    async def rejected_triage(
        self,
        participant: SelectedParticipant,
        input_id: InputId,
        reason: str,
        *,
        source_error: Exception,
    ) -> CoordinatedTurn:
        sent = await CoordinationWork.run_worker(partial(
            publish_native_failure, participant, input_id, reason, source_error=source_error,
        ))
        return await CoordinatedTurn.capture(
            participant, input_id, FailedAssignment, notices=sent.notices,
        )

    async def run(
        self, *, publication: MroDispatch = NoLivePublication(),
        pi_session: PersistentPiSession | None = None,
        following: FollowingInputs | None = None,
    ) -> CoordinatedTurn | None:
        if not self._run_permit.acquire(blocking=False):
            raise IdentityConflict("Selected execution cannot be reused")
        if pi_session is not None:
            self.pi_session = pi_session
        if following is not None:
            self.following = following
        self.root = Path(self.root).absolute()
        # This execution must verify its package before selecting work.
        # Wait for the blocking check before claiming any input.
        await Coordination.run_worker(self.validate)
        comms = wire(self.root)
        with Coordination(str(CoordinationStore.path_in(self.root))) as store:
            while True:
                async with SelectedParticipant.select(
                    comms,
                    store,
                    self.wire_root_id,
                    self.owner_name,
                    self.after_seq,
                    cursor_delivery=self.cursor_delivery,
                    publication=publication,
                ) as work:
                    try:
                        return await work.considered_by(self)
                    except RetryScheduled:
                        # Leaving the selection closes this turn lease. The next
                        # iteration acquires the newer generation required by retry.
                        continue

    async def consider(self, participant: SelectedParticipant) -> CoordinatedTurn:
        """The turn of a participant this execution selected."""
        try:
            session = await SelectedSession.prepare(
                participant,
                self.session_file,
                self,
            )
        except NativePiUnavailable as error:
            await participant.fail_before_send(self.max_attempts)
            raise SessionSetupFailed(f"Native session acquisition failed: {error}") from error
        async with session.files(self.root).accept_input():
            return await selected_consideration_run(participant, self, session)


async def selected_consideration_run(_wrapper_participant: SelectedParticipant, execution, session):
    participant = _wrapper_participant
    if not participant.batch.requires_triage:
        await participant.require_current()
        created = participant.store.create(
            participant.batch.execution_id, WireOrigin,
            participant.lookup,
            execution.max_attempts,
            sources=participant.batch.sources,
        ).value
        return await execution.full(participant, session, created)
    with participant.cursor_delivery.measurements.operation("triage_prompt"):
        await participant.transition(
            PreparingPhase(f"Preparing triage for {len(participant.batch.sources)} messages in {participant.batch.target}")
        )
        stage = TriageNativeSend(participant.batch.assignments)
        prompt = SelectedPrompt(participant).triage()
    request = await SelectedRequest.reserve(
        participant,
        session,
        stage,
        prepare_fence_token(),
        prompt,
    )
    async def asked(request: SelectedRequest) -> tuple[NativeTurnResult, SelectedTriageOutcome]:
        await participant.transition(PromptAcceptancePhase())
        result = await request.claim_scope.execute(
            execution,
            model=participant.model,
            # The ask runs on the child its answer will use, allowing it nothing.
            selected_tool_mode=ToollessMode(
                CodingChild(comms=participant.comms, thread=participant.owner.thread)),
            observe_event=participant.observe_triage,
        )
        await participant.transition(PublishingPhase())
        return result, SelectedTriageOutcome.acquire(result.text)

    async with request.native_failures():
        result, outcome = await asked(request)
        first = TriageAnswer(outcome, request, result, outcome.close_ask(
            participant, stage, request.claim_scope, result.context))

    async def reask(rejected: RejectedTriageOutcome) -> TriageAnswer:
        # Ask once more with the refusal and the decisions that would have been accepted.
        # The replacement owns its claim revision and its failure boundary: settling it
        # through the first stage or request would fence on the revision the burn and
        # this reservation already moved past.
        refreshed = stage.refreshed(participant.store)
        replacement = await SelectedRequest.reserve(
            participant, session.continued(first.result.context), refreshed,
            prepare_fence_token(),
            replace(request.claim_scope.prompt,
                    text=f"{request.claim_scope.prompt.text}\n\n{rejected.reason()}"),
            attempt=1,
        )
        async with replacement.native_failures():
            result, outcome = await asked(replacement)
            return TriageAnswer(outcome, replacement, result, outcome.settle(
                participant, refreshed, replacement.claim_scope, result.context))

    answer = await first.outcome.asked_again(first, reask)
    continued = session.continued(answer.result.context)
    # The FULL request owns its own failure boundary. Never report its
    # failure through the already-completed triage request's error handler.
    return await answer.outcome.continue_turn(
        participant, continued, answer.request.claim_scope.input_id, execution, answer.settled
    )
