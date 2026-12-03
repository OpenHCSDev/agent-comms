"""Antigravity ACP runtime as a first-class ``AgentBackend``.

All Antigravity threads inside a worker share ONE multiplexed ``agy acp`` process
through ``AntigravityAcpPool``, giving every Antigravity thread native ``agent-comms``
semantics — ``new``, ``start``, ``stop``, ``fork`` (WAL-safe SQLite clone +
``trajectory_meta`` reassignment), ``configure`` (model + thinking level), ``compact``,
and ``abort`` — with zero per-thread TUI processes and zero tmux poking.
"""

from __future__ import annotations

import asyncio
import uuid
from abc import abstractmethod
from collections.abc import AsyncIterator
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar, Self

from agent_comms import agent_events as events
from agent_comms.agent_backend import (
    CompactionOutcome,
    FailedCompaction,
    PlacedCompaction,
    RuntimeLocation,
    ServedAgentBackend,
    ServedRuntimeLocation,
    TurnInputAcknowledger,
    TurnTranscriptSink,
)
from agent_comms.cli_bridges.history import AntigravityAcpSession
from agent_comms.execution.agent_event import AgentEvent
from agent_comms.execution.antigravity_acp import (
    AcpLivePrompt,
    AcpRpcError,
    AcpTurnPrompt,
    AntigravityAcpPool,
    AntigravityAcpProcess,
    AntigravityConversationId,
    AntigravitySessionFiles,
    AntigravitySessionStorage,
    NoLivePrompt,
)
from agent_comms.execution.antigravity_acp_events import (
    ANTIGRAVITY_ACP_EVENT_KINDS,
    AcpPromptFrame,
    AcpReply,
    AcpTurnStreamState,
    AntigravityAcpUpdate,
)
from agent_comms.execution.antigravity_transcript import ExternalTurnTranscriptSink
from agent_comms.execution.backend_declarations import (
    AntigravityAcpBackendDeclaration,
    AntigravitySessionDeclaration,
)
from agent_comms.execution.backend_query import TurnInputContent
from agent_comms.execution.launch_runtime import LaunchRuntime
from agent_comms.execution.process_identity import ProcessIdentity, ProcessState
from agent_comms.execution.runtime_observations import (
    AgentInfo,
    ReportedNativeSessionPath,
)
from agent_comms.execution.turn_delivery import DirectTurnDelivery
from agent_comms.execution.turn_failure import BackendFailed, ModelStalled
from agent_comms.execution.turn_inbox import TurnInboxItem
from agent_comms.execution.turn_phase import (
    NativePhaseChanged,
    SettlingStatsPhase,
    SilenceEndings,
    TurnPhase,
)
from agent_comms.installer.model_listing import AcpConfigKey
from agent_comms.messaging.message_reference import MessageReference
from agent_comms.messaging.messages import Message
from agent_comms.nominal.field_codec import (
    AcpSessionId,
    AcpSessionSelection,
    InputId,
    NoAcpSessionId,
    TurnId,
)
from agent_comms.pi_counts import UnreportedCount
from agent_comms.registry.thread_identity import ThreadIncarnation
from agent_comms.registry.thread_model import DeclaredModel, ThreadModel, UndeclaredModel


class AntigravitySession(ServedRuntimeLocation, AntigravitySessionDeclaration):
    """On-disk Antigravity conversation database (``conversations/<uuid>.db``)."""

    @classmethod
    def fresh(cls) -> Self:
        storage = AntigravitySessionStorage.for_id(AntigravityConversationId(str(uuid.uuid4())))
        return cls(str(storage.db_path))

    @classmethod
    def fresh_in(cls, home: Path) -> Self:
        storage = AntigravitySessionStorage.for_home(
            AntigravityConversationId(str(uuid.uuid4())), home
        )
        return cls(str(storage.db_path))

    @property
    def storage(self) -> AntigravitySessionStorage:
        return AntigravitySessionStorage.from_db_path(Path(self.path))

    def last_written(self) -> float:
        return self.storage.last_written()

    def storage_files(self) -> tuple[AntigravitySessionFiles, ...]:
        return (AntigravitySessionFiles.for_storage(self.storage),)

    @property
    def saved_model(self) -> ThreadModel:
        observed = self.storage.latest_reported_model()
        if not observed:
            return UndeclaredModel()
        if "/" in observed:
            return DeclaredModel(observed)
        return DeclaredModel(f"antigravity/{observed}")


