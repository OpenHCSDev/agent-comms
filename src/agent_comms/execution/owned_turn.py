"""One owner turn: check permission, run the native stream and record its result."""

from __future__ import annotations

from agent_comms.execution.agent_backend import InputStartListener
from agent_comms.execution.channel_input_batch import InputBatch
from agent_comms.execution.following_inputs import OwnerFollowingInputs
from agent_comms.execution.input_attempt import ReservedInput
from agent_comms.execution.owned_turn_runner import OwnedTurnRunner
from agent_comms.execution.context_provenance import TurnProvenance
from agent_comms.execution.send_outcome import SendBoundary
from agent_comms.execution.turn_context import (
    AutomaticTitleSegment,
    RecordedContextTurn,
    ReplyRouteSegment,
    TurnContext,
)

import asyncio
from collections.abc import (
    Awaitable,
    Callable,
)
from contextlib import AsyncExitStack, ExitStack, aclosing
from dataclasses import (
    dataclass,
    field,
    replace,
)
from functools import partial
from typing import ClassVar, NoReturn

from agent_comms.execution import agent_events as events
from agent_comms.comms import Comms
from agent_comms.coordination.work import CoordinationWork
from agent_comms.coordination.errors import CoordinationError, Refused
from agent_comms.errors import GoalAttemptError
from agent_comms.execution.native_arguments import NativeArguments
from agent_comms.execution.channel_coding_tools import CodingToolMode
from agent_comms.execution.controller import NO_CONTROLLER
from agent_comms.execution.cursor_publication import CursorDelivery
from agent_comms.execution.goal_turn_permit import GoalTurnPermit, NoLaunchPermit
from agent_comms.execution.image_input import ImageInput
from agent_comms.execution.input_key import InputKey
from agent_comms.execution.input_origin import WireInputOrigin
from agent_comms.execution.native_failures import NativeRequestFailure
from agent_comms.execution.native_input_owner import RegistryOwner
from agent_comms.execution.owned_send import OwnedSend
from agent_comms.execution.pi_events import DialogUiRequest, ExtensionUiChoice
from agent_comms.execution.pi_wire import PiUsage
from agent_comms.execution.transcript_routes import DisplayText, NoDisplayText
from agent_comms.execution.turn_failure import BackendFailed, CoordinationRefused, TurnFailure
from agent_comms.execution.turn_goal_permission import OwnerGoalPermission, TurnGoalPermission
from agent_comms.execution.turn_inbox import InputContent, TurnInbox
from agent_comms.execution.turn_input_source import (
    NoInputDependency,
    OwnerOriginalInput,
    ResumedOriginalInput,
    ScheduledOriginalInput,
    TurnAcceptance,
)
from agent_comms.execution.turn_item import UsageChargeId
from agent_comms.execution.turn_lease import TurnLeaseFence
from agent_comms.execution.turn_phase import PromptAcceptancePhase
from agent_comms.execution.turn_progress import ProgressGoalAccount, ProgressTurn, TurnProgress
from agent_comms.execution.turn_terminal import EndedWithoutResult, TurnTerminal
from agent_comms.messaging.messages import Message
from agent_comms.messaging.routing import (
    MessageRoute,
    NoMessageRoute,
    NoTurnRouting,
    Routing,
    ScheduledTurn,
    TurnRouting,
)
from python_introspect.nominal.field_codec import FieldCodec
from agent_comms.nominal.field_codec import AcpSessionId, GoalId, TurnId
from agent_comms.planning.goals import Goal
from agent_comms.registry.threads import NativeThread, Thread
from agent_comms.registry.roster_visibility import DEFAULT_ROSTER
from agent_comms.transport.native_tool_mode import NativeToolMode
from agent_comms.transport.tools.goals import CommsSetGoalTool

from agent_comms.planning.goal_attempts import LaunchPermit


@dataclass(frozen=True, kw_only=True)
class DirectTurnDelivery:
    """Turn-scoped delivery bindings needed by direct streaming backends."""

    worktree: str
    inbox: TurnInbox
    send_boundary: SendBoundary
    input_start: InputStartListener


