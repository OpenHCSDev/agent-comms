"""Consolidated storage behavioral regression suite (5 modules, 20 tests)."""

import os
import stat
import sys
from pathlib import Path
import pytest
from agent_comms.errors import RelationViolationError
from agent_comms.nominal.field_codec import RootId
from agent_comms.registry.registry_privacy import PrivateRegistry
from agent_comms.storage.locked_store import RegistryFile
from agent_comms.storage.private_path import TrustedAncestorRole
from agent_comms.storage.private_path import PrivateDirectoryRole
from agent_comms.storage.store_files import (
    AtomicFile,
    ExclusiveAtomicFile,
    ExclusiveDirectoryAtomicFile,
)
from contextvars import Context
from agent_comms.storage.store_files import StoreLock
import gc
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from agent_comms.coordination.errors import CoordinationReadUnavailable
from agent_comms.storage.locked_store import FileStore, SQLiteReader, SQLiteStorage
from agent_comms.storage.store_files import StoreBusy, StoreWait
import asyncio
from contextlib import aclosing
from agent_comms.messaging.bus import Bus
from agent_comms.storage.locked_store import DurableFile, WireWakeFile
from agent_comms.storage.store_files import store_lock_path


# --- test_android_private_ancestors.py ---

def directory(mode, uid, gid):
    return os.stat_result((stat.S_IFDIR | mode, 1, 1, 1, uid, gid, 0, 0, 0, 0))


@pytest.fixture
def android(monkeypatch):
    monkeypatch.setattr(sys, 'platform', 'android')
    monkeypatch.setattr(os, 'geteuid', lambda: 10257)
    monkeypatch.setattr(os, 'getegid', lambda: 10257)


def test_android_registry_accepts_the_actual_termux_app_data_ancestors(android, monkeypatch):
    root = Path('/data/data/com.termux/files/home/wire')
    observed = {
        Path('/'): directory(0o755, 0, 0),
        Path('/data'): directory(0o771, 1000, 1000),
        Path('/data/data'): directory(0o771, 1000, 1000),
        Path('/data/data/com.termux'): directory(0o700, 10257, 10257),
        Path('/data/data/com.termux/files'): directory(0o771, 10257, 10257),
        Path('/data/data/com.termux/files/home'): directory(0o700, 10257, 10257),
        root: directory(0o700, 10257, 10257),
    }
    monkeypatch.setattr(Path, 'lstat', lambda path: observed[path])
    guard = PrivateRegistry(RegistryFile.path_in(root), RootId('00' * 16))
    guard._trusted_root()
    TrustedAncestorRole.require_path(root, ValueError('Untrusted Android ancestor'))


@pytest.mark.parametrize('observed', [
    directory(0o771, 10258, 10258),  # Another app, not this process or the system.
    directory(0o771, 10257, 10258),  # Another app can write through the group.
    directory(0o777, 1000, 1000),   # System ownership does not excuse world writes.
    os.stat_result((stat.S_IFLNK | 0o700, 1, 1, 1, 10257, 10257, 0, 0, 0, 0)),
])
def test_android_ancestors_still_reject_foreign_writers_and_links(android, observed):
    with pytest.raises(ValueError, match='Untrusted Android ancestor'):
        TrustedAncestorRole.require(observed, ValueError('Untrusted Android ancestor'))


def test_android_registry_root_still_requires_owner_only_mode(android, monkeypatch):
    monkeypatch.setattr(Path, 'lstat', lambda path: directory(0o755, 10257, 10257))
    guard = PrivateRegistry(Path('/wire/registry.json'), RootId('00' * 16))
    with pytest.raises(RelationViolationError, match='root must be owner-only'):
        guard._trusted_root()


def test_linux_does_not_inherit_android_system_or_app_group_authority(monkeypatch):
    monkeypatch.setattr(sys, 'platform', 'linux')
    monkeypatch.setattr(os, 'geteuid', lambda: 10257)
    for observed in (directory(0o755, 1000, 1000), directory(0o771, 10257, 10257)):
        with pytest.raises(ValueError):
            TrustedAncestorRole.require(observed, ValueError('Untrusted Linux ancestor'))


# --- test_atomic_file.py ---

@pytest.mark.skipif(os.name != "posix", reason="POSIX directory flush")
def test_text_and_binary_writes_sync_contents_then_the_directory(tmp_path, monkeypatch):
    target = tmp_path / "value"
    synced = []
    fsync = os.fsync

    def observed(descriptor):
        synced.append(stat.S_ISDIR(os.fstat(descriptor).st_mode))
        fsync(descriptor)

    monkeypatch.setattr(os, "fsync", observed)
    AtomicFile(target, mode=0o640).write_text("first α")
    assert target.read_text() == "first α"
    assert stat.S_IMODE(target.stat().st_mode) == 0o640
    AtomicFile(target).write_bytes(b"second")
    assert target.read_bytes() == b"second"
    assert synced == [False, True, False, True]


