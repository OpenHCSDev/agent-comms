"""Explicit native-task scheduling holds, separate from thread dependency waits."""

from dataclasses import dataclass
from typing import Annotated

from agent_comms.comms import Comms
from agent_comms.execution.input_key import BackgroundInputKey, InputKeyText
from agent_comms.nominal.field_codec import BackgroundRunId, GoalId
from agent_comms.planning.goal_waits import AwaitingTaskWaitReadiness, RecordedGoalWait
from agent_comms.registry.threads import NativeThread
from agent_comms.transport.background_runs import BackgroundRunStore
from agent_comms.transport.request import tool_field
from agent_comms.transport.tool_caller import ThreadCaller
from agent_comms.transport.tool_request import GoalsArea, ThreadToolRequest
from agent_comms.transport.tools.goals import GoalProgress


@dataclass(frozen=True, kw_only=True)
class CommsWaitForTaskTool(GoalsArea, ThreadToolRequest[GoalProgress, Comms]):
    label = "Hold goal for native task"
    description = (
        "Hold only autonomous goal continuations on one of your retained native background "
        "tasks when no independent work remains. The goal stays active; ordinary messages "
        "and the original native completion still arrive. Completion handling returns "
        "control once, without authorizing replay of an UNKNOWN input. Use the original "
        "run_id; do not invent a thread dependency or start another observer. Native sessions only."
    )
    goal_id: Annotated[GoalId, *tool_field("Your existing active goal identity")]
    run_id: Annotated[
        BackgroundRunId, *tool_field("The retained run_id returned by the original task launch")
    ]

    def apply(self, comms: Comms, caller: ThreadCaller) -> GoalProgress:
        caller.require_goal_owner()
        snapshot = comms.registry.snapshot()
        owner = snapshot.require_member(caller.name, NativeThread)
        owner.goal.require().require_id(self.goal_id).require_active()
        task = InputKeyText.from_text(BackgroundInputKey.prefix + str(self.run_id))
        if not isinstance(task, BackgroundInputKey):
            raise ValueError("Expected a retained background-task identity")
        after_seq = comms.bus.bus.revision()
        runs = BackgroundRunStore.of(comms)
        with comms.registry.store.editing() as edit:
            (current,) = edit.original.snapshot.threads_for(owner.incarnation.require_recorded())
            goal = current.goal.require().require_id(self.goal_id).require_active()
            run = runs.run(task.run_id).require_present()
            if run.thread != current.incarnation or run.run_id != task.run_id:
                raise ValueError("Select only this thread incarnation's original retained task")
            run.require_native_goal_wait()
            original = comms.goals.dispositions.lookup(task)
            if original.stored_items():
                raise ValueError(
                    f"Task {run.run_id} already has original input {task}; "
                    "inspect its saved result without replaying it."
                )
            comms.goals.waits.record(
                RecordedGoalWait.capture(
                    goal,
                    current,
                    after_seq,
                    readiness=AwaitingTaskWaitReadiness(task),
                )
            )
        snapshot = comms.registry.snapshot()
        owner = snapshot.require_member(caller.name, NativeThread)
        owner.goal.require().require_id(self.goal_id).require_active()
        return GoalProgress.from_snapshot(
            comms.goals.snapshot_for(
                owner,
                snapshot,
                comms.goals.waits.resolve,
            )
        )
