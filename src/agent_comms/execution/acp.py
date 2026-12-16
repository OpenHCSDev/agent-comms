"""Agent communications — ACP server on the official protocol library.

Implements an Agent Client Protocol agent so ACP clients (Toad, Zed, VS Code)
attach to the coordination wire natively: each client session is one thread
on the wire, prompts are messages on the bus, and replies come back as
``agent_message_chunk`` session updates.

Two turn modes share one session:

- **agent** (default): the prompt runs a real coding agent (pi, headless
  ``--print`` mode) and streams its thinking, tools, and response.
- **relay**: ``@peer``, ``#channel``, or ``!relay`` sends directly to the
  coordination wire without launching another coding turn.

An explicit ``!agent`` prefix selects the coding turn mode.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
import time
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator, Iterator, Sequence
from contextlib import AsyncExitStack, asynccontextmanager, contextmanager
from dataclasses import dataclass
from functools import partial
from typing import ClassVar

from acp import RequestError
from acp.agent.connection import AgentSideConnection
from acp.connection import StreamEvent
from acp.core import DEFAULT_STDIO_BUFFER_LIMIT_BYTES
from acp.schema import (
    ClientCapabilities,
    Implementation,
    InitializeResponse,
    LoadSessionRequest,
    LoadSessionResponse,
    NewSessionRequest,
    NewSessionResponse,
    PromptRequest,
    PromptResponse,
    SetSessionConfigOptionResponse,
    TextContentBlock,
)
from acp.stdio import stdio_streams
from pydantic import BaseModel, JsonValue, ValidationError

from agent_comms.execution import acp_extension
from agent_comms.comms import Comms, wire
from agent_comms.coordination.cohort import next_sealed_assignment
from agent_comms.coordination.coordinator import Coordination
from agent_comms.coordination.database import CoordinationStore
from agent_comms.coordination.errors import IdentityConflict, Refused
from agent_comms.coordination.tables.assignments import WakeAssignment
from agent_comms.execution import manual_compaction_bridge
from agent_comms.execution.acp_failure import NativeTurnError
from agent_comms.execution.acp_request_consumer import AcpRequestConsumer
from agent_comms.execution.agent_backend import CompactionOutcome
from agent_comms.execution.config_options import ConfigOptions
from agent_comms.execution.coordinated_runtime import SelectedExecution
from agent_comms.execution.process_platform import ProcessName
from agent_comms.execution.questions import Answer, CancelledAnswer, Question
from agent_comms.execution.acp_questions import AcpQuestionAsker
from agent_comms.execution.controller import (
    ControllerSeat,
    Controller,
    NoController,
    SessionController,
    SessionUpdateSink,
)
from agent_comms.execution.cursor_owner import CursorOwner
from agent_comms.execution.cursor_publication import CursorPublication
from agent_comms.execution.drain_failures import drain_failures
from agent_comms.execution.image_inputs import prompt_images
from agent_comms.execution.input_drain import (
    InboxUnchanged,
    InputDrain,
    SchedulesWake,
    WakeDue,
    WakeHeld,
    WakeOutcome,
)
from agent_comms.execution.input_effects import InputEffects
from agent_comms.execution.launch_root import LaunchRoot, started
from agent_comms.execution.login import run_login
from agent_comms.execution.native_arguments import (
    ConfiguredBinary,
    InheritedArguments,
    LaunchArguments,
    LaunchBinary,
)
from agent_comms.execution.native_entries import NativeEvidenceScope
from agent_comms.execution.queued_input import DeliveredInput
from agent_comms.execution.runtime import RuntimeProxy
from agent_comms.execution.selected.actions import BoundSelectedWriteAuthority
from agent_comms.execution.selected.write_plan import SelectedWritePlans
from agent_comms.execution.session_effects import SessionEffects
from agent_comms.execution.session_lifecycle import AttachedSessionLifecycle, SessionControllerSeat, SessionLifecycle
from agent_comms.transport.acp_update_sink import AcpUpdateSink
from agent_comms.execution.session_updates import encode_updates
from agent_comms.execution.turn_effects import TurnEffects
from agent_comms.execution.turn_runner import RELAY_PREFIX, TurnRunner
from agent_comms.installer.active_route import ActiveRoute
from agent_comms.messaging.channel_targets import NamedTarget
from agent_comms.messaging.message_bus import MessageBus
from agent_comms.messaging.publisher import ResponseWrites
from agent_comms.nominal.field_codec import (
    AcpSessionId,
    AcpSessionIdText,
    ClaimId,
    FieldCodec,
    RootId,
)
from agent_comms.registry.activity import FailedWakeDiagnostic
from agent_comms.registry.thread_identity import OwnerIdentity
from agent_comms.registry.threads import Thread
from agent_comms.transport.owner_connection import socket_path
from agent_comms.transport.owner_requests import RetainedOwnerLaunch
from agent_comms.transport.runtime_server import RuntimeServer
from agent_comms.coordination.cohort_schema import AcceptanceFrontier
from agent_comms.coordination.cohort import AcceptedCohort
from agent_comms.coordination.cohort_schema import CohortDeliveries
from agent_comms.coordination.cohort_schema import CohortTable
from agent_comms.coordination.cohort_foreground import DrainRecipient
from agent_comms.coordination.session import NativeCommit
from pathlib import Path
from agent_comms.errors import RelationViolationError
from acp.schema import SessionInfoUpdate
from agent_comms.coordination.tables.annotations import SpanAnnotationsRow
from agent_comms.coordination.working_memory_annotations import (
    PreviouslyRequestedAnnotation,
    WorkingMemoryAnnotations,
)
from agent_comms.execution.acp_extension import ContextAnnotatedUpdate
from agent_comms.execution.annotation_disclosure import DisclosureWithheld
from agent_comms.execution.working_memory_disclosure import DisclosureState
from agent_comms.working_memory.working_memory_labels import QuestionVersion
from agent_comms.working_memory.working_memory_questions import KindQuestion
from agent_comms.working_memory.working_memory_requests import (
    AnnotationBudgetExhausted,
    DisclosureRequest,
    FailedAnnotationOutcome,
)
from metaclass_registry.declared_family import DeclaredFamily
from agent_comms.messaging.message_reference import MessageReference
from agent_comms.messaging.retained_task_facts import RetainedTaskFacts

@dataclass(frozen=True)
class AnnotationPolicy(DeclaredFamily, affix="AnnotationPolicy"):
    @classmethod
    def configured(cls):
        raw = os.environ.get("AGENT_COMMS_ANNOTATION_POLICY")
        return FieldCodec.decode(cls, json.loads(raw)) if raw else DisabledAnnotationPolicy()

    @abstractmethod
    def observe(self, worker, session_id, manifest, values): ...
@dataclass(frozen=True)
class DisabledAnnotationPolicy(AnnotationPolicy):
    def observe(self, worker, session_id, manifest, values):
        pass
@dataclass(frozen=True)
class GrantedAnnotationPolicy(AnnotationPolicy):
    source: MessageReference

    def observe(self, worker, session_id, manifest, values):
        worker.start(self, session_id, manifest, values)

    def acquire(self, comms, incarnation):
        snapshot = comms.registry.snapshot()
        owner = snapshot.require(incarnation.resolved(snapshot).name)
        with comms.bus.bus.reading() as original:
            facts = RetainedTaskFacts.capture(original, owner.incarnation)
            current = facts.current_authored_sources(owner, snapshot)
            selected = next((message for message in current if message.reference == self.source), None)
            if selected is None:
                raise RelationViolationError("Annotation grant is absent, superseded or dropped")
            grant = selected.task.require_annotation_grant()
            grant.require_publication(selected.sender, snapshot, original)
            rules = tuple(rule for message in current
                          for rule in message.task.annotation_rules(message, facts))
        return grant, rules



@dataclass
class AcpSelectedWriteAuthority(BoundSelectedWriteAuthority):
    agent: CommsAgent
    session_id: AcpSessionId
    plans: SelectedWritePlans

    def select(self, assignment, owner, generation, action):
        plan = self.plans.load(assignment, owner, generation)
        if plan is None:
            return action
        self.require_current(assignment, owner, plan.operation_id)
        return action.with_plan(self, plan, assignment, owner)

    def require_current(
        self, assignment: WakeAssignment, owner: Thread, operation_id: ClaimId
    ) -> None:
        bound = self.agent._selected_write_controllers.get((owner.name, assignment.wire_seq))
        if bound is None or bound[0] != operation_id:
            raise IdentityConflict("Selected write original controller is no longer bound")
        controller = bound[1]
        controller.require_current(self.agent, self.session_id)

    @contextmanager
    def writing(
        self, assignment: WakeAssignment, owner: Thread, operation_id: ClaimId
    ) -> Iterator[None]:
        self.require_current(assignment, owner, operation_id)
        try:
            yield
            self.plans.applied(assignment, owner, operation_id)
        finally:
            # An accepted intent is never retried, so a failed write ends its binding too.
            del self.agent._selected_write_controllers[(owner.name, assignment.wire_seq)]


@dataclass(frozen=True, kw_only=True)
class SelectedWakeCheck(SchedulesWake):
    """A selected turn runs beside the owner's observation, which hands it later messages."""

    execution: SelectedExecution
    thread: str
    owner: OwnerIdentity

    async def run(self) -> WakeOutcome:
        inputs, session_id = self.inputs, self.session_id
        effects = inputs.effects
        root_id = inputs.comms.owners.require_private_launch().wire_root_id
        # Selection may have been scheduled just before maintenance began.
        # A deferred selection is not a successful drain or diagnostic recovery.
        hold = await Coordination.run_worker(inputs.comms.owners.maintenance.read)
        if hold.turn_pending:
            return WakeHeld(hold)
        async with drain_failures(inputs.comms, self.thread, self.owner, FailedWakeDiagnostic):
            before = await inputs._observe_private_revision(session_id, root_id)
            result = await effects.turns.run_selected(session_id, self.execution)
            if result is not None:
                # A disconnected client must not turn a settled claim into an
                # apparent model failure. Reconnect reads the same durable row.
                await effects.cursors.publish(
                    session_id, self.thread, selected_status=result.cursor_status
                )
            else:
                # N (or absent-audience) rows prove coverage, not an injected
                # input. Extend only an existing current generation or an all-N prefix;
                # old-generation Pi evidence cannot initialize this cursor on reconnect.
                await effects.cursors.publish(session_id, self.thread, advance=True)
                if before == await inputs._observe_private_revision(session_id, root_id):
                    inputs.state(session_id).receive(InboxUnchanged(before))
        return WakeDue()


