"""Antigravity ACP runtime as a first-class ``AgentBackend``.

All Antigravity threads inside a worker share ONE multiplexed ``agy acp`` process
through ``AntigravityAcpPool``, giving every Antigravity thread native ``agent-comms``
semantics — ``new``, ``start``, ``stop``, ``fork`` (WAL-safe SQLite clone +
``trajectory_meta`` reassignment), ``configure`` (model + thinking level), ``compact``,
and ``abort`` — with zero per-thread TUI processes and zero tmux poking.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from contextlib import suppress
from pathlib import Path
from typing import ClassVar, Protocol, Self

from agent_comms.execution import agent_events as events
from agent_comms.cli_bridges.antigravity_subagents import (
    AntigravityActivityObserver,
    resolve_parent_transcript,
)
from agent_comms.cli_bridges.history import AntigravityAcpSession
from agent_comms.comms import Comms
from agent_comms.errors import RelationViolationError
from agent_comms.execution.agent_backend import (
    CompactionOutcome,
    FailedCompaction,
    PlacedCompaction,
    RuntimeLocation,
    ServedAgentBackend,
    ServedRuntimeLocation,
    TurnInputAcknowledger,
    TurnInputContent,
    TurnTranscriptSink,
)
from agent_comms.execution.agent_event import AgentEvent
from agent_comms.execution.antigravity_acp_process import (
    AcpRpcError,
    AntigravityAcpProcess,
    for_runner,
)
from agent_comms.execution.owned_turn import DirectTurnDelivery
from agent_comms.execution.process_platform import ProcessState
from agent_comms.execution.provider_account import DEFAULT_PROVIDER_ACCOUNT, ProviderAccount
from agent_comms.installer.cli_model_settings import AntigravityModelSettings
from agent_comms.installer.harness_install import AntigravityHarness
from agent_comms.execution.antigravity_acp_events import (
    ANTIGRAVITY_ACP_EVENT_KINDS,
    AcpPromptFrame,
    AcpReply,
    AcpTurnStreamState,
    AntigravityAcpUpdate,
)
from agent_comms.execution.backend_declarations import (
    AntigravityAcpBackendDeclaration,
    AntigravitySessionDeclaration,
)
from agent_comms.execution.launch_runtime import LaunchRuntime
from agent_comms.execution.pi_counts import UnreportedCount
from agent_comms.execution.runtime_observations import (
    AgentInfo,
    ReportedNativeSessionPath,
)
from agent_comms.execution.turn_failure import BackendFailed
from agent_comms.execution.turn_inbox import TurnInboxItem
from agent_comms.execution.turn_phase import (
    NativePhaseChanged,
    SettlingStatsPhase,
    TurnPhase,
)
from agent_comms.installer.model_listing import AcpConfigKey
from agent_comms.messaging.message_reference import MessageReference
from agent_comms.messaging.messages import Message
from agent_comms.nominal.field_codec import (
    AcpSessionId,
    AcpSessionSelection,
    InputId,
    NoAcpSessionId,
    TurnId,
)
from agent_comms.registry.agent_settings import AgentSettings
from agent_comms.registry.agent_settings_wire import ThreadSettingsScope
from agent_comms.registry.thread_identity import ThreadIncarnation
from agent_comms.registry.thread_model import DeclaredModel, ThreadModel, UndeclaredModel
import logging
import os
import re
import shutil
from asyncio import Queue
from collections.abc import Mapping
from dataclasses import dataclass
from pydantic import Field, JsonValue, ValidationError
from agent_comms.execution.antigravity_acp_process import AcpNotificationMethod, AcpQueueItem
from agent_comms.execution.antigravity_acp_events import (
    AcpUpdateFrame,
)
from agent_comms.execution.process_platform import ProcessPlatform
from agent_comms.installer.model_listing import AcpWireModel
from agent_comms.execution.native_session_files import SessionFiles
from agent_comms.nominal.field_codec import NominalSpelling, NominalText
from agent_comms.storage.store_files import AtomicFile, DEFAULT_STORE_CONTENTION
import time
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import field
from functools import partial
from pydantic import TypeAdapter
from agent_comms.cli_bridges.tool_calls import CliToolArguments, ToolCall
from agent_comms.coordination.work import CoordinationWork
from agent_comms.execution.pi_wire import ReportedInputId
from agent_comms.execution.transcript_sources import ExternalTranscript
from agent_comms.execution.turn_item import NativeItemId, NativeTurnId
from agent_comms.nominal.field_codec import ToolCallId
from agent_comms.transcript.transcript_events import (
    AssistantTranscript,
    ThinkingTranscript,
    ToolStartTranscript,
    TranscriptEvent,
    UserTranscript,
)

_DRAFT_FLUSH_INTERVAL_SECONDS = 0.25
_JSON_DICT: TypeAdapter[dict[str, JsonValue]] = TypeAdapter(dict[str, JsonValue])
_JSON_VALUE: TypeAdapter[JsonValue] = TypeAdapter(JsonValue)
@dataclass(frozen=True)
class _PendingToolCall:
    """In-flight ACP tool call held as a live draft until its completion arrives."""

    item_id: NativeItemId
    call: ToolCall
    start: ToolStartTranscript
def _tool_arguments(raw_input: object) -> dict[str, JsonValue]:
    if isinstance(raw_input, dict):
        return _JSON_DICT.validate_python({str(key): value for key, value in raw_input.items()})
    if raw_input in (None, ""):
        return {}
    return {"input": _JSON_VALUE.validate_python(raw_input)}
class _StreamedTextBuffer(ABC):
    """Nominal state for a streamed thinking or assistant text item."""

    @property
    @abstractmethod
    def has_content(self) -> bool: ...

    @abstractmethod
    def append(self, text: str) -> _ActiveTextBuffer: ...

    @abstractmethod
    def item_and_timestamp(self) -> tuple[NativeItemId, float]: ...

    @abstractmethod
    def flush_with(self, emit: Callable[[NativeItemId, float, str], None]) -> _IdleTextBuffer: ...
class _IdleTextBuffer(_StreamedTextBuffer):
    """No streamed text item is currently open."""

    @property
    def has_content(self) -> bool:
        return False

    def append(self, text: str) -> _ActiveTextBuffer:
        return _ActiveTextBuffer(
            item_id=NativeItemId.fresh(),
            started_at=time.time(),
            parts=[text],
        )

    def item_and_timestamp(self) -> tuple[NativeItemId, float]:
        return NativeItemId.fresh(), time.time()

    def flush_with(self, emit: Callable[[NativeItemId, float, str], None]) -> _IdleTextBuffer:
        del emit
        return self
@dataclass
class _ActiveTextBuffer(_StreamedTextBuffer):
    """Accumulated chunks for one in-progress thinking or assistant item."""

    item_id: NativeItemId
    started_at: float
    parts: list[str]

    @property
    def has_content(self) -> bool:
        return bool(self.parts)

    @property
    def text(self) -> str:
        return "".join(self.parts)

    def append(self, text: str) -> _ActiveTextBuffer:
        self.parts.append(text)
        return self

    def item_and_timestamp(self) -> tuple[NativeItemId, float]:
        return self.item_id, self.started_at

    def flush_with(self, emit: Callable[[NativeItemId, float, str], None]) -> _IdleTextBuffer:
        body = self.text
        if body.strip():
            emit(self.item_id, self.started_at, body)
        return _IDLE_BUFFER
_IDLE_BUFFER = _IdleTextBuffer()
@dataclass
class ExternalTurnTranscriptSink(TurnTranscriptSink):
    """Writes one Antigravity ACP turn's live drafts and items to ``ExternalTranscript``."""

    transcript: ExternalTranscript
    turn_id: NativeTurnId
    opening: tuple[MessageReference, ...]
    _opened: bool = False
    _thinking: _StreamedTextBuffer = _IDLE_BUFFER
    _reply: _StreamedTextBuffer = _IDLE_BUFFER
    _last_draft_at: float = 0.0
    _tool_calls: dict[ToolCallId, _PendingToolCall] = field(default_factory=dict)

    @classmethod
    def for_turn(
        cls,
        root: Path,
        incarnation: ThreadIncarnation,
        turn_id: TurnId,
        opening: tuple[MessageReference, ...],
    ) -> ExternalTurnTranscriptSink:
        return cls(
            transcript=ExternalTranscript(root, incarnation),
            turn_id=NativeTurnId(str(turn_id)),
            opening=opening,
        )

    def _ensure_opened(self) -> None:
        if self._opened:
            return
        self._opened = True
        if self.opening:
            self.transcript.delivered(self.turn_id, self.opening)

    def _emit_thinking(self, item_id: NativeItemId, started_at: float, text: str) -> None:
        self._ensure_opened()
        self.transcript.finish(
            turn_id=self.turn_id,
            item_id=item_id,
            events=(ThinkingTranscript.at(text, item_id, started_at),),
        )

    def _flush_thinking(self) -> None:
        self._thinking = self._thinking.flush_with(self._emit_thinking)

    def _publish_reply_draft(self, item_id: NativeItemId, started_at: float, body: str) -> None:
        self._ensure_opened()
        self.transcript.draft(
            turn_id=self.turn_id,
            item_id=item_id,
            events=(AssistantTranscript.at(body, item_id, started_at),),
        )

    def _record_tool_start(self, event: events.ToolStart) -> None:
        self._flush_thinking()
        self._ensure_opened()
        arguments = _tool_arguments(event.args)
        call = CliToolArguments.decode(
            ToolCall(id=event.id, name=event.name, arguments=arguments),
            arguments,
        )
        item_id = NativeItemId(f"acp-tool-{event.id}")
        start_event = call.started(item_id, time.time())
        self._tool_calls[event.id] = _PendingToolCall(item_id, call, start_event)
        self.transcript.draft(
            turn_id=self.turn_id,
            item_id=item_id,
            events=(start_event,),
        )

    def _record_tool_end(self, event: events.ToolEnd) -> None:
        self._flush_thinking()
        self._ensure_opened()
        now = time.time()
        if event.id in self._tool_calls:
            pending = self._tool_calls.pop(event.id)
            item_id = pending.item_id
            committed: tuple[TranscriptEvent, ...] = (
                pending.start,
                pending.call.ended(event.output or "", event.ok, item_id, now),
            )
        else:
            item_id = NativeItemId(f"acp-tool-{event.id}")
            call = ToolCall(id=event.id, name=event.name, arguments={})
            committed = (call.ended(event.output or "", event.ok, item_id, now),)
        self.transcript.finish(
            turn_id=self.turn_id,
            item_id=item_id,
            events=committed,
        )
        if self._tool_calls:
            remaining = next(iter(self._tool_calls.values()))
            self.transcript.draft(
                turn_id=self.turn_id,
                item_id=remaining.item_id,
                events=(remaining.start,),
            )

    def _record_user_input(self, text: str, native_id: InputId) -> None:
        self._flush_thinking()
        self._ensure_opened()
        item_id = NativeItemId(f"acp-user-{native_id}")
        event = UserTranscript(
            text, position=item_id, timestamp=time.time(),
        ).with_native_input(ReportedInputId(native_id))
        self.transcript.finish(
            turn_id=self.turn_id,
            item_id=item_id,
            events=(event,),
        )

    def _record_delivered(self, references: tuple[MessageReference, ...]) -> None:
        self._opened = True
        self.transcript.delivered(self.turn_id, references)

    async def on_user_input(self, text: str, native_id: InputId) -> None:
        if not text.strip():
            return
        await CoordinationWork.run_worker(partial(self._record_user_input, text, native_id))

    async def on_delivered(self, references: tuple[MessageReference, ...]) -> None:
        if not references:
            return
        await CoordinationWork.run_worker(partial(self._record_delivered, references))

    async def on_thinking(self, text: str) -> None:
        if not text:
            return
        self._thinking = self._thinking.append(text)

    async def on_chunk(self, text: str) -> None:
        if not text:
            return
        if self._thinking.has_content:
            await CoordinationWork.run_worker(self._flush_thinking)
        active = self._reply.append(text)
        self._reply = active
        now = time.monotonic()
        due = (
            self._last_draft_at == 0.0 or now - self._last_draft_at >= _DRAFT_FLUSH_INTERVAL_SECONDS
        )
        body = active.text
        if due and body.strip():
            self._last_draft_at = now
            await CoordinationWork.run_worker(
                partial(self._publish_reply_draft, active.item_id, active.started_at, body)
            )

    async def on_tool_start(self, event: events.ToolStart) -> None:
        await CoordinationWork.run_worker(partial(self._record_tool_start, event))

    async def on_tool_end(self, event: events.ToolEnd) -> None:
        await CoordinationWork.run_worker(partial(self._record_tool_end, event))

    def _emit_assistant(
        self,
        item_id: NativeItemId,
        started_at: float,
        body: str,
        published: tuple[MessageReference, ...],
    ) -> None:
        self._ensure_opened()
        event = AssistantTranscript.at(body, item_id, started_at)
        if published:
            event = event.with_publications(published)
        self.transcript.finish(
            turn_id=self.turn_id,
            item_id=item_id,
            events=(event,),
        )

    def on_committed_progress(
        self,
        text: str,
        published: tuple[MessageReference, ...],
    ) -> None:
        self._flush_thinking()
        item_id, started_at = self._reply.item_and_timestamp()
        self._reply = _IDLE_BUFFER
        self._last_draft_at = 0.0
        if text.strip():
            self._emit_assistant(item_id, started_at, text, published)

    def discard_reply(self) -> None:
        self._flush_thinking()
        if not self._reply.has_content:
            return
        item_id, _ = self._reply.item_and_timestamp()
        self._reply = _IDLE_BUFFER
        self._last_draft_at = 0.0
        if self._opened:
            self.transcript.finish(
                turn_id=self.turn_id,
                item_id=item_id,
                events=(),
            )

    def on_finish(self, published: tuple[MessageReference, ...]) -> None:
        self._flush_thinking()
        self._reply = self._reply.flush_with(
            lambda item_id, started_at, body: self._emit_assistant(
                item_id, started_at, body, published
            )
        )
        self._last_draft_at = 0.0
        self._tool_calls.clear()
        if self._opened:
            self.transcript.finish_replies(self.turn_id)
            self.transcript.end_turn()

    def on_abort(self) -> None:
        self._flush_thinking()
        self._reply = _IDLE_BUFFER
        self._last_draft_at = 0.0
        self._tool_calls.clear()
        if self._opened:
            self.transcript.finish_replies(self.turn_id)
            self.transcript.end_turn()


