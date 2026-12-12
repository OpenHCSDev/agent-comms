"""Native transcript resources and bus-owned input proofs."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
from abc import abstractmethod
from collections.abc import AsyncIterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from dataclasses import dataclass, fields
from functools import partial
from pathlib import Path
from typing import Annotated, ClassVar, Self

from metaclass_registry.declared_family import DeclaredFamily, UnknownFamilyMember

from agent_comms.nominal.async_types import UnitFuture
from agent_comms.errors import RelationViolationError
from agent_comms.execution.process_identity import ProcessPlatform, ProcessIdentity
from agent_comms.execution.native_arguments import SelectedModel
from agent_comms.execution.native_failures import NativePiUnavailable
from agent_comms.execution.native_input_proof import NativeInputProof
from agent_comms.execution.native_session_reopen import NativeSessionIdentity
from agent_comms.execution.participant_identity import ParticipantIdentity
from agent_comms.execution.pi_counts import PiCount
from agent_comms.execution.session_revision import ObservedSessionFiles
from agent_comms.nominal.field_codec import FieldCodec, JsonValue, NullMember, WireName
from agent_comms.storage.locked_store import DurableFile, PatternFile
from agent_comms.storage.private_path import PrivateDirectoryRole, PrivateFileRole, TrustedAncestorRole
from agent_comms.storage.store_files import AtomicFile
from agent_comms_hooks.process_claim import ProcessSingleton


class SessionFiles:
    """Declared session members share reference checks and deletion lifecycle."""

    __slots__ = ()
    session: Path
    members: tuple[Path, ...]

    @property
    @abstractmethod
    def writer_lock(self) -> Path: ...

    @property
    def writer_claim(self) -> ProcessSingleton:
        """The one writer of this session, across processes."""
        return ProcessSingleton(self.writer_lock)

    @property
    def schema_paths(self) -> tuple[Path, ...]:
        return (self.session,)

    def present(self) -> tuple[Path, ...]:
        return tuple(path for path in self.members if path.exists() or path.is_symlink())

    def require_only_declared_sidecars(self) -> None:
        directory = self.session.parent
        if not directory.is_dir():
            return
        declared = {path.name for path in self.members}
        stray = sorted(
            entry.name
            for entry in os.scandir(directory)
            if (entry.name.startswith(self.session.name)
                or entry.name.startswith(f".{self.session.name}"))
            and entry.name not in declared
        )
        if stray:
            raise RelationViolationError(
                f"Saved session {self.session} has undeclared sidecars: {', '.join(stray)}"
            )

    def referencing_processes(self) -> tuple[int, ...]:
        """Processes holding a member open, or naming the session in argv or environment.

        Another user's process cannot be inspected; it also cannot open these
        owner-private files, so it is not counted.
        """
        return tuple(
            int(entry.name)
            for entry in os.scandir("/proc")
            if entry.name.isdigit() and self._referenced_by(int(entry.name))
        )

    def _referenced_by(self, pid: int) -> bool:
        members = {str(path) for path in self.members}
        needle = str(self.session)
        try:
            process = ProcessIdentity.capture(pid)
            if any(needle in argument for argument in process.arguments()):
                return True
            if any(needle in f"{name}={value}" for name, value in process.environment().items()):
                return True
            for descriptor in os.scandir(f"/proc/{pid}/fd"):
                try:
                    target = os.readlink(descriptor.path)
                except FileNotFoundError:
                    continue
                if target.removesuffix(" (deleted)") in members:
                    return True
        except (FileNotFoundError, ProcessLookupError, PermissionError):
            return False
        return False

    def require_unreferenced(self) -> None:
        self.require_only_declared_sidecars()
        if referencing := self.referencing_processes():
            raise RelationViolationError(
                f"Saved session {self.session} is referenced by processes {list(referencing)}"
            )

    def delete(self) -> int:
        """Unlink every member after proving no process references it; bytes freed."""
        self.require_unreferenced()
        freed = 0
        for path in self.present():
            freed += path.lstat().st_size
            path.unlink()
        if self.session.parent.is_dir():
            ProcessPlatform.current().sync_directory(self.session.parent)
        return freed


class NativeTranscriptFiles(SessionFiles):
    """Share native transcript/writer-lock lifetime without owning proof storage."""

    __slots__ = ()

    @asynccontextmanager
    async def accept_input(self) -> AsyncIterator[None]:
        """Keep later inputs queued until this session's current input settles.

        Acquire before reserving a NativeRuntimeInput. Its original queued wake
        assignments remain unchanged while the kernel waits, across processes.
        """
        descriptor = self.writer_claim.descriptor()
        # Lock waiters must not exhaust the workers the current input needs
        # to finish. This worker retires as soon as its kernel wait completes.
        waiter = ThreadPoolExecutor(max_workers=1, thread_name_prefix="session-input")
        acquisition = asyncio.get_running_loop().run_in_executor(
            waiter, self.writer_claim.wait, descriptor)
        waiter.shutdown(wait=False)
        try:
            await asyncio.shield(acquisition)
            yield
        finally:
            # Cancellation cannot close a descriptor still used by its waiter.
            if acquisition.done():
                self._close_input_writer(descriptor, acquisition)
            else:
                acquisition.add_done_callback(partial(self._close_input_writer, descriptor))

    @staticmethod
    def _close_input_writer(descriptor: int, acquisition: UnitFuture) -> None:
        try:
            acquisition.exception()
        finally:
            os.close(descriptor)

    @property
    def schema_paths(self) -> tuple[Path, ...]:
        return ()

    @property
    def writer_lock(self) -> Path:
        return self.session.with_name(f".{self.session.name}.agent-comms-writer.lock")

    @property
    def members(self) -> tuple[Path, ...]:
        return self.session, self.writer_lock


@dataclass(frozen=True, slots=True)
class NativeSessionLocks(NativeTranscriptFiles):
    """A transcript whose caller needs only its native writer lock."""

    session: Path

    @classmethod
    def of(cls, session_file: str) -> NativeSessionLocks:
        return cls(Path(session_file).resolve())


@dataclass(frozen=True, slots=True, kw_only=True)
class NativeSessionFiles(NativeSessionIdentity, NativeTranscriptFiles, ObservedSessionFiles):
    """Bind the existing saved identity to its bus and participant namespace."""

    root: Path
    owner: ParticipantIdentity

    @classmethod
    def for_identity(
        cls, identity: NativeSessionIdentity, *, root: Path, owner: ParticipantIdentity,
    ) -> Self:
        return cls(*(getattr(identity, declaration.name)
                     for declaration in fields(NativeSessionIdentity)), root=root, owner=owner)

    @staticmethod
    def require_private_directory(directory: Path) -> None:
        PrivateDirectoryRole.require_private_tree(directory, NativePiUnavailable)

    @classmethod
    def prepare_private_directory(cls, directory: Path) -> None:
        """Commit creation and re-sync the owner-private ancestor chain on reuse."""
        missing: list[Path] = []
        current = directory
        while True:
            try:
                current.lstat()
            except FileNotFoundError:
                missing.append(current)
                current = current.parent
            else:
                break
        try:
            for path in reversed(missing):
                path.mkdir(mode=0o700, exist_ok=True)
                cls.require_private_directory(path)
                ProcessPlatform.current().sync_directory(path.parent)
            cls.require_private_directory(directory)
            parent = directory.parent
            while True:
                ProcessPlatform.current().sync_directory(parent)
                if parent == parent.parent:
                    break
                try:
                    PrivateDirectoryRole.require(
                        parent.lstat(), RelationViolationError("Native Pi parent must be owner-only"))
                except RelationViolationError:
                    break
                parent = parent.parent
        except OSError as error:
            raise NativePiUnavailable("Native Pi session directory could not be committed") from error

    @property
    def session(self) -> Path:
        return self.path

    @property
    def input_proof(self) -> Path:
        # Native IDs are opaque header data, not trusted path components. Hashing
        # keeps the key stable across transcript moves and confined to one file.
        key = hashlib.sha256(self.session_id.encode()).hexdigest()
        return NativeInputProof.path_in(
            self.root, lookup=self.owner.lookup, name=key,
        )


class BusTranscriptFile(PatternFile):
    """A bus location holding saved native transcripts and their writer locks."""

    __slots__ = ()

    @classmethod
    def member_paths(cls, path: Path) -> frozenset[Path]:
        return super().member_paths(path) | frozenset(NativeSessionLocks(path).members)

    @classmethod
    def transient_paths(cls, path: Path) -> frozenset[Path]:
        return super().transient_paths(path) | frozenset((NativeSessionLocks(path).writer_lock,))

    @classmethod
    def files_in(cls, root: Path) -> frozenset[Path]:
        return super().files_in(root) | frozenset(
            root.glob(str(NativeSessionLocks(cls.pattern()).writer_lock)))


class PrivateSession(DurableFile, BusTranscriptFile):
    """A thread's own session, created fresh for it."""

    __slots__ = ()
    filename = "sessions/enrolled-{session_id}.jsonl"


