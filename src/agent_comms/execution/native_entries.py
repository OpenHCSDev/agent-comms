"""Decode saved Pi entries once; native files remain the sole history authority."""

from __future__ import annotations

import json
from abc import ABC, abstractmethod
from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from itertools import repeat
from pathlib import Path
from typing import Annotated, ClassVar, Literal, Never, Self, TextIO, cast

from metaclass_registry.declared_family import DeclaredFamily, UnknownFamilyMember

from agent_comms.execution.imported_conversation import ImportedConversation
from agent_comms.execution.imported_messages import ImportedMessage
from agent_comms.execution.imported_session_metadata import ImportedSessionMetadata
from agent_comms.execution.native_evidence_read import (
    NativeEvidencePrefixChanged,
    NativeInputUncommitted,
    PrivateEvidenceRead,
)
from agent_comms.execution.native_failures import NativePiUnavailable
from agent_comms.execution.native_input_proof import (
    NativeContextJournal,
    NativeContextProof,
    NativeContextRecord,
    NativeInputLocation,
)
from agent_comms.execution.native_session_files import (
    BusTranscriptFile,
    NativeSessionFiles,
)
from agent_comms.execution.native_session_reopen import (
    NativeReopenError,
    NativeSessionIdentity,
    PiSessionId,
)
from agent_comms.execution.pi_payloads import PiMessage
from agent_comms.execution.pi_vocabulary import PendingStopReason, ThinkingLevel
from agent_comms.execution.pi_wire import (
    EvidenceBearingPiPayload,
    FinalReplyPiPayload,
    Opaque,
    PiField,
    PiOmitted,
    PiPayload,
    PiReported,
    ReportedInputId,
    TaggedPayload,
)
from agent_comms.execution.provider_records import ReportedText
from agent_comms.execution.transcript_routes import (
    TranscriptProjection,
    _SessionRoutes,
)
from agent_comms.execution.turn_item import FreshNativeId, NativeItemId, EntryRoutingSource
from agent_comms.messaging.routing import NoTurnRouting, Routing
from agent_comms.nominal.field_codec import (
    FieldCodec,
    InputId,
    MalformedRecord,
    NullMember,
    RecordedTimestamp,
    Sha256Text,
    TimestampText,
    WireName,
    WireOmitDefault,
)
from agent_comms.registry.thread_model import DeclaredModel
from agent_comms.storage.locked_store import DurableFile
from agent_comms.storage.recorded_time import GeneratedTimestamp
from agent_comms.storage.store_files import AtomicFile
from agent_comms.transcript.transcript_events import NoticeTranscript, TranscriptEvent


@dataclass(frozen=True)
class ReportedSessionVersion(PiReported[int]):
    """The session-file format version Pi wrote in a session header."""

    value: int


# Saved native execution reopens only v3 headers.
STRICT_SESSION_VERSION = ReportedSessionVersion(3)


@dataclass(frozen=True, slots=True)
class RootEntry(PiOmitted):
    """Pi writes a null parentId on a session's first entry."""


class UnroutedEntry(EntryRoutingSource):
    """A native entry or absent entry ID that resolves to no turn routing."""

    def routing_in(self, routes: _SessionRoutes) -> Routing:
        return NoTurnRouting()


@dataclass(frozen=True, slots=True)
class NoEntryId(UnroutedEntry, NullMember):
    """A record without a native entry identity has no routing annotation."""

    def require_present(self) -> Never:
        raise MalformedRecord("Native publication requires an original entry ID")


