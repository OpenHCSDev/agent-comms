"""Antigravity transcript files, read whether stored or still being written."""
from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import suppress
from pathlib import Path
from typing import BinaryIO, ClassVar, Self

from agent_comms.cli_bridges.antigravity_cloud import CloudAntigravityJournal
from agent_comms.cli_bridges.antigravity_protocol import (
    ANTIGRAVITY_RECORD,
    AntigravityRecord,
    AntigravitySession,
)
from agent_comms.cli_bridges.history import (
    AntigravityHistory,
    HarnessAddress,
    JsonLinesFile,
    OfflineHistory,
    OnlineHistory,
    PositionedJsonLines,
)
from agent_comms.cli_bridges.runtime_updates import RuntimeUpdate, SessionFacts
from agent_comms.cli_bridges.transcript_identity import TranscriptIdentity
from agent_comms.nominal.field_codec import StoredSessionId
from agent_comms.registry.thread_text import NamedSession


class AntigravityJsonLines(PositionedJsonLines[AntigravityRecord]):
    """How an Antigravity `transcript.jsonl` file decodes, offline or live."""

    def read_complete_records(
        self, path: Path, start: int, *, recent_if_negative: bool = False,
    ) -> tuple[int, list[AntigravityRecord]]:
        if not path.is_file():
            return start, []
        records: list[AntigravityRecord] = []
        with path.open("rb") as stream:
            end = stream.seek(0, 2)
            offset_start = self.history_start(stream, end) if (recent_if_negative and start < 0) else start
            if end <= offset_start:
                return offset_start, records
            for offset, raw in self.complete_lines(stream, offset_start, end):
                with suppress(ValueError, KeyError):
                    records.append(self.decode_line(raw, offset))
            return stream.tell(), records

    records = ANTIGRAVITY_RECORD
    state = AntigravitySession

    def record_updates(
        self, record: AntigravityRecord, state: AntigravitySession, offset: int, raw: bytes
    ) -> Iterator[RuntimeUpdate]:
        del offset, raw
        for update in record.updates(state):
            yield from update.during(state.phase)

    def latest_checkpoint(self, stream: BinaryIO, boundary: int) -> tuple[int, str] | None:
        """Return ``(step_index, created_at)`` for the newest ``CHECKPOINT`` record, if any."""
        for offset, raw in self.reverse_lines(stream, boundary):
            for checkpoint in self.decode_line(raw, offset).compacted_at():
                return checkpoint
        return None

    def latest_usage_tokens(self, stream: BinaryIO, boundary: int) -> int:
        """Return ``input_tokens + cache_read_tokens`` from the newest token-reporting step."""
        for offset, raw in self.reverse_lines(stream, boundary):
            tokens = self.decode_line(raw, offset).context_tokens()
            if tokens > 0:
                return tokens
        return 0


class AntigravityTranscriptIdentity(TranscriptIdentity):
    """Decode an Antigravity transcript path into its conversation identity."""

    @staticmethod
    def conversation_id_of(source: Path) -> str:
        """The conversation directory owns the ID (`.../<conversation_id>/.system_generated/logs/transcript.jsonl`)."""
        parts = source.parts
        if ".system_generated" in parts:
            idx = parts.index(".system_generated")
            if idx > 0:
                return parts[idx - 1]
        return source.stem


class AntigravityTranscript(
    AntigravityTranscriptIdentity,
    AntigravityJsonLines,
    JsonLinesFile[AntigravityRecord],
    AntigravityHistory,
    OfflineHistory,
):
    """Antigravity writes one JSONL transcript per conversation at
    `~/.gemini/<product>/brain/<conversation_id>/.system_generated/logs/transcript.jsonl`."""

    suffixes = frozenset({".jsonl"})
    COMPACT_FILENAME: ClassVar[str] = "transcript.jsonl"
    FULL_FILENAME: ClassVar[str] = "transcript_full.jsonl"

    @classmethod
    def full_source(cls, source: Path) -> Path:
        """Prefer Antigravity's untruncated sibling `transcript_full.jsonl` over compact
        `transcript.jsonl`, which replaces long wake outputs with `<truncated N bytes>`."""
        if source.name == cls.COMPACT_FILENAME:
            sibling = source.with_name(cls.FULL_FILENAME)
            if sibling.is_file():
                return sibling
        return source

    def facts(self, stream: BinaryIO, boundary: int) -> Iterator[RuntimeUpdate]:
        del stream, boundary
        conversation_id = self.conversation_id_of(self.source)
        if not self.session.holds(StoredSessionId(conversation_id)):
            raise ValueError("The transcript belongs to a different Antigravity conversation.")
        yield SessionFacts(source_id=conversation_id)


