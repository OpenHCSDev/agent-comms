"""Consolidated registry behavioral regression suite (13 modules, 35 tests)."""

import pytest
from python_introspect.nominal.field_codec import FieldCodec
from agent_comms.projects.checkouts import Checkout
from agent_comms.registry.registration import Registration
from agent_comms.registry.registry_document import (
    RegistryDocument,
    RegistrySnapshot,
)
from agent_comms.registry.registry_store import UncachedRegistry
from agent_comms.registry.registry_tables import RegistryCapture, RegistryNamedRow
from agent_comms.registry.thread_identity import GenerationCounter
from agent_comms.registry.registry_document import (
    InvalidRegistryDocument,
    ThreadRows,
)
from agent_comms.registry.threads import NativeThread
from agent_comms.storage.locked_store import RegistryFile
from agent_comms.storage.row_mapping import RowMapping
import os
import stat
from agent_comms.comms import wire
from agent_comms.registry.relationships import RelationshipEdit
from test_relationships import setup_wire
from agent_comms.registry.relationships import AddRelationshipEdit, UpdateRelationshipEdit
import json
from unittest.mock import patch
from agent_comms.execution.runtime_info import RuntimeInfoStore
from agent_comms.registry.shared_ledger import SharedLedger
from agent_comms.storage.locked_store import DocumentChange
from agent_comms.execution.process_platform import ProcessIdentity
from agent_comms.registry.thread_identity import (
    OwnerIdentity,
    RecordedThreadIncarnation,
)
from agent_comms.registry.thread_presentation import (
    EnsuringSessionLoadPlan,
    ExistingSessionLoadPlan,
    FailedSessionLoadPlan,
    LiveThreadOwnerBinding,
    SessionLoadPlan,
    UnavailableThreadOwnerBinding,
)
from dataclasses import replace
from time import perf_counter
from statistics import median
from agent_comms.planning.goal_actions import PausedGoalAction, SetGoalAction
from agent_comms.registry.thread_views import ThreadView
from agent_comms.registry.activity import ActivityState
from agent_comms.registry.thread_status import StoppedThreadStatus
from agent_comms.ui_model.observation import (
    ObserveSidebar,
    SidebarObserved,
)
from agent_comms.ui_model.observation_service import SidebarReadStage
from dataclasses import dataclass, field
from types import SimpleNamespace
from agent_comms.registry.thread_identity import RecordedThreadIncarnation
from agent_comms.team.teammate_talk import Ceremony, TeammateTalk
from pathlib import Path
from agent_comms.messaging.read_ledger import ReadLedger
from agent_comms.registry.registry_store import RegistryStore
from agent_comms.registry.threads import ThreadCatalogFile
from agent_comms.storage.locked_store import (
    InstallationFiles,
    LiveFilesRequest,
    LockedFile,
    RootFile,
)
from agent_comms.storage.store_files import store_lock_path
import multiprocessing
import sqlite3
from collections.abc import Mapping, Sequence
from functools import partial
from multiprocessing.synchronize import Event
from typing import ClassVar
from agent_comms.cli_verbs.threads import ThreadsCliCommand
from agent_comms.comms import Comms
from agent_comms.messaging.bus_route_counts import BusRouteCounts
from agent_comms.registry.thread_views import CountedInbox
from agent_comms.registry.thread_identity import (
    AgentThreadRole,
    UserThreadRole,
)
from agent_comms.storage import store_files
from agent_comms.storage.store_files import LendingConnection
from agent_comms.execution.turn_lease import FinishedTurnFence, StoredTurnRecord, TurnLeaseFence
from agent_comms.nominal.field_codec import TurnId
from agent_comms.registry.thread_identity import (
    RecordedThreadIncarnation,
    TurnFence,
    TurnIdentity,
)
from shutil import copytree
from agent_comms.errors import RelationViolationError
from agent_comms.messaging.channel_targets import CommandTarget, ThreadTarget
from agent_comms.registry.registry_document import RegistryDocument
from agent_comms.registry.thread_identity import UserThreadRole
from agent_comms.registry.thread_text import GivenThreadText
from agent_comms.registry.user_thread_lookup import NoUserThread
from conftest import installed_comms
import subprocess
import sys
import tempfile
from agent_comms.coordination.errors import DMPaintedBoundChanged
from agent_comms.messaging.read_basis import NamedViewer
from agent_comms.registry.reply_preparation import Counted, ReplyIndex
from agent_comms.storage.file_observation import FileRevision
from agent_comms.registry.roster_visibility import RosterVisibility
from agent_comms.registry.thread_status import (
    ArchivedThreadStatus,
    NoBridgeThreadStatus,
    StoppedThreadStatus,
)
from agent_comms.registry.threads import ExternalThread, NativeThread


# --- test_registry_capture_decode.py ---