@dataclass(frozen=True, kw_only=True)
class RecordedEntry(UnroutedEntry, FinalReplyPiPayload, PiPayload):
    """Shared source identity and projection; each journal declares its own clock."""

    id: str | NoEntryId = NoEntryId()
    parent_id: Annotated[str | RootEntry, WireName("parentId")] = RootEntry()
    def collect_imported_sources(self, sources: list) -> None:
        sources.extend(self.imported_sources())
    @property
    def assistant_message(self) -> bool:
        return False
    messages: ClassVar[tuple[PiMessage, ...]] = ()

    @property
    def annotation_id(self) -> FreshNativeId | NoEntryId:
        return NoEntryId()

    def routing_in(self, routes: _SessionRoutes) -> Routing:
        return NoTurnRouting()

    @property
    def child_parent(self) -> object:
        return self.require_entry_id()

    def imported_child(self, message: ImportedMessage, timestamp: datetime) -> dict[str, object]:
        return {
            "type": "message", "id": FieldCodec.encode(NativeItemId.fresh()), "parentId": self.child_parent,
            "timestamp": timestamp.isoformat(),
            "message": message.pi_message(int(timestamp.timestamp() * 1000)),
        }

    @property
    def input_boundary(self):
        return any(True for message in self.messages for _ in message.user_messages())

    def require_tracked_user(self) -> MessageEntry:
        raise MalformedRecord("Native publication requires an original tracked input")

    def index_into(self, inputs: dict[InputId, int], position: int) -> None:
        """Non-message records contribute no tracked inputs."""

    def require_entry_id(self) -> str:
        return self.source_coordinates.original_id

    @property
    def source_coordinates(self):
        return self

    def project_messages(self, context: TranscriptProjection, timestamps: Iterable[float]) -> list[TranscriptEvent]:
        """The record's events in order. They share its position, so each carries its ordinal:
        a Pi reply's two thinking parts around a tool call are two occurrences, not one."""
        events = (event for message, timestamp in zip(self.messages, timestamps, strict=True)
                  for event in message.transcript_events(context, timestamp))
        return [replace(event, ordinal=ordinal) for ordinal, event in enumerate(events)]

    @property
    def original_id(self):
        if not self.id:
            raise ValueError("Native publication requires an original entry ID")
        return str(self.id)

    @abstractmethod
    def events(self, context: TranscriptProjection) -> list[TranscriptEvent]: ...


@dataclass(frozen=True, kw_only=True)
class NativeEntry(TaggedPayload, EvidenceBearingPiPayload, RecordedEntry, DeclaredFamily, affix="Entry"):
    wire_tag = "type"
    id: FreshNativeId | NoEntryId = NoEntryId()
    parent_id: Annotated[FreshNativeId | RootEntry, WireName("parentId")] = RootEntry()
    timestamp: Annotated[RecordedTimestamp, TimestampText]

    @property
    def original_id(self) -> str:
        return str(self.id.require_present())

    def events(self, context: TranscriptProjection) -> list[TranscriptEvent]:
        """Every part of a native record shares its original journal clock."""
        return self._events(context, self.timestamp.at.timestamp())

    def _events(self, context: TranscriptProjection, timestamp: float) -> list[TranscriptEvent]:
        return self.project_messages(context, repeat(timestamp, len(self.messages)))

    def imported_sources(self):
        return ()

    def require_failed_terminal(self, parent_id: str) -> None:
        raise ValueError("Native recovery requires an unambiguous failed terminal")

    def session_name(self, current: str | None) -> str | None:
        return current

    def sync_session_name(
        self, path: Path, name: str, following: Sequence[NativeEntry],
    ) -> None:
        """Non-header entries never own a session-name append."""

    @property
    def stop_reason(self):
        return PendingStopReason

    @classmethod
    def wire_member(cls, value):
        try:
            member = cls.member_named(value.get("type"))
        except UnknownFamilyMember:
            return UnknownEntry
        return member.wire_variant(value)

    @classmethod
    def wire_variant(cls, value):
        """Known external members can refine their original boundary shape."""
        return cls

    @classmethod
    def read(cls, raw: bytes) -> Self:
        return cls.from_wire(FieldCodec.parse(raw))

    @classmethod
    def from_evidence(cls, raw: dict) -> NativeEntry:
        """Strict tracked-input boundary, separate from tolerant display decoding."""
        return cls.from_wire(raw).preserve_evidence(raw)

    @classmethod
    def input_evidence(cls, raw: dict) -> tuple[NativeEntry, ...]:
        """Non-input entries do not contribute a tracked input proof."""
        return ()

    @classmethod
    @contextmanager
    def open_evidence(cls, session_file):
        """Acquire a source reader, never input acceptance or replay authority."""
        with NativeEvidenceRead.open(session_file) as evidence:
            yield evidence

    @property
    def saved_models(self) -> tuple[DeclaredModel, ...]:
        """The model this entry selected; an entry that selects none answers nothing."""
        return ()

    @property
    def input_id(self) -> ReportedInputId | PiOmitted:
        return PiOmitted()