def _selected_model_name(*, provider: object = "", model_id: object = "") -> str:
    del provider
    return str(model_id)


class AcpTurnEnding(SilenceEndings["AcpTurnEnding"]):
    """How one ACP turn leaves its live prompt and which terminal events it reports."""

    @classmethod
    def stalled(cls, message: str) -> AcpTurnEnding:
        return StalledAcpTurn(message)

    @classmethod
    def held(cls) -> AcpTurnEnding:
        return HeldAcpTurn()

    async def release(self, backend: AntigravityAcpBackend, live: AcpLivePrompt) -> None:
        live.close()

    @abstractmethod
    def events(
        self, state: AcpTurnStreamState, identity: ProcessIdentity
    ) -> tuple[AgentEvent, ...]: ...


class SettledAcpTurn(AcpTurnEnding):
    def events(
        self, state: AcpTurnStreamState, identity: ProcessIdentity
    ) -> tuple[AgentEvent, ...]:
        return (
            NativePhaseChanged(SettlingStatsPhase(), identity),
            events.StreamSettled(),
            *AcpReply.read(state.full_text).done(),
        )


class HeldAcpTurn(SettledAcpTurn):
    """The reply is complete while agy holds the prompt open for a background task:
    the turn settles and the backend's next turn continues the prompt."""

    async def release(self, backend: AntigravityAcpBackend, live: AcpLivePrompt) -> None:
        backend._held = live


@dataclass(frozen=True)
class StalledAcpTurn(AcpTurnEnding):
    message: str

    async def release(self, backend: AntigravityAcpBackend, live: AcpLivePrompt) -> None:
        await live.cancel_and_close()

    def events(
        self, state: AcpTurnStreamState, identity: ProcessIdentity
    ) -> tuple[AgentEvent, ...]:
        return (
            events.Error(text=self.message),
            events.Done(text=self.message, ok=False, failure=ModelStalled(self.message)),
        )