def test_captured_refresh_uses_changed_rows_and_cold_admission_uses_the_same_policy(tmp_path, monkeypatch):
    registry = Registration(RegistryFile.path_in(tmp_path))
    for index in range(24):
        registry.declare(NativeThread(f"worker-{index}", frozenset(), Checkout(tmp_path)))
    before = registry.store.read_revision()
    registry.declare(NativeThread("new-worker", frozenset(), Checkout(tmp_path)))
    following = registry.store.rows.captured(before.source, registry.store.rows.revision())
    roots = tuple(family.mapping_in(capture.raw)
                  for capture in (before.source, following)
                  for family in RegistryNamedRow.families())
    original = RowMapping.__iter__

    def no_complete_export(capture):
        raise AssertionError("internal decoding exported complete JSON")

    def no_captured_enumeration(rows):
        if any(rows is root for root in roots):
            raise AssertionError("decoding enumerated a captured row mapping")
        return original(rows)

    monkeypatch.setattr(RegistryCapture, "wire_document", no_complete_export)
    monkeypatch.setattr(RowMapping, "__iter__", no_captured_enumeration)
    refreshed = before.decoded(registry.store, following)
    cold = UncachedRegistry().decoded(registry.store, following)
    assert set(refreshed.threads) == set(cold.threads) == {
        *(f"worker-{index}" for index in range(24)), "new-worker",
    }
    assert tuple(refreshed.threads) == tuple(cold.threads)
    assert "new-worker" not in before.document.threads
    assert refreshed.owners.generations == cold.owners.generations
    assert refreshed.claims.generations == cold.claims.generations


def test_lowered_generation_ceiling_rechecks_unchanged_generation_rows(tmp_path):
    registry = Registration(RegistryFile.path_in(tmp_path))
    registry.declare(NativeThread("worker", frozenset(), Checkout(tmp_path)))
    before = registry.store.read_revision()
    owners = FieldCodec.record_key(RegistryDocument, "owners")
    counter = FieldCodec.record_key(GenerationCounter, "counter")
    registry.store.rewrite_stored(lambda raw: {
        **raw, owners: {**raw[owners], counter: 0},
    })
    following = registry.store.rows.captured(before.source, registry.store.rows.revision())
    with pytest.raises(InvalidRegistryDocument):
        before.decoded(registry.store, following)


def test_warm_membership_validation_does_not_enumerate_rows_or_unchanged_aliases(tmp_path, monkeypatch):
    registry = Registration(RegistryFile.path_in(tmp_path))
    for index in range(24):
        registry.declare(NativeThread(f"worker-{index}", frozenset(), Checkout(tmp_path)))
    for index in range(8):
        registry.rename(f"worker-{index}", f"renamed-{index}")
    before = registry.store.read_revision()
    registry.declare(NativeThread("new-worker", frozenset(), Checkout(tmp_path)))
    following = registry.store.rows.captured(before.source, registry.store.rows.revision())
    original = RowMapping.__iter__

    def no_complete_mapping(rows):
        if len(rows):
            raise AssertionError("warm refresh enumerated an unchanged row collection")
        return original(rows)

    monkeypatch.setattr(RowMapping, "__iter__", no_complete_mapping)
    refreshed = before.decoded(registry.store, following)
    assert refreshed.require("new-worker").name == "new-worker"
    assert refreshed.require("worker-0").name == "renamed-0"


def test_snapshot_alias_validation_does_not_enumerate_declarations(tmp_path, monkeypatch):
    registry = Registration(RegistryFile.path_in(tmp_path))
    registry.declare(NativeThread("worker", frozenset(), Checkout(tmp_path)))
    registry.rename("worker", "renamed")
    document = registry.store.read_revision().document

    def no_declaration_walk(rows):
        raise AssertionError("snapshot enumerated declarations to check aliases")

    monkeypatch.setattr(ThreadRows, "__iter__", no_declaration_walk)
    snapshot = RegistrySnapshot.capture(document)
    assert snapshot.require("worker").name == "renamed"


@pytest.mark.parametrize("select", [
    lambda document: document.statuses,
    lambda document: document.owners.generations,
    lambda document: document.claims.generations,
])
def test_publication_rejects_missing_membership_before_committing(tmp_path, select):
    registry = Registration(RegistryFile.path_in(tmp_path))
    registry.declare(NativeThread("worker", frozenset(), Checkout(tmp_path)))
    before = registry.store.rows.mark()
    with registry.store.editing() as edit:
        del select(edit.document)["worker"]
        with pytest.raises(InvalidRegistryDocument):
            edit.commit()
    assert registry.store.rows.mark() == before
    assert registry.require("worker").name == "worker"


def test_removed_declaration_cannot_orphan_an_unchanged_alias(tmp_path):
    registry = Registration(RegistryFile.path_in(tmp_path))
    registry.declare(NativeThread("worker", frozenset(), Checkout(tmp_path)))
    registry.rename("worker", "renamed")
    before = registry.store.rows.mark()
    with registry.store.editing() as edit:
        del edit.document.threads["renamed"]
        del edit.document.statuses["renamed"]
        with pytest.raises(InvalidRegistryDocument, match="alias"):
            edit.commit()
    assert registry.store.rows.mark() == before
    assert registry.require("worker").name == "renamed"


# --- test_relationship_store.py ---

@pytest.mark.parametrize("text", ["{", "[]", '{"version": 2}'])
def test_relationship_corruption_stays_strict(tmp_path, text):
    comms = setup_wire(tmp_path)
    comms.relationships.store.path.write_text(text)
    with pytest.raises(ValueError):
        comms.relationships.collaborations("owner")
    with pytest.raises(ValueError):
        comms.relationships.edit("owner", AddRelationshipEdit, "peer")
    assert comms.relationships.store.path.read_text() == text


