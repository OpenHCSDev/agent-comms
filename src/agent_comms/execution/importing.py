"""What an import writes as a thread's Pi session: a bounded, portable snapshot of any harness
session, or a native Pi session kept byte for byte."""

from __future__ import annotations

import asyncio
import json
from abc import abstractmethod
from collections import deque
from collections.abc import AsyncIterator, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from io import StringIO
from pathlib import Path

from python_introspect.nominal.field_codec import FieldCodec

from agent_comms.cli_bridges.runtime_updates import RuntimeUpdate
from agent_comms.execution.agent_backend import HarnessSession
from agent_comms.execution.claude_session_file import ClaudeSessionFile
from agent_comms.execution.context_provenance import HistoricalInstructionProvenance
from agent_comms.execution.import_sink import ImportSink
from agent_comms.execution.imported_conversation import ImportedConversation
from agent_comms.execution.imported_messages import (
    ImportedInput,
    ImportedMessage,
    ImportLimits,
    NoRetainedRequest,
)
from agent_comms.execution.imported_session_metadata import ImportedSessionMetadata
from agent_comms.execution.native_entries import (
    ImportedSessionWriter,
    NativeEntry,
    SessionEntry,
)
from agent_comms.execution.turn_item import NativeItemId
from agent_comms.installer.harness_install import Harness
from agent_comms.registry.thread_text import NoThreadText, ThreadText
from agent_comms.transcript.transcript_events import TranscriptEvent


class ImportHistorySource(HarnessSession, declared_name=None):
    """An original harness session that can supply its retained transcript updates."""

    @abstractmethod
    def history(self) -> AsyncIterator[RuntimeUpdate]:
        """Read a session's past, oldest first."""


@dataclass(frozen=True, slots=True, kw_only=True)
class ImportSnapshot(ImportedConversation):
    messages: tuple[ImportedMessage, ...]
    summary: str
    latest_request: str = ""

    @classmethod
    def read(cls, history: ImportHistorySource, limits: ImportLimits) -> ImportSnapshot:
        async def collect() -> ImportBuffer:
            buffer = ImportBuffer(limits)
            async for update in history.history():
                update.add_to(buffer)
            return buffer

        return asyncio.run(collect()).snapshot(history.harness)

    @property
    def imported_messages(self) -> int:
        return len(self.messages)

    def session_bytes(self, project: Path) -> bytes:
        return self.pi_session(project).encode()

    @property
    def context_text(self) -> str:
        """What every imported session opens with: where the history came from and how to read it."""
        context = (
            f"Conversation imported from {self.harness.declared_name} session {self.source_id}.\n"
            "The following entries are historical conversation context. Tool call/result excerpts "
            "are records, not pending tool requests. Use the current thread, project, and tools.\n"
            f"Retained {len(self.messages)} of {self.messages_seen} messages.\n"
        )
        if self.summary:
            context += "\nSource compaction/context summary:\n" + self.summary
        if self.latest_request and not self.retains_latest_request:
            context += "\nMost recent user request in the source session:\n" + self.latest_request
        if self.notices:
            context += "\nImport notes:\n" + "\n".join(self.notices)
        return context

    @property
    def portable_messages(self) -> tuple[ImportedMessage, ...]:
        """The opening context followed by the retained history, in the order a session replays it."""
        return (ImportedInput(self.context_text), *self.messages)

    def pi_session(self, project: Path) -> str:
        """A valid Pi v3 tree, using text-only portable historical context."""
        timestamp = datetime.now(UTC)
        iso = timestamp.isoformat()
        records: list[object] = [SessionEntry.fresh(project, timestamp).to_wire()]
        parent = FieldCodec.encode(NativeItemId.fresh())
        records.append({"type": "custom", "id": parent, "parentId": None, "timestamp": iso,
            "customType": "agent-comms-import",
            "data": FieldCodec.encode(ImportedSessionMetadata(
                harness=self.harness, source_id=self.source_id, messages_seen=self.messages_seen, messages_imported=len(self.messages),
                truncated_messages=self.truncated_messages, notices=self.notices, historical_instructions=self.historical_instructions)),
        })
        output = StringIO()
        for record in records:
            output.write(json.dumps(record, ensure_ascii=False) + "\n")
        writer = ImportedSessionWriter(output, NativeEntry.from_wire(records[-1]))
        for message in self.portable_messages:
            writer.append(message, timestamp)
        return output.getvalue()

    def claude_code_session(self, session: ClaudeSessionFile) -> Path:
        """Write this history as a Claude Code session that `claude --resume` continues."""
        return session.write(self.portable_messages, datetime.now(UTC))

    @property
    def retains_latest_request(self) -> bool:
        retained = next((request for message in reversed(self.messages)
                         for request in message.retained_request().present()), NoRetainedRequest())
        return retained.matches(self.latest_request)


