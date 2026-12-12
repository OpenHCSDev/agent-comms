"""Bounded append reads using the storage layer's existing file-cut identity."""

from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path

from agent_comms.storage.file_observation import CapturedSource, FileRevision


class FileCutLost(OSError):
    """The source no longer contains the byte cut this reader consumed."""


class FileAppendCursor(ABC):
    """One reader's position; it never owns or changes the source's lifetime."""

    @abstractmethod
    def offset_in(self, current: FileRevision) -> int:
        """Resolve this position against the opened source, or report a lost cut."""

    def read(self, path: Path, limit: int) -> AppendedBytes:
        """Read only the unread bounded prefix, with metadata from that descriptor."""
        if limit <= 0:
            raise ValueError("An append read needs a positive byte limit")
        with path.open("rb", buffering=0) as source:
            revision = FileRevision.from_file(source)
            offset = self.offset_in(revision)
            size = min(limit, revision.size - offset)
            source.seek(offset)
            content = source.read(size)
            if len(content) != size or not revision.opened_by(source):
                raise FileCutLost(f"Append source changed during its read: {path}")
        return AppendedBytes(revision=revision, content=content, offset=offset)


class FileAppendStart(FileAppendCursor):
    """A new reader starts at the beginning of its independently retained history."""

    def offset_in(self, current: FileRevision) -> int:
        return 0


@dataclass(frozen=True, slots=True)
class AppendedBytes(CapturedSource, FileAppendCursor):
    """Bytes from one cut, also the position from which its next read continues."""

    revision: FileRevision
    content: bytes
    offset: int

    def __post_init__(self) -> None:
        if self.offset < 0 or self.stop > self.revision.size:
            raise ValueError("Append bytes must lie within their captured revision")

    @property
    def stop(self) -> int:
        return self.offset + len(self.content)

    def offset_in(self, current: FileRevision) -> int:
        if not current.contains_cut(self.revision, self.stop):
            raise FileCutLost("Append source was replaced, rewritten or truncated")
        return self.stop