@pytest.mark.parametrize("stage", ["file_sync", "replace", "directory_sync"])
def test_adopter_failure_restores_old_bytes_and_mode(tmp_path, monkeypatch, stage):
    comms = setup_wire(tmp_path)
    comms.relationships.edit("owner", AddRelationshipEdit, "peer", "old")
    path = comms.relationships.store.path

    def mutate():
        comms.relationships.edit("owner", UpdateRelationshipEdit, "peer", "new")

    path.chmod(0o640)
    before = path.read_bytes()
    real_sync, real_replace = os.fsync, os.replace
    failed = False

    def sync(fd):
        nonlocal failed
        directory = stat.S_ISDIR(os.fstat(fd).st_mode)
        if not failed and (
            (stage == "directory_sync" and directory) or (stage == "file_sync" and not directory)
        ):
            failed = True
            raise OSError("injected sync")
        return real_sync(fd)

    def publish(source, target):
        if stage == "replace":
            raise OSError("injected replace")
        return real_replace(source, target)

    monkeypatch.setattr(os, "fsync", sync)
    monkeypatch.setattr(os, "replace", publish)
    with pytest.raises(OSError):
        mutate()
    assert path.read_bytes() == before
    assert stat.S_IMODE(path.stat().st_mode) == 0o640
    assert not list(path.parent.glob(".*.tmp"))
    assert not list(path.parent.glob(".*.previous"))


# --- test_runtime_collaboration_documents.py ---

@pytest.mark.parametrize("store_type", [RuntimeInfoStore, SharedLedger])
def test_document_readers_keep_independent_snapshots(tmp_path, store_type):
    store = store_type(tmp_path / store_type.filename)
    first = store.read()
    assert first == store_type(store.path).read() == store.empty()
    store.update(DocumentChange.to)
    assert store.read() == store.empty()


def test_saved_runtime_dates_and_fields_survive_rename_and_reopen(tmp_path, *, thread_registration):
    store = RuntimeInfoStore.at(tmp_path)
    saved = {
        "old": {
            "thread": "old",
            "model": "configured/model",
            "context_used": 123,
            "context_size": 1000,
            "ts": 456.25,
        },
    }
    store.path.write_text(json.dumps(saved))
    original = store.path.read_bytes()
    assert store.read().observations["old"].timestamp == 456.25
    assert store.path.read_bytes() == original
    store.rename_thread("old", "new")
    assert RuntimeInfoStore(store.path).read().observations["new"].timestamp == 456.25
    assert json.loads(store.path.read_text()) == {"new": {**saved["old"], "thread": "new"}}
    before = store.path.stat()
    store.remove_threads((NativeThread('absent', frozenset(), Checkout(tmp_path)),))
    assert store.path.stat() == before


@pytest.mark.parametrize("timestamp", [None, "missing", True, float("nan")])
def test_runtime_observation_requires_original_finite_date(tmp_path, timestamp):
    store = RuntimeInfoStore.at(tmp_path)
    row = {"thread": "undated"}
    if timestamp is not None:
        row["ts"] = timestamp
    store.path.write_text(json.dumps({"undated": row}))
    original = store.path.read_bytes()
    with patch("time.time", side_effect=AssertionError("Reading cannot capture an observation")):
        with pytest.raises(ValueError):
            store.read()
    assert store.path.read_bytes() == original


def test_free_form_ledger_has_no_retained_mutable_mirror(tmp_path, *, thread_registration):
    store = SharedLedger.at(tmp_path)
    saved = {
        "nested": {"old": ["old", None, True, 9, {"free": "old is prose"}]},
        "unknown-domain": {"state": "anything", "value": 1.25},
    }
    store.path.write_text(json.dumps(saved))
    snapshot = store.read()
    snapshot.value["nested"].value.clear()
    assert FieldCodec.encode(SharedLedger(store.path).read()) == saved
    SharedLedger(store.path).merge({"other": [1, 2]}, "other")
    assert store.rename_thread("old", "new") == 2
    assert FieldCodec.encode(store.read())["nested"] == {"new": ["new", None, True, 9, {"free": "old is prose"}]}
    store.remove_threads((NativeThread('new', frozenset(), Checkout(tmp_path)),))
    assert FieldCodec.encode(store.read()) == {**saved, "nested": {}, "other": [1, 2], "last_updated_by": "other"}
    unchanged = store.path.stat()
    store.remove_threads((NativeThread('absent', frozenset(), Checkout(tmp_path)),))
    assert store.path.stat() == unchanged


# --- test_session_load_plan.py ---

def test_default_load_metadata_keeps_its_original_shape():
    plan = EnsuringSessionLoadPlan()
    assert plan.metadata() == {"agentCommsLoad": {"kind": "ensuring"}}
    assert SessionLoadPlan.at_ingress(None) == plan
    assert SessionLoadPlan.at_ingress({"kind": "ensuring"}) == plan
    assert SessionLoadPlan.at_response(None) == plan


def test_witnessed_load_and_failure_metadata_keep_original_tags():
    binding = LiveThreadOwnerBinding(
        OwnerIdentity(RecordedThreadIncarnation("load-check", 123.0), 2),
        ProcessIdentity(1, 1),
    )
    plan = ExistingSessionLoadPlan(binding)
    payload = plan.metadata()
    assert payload == {
        "agentCommsLoad": {"kind": "existing", "binding": FieldCodec.encode(binding)}
    }
    assert SessionLoadPlan.at_ingress(payload["agentCommsLoad"]) == plan
    assert SessionLoadPlan.at_response(payload) == plan
    failed = FailedSessionLoadPlan(binding)
    error = failed.failure_metadata()
    assert error == {
        "agentCommsLoadFailure": {"kind": "failed", "binding": FieldCodec.encode(binding)}
    }
    assert SessionLoadPlan.from_failure(error) == failed


