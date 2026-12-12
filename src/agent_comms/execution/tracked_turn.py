"""Tracked native turns share Pi declarations and the existing turn-session authority."""

from __future__ import annotations

import asyncio
import time
from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable, Mapping
from contextlib import AsyncExitStack, ExitStack
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from types import MappingProxyType

import agent_comms.execution.transcript_sources as transcript_sources
from agent_comms.coordination.work import CoordinationWork
from agent_comms.errors import RelationViolationError
from agent_comms.execution import pi_commands as commands
from agent_comms.execution import pi_events as pi
from agent_comms.execution.acp_failure import ProviderRetryResult
from agent_comms.execution.agent_event import AgentEvent
from agent_comms.execution.backend import TurnSession
from agent_comms.execution.following_input_contracts import (
    FollowingPromptBoundary,
    FollowingTurnSource,
)
from agent_comms.execution.following_inputs import FollowingInputs
from agent_comms.execution.native_arguments import SelectedModel
from agent_comms.execution.native_attestation import AttestationError, ObservedAttestation
from agent_comms.execution.native_entries import NativeEvidenceScope
from agent_comms.execution.native_execution import NativeExecution
from agent_comms.execution.native_failures import NativePiUnavailable
from agent_comms.execution.native_input_proof import NativeContextProof, NativeInputCommit
from agent_comms.execution.native_pi import (
    NativeEmptyAnswer,
    NativePiPromptRejected,
    NativePiRpcLaunch,
    NativeTurnResult,
)
from agent_comms.execution.native_prompt_send import PromptSendFailure
from agent_comms.execution.native_startup import NativeStartup
from agent_comms.execution.owned_send import OwnedSend
from agent_comms.execution.pi_payloads import UserMessage
from agent_comms.execution.pi_rpc import PiRpcChannel
from agent_comms.execution.pi_vocabulary import NoThinkingOverride, ThinkingChoice
from agent_comms.execution.request_progress import NO_REQUEST_OBSERVER, RequestObserver
from agent_comms.execution.selected.session import SelectedSession
from agent_comms.execution.native_transcript import DraftPublication
from agent_comms.execution.turn_context import InputContributionCoordinates
from agent_comms.execution.turn_failure import TurnFailure
from agent_comms.execution.turn_inbox import TurnInbox
from agent_comms.execution.turn_watchdog import DEFAULT_MODEL_WAIT, TurnWait, TurnWaitExpired
from agent_comms.installer.native_package import VerifiedNativePackage
from agent_comms.nominal.field_codec import InputId, MalformedRecord
from agent_comms.storage.maintenance_barrier import UNCOORDINATED_INGRESS, MaintenanceIngress
from agent_comms.transport.native_tool_mode import NativeToolMode
from agent_comms.transport.tool_denial import SelectedToolDenied

NativeObserver = Callable[[pi.PiEvent | AgentEvent | ObservedAttestation], Awaitable[None]]


class SettledWithoutSnapshotError(Exception):
    """The answer settled, but the child supplied no reusable-state proof."""


class NoObserver:
    async def __call__(self, event: pi.PiEvent | AgentEvent | ObservedAttestation) -> None:
        pass


NO_NATIVE_OBSERVER = NoObserver()


NO_FOLLOWING_INPUTS = FollowingInputs()


class TrackedTerminal(ABC):
    """Relate completed assistant responses to their streamed text."""

    def append(self, text: str) -> TrackedTerminal:
        return self.answered(text) if text else self.empty_answer()

    def answered(self, text: str) -> TrackedTerminal:
        return CompletedTrackedTerminal(text)

    def empty_answer(self) -> TrackedTerminal:
        return EmptyAnswerTrackedTerminal()

    def tool_round(self) -> TrackedTerminal:
        return PendingTrackedTerminal()

    def later_input(self, parts: list[str]) -> TrackedTerminal:
        return PendingTrackedTerminal()

    def notification(self, parts: list[str]) -> TrackedTerminal:
        return self.later_input(parts).keep_response()

    def keep_response(self) -> TrackedTerminal:
        return UnansweredNotifiedTrackedTerminal()

    @abstractmethod
    def require_response(self, parts: list[str]) -> str: ...


