"""Canonical locks and durable bytes through a real declared document store."""
from __future__ import annotations

import fcntl
import json
import multiprocessing
import os
import stat
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Annotated

import pytest

from agent_comms.cli_verbs.reconcile_stores import ReconcileStoresCliCommand
from agent_comms.coordination.errors import (
    ContendedRead,
    CoordinationReadUnavailable,
    StaleRevision,
)
from agent_comms.execution.child_process import Platform
from agent_comms.execution.pi_counts import PiCount
from agent_comms.execution.runtime_info import (
    AgentRuntimeInfo,
    RuntimeInfoDocument,
    RuntimeInfoStore,
)
from agent_comms.installer.upgrade import bus_files, carried
from agent_comms.messaging.bus import Bus
from python_introspect.nominal.field_codec import WireExclude
from agent_comms.registry.registry_store import RegistryStore
from agent_comms.storage.file_observation import DocumentBytes, FileRevision, MissingFile
from agent_comms.storage.locked_store import (
    BusStoreFile,
    DocumentChange,
    LiveFilesRequest,
    LockedStore,
    RegistryFile,
    RootFile,
    SQLiteFile,
)
from agent_comms.storage.store_files import (
    DependentStateTier,
    ExclusiveLock,
    StoreGuard,
    StoreLockBusyError,
    StoreLockContention,
    _store_lock,
)


@pytest.mark.parametrize("existing", (False, True))
def test_document_bytes_captures_original_missing_or_existing_file(tmp_path, existing):
    path = tmp_path / "document" / "value.json"
    content = b'{"original":"bytes"}\n'
    if existing:
        path.parent.mkdir()
        path.write_bytes(content)
    captured = DocumentBytes.capture(path)
    if existing:
        assert captured == DocumentBytes(FileRevision.capture(path), content)
    else:
        assert captured == DocumentBytes(MissingFile(), b"")
        assert not path.exists() and not path.parent.exists()


@dataclass(frozen=True, slots=True)
class CountingRuntimeStore(RuntimeInfoStore, declared_name=None):
    decoded: list[object] = field(default_factory=list, compare=False)
    encoded: list[object] = field(default_factory=list, compare=False)

    def _encode(self, value):
        self.encoded.append(value)
        return super()._encode(value)

    def _decode_capture(self, source):
        self.decoded.append(source)
        return super()._decode_capture(source)


def test_conditional_replacement_reuses_only_its_captured_revision(tmp_path):
    store = CountingRuntimeStore(tmp_path / "retained.json")
    first = RuntimeInfoDocument({"first": observation("first")})
    second = RuntimeInfoDocument({"second": observation("second")})
    store.replace(first)
    assert store.read() == first
    captured = store.decoded[-1]
    assert store.encoded == [first]  # Ordinary reads do not encode.
    before = store.path.stat()
    store.replace_if_changed(first)
    assert store.encoded == [first, first]  # Published bytes, proposed value.
    store.replace_if_changed(first)
    assert store.encoded == [first, first, first]  # Published cut stays encoded.
    assert store.path.stat() == before
    assert store.decoded == [captured]
    store.replace_if_changed(second)
    assert store.encoded[-1:] == [second]  # One encoded source supplies comparison and write.
    assert len(store.encoded) == 4
    assert store.decoded == [captured]
    assert store.read() == second
    assert len(store.decoded) == 2

    # An independent writer and a saved older cut are distinct sources.
    older = DocumentBytes.capture(store.path)
    # Both writer instances report the actual decoder now owned by the captured source.
    CountingRuntimeStore(store.path, decoded=store.decoded).replace(first)
    assert store.read() == first
    assert len(store.decoded) == 3
    assert store.read_copied(older) == second
    assert store.read() == first
    assert len(store.decoded) == 4

    # A merge reads actual bytes, not a mutable value a prior reader changed.
    store.read().observations.clear()
    seen = []
    def merge(document):
        seen.append(document)
        return DocumentChange.to(second)
    store.update(merge)
    assert seen == [first]
    assert store.read() == second
    store.retire()
    missing = store.read()
    missing.observations["local"] = observation("local")
    assert store.read() == RuntimeInfoDocument()
    store.replace_if_changed(first)
    assert store.read() == first