class DrainFound(ABC):
    """What one drain's coordinator pass found; each member owns how that drain ends."""

    @abstractmethod
    async def finish(self, agent: CommsAgent, drain: DrainPass) -> None: ...


class PublishesCursor(DrainFound):
    """A drain that ends by publishing its owner's cursor to the attached client."""

    advance: ClassVar[bool] = False

    async def finish(self, agent: CommsAgent, drain: DrainPass) -> None:
        await agent.cursors.publish(drain.session_id, drain.thread_name, advance=self.advance)


class HeldDrain(PublishesCursor):
    """Background wakes are off or the owner is stopped. Input permission changes still
    reach the client; nothing is accepted or selected."""


class NothingPendingDrain(PublishesCursor):
    """No sealed assignment past the cursor. Extend only an existing current generation or an
    all-N prefix."""

    advance = True


@dataclass(frozen=True)
class RunningTurnDrain(PublishesCursor):
    """A running turn takes its owner's pending messages as inputs; whatever it cannot take
    wakes this owner once the turn ends."""

    owner: Thread
    after_seq: int

    async def finish(self, agent: CommsAgent, drain: DrainPass) -> None:
        await DeliveredInput.deliver_pending(
            agent.inputs, drain.session_id, self.owner, drain.bus, drain.root_id, self.after_seq
        )
        await super().finish(agent, drain)


