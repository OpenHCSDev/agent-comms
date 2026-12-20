"""Deliver completed run records through native input ownership, never through chat.

The run is the completion event. Its stable input key is reserved exactly once in the
existing disposition store; only an independently recorded model-context receipt settles
it as consumed. A restart cannot turn an UNKNOWN reservation into another send.
"""

from __future__ import annotations

import time
from contextlib import ExitStack
from dataclasses import dataclass, replace
from functools import partial
from pathlib import Path

from agent_comms.comms import Comms
from agent_comms.context_segments.task_completion import TaskTurnContext
from agent_comms.coordination.work import CoordinationWork
from agent_comms.errors import RelationViolationError
from agent_comms.execution.channel_input_batch import InputBatch, SingleInputBatch
from agent_comms.execution.input_attempt import ReservedInput
from agent_comms.execution.input_drain import InputDrain, WakeScheduleCheck
from agent_comms.execution.input_key import BackgroundInputKey
from agent_comms.execution.input_origin import BackgroundTaskInputOrigin
from agent_comms.execution.owned_turn import OwnedTurn
from agent_comms.execution.owned_turn_runner import OwnedTurnRunner
from agent_comms.execution.transcript_routes import NoDisplayText
from agent_comms.execution.turn_input_source import NoInputDependency, NoTurnAcceptance
from agent_comms.messaging.routing import ScheduledTurn, ScheduledWorkRunner
from agent_comms.nominal.field_codec import AcpSessionId
from agent_comms.planning.goals import Goal
from agent_comms.registry.thread_identity import ThreadIncarnation
from agent_comms.storage.native_changes import SourceChanges
from agent_comms.transport.background_runs import BackgroundRun, BackgroundRunRecord, BackgroundRunStore


class BackgroundCompletionDependency(NoInputDependency):
    """The completed original task authorizes this event independently of a goal loop."""

    def authorizes(self, wait, owner_input: bool) -> bool:
        return True

    def allows(self, wait, comms, origins, owner) -> bool:
        return True


@dataclass(frozen=True, slots=True, kw_only=True)
class ScheduledTaskCompletion(ScheduledTurn):
    run_id: str

    @property
    def separate_turn(self) -> bool:
        return True

    async def run(
        self, runner: ScheduledWorkRunner, session_id: AcpSessionId,
        pending: tuple[ScheduledTurn, ...],
    ) -> None:
        if pending != (self,):
            raise RelationViolationError("A native task completion cannot borrow another input batch")
        await runner.run_background_task(session_id, self.run_id)

    @classmethod
    def of(cls, run: BackgroundRun) -> ScheduledTaskCompletion:
        return cls(prompt=run.completion_prompt(), run_id=run.run_id)


class BackgroundTaskTurn(OwnedTurn):
    context_type = TaskTurnContext

    def __init__(
        self, runner: OwnedTurnRunner, session_id: AcpSessionId, thread_name: str,
        run: BackgroundRun,
    ) -> None:
        self.completed_run = run
        self.completion_key = BackgroundInputKey(run.run_id)
        super().__init__(
            runner, session_id, thread_name, run.completion_prompt(),
            acceptance=NoTurnAcceptance(), dependency=BackgroundCompletionDependency(),
        )

    @property
    def run_store(self) -> BackgroundRunStore:
        return BackgroundRunStore.of(self.runner.comms)

    def authorize(self):
        authorized = super().authorize()
        if not authorized:
            return
        self.original_display = NoDisplayText()
        current = self.run_store.run(self.completed_run.run_id).require_present()
        if current.thread != self.thread.incarnation or not current.same_execution(self.completed_run):
            raise RelationViolationError("Task completion changed its original execution or owner")
        if not current.completion_entries():
            return
        row = self.runner.inputs.dispositions.lookup(self.completion_key)
        if row.stored_items() and not row.matches_owner(self.thread.incarnation):
            raise RelationViolationError("Native task original belongs to another owner incarnation")
        if row.model_contexts():
            self.consume_completion()
            return
        if row.stored_items():
            raise RelationViolationError(
                f"Task {current.run_id} already has original input {self.completion_key} "
                "without a model-context receipt; inspect it, never replay it."
            )
        return True

    def _prepare_goal_permit(self, goal: Goal, permits: ExitStack) -> bool:
        """A task event is neither a fresh goal attempt nor a human goal override."""
        return True

    def capture_inputs(self) -> InputBatch:
        original = ReservedInput(
            self.completion_key, None, self.thread.name,
            self.turn_lease.claimed_generation, self.thread.name, self.task,
            origin=BackgroundTaskInputOrigin(self.thread.incarnation),
        )
        with ExitStack() as ownership:
            document = self.runner.inputs.dispositions.reserve_originals(
                original, ownership=ownership,
            )
            # Join original-input retirement before releasing the turn lease, including
            # cancellation between this worker's publication and its awaiting caller.
            self.input_cleanup.push_async_callback(
                CoordinationWork.run_worker, ownership.pop_all().close,
            )
        self.original_keys = (self.completion_key,)
        return SingleInputBatch(document.originals(self.original_keys))

    def consume_completion(self) -> None:
        """Finish handling without calling an uncertain original consumed."""
        original = self.runner.inputs.dispositions.lookup(self.completion_key)
        if original.stored_items() and not original.matches_owner(self.completed_run.thread):
            raise RelationViolationError("Native completion original belongs to another owner incarnation")
        current = self.run_store.run(self.completed_run.run_id).require_present()
        if not current.same_execution(self.completed_run):
            raise RelationViolationError("Native completion belongs to a different run")
        if original.model_contexts():
            state = current.state.completion_consumed(time.time())
        else:
            state = current.state.completion_handling_finished()
        self.run_store.settle(current.run_id, state)

    async def run(self) -> None:
        try:
            await super().run()
        finally:
            try:
                await CoordinationWork.run_worker(self.consume_completion)
            finally:
                await CoordinationWork.run_worker(partial(
                    self.runner.comms.goals.finish_task_wait,
                    self.completed_run.thread.require_recorded(), self.completion_key,
                ))