@dataclass(frozen=True)
class TransientDocument:
    value: str = ""
    local: Annotated[str, WireExclude()] = "not persisted"


@dataclass(frozen=True, slots=True)
class TransientStore(LockedStore[TransientDocument], DependentStateTier, declared_name=None):
    record_type = TransientDocument

    def empty(self):
        return TransientDocument()


def test_replacement_input_is_not_the_decoded_published_value(tmp_path):
    store = TransientStore(tmp_path / "transient.json")
    supplied = TransientDocument("published", "only in the caller")
    store.replace_if_changed(supplied)
    assert store.read() == TransientDocument("published")
    assert store.read() != supplied


@pytest.mark.parametrize("replace_with_empty", (True, False))
def test_conditional_replace_ignores_reader_mutation(tmp_path: Path, replace_with_empty: bool) -> None:
    store = RuntimeInfoStore(tmp_path / "document.json")
    persisted = RuntimeInfoDocument({"first": AgentRuntimeInfo(thread="first", timestamp=1.0)})
    store.replace(persisted)
    store.read().observations.clear()
    before = DocumentBytes.capture(store.path)
    wanted = RuntimeInfoDocument() if replace_with_empty else persisted

    store.replace_if_changed(wanted)

    actual = store.read_copied(DocumentBytes.capture(store.path))
    assert actual == wanted
    if not replace_with_empty:
        assert DocumentBytes.capture(store.path) == before


def observation(thread="goal"):
    return AgentRuntimeInfo(thread=thread, timestamp=122.0, context_used=PiCount.from_wire(2))


def record(store, value):
    store.update(lambda document: DocumentChange.to(
        RuntimeInfoDocument({**document.observations, value.thread: value})
    ))


def clear(store, thread, *, timestamp=None):
    def change(document):
        current = document.observations.get(thread)
        if current is None or (timestamp is not None and current.timestamp != timestamp):
            return DocumentChange(document, False)
        return DocumentChange(RuntimeInfoDocument(
            {key: row for key, row in document.observations.items() if key != thread}
        ), True)

    return store.update(change)


def _hold_lock(path, mode, ready, release):
    with _store_lock(path, mode, StoreGuard.contention):
        ready.set()
        release.wait()


def _hold_store_write(owner, path, ready, release):
    with owner.write_guard(path):
        ready.set()
        release.wait()


def _record(path, start, prefix):
    if not start.wait(10):
        raise TimeoutError("writer was not started")
    for index in range(12):
        record(RuntimeInfoStore(path), observation(f"{prefix}-{index}"))


def _replace_captured_documents(root):
    RegistryStore(RegistryFile.path_in(root)).mark_historical()
    for name in ("first", "second"):
        record(RuntimeInfoStore(root / name), observation("successor"))


class RegistryWithConcurrentDecoder(RegistryStore, declared_name=None):
    """A real competing writer runs after capture and before any decoding."""

    def _decode_snapshot(self, source):
        with process(_replace_captured_documents, self.path.parent):
            pass
        return super()._decode_snapshot(source)



@dataclass(frozen=True, slots=True)
class RuntimeWithConcurrentDecoder(RuntimeInfoStore, declared_name=None):
    pending: list[str] = field(default_factory=lambda: ["concurrent"])

    def _decode_capture(self, source):
        if self.pending:
            name = self.pending.pop()
            ready = event()
            with process(_record, self.path, ready, name):
                ready.set()
        return super()._decode_capture(source)


class ImpatientRuntimeDecoder(RuntimeWithConcurrentDecoder, declared_name=None):
    contention = StoreLockContention(0)


def test_update_decodes_without_exclusion_and_never_applies_a_stale_change(tmp_path):
    path = tmp_path / "runtime_info.json"
    record(RuntimeInfoStore(path), observation("original"))
    store = RuntimeWithConcurrentDecoder(path)
    applied = []

    def change(document):
        applied.append(frozenset(document.observations))
        return DocumentChange.to(RuntimeInfoDocument({
            **document.observations, "local": observation("local"),
        }))

    store.update(change)
    expected = {"original", *(f"concurrent-{index}" for index in range(12))}
    assert applied == [frozenset(expected)]
    assert set(store.read().observations) == expected | {"local"}
    # Under #3367 change_current re-prepares under the acquired write lock instead of losing to busy writers.
    ImpatientRuntimeDecoder(path).update(change)
    assert len(applied) == 2