def test_failed_stream_preparation_keeps_the_old_file(tmp_path):
    target = tmp_path / "value"
    target.write_bytes(b"original")
    with pytest.raises(ValueError, match="stream failed"):
        with AtomicFile(target).staged() as output:
            output.write(b"partial")
            raise ValueError("stream failed")
    assert target.read_bytes() == b"original"
    assert set(tmp_path.iterdir()) == {target}


@pytest.mark.skipif(os.name != "posix", reason="POSIX directory flush")
def test_parent_sync_failure_is_reported_after_the_visible_replace(tmp_path, monkeypatch):
    target = tmp_path / "value"
    fsync = os.fsync

    def failed_directory(descriptor):
        if stat.S_ISDIR(os.fstat(descriptor).st_mode):
            raise OSError("directory sync failed")
        fsync(descriptor)

    monkeypatch.setattr(os, "fsync", failed_directory)
    with pytest.raises(OSError, match="directory sync failed"):
        AtomicFile(target).write_bytes(b"visible but not attested durable")
    assert target.read_bytes() == b"visible but not attested durable"


def test_exclusive_publication_never_replaces_an_existing_destination(tmp_path):
    target = tmp_path / "value"
    ExclusiveAtomicFile(target).write_text("original")
    with pytest.raises(FileExistsError):
        ExclusiveAtomicFile(target).write_text("replacement")
    assert target.read_text() == "original"
    assert set(tmp_path.iterdir()) == {target}


def test_prepared_content_is_private_until_publication_and_unused_stages_disappear(tmp_path):
    target = tmp_path / "value"
    target.write_bytes(b"original")
    with AtomicFile(target).prepared(b"next") as publish:
        assert target.read_bytes() == b"original"
        publish()
        assert target.read_bytes() == b"next"
    with AtomicFile(target).prepared(b"unused"):
        assert target.read_bytes() == b"next"
    assert target.read_bytes() == b"next"
    assert set(tmp_path.iterdir()) == {target}


def test_anchored_publication_refuses_a_replaced_directory_and_discards_its_stage(tmp_path):
    """The checked descriptor, not the pathname, decides where a staged file may land."""
    parent = tmp_path / "messages"
    parent.mkdir(mode=0o700)
    moved = tmp_path / "moved"
    with PrivateDirectoryRole.reading(parent, ValueError("not a private directory")) as directory:
        with ExclusiveDirectoryAtomicFile(parent / "export.jsonl", directory=directory).prepared(
                b"body") as publish:
            parent.rename(moved)
            parent.mkdir(mode=0o700)
            (parent / "marker").write_text("new")
            with pytest.raises(ValueError):
                publish()
    assert [entry.name for entry in parent.iterdir()] == ["marker"]
    assert list(moved.iterdir()) == []


# --- test_candidate_publication_notifications.py ---

def test_release_scope_closes_after_context_switch_and_stale_context_starts_fresh():
    calls = []
    entered, exited = Context(), Context()
    release = StoreLock.releasing()

    scope = entered.run(release.__enter__)
    entered.run(lambda: scope.callback(calls.append, "first"))
    exited.run(release.__exit__, None, None, None)
    assert calls == ["first"]

    def independent():
        with StoreLock.releasing() as inner_scope:
            inner_scope.callback(calls.append, "second")
            assert calls == ["first"]

    entered.run(independent)
    assert calls == ["first", "second"]


def test_nested_release_scope_runs_only_after_outer_release():
    calls = []
    with StoreLock.releasing() as outer:
        with StoreLock.releasing() as inner:
            assert inner is outer
            inner.callback(calls.append, "released")
        assert calls == []
    assert calls == ["released"]


# --- test_sqlite_reader_lifetime.py ---

class ReaderFile(FileStore, SQLiteReader):
    """Compose the real physical-path and read-transaction owners without overrides."""


def database(path, value):
    with closing(SQLiteStorage.writer(path)) as db:
        db.execute("CREATE TABLE value (number INTEGER NOT NULL)")
        db.execute("INSERT INTO value VALUES (?)", (value,))
        db.commit()
    path.chmod(0o600)
    return ReaderFile(path)


def value(db):
    return db.execute("SELECT number FROM value").fetchone()[0]


@pytest.mark.parametrize("change", ("replace", "unlink"))
def test_nested_cut_survives_physical_path_change(tmp_path, change):
    path = tmp_path / "read.sqlite3"
    store = database(path, 1)
    replacement = database(tmp_path / "replacement.sqlite3", 2)
    with store.reader_snapshot() as outer:
        assert value(outer) == 1
        if change == "replace":
            replacement.path.replace(path)
        else:
            path.unlink()
        with store.reader_snapshot() as nested:
            assert nested is outer and value(nested) == 1
        assert outer.in_transaction and value(outer) == 1
    assert not outer.in_transaction
    if change == "replace":
        with store.reader_snapshot() as later:
            assert later is not outer and value(later) == 2
    else:
        with pytest.raises(FileNotFoundError):
            with store.reader_snapshot():
                pytest.fail("A new outer read cannot borrow the retired cut")


