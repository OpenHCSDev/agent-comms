"""The shared receiver contract for acknowledged context instructions."""

from functools import cached_property
from typing import Generic, TypeVar

from metaclass_registry.declared_family import DeclaredFamily

from agent_comms.execution.context_provenance import Provenance


Instruction = TypeVar("Instruction", bound=DeclaredFamily)


class RetainedInstructions(Generic[Instruction]):
    """Acknowledged instructions in one retained harness context."""

    @cached_property
    def received_instructions(self) -> dict[type[Instruction], tuple[Provenance, ...]]:
        return {}

    def remember_instruction(
        self, kind: type[Instruction], provenance: tuple[Provenance, ...],
    ) -> None:
        self.received_instructions[kind] = provenance

    def forget_context(self) -> None:
        """Only a confirmed context replacement drops its acknowledged instructions."""
        self.received_instructions.clear()
