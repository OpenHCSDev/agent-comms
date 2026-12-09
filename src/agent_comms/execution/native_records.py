from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import ClassVar, Never

from agent_comms.errors import RelationViolationError
from agent_comms.execution.native_entries import (
    NativeEntry,
    NoEntryId,
    RecordedEntry,
)
from agent_comms.execution.transcript_record_base import TranscriptRecord
from agent_comms.execution.transcript_routes import TranscriptProjection
from agent_comms.execution.turn_item import FreshNativeId
from agent_comms.nominal.field_codec import MalformedRecord


@dataclass(frozen=True)
class NativeRecord(TranscriptRecord):
    """An incomplete native transcript slice still being appended; carries no decoded entry."""

    start: int
    end: int
    complete: ClassVar[bool] = False
    entry: ClassVar[RecordedEntry | None] = None

    @classmethod
    def read(cls, start: int, end: int, raw: bytes) -> NativeRecord:
        # Only a record still being appended lacks its newline; a complete
        # record that does not decode is corrupt history and raises.
        if raw.endswith(b"\n"):
            return CompleteNativeRecord(start, end, NativeEntry.read(raw))
        return cls(start, end)

    def project(self, projection):
        """A decoded record owns whether it can produce presentation events."""
        return ()

    @property
    def size(self) -> int:
        return self.end - self.start

    @property
    def annotation_id(self) -> FreshNativeId | NoEntryId:
        return NoEntryId()

    @property
    def events(self):
        return ()

    @property
    def input_reported(self) -> bool:
        return False

    def require_entry(self) -> RecordedEntry:
        raise MalformedRecord("Native publication has incomplete evidence")

    def is_final_publication(self) -> bool:
        entry = self.require_entry()
        if entry.final_reply:
            entry.require_entry_id()
            return True
        return False


@dataclass(frozen=True)
class CompleteNativeRecord(NativeRecord):
    """A newline-terminated, decoded native transcript record."""

    entry: RecordedEntry
    complete: ClassVar[bool] = True

    def project(self, projection):
        return projection(self)

    @property
    def annotation_id(self) -> FreshNativeId | NoEntryId:
        return self.entry.annotation_id

    @property
    def events(self):
        return self.entry.events(TranscriptProjection(position=self.start))

    @property
    def input_reported(self) -> bool:
        return any(message.input_id.is_reported() for message in self.entry.messages)

    def require_entry(self) -> RecordedEntry:
        return self.entry


class NoNativeInput(NativeRecord):
    """A parent chain that reached its root without an input record."""

    def __init__(self) -> None:
        super().__init__(0, 0)

    def require_entry(self) -> Never:
        raise RelationViolationError("Native publication has no tracked input ancestry")


class StoredRecord(CompleteNativeRecord):
    @property
    def size(self):
        return sum(event.text_size for event in self.events)