@dataclass
class ImportedSessionWriter(DurableFile, BusTranscriptFile):
    filename = "imported_sessions/{session_id}.jsonl"
    stream: TextIO
    parent: NativeEntry

    @classmethod
    @contextmanager
    def preparing(
        cls, path: Path, snapshot: ImportedConversation, project: Path,
    ) -> Iterator[Callable[[], None]]:
        """Build and sync this imported journal before its registry publication begins."""
        NativeSessionFiles.prepare_private_directory(path.parent)
        with AtomicFile(path).prepared(snapshot.session_bytes(project)) as publish:
            yield publish

    def append(self, message: ImportedMessage, timestamp: datetime) -> None:
        encoded = self.parent.imported_child(message, timestamp)
        self.stream.write(json.dumps(encoded, ensure_ascii=False) + "\n")
        self.parent = NativeEntry.from_wire(encoded)

    def append_recorded(self, event: TranscriptEvent) -> None:
        def append(message: ImportedMessage) -> None:
            at = GeneratedTimestamp.decode(event.timestamp).recorded_at("Copied conversation")
            self.append(message, datetime.fromtimestamp(at, UTC))
        event.import_to(append)


class NativeEvidenceState(ABC):
    """A read header and the earliest required input position."""

    @abstractmethod
    def read(self, reader: NativeEvidenceRead) -> SessionEntry: ...

    def observe_inputs(
        self, reader: NativeEvidenceRead, inputs: tuple[NativeInputLocation, ...],
    ) -> tuple[SessionEntry, tuple[NativeEntry, ...]]:
        if not inputs:
            raise MalformedRecord('Native input evidence requires a committed byte offset')
        minimum = min(item.session_entry_start for item in inputs)
        reader.header()
        reader.source.start_at(minimum)
        reader.state = InputNativeEvidence(minimum)
        return reader._observe(reverified=False)

    def reobserve(self, reader: NativeEvidenceRead) -> tuple[SessionEntry, tuple[NativeEntry, ...]]:
        return reader._observe(reverified=True)


class UnreadNativeEvidence(NativeEvidenceState):
    def read(self, reader: NativeEvidenceRead) -> SessionEntry:
        header = SessionEntry.from_wire(reader.source.consume_header())
        reader.entries = (header,)
        reader.state = HeaderNativeEvidence()
        return header


class HeaderNativeEvidence(NativeEvidenceState):
    def read(self, reader: NativeEvidenceRead) -> SessionEntry:
        reader.source.verify()
        return cast(SessionEntry, reader.entries[0])


@dataclass(frozen=True)
class InputNativeEvidence(HeaderNativeEvidence):
    minimum: int

    def observe_inputs(
        self, reader: NativeEvidenceRead, inputs: tuple[NativeInputLocation, ...],
    ) -> tuple[SessionEntry, tuple[NativeEntry, ...]]:
        if any(item.session_entry_start < self.minimum for item in inputs):
            reader._forget()
            return super().observe_inputs(reader, inputs)
        return reader._observe(reverified=False)

    def reobserve(self, reader: NativeEvidenceRead) -> tuple[SessionEntry, tuple[NativeEntry, ...]]:
        reader.header()
        reader.source.start_at(self.minimum)
        reader.state = self
        return reader._observe(reverified=True)


