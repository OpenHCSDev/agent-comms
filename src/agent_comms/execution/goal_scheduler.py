from __future__ import annotations

import asyncio
import os
from collections.abc import Iterable
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path

from agent_comms.agent_event_updates import AcpEventConsumer
from agent_comms.comms import Comms
from agent_comms.coordination.work import CoordinationWork
from agent_comms.errors import GoalAttemptError, GoalRefused, RelationViolationError
from agent_comms.execution.async_retirement import join_retirement
from agent_comms.execution.process_identity import ProcessIdentity
from agent_comms.execution.input_drain import InputDrain, OwnerSession, WakeScheduleCheck
from agent_comms.execution.reservation_rules import ReservationViolationError
from agent_comms.execution.session_lifecycle import SessionLifecycle
from agent_comms.execution.turn_effects import TurnEffects
from agent_comms.messaging.routing import ScheduledTurn
from agent_comms.nominal.field_codec import AcpSessionId, GoalId
from agent_comms.planning.goal_actions import (
    EditGoalAction,
    GoalAction,
    GoalPrecondition,
    OwnerInvocable,
    RetryGoalAction,
    SetGoalAction,
)
from agent_comms.planning.goal_events import GoalChange
from agent_comms.planning.goal_presentation import GoalPublicationSnapshot, UnpublishedGoalSnapshot
from agent_comms.planning.goal_scope import OneGoal
from agent_comms.planning.goals import Goal, GoalDeclaration, GoalRevision
from agent_comms.registry.registry_document import RegistryDocument, RegistrySnapshot
from agent_comms.registry.threads import NativeThread
from agent_comms.storage.locked_store import GoalWakeFile

GOAL_CONTINUE_PROMPT = "Continue working toward the active goal."


class GoalRefresh:
    """An explicit refresh projects the live owners before comparing publication."""

    def needed(self, snapshot: GoalPublicationSnapshot) -> bool:
        return True


@dataclass(frozen=True)
class DeclaredGoalRefresh(GoalRefresh):
    goal: GoalDeclaration

    def needed(self, snapshot: GoalPublicationSnapshot) -> bool:
        return snapshot.goal_changed(self.goal)


@dataclass(eq=False, slots=True)
class GoalSessionPublication:
    """One session's last published goal and its publication lifetime."""

    snapshot: GoalPublicationSnapshot = field(default_factory=UnpublishedGoalSnapshot)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    def in_standby(self) -> bool:
        return self.snapshot.standby()


@dataclass(frozen=True)
class GoalPublicationRequest:
    name: str
    previous: GoalPublicationSnapshot
    result: asyncio.Future[GoalChange]


