from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import ClassVar

from agent_comms.execution.child_outcome import ChildOutcome
from agent_comms.nominal.field_codec import TaggedRecordMember, TaggedUnion


@dataclass(frozen=True)
class TerminalGeometry:
    width: int
    height: int

    def __post_init__(self) -> None:
        if not (0 < self.width <= 65535 and 0 < self.height <= 65535):
            raise ValueError("Terminal dimensions must fit positive POSIX window dimensions")


class TerminalInputTarget(ABC):
    @abstractmethod
    async def write(self, text: str) -> None: ...

    @abstractmethod
    def resize(self, geometry: TerminalGeometry) -> None: ...


class TerminalInputFrame(TaggedUnion, affix="TerminalInput"):
    @abstractmethod
    async def apply(self, terminal: TerminalInputTarget) -> None: ...


@dataclass(frozen=True)
class WriteTerminalInput(TaggedRecordMember, TerminalInputFrame):
    text: str

    async def apply(self, terminal: TerminalInputTarget) -> None:
        await terminal.write(self.text)


@dataclass(frozen=True)
class ResizeTerminalInput(TaggedRecordMember, TerminalInputFrame):
    geometry: TerminalGeometry

    async def apply(self, terminal: TerminalInputTarget) -> None:
        terminal.resize(self.geometry)


class TerminalOutputFrame(TaggedUnion, affix="TerminalOutput"):
    """Terminal output and the original child outcome, never credential records."""

    finished: ClassVar[bool] = False


@dataclass(frozen=True)
class TextTerminalOutput(TaggedRecordMember, TerminalOutputFrame):
    text: str


@dataclass(frozen=True)
class ExitedTerminalOutput(TaggedRecordMember, TerminalOutputFrame):
    finished = True
    outcome: ChildOutcome
