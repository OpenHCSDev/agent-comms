"""Authenticated Codex historical instruction provenance, decoupled from Codex wire models."""

from __future__ import annotations

from abc import abstractmethod
from dataclasses import dataclass
from pathlib import Path

from metaclass_registry.declared_family import DeclaredFamily
from python_introspect.nominal.text_digest import TextDigest

from agent_comms.execution.context_provenance import HistoricalInstructionProvenance
from agent_comms.execution.turn_context import DigestedSpan


class RolloutInstructionReader(
    DeclaredFamily,
    affix="RolloutInstructionReader",
    discovery_package="agent_comms.cli_bridges.codex_rollout",
):
    """Decodes an authenticated Codex rollout record into its historical instruction text."""

    @classmethod
    @abstractmethod
    def instruction_text(cls, raw: bytes, index: int) -> str: ...


@dataclass(frozen=True)
class CodexRolloutProvenance(DigestedSpan, HistoricalInstructionProvenance):
    """Authenticate historical role-record bytes; never current instructions."""

    path: str
    instruction: int

    def instruction_position(self) -> tuple[int, int]:
        return self.offset, self.instruction

    def public_description(self) -> str:
        return (f"Historical Codex instruction · {self.path} · record bytes "
                f"{self.offset}:{self.offset + self.length} · item {self.instruction} "
                "· not current instructions")

    def public_text(self, comms) -> str:
        if min(self.offset, self.length, self.instruction) < 0:
            raise ValueError("Historical Codex source coordinates must be nonnegative")
        with Path(self.path).open("rb") as source:
            source.seek(self.offset)
            raw = source.read(self.length)
        if len(raw) != self.length or TextDigest.hex_of(raw) != self.sha256:
            raise ValueError("Historical Codex source record changed or is unavailable")
        reader, = RolloutInstructionReader.members_with(RolloutInstructionReader)
        try:
            return reader.instruction_text(raw, self.instruction)
        except IndexError as error:
            raise ValueError("Historical instruction is outside its original record") from error
