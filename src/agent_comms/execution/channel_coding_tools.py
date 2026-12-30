"""Normal Pi coding tools authorized by the selected channel turn's existing owner.

Pi owns actual read/bash/edit/write execution. This module owns the cooperative
pre-tool claim check, using the bus's existing claims and native input ledger.
Shell is not a filesystem sandbox; shell work must respect the injected claims.
"""

from __future__ import annotations

import asyncio
from abc import ABC, abstractmethod
from dataclasses import dataclass, field, replace
from pathlib import Path

from metaclass_registry.declared_family import DeclaredFamily

from agent_comms.cli_bridges.cli_protocol import CoreError
from agent_comms.cli_support.cli_failures import CLI_FAILURES
from agent_comms.comms import Comms
from agent_comms.coordination.coordinator import Coordination
from agent_comms.coordination.database import CoordinationStore
from agent_comms.coordination.tables.assignments import WakeAssignment
from agent_comms.execution.backend import TurnSession
from agent_comms.execution.native_pi import SessionLaunchSource
from agent_comms.execution.coding_child import CodingChild, CodingChildMode
from agent_comms.execution.native_runtime_input import NativeRuntimeInput
from agent_comms.execution.pi_payloads import PiToolResult, StorageDenialToolDetails
from agent_comms.execution.reservation_rules import ReservationRule, RuleCheck
from agent_comms.execution.selected.claim import (
    publish_selected_resource_claim,
    verify_selected_wake,
)
from agent_comms.execution.selected.tool_broker import consume_selected_slot, verify_sent_full_input
from agent_comms.execution.turn_goal_permission import TurnGoalPermission
from agent_comms.execution.turn_input_source import TurnInputSource
from agent_comms.messaging.envelope_claim_transitions import ClaimOwner, FileClaimPath, WakeClaim
from python_introspect.nominal.field_codec import FieldCodec, MalformedRecord
from agent_comms.nominal.field_codec import ClaimId, InputId
from python_introspect.nominal.lifecycle_capability import Executing
from agent_comms.planning.goal_waits import GoalWait
from agent_comms.planning.goals import GoalDeclaration
from agent_comms.projects.storage_projection import StorageProjectionReadings
from agent_comms.registry.thread_identity import OfferedTools
from agent_comms.registry.threads import Thread
from agent_comms.storage.storage_room import NoRoomNeeded, RoomReservation
from agent_comms.team.pi_rule_gate import PiRuleGate
from agent_comms.transport.native_tool_call import CodingCall, ToolNotExecuting
from agent_comms.transport.native_owner_request import AuthenticatedOwnerRequest
from agent_comms.transport.native_tool_transport import (
    GatedToolTransport,
    ToolListener,
    UnboundToolTransport,
)
from agent_comms.transport.native_tools import NativeToolDeclaration, UnobservedTools
from agent_comms.transport.tool_caller import ThreadCaller
from agent_comms.transport.tool_declaration import SelectedToolDenied, StorageDenied
from agent_comms.transport.tool_invocation import invoke_tool


@dataclass(frozen=True, kw_only=True)
class OrdinaryContextCheck(RuleCheck):
    source: TurnInputSource
    owner: Thread
    goal: GoalDeclaration
    wait: GoalWait
    comms: Comms


class OrdinaryGoalRule(ReservationRule):
    check_type = OrdinaryContextCheck
    explanation = "The input's captured goal permission no longer applies."

    def violated(self, check: OrdinaryContextCheck) -> bool:
        return not check.source.goal_permission.allows(check.goal)

    def explanation_for(self, check: OrdinaryContextCheck | None) -> str:
        """Name the authority the input carried and the one the goal has now."""
        if check is None:
            return self.explanation
        return self.sentence(check.source.goal_permission, check.goal)

    @classmethod
    def sentence(cls, permission: TurnGoalPermission, current: GoalDeclaration) -> str:
        return (f"{cls.explanation} This input was captured under {permission.describe()},"
                f" and the goal is now {current.authority.describe()}."
                " End the turn and report what you found; a new input re-captures authority.")

    @classmethod
    def require(cls, permission: TurnGoalPermission, current: GoalDeclaration) -> None:
        if not permission.allows(current):
            raise SelectedToolDenied(
                f"{cls.declared_name}: {cls.sentence(permission, current)}")


class OrdinaryDependencyRule(ReservationRule):
    check_type = OrdinaryContextCheck
    explanation = "The original dependency wait was removed or replaced."

    def violated(self, check: OrdinaryContextCheck) -> bool:
        return not check.source.dependency_current(check.wait)


class OrdinaryWaitRule(ReservationRule):
    check_type = OrdinaryContextCheck
    explanation = "The current dependency wait does not authorize this input."

    def violated(self, check: OrdinaryContextCheck) -> bool:
        return not check.source.allows_wait(
            check.wait, check.comms, check.owner.incarnation.require_recorded()
        )