class ForkedSession(DurableFile, BusTranscriptFile):
    """A fork's copy of its parent's history; the native fork names it in this directory."""

    __slots__ = ()
    filename = "sessions/{stamp}_{session_id}.jsonl"

    @classmethod
    def prepared_directory(cls, root: Path) -> Path:
        directory = (Path(root) / cls.pattern()).parent
        NativeSessionFiles.prepare_private_directory(directory)
        return directory


class CheckSession(DurableFile, BusTranscriptFile):
    """A check root's copy of one selected worker's history, under its record's slot."""

    __slots__ = ()
    filename = "native-sessions/{slot}/enrolled-{session_id}.jsonl"


@dataclass(frozen=True)
class PiCompactionSettings:
    enabled: bool
    reserve_tokens: Annotated[int, WireName("reserveTokens")]
    keep_recent_tokens: Annotated[int, WireName("keepRecentTokens")]

    def applied(self, model: SelectedModel, current: dict[str, object]) -> dict[str, object]:
        """Pi switches compaction on per session, but budgets tokens per provider/model."""
        overrides = FieldCodec.decode(
            dict[str, dict[str, JsonValue]], current.get("modelOverrides", {})
        )
        budget = FieldCodec.encode_record(self)
        enabled = budget.pop("enabled")
        selected = model.qualified
        overrides[selected] = {**overrides.get(selected, {}), **budget}
        # On an existing managed session, move its previously flat budget
        # under the selected model. Keep independently set Pi defaults.
        result = dict(current)
        if current.get("enabled") is enabled and budget.items() <= current.items():
            for name in budget:
                del result[name]
        return {**result, "enabled": enabled, "modelOverrides": overrides}