class RecentAntigravityWindow(AntigravityJsonLines):
    """Bounded recent tail for a live Antigravity session, starting at a complete line."""

    RECENT_BYTES: ClassVar[int] = 4 * 1024 * 1024

    def history_start(self, stream: BinaryIO, boundary: int) -> int:
        compaction = super().history_start(stream, boundary)
        start = max(compaction, boundary - self.RECENT_BYTES)
        if start > compaction:
            stream.seek(start - 1)
            stream.readline()
            start = stream.tell()
        return start


class RunningAntigravity(AntigravityTranscript, OnlineHistory):
    """A live Antigravity conversation found under `~/.gemini/` (CLI, desktop, IDE, or cloud)."""

    TRANSCRIPT_GLOBS: ClassVar[tuple[str, ...]] = (
        ".gemini/antigravity-cli/brain/{thread}/.system_generated/logs/transcript.jsonl",
        ".gemini/antigravity/brain/{thread}/.system_generated/logs/transcript.jsonl",
        ".gemini/antigravity-ide/brain/{thread}/.system_generated/logs/transcript.jsonl",
        ".gemini/jetski/brain/*/*/*/{thread}/.system_generated/logs/transcript.jsonl",
    )

    def __init__(self, thread: str, *, home: Path | None = None) -> None:
        base = home or Path.home()
        matches = tuple(
            path
            for pattern in self.TRANSCRIPT_GLOBS
            for path in base.glob(pattern.format(thread=thread))
            if path.is_file()
        )
        if not matches:
            raise ValueError(f"No Antigravity transcript for {thread}")
        newest = self.full_source(max(matches, key=lambda path: path.stat().st_mtime))
        super().__init__(newest, NamedSession(thread))

    @classmethod
    def connected(cls, thread: str, address: HarnessAddress, directory: Path) -> Self:
        del address, directory
        return cls(thread)

    @classmethod
    def active(cls, *, home: Path | None = None) -> Self:
        """Locate the active Antigravity session transcript from explicit env vars or the newest
        conversation transcript under `~/.gemini/`."""
        if explicit := os.environ.get("ANTIGRAVITY_TRANSCRIPT", "").strip():
            path = Path(explicit)
            if not path.is_file():
                raise ValueError(f"ANTIGRAVITY_TRANSCRIPT does not exist: {path}")
            resolved = cls.full_source(path)
            instance = object.__new__(cls)
            AntigravityTranscript.__init__(
                instance, resolved, NamedSession(cls.conversation_id_of(resolved))
            )
            return instance
        if conversation_id := os.environ.get("ANTIGRAVITY_CONVERSATION_ID", "").strip():
            return cls(conversation_id, home=home)
        base = home or Path.home()
        candidates = tuple(
            path
            for pattern in cls.TRANSCRIPT_GLOBS
            for path in base.glob(pattern.format(thread="*"))
            if path.is_file()
        )
        if not candidates:
            cloud = CloudAntigravityJournal.active(home=home)
            if cloud is None:
                raise ValueError("No Antigravity transcript found under ~/.gemini/")
            resolved = cloud.ensure_exists()
            instance = object.__new__(cls)
            AntigravityTranscript.__init__(
                instance, resolved, NamedSession(cloud.session_id)
            )
            return instance
        newest = cls.full_source(max(candidates, key=lambda path: path.stat().st_mtime))
        instance = object.__new__(cls)
        AntigravityTranscript.__init__(
            instance, newest, NamedSession(cls.conversation_id_of(newest))
        )
        return instance