class OrdinaryGoalInputRule(ReservationRule):
    check_type = OrdinaryContextCheck
    explanation = "An active goal does not authorize this routed input."

    def violated(self, check: OrdinaryContextCheck) -> bool:
        return not check.source.allows_goal_input(check.goal)


@dataclass(frozen=True, kw_only=True)
class CodingToolOwner(CodingChild, ABC):
    claims: dict[str, ClaimOwner] = field(default_factory=dict)
    check_lock: asyncio.Lock = field(default_factory=asyncio.Lock, repr=False, compare=False)
    storage_lock: asyncio.Lock = field(default_factory=asyncio.Lock, repr=False, compare=False)
    storage_readings: StorageProjectionReadings = field(
        default_factory=StorageProjectionReadings, repr=False, compare=False,
    )

    @property
    def owner_name(self) -> str:
        return self.thread.name

    @property
    @abstractmethod
    def goal_permission(self) -> TurnGoalPermission: ...

    async def execute_tool(self, name: str, arguments: dict[str, object]) -> dict[str, object]:
        """Use this bound caller in a worker-owned client, without another interpreter."""
        def invoke() -> dict[str, object]:
            with (Comms.client(self.comms.route) as comms,
                  comms.owners.waiting_for_tool.set((self.thread,))):
                return invoke_tool(comms, name, arguments, caller=ThreadCaller(self.owner_name))

        try:
            return await Coordination.run_worker(invoke)
        except CLI_FAILURES as error:
            raise SelectedToolDenied(CoreError.from_exception(error).error) from error

    async def reserve_room(self, call: CodingCall) -> RoomReservation:
        registry = self.comms.registry
        thread = self.thread
        async with self.storage_lock:
            effects = await asyncio.to_thread(
                self.storage_readings.check_call,
                registry.storage_rule,
                thread,
                self.comms,
                call,
            )
        work = tuple(dict.fromkeys(kind for effect in effects for kind in effect.work))
        if work:
            return await registry.storage_rule.wait_for_room(
                work, thread, self.comms.root)
        return NoRoomNeeded()

    async def allow(self, turn, round_number: int, call: CodingCall) -> RoomReservation:
        def check(store: Coordination) -> None:
            snapshot = self.comms.registry.snapshot()
            OrdinaryGoalRule.require(self.goal_permission, snapshot.require(self.owner_name).goal)
            self.verify(store, turn, snapshot)
            slot = call.slot(turn.command.input_id, round_number)
            consume_selected_slot(store, slot, call.call_id)
            resource = call.allowed_claim()
            if resource is not None:
                canonical = resource.normalized(self.thread.worktree.path)
                self.claims[canonical] = self.claim_resource(
                    store, turn, replace(resource, resource=Path(canonical)),
                    FieldCodec.decode(ClaimId, slot))

        reservation = await self.reserve_room(call)
        async with reservation.checking(), self.check_lock:
            await Coordination.run_async(CoordinationStore.path_in(self.comms.root), check)
        return reservation

    def tool_completed(self, call: CodingCall, result: PiToolResult) -> None:
        """The checked terminal shares its actual publication with this turn's grant."""
        call.published_goal(result, self.goal_permission)

    @abstractmethod
    def verify(self, store, turn, snapshot): ...

    @abstractmethod
    def claim_resource(self, store: Coordination, turn: TurnSession,
                       resource: FileClaimPath, slot: ClaimId) -> ClaimOwner: ...

    def for_original(self, assignment: WakeAssignment, operation_id: ClaimId) -> CodingToolOwner:
        raise SelectedToolDenied("An ordinary input has no selected original")


@dataclass(frozen=True, slots=True)
class SelectedCodingToolOwner(CodingToolOwner):
    store: Coordination
    resource_scope: WakeClaim
    session_dir: Path
    input_id: InputId
    goal_permission: TurnGoalPermission = field()

    def for_original(self, assignment: WakeAssignment, operation_id: ClaimId) -> CodingToolOwner:
        """Project the same native grant onto an actually included original."""
        with self.store.session.read():
            native = NativeRuntimeInput.one(self.store.session._connection, input_id=self.input_id)
            if native is None or assignment.assignment_id not in native.execution.source_assignment_ids(
                self.store.session._connection, self.input_id
            ):
                raise SelectedToolDenied("Tool original is absent from the reserved native batch")
        return replace(self, resource_scope=replace(
            self.resource_scope,
            source_seq=assignment.wire_seq,
            source_message_id=assignment.message_id,
            wake_assignment_id=assignment.assignment_id,
            wake_revision=assignment.revision,
            operation_id=operation_id,
        ))

    def verify(self, store, turn, snapshot):
        if self.input_id != turn.command.input_id:
            raise SelectedToolDenied("Native tool input changed")
        verify_sent_full_input(store, self.resource_scope, self.owner_name, self.input_id)
        verify_selected_wake(self.comms, store, self.resource_scope, self.owner_name)

    def claim_resource(self, store: Coordination, turn: TurnSession,
                       resource: FileClaimPath, slot: ClaimId) -> ClaimOwner:
        scope = replace(self.resource_scope, operation_id=slot)
        return publish_selected_resource_claim(self.comms, store, scope, self.owner_name, resource)


