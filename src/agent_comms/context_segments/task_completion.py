"""Native task events are context contributions, not chat publications."""

from typing import ClassVar

from agent_comms.execution.turn_context import SuppliedContextSegment, TurnContext


class TaskCompletionSegment(SuppliedContextSegment):
    """The completed task's original record; output remains on its live surface."""


class TaskTurnContext(TurnContext):
    input_segment: ClassVar[type[SuppliedContextSegment]] = TaskCompletionSegment