class NativeEvidenceRead:
    """Decoded original entries live only inside the acquired file resource.

    The source owner verifies initial bytes, pinned revisions, and each append
    before decoding it. No context proof, disposition or owner authority is
    retained here.
    """

    def __init__(self, source):
        self.source = source
        self._forget()

    def require_path(self, session_file):
        if self.source.path != session_file:
            raise NativePiUnavailable("Native evidence reader belongs to another source")

    @classmethod
    @contextmanager
    def open(cls, session_file):
        """One original descriptor and byte-verification lifetime for every read."""
        with PrivateEvidenceRead.open(session_file) as source:
            evidence = cls(source)
            try:
                yield evidence
            finally:
                evidence.close()

    @contextmanager
    def borrowed(self, session_file: Path):
        """Lend this acquired reader without lending its proof authority.

        It stays acquired by its original scope after success. Failed
        corroboration or cancellation retires its bytes and descriptor;
        a consumer cannot continue using an observation after that refusal.
        """
        try:
            self.require_path(Path(session_file).absolute())
            yield self
        except BaseException:
            self.close()
            raise

    def _forget(self) -> None:
        self.entries: tuple[NativeEntry, ...] = ()
        self.inputs: dict[InputId, int] = {}
        self.state: NativeEvidenceState = UnreadNativeEvidence()

    def close(self):
        self.source.close()
        self._forget()

    def position(self, input_id: InputId) -> int:
        """Where the observed session committed this input; the one answer to whether it did."""
        try:
            return self.inputs[input_id]
        except KeyError as missing:
            raise NativeInputUncommitted(
                "The specified input was never durably committed") from missing

    def tracked(self, input_id: InputId) -> MessageEntry:
        """The observed entry that holds this tracked input."""
        return self.entries[self.position(input_id)].require_tracked_user()

    def index(self, appended: tuple[NativeEntry, ...]) -> None:
        """Add each newly decoded tracked input once, refusing a second entry for one input."""
        for position, entry in enumerate(appended, len(self.entries)):
            entry.index_into(self.inputs, position)

    def header(self) -> SessionEntry:
        """Read and decode record one without discarding an existing input index."""
        try:
            return self.state.read(self)
        except MalformedRecord as error:
            self.close()
            raise NativePiUnavailable(f'Native Pi session evidence is invalid: {error}') from error

    def session_identity(self) -> NativeSessionIdentity:
        """The saved-session identity this already verified source declares."""
        try:
            session_id = self.header().require_reopen()
        except (MalformedRecord, NativePiUnavailable) as error:
            raise NativeReopenError("Saved native session identity cannot be read") from error
        return NativeSessionIdentity(session_id, str(self.source.path))

    def observe(self):
        """Read the full history."""
        return self._observe(reverified=False)

    def read_input(self, location):
        self.observe()
        return self.tracked(location.input_id)

    def context_proof(
        self,
        files: NativeSessionFiles,
        input_id: InputId,
        *,
        generations: range = NativeContextRecord.interval(),
        session_entry_start: int,
    ) -> NativeContextProof:
        """Corroborate a journal row against this reader's original acquired bytes."""
        session_file = files.session.absolute()
        with self.borrowed(session_file) as evidence:
            with NativeContextJournal.open_evidence(files.input_proof) as db:
                row = NativeContextJournal.for_input(db, input_id, generations)
            location = NativeInputLocation(
                input_id,
                row.session_id,
                row.session_entry_id,
                session_entry_start=session_entry_start,
            )
            entry = evidence.read_input(location)
            return row.corroborate(
                session_file,
                NativeInputLocation(
                    input_id,
                    evidence.header().id,
                    entry.id,
                    session_entry_start=session_entry_start,
                ),
            )

    def corroborates_context(
        self,
        context: NativeContextProof,
        *,
        input_id: InputId,
        files: NativeSessionFiles,
    ) -> bool:
        """Corroborate a located context through this reader's own pinned bytes.

        This grants neither input replay nor recovery authority.
        """
        if context.input_id != input_id or files.session != context.session_file:
            return False
        return (
            self.context_proof(
                files,
                input_id,
                generations=range(context.request_generation, context.request_generation + 1),
                session_entry_start=context.session_entry_start,
            )
            == context
        )

    def verify_context(
        self,
        files: NativeSessionFiles,
        input_event: NativeInputLocation,
        context: NativeContextRecord,
    ) -> NativeContextProof:
        """Join the normalized acknowledgement and this acquired durable evidence exactly."""
        if context.input_commit != input_event.input_commit:
            raise NativePiUnavailable("Native Pi input/context events disagree")
        emitted = context.at(files.session, session_entry_start=input_event.session_entry_start)
        with self.borrowed(files.session) as evidence:
            if not evidence.corroborates_context(
                emitted, input_id=input_event.input_id, files=files
            ):
                raise NativePiUnavailable(
                    "Native Pi emitted an event without matching durable proof"
                )
            return emitted

    def stopped_input(self, input_id: InputId):
        """Read only this input's contiguous branch, ending at the next input.

        A later turn, a fork or a partial tool round cannot finish this input.
        This observes the native result; it grants no input or reply replay.
        """
        _header, entries = self.observe()
        try:
            start = self.position(input_id)
        except NativeInputUncommitted as uncommitted:
            return uncommitted.stop_reason
        last = entries[start]
        for entry in entries[start + 1:]:
            if entry.input_boundary:
                break
            if entry.parent_id != last.id:
                return PendingStopReason
            last = entry
        return last.stop_reason

    def _reverify(self):
        acquired = self.state
        self._forget()
        self.source.reverify()
        return acquired.reobserve(self)

    def _observe(self, *, reverified: bool) -> tuple[SessionEntry, tuple[NativeEntry, ...]]:
        try:
            header = self.header()
            appended = tuple(self.decode_rows(self.source.rows()))
            self.index(appended)
            entries = self.entries + appended
        except NativeEvidencePrefixChanged:
            if reverified:
                self.close()
                raise
            # Replacement, truncation or a changed prior hash enters the
            # source owner's named unverified state. Reopen once and decode
            # from byte zero; no stale entry or offset survives the transition.
            return self._reverify()
        except MalformedRecord as error:
            self.close()
            raise NativePiUnavailable(f"Native Pi session evidence is invalid: {error}") from error
        except BaseException:
            # Any other failure retires the reader's bytes too; only data refusal is reworded.
            self.close()
            raise
        self.entries = entries
        return header, entries

    def decode_rows(self, rows):
        for row in rows:
            yield NativeEntry.from_evidence(row)


