"""Instruction receipts travel with the input whose exact echo confirms them."""

from dataclasses import dataclass

from agent_comms.cli_bridges.harness_delivery_states import SentInputMonitor
from agent_comms.cli_bridges.runtime_updates import CompletedItem, RuntimeUpdate
from agent_comms.execution.context_receipts import RetainedInstructions
from agent_comms.execution.turn_context import ContextSegment, SegmentManifest


@dataclass(frozen=True)
class ContextInputMonitor(SentInputMonitor):
    """The original delivery attempt also records its supplied instruction sources."""

    instructions: tuple[SegmentManifest, ...]

    def remember_received(self, bridge: RetainedInstructions[ContextSegment]) -> None:
        for instruction in self.instructions:
            instruction.remember_received(bridge)


@dataclass(frozen=True)
class ContextReplacedItem(CompletedItem):
    """A completed harness compaction invalidates receipts, not an attempted one."""

    async def observed(self, bridge: RetainedInstructions[ContextSegment]) -> RuntimeUpdate:
        bridge.forget_context()
        return self