def test_same_thread_reuses_handle_and_only_outer_scope_ends_the_cut(tmp_path):
    store = database(tmp_path / "read.sqlite3", 1)
    with store.reader_snapshot() as outer:
        with store.reader_snapshot() as nested:
            assert nested is outer and value(nested) == 1
        assert outer.in_transaction
        with pytest.raises(sqlite3.OperationalError):
            outer.execute("INSERT INTO value VALUES (2)")
    with store.reader_snapshot() as later:
        assert later is outer and value(later) == 1


def test_retained_handle_uses_each_outer_reads_contention_and_fresh_cut(tmp_path):
    store = database(tmp_path / "read.sqlite3", 1)
    with store.reader_snapshot(StoreWait()) as first:
        assert first.execute("PRAGMA busy_timeout").fetchone()[0] == 5000
        assert value(first) == 1
    with closing(SQLiteStorage.writer(store.path)) as writer:
        writer.execute("UPDATE value SET number=2")
        writer.commit()
    with store.reader_snapshot(StoreBusy()) as fresh:
        assert fresh is first and value(fresh) == 2
        assert fresh.execute("PRAGMA busy_timeout").fetchone()[0] == 0
    with closing(SQLiteStorage.writer(store.path, isolation_level=None)) as writer:
        writer.execute("BEGIN EXCLUSIVE")
        with pytest.raises(CoordinationReadUnavailable):
            with store.reader_snapshot(StoreBusy()):
                pytest.fail("An optional read must refuse the held writer")
        assert not first.in_transaction
        writer.execute("ROLLBACK")
    with store.reader_snapshot(StoreWait()) as restored:
        assert restored is first and value(restored) == 2
        assert restored.execute("PRAGMA busy_timeout").fetchone()[0] == 5000


def test_threads_and_store_instances_do_not_share_physical_handles(tmp_path):
    store = database(tmp_path / "read.sqlite3", 1)
    other_store = ReaderFile(store.path)
    with store.reader_snapshot() as main, other_store.reader_snapshot() as other:
        assert main is not other
        with ThreadPoolExecutor(max_workers=1) as worker:
            def observe():
                with store.reader_snapshot() as foreign:
                    assert foreign is not main and foreign is not other
                    return value(foreign)
            assert worker.submit(observe).result(timeout=3) == 1
        assert value(main) == value(other) == 1


def test_new_store_object_reuses_its_files_idle_handle(tmp_path):
    store = database(tmp_path / "read.sqlite3", 1)
    with store.reader_snapshot() as first:
        assert value(first) == 1
    del store
    gc.collect()
    with ReaderFile(tmp_path / "read.sqlite3").reader_snapshot() as again:
        assert again is first and value(again) == 1


def test_removed_files_idle_handles_retire(tmp_path):
    store = database(tmp_path / "read.sqlite3", 1)
    with store.reader_snapshot() as db:
        assert value(db) == 1
    store.path.unlink()
    with database(tmp_path / "other.sqlite3", 2).reader_snapshot() as other:
        assert value(other) == 2
    with pytest.raises(sqlite3.ProgrammingError):
        value(db)


@pytest.mark.skipif(not hasattr(os, "fork"), reason="Requires actual fork identity")
def test_child_does_not_borrow_parents_active_cut(tmp_path):
    store = database(tmp_path / "read.sqlite3", 1)
    with store.reader_snapshot() as parent:
        assert value(parent) == 1
        child = os.fork()
        if child == 0:
            try:
                with store.reader_snapshot() as own:
                    assert own is not parent and value(own) == 1
                os._exit(0)
            except BaseException:
                os._exit(1)
        _, status = os.waitpid(child, 0)
        assert os.waitstatus_to_exitcode(status) == 0
        assert parent.in_transaction and value(parent) == 1


# --- test_wire_wake_declarations.py ---

async def test_new_declared_owner_wakes_without_a_watcher_inventory(tmp_path):
    class PublishedFile(DurableFile, WireWakeFile):
        filename = "declared-publication"

    published = PublishedFile.path_in(tmp_path)
    bus = Bus.at(tmp_path)
    assert published in WireWakeFile.watched_paths_in(tmp_path)
    assert store_lock_path(published) not in WireWakeFile.watched_paths_in(tmp_path)
    async with aclosing(bus.watch()) as observations:
        await anext(observations)
        waiting = asyncio.create_task(anext(observations))
        try:
            store_lock_path(published).write_text("lock churn")
            await asyncio.sleep(0.05)
            assert not waiting.done()
            published.write_text("committed publication")
            await asyncio.wait_for(waiting, 1)
        finally:
            waiting.cancel()
            await asyncio.gather(waiting, return_exceptions=True)