class NativeInputEvidenceRead(NativeEvidenceRead):
    """Check every file byte, but decode only the header and submitted inputs.

    Keep the parent class's file handle, append handling and error behavior.
    Read input evidence from that file without adding a history index or store.
    """

    def observe(self, *inputs: NativeInputLocation) -> tuple[SessionEntry, tuple[NativeEntry, ...]]:
        return self.state.observe_inputs(self, inputs)

    def read_input(self, location: NativeInputLocation) -> MessageEntry:
        self.observe(location)
        return self.tracked(location.input_id)

    def decode_rows(self, rows):
        for row in rows:
            yield from NativeEntry.wire_member(row).input_evidence(row)


class NativeEvidenceScope(ExitStack):
    """One recipient-owned input-proof source across its corroboration lifetime.

    Only the current descriptor and its decoded bytes are held. Switching
    journals closes the previous reader; no proof, acknowledgement or disposition is
    retained. Every borrow still validates the original prefix on observation.
    """

    def __init__(self) -> None:
        super().__init__()
        self.readers: dict[Path, NativeInputEvidenceRead] = {}

    @contextmanager
    def borrow(self):
        """Retain this owner's reader on success; retire it on refused evidence."""
        try:
            yield self
        except BaseException:
            self.close()
            raise

    def observe_inputs(self, contexts: tuple[NativeContextProof, ...]) -> None:
        """Read each source from its first required input before checking any input."""
        for path in {context.session_file for context in contexts}:
            self.for_source(path).observe(*(
                context for context in contexts if context.session_file == path
            ))

    @classmethod
    def locate_session(cls, session_file: str) -> NativeSessionIdentity:
        """One-shot callers own a bounded scope; selected callers borrow theirs."""
        try:
            with cls() as scope:
                return scope.for_source(Path(session_file).absolute()).session_identity()
        except NativePiUnavailable as error:
            raise NativeReopenError("Saved native session source cannot be opened") from error

    def for_source(self, path: Path) -> NativeInputEvidenceRead:
        path = Path(path).absolute()
        if path not in self.readers:
            self.close()
            self.readers[path] = self.enter_context(NativeInputEvidenceRead.open(path))
        return self.readers[path]

    def close(self) -> None:
        try:
            super().close()
        finally:
            self.readers.clear()

    def __exit__(self, *exc):
        try:
            return super().__exit__(*exc)
        finally:
            self.readers.clear()