class FleetCompactionPolicy(DeclaredFamily, affix="CompactionPolicy"):
    """A selected model's managed-session compaction settings, declared for that model
    (provider/model) or for every model of one provider (provider)."""

    @classmethod
    def for_model(cls, model: SelectedModel) -> type[FleetCompactionPolicy]:
        for name in (model.qualified, model.provider):
            try:
                return cls.member_named(name)
            except UnknownFamilyMember:
                continue
        return NoFleetCompactionPolicy

    @classmethod
    @abstractmethod
    def settings(cls) -> PiCompactionSettings | None: ...


class NoFleetCompactionPolicy(NullMember, FleetCompactionPolicy, declared_name=None):
    """Models without a fleet override keep Pi's own settings."""

    @classmethod
    def settings(cls) -> None:
        return None


class ClmLocalCompactionPolicy(FleetCompactionPolicy, declared_name="clm-local"):
    """A context language model manages its own context: the reference harness it runs under
    (clm_reference.mjs) owns the budget, its nudges and rollback, so Pi must not decide to
    compact that context too. Pi's pre-response check measured the raw history, ran a
    compaction the CLM harness cancelled, and ended CLM's turn with 'no compaction could be
    prepared' at ~6.4k effective tokens (2026-11-20)."""

    @classmethod
    def settings(cls) -> PiCompactionSettings:
        return PiCompactionSettings(enabled=False, reserve_tokens=0, keep_recent_tokens=0)


class Gpt56SolCompactionPolicy(
    FleetCompactionPolicy, declared_name="openai-codex/gpt-5.6-sol"
):
    """Apply Tristan's 500k fleet limit to GPT-5.6 Sol sessions."""

    context_window: ClassVar[int] = 1_050_000
    compact_at: ClassVar[int] = 500_000
    keep_recent_tokens: ClassVar[int] = 20_000

    @classmethod
    def settings(cls) -> PiCompactionSettings:
        return PiCompactionSettings(
            enabled=True,
            reserve_tokens=cls.context_window - cls.compact_at,
            keep_recent_tokens=cls.keep_recent_tokens,
        )