class MaintenanceHeldDrain(DrainFound):
    """An install holds new turns. The accepted row stays in its durable assignment ledger,
    unselected; the maintenance witness wakes observation again on READY, without replaying
    this bus input."""

    async def finish(self, agent: CommsAgent, drain: DrainPass) -> None:
        """Nothing to start until the install releases its hold."""


@dataclass(frozen=True)
class PendingDrain(DrainFound):
    owner: OwnerIdentity

    async def finish(self, agent: CommsAgent, drain: DrainPass) -> None:
        SelectedWakeCheck(
            session_id=drain.session_id, inputs=agent.inputs, execution=drain.execution,
            thread=drain.thread_name, owner=self.owner,
        ).schedule()


@dataclass(frozen=True, kw_only=True)
class DrainPass(DrainRecipient):
    """One drain of a private session's inbox, as one coordinator operation: its registry
    entry, the acceptance of new originals, its cursor and its next sealed assignment.

    These were a thread-pool hop and three coordinator operations, each capturing the
    registry again and queueing again behind the other agents' work.
    """

    comms: Comms
    session_id: AcpSessionId
    execution: SelectedExecution
    source_reads: NativeEvidenceScope
    wakes_disabled: bool
    turn_live: bool
    """This session's own turn, read on the loop before the pass is submitted. A turn that
    ends meanwhile posts its own drain; none starts, since only a drain schedules one."""

    def validate_package(self) -> None:
        self.execution.validate()

    def run(self, store: Coordination) -> DrainFound:
        snapshot = self.comms.registry.snapshot()
        owner = snapshot.require(self.thread_name)
        if self.wakes_disabled:
            return HeldDrain()
        for _ in snapshot.status(self.thread_name).stopped_items(owner):
            return HeldDrain()
        if not owner.process_identity.runs_here():
            raise IdentityConflict("private N/K ACP recipient is not this process owner")
        self.accept(store)
        # Acceptance visited the originals; pending work still starts at what the native
        # history proves consumed, including work below the frontier.
        after_seq = CursorOwner._read_owned(
            self.bus, self.root_id, self.thread_name, self.source_reads, store,
        ).covered_seq
        if InputDrain.execution_owned(owner, turn_live=self.turn_live):
            return RunningTurnDrain(owner, after_seq)
        with store.session.read():
            participant = store.participants.get(owner.incarnation.require_recorded().lookup)
            if next_sealed_assignment(store, participant.lookup, after_seq=after_seq) is None:
                return NothingPendingDrain()
            # An older turn is still running: refuse idle handling and let the drain
            # diagnostic explain the refusal; never retire or replay that turn here.
            participant.pointer.require_idle()
        if self.comms.owners.maintenance.read().turn_pending:
            return MaintenanceHeldDrain()
        return PendingDrain(snapshot.owner_identity(self.thread_name))

    async def accepted(self, store_path: Path) -> None:
        await Coordination.run_async(store_path, self.accept)

    def accept(self, resource: Coordination) -> None:
        with resource.session.capture(self.bus) as boundary, self.bus.bus.reading() as source:
            boundary.privacy.require_root(self.root_id, IdentityConflict("native namespace changed"))
            lookup = self.recorded_lookup(boundary.registry)
            with resource.session.read():
                db = resource.session._connection
                CohortTable.require_installed(db)
                after_seq = AcceptanceFrontier.scan_after(
                    db,
                    wire_root_id=self.root_id,
                    recipient_lookup=lookup,
                )
                sealed = CohortDeliveries.sealed_sequences_after(
                    db,
                    wire_root_id=self.root_id,
                    recipient_lookup=lookup,
                    after_seq=after_seq,
                    limit=AcceptanceFrontier.page,
                )
            originals = source.received(
                lookup, after=after_seq, limit=AcceptanceFrontier.page, descending=False,
            )
            addressed = tuple(original.seq for original in originals)
            # Progress comes from every addressed original in the fixed source
            # cut, including already sealed/historical recipient rows.
            unaccepted = []
            for initial in originals:
                if initial.seq in sealed:
                    continue
                recipients = [r for r in initial.recipients if r.recipient_lookup == lookup]
                if not recipients:
                    raise RelationViolationError("checked initial lookup differs from bus row.")
                if any(r.canonical_thread == self.thread_name for r in recipients):
                    unaccepted.append(initial)
        visited_after = addressed[-1] if addressed else after_seq
        if not unaccepted and visited_after == after_seq:
            # Nothing to record and the frontier stays where this cut read it: the write
            # below would take the coordinator's exclusive lock to change no row.
            return
        if unaccepted:
            self.validate_package()
        # The frontier cannot outlive a rolled-back acceptance, nor does it
        # assert that any native input was consumed.
        with (
            NativeCommit(self.bus) as boundary,
            self.bus.bus.reading() as source,
            resource.session.writing() as db,
        ):
            boundary.privacy.require_root(self.root_id, IdentityConflict("native namespace changed"))
            for initial in unaccepted:
                # Frozen recipients keep their original names after a rename.
                AcceptedCohort.record(source.delivery(initial.seq), boundary.privacy, resource, db)
            AcceptanceFrontier(
                wire_root_id=self.root_id,
                recipient_lookup=lookup,
                through_seq=visited_after,
            ).advance(db)


