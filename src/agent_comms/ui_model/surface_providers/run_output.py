"""A message borrows one Core-owned execution's retained terminal output."""

from dataclasses import dataclass
from pathlib import Path

from live_surfaces.terminal.ansi import TerminalState
from rich.style import Style

from agent_comms.messaging.surface_provider import CommsSurfaceProvider
from python_introspect.nominal.field_codec import TaggedRecordMember
from agent_comms.transport.background_runs import BackgroundRun


@dataclass(frozen=True)
class RunOutputProvider(TaggedRecordMember, CommsSurfaceProvider):
    run: BackgroundRun

    def open(self, context: Path, *, width: int, padding_style: Style) -> TerminalState:
        """Only observation frames supply bytes; opening never reads a local log."""
        surface = TerminalState(self.recorded_response, width=width)
        surface.style = padding_style
        return surface

    @staticmethod
    async def recorded_response(text: str) -> None:
        """A recorded output stream has no input endpoint for terminal query replies."""
