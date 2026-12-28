"""A coding session's past, read once per harness and shared by import and the live bridges.

Every harness has two ways to reach a session's past: an offline reader of the files the harness
stores, and an online reader that asks the running harness. Both decode into the transcript
updates the live bridges publish, so an import and a bridge read a session through one decoder.
Each harness declares itself once, on its parent (ClaudeHistory, CodexHistory, OpenCodeHistory,
PiHistory);
a reader inherits its harness parent and its path (OfflineHistory, OnlineHistory), and is found by
that crossing. Bridges share their harness's decoder and add delivery and following; they
are discovered by that capability, independently of whether they also read history.
Standalone readers are the earliest declared members on each inheritance path.
"""
from __future__ import annotations

import json
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable, Iterator
from contextlib import aclosing
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, ClassVar, Self

from pydantic import TypeAdapter

from agent_comms.cli_bridges.cli_protocol import HistoryRecord
from agent_comms.cli_bridges.opencode_parts import SavedMessage
from agent_comms.cli_bridges.opencode_protocol import Session
from agent_comms.cli_bridges.runtime_updates import (
    EarlierRequest,
    HistoryNotice,
    RuntimeUpdate,
    SessionFacts,
)
from agent_comms.execution.agent_backend import HarnessSession
from agent_comms.messaging.watched import ChangeSignal, ChangeSource, Watched
from agent_comms.storage.file_observation import FileRevision
from agent_comms.execution.turn_item import NativeTurnId
from agent_comms.execution.imported_conversation import ImportedConversation
from agent_comms.execution.imported_messages import ImportLimits
from agent_comms.execution.importing import ImportHistorySource, ImportSnapshot
from agent_comms.installer.harness_install import (
    AntigravityHarness,
    ClaudeCodeHarness,
    CodexHarness,
    Harness,
    OpenCodeHarness,
    PiHarness,
)
from agent_comms.nominal.field_codec import StoredSessionId
from agent_comms.registry.thread_text import (
    AbsentText,
    AnySession,
    ExpectedSession,
    GivenText,
    TextChoiceUnion,
    ThreadText,
)


class History(ImportHistorySource, declared_name=None):
    """One session's past, oldest first, as transcript updates."""

    @classmethod
    def readers(cls, harness: type[Harness]) -> tuple[type[Self], ...]:
        """This path's standalone readers for one harness, derived by its members."""
        parent = HarnessHistory.for_harness(harness)
        members = cls.members_with(parent)
        return tuple(member for member in members
                     if not any(other is not member and issubclass(member, other)
                                for other in members))

    def imported(self, limits: ImportLimits) -> ImportedConversation:
        """What importing this session writes: a bounded conversation rebuilt as a Pi session."""
        return self.portable(limits)

    def portable(self, limits: ImportLimits) -> ImportSnapshot:
        """Rebuild this harness's actual context for a different session format."""
        return ImportSnapshot.read(self, limits)


class HarnessHistory(HarnessSession, declared_name=None):
    """Its direct subclasses each declare one harness; every reader inherits one of them."""

    @classmethod
    def for_harness(cls, harness: type[Harness]) -> type[HarnessHistory]:
        parent, = (
            member for member in cls.members_with(cls)
            if cls in member.__bases__ and member.harness is harness
        )
        return parent


class ClaudeHistory(HarnessHistory):
    harness = ClaudeCodeHarness


class RemoteWatchHistory(ClaudeHistory):
    """A Claude session on another machine woken over its inbox socket: nothing of it is readable
    here, so this member only names the delivery attempts the socket records."""


class AntigravityHistory(HarnessHistory):
    harness = AntigravityHarness


class AntigravityAcpSession(HarnessSession, declared_name="antigravity_acp"):
    """Native multiplexed Antigravity ACP runtime delivery acknowledgement identity."""

    harness = AntigravityHarness


class CodexHistory(HarnessHistory):
    harness = CodexHarness


class PiHistory(HarnessHistory):
    harness = PiHarness


class OpenCodeHistory(HarnessHistory):
    """OpenCode's store and its server hold the same saved messages; they differ only in how
    they load a session and its messages."""

    harness = OpenCodeHarness

    @staticmethod
    def saved(session: Session, messages: Iterable[SavedMessage]) -> Iterator[RuntimeUpdate]:
        yield SessionFacts(source_id=session.id, project=session.directory, title=ThreadText.external(session.title))
        for saved in session.revert.kept(messages):
            yield from saved.publications()