DEFAULT_ANTIGRAVITY_HOME: Path = Path(".gemini/antigravity-cli")
logger = logging.getLogger(__name__)
class AntigravityConversationId(NominalText):
    """Nominal identifier for one Antigravity conversation database on disk."""
class AntigravityConversationIdText(NominalSpelling[AntigravityConversationId]):
    spelling = re.compile(r"\S{1,4096}")
class TranscriptModelLineWire(AcpWireModel):
    """Minimal schema for reading the latest model name from `transcript.jsonl`."""

    model: str = ""
class AcpSessionUpdateParamsWire(AcpWireModel):
    """Parameters of an ACP `session/update` notification."""

    session_key: str = Field(default="", alias="sessionId")
    update: dict[str, JsonValue] = Field(default_factory=dict)
@dataclass(frozen=True)
class AcpQueuedUpdate(AcpQueueItem):
    update: AntigravityAcpUpdate

    def frames(self) -> tuple[AcpPromptFrame, ...]:
        return (AcpUpdateFrame(self.update),)
class SessionUpdateNotificationMethod(AcpNotificationMethod, declared_name="session/update"):
    @classmethod
    def deliver(
        cls,
        params: Mapping[str, JsonValue],
        session_queues: Mapping[AcpSessionId, Queue[AcpQueueItem]],
    ) -> None:
        parsed = AcpSessionUpdateParamsWire.model_validate(params)
        if not parsed.session_key:
            return
        sid = AcpSessionId(parsed.session_key)
        if sid in session_queues:
            session_queues[sid].put_nowait(
                AcpQueuedUpdate(AntigravityAcpUpdate.decode_wire(parsed.update))
            )