@pytest.mark.parametrize("plan_type", (ExistingSessionLoadPlan, FailedSessionLoadPlan))
async def test_only_a_superseding_live_owner_supplies_an_existing_load(plan_type):
    original = LiveThreadOwnerBinding(
        OwnerIdentity(RecordedThreadIncarnation("original", 123.0), 2),
        ProcessIdentity(1, 1),
    )
    previous = plan_type(original)
    loads: list[SessionLoadPlan] = []

    async def reload(plan: SessionLoadPlan) -> None:
        loads.append(plan)

    await UnavailableThreadOwnerBinding().reload_if_superseded(previous, reload)
    await original.reload_if_superseded(previous, reload)
    await LiveThreadOwnerBinding(
        OwnerIdentity(original.owner.incarnation, 1), ProcessIdentity(2, 2),
    ).reload_if_superseded(previous, reload)
    await LiveThreadOwnerBinding(
        OwnerIdentity(RecordedThreadIncarnation("replacement", 124.0), 3),
        ProcessIdentity(2, 2),
    ).reload_if_superseded(previous, reload)
    assert not loads
    renamed = original.owner.incarnation.renamed("renamed")
    successor = LiveThreadOwnerBinding(OwnerIdentity(renamed, 3), ProcessIdentity(2, 2))
    await successor.reload_if_superseded(previous, reload)
    assert loads == [ExistingSessionLoadPlan(successor)]
    assert previous.binding == original


@pytest.mark.parametrize("metadata", (None, {}))
async def test_an_ensuring_load_is_not_an_old_owner_witness(metadata):
    binding = LiveThreadOwnerBinding(
        OwnerIdentity(RecordedThreadIncarnation("source", 123.0), 2),
        ProcessIdentity(1, 1),
    )
    loads: list[SessionLoadPlan] = []

    async def reload(plan: SessionLoadPlan) -> None:
        loads.append(plan)

    plan = SessionLoadPlan.from_failure(metadata)
    assert plan == EnsuringSessionLoadPlan()
    await binding.reload_if_superseded(plan, reload)
    assert not loads


# --- test_sidebar_roster_sources.py ---

def test_bus_updates_keep_roster_sources(comms, monkeypatch):
    worktree = Checkout(comms.root.parent)
    for index in range(12):
        name = f"worker-{index}"
        comms.registry.declare(NativeThread(name, frozenset(), worktree))
        comms.goals.update_goal(name, SetGoalAction(text=f"Work item {index}"))
    request = ObserveSidebar(worktree, True, True)
    stage = SidebarReadStage()
    acquired = []
    roster = ThreadView.roster

    def capture(*args, **kwargs):
        rows = roster(*args, **kwargs)
        acquired.append(rows)
        return rows

    monkeypatch.setattr(ThreadView, "roster", capture)
    first = stage.read(request, comms, comms.views.revision())
    assert isinstance(first, SidebarObserved)
    # The first real read can initialize previously absent derived-store files.
    # Settle their source revisions before measuring an already acquired reader.
    first = stage.read(request, comms, comms.views.revision())
    assert isinstance(first, SidebarObserved)
    initial_acquisitions = len(acquired)
    elapsed = []
    for index in range(6):
        sent = comms.messaging.send("worker-0", "#all", f"Count update {index}").message
        revision = comms.views.revision()
        # Hold the clock within this source epoch; expiry itself is checked below.
        revision = replace(revision, expiry_tick=first.revision.expiry_tick)
        started = perf_counter()
        answer = stage.read(request, comms, revision)
        elapsed.append(perf_counter() - started)
        assert isinstance(answer, SidebarObserved)
        assert answer.snapshot.channels["#all"].last_activity >= sent.timestamp
        assert answer.snapshot.channel_unread["#all"].count == index + 1
        assert answer.snapshot.threads == first.snapshot.threads
    print({"count_update_seconds": elapsed, "new_roster_acquisitions": len(acquired) - initial_acquisitions})
    assert len(acquired) == initial_acquisitions

    comms.goals.update_goal("worker-1", PausedGoalAction())
    paused = stage.read(request, comms, comms.views.revision())
    assert isinstance(paused, SidebarObserved)
    assert paused.snapshot.threads["worker-1"].goal_execution == comms.goals.goal_execution("worker-1")
    assert paused.snapshot.threads["worker-1"].goal_execution != first.snapshot.threads["worker-1"].goal_execution
    assert len(acquired) == initial_acquisitions + 1

    comms.registry.rename("worker-1", "renamed")
    renamed = stage.read(request, comms, comms.views.revision())
    assert isinstance(renamed, SidebarObserved)
    assert "worker-1" not in renamed.snapshot.threads
    assert renamed.snapshot.threads["renamed"].thread.incarnation == paused.snapshot.threads["worker-1"].thread.incarnation
    assert len(acquired) == initial_acquisitions + 2

    comms.agents.set_activity("worker-2", ActivityState.WORKING, "fresh activity")
    active = stage.read(request, comms, comms.views.revision())
    assert isinstance(active, SidebarObserved)
    assert active.snapshot.threads["worker-2"].activity == comms.agents.activity_of(
        "worker-2", snapshot=comms.registry.snapshot())
    assert len(acquired) == initial_acquisitions + 3

    before_birth = active.snapshot.threads["renamed"].thread.incarnation
    comms.registry.register(comms.registry.require("renamed"), status=StoppedThreadStatus())
    comms.threads.delete("renamed")
    comms.registry.declare(NativeThread("renamed", frozenset(), worktree))
    recreated = stage.read(request, comms, comms.views.revision())
    assert isinstance(recreated, SidebarObserved)
    assert recreated.snapshot.threads["renamed"].thread.incarnation != before_birth
    assert len(acquired) == initial_acquisitions + 4

    expired = stage.read(request, comms, replace(recreated.revision, expiry_tick=recreated.revision.expiry_tick + 30))
    assert isinstance(expired, SidebarObserved)
    assert len(acquired) == initial_acquisitions + 5