class ReadAtOnce(ABC):
    """A past read in one pass from what exists when reading starts."""

    @abstractmethod
    def read(self) -> Iterator[RuntimeUpdate]: ...

    async def history(self) -> AsyncIterator[RuntimeUpdate]:
        for update in self.read():
            yield update


class HarnessAddress(TextChoiceUnion, affix='Address'):
    """How a running harness is reached (socket, server URL), when the import names it."""


@dataclass(frozen=True, slots=True)
class GivenAddress(GivenText, HarnessAddress):
    text: str


@dataclass(frozen=True, slots=True)
class DefaultAddress(AbsentText, HarnessAddress):
    """The harness's own default, where it has one."""


class OfflineHistory(ReadAtOnce, History):
    """Reads the files a harness stores; the harness need not be running."""

    suffixes: ClassVar[frozenset[str]]

    def __init__(self, source: Path, session: ExpectedSession = AnySession()) -> None:
        self.source = source
        self.session = session

    @classmethod
    def reads(cls, source: Path) -> bool:
        return source.suffix in cls.suffixes

    @classmethod
    def stored(cls, harness: type[Harness], source: Path, session: ExpectedSession) -> OfflineHistory:
        readers = tuple(reader for reader in cls.readers(harness) if reader.reads(source))
        if len(readers) != 1:
            raise ValueError(f'No single {harness.declared_name} reader for {source}')
        return readers[0](source, session)


class OnlineHistory(History):
    """Asks the running harness for a session it holds."""

    @classmethod
    @abstractmethod
    def connected(cls, thread: str, address: HarnessAddress, directory: Path) -> Self:
        """`directory` is the session's."""

    @classmethod
    def running(cls, harness: type[Harness], thread: str, address: HarnessAddress, directory: Path) -> Self:
        reader, = cls.readers(harness)
        return reader.connected(thread, address, directory)


class TurnControl(OnlineHistory, declared_name=None):
    """The server checks the turn ID when it interrupts, even if a new turn has started."""

    @classmethod
    def for_stop(cls, harness: type[Harness]) -> type[Self]:
        readers = cls.readers(harness)
        if not readers:
            raise ValueError(f"Use Stop in {harness.display_label()}. Its bridge cannot stop a specific turn.")
        controller, = readers
        return controller

    @abstractmethod
    async def interrupt(self, turn_id: NativeTurnId) -> None: ...


class JsonLines[Record: HistoryRecord](ABC):
    """A session stored as one JSON record per line, read up to the size it had when opened.

    Records appended while reading belong to a later read. Reading starts at the newest record
    that begins the session's current history (a compaction), so a long session's discarded
    prefix is never read.
    """

    REVERSE_BLOCK: ClassVar[int] = 64 * 1024
    records: ClassVar[TypeAdapter]
    # What decoding remembers between records (open tool calls, the current turn).
    state: ClassVar[type]

    def decode_line(self, raw: bytes, position: int) -> Record:
        return self.records.validate_json(raw)

    def start_state(self):
        return self.state()

    @abstractmethod
    def record_updates(self, record, state, offset: int, raw: bytes) -> Iterator[RuntimeUpdate]: ...

    def decoded(self, stream: BinaryIO, start: int, boundary: int, state) -> Iterator[RuntimeUpdate]:
        for offset, raw in self.complete_lines(stream, start, boundary):
            yield from self.line_updates(raw, state, offset, 'A source record that was not valid JSON was omitted.')

    def line_updates(self, raw: bytes, state, offset: int, damage: str) -> Iterator[RuntimeUpdate]:
        """A line that is not JSON is the harness's damage (a killed writer, two writers on one
        line) and is left out with a notice; JSON this decoder does not know is our gap and fails."""
        try:
            record = self.decode_line(raw, offset)
        except ValueError:
            try:
                json.loads(raw)
            except json.JSONDecodeError:
                yield HistoryNotice(damage)
                return
            raise
        yield from self.record_updates(record, state, offset, raw)

    def reverse_records(self, stream: BinaryIO, boundary: int) -> Iterator[Record]:
        for offset, raw in self.reverse_lines(stream, boundary):
            yield self.decode_line(raw, offset)

    def earlier_request(self, stream: BinaryIO, start: int) -> str:
        for record in self.reverse_records(stream, start):
            if text := record.request():
                return text
        return ''

    def owner_words(self, stream: BinaryIO, boundary: int, count: int) -> tuple[str, ...]:
        """The person's last `count` prompts, oldest first, read across any compaction: a
        summary paraphrases them, so a reader that must answer to them reads the records."""
        found: list[str] = []
        for record in self.reverse_records(stream, boundary):
            found.extend(reversed(record.owner_words()))
            if len(found) >= count:
                break
        return tuple(reversed(found[:count]))

    def history_start(self, stream: BinaryIO, boundary: int) -> int:
        for offset, raw in self.reverse_lines(stream, boundary):
            if self.decode_line(raw, offset).begins_history():
                return offset
        return 0

    def reverse_lines(self, stream: BinaryIO, boundary: int) -> Iterator[tuple[int, bytes]]:
        """Complete records newest first, without reading the older prefix."""
        position, carry, complete = boundary, b'', False
        while position > 0:
            start = max(0, position - self.REVERSE_BLOCK)
            stream.seek(start)
            data = stream.read(position - start) + carry
            cursor = len(data)
            while (newline := data.rfind(b'\n', 0, cursor)) >= 0:
                if complete and newline + 1 < cursor:
                    yield start + newline + 1, data[newline + 1:cursor]
                complete, cursor = True, newline
            carry, position = data[:cursor], start
        if complete and carry:
            yield 0, carry

    @staticmethod
    def complete_lines(stream: BinaryIO, start: int, boundary: int) -> Iterator[tuple[int, bytes]]:
        """Newline-terminated records from `start`; an unterminated last record is left unread."""
        stream.seek(start)
        while (offset := stream.tell()) < boundary:
            raw = stream.readline(boundary - offset)
            if not raw.endswith(b'\n'):
                stream.seek(offset)
                return
            if raw.strip():
                yield offset, raw[:-1]