@dataclass(frozen=True)
class AntigravitySessionStorage:
    """Single owner of one Antigravity conversation's durable files on disk."""

    root: Path
    conversation_id: AntigravityConversationId

    TRANSIENT_BRAIN_NAMES: ClassVar[frozenset[str]] = frozenset(
        {
            ".agy-thread.json",
            ".agy-goal-cursor.json",
        }
    )
    TRANSIENT_BRAIN_SUFFIXES: ClassVar[tuple[str, ...]] = (".agy-checkpoint.json",)

    @classmethod
    def default_root(cls) -> Path:
        return Path.home() / DEFAULT_ANTIGRAVITY_HOME

    @classmethod
    def root_for_home(cls, home: Path) -> Path:
        return home / DEFAULT_ANTIGRAVITY_HOME

    @classmethod
    def for_id(cls, conversation_id: AntigravityConversationId) -> Self:
        return cls(root=cls.default_root(), conversation_id=conversation_id)

    @classmethod
    def for_home(cls, conversation_id: AntigravityConversationId, home: Path) -> Self:
        return cls(root=cls.root_for_home(home), conversation_id=conversation_id)

    @classmethod
    def from_db_path(cls, db_path: Path) -> Self:
        resolved = db_path.expanduser().resolve()
        conv = AntigravityConversationId(resolved.stem)
        parent = resolved.parent
        candidate = parent.parent
        if candidate / "conversations" / f"{conv}.db" == resolved:
            return cls(root=candidate, conversation_id=conv)
        return cls(root=parent, conversation_id=conv)

    @property
    def db_path(self) -> Path:
        return self.root / "conversations" / f"{self.conversation_id}.db"

    @property
    def annotations_path(self) -> Path:
        return self.root / "annotations" / f"{self.conversation_id}.pbtxt"

    @property
    def brain_dir(self) -> Path:
        return self.root / "brain" / str(self.conversation_id)

    @property
    def transcript_path(self) -> Path:
        logs = self.brain_dir / ".system_generated/logs"
        full = logs / "transcript_full.jsonl"
        return full if full.is_file() else logs / "transcript.jsonl"

    @property
    def exists(self) -> bool:
        return self.db_path.is_file()

    def last_written(self) -> float:
        mtimes = [
            path.stat().st_mtime for path in (self.db_path, self.transcript_path) if path.is_file()
        ]
        return max(mtimes, default=0.0)

    def latest_reported_model(self) -> str:
        """Read the newest model reported in `transcript.jsonl` without loading `cli_bridges`."""
        path = self.transcript_path
        if not path.is_file():
            return ""
        size = path.stat().st_size
        with path.open("rb") as stream:
            stream.seek(max(0, size - 256 * 1024))
            lines = stream.read().splitlines()
        for raw in reversed(lines):
            try:
                record = TranscriptModelLineWire.model_validate_json(raw)
            except ValidationError:
                continue
            model = record.model.strip()
            if model:
                return model
        return ""

    def _ignore_transient_brain(self, directory: str, names: list[str]) -> set[str]:
        del directory
        return {
            name
            for name in names
            if name in self.TRANSIENT_BRAIN_NAMES
            or any(name.endswith(suffix) for suffix in self.TRANSIENT_BRAIN_SUFFIXES)
        }

    def clone_to(self, child_id: AntigravityConversationId) -> AntigravitySessionStorage:
        """Atomically fork this conversation into ``child_id`` with a fresh trajectory identity.

        Uses SQLite's online ``backup()`` API so live WAL-mode conversations fork losslessly
        without pausing the parent session, then rewrites ``trajectory_meta`` so Antigravity's
        ``session/load`` and ``session/resume`` bind the child under ``child_id``.
        """
        if not self.exists:
            raise FileNotFoundError(f"Antigravity conversation database not found: {self.db_path}")
        child = AntigravitySessionStorage(root=self.root, conversation_id=child_id)
        child.db_path.parent.mkdir(parents=True, exist_ok=True)
        child.annotations_path.parent.mkdir(parents=True, exist_ok=True)
        child.brain_dir.parent.mkdir(parents=True, exist_ok=True)
        temp_db = child.db_path.with_suffix(".db.forking")
        try:
            src_conn = DEFAULT_STORE_CONTENTION.reader(f"file:{self.db_path}?mode=ro")
            dst_conn = DEFAULT_STORE_CONTENTION.writer(temp_db)
            try:
                src_conn.backup(dst_conn)
                new_trajectory = str(uuid.uuid4())
                dst_conn.execute(
                    "UPDATE trajectory_meta SET trajectory_id = ?, cascade_id = ?",
                    (new_trajectory, str(child_id)),
                )
                dst_conn.commit()
            finally:
                dst_conn.close()
                src_conn.close()
            os.replace(temp_db, child.db_path)
        except BaseException:
            temp_db.unlink(missing_ok=True)
            raise
        if self.annotations_path.is_file():
            AtomicFile(child.annotations_path).write_bytes(self.annotations_path.read_bytes())
        if self.brain_dir.is_dir():
            shutil.copytree(
                self.brain_dir,
                child.brain_dir,
                ignore=self._ignore_transient_brain,
                dirs_exist_ok=True,
            )
        return child