class BackgroundTaskInputs:
    """One root's pending completion index, invalidated by the kernel's exact path cut."""

    def __init__(self, comms: Comms):
        self.comms = comms
        self.pending: dict[ThreadIncarnation, dict[Path, BackgroundRun]] = {}
        self.owners: dict[Path, ThreadIncarnation] = {}
        self.cut = SourceChanges(frozenset(), frozenset(), complete=False)

    @property
    def directory(self) -> Path:
        return BackgroundRunRecord.watch_directory(self.comms.root)

    def changed_records(self, changes: SourceChanges) -> tuple[BackgroundRunRecord, ...]:
        if not changes.complete or self.directory in changes.events:
            return BackgroundRunRecord.all_in(self.comms.root)
        return tuple(
            BackgroundRunRecord(path)
            for path in changes.events
            if path.parent == self.directory and path.match(BackgroundRunRecord.pattern().name)
        )

    def read_changes(self, changes: SourceChanges) -> tuple[tuple[Path, tuple[BackgroundRun, ...]], ...]:
        return tuple(
            (record.path, tuple(
                completed for run in record.read_shared().present()
                for completed in run.completion_entries()
            ))
            for record in self.changed_records(changes)
        )

    async def observe(self, changes: SourceChanges) -> frozenset[ThreadIncarnation]:
        if not self.cut.complete:
            changes = replace(changes, complete=False)
        if changes.complete and self.directory not in changes.declared:
            return frozenset()
        records = await CoordinationWork.run_worker(partial(self.read_changes, changes))
        touched: set[ThreadIncarnation] = set()
        if not changes.complete or self.directory in changes.events:
            touched.update(self.pending)
            self.pending.clear()
            self.owners.clear()
        for path, runs in records:
            if path in self.owners:
                owner = self.owners.pop(path)
                touched.add(owner)
                del self.pending[owner][path]
                if not self.pending[owner]:
                    del self.pending[owner]
            for run in runs:
                self.pending.setdefault(run.thread, {})[path] = run
                self.owners[path] = run.thread
                touched.add(run.thread)
        self.cut = replace(changes, complete=True)
        return frozenset(touched)

    def schedule_for(self, inputs: InputDrain, session_id: AcpSessionId, owner: ThreadIncarnation) -> None:
        candidates = self.pending.pop(owner, {})
        state = inputs.state(session_id)
        for path, run in sorted(candidates.items(), key=lambda item: (item[1].started_at, item[1].run_id)):
            del self.owners[path]
            scheduled = ScheduledTaskCompletion.of(run)
            if scheduled not in state.pending_turns:
                state.pending_turns.append(scheduled)
        if candidates:
            WakeScheduleCheck.schedule_for(session_id, inputs)
