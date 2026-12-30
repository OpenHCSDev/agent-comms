"""Explicit native-task scheduling holds, separate from thread dependency waits."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated

from agent_comms.nominal.field_codec import BackgroundRunId, GoalId
from agent_comms.transport.request import ToolRequest, tool_field
from agent_comms.transport.tools.goals import GoalProgress


@dataclass(frozen=True, kw_only=True)
class CommsWaitForTaskTool(ToolRequest[GoalProgress]):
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