@dataclass(frozen=True)
class CodingSocketMode(CodingChildMode):
    owner: CodingToolOwner

    async def open_transport(self, turn, ownership) -> UnboundToolTransport:
        return await CodingToolSocket.open(
            turn, ownership, self.owner, PiRuleGate.of(self.owner.comms, self.owner.thread))


class CodingToolMode(CodingSocketMode):
    include_mcp = True

    def allowed_tools(self) -> tuple[str, ...]:
        return NativeToolDeclaration.names()


class CodingToolOperation(DeclaredFamily):
    @abstractmethod
    async def reply(self, socket: CodingToolSocket, call: CodingCall) -> dict[str, object]: ...


@dataclass(frozen=True)
class AuthorizeTool(CodingToolOperation, declared_name="authorize"):
    async def reply(self, socket: CodingToolSocket, call: CodingCall) -> dict[str, object]:
        return await socket.authorize_call(call)


@dataclass(frozen=True)
class ExecuteTool(CodingToolOperation, declared_name="execute"):
    async def reply(self, socket: CodingToolSocket, call: CodingCall) -> dict[str, object]:
        return await call.execute(lambda: call.owner_reply(socket.owner.execute_tool))


@dataclass(frozen=True)
class CodingToolRequest(AuthenticatedOwnerRequest):
    """The native coding socket's object-valued call, not a Codex rollout item."""

    call_id: str
    name: str
    arguments: object
    operation: CodingToolOperation = AuthorizeTool()

    def authenticate(self, expected_token: str, offered: OfferedTools) -> CodingCall:
        self.require_token(expected_token)
        return NativeToolDeclaration.decode(self.call_id, self.name, self.arguments, offered)


@dataclass(frozen=True)
class UnboundCodingTurn(SessionLaunchSource):
    offered: OfferedTools = field(default_factory=UnobservedTools)


class CodingToolSocket(GatedToolTransport[CodingCall]):
    """Multi-call native policy on the same peer-authenticated owner transport."""

    turn: TurnSession | UnboundCodingTurn

    def __init__(self, listener: ToolListener, owner: CodingToolOwner, gate: PiRuleGate,
                 *, pid: int) -> None:
        super().__init__(listener, gate, pid=pid)
        self.owner = owner
        self.completions = set()
        self.turn = UnboundCodingTurn()

    def decode_call(self, call_id: object, name: object, arguments: object) -> CodingCall:
        return NativeToolDeclaration.decode(call_id, name, arguments, self.turn.offered)

    def request(self, record: object) -> CodingToolRequest:
        try:
            request = FieldCodec.decode(CodingToolRequest, record)
        except MalformedRecord as error:
            raise SelectedToolDenied("Coding request is not authenticated") from error
        return request

    def decode_request(self, record: object) -> CodingCall:
        return self.request(record).authenticate(self.listener.token, self.turn.offered)

    async def allow(self, round_number: int, call: CodingCall) -> None:
        # The owner rechecks authority after its unlocked room wait. The
        # transport holds the returned reservation for this exact tool call.
        reservation = await self.owner.allow(self.turn, round_number, call)
        async with reservation.checking():
            call.progress.observation.require(Executing, ToolNotExecuting())
            call.progress.room = reservation

    def tool_finished(self, event, input_id):
        super().tool_finished(event, input_id)
        _, call = self.calls.require_current(
            FieldCodec.encode(event.tool_call_id), 'Missing completed tool'
        )
        if not event.is_error.value_or(False):
            self.owner.tool_completed(call, event.result)
            call.completed_under(self.rule_gate)
        task = asyncio.create_task(call.progress.finish_room())
        self.completions.add(task)

    async def _drain_calls(self):
        try:
            if self.completions:
                await asyncio.gather(*tuple(self.completions))
            for call in self.calls.values():
                await asyncio.to_thread(call.progress.room.abandon)
        finally:
            self.owner.storage_readings.close()

    async def handle_tool_request(self, record: object) -> dict[str, object]:
        try:
            request = self.request(record)
            call = self.calls.call_for(request.authenticate(self.listener.token, self.turn.offered))
            return await request.operation.reply(self, call)
        except StorageDenied as denial:
            return {"ok": False, "error": str(denial),
                    "details": StorageDenialToolDetails(str(denial)).to_wire()}


class ContextLanguageModelMode(CodingSocketMode):
    """A context language model acts through one bash tool, as it was trained to."""

    def allowed_tools(self) -> tuple[str, ...]:
        return ("bash",)