class NotificationIgnoringTerminal(TrackedTerminal):
    """A tracked terminal that leaves its state unchanged on notification events."""

    def notification(self, parts: list[str]) -> TrackedTerminal:
        return self


class EmptyAnswerTrackedTerminal(NotificationIgnoringTerminal):
    """An observed empty final is a model outcome, not a missing native response."""

    def require_response(self, parts: list[str]) -> str:
        raise NativeEmptyAnswer()


class PendingTrackedTerminal(NotificationIgnoringTerminal):
    def require_response(self, parts):
        raise NativePiUnavailable("Native Pi has no unique authoritative completed response")


@dataclass(frozen=True)
class CompletedTrackedTerminal(TrackedTerminal):
    text: str

    def answered(self, text: str) -> TrackedTerminal:
        return AmbiguousTrackedTerminal()

    def empty_answer(self) -> TrackedTerminal:
        return AmbiguousTrackedTerminal()

    def later_input(self, parts):
        return AnsweredTrackedTerminal(self.text) if self.matches(parts) else PendingTrackedTerminal()

    def matches(self, parts: list[str]) -> bool:
        return "".join(parts) == self.text

    def require_response(self, parts):
        if not self.matches(parts):
            raise NativePiUnavailable("Native Pi has no unique authoritative completed response")
        return self.text


class ToolRoundPreservingTerminal(TrackedTerminal):
    """A tracked terminal whose state stays unchanged across tool rounds."""

    def tool_round(self) -> TrackedTerminal:
        return self


@dataclass(frozen=True)
class AnsweredTrackedTerminal(ToolRoundPreservingTerminal):
    """The turn answered, then took a later input; that answer stands unless the model writes another."""

    text: str

    def empty_answer(self) -> TrackedTerminal:
        return self

    def later_input(self, parts):
        return self

    def require_response(self, parts):
        return self.text

    def keep_response(self):
        return NotifiedTrackedTerminal(self.text)


class UnansweredTrackedTerminal:
    """A tracked terminal turn outcome that produced no answer."""

    def answered(self, text: str) -> TrackedTerminal:
        return self

    def empty_answer(self) -> TrackedTerminal:
        return self


class NotificationTrackedTerminal(
    UnansweredTrackedTerminal,
    NotificationIgnoringTerminal,
    ToolRoundPreservingTerminal,
):
    """Notice handling cannot answer or revise the original requested task."""


class NotifiedTrackedTerminal(NotificationTrackedTerminal, AnsweredTrackedTerminal):
    def later_input(self, parts):
        return AnsweredTrackedTerminal(self.text)


class UnansweredNotifiedTrackedTerminal(NotificationTrackedTerminal, PendingTrackedTerminal):
    def empty_answer(self) -> TrackedTerminal:
        return EmptyAnswerTrackedTerminal()


class AmbiguousTrackedTerminal(UnansweredTrackedTerminal, PendingTrackedTerminal):
    pass