def test_acquired_and_fresh_roster_phases_agree(comms):
    worktree = Checkout(comms.root.parent)
    for index in range(24):
        name = f"worker-{index}"
        comms.registry.declare(NativeThread(name, frozenset(), worktree))
        comms.goals.update_goal(name, SetGoalAction(text=f"Work item {index}"))
    cut = comms.views.viewer_cut(worktree)
    revision = comms.views.revision()
    stage = SidebarReadStage()
    reads = (lambda: cut.snapshot(comms.views), lambda: stage.snapshot(cut, comms, revision))
    for read in reads:
        read()
    elapsed = ([], [])
    for index in range(20):
        answers = {}
        for which in ((0, 1) if index % 2 else (1, 0)):
            started = perf_counter()
            answers[which] = reads[which]()
            elapsed[which].append(perf_counter() - started)
        assert answers[0] == answers[1]
    print({"roster_and_assembly_median_seconds": dict(zip(("fresh", "acquired"), map(median, elapsed))),
           "iterations": 20, "threads_with_goals": 24})


# --- test_teammate_talk.py ---

TEAMMATE = RecordedThreadIncarnation("install-speed", 1792869186.2298183)


@dataclass(frozen=True)
class Talk(TeammateTalk):
    """The real window over fixed messages and commits instead of a live bus."""

    said: tuple[SimpleNamespace, ...] = ()
    committed: int = 0
    holding: bool = True
    source: SimpleNamespace = field(default_factory=lambda: SimpleNamespace(
        thread=SimpleNamespace(incarnation=TEAMMATE), now=0.0, pending=(), sources=()))

    @property
    def messages(self):
        return self.said

    @property
    def commits(self) -> int:
        return self.committed

    def __post_init__(self) -> None:
        self.source.pending = ("P964",) if self.holding else ()


def said(body: str) -> SimpleNamespace:
    return SimpleNamespace(body=body, text_size=len(body), timestamp=10.0)


def test_ceremony_counts_characters_per_commit_while_holding_work() -> None:
    loud = (said("x" * (Ceremony.per_commit * 2 + 1)),)
    row, = Ceremony.derive(Talk(said=loud, committed=2))
    assert (row.characters, row.commits) == (Ceremony.per_commit * 2 + 1, 2)
    assert tuple(Ceremony.derive(Talk(said=loud, committed=3))) == ()
    assert tuple(Ceremony.derive(Talk(said=loud, committed=0, holding=False))) == ()


# --- test_thread_catalog_files.py ---

def _catalog(root):
    catalog = ThreadCatalogFile.path_in(root, lookup="0" * 32)
    catalog.parent.mkdir(parents=True)
    catalog.write_text("{}")
    return catalog


def test_session_locks_are_undeclared_and_never_locked(tmp_path):
    catalog = _catalog(tmp_path)
    lock = store_lock_path(catalog)
    lock.touch()
    assert ThreadCatalogFile.matching_in(tmp_path) == frozenset((catalog,))
    RootFile.copy_group(lock, tmp_path / "copy")
    with pytest.raises(ValueError, match="never itself a lockable store"):
        LockedFile.copy_group(lock, tmp_path / "locked-copy")
    assert not store_lock_path(lock).exists()


@pytest.mark.parametrize("store_type,copy_takes_lock", [
    pytest.param(ReadLedger, False, id="atomic-single-file"),
    pytest.param(RegistryStore, True, id="multi-file-registry"),
])
def test_copy_uses_the_declared_read_guard(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    store_type: type[ReadLedger] | type[RegistryStore], copy_takes_lock: bool,
):
    """Atomic documents copy without read locks; the registry copies under its shared guard."""
    root, copy = tmp_path / "root", tmp_path / "copy"
    directory = root / "plain-files"
    directory.mkdir(parents=True)
    plain = tuple(directory / f"slot-{index}" for index in range(3))
    for path in plain:
        path.write_text("{}")
    store = store_type.at(root)
    document = store.empty()
    store.replace(document)
    guarded_reads = []
    guarded_read = store_type.guarded_read

    def reading(selected):
        guarded_reads.append(selected.path)
        return guarded_read(selected)

    monkeypatch.setattr(store_type, "guarded_read", reading)
    for resource in InstallationFiles(LiveFilesRequest(root)).owned_files((*plain, store.path)):
        target = copy / resource.path
        target.parent.mkdir(parents=True, exist_ok=True)
        resource.owner.copy_group(resource.live(root), target)
    assert not any(directory.glob(".*.lock"))
    assert (store.path in guarded_reads) == copy_takes_lock
    assert store.read() == document
    assert store_type.at(copy).read() == document
    assert sorted(path.name for path in (copy / directory.relative_to(root)).iterdir()) == [
        path.name for path in plain]
    for path in plain:
        assert (copy / path.relative_to(root)).read_bytes() == path.read_bytes()


# --- test_thread_listing.py ---

def rename_during_count(root: Path, start: Event, done: Event) -> None:
    if not start.wait(15):
        raise RuntimeError("Listing never reached its unread query")
    with RegistryStore.at(root).editing() as edit:
        edit.document.rename("recipient", "renamed")
        edit.commit()
    done.set()


@dataclass
class CountingProbe:
    start: Event
    done: Event
    acquired: list[bool] = field(default_factory=list)

    def progress(self, connection: sqlite3.Connection) -> int:
        connection.set_progress_handler(None, 0)
        self.start.set()
        self.acquired.append(self.done.wait(10))
        return int(not self.acquired[-1])


