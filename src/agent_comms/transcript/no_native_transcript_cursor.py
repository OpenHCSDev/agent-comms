from __future__ import annotations

from dataclasses import dataclass, field, replace

from agent_comms.execution.agent_backend import RuntimeLocation
from agent_comms.execution.build_observation import FileIdentity
from agent_comms.execution.transcript_sources import (
    FileTranscriptCursor,
    NoOpReadTranscriptCursor,
    NoWireFrontier,
    TranscriptCursor,
    WireFrontier,
)
from agent_comms.storage.file_observation import MissingFile


@dataclass(frozen=True, slots=True)
class NoNativeTranscriptCursor(NoOpReadTranscriptCursor, FileTranscriptCursor):
    """A thread owns no native read mark, even while showing an inherited source."""

    source: RuntimeLocation = field(kw_only=True)
    offset: int = 0
    wire: WireFrontier = field(default_factory=NoWireFrontier)
    file: FileIdentity | MissingFile = field(kw_only=True)

    @property
    def session_file(self) -> str | None:
        return self.source.read_key

    def with_frontier(self, frontier: WireFrontier) -> TranscriptCursor:
        return replace(self, wire=frontier)