def _record_under_wire(path, ready):
    with _store_lock(path.parent / 'wire', ExclusiveLock(), StoreGuard.contention):
        store = RuntimeInfoStore(path)
        record(store, observation())
        assert store.read().observations == {"goal": observation()}
        assert clear(store, "goal", timestamp=122.0)
    ready.set()


@contextmanager
def process(target, *args):
    """The one bound on a worker: it finishes within 10 s of the block ending, and is
    terminated if the block fails. Holders wait for their release without a clock of their
    own, so a slow sibling spawn cannot make one let go mid-test."""
    child = multiprocessing.get_context("spawn").Process(target=target, args=args)
    child.start()
    try:
        yield child
        child.join(10)
        assert not child.is_alive(), "bounded worker did not finish"
        assert child.exitcode == 0
    finally:
        if child.is_alive():
            child.terminate()
            child.join(3)
        if child.is_alive():
            child.kill()
            child.join(3)
        child.close()


def event():
    return multiprocessing.get_context("spawn").Event()


def _writer_refused(path):
    with pytest.raises(BlockingIOError), _store_lock(path, ExclusiveLock(), StoreLockContention(0)):
        pytest.fail("writer entered during reader")


def assert_writer_excluded(path):
    """Probe another lock owner, not an illegal upgrade of the caller's read."""
    with process(_writer_refused, path):
        pass


def test_abstract_parent_refuses_and_a_concrete_adopter_reads(tmp_path):
    @dataclass(frozen=True, slots=True)
    class AbstractDocument(LockedStore[RuntimeInfoDocument]):
        pass

    for owner in (LockedStore, AbstractDocument):
        with pytest.raises(TypeError):
            owner(tmp_path / "document")
    assert RuntimeInfoStore(tmp_path / "document").read() == RuntimeInfoDocument()


def test_current_observation_persistence_and_noop(tmp_path):
    store = RuntimeInfoStore(tmp_path / "runtime_info.json")
    assert store.read() == RuntimeInfoDocument()
    assert not store.path.exists()
    assert not clear(store, "absent")
    assert not store.path.exists()
    record(store, observation())
    assert stat.S_IMODE(store.path.stat().st_mode) == 0o600
    assert store.read().observations == {"goal": observation()}
    before = store.path.stat()
    assert not clear(store, "goal", timestamp=999.0)
    assert store.path.stat() == before
    assert clear(store, "goal", timestamp=122.0)
    assert store.read() == RuntimeInfoDocument()


def test_each_transition_is_visible_before_the_next_while_writer_stays_excluded(tmp_path):
    store = RuntimeInfoStore(tmp_path / "runtime_info.json")
    first = RuntimeInfoDocument({"first": observation("first")})
    second = RuntimeInfoDocument({**first.observations, "second": observation("second")})

    def changes(original):
        assert original == RuntimeInfoDocument()
        yield DocumentChange(first, "first")
        assert store.read() == first
        assert_writer_excluded(store.path)
        yield DocumentChange(second, "second")

    assert store.update_each(changes) == ("first", "second")
    assert store.read() == second


def test_related_snapshots_keep_their_cut_and_release_writers_before_decode(tmp_path):
    first = RuntimeInfoStore(tmp_path / "first")
    second = RuntimeInfoStore(tmp_path / "second")
    for store in (first, second):
        record(store, observation("original"))
    registry = RegistryWithConcurrentDecoder(RegistryFile.path_in(tmp_path))
    snapshot, left, right = registry.snapshot_with_pair(first, second)
    snapshot.purpose.require_write()
    assert left.observations == right.observations == {"original": observation("original")}
    assert set(first.read().observations) == set(second.read().observations) == {
        "original", "successor",
    }


def test_mode_preserved_and_new_inode_published(tmp_path):
    store = RuntimeInfoStore(tmp_path / "runtime_info.json")
    record(store, observation())
    store.path.chmod(0o640)
    inode = store.path.stat().st_ino
    record(store, replace(observation(), context_used=PiCount.from_wire(3)))
    assert store.path.stat().st_ino != inode
    assert stat.S_IMODE(store.path.stat().st_mode) == 0o640
    assert store.read().observations["goal"].context_used == PiCount.from_wire(3)
    assert sorted(path.name for path in tmp_path.iterdir()) == [
        ".runtime_info.json.lock", "runtime_info.json",
    ]


