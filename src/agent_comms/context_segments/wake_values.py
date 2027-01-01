"""Declared values carried in a selected wake's work context."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated

from python_introspect.nominal.field_codec import (
    NullMember,
    RecordMember,
    SubclassUnion,
    WireName,
)

from agent_comms.execution.turn_context import InstructionFile, ReplyRouteSegment
from agent_comms.planning.goal_execution import GoalExecution
from agent_comms.registry.thread_text import ThreadText


@dataclass(frozen=True, kw_only=True)
class SelectedResponseSegment(ReplyRouteSegment):
    """Recorded kind only: nothing produces it now, saved turns still name it."""

    sender: str
    example: InstructionFile


class WakeGoalValue(SubclassUnion):
    """A woken thread's goal, including the declared absence of one."""


class NoWakeGoalContext(NullMember, WakeGoalValue):
    pass


@dataclass(frozen=True)
class WakeGoalContext(RecordMember, WakeGoalValue):
    text: str
    execution: Annotated[GoalExecution, WireName("status")]
    progress: str


@dataclass(frozen=True)
class WakeWorkContext(RecordMember):
    name: str
    title: ThreadText
    tags: tuple[str, ...]
    original_assignment: ThreadText
    current_goal: WakeGoalValue
