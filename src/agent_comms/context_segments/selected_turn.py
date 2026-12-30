"""Selected turn instruction segments discovered cold by ContextSegment."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Self

from agent_comms.execution.turn_context import InstructionFile, InstructionSegment, Provenance


@dataclass(frozen=True, kw_only=True)
class SelectedTriageSegment(InstructionSegment):
    thread_name: str
    output: InstructionFile
    output_values: Mapping[str, str]

    @classmethod
    def for_triage(
        cls,
        thread_name: str,
        provenance: Sequence[Provenance],
        output_values: Mapping[str, str],
    ) -> Self:
        output = InstructionFile.read("selected-triage-output.md")
        return cls.capture(
            (*provenance, output.source),
            thread_name=thread_name,
            output=output,
            output_values=dict(output_values),
        )

    def values(self) -> dict[str, object]:
        return {
            "name": self.thread_name,
            "output": self.output.render(dict(self.output_values)),
        }


@dataclass(frozen=True, kw_only=True)
class BroadcastReplySegment(InstructionSegment):
    pass


@dataclass(frozen=True, kw_only=True)
class SelectedWorkSegment(InstructionSegment):
    thread_name: str
    action_instructions: tuple[InstructionFile, ...]

    @classmethod
    def for_work(
        cls,
        thread_name: str,
        action_instructions: Sequence[InstructionFile],
        provenance: Sequence[Provenance],
    ) -> Self:
        originals = tuple(action_instructions)
        return cls.capture(
            (*provenance, *(item.source for item in originals)),
            thread_name=thread_name,
            action_instructions=originals,
        )

    def values(self) -> dict[str, object]:
        return {
            "name": self.thread_name,
            "action": " ".join(item.content for item in self.action_instructions),
        }