class CountingConnection(LendingConnection):
    probe: ClassVar[CountingProbe]

    def execute(
        self, sql: str, parameters: Sequence[object] | Mapping[str, object] = (), /,
    ) -> sqlite3.Cursor:
        if sql.lstrip().startswith("WITH") and BusRouteCounts.declared_name in sql:
            self.set_progress_handler(partial(self.probe.progress, self), 100)
        return super().execute(sql, parameters)


@pytest.fixture
def counting_connections(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every store connection is a CountingConnection: StoreContention names its factory at
    call time, and a thread's bus reader is reused, so this precedes the first open."""
    monkeypatch.setattr(store_files, LendingConnection.__name__, CountingConnection)


def test_thread_listing_counts_outside_the_registry_lock(
    counting_connections: None, comms: Comms, tmp_path: Path,
) -> None:
    comms.channels.create_tag("team")
    for name in ("sender", "recipient"):
        comms.registry.declare(NativeThread(name, frozenset({"team"}), Checkout(tmp_path)))
    comms.messaging.send("sender", "recipient", "Count this captured delivery")
    context = multiprocessing.get_context("spawn")
    start, done = context.Event(), context.Event()
    CountingConnection.probe = CountingProbe(start, done)
    writer = context.Process(target=rename_during_count, args=(comms.root, start, done))
    writer.start()
    try:
        listing = ThreadsCliCommand().apply(comms)
        assert CountingConnection.probe.acquired == [True]
        recipient, = (row for row in listing.threads if row.thread.name == "recipient")
        assert recipient.pending == CountedInbox(1)
        assert comms.registry.require("renamed").name == "renamed"
        assert comms.bus.pending_count("renamed") == 1
        assert CountingConnection.probe.acquired == [True, True]
        writer.join(5)
        assert writer.exitcode == 0
    finally:
        writer.terminate()
        writer.join(5)


def test_thread_listing_counts_frozen_deliveries_and_human_history(
    comms: Comms, tmp_path: Path,
) -> None:
    comms.channels.create_tag("team")
    comms.registry.declare(NativeThread(
        "old-sender", frozenset({"team"}), Checkout(tmp_path), created_at=9000.0))
    comms.messaging.send("old-sender", "#team", "History before either viewer joined")
    for birth, name, role in ((10000.0, "human", UserThreadRole),
                              (10001.0, "agent", AgentThreadRole)):
        comms.registry.declare(NativeThread(
            name, frozenset({"team"}), Checkout(tmp_path), created_at=birth, role=role))
    with comms.registry.store.editing() as edit:
        edit.document.rename("old-sender", "sender")
        edit.commit()
    comms.messaging.send("sender", "#team", "Frozen delivery to both viewers")
    assert comms.bus.pending_counts_all(("human", "agent", "sender")) == {
        "human": 2, "agent": 1, "sender": 0,
    }


# --- test_turn_identity_equality.py ---

def test_turn_identity_equality_across_observation_types(tmp_path):
    identity = TurnIdentity(RecordedThreadIncarnation("worker", 1.0), 1)
    observed = TurnFence(identity, TurnId('aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa'), 1)
    finished = FinishedTurnFence(identity, TurnId('aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa'), 1)
    lease = TurnLeaseFence(
        identity, TurnId('aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa'), 1,
        record=StoredTurnRecord.for_identity(RegistryFile.path_in(tmp_path), identity, registry_type=RegistryStore),
    )
    assert observed == finished == lease
    assert lease == finished == observed
    assert hash(observed) == hash(finished) == hash(lease)
    assert observed != TurnFence(identity, TurnId('bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb'), 1)
    assert observed != TurnFence(identity, TurnId('aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa'), 2)
    assert observed.__eq__(None) is NotImplemented


# --- test_turn_record.py ---

def test_copied_registry_resolves_turn_from_its_new_location(tmp_path):
    source = tmp_path / 'source'
    copied = tmp_path / 'copied'
    comms = wire(source)
    comms.registry.declare(NativeThread(
        'worker', frozenset(), Checkout(source),
        process_identity=ProcessIdentity.capture(os.getpid())))
    original = comms.agents.begin_turn(
        'worker', TurnId('0d8da7dc169a0c12f0a6f121b819ca38')
    ).turn_lease.record
    raw = comms.registry.store.stored()
    reference = raw['threads']['worker']['turn_record']
    assert reference == {}
    copytree(source, copied)

    moved = RegistryStore(RegistryFile.path_in(copied))
    entry = moved.read_entry('worker').entry.thread
    assert entry.turn_record.read().id == '0d8da7dc169a0c12f0a6f121b819ca38'
    assert moved.read().threads['worker'].turn_record.identity == original.identity
    assert moved.read().threads['worker'].turn_record.registry_path == RegistryFile.path_in(copied)

    forged = RegistryStore(RegistryFile.path_in(copied)).stored()
    forged['threads']['worker']['turn_record']['lookup'] = 'wrong-identity'
    RegistryStore(RegistryFile.path_in(copied)).rewrite_stored(lambda _: forged)
    with pytest.raises(RelationViolationError):
        RegistryStore(RegistryFile.path_in(copied)).read_entry('worker')


# --- test_user_thread_lookup.py ---

def test_user_answer_follows_revisions_and_stays_out_of_wire_fields(tmp_path):
    comms = wire(tmp_path)
    human = comms.messaging.user_identity(Checkout(tmp_path))
    comms.registry.rename(human.name, 'renamed-human')
    assert comms.registry.user_thread().existing()[0].name == 'renamed-human'
    selected = comms.registry.user_thread().existing()[0]
    comms.registry.register(replace(selected, title=GivenThreadText('current human title')))
    assert comms.registry.user_thread().existing()[0].title == GivenThreadText('current human title')
    raw = FieldCodec.encode(comms.registry.store.read())
    assert RegistryDocument.from_wire(raw).user_thread().existing()[0].name == 'renamed-human'
    assert comms.registry.entry('renamed-human').entry.thread.name == 'renamed-human'
    comms.registry.unregister('renamed-human')
    comms.registry.remove('renamed-human')
    assert isinstance(comms.registry.user_thread(), NoUserThread)
    assert comms.messaging.user_identity(Checkout(tmp_path)).incarnation != human.incarnation


def test_channel_and_dm_history_keep_the_human_as_sender(tmp_path):
    comms = installed_comms(tmp_path)
    comms.registry.declare(NativeThread('peer', frozenset({'comms'}), Checkout(tmp_path)))
    channel = comms.messaging.send_user_message(CommandTarget.named('#comms'), 'own channel message', worktree=Checkout(tmp_path))
    direct = comms.messaging.send_user_message(CommandTarget.named('peer'), 'own DM message', worktree=Checkout(tmp_path))
    human = comms.registry.user_thread().existing()[0]
    assert channel.sender == direct.sender == human.name
    assert channel.sender_role is direct.sender_role is UserThreadRole
    channel_page = comms.views.channel_display_page(
        '#comms', viewer=comms.views.display_viewer(Checkout(tmp_path)))
    direct_page = comms.views.dm_display_page(ThreadTarget('peer'), worktree=Checkout(tmp_path))
    assert channel.message_id in {message.message_id for message in channel_page.messages}
    assert direct.message_id in {message.message_id for message in direct_page.messages}
    assert all(message.sender == human.name for message in (*channel_page.messages, *direct_page.messages))


# --- test_view_unread.py ---

def team_channel(root, *outsiders):
    """alice and bob in #team; each outsider registered with no tags."""
    comms = installed_comms(root)
    for name in ("alice", "bob"):
        comms.registry.declare(NativeThread(name, frozenset({'team'}), Checkout(root)))
    for name in outsiders:
        comms.registry.declare(NativeThread(name, frozenset(), Checkout(root)))
    return comms


def test_reply_suffix_counts_only_its_revision_or_a_fully_read_source(tmp_path):
    source = tmp_path / "native.jsonl"
    source.write_bytes(b"first reply\n")
    indexed = FileRevision.capture(source)
    index = ReplyIndex(revision=indexed, records=1, source=str(source), start=0,
                       complete=indexed.size)

    with source.open("ab") as stream:
        stream.write(b"another reply\n")
    growing = FileRevision.capture(source)
    assert index.counts(indexed, 0)
    assert not index.counts(growing, 0)  # A changed source needs a fresh suffix.
    assert index.counts(growing, growing.size)  # The read mark itself proves zero unread.
    assert index.counted(1, 0) == Counted(1)

    source.write_bytes(b"")
    truncated = FileRevision.capture(source)
    assert not index.continues(truncated)
    assert index.counts(truncated, 0)  # Empty and fully read, independently of the old index.


def test_an_appended_source_keeps_its_stored_replies_while_the_delta_prepares(tmp_path):
    """An agent appending to its transcript must not flip its sidebar row to indexing and
    back on every write: the indexed replies all remain, so they still answer."""
    source = tmp_path / "native.jsonl"
    source.write_bytes(b"first reply\n")
    indexed = FileRevision.capture(source)
    index = ReplyIndex(revision=indexed, records=1, source=str(source), start=0,
                       complete=indexed.size)
    with source.open("ab") as stream:
        stream.write(b"another reply\n")
    growing = FileRevision.capture(source)
    assert not index.counts(growing, 0)  # The delta still needs preparing...
    assert index.presents(growing, 0)  # ...while the stored replies answer meanwhile.

    replaced = tmp_path / "replacement.jsonl"
    replaced.write_bytes(b"first reply\nanother reply\nthird\n")
    os.replace(replaced, source)
    assert not index.presents(FileRevision.capture(source), 0)  # A new file has no replies yet.
    assert not ReplyIndex(source=str(source)).presents(FileRevision.capture(source), 0)


def test_any_mode_expansion_keeps_unpainted_dm_unread(tmp_path):
    comms = team_channel(tmp_path)
    comms.messaging.send("alice", "bob", "hidden until any-mode")
    assert comms.views.viewer_snapshot(Checkout(tmp_path)).channel_unread["#team"].count == 0
    comms.views.mark_user_view_read("#team", worktree=Checkout(tmp_path))
    comms.channels.set_channel_any_mode("#team", True)
    assert comms.views.viewer_snapshot(Checkout(tmp_path)).channel_unread["#team"].count == 1
    assert wire(tmp_path).views.viewer_snapshot(Checkout(tmp_path)).channel_unread["#team"].count == 1


def test_any_mode_ack_covers_only_the_painted_participant_basis(tmp_path):
    comms = team_channel(tmp_path, "carol", "dave")
    comms.channels.set_channel_any_mode("#team", True)
    comms.messaging.send("carol", "dave", "unpainted older DM")
    comms.messaging.send("alice", "bob", "painted DM")
    assert comms.views.viewer_snapshot(Checkout(tmp_path)).channel_unread["#team"].count == 1
    comms.views.mark_user_view_read("#team", worktree=Checkout(tmp_path))
    assert comms.views.viewer_snapshot(Checkout(tmp_path)).channel_unread["#team"].count == 0

    # Carol's old DM becomes visible only after joining the channel. The
    # previous painted basis cannot acknowledge this newly included history.
    comms.channels.update_tags("carol", add=frozenset({"team"}))
    assert wire(tmp_path).views.viewer_snapshot(Checkout(tmp_path)).channel_unread["#team"].count >= 1


def test_any_mode_rejects_stale_painted_page_after_participant_joins(tmp_path):
    comms = team_channel(tmp_path, "carol", "dave")
    comms.channels.set_channel_any_mode("#team", True)
    comms.messaging.send("carol", "dave", "hidden old DM")
    comms.messaging.send("alice", "bob", "painted DM")
    painted = comms.views.channel_display_page("#team", viewer=NamedViewer(comms.messaging.user_identity(Checkout(tmp_path)).name))
    assert [message.seq for message in painted.messages] == [2]

    comms.channels.update_tags("carol", add=frozenset({"team"}))
    unread_after_join = wire(tmp_path).views.viewer_snapshot(Checkout(tmp_path)).channel_unread["#team"].count
    with pytest.raises(DMPaintedBoundChanged):
        comms.views.mark_page_read(painted, worktree=Checkout(tmp_path))
    assert (
        wire(tmp_path).views.viewer_snapshot(Checkout(tmp_path)).channel_unread["#team"].count == unread_after_join
    )


@pytest.mark.skipif(os.name != "posix", reason="real /var/tmp crash durability")
def test_crashed_sender_reopen_does_not_hide_unpainted_any_mode_dm():
    with tempfile.TemporaryDirectory(dir="/var/tmp") as directory:
        root = Path(directory)
        comms = team_channel(root)
        comms.messaging.send("alice", "bob", "hidden before crash")
        comms.views.mark_user_view_read("#team", worktree=Checkout(root))
        child = subprocess.run(
            [
                sys.executable,
                "-c",
                "import os, sys\nfrom agent_comms.comms import wire\nwire(sys.argv[1]).messaging.send('alice', 'bob', 'hidden before exit')\nos._exit(9)",
                str(root),
            ],
            check=False,
        )
        assert child.returncode == 9
        reopened = wire(root)
        reopened.channels.set_channel_any_mode("#team", True)
        assert [message.seq for message in list(reopened.views.channel_display_page("#team").messages)] == [1, 2]
        assert reopened.views.viewer_snapshot(Checkout(root)).channel_unread["#team"].count == 2


def test_pending_counts_between_snapshots_count_only_the_appended_rows(tmp_path):
    """Every viewer snapshot asks for the viewer's pending counts. With the same cursor, scope
    and registry, a row already counted cannot change (its audience is frozen at append), so
    the second snapshot counts only what was appended since the first, and still agrees with
    a whole count."""
    comms = team_channel(tmp_path)
    bus = comms.views.bus
    for index in range(3):
        comms.messaging.send("alice", "bob", f"waiting {index}")
    with bus.snapshot(NamedViewer("bob")) as (basis, source):
        first = bus.pending_counts_opened(source, basis)
        counted_through = source.revision()
    comms.messaging.send("alice", "bob", "new")
    queries = []
    with bus.snapshot(NamedViewer("bob")) as (basis, source), source.observing() as db:
        db.set_trace_callback(queries.append)
        second = bus.pending_counts_opened(source, basis)
    counted = [query for query in queries if "GROUP BY actor,target,sender" in query]
    assert len(counted) == 1 and f"{counted_through} AS after" in counted[0]
    assert sum(second.values()) == sum(first.values()) + 1
    fresh = wire(tmp_path).views.bus
    with fresh.snapshot(NamedViewer("bob")) as (basis, source):
        assert fresh.pending_counts_opened(source, basis) == second


# --- test_visibility_views.py ---

@pytest.mark.parametrize(("visibility", "shown"), [
    (RosterVisibility(), {"active", "stopped", "cli-offline"}),
    (RosterVisibility(stopped=False), {"active", "cli-offline"}),
    (RosterVisibility(archived=True), {"active", "stopped", "cli-offline", "archived"}),
    (RosterVisibility(stopped=False, archived=True), {"active", "cli-offline", "archived"}),
])
def test_roster_visibility_selects_threads_and_channel_members(tmp_path, visibility, shown):
    comms = wire(tmp_path)
    for name in ("active", "stopped", "archived"):
        comms.registry.declare(NativeThread(name, frozenset({'team'}), Checkout(tmp_path)))
    comms.owners.stop("stopped")
    comms.owners.stop("archived")
    comms.threads.archive("archived")
    comms.registry.declare(ExternalThread("cli-offline", frozenset({'team'}), Checkout(tmp_path)))
    comms.registry.declare(NativeThread('human', frozenset({'team'}), Checkout(tmp_path), role=UserThreadRole))
    assert comms.registry.status("stopped") == StoppedThreadStatus()
    assert comms.registry.status("archived") == ArchivedThreadStatus()
    assert comms.registry.status("cli-offline") == NoBridgeThreadStatus()

    snapshot = comms.views.viewer_snapshot(Checkout(tmp_path), visibility)
    assert set(snapshot.threads) == set(snapshot.channels["#team"].members) == shown
    assert {view.thread.name for view in comms.views.thread_views(visibility)} == shown
    channel, = (view for view in comms.views.channel_views(visibility) if view.channel.name == "#team")
    assert set(channel.members) == shown