def test_unknown_observation_fields_are_rejected_without_rewriting_saved_data(tmp_path):
    store = RuntimeInfoStore(tmp_path / "runtime_info.json")
    data = RuntimeInfoDocument({"goal": observation()}).to_wire()
    data["goal"]["future_field"] = {"not_authoritative_here": True}
    store.path.write_text(json.dumps(data))
    before = store.path.read_bytes()
    with pytest.raises(ValueError):
        store.read()
    with pytest.raises(ValueError):
        record(store, observation())
    assert store.path.read_bytes() == before


@pytest.mark.parametrize("existing", [False, True])
@pytest.mark.parametrize("stage", ["file_sync", "replace", "directory_sync"])
def test_write_failure_preserves_previous_bytes(tmp_path, monkeypatch, existing, stage):
    store = RuntimeInfoStore(tmp_path / "runtime_info.json")
    if existing:
        record(store, observation())
        store.path.chmod(0o640)
    original_fsync = os.fsync
    original_replace = os.replace
    failed = False

    def fsync(fd):
        nonlocal failed
        directory = stat.S_ISDIR(os.fstat(fd).st_mode)
        if not failed and (
            (stage == "file_sync" and not directory) or (stage == "directory_sync" and directory)
        ):
            failed = True
            raise OSError("injected sync failure")
        return original_fsync(fd)

    def publish(source, target):
        if stage == "replace":
            raise OSError("injected replace failure")
        return original_replace(source, target)

    monkeypatch.setattr(os, "fsync", fsync)
    monkeypatch.setattr(os, "replace", publish)
    with pytest.raises(OSError):
        record(store, replace(observation(), context_used=PiCount.from_wire(999)))
    if existing:
        assert stat.S_IMODE(store.path.stat().st_mode) == 0o640
    else:
        assert not store.path.exists()
    assert not list(tmp_path.glob("*.tmp"))
    assert not list(tmp_path.glob("*.previous"))


def test_callback_and_encoding_fail_before_publication(tmp_path):
    store = RuntimeInfoStore(tmp_path / "runtime_info.json")
    record(store, observation())

    def fail(document):
        raise RuntimeError("change failed")

    with pytest.raises(RuntimeError):
        store.update(fail)
    with pytest.raises(ValueError):
        replace(observation(), timestamp=float("nan"))
    original = store.path.read_bytes()
    invalid = observation()
    object.__setattr__(invalid, "timestamp", float("nan"))
    with pytest.raises(TypeError):
        record(store, invalid)
    assert store.path.read_bytes() == original
    record(store, replace(observation(), context_used=PiCount.from_wire(3)))


def test_invalid_boundary_is_not_overwritten(tmp_path):
    store = RuntimeInfoStore(tmp_path / "runtime_info.json")
    data = RuntimeInfoDocument({"goal": observation()}).to_wire()
    data["goal"]["context_used"] = True
    text = json.dumps(data)
    store.path.write_text(text)
    with pytest.raises(ValueError):
        record(store, observation())
    assert store.path.read_text() == text


@pytest.mark.skipif(os.name != "posix", reason="POSIX flock contention contract")
def test_registry_wait_expires_and_names_the_writer(tmp_path):
    """The multi-file guard refuses a held writer at its declared bound."""
    registry = RegistryStore(RegistryFile.path_in(tmp_path))
    ready, release = event(), event()
    with process(_hold_store_write, RegistryStore, registry.path, ready, release) as writer:
        try:
            assert ready.wait(5)
            with pytest.raises(StoreLockBusyError), registry.read_now():
                pytest.fail("a registry try-read entered during a write")
            with pytest.raises(StoreLockBusyError) as refused, registry.guarded_write():
                pytest.fail("a writer crossed the held lock")
            assert f"PID {writer.pid}: " in str(refused.value)
        finally:
            release.set()