class NativeModelConfiguration:
    """The selected Pi route's user-owned model overrides."""

    context_window_field = "contextWindow"

    @classmethod
    def read(cls, path: Path) -> dict[str, JsonValue]:
        try:
            current = json.loads(path.read_text()) if path.exists() else {}
        except (OSError, json.JSONDecodeError) as error:
            raise NativePiUnavailable("Native Pi model configuration is invalid") from error
        return FieldCodec.decode(dict[str, JsonValue], current)

    @staticmethod
    def object_at(parent: dict[str, JsonValue], key: str) -> dict[str, JsonValue]:
        """Decode an optional Pi object and keep its decoded value in the document."""
        value = FieldCodec.decode(dict[str, JsonValue], parent.get(key, {}))
        parent[key] = value
        return value

    @classmethod
    def override(
        cls, document: dict[str, JsonValue], model: SelectedModel,
    ) -> dict[str, JsonValue]:
        providers = cls.object_at(document, "providers")
        provider = cls.object_at(providers, model.provider)
        overrides = cls.object_at(provider, "modelOverrides")
        return cls.object_at(overrides, model.model)

    @classmethod
    def context_window(cls, path: Path, model: SelectedModel) -> PiCount:
        selected = cls.override(cls.read(path), model)
        return PiCount.from_wire(selected.get(cls.context_window_field))

    @classmethod
    def set_context_window(
        cls, path: Path, model: SelectedModel, context_window: int,
    ) -> bool:
        if context_window <= 0:
            raise ValueError("Maximum context must be a positive token count")
        current = cls.read(path)
        selected = cls.override(current, model)
        if selected.get(cls.context_window_field) == context_window:
            return False
        selected[cls.context_window_field] = context_window
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        AtomicFile(path, PrivateFileRole.permissions).write_text(
            json.dumps(current, indent=2, sort_keys=True) + "\n"
        )
        return True


class NativeAgentSettingsFileRole(PrivateFileRole):
    """Pi's owner-written settings file inside its private agent directory."""

    @classmethod
    def accepts_permissions(cls, observed: os.stat_result) -> bool:
        # Pi writes settings as 0644. The enclosing 0700 agent directory owns
        # privacy; the file itself must still refuse writes by another user.
        return not bool(observed.st_mode & 0o022)


class NativeAgentSettings(DurableFile, PatternFile):
    """Pi's SettingsManager writes this file in the session's private agent directory."""

    directory_name = ".native-pi-agent"
    filename = f"native-sessions/{{lookup}}/{directory_name}/settings.json"

    @classmethod
    def prepare_directory(cls, session_directory: Path, model: SelectedModel) -> Path:
        directory = session_directory / cls.directory_name
        NativeSessionFiles.prepare_private_directory(directory)
        cls.reconcile(directory, model)
        return directory

    @classmethod
    def reconcile(cls, directory: Path, model: SelectedModel) -> bool:
        """Merge the selected fleet policy without owning unrelated Pi settings."""
        policy = FleetCompactionPolicy.for_model(model).settings()
        if policy is None:
            return False
        path = directory / "settings.json"
        current = cls._read(path)
        existing = current.get("compaction", {})
        if type(existing) is not dict:
            raise NativePiUnavailable("Native Pi compaction settings must be a JSON object")
        updated = dict(current)
        updated["compaction"] = policy.applied(model, existing)
        if updated == current:
            return False
        AtomicFile(path, PrivateFileRole.permissions).write_text(
            json.dumps(updated, indent=2, sort_keys=True) + "\n"
        )
        return True

    @staticmethod
    def _read(path: Path) -> dict[str, object]:
        if not path.exists():
            return {}
        refusal = NativePiUnavailable("Native Pi settings must be one owner-private file")
        PrivateDirectoryRole.require(path.parent.lstat(), refusal)
        try:
            with NativeAgentSettingsFileRole.stream(path, refusal) as stream:
                settings = json.load(stream)
        except (OSError, json.JSONDecodeError) as error:
            raise refusal from error
        if type(settings) is not dict:
            raise NativePiUnavailable("Native Pi settings must be a JSON object")
        return settings


class RetainedNativeWriteMarker(DurableFile, PatternFile):
    """The retired PR48 writer left this after an uncertain write; retain its evidence."""

    filename = "sessions/{session}.pr48-writer.lock"