@dataclass(frozen=True)
class AntigravitySessionFiles(SessionFiles):
    """Lifecycle-owned storage files for one Antigravity conversation."""

    storage: AntigravitySessionStorage
    session: Path
    members: tuple[Path, ...]

    @classmethod
    def for_storage(cls, storage: AntigravitySessionStorage) -> Self:
        db = storage.db_path
        lock = db.with_suffix(".db.lock")
        return cls(
            storage=storage,
            session=db,
            members=(
                db,
                Path(f"{db}-wal"),
                Path(f"{db}-shm"),
                lock,
                storage.annotations_path,
            ),
        )

    @property
    def writer_lock(self) -> Path:
        return self.session.with_suffix(".db.lock")

    def delete(self) -> int:
        freed = super().delete()
        brain = self.storage.brain_dir
        if brain.is_dir():
            for entry in brain.rglob("*"):
                if entry.is_file() or entry.is_symlink():
                    freed += entry.lstat().st_size
            shutil.rmtree(brain)
            ProcessPlatform.current().sync_directory(brain.parent)
        return freed



class AntigravitySession(ServedRuntimeLocation, AntigravitySessionDeclaration):
    """On-disk Antigravity conversation database (``conversations/<uuid>.db``)."""

    @classmethod
    def fresh(cls) -> Self:
        storage = AntigravitySessionStorage.for_id(AntigravityConversationId(str(uuid.uuid4())))
        return cls(str(storage.db_path))

    @property
    def storage(self) -> AntigravitySessionStorage:
        return AntigravitySessionStorage.from_db_path(Path(self.path))

    def last_written(self) -> float:
        return self.storage.last_written()

    def history_harness(self):
        return AntigravityHarness

    def storage_files(self) -> tuple[AntigravitySessionFiles, ...]:
        return (AntigravitySessionFiles.for_storage(self.storage),)

    @property
    def saved_model(self) -> ThreadModel:
        observed = self.storage.latest_reported_model()
        if not observed:
            return UndeclaredModel()
        if "/" in observed:
            return DeclaredModel(observed)
        return DeclaredModel(f"antigravity/{observed}")