@dataclass
class ImportBuffer(ImportSink):
    """The newest messages that fit the limits, plus what the source said about itself."""

    limits: ImportLimits
    messages: deque[ImportedMessage] = field(default_factory=deque)
    characters: int = 0
    seen: int = 0
    truncated: int = 0
    summary: str = ""
    notices: set[str] = field(default_factory=set)
    latest_request: str = ""
    source_id: str = ""
    project: str = ""
    title: ThreadText = NoThreadText()
    instructions: set[HistoricalInstructionProvenance] = field(default_factory=set)

    def add(self, events: Iterable[TranscriptEvent]) -> None:
        for event in events:
            event.import_to(self.append)

    def append(self, message: ImportedMessage) -> None:
        self.seen += 1
        for request in message.retained_request().present():
            self.latest_request = request.body[: self.limits.per_message]
        message = message.bounded(self.limits)
        self.truncated += int(message.truncated)
        self.messages.append(message)
        self.characters += len(message.body)
        while self._exceeds(len(self.messages), self.characters):
            removed = self.messages.popleft()
            self.characters -= len(removed.body)
            self.truncated -= int(removed.truncated)

    def _exceeds(self, messages: int, characters: int) -> bool:
        return messages > self.limits.messages or characters > self.limits.characters

    def add_older(self, events: Sequence[TranscriptEvent]) -> bool:
        """Put an older page in front of what is held, newest event first; False once the next
        older message no longer fits, so a reader walking back can stop there."""
        for event in reversed(events):
            produced: list[ImportedMessage] = []
            event.import_to(produced.append)
            if not self.add_older_messages(produced):
                return False
        return True

    def add_older_messages(self, messages: Sequence[ImportedMessage]) -> bool:
        """Prepend a chronological harness page until the retained budget is full."""
        for message in reversed(messages):
            message = message.bounded(self.limits)
            if self._exceeds(len(self.messages) + 1, self.characters + len(message.body)):
                self.notices.add("Older history did not fit; read its source harness history.")
                return False
            self.seen += 1
            self.truncated += int(message.truncated)
            self.messages.appendleft(message)
            self.characters += len(message.body)
            for request in message.retained_request().present():
                self.latest_request = self.latest_request or request.body[: self.limits.per_message]
        return True

    def summarize(self, text: str) -> None:
        """A compaction replaced everything before it; only messages after it remain context."""
        self.summary = text[: self.limits.per_message]
        self.messages.clear()
        self.characters = self.truncated = 0

    def describe(self, *, source_id: str, project: str, title: ThreadText) -> None:
        self.source_id = source_id or self.source_id
        self.project = project or self.project
        self.title = title.applied(self.title)

    def snapshot(self, harness: type[Harness]) -> ImportSnapshot:
        if not self.messages and not self.summary:
            raise ValueError("No portable conversation content was found in this session.")
        if self.instructions:
            self.notices.add("Historical developer/system sources are retained as references, not current instructions.")
        return ImportSnapshot(
            harness=harness, source_id=self.source_id, project=self.project, title=self.title,
            messages=tuple(self.messages), summary=self.summary, messages_seen=self.seen,
            truncated_messages=self.truncated, notices=tuple(sorted(self.notices)),
            latest_request=self.latest_request,
            historical_instructions=tuple(
                sorted(self.instructions, key=lambda value: value.instruction_position())),
        )