@dataclass(kw_only=True)
class TurnGoalAccount(ProgressGoalAccount):
    comms: Comms
    owner: Thread
    turn: TurnId
    lease: TurnLeaseFence
    permit: GoalTurnPermit
    pending_origins: dict[str, GoalId]
    claims: ExitStack
    originated: dict[GoalId, GoalTurnPermit] = field(default_factory=dict, init=False)
    unattributed_usage: list[tuple[UsageChargeId, PiUsage]] = field(default_factory=list, init=False)

    @staticmethod
    def reserve(
        *, owner: NativeThread, goal: Goal, comms: Comms, autonomous: bool,
    ) -> GoalTurnPermit:
        try:
            store = comms.goals.open_goal_store()
            with comms.registry.store.current_snapshot() as cut:
                claim_scope = cut.snapshot.claim_generation(owner.name)
                generation = store.require_generation(goal.id)
                if autonomous and not comms.goals.waits.resolve(owner.goal).allows_goal_continuation(
                    generation.number
                ):
                    return NoLaunchPermit()
                return generation.lifecycle.turn_permit(
                    store, comms.goals, owner, claim_scope, generation
                )
        except GoalAttemptError as error:
            if autonomous:
                return NoLaunchPermit()
            raise Refused.invalid_params(
                {
                    "reason": "goal_attempt_unavailable",
                    "details": "The goal has no launchable attempt. Inspect its state and use "
                    "Retry for a failed attempt; no prompt was sent to Pi.",
                }
            ) from error

    @property
    def thread_name(self) -> str:
        snapshot = self.comms.registry.snapshot()
        return snapshot.canonical_name(self.owner.name)

    def provider_usage(self, event: events.ProviderUsage) -> None:
        for goal in self.comms.registry.require(self.thread_name).goal:
            permit = self.originated.get(goal.id, self.permit)
            if permit.charge_for(goal.id, self.comms.goals, event.response_id, event.usage):
                return
        self.unattributed_usage.append((event.response_id, event.usage))

    def tool_ended(self, event: events.ToolEnd) -> None:
        if event.name != CommsSetGoalTool.declared_name or event.ok is not True:
            return
        with self.comms.registry.store.current_snapshot() as cut:
            owner = cut.snapshot.require_member(self.owner.name, NativeThread)
            claimed = tuple(permit for goal in owner.goal
                           if (permit := self._reserve_origin(owner, goal)) is not None)
        for permit in claimed:
            self._record_origin_usage(permit)

    def _reserve_origin(self, owner: NativeThread, goal: Goal) -> LaunchPermit | None:
        if goal.id in self.originated or any(
            claim.reservation.goal_id == goal.id for claim in self.permit.claims
        ):
            return None
        store = self.comms.goals.open_goal_store()
        generation = store.require_generation(goal.id)
        generation.lifecycle.require_ready()
        grant = self.comms.goals.ready_goal_grant_locked(
            owner, self.lease.claimed_generation, generation,
        )
        permit = store.claim_launch(
            store.reserve(goal.id, generation.number, ready_grant=grant)
        )
        self.claims.callback(permit.retire_unverified, store)
        self.originated[goal.id] = permit
        return permit

    def _record_origin_usage(self, permit: LaunchPermit) -> None:
        store = self.comms.goals.open_goal_store()
        for response_id, usage in self.unattributed_usage:
            permit.record_provider_usage(store, response_id, usage)
        self.unattributed_usage.clear()
        self.pending_origins[self.thread_name] = permit.reservation.goal_id

    def settle_launched(self, permit: LaunchPermit, terminal: TurnTerminal) -> None:
        store = self.comms.goals.open_goal_store()
        captured = self.owner.goal.require().require_id(permit.reservation.goal_id)
        current = captured.continued_by(self.comms.registry.require(self.thread_name).goal)
        terminal.settle_launched(self, permit, store, captured, current)

    def finish(self, terminal: TurnTerminal) -> None:
        """Settle all original grants once from the actual producer terminal event."""
        terminal.settle_current(self)
        self.permit.settle(self, terminal)
        for goal_id, permit in self.originated.items():
            current = self.comms.registry.require(self.thread_name).goal.matching(goal_id)
            store = self.comms.goals.open_goal_store()
            terminal.settle_origin(self, permit, store, goal_id, current)
            if self.pending_origins.get(self.thread_name) == goal_id:
                self.pending_origins.pop(self.thread_name, None)


