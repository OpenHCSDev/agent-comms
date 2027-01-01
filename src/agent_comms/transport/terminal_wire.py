from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from dataclasses import dataclass

from python_introspect.nominal.field_codec import TaggedRecordMember, TaggedUnion

from agent_comms.execution.child_outcome import ChildOutcome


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

    async def following(self, frames: AsyncIterator[TerminalOutputFrame]) -> TerminalOutputFrame:
        """Read the next frame while this output keeps the stream open."""
        return await anext(frames)


@dataclass(frozen=True)
class TextTerminalOutput(TaggedRecordMember, TerminalOutputFrame):
    text: str


@dataclass(frozen=True)
class ExitedTerminalOutput(TaggedRecordMember, TerminalOutputFrame):
    outcome: ChildOutcome

    async def following(self, frames: AsyncIterator[TerminalOutputFrame]) -> TerminalOutputFrame:
        raise StopAsyncIteration
