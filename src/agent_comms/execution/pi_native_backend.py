"""The Pi 0.85.1 runtime as an AgentBackend: one retained Pi RPC child per thread session.

``PiNativeBackend`` is the only entry point Core uses for this runtime. It owns
the per-session child (``PersistentPiSession``), its launch command, and the
conversions from Pi's RPC, session file and settings vocabulary to Core's
records. The transport, child lifecycle and turn machinery stay in private
implementation modules (``backend``, ``pi_commands``, ``pi_events``,
``native_entries``) and are imported lazily: this module is declared while
``threads`` is still importing.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AsyncExitStack
from functools import partial
from pathlib import Path
from typing import ClassVar, Never, Self

from agent_comms.execution import agent_events as events
from agent_comms.comms import Comms
from agent_comms.coordination.work import CoordinationWork
from agent_comms.execution import backend
from agent_comms.execution.agent_backend import (
    CompactionOutcome,
    FailedCompaction,
    NothingToCompaction,
    PlacedCompaction,
    RuntimeLocation,
    ServedAgentBackend,
)
from agent_comms.execution.agent_event import AgentEvent
from agent_comms.execution.backend_declarations import (
    PiNativeBackendDeclaration,
    PiSessionFileDeclaration,
)
from agent_comms.execution.config_options import ConfigOptions
from agent_comms.execution.fresh_private_session import create_fresh_private_session
from agent_comms.execution.launch_runtime import LaunchRuntime
from agent_comms.execution.native_arguments import NativeArguments
from agent_comms.execution.native_entries import NativeEvidenceScope
from agent_comms.execution.native_failures import NativePiUnavailable
from agent_comms.execution.native_fork import RuntimeForkHelper, RuntimeForkRequest
from agent_comms.execution.native_session_files import (
    ForkedSession,
    NativeSessionFiles,
    NativeSessionLocks,
)
from agent_comms.execution.native_session_prepare import NativeSessionPreparation
from agent_comms.execution.owned_turn import TurnDelivery
from agent_comms.execution.persistent_pi_session import (
    PersistentPiSession as PersistentPiSession,
)
from agent_comms.execution.pi_payloads import PiResponseData, StateData
from agent_comms.execution.runtime_observations import AgentInfo
from agent_comms.execution.agent_backend import ServedRuntimeLocation
from agent_comms.execution.native_transcript import (
    NativeTranscript,
    NativeTranscriptLocation,
)
from agent_comms.execution.pi_commands import BoundCompact, NativeQuery
from agent_comms.execution.pi_events import NativePiEvent
from agent_comms.execution.pi_session_name import sync_pi_session_name
from agent_comms.execution.pi_wire import PiOmitted
from agent_comms.execution.private_nk_entrypoint import RootLaunch
from agent_comms.execution.selected.session import SavedSelectedSession
from agent_comms.execution.session_revision import SessionObservation, SessionRevision
from agent_comms.execution.turn_watchdog import TurnWait
from agent_comms.registry.agent_settings import AgentSettings
from agent_comms.registry.agent_settings_wire import ThreadSettingsScope
from agent_comms.execution.turn_inbox import InputContent
from agent_comms.execution.turn_runner import TurnRunner
from agent_comms.installer.active_route import resolve_comms_route
from agent_comms.nominal.field_codec import AcpSessionId
from agent_comms.registry.thread_model import ThreadModel, UndeclaredModel
from agent_comms.registry.threads import Thread
from agent_comms.team.pi_rule_gate import PiRedeal, PiRuleGate
from agent_comms.transport.native_tool_transport import GatedToolTransport, ToolListener

# The event kinds Pi 0.85.1 writes to RPC stdout, as built for Core. Sources,
# all in @earendil-works/pi-coding-agent 0.85.1 as patched by stack/:
#   dist/core/agent-session.d.ts   AgentSessionEvent union
#   pi-agent-core dist/types.d.ts   AgentEvent union (agent_start .. tool_execution_end)
#   dist/modes/rpc/rpc-mode.js      output(): response, extension_ui_request, extension_error
#   stack/native/patch-native-steering.py  steering_interrupt_started / _completed
PI_0_85_1_EVENT_KINDS: frozenset[str] = frozenset({
    "agent_start", "agent_end", "agent_settled", "native_operation_error",
    "turn_start", "turn_end",
    "message_start", "message_update", "message_end", "native_output_committed",
    "tool_execution_start", "tool_execution_update", "tool_execution_end",
    "input_committed", "context_committed", "turn_context_observed", "model_request_progress",
    "queue_update", "entry_appended", "session_info_changed", "thinking_level_changed",
    "bash_execution_update",
    "compaction_start", "compaction_end",
    "auto_retry_start", "auto_retry_end",
    "native_retry_start", "native_retry_end", "native_length_continuation",
    "summarization_retry_scheduled", "summarization_retry_attempt_start",
    "summarization_retry_finished",
    "steering_interrupt_started", "steering_interrupt_completed",
    "response", "extension_ui_request", "extension_error",
})


class PiSessionFile(NativeTranscriptLocation, ServedRuntimeLocation, PiSessionFileDeclaration):
    """The native backend's stored Pi transcript."""

    def select_session(self, directory, execution, source_reads, *, participant):
        path = Path(self.path).absolute()
        retained = execution.retained_source(path)
        identity = (retained.identity if retained is not None else
                    source_reads.for_source(path).session_identity())
        return SavedSelectedSession(directory, identity=identity,
                                    owner=participant.owner.thread.incarnation.require_recorded())

    def history_source(self, root, incarnation):
        return NativeTranscript(Path(self.path))

    def imported_sources(self):
        return NativeTranscript(Path(self.path)).imported_sources()

    def storage_files(self):
        return (NativeSessionLocks(Path(self.path)),)

    def session_observation(self, root: Path, thread: Thread) -> SessionObservation:
        return SessionRevision.observe(NativeSessionFiles.for_identity(
            NativeEvidenceScope.locate_session(self.path),
            root=root, owner=thread.incarnation.require_recorded()))

    def sync_session_name(self, name: str) -> None:
        sync_pi_session_name(Path(self.path), name)

    @property
    def saved_model(self) -> ThreadModel:
        """The newest model the saved session selected, read from its tail."""
        return next((model for entry in NativeTranscript(Path(self.path)).tail()
                     for model in entry.saved_models), UndeclaredModel())