def test_concurrent_writers_keep_all_rows(tmp_path):
    path, start = tmp_path / "runtime_info.json", event()
    with process(_record, path, start, "first"), process(_record, path, start, "second"):
        start.set()
    assert set(RuntimeInfoStore(path).read().observations) == {
        f"{prefix}-{index}" for prefix in ("first", "second") for index in range(12)
    }


def test_wire_nesting_does_not_reacquire_document_lock(tmp_path):
    done = event()
    with process(_record_under_wire, tmp_path / "runtime_info.json", done):
        assert done.wait(5)


def test_declared_wait_is_not_spent_by_another_acquisition(tmp_path):
    path = tmp_path / "held"
    path.write_bytes(b"")
    policy = StoreLockContention(.01)
    with open(path, "rb") as held, open(path, "rb") as waiting:
        fcntl.flock(held, fcntl.LOCK_EX)
        for _ in range(2):
            with pytest.raises(StoreLockBusyError) as refused:
                policy.acquire(waiting.fileno(), Platform.current(), mode=ExclusiveLock())
            assert f"PID {os.getpid()}: " in str(refused.value)
            assert policy.seconds == .01




def test_a_fresh_process_finds_root_files_outside_the_storage_package():
    """load_declarations walks agent_comms, not the subpackage RootFile lives in: a process that
    imported nothing else still reaches every owner (reconcile, practice copy, carry probe)."""
    import subprocess
    import sys

    probe = (
        "from agent_comms.storage.locked_store import RootFile\n"
        "RootFile.load_declarations()\n"
        "def every(cls):\n"
        "    for sub in cls.__subclasses__():\n"
        "        yield sub\n"
        "        yield from every(sub)\n"
        "print(sorted({c.__module__ for c in every(RootFile)\n"
        "              if not c.__module__.startswith('agent_comms.storage')}))\n"
    )
    outside = subprocess.run([sys.executable, "-c", probe], check=True,
                             capture_output=True, text=True).stdout
    assert "agent_comms.registry.registry_store" in outside


def test_only_a_read_that_waited_out_a_writer_is_retried_as_contended(tmp_path):
    """The cursor retry re-reads only a ContendedRead: real SQLite BUSY decodes to one,
    while a currentness deferral, which waited for nothing, never does."""
    import sqlite3

    path = tmp_path / "store.sqlite3"
    writer = sqlite3.connect(path, isolation_level=None)
    writer.execute("CREATE TABLE t (x)")
    writer.execute("BEGIN EXCLUSIVE")
    reader = sqlite3.connect(path, isolation_level=None, timeout=0)
    try:
        with pytest.raises(CoordinationReadUnavailable) as busy:
            with CoordinationReadUnavailable.checking():
                reader.execute("SELECT * FROM t").fetchall()
        assert isinstance(busy.value, ContendedRead)
        assert not isinstance(StaleRevision("owner generation changed"), ContendedRead)
    finally:
        writer.execute("ROLLBACK")
        reader.close()
        writer.close()

@dataclass(frozen=True)
class StoredEvidence:
    identity: str
    words: str = field(compare=False)
    transient: Annotated[str, WireExclude()] = "local"


@dataclass(frozen=True, slots=True)
class EvidenceStore(LockedStore[StoredEvidence], DependentStateTier, declared_name=None):
    record_type = StoredEvidence

    def empty(self):
        return StoredEvidence("", "")


@pytest.mark.parametrize("present", (False, True))
def test_conditional_publication_compares_persisted_content_not_identity(tmp_path, present):
    store = EvidenceStore(tmp_path / "evidence.json")
    old = store.empty() if not present else StoredEvidence("same", "old words")
    if present:
        store.replace(old)
    new = replace(old, words="new evidence")
    assert old == new
    store.replace_if_changed(new)
    assert store.read_copied(DocumentBytes.capture(store.path)).words == "new evidence"
    before = DocumentBytes.capture(store.path)
    store.replace_if_changed(replace(new, transient="changed local context"))
    assert DocumentBytes.capture(store.path) == before
    # Readers cannot alter the private comparison source or its declared content.
    read = store.read()
    assert read.transient == "local"
    store.replace_if_changed(new)
    assert DocumentBytes.capture(store.path) == before


def test_conditional_publication_leaves_missing_empty_document_absent(tmp_path):
    store = EvidenceStore(tmp_path / "missing.json")
    store.replace_if_changed(replace(store.empty(), transient="only local"))
    assert not store.path.exists()


