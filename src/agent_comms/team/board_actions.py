"""Nominal actions offered by one observed Team-board rule."""

from __future__ import annotations

from abc import abstractmethod
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Self

from metaclass_registry.declared_family import DeclaredFamily
from python_introspect.nominal.field_codec import FrozenRecordMember, TaggedRecordMember

from agent_comms.registry.thread_identity import ThreadIncarnation
from agent_comms.transport.tool_result import ToolResult


class BoardActionOffer(
    FrozenRecordMember,
    TaggedRecordMember,
    DeclaredFamily,
    affix="Offer",
    discovery_package="agent_comms.team.order",
):
    """One action retains its declaration and bound source identity across the UI boundary."""

    @property
    @abstractmethod
    def label(self) -> str: ...

    @property
    @abstractmethod
    def words(self) -> tuple[str, ...]: ...

    def text(self) -> str:
        return " ".join(self.words)

    recipient: ThreadIncarnation | None

    def bind(self, recipient: ThreadIncarnation) -> Self:
        """Bind this recipient-neutral action to the board incarnation executing it."""
        return self if self.recipient == recipient else replace(self, recipient=recipient)

    @abstractmethod
    def execute(self, root: Path, actor: str) -> BoardActionApplied:
        """Apply this already-bound declaration as its board recipient."""


@dataclass(frozen=True)
class BoardActionApplied(ToolResult):
    lines: tuple[str, ...]