@dataclass(frozen=True, kw_only=True)
class SessionEntry(NativeEntry):
    id: PiSessionId

    @property
    def child_parent(self) -> object:
        return FieldCodec.encode(self.parent_id)

    version: PiField[ReportedSessionVersion | PiOmitted] = PiOmitted()
    cwd: PiField[ReportedText | PiOmitted] = PiOmitted()
    parent_session: Annotated[
        PiSessionId | PiOmitted, WireName("parentSession"), WireOmitDefault()
    ] = PiOmitted()

    @classmethod
    def input_evidence(cls, raw: dict) -> tuple[NativeEntry, ...]:
        return (cls.from_evidence(raw),)

    @classmethod
    def fresh(cls, cwd: Path, at: datetime) -> SessionEntry:
        """A new strict v3 header for a session Core writes itself."""
        return cls(
            id=PiSessionId.fresh(), version=STRICT_SESSION_VERSION, cwd=ReportedText(str(cwd)),
            timestamp=RecordedTimestamp.written(at),
        )

    def sync_session_name(
        self, path: Path, name: str, following: Sequence[NativeEntry],
    ) -> None:
        """Append a Pi v3 ``session_info`` entry when this header is v3 and the name changed."""
        if self.version != STRICT_SESSION_VERSION:
            return
        last_id: FreshNativeId | RootEntry = RootEntry()
        last_name: str | None = None
        for entry in following:
            for entry_id in entry.id.present():
                last_id = entry_id
            last_name = entry.session_name(last_name)
        if last_name == name:
            return
        record = SessionInfoEntry(
            id=FreshNativeId.fresh(),
            parent_id=last_id,
            timestamp=RecordedTimestamp.written(datetime.now(UTC)),
            name=ReportedText(name),
        )
        try:
            with path.open("a", encoding="utf-8") as handle:
                handle.write(FieldCodec.compact(record.to_wire()) + "\n")
        except OSError:
            return

    def require_reopen(self) -> PiSessionId:
        """Saved native execution supports v3; display may decode older headers."""
        if self.version != STRICT_SESSION_VERSION:
            raise MalformedRecord("Strict native v3 session header required")
        return self.id


@dataclass(frozen=True, kw_only=True)
class RoutedNativeEntry(NativeEntry, declared_name=None):
    """A native journal entry whose entry id carries turn-routing annotations."""

    def routing_in(self, routes: _SessionRoutes) -> Routing:
        return self.id.routing_in(routes)


class _EndSourceImport(Exception):
    """Stop scanning a session header stream once conversation messages begin."""


@dataclass(frozen=True, kw_only=True)
class MessageEntry(RoutedNativeEntry):
    def preserve_evidence(self, raw: dict) -> MessageEntry:
        message = raw[FieldCodec.record_key(type(self), "message")]
        # Opaque display roles must not hide a tracked ID from proof readers.
        if message.get("inputId") is not None:
            self.message.require_user_message("Tracked native input must belong to a user")
        # The message and its content member preserve their own extension fields.
        return replace(self, message=self.message.preserve_evidence(message))

    @classmethod
    def input_evidence(cls, raw: dict) -> tuple[NativeEntry, ...]:
        message = raw.get("message")
        if not isinstance(message, dict):
            raise MalformedRecord("Native message evidence requires an object")
        if message.get("inputId") is not None:
            # Same strict original user/content/digest decoding, including the
            # rejection of tracked IDs hidden in another message role.
            return (cls.from_evidence(raw),)
        return ()

    message: PiMessage

    def collect_imported_sources(self, sources: list) -> None:
        raise _EndSourceImport()

    @property
    def annotation_id(self) -> FreshNativeId | NoEntryId:
        return self.id

    @property
    def messages(self):
        return (self.message,)

    @property
    def final_reply(self):
        return self.message.final_reply

    @property
    def assistant_message(self) -> bool:
        return self.message.update_context

    @property
    def input_id(self) -> ReportedInputId | PiOmitted:
        return self.message.input_id

    def require_input_id(self) -> InputId:
        """A tracked user message names the input it carries; anything else is malformed."""
        return self.message.input_id.require()

    def require_tracked_user(self) -> MessageEntry:
        self.require_input_id()
        self.message.require_user_message("Native Pi session has ambiguous tracked user input")
        if not self.message.input_digest.is_reported():
            raise MalformedRecord("Native Pi session has ambiguous tracked user input")
        self.id.require_present()
        Sha256Text.from_text(self.message.input_digest.require())
        return self

    def index_into(self, inputs: dict[InputId, int], position: int) -> None:
        for input_id in self.message.input_id.present():
            self.require_tracked_user()
            if input_id in inputs:
                raise MalformedRecord(
                    "ambiguous tracked user input: one input ID on two entries")
            inputs[input_id] = position

    def require_failed_terminal(self, parent_id: str) -> None:
        if self.parent_id != parent_id:
            raise ValueError("Native recovery requires an unambiguous failed terminal")
        self.message.require_failed_terminal()

    @property
    def stop_reason(self):
        return self.message.stop_reason if self.assistant_message else PendingStopReason

    @property
    def unread_reply(self) -> bool:
        return self.message.unread_reply