class AntigravityAcpBackend(
    ServedAgentBackend, AntigravityAcpBackendDeclaration
):
    """Antigravity over ACP: concurrent thread sessions multiplexed on one ``agy acp`` server."""

    location_type: ClassVar[type[RuntimeLocation]] = AntigravitySession
    event_kinds: ClassVar[frozenset[str]] = ANTIGRAVITY_ACP_EVENT_KINDS
    REPLY_QUIET_SECONDS: ClassVar[float] = 15.0
    POST_REPLY_HOLD_SECONDS: ClassVar[float] = 180.0
    MODEL_STALL_SECONDS: ClassVar[float] = 360.0

    @classmethod
    def acknowledge_turn_inputs(
        cls,
        acknowledger: TurnInputAcknowledger,
        thread,
        origins: tuple[Message, ...],
    ) -> None:
        acknowledger.acknowledge_direct_turn_inputs(
            thread,
            origins,
            bridge=AntigravityAcpSession,
        )

    @classmethod
    def ignore_turn_inputs(
        cls,
        acknowledger: TurnInputAcknowledger,
        thread,
        origins: tuple[Message, ...],
    ) -> None:
        acknowledger.ignore_direct_turn_inputs(
            thread,
            origins,
            bridge=AntigravityAcpSession,
        )

    @classmethod
    def turn_transcript_sink(
        cls,
        root: Path,
        incarnation: ThreadIncarnation,
        turn_id: TurnId,
        opening: tuple[MessageReference, ...],
    ) -> TurnTranscriptSink:
        return ExternalTurnTranscriptSink.for_turn(root, incarnation, turn_id, opening)

    def __init__(self, process: AntigravityAcpProcess) -> None:
        self._process = process
        self._acp_session: AcpSessionSelection = NoAcpSessionId()
        self._held: AcpTurnPrompt = NoLivePrompt()
        self._applied_model: str = ""
        self._applied_thinking: str = ""
        self._lock = asyncio.Lock()

    def _bound_sessions(self) -> tuple[AcpSessionId, ...]:
        empty: tuple[AcpSessionId, ...] = ()
        return self._acp_session.selected(empty, lambda sid: (sid,))

    @classmethod
    def for_worker(cls, runner: object, session_id: AcpSessionId) -> Self:
        del session_id
        return cls(AntigravityAcpPool.for_runner(runner))

    @classmethod
    def new_location(cls, root: Path, worktree: Path) -> AntigravitySession:
        del root, worktree
        return AntigravitySession.fresh()

    @classmethod
    async def fork(
        cls,
        parent,
        launcher: str,
        runtime: LaunchRuntime,
        root: Path,
    ) -> AntigravitySession:
        del launcher, runtime, root
        source = AntigravitySessionStorage.from_db_path(Path(parent.runtime.path))
        cloned = await asyncio.to_thread(
            source.clone_to, AntigravityConversationId(str(uuid.uuid4()))
        )
        return AntigravitySession(str(cloned.db_path))

    @property
    def runtime_process(self) -> ProcessState:
        return self._process.process_identity

    def _remember_applied(self, state: AcpTurnStreamState) -> None:
        if state.current_model:
            self._applied_model = state.current_model
        if state.thought_level:
            self._applied_thinking = state.thought_level

    async def _ensure_acp_session(
        self,
        thread,
        *,
        worktree: Path,
    ) -> tuple[AcpSessionId, bool, Path]:
        storage = AntigravitySessionStorage.from_db_path(Path(thread.writable_runtime.path))
        bound_sessions = self._bound_sessions()
        if bound_sessions and self._process.alive:
            return bound_sessions[0], False, storage.db_path
        # A prompt held on a session this process no longer serves cannot continue.
        self._held = NoLivePrompt()
        if storage.exists:
            descriptor = await self._process.resume_session(
                AcpSessionId(str(storage.conversation_id)), worktree
            )
            self._acp_session = descriptor.session_id
            self._applied_model = descriptor.current_model
            self._applied_thinking = descriptor.thought_level
            return descriptor.session_id, False, storage.db_path
        descriptor = await self._process.new_session(worktree)
        self._acp_session = descriptor.session_id
        self._applied_model = descriptor.current_model
        self._applied_thinking = descriptor.thought_level
        actual = AntigravitySessionStorage(
            root=storage.root,
            conversation_id=AntigravityConversationId(str(descriptor.session_id)),
        )
        return descriptor.session_id, True, actual.db_path

    async def _sync_configuration(self, session_id: AcpSessionId, thread) -> None:
        wanted_model = thread.model.set_model(_selected_model_name)
        if wanted_model and wanted_model != self._applied_model:
            await self._process.set_config_option(session_id, AcpConfigKey("model"), wanted_model)
            self._applied_model = wanted_model
        wanted_thinking = thread.thinking_level.wire_value()
        if wanted_thinking and wanted_thinking != self._applied_thinking:
            await self._process.set_config_option(
                session_id, AcpConfigKey("thought_level"), wanted_thinking
            )
            self._applied_thinking = wanted_thinking

    async def run_turn(
        self,
        thread,
        content: TurnInputContent,
        delivery: DirectTurnDelivery,
    ) -> AsyncIterator[AgentEvent]:
        async with self._lock:
            native_input_id = InputId.mint()
            with delivery.send_boundary.send_original(native_input_id, content.text) as outcome:
                refusal = outcome.run_direct(
                    on_granted=lambda: (
                        delivery.input_start.original(native_input_id, content.text),
                        "",
                    )[1],
                    on_denied=lambda reason: reason,
                )
            if refusal:
                yield events.Done(text=refusal, ok=False)
                return
            yield events.PromptAccepted()
            for started_event in delivery.input_start.started_events:
                yield started_event

            try:
                session_id, created, db_path = await self._ensure_acp_session(
                    thread,
                    worktree=Path(delivery.worktree),
                )
                if created:
                    yield AgentInfo(
                        model=thread.model,
                        thinking_level=thread.thinking_level,
                        session_file=ReportedNativeSessionPath(str(db_path)),
                    )
                await self._sync_configuration(session_id, thread)
                state = AcpTurnStreamState(
                    current_model=self._applied_model,
                    thought_level=self._applied_thinking,
                )
                last_phase: TurnPhase = state.phase
                yield NativePhaseChanged(last_phase, self._process._state.require_identity())
                live = await self._held.continue_with(
                    self._process, session_id, content.acp_prompt_blocks()
                )
                self._held = NoLivePrompt()
                ending: AcpTurnEnding = SettledAcpTurn()
                inbox_task: asyncio.Task[TurnInboxItem] = asyncio.create_task(delivery.inbox.get())
                frames_task: asyncio.Task[tuple[AcpPromptFrame, ...]] = asyncio.create_task(
                    live.next_frames()
                )
                loop = asyncio.get_running_loop()
                last_activity = loop.time()
                try:
                    while True:
                        idle = loop.time() - last_activity
                        deadlines: list[float] = []
                        if state.has_quiet_transition:
                            deadlines.append(max(0.0, self.REPLY_QUIET_SECONDS - idle))
                        stall_budget = state.phase.silence_budget(
                            model_wait=self.MODEL_STALL_SECONDS,
                            post_reply_wait=self.POST_REPLY_HOLD_SECONDS,
                        )
                        if stall_budget is not None:
                            deadlines.append(max(0.0, stall_budget - idle))
                        wait_timeout = min(deadlines) if deadlines else None
                        done, _ = await asyncio.wait(
                            {frames_task, inbox_task},
                            timeout=wait_timeout,
                            return_when=asyncio.FIRST_COMPLETED,
                        )
                        if not done:
                            idle = loop.time() - last_activity
                            if idle >= self.REPLY_QUIET_SECONDS:
                                quiet = state.observe_quiet_silence()
                                if quiet is not None:
                                    last_phase = quiet
                                    yield NativePhaseChanged(
                                        last_phase, self._process._state.require_identity()
                                    )
                            stall_budget = state.phase.silence_budget(
                                model_wait=self.MODEL_STALL_SECONDS,
                                post_reply_wait=self.POST_REPLY_HOLD_SECONDS,
                            )
                            if stall_budget is not None and idle >= stall_budget:
                                ending = state.phase.silence_ending(stall_budget, AcpTurnEnding)
                                break
                            continue
                        if inbox_task in done:
                            last_activity = loop.time()
                            item = inbox_task.result()
                            for progress_event in state.commit_progress():
                                yield progress_event
                            for event in item.apply_to_acp_turn(
                                steer=live.steer,
                                send_boundary=delivery.send_boundary,
                                input_start=delivery.input_start,
                            ):
                                yield event
                            state.phase = state.phase.input_started()
                            if state.phase != last_phase:
                                last_phase = state.phase
                                yield NativePhaseChanged(
                                    last_phase, self._process._state.require_identity()
                                )
                            inbox_task = asyncio.create_task(delivery.inbox.get())
                        if frames_task in done:
                            last_activity = loop.time()
                            batch = frames_task.result()
                            if not batch:
                                break
                            for frame in batch:
                                for event in frame.apply(state, self._remember_applied):
                                    yield event
                                if state.phase != last_phase:
                                    last_phase = state.phase
                                    yield NativePhaseChanged(
                                        last_phase, self._process._state.require_identity()
                                    )
                            frames_task = asyncio.create_task(live.next_frames())
                except asyncio.CancelledError:
                    await live.cancel_and_close()
                    raise
                finally:
                    for pending_task in (inbox_task, frames_task):
                        if not pending_task.done():
                            pending_task.cancel()
                            with suppress(asyncio.CancelledError):
                                await pending_task
                    await ending.release(self, live)
                for event in ending.events(state, self._process._state.require_identity()):
                    yield event
            except (AcpRpcError, ConnectionError, TimeoutError) as error:
                message = str(error)
                yield events.Error(text=message)
                yield events.Done(text=message, ok=False, failure=BackendFailed(message))

    async def abort[Result](self, owner: asyncio.Task[Result]) -> None:
        del owner
        for active in self._bound_sessions():
            with suppress(AcpRpcError):
                await self._process.cancel(active)

    async def close_idle(self) -> None:
        async with self._lock:
            bound_sessions = self._bound_sessions()
            self._acp_session = NoAcpSessionId()
            self._held.close()
            self._held = NoLivePrompt()
            self._applied_model = ""
            self._applied_thinking = ""
            for active in bound_sessions:
                await self._process.close_session(active)

    async def compact(self, thread, instructions: object = "") -> CompactionOutcome:
        async with self._lock:
            try:
                session_id, _, _ = await self._ensure_acp_session(
                    thread,
                    worktree=thread.worktree.path,
                )
                extra = instructions.strip() if isinstance(instructions, str) else ""
                prompt_text = f"/compact {extra}" if extra else "/compact"
                state = AcpTurnStreamState()
                async for frame in self._process.prompt(
                    session_id,
                    [{"type": "text", "text": prompt_text}],
                ):
                    for _ in frame.apply(state, self._remember_applied):
                        pass
                return PlacedCompaction(
                    summary=state.full_text or "Compacted via Antigravity ACP",
                    tokens_before=UnreportedCount(),
                )
            except (AcpRpcError, ConnectionError, TimeoutError) as error:
                return FailedCompaction(str(error))


AntigravityAcpBackend.require_event_family(AntigravityAcpUpdate)