class SdkSessionConnection(AgentSideConnection, SessionController, AcpUpdateSink):
    """The SDK connection and controller publish one Core acceptance answer."""

    async def publish_update(self, *, session_id: AcpSessionId, update: BaseModel) -> bool:
        await self.session_update(session_id=AcpSessionIdText.encode(session_id), update=update)
        return True


    def require_current(self, seat: ControllerSeat, session_id: AcpSessionId) -> None:
        if self is not seat.current_client:
            raise IdentityConflict("Selected write ACP controller changed")

    async def ask(
        self, seat: ControllerSeat, session_id: AcpSessionId, question: Question,
    ) -> Answer:
        if self is seat.current_client:
            return await question.ask(
                AcpQuestionAsker(self, AcpSessionIdText.encode(session_id)))
        return CancelledAnswer()


class CommsAgent(SessionEffects, InputEffects, TurnEffects, SessionControllerSeat):
    """ACP agent bound to one Comms wire.

    Session -> thread. Coding prompts run the configured backend; targeted
    prompts publish to the shared wire. Replies belong to the thread's bus view.
    """

    session_lifecycle_class = SessionLifecycle

    @property
    def controller_runtime(self) -> RuntimeServer:
        return self._runtime

    def __init__(
        self,
        comms: Comms,
        agent_bin: LaunchBinary = ConfiguredBinary(),
        agent_args: LaunchArguments = InheritedArguments(),
        *,
        auto_wake: bool,
        use_unstable_protocol: bool = False,
    ):
        self._comms = comms
        self.use_unstable_protocol = use_unstable_protocol
        self._runtime = RuntimeServer(comms, self)

        self.annotations = AnnotationWorker(comms, self._runtime, AnnotationPolicy.configured())
        self.cursors = CursorPublication(comms, self._runtime)
        self.turns = TurnRunner(
            comms,
            self._runtime,
            self,
        )
        self.sessions = self.session_lifecycle_class(comms, self._runtime, self)
        self.inputs = InputDrain(
            comms, self.sessions, self._runtime, self, auto_wake,
            ConfigOptions(RetainedOwnerLaunch.configured(agent_bin, agent_args), comms.route),
        )
        self._runtime.bind(self.sessions)
        self.turns.bind(self.sessions, self.inputs)
        # A preplanned write is valid only while its original ACP controller
        # remains attached. Never restore this binding after a process crash.
        self._selected_write_controllers: dict[tuple[str, int], tuple[ClaimId, Controller]] = {}

    def _create_runtime_proxy(self, thread: Thread, session_id: AcpSessionId) -> RuntimeProxy:
        return RuntimeProxy(
            self, thread.incarnation, session_id,
            socket_path(self._comms.root, thread.require_process().pid),
        )

    # Private attachment ABI consumed by runtime/compaction. State exists only
    # on its component; in-process consumers use that owner directly.

    def on_connect(self, client: SdkSessionConnection | NoController) -> None:
        """Called by AgentSideConnection with the client-facing connection."""
        self.sessions.client = client

    # ─── ACP methods ─────────────────────────────────────────────────────────

    @staticmethod
    @contextmanager
    def refusals() -> Iterator[None]:
        """Core exceptions acquire protocol form only when answering an ACP request."""
        try:
            yield
        except Refused as error:
            raise RequestError(error.code, error.message, error.data) from error
        except NativeTurnError as error:
            raise RequestError.internal_error(error.request.error_data()) from error.__cause__

    async def initialize(
        self,
        protocol_version: int,
        client_capabilities: ClientCapabilities | None = None,
        client_info: Implementation | None = None,
    ) -> InitializeResponse:
        with self.refusals():
            return await self.sessions.initialize(protocol_version, client_capabilities, client_info)

    @staticmethod
    def _sdk_request[Request: BaseModel](
        model: type[Request], /, **parameters: JsonValue | Sequence[BaseModel]
    ) -> Request:
        """Reassemble SDK fields and expanded metadata using the SDK declaration."""
        metadata = parameters.pop("_meta", None) or parameters.pop("field_meta", None) or {}
        if not isinstance(metadata, dict):
            raise RequestError.invalid_params(
                {"reason": "ACP metadata must be an object"}
            )
        fields = {name: value for name, value in parameters.items() if name in model.model_fields}
        expanded = {
            name: value for name, value in parameters.items() if name not in model.model_fields
        }
        try:
            return model.model_validate({**fields, "field_meta": {**metadata, **expanded}})
        except ValidationError as error:
            raise RequestError.invalid_params({"reason": str(error)}) from error

    async def new_session(
        self, cwd: str, mcp_servers: Sequence[BaseModel] | None = None, **kwargs: JsonValue
    ) -> NewSessionResponse:
        request = self._sdk_request(
            NewSessionRequest,
            cwd=cwd,
            mcp_servers=[] if mcp_servers is None else mcp_servers,
            **kwargs,
        )
        with self.refusals():
            return await self.sessions.new_session(request)

    async def load_session(
        self,
        cwd: str,
        session_id: str,
        mcp_servers: Sequence[BaseModel] | None = None,
        **kwargs: JsonValue,
    ) -> LoadSessionResponse:
        request = self._sdk_request(
            LoadSessionRequest,
            cwd=cwd,
            session_id=session_id,
            mcp_servers=[] if mcp_servers is None else mcp_servers,
            **kwargs,
        )
        with self.refusals():
            return await self.sessions.load_session(request)

    async def prompt(
        self, session_id: str, prompt: Sequence[BaseModel], **kwargs: JsonValue
    ) -> PromptResponse:
        request = self._sdk_request(PromptRequest, session_id=session_id, prompt=prompt, **kwargs)
        return await self.receive_prompt(request)

    async def receive_prompt(self, request: PromptRequest) -> PromptResponse:
        with self.refusals():
            session_id = FieldCodec.decode(AcpSessionId, request.session_id)
            return await AcpRequestConsumer(self, request, session_id).run()

    async def _compact_request(self, session_id: AcpSessionId, instructions: str | None) -> PromptResponse:
        # The owner process's bridge alone owns the turn lock.
        if session_id in self.sessions.proxies:
            outcome = FieldCodec.decode(
                CompactionOutcome,
                await self.sessions.proxies[session_id].request(
                    "compact", instructions=instructions
                ),
            )
        else:
            outcome = await manual_compaction_bridge.compact_context(
                self.turns, session_id, instructions
            )
        return manual_compaction_bridge.CompactionReply().reply(outcome)

    async def _selected_write_request(self, session_id: AcpSessionId, request) -> PromptResponse:
        owner = self.sessions.require(session_id)
        attached = self._runtime.controller.get().attached(self.sessions.client).require_present(
            RequestError.invalid_params({"reason": "Selected write requires attached ACP controller"})
        )
        scope = await Coordination.run_read_async(
            CoordinationStore.path_in(self._comms.root),
            partial(CursorPublication.scope,
                    MessageBus(self._comms.root, self._comms.registry, ResponseWrites),
                    owner, session_id),
        )
        plans = SelectedWritePlans(self._comms, scope.require_live().wire_root_id)
        acknowledgement = await Coordination.run_worker(
            partial(
                plans.submit,
                owner_name=owner,
                source_seq=request.source_seq,
                source_message_id=request.source_message_id,
                resource=request.resource,
                contents=request.contents,
            )
        )
        self._selected_write_controllers[(owner, request.source_seq)] = (
            acknowledgement.operation_id,
            attached,
        )
        return PromptResponse(stop_reason="end_turn", field_meta=encode_updates(acknowledgement))

    async def _prompt_request(
        self, ingress: AcpRequestConsumer, command: acp_extension.PromptRequest
    ) -> PromptResponse:
        session_id = ingress.session_id
        request = ingress.request
        text = self._prompt_text(request)
        display_text = command.user_text or text
        try:
            images = prompt_images(request)
        except ValueError as error:
            raise RequestError.invalid_params({"reason": str(error)}) from error
        if images and text.lstrip().startswith((*NamedTarget.sigils(), RELAY_PREFIX)):
            raise RequestError.invalid_params(
                {"reason": "Send images to an agent thread, not as a coordination relay."}
            )
        turn_source = await self.turns.active_backend_turn(session_id)
        for _ in turn_source.turn.open_turns():
            if not text.lstrip().startswith((*NamedTarget.sigils(), RELAY_PREFIX)):
                return await self.inputs.accept_followup(
                    turn_source.session_id,
                    owner=turn_source.owner,
                    presentation_session_id=session_id,
                    text=text,
                    display_text=display_text,
                    request=command,
                    images=images,
                )
        execution_session_id = turn_source.session_id
        self.inputs.ensure_live_drain(execution_session_id)
        async with self.inputs.state(execution_session_id).turn_lock:
            # A direct ACP prompt owns this one controller. Owner-socket prompts
            # already carry a private subscriber binding (NoController when absent);
            # only the unbound default yields to the attached ACP client.
            context = self._runtime.controller.set(
                self._runtime.controller.get().attached(self.sessions.client))
            try:
                return await self.turns.prompt_owned(
                    execution_session_id,
                    text=text,
                    images=images,
                    display_text=display_text,
                    input_id=command.input_id,
                    origin=command.origin,
                )
            finally:
                self._runtime.controller.reset(context)

    @staticmethod
    def _require_compaction_text(request: PromptRequest) -> None:
        if len(request.prompt) != 1:
            raise RequestError.invalid_params(
                {"reason": "/compact requires one text block."}
            )
        if not isinstance(request.prompt[0], TextContentBlock):
            raise RequestError.invalid_params(
                {"reason": "/compact requires text only."}
            )

    async def emit_session_identity(
        self, session_id: AcpSessionId, name: str, client: SessionUpdateSink,
    ) -> None:
        """Let a subscriber identify its owner before potentially long replay."""
        await client.publish_metadata(
            session_id=session_id,
            metadata=await self.sessions.metadata(name, session_id=session_id),
        )

    def _debug_log(self, message: str) -> None:
        debug_path = os.environ.get("AGENT_COMMS_DEBUG_LOG")
        if debug_path:
            with open(debug_path, "a") as debug_log:
                debug_log.write(f"[{time.time():.3f}] {message}\n")

    async def cancel(self, session_id: str, **kwargs: JsonValue) -> None:
        with self.refusals():
            return await self.turns.cancel(FieldCodec.decode(AcpSessionId, session_id), **kwargs)

    async def close_session(self, session_id: str, **kwargs: JsonValue):
        with self.refusals():
            return await self.sessions.close_session(FieldCodec.decode(AcpSessionId, session_id))

    async def set_config_option(
        self, config_id: str, session_id: str, value: str | bool, **kwargs: JsonValue
    ) -> SetSessionConfigOptionResponse:
        with self.refusals():
            return await self.sessions.config.set_option(config_id, FieldCodec.decode(AcpSessionId, session_id), value)

    async def authenticate(self, method_id: str, **kwargs: JsonValue) -> None:
        raise RequestError.auth_required({"reason": "agent-comms requires no authentication"})

    # ─── Helpers ─────────────────────────────────────────────────────────────

    async def _drain_private_nk(self, session_id: AcpSessionId, wire_root_id: RootId) -> None:
        """Run a selected private wake for this ACP session.

        This explicitly configured path reuses the reviewed one-shot native
        reservation/send boundary. No schema/participant is installed here;
        both must already belong to the same private root. A failing or
        uncertain native turn propagates and cannot be replayed by a drain.
        """
        launch = self._comms.owners.require_private_launch()
        thread_name = await self.sessions.sync_identity(session_id)
        delivery = self.cursors.delivery(session_id)
        # One execution owns this wake's package acquisition: acceptance of new
        # originals and the selected launch share it instead of verifying twice.
        execution = SelectedExecution(
            root=self._comms.root,
            wire_root_id=wire_root_id,
            owner_name=thread_name,
            native_package=launch.native_package,
            cursor_delivery=delivery,
            write_authority=AcpSelectedWriteAuthority(
                self, session_id, SelectedWritePlans(self._comms, wire_root_id)
            ),
        )
        async with delivery.reading() as source_reads:
            drain = DrainPass(
                bus=MessageBus(self._comms.root, self._comms.registry, ResponseWrites),
                root_id=wire_root_id, thread_name=thread_name, comms=self._comms,
                session_id=session_id, execution=execution, source_reads=source_reads,
                wakes_disabled=self.inputs.background_wakes_disabled,
                turn_live=self.inputs.turn_live(session_id),
            )
            with delivery.measurements.operation("drain_pass"):
                found = await Coordination.run_async(
                    CoordinationStore.path_in(self._comms.root), drain.run)
        await found.finish(self, drain)

    def stop_all(self) -> None:
        """Request every executing session's own stop; attachments have no execution."""
        for state in self.inputs.drained.values():
            state.request_stop()

    @asynccontextmanager
    async def host(self, listener_fd: int) -> AsyncIterator[None]:
        """One host owns its inherited listener and all session cleanup."""
        try:
            self._runtime.inherit_listener(listener_fd)
            await self._runtime.start()
            yield
        finally:
            self.stop_all()
            await self.shutdown()

    async def shutdown(self) -> None:
        """Stop drains and mark threads owned by this ACP connection offline."""
        async with AsyncExitStack() as retirement:
            # CursorPublication owns the cross-observation evidence lifetime;
            # close it after its session/input producers have drained.
            retirement.callback(self.cursors.close)
            retirement.callback(self.inputs.end_sessions)
            retirement.push_async_callback(self.sessions.release_owned)
            retirement.push_async_callback(self.turns.close)
            retirement.push_async_callback(self.sessions.close_proxies)
            retirement.push_async_callback(self.inputs.close)
            retirement.push_async_callback(self.annotations.close)

    @staticmethod
    def _prompt_text(request: PromptRequest) -> str:
        return "\n".join(
            block.text
            for block in request.prompt
            if isinstance(block, TextContentBlock) and block.text
        )