class TrackedTurnSession(TurnSession, FollowingTurnSource[OwnedSend]):
    """Own one strict input/proof exchange; never grant publication or retry authority."""

    def __init__(
        self,
        launch,
        command,
        *,
        model: SelectedModel,
        model_wait: TurnWait,
        prompt_send_boundary: FollowingPromptBoundary,
        ingress: MaintenanceIngress,
        startup: NativeStartup,
        selected_tool_mode,
        observe_event: NativeObserver,
        request_observer: RequestObserver,
        execution: NativeExecution,
        following: FollowingInputs,
    ):
        # The owner's Pi session child: an idle child left by its previous
        # input is reused when its launch and source still match.
        super().__init__(
            launch,
            command,
            tool_mode=selected_tool_mode,
            cursor_delivery=execution.cursor_delivery,
            model_wait=model_wait,
            startup=startup,
            request_observer=request_observer,
            native_session=execution.pi_session,
        )
        self.retainable = False
        self.following = following
        self.model = model
        self.prompt_send_boundary = prompt_send_boundary
        self.ingress = ingress
        self.observe_event = observe_event
        self.draft_written_at = 0.0
        self.terminal: TrackedTerminal = PendingTrackedTerminal()

    @classmethod
    async def execute(
        cls,
        package: VerifiedNativePackage,
        *,
        input_id: InputId,
        prompt: str,
        context_contributions: tuple[InputContributionCoordinates, ...] = (),
        worktree: Path,
        session: SelectedSession,
        model: SelectedModel,
        thinking_level: type[ThinkingChoice] = NoThinkingOverride,
        environment: Mapping[str, str] = MappingProxyType({}),
        model_wait: TurnWait = DEFAULT_MODEL_WAIT,
        prompt_send_boundary: FollowingPromptBoundary,
        ingress: MaintenanceIngress = UNCOORDINATED_INGRESS,
        startup: NativeStartup,
        selected_tool_mode: NativeToolMode,
        observe_event: NativeObserver = NO_NATIVE_OBSERVER,
        request_observer: RequestObserver = NO_REQUEST_OBSERVER,
        execution: NativeExecution,
        following: FollowingInputs = NO_FOLLOWING_INPUTS,
    ) -> NativeTurnResult:
        if not prompt or not isinstance(prompt, str):
            raise ValueError("A native turn requires a nonempty prompt")
        measurements = startup.measurements
        # Independent execution acquires a fresh artifact. A selected stage
        # derives from its execution's original pre-claim factory; source/config and
        # child permissions remain fresh. Finish construction before acquiring the child.
        def select_launch() -> NativePiRpcLaunch:
            with measurements.operation("native_launch_selection_worker"):
                return execution.tracked_launch(
                    package,
                    root=startup.root,
                    worktree=worktree,
                    session=session,
                    model=model,
                    thinking_level=thinking_level,
                    environment=environment,
                    selected_tool_mode=selected_tool_mode,
                )

        with measurements.operation("native_launch_selection"):
            launch = await CoordinationWork.run_worker(select_launch)
        turn = cls(
            launch,
            partial(commands.Prompt,
                input_id=input_id,
                message=prompt,
                context_contributions=context_contributions,
            ),
            model=model,
            model_wait=model_wait,
            prompt_send_boundary=prompt_send_boundary,
            ingress=ingress,
            startup=startup,
            selected_tool_mode=selected_tool_mode,
            observe_event=observe_event,
            request_observer=request_observer,
            execution=execution,
            following=following,
        )
        return await turn.complete()

    async def complete(self) -> NativeTurnResult:
        async with AsyncExitStack() as ownership:
            retirement = self.startup.measurements.operation("native_child_retirement")
            # Exit this observation after every original resource callback.
            ownership.push(retirement)
            try:
                drafts = ExitStack()
                ownership.push_async_callback(CoordinationWork.run_worker, drafts.close)
                # Transport resources are the turn's innermost lifetime. Stop
                # closes them before child cleanup can block, so an
                # interrupted selected turn cannot leave its socket path behind.
                async with AsyncExitStack() as transport:
                    self.native = await self.acquire_native(transport, reuse=True)
                    ownership.push_async_callback(self.retain_or_close)
                    def acquire_draft() -> DraftPublication:
                        with self.startup.measurements.operation("draft_publication_worker"):
                            return drafts.enter_context(DraftPublication.open(
                                self.startup.root, self.command.input_id))

                    with self.startup.measurements.operation("draft_publication_acquisition"):
                        self.draft_publication = await CoordinationWork.run_worker(acquire_draft)
                    await ownership.enter_async_context(self.native.failures())
                    self.watchdog.reading()
                    try:
                        try:
                            await self.attest()
                            await self.send_prompt()
                            while not self.finished:
                                try:
                                    event = await self.next_event()
                                except SettledWithoutSnapshotError:
                                    break
                                async for update in self.consume_native_event(event):
                                    await self.observe_event(update)
                                if not self.finished:
                                    await self.observe_event(event)
                            result = await self.result()
                            return result
                        except (SelectedToolDenied, PromptSendFailure, TimeoutError, OSError) as error:
                            raise NativePiUnavailable(
                                f"Native Pi operation failed: {type(error).__name__}: {error}"
                            ) from error
                    except NativePiUnavailable as error:
                        self.retainable = False
                        self.prompt_state.raise_native_failure(error, self.native.attestation)
            finally:
                # LIFO starts the measurement immediately before cleanup. No
                # await or manual close may separate this from stack retirement.
                ownership.callback(retirement.__enter__)

    async def retain_or_close(self) -> None:
        """Let the session keep a verified idle child; close any other child."""
        await self.finish_input()
        retention = self.native.attestation.identity
        # An input written but never started may still run in the child; it is not idle.
        self.retainable = self.retainable and self.inputs.settled
        if self.retainable and retention.retain(self.native, self.native_session):
            return
        await self.native_session.close()

    async def next_event(self) -> pi.PiEvent:
        try:
            while True:
                refused, self.rejected_commands = self.rejected_commands, []
                self.rejected_signal.clear()
                for command in refused:
                    await self.following.retired(command)
                raw = await self.watchdog.read(self)
                if not self.rejected_commands:
                    break  # Otherwise the read was only woken to report a refused input.
            event = PiRpcChannel.decode_record(raw, strict=True) if raw else None
        except TurnWaitExpired as expired:
            async for update in expired.wait.expire(self):
                await self.observe_event(update)
            if self.finished and self.output.clean:
                raise SettledWithoutSnapshotError() from None
            raise NativePiUnavailable(self.output.declared_failure.text) from expired
        except MalformedRecord as error:
            raise NativePiUnavailable(
                f"Native Pi RPC record is invalid or incomplete; {type(error).__name__}: {error}"
            ) from error
        if event is None:
            await self.native.shutdown(graceful=True)
            stderr = await self.native.proc.stderr_tail()
            raise NativePiUnavailable(
                f"Native Pi RPC record is incomplete; native exit={self.native.proc.returncode}; "
                f"stderr={stderr or '(empty)'}"
            )
        return event

    async def send(self, command: commands.PiCommand) -> None:
        try:
            async with self.ingress.ingress_async() as status:
                status.require_open()
                self.write(command)
        except RelationViolationError as error:
            raise NativePiUnavailable("Maintenance closed before Pi capability preflight") from error
        wait = self.watchdog.wait_for(self)
        with wait.charge(self.watchdog.clock):
            await asyncio.wait_for(self.native.drain(), timeout=wait.timeout())

    async def attest(self) -> None:
        self.native.attestation = self.launch.session.tracked_attestation(
            self.native.attestation
        )
        for attested in self.native.attestation.observed_items():
            identity = attested.identity.require_identity()
            self.active_session_file = self.launch.session.attest(identity)
            return
        request = self.native.attestation.request
        with self.startup.measurements.operation("get_state_send"):
            await self.send(request)
        with self.startup.measurements.operation("get_state_receive"):
            attested = None
            while attested is None:
                event = await self.next_event()
                try:
                    observed = self.native.attestation.accept(event)
                except AttestationError as error:
                    raise NativePiUnavailable(str(error)) from error
                for confirmed in observed.observed_items():
                    if self.native.reader.correlate(event) is not request:
                        raise NativePiUnavailable("Native Pi preflight response is not owned by its request")
                    attested = confirmed
                    break
                if attested is None:
                    async for _ in event.consume(self):
                        pass
        for identity in attested.identity.present():
            self.active_session_file = self.launch.session.attest(identity)
            break
        else:
            raise NativePiUnavailable("Native Pi omitted its private session identity")
        self.native.attestation = attested
        with self.startup.measurements.operation("attestation_publication"):
            await self.observe_event(attested)

    def write(self, command: commands.PiCommand) -> None:
        if command is self.command:
            self.grant_prompt()
        self.native.send(command)

    async def send_prompt(self) -> None:
        await self.prompt_send_boundary.send_prompt(self)

    def reject_prompt(self, response):
        raise NativePiPromptRejected(response)

    async def original_committed(self, event: NativeInputCommit) -> None:
        self.prompt_state = self.prompt_state.start(event)
        await self.following.open(self)

    async def original_context_committed(
        self, context: NativeContextProof, source_reads: NativeEvidenceScope,
    ) -> None:
        await self.prompt_send_boundary.context_committed(context, source_reads)

    def forward_inbox(self, inbox: TurnInbox, sender: OwnedSend) -> None:
        """Later inputs go to the running child under the owner's write checks."""
        self.inputs.queue = inbox
        self.send_boundary = sender
        self.input_start = sender
        self.ensure_input_forwarding()

    async def accept_user_message(
        self, message: UserMessage, event: pi.MessageStart
    ) -> tuple[AgentEvent, ...]:
        """The original input starts when Pi commits it; any other user message is a later input."""
        if message.matches_input(self.command.message, self.command.input_id):
            return ()
        if (input_id := self.inputs.mark_started(self, event)) is not None:
            source = await self.following.started(input_id)
            self.terminal = source.continue_response(self.terminal, self.output.text_parts)
            self.output.discard_text()
            return ()
        raise NativePiUnavailable("Native Pi started a user message this turn did not send")

    async def assistant_started(self) -> None:
        await super().assistant_started()
        self.draft_written_at = 0.0
        self.draft_publication.begin_message(time.time())

    async def text_received(self, text: str) -> None:
        await super().text_received(text)

    async def assistant_ended(self) -> None:
        await CoordinationWork.run_worker(self.draft_publication.retire_message)

    def accept_tool_round(self, message):
        super().accept_tool_round(message)
        self.output.discard_text()
        self.terminal = self.terminal.tool_round()

    def accept_unfinished_message(self, failure: TurnFailure) -> None:
        self.output.record_failure(failure)

    def record_retry(self, result: ProviderRetryResult) -> None:
        """A tracked failure proves its terminal; it grants no provider retry permission."""

    def accept_final_message(self, message):
        self.tool_socket.assert_complete()
        self.terminal = self.terminal.append(message.authoritative_text)

    async def context_proof(self) -> NativeContextProof:
        if not self.prompt_state.acknowledged:
            raise NativePiUnavailable("Native Pi did not commit a tracked model context")
        return await super().context_proof()

    async def invalidate_identity(self) -> tuple[AgentEvent, ...]:
        # A tracked turn has no authority to recover a session another command replaced.
        raise NativePiUnavailable("Native Pi session identity changed during a turn")

    async def result(self) -> NativeTurnResult:
        with self.startup.measurements.operation("native_terminal_result"):
            with self.startup.measurements.operation("native_terminal_proof"):
                proof = await self.context_proof()
            self.output.raise_if_failed(proof, self.model)
            self.tool_socket.assert_complete()
            # An empty model completion does not make a proved, settled child unavailable.
            # Per-input tool sockets still determine whether that child can be reused.
            self.retainable = self.tool_socket.retainable and self.stats.complete
            response = self.terminal.require_response(self.output.text_parts)
            return NativeTurnResult(
                response.strip(),
                proof,
            )


class TrackedTurn(TrackedTurnSession):
    """The selected native turn appends each draft text chunk once."""

    draft_publication: DraftPublication

    async def assistant_started(self) -> None:
        await super().assistant_started()
        self.draft_pending = ()

    async def text_received(self, text: str) -> None:
        await super().text_received(text)
        self.draft_pending += (text,)
        now = time.monotonic()
        if now - self.draft_written_at >= .1:
            parts = tuple(self.draft_pending)
            self.draft_pending = ()
            await DraftPublication.append(self.draft_publication, parts)
            self.draft_written_at = now