class GoalScheduler:
    def __init__(self, comms: Comms, effects: TurnEffects):
        self.comms = comms
        self.effects = effects
        self.pending_goal_origins: dict[str, GoalId] = {}
        self.publications: dict[AcpSessionId, GoalSessionPublication] = {}
        self.goal_reads: list[GoalPublicationRequest] = []

    def publication(self, session_id: AcpSessionId) -> GoalSessionPublication:
        return self.publications.setdefault(session_id, GoalSessionPublication())

    def bind(self, sessions: SessionLifecycle, inputs: InputDrain) -> None:
        self.sessions = sessions
        self.inputs = inputs

    async def _retain_current_goal_turns(self, session_id: AcpSessionId) -> None:
        """Keep only turns still owned by the currently active goal."""
        current = await CoordinationWork.run_worker(lambda: self.comms.registry.require(
            self.sessions.require(session_id)
        ).goal.active())
        WakeScheduleCheck._retain_goal_turns(
            self.inputs.state(session_id).pending_turns, current,
        )

    async def schedule_goal(self, session_id: AcpSessionId) -> None:
        """Finish recording the goal's start permission before binding its loop queue."""
        await self._retain_current_goal_turns(session_id)
        check = self.effects.turns.owner_schedule_check(session_id, self.inputs)
        try:
            check.require_valid()
        except ReservationViolationError:
            return
        scheduled = await CoordinationWork.run_worker(partial(self.prepare_goal, session_id))
        if scheduled is None:
            # The goal may have changed while its storage worker was preparing.
            await self._retain_current_goal_turns(session_id)
            return
        # A worker wait cannot reserve the process-local queue. Its original
        # rules recheck that resource before the authorized work is bound.
        try:
            check.require_valid()
        except ReservationViolationError:
            return
        self.inputs.state(session_id).pending_turns.append(scheduled)
        WakeScheduleCheck(session_id=session_id, inputs=self.inputs).schedule()

    def prepare_goal(self, session_id: AcpSessionId) -> ScheduledTurn | None:
        """Read/recover the original READY grant in its joined storage worker."""
        with self.comms.registry.store.current_snapshot() as cut:
            snapshot = cut.snapshot
            try:
                thread = snapshot.require_member(self.sessions.require(session_id), NativeThread)
                thread.require_local_process(ProcessIdentity.capture(os.getpid()))
                snapshot.status(thread.name).require_running()
                thread.turn_record.read().require_idle()
            except RelationViolationError:
                return
            try:
                scheduled = (turn for goal in thread.goal.active()
                             if (turn := self._prepare_declared_goal(goal, thread, snapshot)) is not None)
                return next(iter(scheduled), None)
            except GoalAttemptError:
                return

    def _prepare_declared_goal(self, goal: Goal, thread: NativeThread,
                               snapshot: RegistrySnapshot) -> ScheduledTurn | None:
        if not self.comms.goals.goal_wait(thread.name).allows_routed_input():
            return None
        if self.pending_goal_origins.get(thread.name) == goal.id:
            return None
        store = self.comms.goals.open_goal_store()
        generation = store.require_generation(goal.id)
        generation.lifecycle.require_ready()
        self.comms.goals.ready_goal_grant_locked(thread, snapshot.claim_generation(thread.name), generation)
        return ScheduledTurn(GOAL_CONTINUE_PROMPT, goal_id=OneGoal(goal.id))

    async def set_goal(self, session_id: AcpSessionId, text: str) -> Goal:
        """Commit a UI goal through its executing owner and private launch ledger."""
        if not isinstance(text, str) or not text.strip():
            raise ValueError("A goal requires text.")
        name = self.sessions.require(session_id)
        goal = await CoordinationWork.run_worker(lambda: self.comms.goals.update_goal(
            name,
            SetGoalAction(text=text, expect=GoalPrecondition(expected_owner=ProcessIdentity.capture(os.getpid()))),
            actor=OwnerInvocable,
        ))
        await self.schedule_goal(session_id)
        return goal

    async def edit_goal(
        self, session_id: AcpSessionId, goal_id: GoalId, expected_revision: int, text: str
    ) -> Goal:
        """Edit the current objective without replacing its identity or execution state."""
        name = self.sessions.require(session_id)
        thread = await CoordinationWork.run_worker(partial(self.comms.registry.require, name))
        goal = thread.goal.require_checkpoint(GoalRevision(goal_id, expected_revision))
        # update_goal owns the registry lock and atomically rechecks both this
        # snapshot and the executing owner. Do not acquire its lock twice.
        edited = await CoordinationWork.run_worker(lambda: self.comms.goals.update_goal(
            name,
            EditGoalAction(
                text=text,
                expect=GoalPrecondition(
                    goal_id=OneGoal(goal_id),
                    expected_checkpoint=goal.captured,
                    expected_owner=ProcessIdentity.capture(os.getpid()),
                ),
            ),
            actor=OwnerInvocable,
        ))
        await self.sessions.config.apply_stored_settings(session_id)
        return edited

    async def update_goal(
        self, session_id: AcpSessionId, action: type[GoalAction], goal_id: GoalId, expected_revision: int
    ) -> GoalDeclaration:
        """Apply an explicit UI pause, resume, or clear through the current owner."""
        action.require_owner_control()
        name = self.sessions.require(session_id)
        thread = await CoordinationWork.run_worker(partial(self.comms.registry.require, name))
        goal = thread.goal.require_checkpoint(GoalRevision(goal_id, expected_revision))
        try:
            updated = await CoordinationWork.run_worker(lambda: self.comms.goals.update_goal(
                name,
                action(
                    expect=GoalPrecondition(
                        goal_id=OneGoal(goal_id),
                        expected_checkpoint=goal.captured,
                        expected_owner=ProcessIdentity.capture(os.getpid()),
                    )
                ),
                actor=OwnerInvocable,
            ))
        finally:
            # Resume can discover that a paused attempt failed. Publish the
            # reconciled BLOCKED state even when the action returns an error.
            await self.sessions.config.apply_stored_settings(session_id)
        await action.after_update(self, session_id)
        return updated

    async def retry_goal(self, session_id: AcpSessionId, goal_id: GoalId, expected_revision: int) -> Goal:
        """Record an explicit UI retry in the executing owner's private ledger."""
        name = self.sessions.require(session_id)
        thread = await CoordinationWork.run_worker(partial(self.comms.registry.require, name))
        goal = thread.goal.require_checkpoint(GoalRevision(goal_id, expected_revision))
        if self.pending_goal_origins.get(name) == goal_id:
            raise GoalRefused("Wait for the goal origin turn to finish.")
        resumed = await CoordinationWork.run_worker(lambda: self.comms.goals.update_goal(
            name,
            RetryGoalAction(
                expect=GoalPrecondition(
                    goal_id=OneGoal(goal_id),
                    expected_checkpoint=goal.captured,
                    expected_owner=ProcessIdentity.capture(os.getpid()),
                )
            ),
            actor=OwnerInvocable,
        ))
        assert resumed is not None
        # READY records the accepted owner decision even during an unrelated
        # turn. The scheduler's existing busy fences defer launch until that
        # turn finishes; reserved/claimed attempts remain unretryable above.
        await self.schedule_goal(session_id)
        await self.sync_goal_execution(session_id)
        return resumed

    def in_standby(self, session_id: AcpSessionId) -> bool:
        return self.publication(session_id).in_standby()

    async def sync_goal_execution(
        self, session_id: AcpSessionId, request: GoalRefresh = GoalRefresh(),
    ) -> None:
        record = self.publication(session_id)
        async with record.lock:
            if not request.needed(record.snapshot):
                return
            thread_name = self.sessions.require(session_id)
            event = await self.read_goal_change(thread_name, record.snapshot)
            # Failed delivery leaves the published snapshot unchanged.
            record.snapshot = await event.publish(
                AcpEventConsumer(self.effects, session_id, self.effects._runtime).dispatch, record.snapshot
            )

    async def read_goal_change(
        self, name: str, previous: GoalPublicationSnapshot,
    ) -> GoalChange:
        """Join ready readers only after their owner admission and publication lock.

        Starting the drain on the event loop groups already-ready requests. A reader
        still waiting for its lock enters a later cut; no old cut crosses that lock.
        """
        result = asyncio.get_running_loop().create_future()
        self.goal_reads.append(GoalPublicationRequest(name, previous, result))
        if len(self.goal_reads) == 1:
            self.effects._runtime.background(self.read_goal_changes())
        return await join_retirement(result)

    async def read_goal_changes(self) -> None:
        requests, self.goal_reads = tuple(self.goal_reads), []
        try:
            events = await CoordinationWork.run_worker(partial(
                self.comms.goals.goal_changes,
                tuple((request.name, request.previous) for request in requests),
            ))
        except BaseException as error:
            for request in requests:
                request.result.set_exception(error)
        else:
            for request, event in zip(requests, events, strict=True):
                request.result.set_result(event)

    def observe_root(
        self, document: RegistryDocument, owners: Iterable[OwnerSession], paths: frozenset[Path],
    ) -> tuple[asyncio.Task[None], ...]:
        """Request independent publications without holding up the root's inbox wake.

        The original OwnerSession admits and joins publication before retirement;
        RuntimeServer reports its original failure. No inbox input is invented.
        """
        return tuple(self.effects._runtime.background(owner.observe_live(partial(
            self.publish_observed_goal, owner.identifier, document, paths,
        ))) for owner in owners)

    async def publish_observed_goal(
        self, session_id: AcpSessionId, document: RegistryDocument, paths: frozenset[Path],
    ) -> None:
        """Resolve captured source data only after its original owner admits observation."""
        thread_name = self.sessions.require(session_id)
        request = (GoalRefresh()
                   if not paths.isdisjoint(GoalWakeFile.execution_paths_in(self.comms.root))
                   else DeclaredGoalRefresh(document.entry(thread_name).thread.goal))
        await self.sync_goal_execution(session_id, request)