class PositionedJsonLines[Record: HistoryRecord](JsonLines[Record]):
    """A JSONL stream whose wire records carry their byte offset as ``position``."""

    def decode_line(self, raw: bytes, position: int) -> Record:
        return self.records.validate_python({**json.loads(raw), "position": position})

    async def follow_transcript(
        self,
        source: Path,
        *,
        label: str,
        change_sources: tuple[ChangeSource, ...],
        follows: Callable[[], bool] = lambda: True,
        next_change: Callable[[AsyncIterator[ChangeSignal], ChangeSignal], Awaitable[None]] | None = None,
    ) -> AsyncIterator[RuntimeUpdate]:
        session = self.start_state()
        async with aclosing(Watched.watch_sources(*change_sources)) as changes:
            signal = await anext(changes)
            while not source.exists():
                await anext(changes)
            with source.open("rb") as stream:
                original = FileRevision.from_file(stream)
                for update in self.decoded(
                    stream, self.history_start(stream, original.size), original.size, session
                ):
                    yield update
                for update in session.phase.window_ended(session):
                    yield update
                while follows():
                    if next_change is None:
                        await anext(changes)
                    else:
                        await next_change(changes, signal)
                    opened = FileRevision.from_file(stream)
                    replaced = ValueError(f"{label} transcript was replaced or truncated")
                    current = FileRevision.capture(source).require(replaced)
                    if (
                        current.identity != original.identity
                        or min(opened.size, current.size) < stream.tell()
                    ):
                        raise replaced
                    for update in self.decoded(stream, stream.tell(), opened.size, session):
                        yield update


class JsonLinesFile[Record: HistoryRecord](JsonLines[Record], ReadAtOnce):
    """A JSONL session file read once, including a final record its harness never finished."""

    source: Path
    session: ExpectedSession
    suffixes = frozenset({".jsonl"})

    def require_session(self, session_id: str, message: str) -> str:
        if not self.session.holds(StoredSessionId(session_id)):
            raise ValueError(message)
        return session_id

    def facts(self, stream: BinaryIO, boundary: int) -> Iterator[RuntimeUpdate]:
        """Session facts that precede the selected history; none unless the format keeps them apart."""
        return iter(())

    def read(self) -> Iterator[RuntimeUpdate]:
        with self.source.open('rb') as stream:
            boundary = stream.seek(0, 2)
            yield from self.facts(stream, boundary)
            state = self.start_state()
            start = self.history_start(stream, boundary)
            yield from self.decoded(stream, start, boundary, state)
            # The harness may still be writing its last record.
            offset = stream.tell()
            if raw := stream.read(boundary - offset).strip():
                yield from self.line_updates(raw, state, offset, 'An incomplete final source record was omitted.')
            yield EarlierRequest(lambda: self.earlier_request(stream, start))