def _selected_model_name(*, provider: object = "", model_id: object = "") -> str:
    del provider
    return str(model_id)


class AcpBackendRunner(Protocol):
    comms: Comms | None


class AntigravityAcpBackend(
    ServedAgentBackend, AntigravityAcpBackendDeclaration
):
    """Antigravity over ACP: concurrent thread sessions multiplexed on one ``agy acp`` server."""

    location_type: ClassVar[type[RuntimeLocation]] = AntigravitySession
    event_kinds: ClassVar[frozenset[str]] = ANTIGRAVITY_ACP_EVENT_KINDS
    REPLY_QUIET_SECONDS: ClassVar[float] = 15.0

    @classmethod
    def acknowledge_turn_inputs(
        cls,
        acknowledger: TurnInputAcknowledger,
        thread,
        origins: tuple[Message, ...],
    ) -> None:
        acknowledger.acknowledge_direct_turn_inputs(
            thread,
            origins,
            bridge=AntigravityAcpSession,
        )

    @classmethod
    def ignore_turn_inputs(
        cls,
        acknowledger: TurnInputAcknowledger,
        thread,
        origins: tuple[Message, ...],
    ) -> None:
        acknowledger.ignore_direct_turn_inputs(
            thread,
            origins,
            bridge=AntigravityAcpSession,
        )

    @classmethod
    def turn_transcript_sink(
        cls,
        root: Path,
        incarnation: ThreadIncarnation,
        turn_id: TurnId,
        opening: tuple[MessageReference, ...],
    ) -> TurnTranscriptSink:
        return ExternalTurnTranscriptSink.for_turn(root, incarnation, turn_id, opening)

    def __init__(
        self,
        process: AntigravityAcpProcess,
        *,
        comms: Comms | None = None,
        runner: AcpBackendRunner | None = None,
        account: ProviderAccount = DEFAULT_PROVIDER_ACCOUNT,
    ) -> None:
        self._process = process
        self._comms = comms
        self._runner = runner
        self._account = account
        self._acp_session: AcpSessionSelection = NoAcpSessionId()
        self._applied_model: str = ""
        self._applied_thinking: str = ""
        self._activity_observer: AntigravityActivityObserver | None = None
        self._lock = asyncio.Lock()

    def _bound_sessions(self) -> tuple[AcpSessionId, ...]:
        empty: tuple[AcpSessionId, ...] = ()
        return self._acp_session.selected(empty, lambda sid: (sid,))

    @classmethod
    def for_worker(cls, runner: AcpBackendRunner, session_id: AcpSessionId) -> Self:
        del session_id
        return cls(
            for_runner(runner, account=DEFAULT_PROVIDER_ACCOUNT),
            comms=runner.comms,
            runner=runner,
            account=DEFAULT_PROVIDER_ACCOUNT,
        )

    def _resolved_account(self, thread) -> ProviderAccount:
        if self._comms is None:
            return self._account
        project = Path(thread.worktree) if thread.worktree else self._comms.root
        return AgentSettings.at(self._comms.root).cli_model_for(
            AntigravityModelSettings,
            ThreadSettingsScope(project.name, thread.name),
        ).account

    @classmethod
    def new_location(cls, root: Path, worktree: Path) -> AntigravitySession:
        del root, worktree
        return AntigravitySession.fresh()

    @classmethod
    async def fork(
        cls,
        parent,
        launcher: str,
        runtime: LaunchRuntime,
        root: Path,
    ) -> AntigravitySession:
        del launcher, runtime, root
        source = AntigravitySessionStorage.from_db_path(Path(parent.runtime.path))
        cloned = await asyncio.to_thread(
            source.clone_to, AntigravityConversationId(str(uuid.uuid4()))
        )
        return AntigravitySession(str(cloned.db_path))

    @property
    def runtime_process(self) -> ProcessState:
        return self._process.state.identity

    def _remember_applied(self, state: AcpTurnStreamState) -> None:
        if state.current_model:
            self._applied_model = state.current_model
        if state.thought_level:
            self._applied_thinking = state.thought_level

    async def _ensure_acp_session(
        self,
        thread,
        *,
        worktree: Path,
    ) -> tuple[AcpSessionId, bool, Path]:
        wanted_account = self._resolved_account(thread)
        if wanted_account != self._account and self._runner is not None:
            for sid in self._bound_sessions():
                await self._process.close_session(sid)
            self._acp_session = NoAcpSessionId()
            self._applied_model = ""
            self._applied_thinking = ""
            self._account = wanted_account
            self._process = for_runner(self._runner, account=wanted_account)
        storage = AntigravitySessionStorage.from_db_path(Path(thread.writable_runtime.path))
        bound_sessions = self._bound_sessions()
        if bound_sessions and self._process.state.alive:
            return bound_sessions[0], False, storage.db_path
        if storage.exists:
            descriptor = await self._process.resume_session(
                AcpSessionId(str(storage.conversation_id)), worktree
            )
            self._acp_session = descriptor.session_id
            self._applied_model = descriptor.current_model
            self._applied_thinking = descriptor.thought_level
            return descriptor.session_id, False, storage.db_path
        descriptor = await self._process.new_session(worktree)
        self._acp_session = descriptor.session_id
        self._applied_model = descriptor.current_model
        self._applied_thinking = descriptor.thought_level
        actual = AntigravitySessionStorage(
            root=storage.root,
            conversation_id=AntigravityConversationId(str(descriptor.session_id)),
        )
        return descriptor.session_id, True, actual.db_path

    async def _sync_configuration(self, session_id: AcpSessionId, thread) -> None:
        if thread.backend.served() is not AntigravityAcpBackend:
            raise RelationViolationError(
                f"Thread {thread.name!r} uses backend {thread.backend.declared_name!r}, "
                "not antigravity_acp; restart owner on its configured backend."
            )
        wanted_model = thread.model.set_model(_selected_model_name)
        if wanted_model and wanted_model != self._applied_model:
            await self._process.set_config_option(session_id, AcpConfigKey("model"), wanted_model)
            self._applied_model = wanted_model
        wanted_thinking = thread.thinking_level.wire_value()
        if wanted_thinking and wanted_thinking != self._applied_thinking:
            await self._process.set_config_option(
                session_id, AcpConfigKey("thought_level"), wanted_thinking
            )
            self._applied_thinking = wanted_thinking

    def _ensure_activity_observer(
        self, thread, session_id: AcpSessionId
    ) -> AntigravityActivityObserver | None:
        if self._comms is None:
            return None
        current = self._activity_observer
        if current is not None and not current._closed and current.parent_thread == thread.name:
            current.ensure_running()
            return current
        parent_transcript = resolve_parent_transcript(str(session_id))
        if parent_transcript is None:
            return None
        observer = AntigravityActivityObserver(
            comms=self._comms,
            parent_thread=thread.name,
            incarnation=thread.incarnation,
            parent_transcript=parent_transcript,
            host_process=self._process.state.require_identity(),
        )
        observer.ensure_running()
        self._activity_observer = observer
        return observer

    async def run_turn(
        self,
        thread,
        content: TurnInputContent,
        delivery: DirectTurnDelivery,
    ) -> AsyncIterator[AgentEvent]:
        async with self._lock:
            native_input_id = InputId.mint()
            with delivery.send_boundary.send_original(native_input_id, content.text) as outcome:
                refusal = outcome.run_direct(
                    on_granted=lambda: (
                        delivery.input_start.original(native_input_id, content.text),
                        "",
                    )[1],
                    on_denied=lambda reason: reason,
                )
            if refusal:
                yield events.Done(text=refusal, ok=False)
                return
            yield events.PromptAccepted()
            for started_event in delivery.input_start.started_events:
                yield started_event

            try:
                reply_quiet_seconds = self.REPLY_QUIET_SECONDS
                if self._comms is not None:
                    execution = AgentSettings.at(self._comms.root).execution_for(
                        ThreadSettingsScope(thread.project_path.name, thread.name)
                    )
                    self._process.set_rpc_timeout(execution.resolved_antigravity_rpc_timeout())
                    reply_quiet_seconds = execution.resolved_antigravity_reply_quiet()
                session_id, created, db_path = await self._ensure_acp_session(
                    thread,
                    worktree=Path(delivery.worktree),
                )
                if created:
                    yield AgentInfo(
                        model=thread.model,
                        thinking_level=thread.thinking_level,
                        session_file=ReportedNativeSessionPath(str(db_path)),
                    )
                await self._sync_configuration(session_id, thread)
                observer = self._ensure_activity_observer(thread, session_id)
                tool_titles: dict[str, str] = {}
                last_context_used = 0
                state = AcpTurnStreamState(
                    current_model=self._applied_model,
                    thought_level=self._applied_thinking,
                )
                last_phase: TurnPhase = state.phase
                yield NativePhaseChanged(last_phase, self._process.state.require_identity())
                live = await self._process.open_prompt(
                    session_id, content.acp_prompt_blocks()
                )
                inbox_task: asyncio.Task[TurnInboxItem] = asyncio.create_task(delivery.inbox.get())
                frames_task: asyncio.Task[tuple[AcpPromptFrame, ...]] = asyncio.create_task(
                    live.next_frames()
                )
                loop = asyncio.get_running_loop()
                last_activity = loop.time()
                try:
                    while True:
                        wait_timeout = (
                            max(0.0, reply_quiet_seconds - (loop.time() - last_activity))
                            if state.has_quiet_transition
                            else None
                        )
                        done, _ = await asyncio.wait(
                            {frames_task, inbox_task},
                            timeout=wait_timeout,
                            return_when=asyncio.FIRST_COMPLETED,
                        )
                        if not done:
                            for event in state.observe_quiet_silence():
                                yield event
                            if state.phase != last_phase:
                                last_phase = state.phase
                                yield NativePhaseChanged(
                                    last_phase, self._process.state.require_identity()
                                )
                            continue
                        if inbox_task in done:
                            last_activity = loop.time()
                            item = inbox_task.result()
                            for event in item.apply_to_acp_turn(
                                inbox=delivery.inbox,
                                steer=live.steer,
                                send_boundary=delivery.send_boundary,
                                input_start=delivery.input_start,
                            ):
                                state.phase = event.phase_after_acp_inbox(state.phase)
                                yield event
                            if state.phase != last_phase:
                                last_phase = state.phase
                                yield NativePhaseChanged(
                                    last_phase, self._process.state.require_identity()
                                )
                            inbox_task = asyncio.create_task(delivery.inbox.get())
                        if frames_task in done:
                            last_activity = loop.time()
                            batch = frames_task.result()
                            if not batch:
                                break
                            for frame in batch:
                                for event in frame.apply(state, self._remember_applied):
                                    last_context_used = event.observe_context_used(last_context_used)
                                    if observer is not None:
                                        event.record_tool_observation(
                                            tool_titles, observer.observe_tool_output
                                        )
                                    yield event
                                if state.phase != last_phase:
                                    last_phase = state.phase
                                    yield NativePhaseChanged(
                                        last_phase, self._process.state.require_identity()
                                    )
                            frames_task = asyncio.create_task(live.next_frames())
                except asyncio.CancelledError:
                    await live.cancel_and_close()
                    raise
                finally:
                    for pending_task in (inbox_task, frames_task):
                        if not pending_task.done():
                            pending_task.cancel()
                            with suppress(asyncio.CancelledError):
                                await pending_task
                    live.close()
                identity = self._process.state.require_identity()
                if self.exceeds_compaction_limit(last_context_used):
                    await self._compact_session(session_id)
                yield NativePhaseChanged(SettlingStatsPhase(), identity)
                yield events.StreamSettled()
                for event in AcpReply.read(state.full_text).done():
                    yield event
            except (AcpRpcError, ConnectionError, TimeoutError) as error:
                message = str(error)
                yield events.Error(text=message)
                yield events.Done(text=message, ok=False, failure=BackendFailed(message))

    async def abort[Result](self, owner: asyncio.Task[Result]) -> None:
        del owner
        for active in self._bound_sessions():
            with suppress(AcpRpcError):
                await self._process.cancel(active)

    async def close_idle(self) -> None:
        async with self._lock:
            observer = self._activity_observer
            self._activity_observer = None
            if observer is not None:
                await observer.close()
            bound_sessions = self._bound_sessions()
            self._acp_session = NoAcpSessionId()
            self._applied_model = ""
            self._applied_thinking = ""
            for active in bound_sessions:
                await self._process.close_session(active)

    async def _compact_session(
        self, session_id: AcpSessionId, instructions: str = ""
    ) -> CompactionOutcome:
        try:
            prompt_text = f"/compact {instructions}" if instructions else "/compact"
            state = AcpTurnStreamState()
            async for frame in self._process.prompt(
                session_id,
                [{"type": "text", "text": prompt_text}],
            ):
                for _ in frame.apply(state, self._remember_applied):
                    pass
            return PlacedCompaction(
                summary=state.full_text or "Compacted via Antigravity ACP",
                tokens_before=UnreportedCount(),
            )
        except (AcpRpcError, ConnectionError, TimeoutError) as error:
            return FailedCompaction(str(error))

    async def compact(self, thread, instructions: object = "") -> CompactionOutcome:
        async with self._lock:
            try:
                session_id, _, _ = await self._ensure_acp_session(
                    thread,
                    worktree=thread.worktree.path,
                )
            except (AcpRpcError, ConnectionError, TimeoutError) as error:
                return FailedCompaction(str(error))
            extra = instructions.strip() if isinstance(instructions, str) else ""
            return await self._compact_session(session_id, extra)


AntigravityAcpBackend.require_event_family(AntigravityAcpUpdate)