@dataclass(frozen=True, kw_only=True)
class CompactionEntry(RoutedNativeEntry):
    """Pi's compaction entry: the summary that replaced the history before firstKeptEntryId."""

    summary: str = ""

    def _events(self, context: TranscriptProjection, timestamp: float) -> list[TranscriptEvent]:
        text = self.summary.strip()
        return [NoticeTranscript.at(f"## Context compacted\n\n{text}", context.position, timestamp)] if text else []


@dataclass(frozen=True, kw_only=True)
class StoredEntry(RecordedEntry):
    """A committed Pi Durable entry owns zero or more ordinary Pi messages."""

    id: int = field()
    messages: Annotated[tuple[PiMessage, ...], WireName("model")] = ()

    def events(self, context: TranscriptProjection) -> list[TranscriptEvent]:
        """Durable entries have no clock; their individual model messages do."""
        return self.project_messages(context, (
            message.timestamp.recorded_at("Durable message") for message in self.messages
        ))


class CustomEntry(RoutedNativeEntry):
    """External custom records select their declared payload once at ingress."""

    @classmethod
    def wire_variant(cls, value):
        return ImportedMetadataEntry if value.get("customType") == "agent-comms-import" else UnknownEntry


@dataclass(frozen=True, kw_only=True)
class ImportedMetadataEntry(CustomEntry):
    custom_type: Annotated[Literal["agent-comms-import"], WireName("customType")]
    data: ImportedSessionMetadata

    def imported_sources(self):
        return self.data.historical_instructions

    def wire_discriminator(self):
        return FieldCodec.encode(CustomEntry)


@dataclass(frozen=True, kw_only=True)
class UnknownEntry(Opaque, RoutedNativeEntry):
    pass


@dataclass(frozen=True, kw_only=True)
class ModelChangeEntry(RoutedNativeEntry):
    provider: str
    model_id: Annotated[str, WireName("modelId")]

    @property
    def saved_models(self) -> tuple[DeclaredModel, ...]:
        """Pi's model change, when it wrote both its provider and model id."""
        return (DeclaredModel(f"{self.provider}/{self.model_id}"),) if self.provider and self.model_id else ()


@dataclass(frozen=True, kw_only=True)
class ThinkingLevelChangeEntry(RoutedNativeEntry):
    thinking_level: Annotated[type[ThinkingLevel], WireName("thinkingLevel")]


@dataclass(frozen=True, kw_only=True)
class SessionInfoEntry(RoutedNativeEntry, declared_name="session_info"):
    """A Pi v3 ``session_info`` entry naming the session."""

    name: PiField[ReportedText | PiOmitted] = PiOmitted()

    def session_name(self, current: str | None) -> str | None:
        return self.name.value_or(current)


@dataclass(frozen=True)
class NoEvidenceRead[Reader: NativeEvidenceRead]:
    """No reader is acquired yet: borrowing opens one of `reads` for this call and retires it after."""

    reads: type[Reader]

    @contextmanager
    def borrowed(self, session_file: Path) -> Iterator[Reader]:
        with self.reads.open(Path(session_file).absolute()) as acquired:
            yield acquired


NO_EVIDENCE_READ = NoEvidenceRead(NativeEvidenceRead)
