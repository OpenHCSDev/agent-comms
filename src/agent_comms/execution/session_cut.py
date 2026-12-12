"""Saved native-session file cuts, decoupled from native-entry parsing."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path

from agent_comms.coordination.errors import TranscriptChanged
from agent_comms.execution.build_observation import FileIdentity
from agent_comms.execution.transcript_record_base import PublishedReplyRevision, RecordsCut
from agent_comms.messaging.transcript_read_mark import MarksTranscriptRead
from agent_comms.registry.thread_identity import RecordedThreadIncarnation
from agent_comms.storage.file_observation import FileRevision, MissingFile


class ReadsPublicationRevision(ABC):
    """Contract for reading the published-reply revision of a present session file."""

    @abstractmethod
    def present_publication_revision(
        self, root: Path, recipient: RecordedThreadIncarnation
    ) -> PublishedReplyRevision: ...


class SessionCut(RecordsCut):
    """The saved session's actual file state, including one not written yet."""

    def draft_current(self, current: RecordsCut) -> bool:
        # Native drafts belong to the ACP stream, not this saved-record reader.
        return self.holds(current, self.offset)

    @abstractmethod
    def mark_read(self, reads: MarksTranscriptRead, viewer: str, source: str, through: int) -> None: ...

    @abstractmethod
    def publication_revision(
        self, root: Path, reader: ReadsPublicationRevision, recipient: RecordedThreadIncarnation
    ) -> PublishedReplyRevision: ...


@dataclass(frozen=True)
class MissingSessionCut(SessionCut):
    offset = 0

    def contains(self, current: SessionCut, through: int) -> bool:
        return through == 0

    def mark_read(self, reads: MarksTranscriptRead, viewer: str, source: str, through: int) -> None:
        # No file means no written transcript, just as unread counts return zero.
        pass

    def publication_revision(
        self, root: Path, reader: ReadsPublicationRevision, recipient: RecordedThreadIncarnation
    ) -> PublishedReplyRevision:
        return PublishedReplyRevision(0, 0)


@dataclass(frozen=True)
class PresentSessionCut(SessionCut):
    revision: FileRevision
    # Just after the last newline-terminated record; a line still being
    # appended is not a record yet, so no cursor can point inside it.
    offset: int

    def contains(self, current: PresentSessionCut, through: int) -> bool:
        # A session is append-only within one inode; replacement changes the cut.
        return self.revision.holds_cut(current.revision, through)

    def file_identity(self) -> FileIdentity:
        return self.revision.identity

    def indexes(self, file: FileIdentity | MissingFile, offset: int) -> bool:
        # Appends keep the inode; a rewrite through os.replace moves every offset past 0.
        return offset == 0 or file == self.revision.identity

    def mark_read(self, reads: MarksTranscriptRead, viewer: str, source: str, through: int) -> None:
        if not 0 <= through <= self.offset:
            raise TranscriptChanged()
        reads.mark_transcript(viewer, source, self.revision.identity.inode,
                              through, self.revision.size)

    def publication_revision(
        self, root: Path, reader: ReadsPublicationRevision, recipient: RecordedThreadIncarnation
    ) -> PublishedReplyRevision:
        return reader.present_publication_revision(root, recipient)