@dataclass(frozen=True, kw_only=True)
class TurnDelivery(DirectTurnDelivery):
    """Core's bindings for one turn, handed to the backend that runs it.

    ``inbox`` carries :class:`InputRequest` and :class:`SendNow` records that
    arrive while the turn runs. Core checks input permission at these boundaries: the
    backend asks ``send_boundary`` before writing each input or interrupt;
    ``input_start`` reports that the
    runtime began an input; ``request_progress`` and ``ui_request`` observe
    provider progress and answer runtime dialogs.
    """

    environment: dict[str, str]
    finish_event: asyncio.Event
    cursor_delivery: CursorDelivery
    request_progress: Callable[..., None]
    ui_request: Callable[[DialogUiRequest], Awaitable[ExtensionUiChoice]]
    tool_mode: NativeToolMode


class OwnedTurn(ProgressTurn):
    """One authorized owner turn; stable source facts and native callbacks live here."""

    context_type: ClassVar[type[TurnContext]] = TurnContext
    goals: TurnGoalAccount
    registry_owner: RegistryOwner
    prepared: InputBatch

    @property
    def thread(self):
        return self.registry_owner.thread

    @property
    def turn_lease(self) -> TurnLeaseFence:
        """Cleanup retains the acquired original; current publication still checks the registry."""
        return self.goals.lease

    @property
    def backend(self):
        return self.runner.backend_for(self.session_id, self.thread)

    @property
    def reply_targets(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys((
            *self.resumed_routing.reply_targets,
            *(
                origin.exact_reply_target
                for origin in self.origins
                if origin.task.automatic_reply_items()
            ),
        )))

    async def attach_native_session(self, session_file):
        """Publish through the owner returned by this original begin operation."""
        self.registry_owner = await CoordinationWork.run_worker(partial(
            self.runner.comms.registry.attach_native_session,
            self.registry_owner, str(session_file),
        ))

    def __init__(
        self,
        runner: OwnedTurnRunner,
        session_id: AcpSessionId,
        thread_name: str,
        task: str,
        *,
        origins: tuple[Message, ...] = (),
        images: tuple[ImageInput, ...] = (),
        original_keys: tuple[InputKey, ...] = (),
        initial_display_text: str | None = None,
        autonomous_goal: bool = False,
        original_owner_input: bool = False,
        resumed_routing: Routing = NoTurnRouting(),
        acceptance: TurnAcceptance,
        dependency: NoInputDependency = NoInputDependency(),
    ) -> None:
        self.runner = runner
        self.session_id = FieldCodec.decode(AcpSessionId, session_id)
        self.thread_name = thread_name
        self.task = task
        self.origins = origins
        self.images = images
        self.original_keys = original_keys
        self.initial_display_text = initial_display_text
        self.autonomous_goal = autonomous_goal
        self.original_owner_input = original_owner_input
        self.resumed_routing = resumed_routing
        self.acceptance = acceptance
        self.dependency = dependency
        self.terminal: TurnTerminal = EndedWithoutResult()

    def authorize(self):
        self.original_display = (
            NoDisplayText() if self.autonomous_goal else DisplayText(self.initial_display_text or self.task)
        )
        self.registry_owner = RegistryOwner.capture_local(
            self.runner.comms.registry.snapshot(), self.thread_name
        )
        self.thread_name = self.thread.name
        wait = self.runner.comms.goals.goal_wait(self.thread_name)
        if not self.dependency.authorizes(
            wait, self.original_owner_input or bool(self.origins) or self.resumed_routing.outgoing,
        ):
            return
        self.goal_permit: GoalTurnPermit = NoLaunchPermit()
        return True

    def begin(self, resources: AsyncExitStack, permits: ExitStack) -> bool:
        """Prepare the turn under its lease, then reserve the inputs it prepared."""
        if not self.prepare(resources, permits):
            return False
        self.reserve_input(self.prepared)
        return True

    def prepare(self, resources: AsyncExitStack, permits: ExitStack) -> bool:
        """Take the lease and goal account and build the prompt; reservation follows."""
        self.turn_id = TurnId.mint()
        requests = tuple(dict.fromkeys((
            *self.resumed_routing.requests,
            *(origin.reference for origin in self.origins),
        )))
        self.routing = TurnRouting(
            requests,
            MessageRoute(self.thread_name, self.reply_targets) if self.reply_targets else NoMessageRoute(),
        )
        self.checkpoint = self.runner.comms.transcripts.transcript_checkpoint(self.thread_name)
        self.input_cleanup = AsyncExitStack()
        resources.push_async_callback(self.input_cleanup.aclose)
        self.lease_cleanup = AsyncExitStack()
        resources.push_async_callback(self.lease_cleanup.aclose)
        self.registry_owner = self.runner.acquire_turn(
            self.lease_cleanup, self.session_id, self.thread_name,
            self.turn_id, self.task[:80], self.routing,
        )
        active_goal = self.thread.goal.active()
        prepared_goal = any(self._prepare_goal_permit(goal, permits) for goal in active_goal)
        if self.autonomous_goal and not prepared_goal:
            return False
        origin_claims = ExitStack()
        permits.callback(origin_claims.close)
        self.goals = TurnGoalAccount(
            comms=self.runner.comms, owner=self.thread, turn=self.turn_id,
            lease=self.registry_owner.turn_lease, permit=self.goal_permit,
            pending_origins=self.runner.goals.pending_goal_origins, claims=origin_claims,
        )
        permits.callback(self.finish_goals)
        self.input_cleanup.push_async_callback(CoordinationWork.run_worker, self.settle_unbound)
        self.bus_origins = tuple(origin for origin in self.origins if origin.seq > 0)
        if self.bus_origins:
            with self.runner.comms.registry.store.current_snapshot() as cut:
                privacy, snapshot = cut.privacy, cut.snapshot
                originals = tuple(
                    ReservedInput(
                        key=origin.bus_key(self.thread),
                        sequence=origin.seq,
                        owner=self.thread_name,
                        claim_generation=snapshot.claim_generation(self.thread_name),
                        target=origin.target,
                        source_text=ScheduledTurn.incoming(
                            origin, aliases=snapshot.aliases
                        ).prompt,
                        origin=WireInputOrigin(
                            privacy.namespace,
                            origin.reference,
                        ),
                    )
                    for origin in self.bus_origins
                )
                self.original_keys = tuple(dict.fromkeys((*self.original_keys, *(row.key for row in originals))))
                self.runner.inputs.dispositions.record_originals(*originals)
        batch = self.capture_inputs()
        self.prepare_prompt(batch)
        self.prepared = batch
        return True

    def capture_inputs(self) -> InputBatch:
        document = self.runner.inputs.dispositions.read(self.original_keys)
        return InputBatch.capture(
            self.origins, self.original_keys, self.task, self.thread, document,
        )

    def _prepare_goal_permit(self, goal: Goal, permits: ExitStack) -> bool:
        if self.original_owner_input or self.origins or self.resumed_routing.outgoing:
            return True
        self.goal_permit = TurnGoalAccount.reserve(
            owner=self.thread, goal=goal, comms=self.runner.comms, autonomous=self.autonomous_goal,
        )
        return self.goal_permit.prepare_launch(permits, self.runner.comms.goals.open_goal_store())

    def prepare_prompt(self, batch: InputBatch):
        registry = self.runner.comms.registry.snapshot()
        self.registry_owner.require_source_snapshot(registry)
        # The registry cut supplies current peers. This turn's captured owner still supplies
        # its project/model/settings: edits made during a running turn belong to the next one.
        owner = self.thread
        self.env_extra = self.runner.inputs.state(self.session_id).owned().configuration.native_environment(
            owner, registry
        )

        self.relations = self.runner.comms.relationships.context_relations_at(registry, owner)
        self.context = self.context_type.for_owner(
            owner,
            RecordedContextTurn(self.turn_id, self.turn_lease.identity),
            self.task,
            tuple(registry.visible_threads(DEFAULT_ROSTER)),
            self.relations,
            self.runner.comms.goals,
            self.routing.requests,
            batch.originals,
        )
        self.context = self.goal_permit.add_context(self.context, owner, self.runner.comms.goals)
        if owner.auto_title_pending:
            self.context = self.context.prepend(AutomaticTitleSegment.capture(
                (TurnProvenance(owner.incarnation, self.turn_id),)))
        response_targets = batch.native_reply_targets or self.reply_targets
        if response_targets:
            self.context = self.context.prepend(ReplyRouteSegment.capture(
                (TurnProvenance(owner.incarnation, self.turn_id),), targets=response_targets))

    def reserve_input(self, batch: InputBatch):
        """Acquire the original durable input before opening loop capabilities."""
        goal = self.runner.comms.registry.require(self.thread_name).goal
        if self.original_owner_input:
            permission = OwnerGoalPermission(goal.authority)
        else:
            permission = goal.following_permission()
        if self.original_owner_input:
            source_type = OwnerOriginalInput
        elif self.resumed_routing.outgoing:
            source_type = ResumedOriginalInput
        elif not self.origins:
            source_type = ScheduledOriginalInput
        else:
            source_type = self.dependency.original_type()
        original = source_type(
            acceptance=self.acceptance,
            goal_permission=TurnGoalPermission(permission),
            prompt=self.context.render().text,
            original_display=self.original_display,
            origins=self.origins,
            dependency=self.dependency,
            batch=batch,
        )
        with ExitStack() as reservation:
            self.original = original.reserve(
                self.runner.inputs.dispositions,
                self.thread,
                self.turn_id,
                self.turn_lease.claimed_generation,
                ownership=reservation,
            )
            self.original_keys = self.original.keys
            # The store enlists rollback before publication. The original keys
            # now have rollback registered on the outer stack before the worker returns.
            reservation.pop_all()

    def open_stream(self, resources: AsyncExitStack, permits: ExitStack):
        self.following = OwnerFollowingInputs(
            self.runner.inputs, self.session_id, self.thread,
            self.runner.inputs.bind_native_turn(self.session_id, self.thread),
        )
        self.finish_event = asyncio.Event()
        # Autonomous, channel and goal turns bind no client, so an unbound default has none.
        self.controller = self.acceptance.controller(
            self.runner.inputs.state(self.session_id), self.runner.runtime,
        ).attached(NO_CONTROLLER)
        self.runner.inputs.state(self.session_id).capture_first_source(self.original)
        self.input_cleanup.pop_all()
        self.input_cleanup.push_async_callback(
            self.runner.inputs.finish_turn_inputs, self.following
        )
        self.progress = TurnProgress(
            comms=self.runner.comms,
            sessions=self.runner.sessions,
            inputs=self.runner.inputs,
            effects=self.runner.effects,
            runtime=self.runner.runtime,
            session_id=self.session_id,
            turn=self,
            finish_event=self.finish_event,
            goals=self.goals,
            sync_goals=self.runner.goals.sync_goal_execution,
        )
        resources.push_async_callback(self.close_changed_project)

    def finish_goals(self) -> None:
        self.goals.finish(self.runner.inputs.state(self.session_id).owned().stop.interrupting(self.terminal))

    async def close_changed_project(self) -> None:
        name = await self.runner.sessions.sync_identity(self.session_id)
        current = await CoordinationWork.run_worker(partial(self.runner.comms.registry.require, name))
        if current.worktree != self.thread.worktree:
            if persistent := self.runner.persistent_backends.get(self.session_id):
                await persistent.close_idle()

    async def prepare_native(self):
        await self.progress.consumer.dispatch(await CoordinationWork.run_worker(partial(
            self.runner.current_turn_update, self.session_id,
        )))
        await self.runner.inputs.emit_input_delivery_changed(self.session_id)
        # Selected and scheduled wakes run beside the session observer; serialize
        # inbox state transitions through drain_inbox so concurrent drains cannot
        # clobber unweighed entry news.
        await self.runner.inputs.drain_inbox(self.session_id)

        self.context = await CoordinationWork.run_worker(partial(
            self.runner.comms.context_with_awareness, self.context, self.thread, self.relations,
        ))

    async def stream(self):
        await self.runner.transition_turn(self.session_id, self.turn_lease, PromptAcceptancePhase())
        context = await self.backend.context_for_input(self.thread, self.context)
        rendered = context.render(images=self.images)
        sender = OwnedSend(
            comms=self.runner.comms,
            inputs=self.runner.inputs,
            goal_store=await CoordinationWork.run_worker(self.runner.comms.goals.open_goal_store),
            session_id=self.session_id,
            thread=self.thread,
            turn=self.turn_id,
            claim_generation=self.turn_lease.claimed_generation,
            goal_permit=self.goal_permit,
            original_source=replace(self.original, prompt=rendered.text),
        )

        delivery = TurnDelivery(
            tool_mode=self.thread.model.native(NativeArguments(())).provider_type.native_tool_mode(
                CodingToolMode(sender), sender),
            worktree=str(self.thread.project_path),
            environment=self.env_extra,
            inbox=self.following.inbox,
            finish_event=self.finish_event,
            send_boundary=sender,
            input_start=sender,
            cursor_delivery=self.runner.inputs.effects.cursors.delivery(self.session_id),
            request_progress=self.progress.record_request_progress,
            ui_request=lambda request: self.runner.extension_ui_permission(
                self.session_id, self.turn_id, self.controller, request
            ),
        )
        content = InputContent(
            text=rendered.text, images=tuple(self.images), contributions=rendered.contributions,
        )
        try:
            async with aclosing(self.backend.run_turn(self.thread, content, delivery)) as stream:
                async for event in stream:
                    await self.progress.consume(event)
        finally:
            await sender.release_resources()

    async def acquire(self, resources: AsyncExitStack, permit_cleanup: AsyncExitStack) -> bool:
        """Join source acquisition before exposing this turn's loop capabilities."""
        self.owner_task = asyncio.current_task()
        assert self.owner_task is not None
        permits = ExitStack()
        permit_cleanup.push_async_callback(CoordinationWork.run_worker, permits.close)
        if not await CoordinationWork.run_worker(self.authorize):
            return False
        await self.runner.sessions.sync_identity(self.session_id)
        if not await CoordinationWork.run_worker(partial(self.begin, resources, permits)):
            return False
        self.open_stream(resources, permits)
        # Early failures close claims before inbox/lease retirement. Once all
        # stream capabilities exist, goal settlement belongs above those resources.
        resources.push_async_callback(permit_cleanup.pop_all().aclose)
        resources.push_async_callback(self.backend.abort, self.owner_task)
        return True

    async def run(self) -> None:
        with ExitStack() as retirement:
            async with AsyncExitStack() as resources, AsyncExitStack() as permit_cleanup:
                try:
                    if not await self.acquire(resources, permit_cleanup):
                        return
                    await self.run_native(retirement)
                except asyncio.CancelledError:
                    stop = self.runner.inputs.state(self.session_id).owned().stop.terminal
                    retirement.enter_context(stop.retirement_holder().selected())
                    raise

    def settle_unbound(self):
        """Read the result of the input owner's exact retirement transaction."""
        document = self.runner.inputs.dispositions.settle_unbound(self.original_keys)
        return document.shared_state(self.original_keys)

    async def fail(self, failure: Exception, cause: Exception, kind: type[TurnFailure]) -> NoReturn:
        """Settle and report once, retaining the exception that actually failed the turn."""
        await CoordinationWork.run_worker(self.settle_unbound)
        outcome = await self.progress.report_failure(failure, kind)
        outcome.raise_fault(cause)

    async def run_native(self, retirement: ExitStack) -> None:
        try:
            await self.prepare_native()
            await self.stream()
        except asyncio.CancelledError:
            stop = self.runner.inputs.state(self.session_id).owned().stop.terminal
            retirement.enter_context(stop.retirement_holder().selected())
            await self.runner.transition_turn(self.session_id, self.turn_lease, stop.cancellation_phase())
            await self.backend.abort(self.owner_task)
            await CoordinationWork.run_worker(self.progress.transcript_sink.on_abort)
            state = await CoordinationWork.run_worker(self.settle_unbound)
            await self.progress.consumer.dispatch(events.PromptCancelled(state))
            raise
        except NativeRequestFailure as error:
            await self.fail(error, error, BackendFailed)
        except Refused as error:
            # A refusal protects the turn's own work; it says nothing about the backend.
            # Renaming it BackendFailed failed the turn and blocked the goal, so a capacity
            # or validation refusal demanded an explicit retry forever after. CoordinationRefused
            # is the declared member for this, and it resumes rather than blocks.
            await self.fail(error, error, CoordinationRefused)
        except CoordinationError as error:
            await self.fail(error, error, CoordinationRefused)
        # The completed outcome owns notification delivery and request failure;
        # it is outside stream-fault reporting, so no failure is published twice.
        await self.progress.publish_result()