@dataclass(frozen=True, slots=True)
class ScalarDocument:
    value: bool | int | float = False


@dataclass(frozen=True, slots=True)
class ScalarStore(LockedStore[ScalarDocument], DependentStateTier, declared_name=None):
    record_type = ScalarDocument

    def empty(self):
        return ScalarDocument()


@pytest.mark.parametrize("old,new", ((True, 1), (1, 1.0), (False, 0)))
def test_conditional_publication_preserves_json_scalar_types(tmp_path, old, new):
    store = ScalarStore(tmp_path / "scalar.json")
    store.replace(ScalarDocument(old))
    store.replace_if_changed(ScalarDocument(new))
    actual = store.read_copied(DocumentBytes.capture(store.path))
    assert type(actual.value) is type(new)
    assert actual.value == new
    before = DocumentBytes.capture(store.path)
    store.replace_if_changed(ScalarDocument(new))
    assert DocumentBytes.capture(store.path) == before


@pytest.mark.parametrize("existing", (False, True))
def test_publication_capture_failure_restores_previous_bytes(tmp_path, monkeypatch, existing):
    store = RuntimeInfoStore(tmp_path / "capture.json")
    if existing:
        store.replace(RuntimeInfoDocument({"first": observation("first")}))
        store.path.chmod(0o640)
    before = DocumentBytes.capture(store.path)
    def failed_capture(cls, path):
        raise OSError("injected published-source capture failure")
    with monkeypatch.context() as patch:
        patch.setattr(DocumentBytes, "capture", classmethod(failed_capture))
        with pytest.raises(OSError, match="published-source capture"):
            store.replace(RuntimeInfoDocument({"next": observation("next")}))
    after = DocumentBytes.capture(store.path)
    assert after.content == before.content
    assert store.path.exists() is existing
    if existing:
        assert stat.S_IMODE(store.path.stat().st_mode) == 0o640
    assert not list(tmp_path.glob("*.tmp"))
    assert not list(tmp_path.glob("*.previous"))


def test_published_content_compares_without_decoding_or_borrowing_input(tmp_path):
    store = CountingRuntimeStore(tmp_path / "lazy.json")
    supplied = RuntimeInfoDocument({"first": observation("first")})
    expected = RuntimeInfoDocument(dict(supplied.observations))
    store.replace(supplied)
    supplied.observations.clear()
    before = DocumentBytes.capture(store.path)
    store.replace_if_changed(expected)
    assert DocumentBytes.capture(store.path) == before
    assert store.decoded == []
    assert store.read() == expected
    assert len(store.decoded) == 1
    store.read().observations.clear()
    store.replace_if_changed(expected)
    assert DocumentBytes.capture(store.path) == before
    assert len(store.decoded) == 1


def test_every_sqlite_root_declaration_is_sqlite_file_and_unchanged_reconcile_writes_nothing(tmp_path):
    """Every .sqlite3 RootFile owner (including BusStoreFile) must inherit SQLiteFile so
    bus_files/backup group -wal/-shm with the database, and ReconciledFile.reconcile_at must
    not open a writer or create -wal/-shm when a store's schema already matches."""
    assert issubclass(BusStoreFile, SQLiteFile)
    for owner, _directory in RootFile.declarations_in(tmp_path):
        filename = getattr(owner, "filename", "")
        if filename.endswith(".sqlite3"):
            assert issubclass(owner, SQLiteFile), f"{owner.__qualname__} ({filename}) must inherit SQLiteFile"

    source_dir = tmp_path / "source"
    source_dir.mkdir()
    source_bus = Bus(source_dir / BusStoreFile.filename)
    with source_bus.writing() as db:
        Bus.schema_at(source_bus.path).create_schema(db)
    practice = tmp_path / "practice"
    practice.mkdir()
    BusStoreFile.copy_file(source_bus.path, practice / BusStoreFile.filename)

    request = LiveFilesRequest(practice)
    before = bus_files(request)
    result = ReconcileStoresCliCommand().answer(practice)
    assert result.rewritten == ()
    assert bus_files(request) == before
    assert carried(request, before, (), frozenset()).rewritten == 0