class PiNativeBackend(
    PersistentPiSession,
    ServedAgentBackend,
    PiNativeBackendDeclaration,
):
    """Pi 0.85.1 over RPC: one retained child per thread session in this worker.

    The instance owns the session's child. Its launch command (``agent_bin``
    plus ``agent_args``) and the publisher of attested session info are fixed
    when the worker creates it.
    """

    location_type: ClassVar[type[RuntimeLocation]] = PiSessionFile
    event_kinds: ClassVar[frozenset[str]] = PI_0_85_1_EVENT_KINDS

    def __init__(
        self,
        configuration: ConfigOptions,
        comms: Comms,
        observe: Callable[[Thread, StateData, AgentInfo], Awaitable[None]],
    ) -> None:
        super().__init__()
        self.configuration, self.comms = configuration, comms
        self.observe = observe

    @classmethod
    def for_worker(cls, runner: TurnRunner, session_id: AcpSessionId) -> Self:
        return cls(
            runner.inputs.state(session_id).owned().configuration, runner.comms,
            partial(runner.observe_selected_preparation, session_id),
        )

    @classmethod
    def start_rule_deal(cls, comms: Comms, thread: Thread) -> None:
        PiRedeal.of(comms, thread).start()

    @classmethod
    def new_location(cls, root, worktree) -> PiSessionFile:
        return PiSessionFile(str(create_fresh_private_session(root, worktree=worktree).path))

    def arguments(self, thread: Thread) -> tuple[str, ...]:
        """Pi's command-line arguments for this thread's model and thinking level."""
        return thread.model.native(self.configuration.agent_args).with_thinking(
            thread.thinking_level
        ).argv

    # -- lifecycle --------------------------------------------------------

    async def prepare(self, thread: Thread, *, open_native=None) -> StateData:
        """Launch (or reuse) and attest the idle child for ``thread``'s saved session."""

        if open_native is None:
            open_native = NativeSessionPreparation.open
        thread = await CoordinationWork.run_worker(partial(
            self.comms.registry.require, thread.name,
        ))
        environment = await CoordinationWork.run_worker(lambda: self.configuration.native_environment(
            thread, self.comms.registry.snapshot(),
        ))
        package = self.comms.owners.require_private_launch().native_package
        return await open_native(
            self,
            self.configuration.launch.binary,
            self.comms.threads.native_launch_arguments(
                thread, NativeArguments.parse(self.arguments(thread)), package.path),
            package=package,
            worktree=thread.worktree.path,
            root=self.comms.root,
            owner=thread.incarnation.require_recorded(),
            session_directory=thread.native_session_directory(self.comms.root),
            delivery=PiRuleGate.of(self.comms, thread).delivery(),
            environment=environment,
            session_file=thread.writable_runtime.read_key,
            observe=partial(self.observe, thread),
        )

    async def inspect(self, thread: Thread, request: NativeQuery) -> PiResponseData:
        """Answer one Pi query on the idle child, preparing it first when needed."""
        return await self.child_state.inspect(self, partial(self.prepare, thread), request)

    # -- RunsTurns / Steers / Interrupts ------------------------------------

    async def run_turn(
        self, thread: Thread, content: InputContent, delivery: TurnDelivery
    ) -> AsyncIterator[AgentEvent]:
        # Model changes are stored for the next turn after its selected snapshot was
        # acquired. Extension selection is a launch-time fact, so build the launch
        # from the current declaration rather than switching providers after spawn.
        thread = await CoordinationWork.run_worker(partial(
            self.comms.registry.require, thread.name,
        ))
        images = {"images": content.images} if content.images else {}
        package = self.comms.owners.require_private_launch().native_package
        provider = thread.model.native(NativeArguments(())).provider_type
        # A thread that has saved nothing yet has no session to name its conversation by.
        session_file = thread.writable_runtime.arguments().get("session_file")
        last_context_used = 0
        async with provider.turn(session_file):
            async for event in self._turn_events(thread, content, delivery, images, package):
                last_context_used = event.observe_context_used(last_context_used)
                yield event
        if provider.exceeds_compaction_limit(last_context_used):
            await self.compact(thread, None)
        # The turn recorded its context when it ended, so what the record says is the whole
        # observation: the model that holds its own context compacted it, and that is the
        # protocol's own compaction whatever engine asked for one.
        recorded = await CoordinationWork.run_worker(partial(provider.context_sizes, session_file))
        for event in events.ContextChange.recorded(recorded).compaction_events():
            yield event

    def _turn_events(self, thread, content, delivery, images, package):
        execution = AgentSettings.at(self.comms.root).execution_for(
            ThreadSettingsScope(thread.project_path.name, thread.name)
        )
        return backend.stream_agent_events(
            self.configuration.launch.binary,
            self.comms.threads.native_launch_arguments(
                thread, NativeArguments.parse(self.arguments(thread)), package.path),
            content.text,
            delivery.worktree,
            delivery.environment,
            **images,
            model_wait=TurnWait.for_model_timeout(execution.resolved_model_progress_timeout()),
            prompt_start_timeout=execution.resolved_prompt_start_timeout(),
            context_contributions=content.contributions,
            **thread.writable_runtime.arguments(),
            steering_queue=delivery.inbox,
            finish_event=delivery.finish_event,
            send_boundary=delivery.send_boundary,
            input_start=delivery.input_start,
            cursor_delivery=delivery.cursor_delivery,
            request_observer=delivery.request_progress,
            persistent_session=self,
            package=package,
            root=self.comms.root,
            owner=thread.incarnation.require_recorded(),
            session_directory=thread.native_session_directory(self.comms.root),
            deal_delivery=PiRuleGate.of(self.comms, thread).delivery(),
            ui_request=delivery.ui_request,
            tool_mode=delivery.tool_mode,
        )

    async def abort[Result](self, owner: asyncio.Task[Result]) -> None:

        await backend.terminate_task_process(owner)

    # -- Compacts ---------------------------------------------------------

    async def compact(self, thread: Thread, instructions: str | None) -> CompactionOutcome:
        """Ask Pi's own engine to compact through its ``compact`` RPC."""
        try:
            await self.prepare(thread)
            current = self.child_state.idle().child
            async with AsyncExitStack() as resources:
                listener = ToolListener.create(current.key[0].session.directory)
                resources.push_async_callback(listener.close)
                transport: GatedToolTransport[Never] = GatedToolTransport(
                    listener, PiRuleGate.of(self.comms, thread), pid=current.proc.pid)
                await transport.start()
                command = BoundCompact(
                    custom_instructions=PiOmitted.from_input(instructions),
                    owner_tools=listener.connection,
                )
                data = (await self.inspect(thread, command)).require_compaction()
        except NativePiUnavailable as error:
            return FailedCompaction(str(error))
        return next((PlacedCompaction(
            summary=summary,
            tokens_before=data.tokens_before,
        ) for summary in data.summary.present()), NothingToCompaction())

    # -- Forks ------------------------------------------------------------

    @classmethod
    async def fork(
        cls, parent: Thread, launcher: str, runtime: LaunchRuntime, root: Path,
    ) -> PiSessionFile:
        """Copy the parent's whole saved history with Pi's own session manager."""
        package = await CoordinationWork.run_worker(
            lambda: RootLaunch.package_for_command(resolve_comms_route(None), launcher, runtime)
        )
        directory = await CoordinationWork.run_worker(partial(ForkedSession.prepared_directory, root))
        identity = await RuntimeForkHelper.run(
            RuntimeForkRequest(str(package.path), parent.runtime.path, str(parent.worktree),
                               str(directory), runtime=runtime), cwd=parent.worktree.path,
        )
        return PiSessionFile(identity.session_file)


PiNativeBackend.require_event_family(NativePiEvent)