class CommsClient(CommsAgent):
    """A stdio connection attaches to a separately owned executor."""

    session_lifecycle_class = AttachedSessionLifecycle

    @classmethod
    def with_unstable_protocol(cls, comms: Comms, *, auto_wake: bool) -> CommsClient:
        return cls(comms, auto_wake=auto_wake, use_unstable_protocol=True)


ACP_PROCESS = ProcessName("ac-acp")


def main() -> int:
    ACP_PROCESS.publish()
    root = LaunchRoot.startup(sys.argv, ActiveRoute.published_launch)
    started()
    if "--login" in sys.argv[1:]:
        index = sys.argv.index("--login")
        return run_login(sys.argv[index + 1] if index + 1 < len(sys.argv) else "")
    debug_path = os.environ.get("AGENT_COMMS_DEBUG_LOG")
    if debug_path:
        logging.basicConfig(
            level=logging.DEBUG,
            format="%(asctime)s %(name)s %(levelname)s %(message)s",
            filename=debug_path + ".log",
        )
    # The stdio ACP client only attaches to a separately owned worker. A
    # private launch is checked before it can request an owner; the worker
    # independently repeats the same preflight.
    comms = wire(root.path)
    comms.owners.require_launch_authority()

    async def run() -> None:
        if os.environ.get("AGENT_COMMS_DEBUG_LOG"):

            async def watchdog() -> None:
                while True:
                    await asyncio.sleep(5)
                    tasks = [t for t in asyncio.all_tasks() if not t.done()]
                    with open(os.environ["AGENT_COMMS_DEBUG_LOG"], "a") as debug_log:
                        debug_log.write(f"=== watchdog: {len(tasks)} tasks ===\n")
                        for task in tasks:
                            stack = task.get_stack()
                            innermost = [
                                f"{frame.f_code.co_filename.split('/')[-1]}:{frame.f_lineno}"
                                for frame in stack
                                if frame
                            ][-4:]
                            debug_log.write(f"  {task.get_name()}: {' <- '.join(innermost)}\n")

            asyncio.create_task(watchdog())
        agent = CommsClient.with_unstable_protocol(comms, auto_wake=True)

        def observe(event: StreamEvent) -> None:
            agent._debug_log(
                f"{event.direction.value}: {json.dumps(event.message)[:200]}"
            )

        try:
            output_stream, input_stream = await stdio_streams(
                limit=DEFAULT_STDIO_BUFFER_LIMIT_BYTES
            )
            connection = SdkSessionConnection(
                agent, input_stream, output_stream, listening=False,
                use_unstable_protocol=agent.use_unstable_protocol,
                observers=[observe] if os.environ.get("AGENT_COMMS_DEBUG_LOG") else None,
            )
            try:
                await connection.listen()
            finally:
                await asyncio.shield(connection.close())
        finally:
            await agent.shutdown()

    asyncio.run(run())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

