"""Sink contract consumed by runtime updates during portable conversation import."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterable

from agent_comms.execution.imported_messages import ImportLimits
from agent_comms.registry.thread_text import ThreadText
from agent_comms.transcript.transcript_events import TranscriptEvent


class ImportSink(ABC):
    """Receives transcript events, summaries, and session facts during history import."""

    limits: ImportLimits
    latest_request: str
    notices: set[str]

    @abstractmethod
    def add(self, events: Iterable[TranscriptEvent]) -> None: ...

    @abstractmethod
    def summarize(self, text: str) -> None: ...

    @abstractmethod
    def describe(self, *, source_id: str, project: str, title: ThreadText) -> None: ...
