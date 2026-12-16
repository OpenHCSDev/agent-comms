"""Shared multiplexed Antigravity ACP runtime and WAL-safe on-disk session storage.

One ``agy acp --dangerously-skip-permissions`` process serves every Antigravity thread
inside a worker concurrently by demuxing JSON-RPC responses by request ``id`` and
``session/update`` notifications by ``params.sessionId``. Session history lives in
Antigravity's native SQLite + annotations + brain directories under
``~/.gemini/antigravity-cli``, enabling atomic lossless forks via SQLite backup and
``trajectory_meta`` identity reassignment.
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import sqlite3
import uuid
from asyncio import Queue
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar, Self

from pydantic import Field, JsonValue, ValidationError

from agent_comms.execution.antigravity_acp_process import AcpNotificationMethod, AcpQueueItem
from agent_comms.execution.antigravity_acp_events import (
    AcpPromptFrame,
    AcpUpdateFrame,
    AntigravityAcpUpdate,
)
from agent_comms.execution.process_platform import ProcessPlatform
from agent_comms.installer.model_listing import AcpWireModel
from agent_comms.execution.native_session_files import SessionFiles
from agent_comms.nominal.field_codec import AcpSessionId, NominalSpelling, NominalText
from agent_comms.storage.store_files import AtomicFile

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
            src_conn = sqlite3.connect(f"file:{self.db_path}?mode=ro", uri=True)
            dst_conn = sqlite3.connect(temp_db)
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