class AnnotationWorker:
    def __init__(self, comms: Comms, runtime: RuntimeServer, policy: AnnotationPolicy):
        self.comms, self.runtime, self.policy = comms, runtime, policy
        self.tasks: set[asyncio.Task] = set()

    def observe(self, session_id, manifest, values):
        self.policy.observe(self, session_id, manifest, values)

    def start(self, policy, session_id, manifest, values):
        sessions = self.runtime.agent.sessions
        publish = partial(self.runtime.publish_update, session_id=session_id,
            _expected_client=sessions.client, _expected_thread=sessions.require(session_id),
            _expected_sockets=frozenset(self.runtime.clients.get(session_id, ())))
        task = self.runtime.background(self.run(policy, publish, manifest, values))
        self.tasks.add(task)
        task.add_done_callback(self.retired)

    def retired(self, task):
        self.tasks.discard(task)

    async def close(self):
        tasks = tuple(self.tasks)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def store(self, operation):
        return await Coordination.run_async(CoordinationStore.path_in(self.comms.root),
                                            lambda store: operation(store.annotations))

    async def answer(self, policy, manifest, segment, span, question):
        grant, rules = await Coordination.run_worker(
            partial(policy.acquire, self.comms, manifest.thread))
        grant.require_segment(segment)
        version = QuestionVersion.current(question, rules)
        rows = await Coordination.run_worker(partial(WorkingMemoryAnnotations.labels,
            self.comms.registry.store.coordinator_reader, span, version, grant.classifier))
        if rows:
            return SpanAnnotationsRow.effective(rows)
        state = DisclosureState.capture(segment, span, question, rules)
        request = DisclosureRequest.capture(span, grant.classifier, question, state, policy.source)
        api_key = os.environ.get("OPENROUTER_API_KEY", "")
        if not api_key:
            raise ValueError("Approved annotation route has no configured credential")
        # Reservation is durable before the first external byte. Cancellation
        # or process loss leaves Submitted intact; no subsequent run resends it.
        original = await self.store(lambda owner: owner.reserve(request, grant))
        try:
            response, label = await grant.classifier.classifier.classify(request, api_key)
        except FailedAnnotationOutcome.caught_errors() as error:
            error_type = type(error)
            await self.store(lambda owner: owner.fail(
                original, FailedAnnotationOutcome.for_error(error_type)))
            raise
        await self.store(lambda owner: owner.complete(original, response, label))
        return label

    async def run(self, policy, publish, manifest, values):
        labels = []
        for segment in values:
            for span in segment.public_spans():
                try:
                    label = await self.answer(policy, manifest, segment, span, KindQuestion)
                    labels.append(label)
                    for question in label.answer.follow_ups():
                        labels.append(await self.answer(policy, manifest, segment, span, question))
                except AnnotationBudgetExhausted:
                    break
                except (PreviouslyRequestedAnnotation, DisclosureWithheld):
                    # Withheld or unsettled requests have no inferred label.
                    continue
        if labels:
            await publish(update=SessionInfoUpdate(session_update="session_info_update",
                field_meta=encode_updates(ContextAnnotatedUpdate(manifest, tuple(labels)))))
