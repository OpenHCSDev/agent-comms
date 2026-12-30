"""Consolidated registry behavioral regression suite (19 modules, 55 tests)."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from dataclasses import replace
from threading import Barrier
from unittest.mock import patch
import pytest
from agent_comms.registry.activity import Activity, ActivityRow, ActivityState, ActivityStore
from agent_comms.registry.thread_identity import (
    CoreWatcherIncarnation,
    DeletedThreadIncarnation,
    RecordedThreadIncarnation,
    ThreadIncarnation,
    UnrecordedThreadIncarnation,
)
import asyncio
import json
from multiprocessing import Pipe
from agent_comms.comms import wire
from agent_comms.coordination.errors import CoordinationReadUnavailable
from agent_comms.execution.session_file import RegistrySessionLocation
from agent_comms.messaging.notification_reads import LiveNotificationRead
from agent_comms.projects.checkouts import Checkout
from agent_comms.registry.thread_identity import UnrecordedThreadIncarnation
from agent_comms.registry.threads import NativeThread
from agent_comms.transport.tools.reads import OwnerGoalRead
from agent_comms.ui_model.observation import (
    NothingAnswered,
    NotificationsObserved,
    ObservationProcess,
    ObserveNotifications,
    ReadNotifications,
    ReadOwnerOperation,
    ReadRefused,
    RevisionObserved,
)
from agent_comms.ui_model.observation_service import (
    LocalRouteObservation,
    ObservationService,
)
from agent_comms.errors import UnknownChannelError
from agent_comms.messaging.bus_activity_index import BusActivityIndex
from agent_comms.messaging.channels import RetiredTagChannel
from agent_comms.registry.registration import Registration
from agent_comms.registry.registry_document import StoredThreadRow
from agent_comms.registry.threads import ExternalThread
from conftest import installed_comms
import pickle
from types import SimpleNamespace
from agent_comms.registry import activity
from agent_comms.registry.activity import ActivityState, ObservedActivity
from agent_comms.registry.registry_names import DeletedThread
from agent_comms.registry.roster_visibility import DEFAULT_ROSTER
from agent_comms.registry.thread_presentation import NoThreadPresentation, ThreadRetired
from agent_comms.registry.thread_text import GivenThreadText
from agent_comms.registry.threads import ExternalThread, NativeThread
from agent_comms.ui_model.observation import (
    ObservationProcess,
    ObserveThreads,
    ObserveViews,
    ReadNotifications,
    ThreadPresented,
    ThreadsObserved,
    ViewsRetired,
)
from agent_comms.ui_model.observation_service import (
    LocalRouteObservation,
    ThreadReading,
)
from agent_comms.ui_model.status import OpenThreadStatus
from observed_queue import ObservedQueue
from pathlib import Path
from agent_comms.messaging.display_references import CurrentDisplayReferences
from agent_comms.storage.locked_store import RegistryFile
import os
import time
from agent_comms.cli_bridges.codex_protocol import ItemStream, RpcNotification
from agent_comms.cli_bridges.runtime_updates import ThreadOutput
from agent_comms.comms import client_wire
from agent_comms.execution.process_platform import ProcessIdentity
from agent_comms.registry.activity import ActivityState
from agent_comms.registry.thread_status import PausedBridgeThreadStatus
from dataclasses import dataclass, field
from enum import IntEnum
from typing import Annotated
from python_introspect.nominal.field_codec import FieldCodec, WireRequired
from agent_comms.registry.thread_creation import (
    CreationSeconds,
    CreationTime,
    RecordedCreationTime,
)
from agent_comms.registry.thread_identity import RecordedThreadIncarnation
from agent_comms.team.standing_rules import StandingRule
import argparse
from agent_comms.execution.pi_vocabulary import ServiceTier
from python_introspect.nominal.field_codec import FieldCodec
from agent_comms.registry.native_settings import NativeThreadDefaults
from agent_comms.registry.thread_model import DeclaredModel
from agent_comms.registry.thread_settings import ThreadSettings
from contextlib import AsyncExitStack, aclosing
from bus_record_fixture import append_reply
from agent_comms.registry.peer_relevance import GoalContactRelevance
from agent_comms.registry.relationship_store import MutualThreadRelation
from agent_comms.registry.relationships import RelationRecord
from agent_comms.registry.threads import ChosenModel
from agent_comms.errors import RelationViolationError
from agent_comms.registry.activity import (
    Activity,
    ActivityState,
    DrainReadiness,
    NativeInputDrainDiagnostic,
    ObservedActivity,
    StoppedDrainDiagnostic,
    UnavailableDrainDiagnostic,
)
from agent_comms.registry.thread_identity import (
    OwnerIdentity,
    RecordedThreadIncarnation,
)
from agent_comms.execution.turn_failure import NativePiTerminalFailure
from agent_comms.registry.owner_release import (
    NoRelease,
    OwnerReleaseEvidence,
)
import sqlite3
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from agent_comms.coordination.coordinator import Coordination
from agent_comms.execution.pi_vocabulary import OffThinkingLevel
from bus_history import read_history
from test_coordinated_runtime import tmp_path as private_root_fixture
from agent_comms.execution.turn_lease import (
    ActiveTurn,
    NoFinishedTurn,
)
from agent_comms.nominal.field_codec import TurnId
from agent_comms.registry.thread_identity import (
    ReportedTools,
    ToolName,
    UnreportedTools,
)
from agent_comms.registry.thread_status import StoppedThreadStatus
from agent_comms.registry.thread_settings import ContextEditPolicy
from agent_comms.registry.threads import NativeThread, Thread


# --- test_activity_index.py ---

@pytest.fixture
def activity_store(tmp_path):
    return ActivityStore(tmp_path)


def test_emit_and_current_return_the_declared_activity_row(activity_store):
    first = Activity("worker", ActivityState.THINKING)
    activity_store.emit(first)
    assert activity_store.current("worker") == ActivityRow.of(first)
    latest = first.with_status(ActivityState.WORKING, "read source")
    activity_store.emit(latest)
    assert ActivityStore(activity_store.root).current("worker") == ActivityRow.of(latest)
    with activity_store.snapshot() as db:
        assert ActivityRow.count(db) == 1


def test_retiring_activity_removes_the_row(activity_store):
    activity_store.emit(Activity("worker", ActivityState.WORKING, "read source"))
    activity_store.emit(Activity("worker", ActivityState.DELETED))
    assert activity_store.current("worker") == Activity.absent("worker")


def test_rename_moves_current_activity_without_changing_its_fields(activity_store):
    event = Activity("before", ActivityState.WORKING, "read source")
    activity_store.emit(event)
    activity_store.rename_thread("before", "after")
    assert activity_store.current("before") == Activity.absent("before")
    assert activity_store.current("after") == ActivityRow.of(replace(event, thread="after"))
    with activity_store.snapshot() as db:
        assert ActivityRow.count(db) == 1


def test_cohort_capture_batches_original_rows_and_preserves_expiry(activity_store):
    names = tuple(f"worker-{index}" for index in range(66))
    for index, name in enumerate(names):
        activity_store.emit(Activity(name, ActivityState.THINKING,
                                     timestamp=0.0 if index < 2 else 1000.0))
    with activity_store.snapshot() as db:
        queries = []
        db.set_trace_callback(queries.append)
        with patch.object(activity_store, "snapshot", return_value=nullcontext(db)), patch(
            "agent_comms.registry.activity.time.time", return_value=1001.0
        ):
            capture = activity_store.captured_for(
                (*names, names[2], "missing"), active=frozenset((names[1],)))
        db.set_trace_callback(None)
    assert tuple(capture.activity) == (*names, "missing")
    assert capture.activity[names[0]].state is ActivityState.IDLE
    assert capture.activity[names[0]].timestamp == 0.0
    assert capture.activity[names[1]].state is ActivityState.THINKING
    assert capture.activity["missing"] == Activity.absent("missing")
    assert capture.expires_at == 1120.0
    reads = [sql for sql in queries if sql.startswith(("SELECT", "WITH"))
             and f'"{ActivityRow.declared_name}"' in sql]
    assert len(reads) == 1


def test_concurrent_update_applies_each_transition_once(activity_store):
    activity_store.emit(Activity("worker", ActivityState.WORKING, "0"))
    start = Barrier(2)

    def write():
        observations = []

        def advance(current):
            observations.append(current.detail)
            return current.with_status(ActivityState.WORKING, str(int(current.detail) + 1))

        start.wait(timeout=5)
        assert ActivityStore(activity_store.root).update("worker", advance)
        return observations

    with ThreadPoolExecutor(max_workers=2) as writers:
        written = tuple(writers.map(lambda _: write(), range(2)))
    assert sorted(written) == [["0"], ["1"]]
    assert activity_store.current("worker").detail == "2"


# --- test_birthless_declarations.py ---

@pytest.mark.parametrize('birth,member,decoded_name', [
    (-2.0, CoreWatcherIncarnation, 'core_watcher'),
    (-1.0, DeletedThreadIncarnation, 'original'),
    (0.0, UnrecordedThreadIncarnation, 'original'),
    (1.0, RecordedThreadIncarnation, 'original'),
])
def test_external_birth_markers_survive_wire_and_cli_boundaries(birth, member, decoded_name):
    wire = {'name': 'original', 'created_at': birth}
    identity = ThreadIncarnation.from_wire(wire)
    assert type(identity) is member
    assert identity.to_wire() == {**wire, 'name': decoded_name}
    assert ThreadIncarnation.from_arguments(identity.cli_arguments) == identity
    renamed = identity.renamed('renamed')
    assert type(renamed) is member
    assert renamed.to_wire() == {**wire, 'name': 'renamed'}


@pytest.mark.parametrize('birth', [-3.0, float('inf'), float('nan')])
def test_unknown_nonrecorded_birth_cannot_create_a_live_identity(birth):
    with pytest.raises(ValueError):
        ThreadIncarnation.from_wire({'name': 'unknown', 'created_at': birth})


# --- test_busy_history_loading.py ---

def saved_history(tmp_path):
    comms = wire(tmp_path / "wire")
    session = tmp_path / "saved.jsonl"
    timestamp = "2026-10-20T00:00:00.000Z"
    session.write_text("".join(json.dumps(record) + "\n" for record in (
        {"type": "session", "version": 3, "id": "saved-session", "timestamp": timestamp},
        {"type": "message", "id": "saved-answer", "parentId": None, "timestamp": timestamp,
         "message": {"role": "assistant", "content": [{"type": "text", "text": "Saved answer"}]}},
    )))
    comms.registry.declare(NativeThread('saved', frozenset(), Checkout(tmp_path), session_file=RegistrySessionLocation.from_path(str(session), comms.root)))
    comms.registry.store.prepare_native_root()
    return comms, session


@pytest.mark.parametrize("error", [GeneratorExit(), asyncio.CancelledError(), RuntimeError("original caller failure")])
async def test_awaited_scope_preserves_exit_and_closes_once(comms, monkeypatch, error):
    from multiprocessing.connection import Connection

    process = LocalRouteObservation.awaited(comms.route)
    original = Connection.close
    closes = []

    def closed(connection):
        if connection is process.connection:
            closes.append(connection)
        return original(connection)

    monkeypatch.setattr(Connection, "close", closed)
    with pytest.raises(type(error)) as raised:
        async with process:
            raise error
    assert raised.value is error
    await process.close()
    assert closes == [process.connection]
    assert process.connection.closed and process.peer.process.exitcode == 0


def test_observer_start_failure_releases_both_real_pipe_endpoints(comms, monkeypatch):
    from multiprocessing.process import BaseProcess

    endpoints = []
    failure = OSError("original spawn failure")

    def failed(process):
        endpoints.extend(process._args[1:])
        raise failure

    # Inspect the actual Pipe endpoints without replacing their implementation.
    from multiprocessing.connection import Connection
    close = Connection.close
    closed = []

    def closing(connection):
        closed.append(connection)
        return close(connection)

    monkeypatch.setattr(Connection, "close", closing)
    monkeypatch.setattr(BaseProcess, "start", failed)
    with pytest.raises(OSError) as raised:
        ObservationProcess(LocalRouteObservation(comms.route))
    assert raised.value is failure
    assert len(closed) == 2 and all(connection.closed for connection in closed)
    assert endpoints and endpoints[0] in closed


def test_viewer_reset_with_unread_observations_ends_the_service(comms):
    import multiprocessing


    connection, viewer = multiprocessing.get_context("spawn").Pipe()
    with connection, viewer:
        service = ObservationService(comms, connection)
        connection.send(RevisionObserved(comms.views.revision()))
        viewer.close()  # The unread observation makes the real socketpair reset.
        service.receive()
        assert service.closed and service.changed.is_set()


async def test_peer_write_failure_retires_once_and_cancels_owner_reads(comms):
    import multiprocessing


    connection, viewer = multiprocessing.get_context("spawn").Pipe()
    with connection, viewer:
        service = ObservationService(comms, connection)
        asking = asyncio.create_task(asyncio.Event().wait())
        service.concurrent_reads[7] = asking
        viewer.close()
        # The real Connection pickler exports a BytesIO memoryview for this payload.
        service.send(ReadRefused(1, RuntimeError("large"), "x" * 20_000))
        await service.write_one()
        assert service.closed and service.changed.is_set()
        assert asking.cancelling() == 1
        service.retire()
        service.send(NothingAnswered(2))
        service.receive()
        assert asking.cancelling() == 1
        with pytest.raises(asyncio.CancelledError):
            await asking


async def test_owner_reply_uses_the_same_peer_retirement(comms):
    import multiprocessing


    connection, viewer = multiprocessing.get_context("spawn").Pipe()
    with connection, viewer:
        service = ObservationService(comms, connection)
        # Owner reads live in the service's task group, which only its run enters.
        async with service.tasks:
            # A real missing-owner refusal still has to be sent through the shared endpoint.
            request = ReadOwnerOperation(str(comms.root), UnrecordedThreadIncarnation("missing"),
                                         request_id=7, operation=OwnerGoalRead())
            service.accept(request)
            asking = service.concurrent_reads[7]
            viewer.close()
            async with asyncio.timeout(5):
                await asking
        await service.write_one()
        assert not service.concurrent_reads
        assert service.closed and service.changed.is_set()


async def test_awaited_notifications_then_immediate_close_retires_successfully(comms):
    async with LocalRouteObservation.awaited(comms.route) as process:
        assert (await process.read(ReadNotifications(str(comms.root), LiveNotificationRead(())))).outcomes == {}
    assert process.connection.closed and process.peer.process.exitcode == 0
    assert not process.reads


async def test_local_pipe_corruption_is_not_peer_retirement(comms):
    import multiprocessing


    connection, viewer = multiprocessing.get_context("spawn").Pipe()
    with connection, viewer:
        service = ObservationService(comms, connection)
        connection.close()
        service.send(NothingAnswered(1))
        with pytest.raises(OSError):
            await service.write_one()
        assert not service.closed


async def test_busy_notification_observation_retries_without_revision_change(tmp_path, monkeypatch):
    """A notification read deferred by transient store contention must retry via retry_busy
    once contention clears, without stranding on Checking until an unrelated store commit."""
    comms, _session = saved_history(tmp_path)
    sender = comms.messaging.user_identity(Checkout(tmp_path)).name
    sent = comms.messaging.send("saved", sender, "ping").message
    original_apply = LiveNotificationRead.apply
    attempts = 0

    def busy_once(self, bus_comms, reader):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise CoordinationReadUnavailable("transient contention")
        return original_apply(self, bus_comms, reader)

    monkeypatch.setattr(LiveNotificationRead, "apply", busy_once)
    request = ReadNotifications(str(comms.root), LiveNotificationRead((sent.reference,)))
    client, server = Pipe()
    with client, server:
        service = ObservationService(comms, server)
        service.accept(ObserveNotifications(frozenset((request,))))
        runner = asyncio.create_task(service.run())
        try:
            async with asyncio.timeout(5):
                while True:
                    if client.poll(0.05):
                        item = client.recv()
                        if isinstance(item, NotificationsObserved) and (
                            sent.reference.seq, sent.reference.message_id
                        ) in item.outcomes:
                            break
                    await asyncio.sleep(0.02)
            assert attempts == 2
        finally:
            service.retire()
            await asyncio.wait_for(runner, timeout=5)
            comms.views.transcript_reads.close()


# --- test_channel_clock_reads.py ---

def forbid(owner: object, name: str, monkeypatch: pytest.MonkeyPatch) -> None:
    def forbidden(*_args: object, **_kwargs: object) -> None:
        raise AssertionError(f"{name} ran on an inbox read")

    monkeypatch.setattr(owner, name, forbidden)


def test_an_inbox_read_reads_only_its_own_channel_clock(tmp_path, monkeypatch):
    comms = installed_comms(tmp_path / "wire")
    comms.registry.declare(ExternalThread("reader", frozenset({"api"}), Checkout(comms.root)))
    comms.registry.declare(ExternalThread("writer", frozenset({"api"}), Checkout(comms.root)))
    comms.messaging.send("writer", "#api", "hello")

    forbid(BusActivityIndex, "clocks", monkeypatch)
    assert len(comms.bus.inbox("reader").page.messages) == 1


def test_a_channel_with_only_activity_left_still_resolves_from_its_own_row(tmp_path, monkeypatch):
    comms = installed_comms(tmp_path / "wire")
    comms.registry.declare(ExternalThread("writer", frozenset({"api"}), Checkout(comms.root)))
    comms.messaging.send("writer", "#api", "hello")
    comms.channels.delete_tag("api")

    forbid(BusActivityIndex, "clocks", monkeypatch)
    assert isinstance(comms.bus.require_channel("api"), RetiredTagChannel)
    with pytest.raises(UnknownChannelError):
        comms.bus.require_channel("#never-used")


def test_sender_bindings_decode_no_thread_row(tmp_path, monkeypatch):
    comms = installed_comms(tmp_path / "wire")
    for name in ("alpha", "beta"):
        comms.registry.declare(ExternalThread(name, frozenset(), Checkout(comms.root)))
    comms.registry.rename("beta", "beta-renamed")
    expected = comms.registry.snapshot().sender_bindings

    forbid(StoredThreadRow.thread, "func", monkeypatch)
    assert Registration(comms.registry.store.path).snapshot().sender_bindings == expected


# --- test_deleted_thread_observation.py ---

def declare(comms, *names):
    for name in names:
        comms.registry.declare(NativeThread(name, frozenset(), Checkout(comms.root.parent)))


def observe(reading, comms):
    return next(result for result in reading.read(comms, comms.views.revision())
                if isinstance(result, ThreadsObserved))


def test_observer_reports_a_deleted_thread(comms):
    declare(comms, 'surviving', 'deleted')
    names = frozenset({'surviving', 'deleted'})
    reading = ThreadReading(ObserveThreads(names))
    status = OpenThreadStatus(lambda callback: callback())
    status.observed(observe(reading, comms))
    comms.registry.remove('deleted')
    comms.agents.set_activity('surviving', ActivityState.IDLE)
    snapshot = comms.registry.snapshot()
    assert tuple(thread.name for thread in snapshot.visible_threads(DEFAULT_ROSTER, names=names)) == ('surviving',)
    result = pickle.loads(pickle.dumps(observe(reading, comms)))
    assert isinstance(result.activity['surviving'], ObservedActivity)
    assert result.activity['surviving'].thread == 'surviving'
    assert result.activity['deleted'] == DeletedThread('deleted')
    assert isinstance(result.results['deleted'], ThreadPresented)
    assert result.results['deleted'].presentation == NoThreadPresentation()
    status.observed(result)
    assert isinstance(status.rows.rows['deleted'].status, ThreadRetired)
    previous = result.activity['surviving'].timestamp
    comms.agents.set_activity('surviving', ActivityState.IDLE)
    list(reading.read(comms, comms.views.revision()))
    assert reading.observed.activity['surviving'].timestamp > previous
    assert reading.observed.activity['deleted'] == DeletedThread('deleted')


def test_snapshot_keeps_alias_activity_and_reports_names_absent_after_deletion(comms):
    declare(comms, 'original', 'surviving')
    comms.registry.rename('original', 'renamed')
    names = ('original', 'renamed', 'surviving')
    before = comms.registry.snapshot()
    acquired = before.observed_activity(comms.agents, names).activity
    assert acquired['original'] == acquired['renamed']
    assert acquired['original'].thread == 'renamed'
    comms.registry.remove('renamed')
    after = comms.registry.snapshot()
    acquired = after.observed_activity(comms.agents, names).activity
    assert acquired['original'] == DeletedThread('original')
    assert acquired['renamed'] == DeletedThread('renamed')
    assert isinstance(acquired['surviving'], ObservedActivity)
    # The old immutable cut still declares the original thread; the new cut does not.
    assert tuple(thread.name for thread in before.visible_threads(DEFAULT_ROSTER, names=names)) == ('renamed', 'surviving')
    assert tuple(thread.name for thread in after.visible_threads(DEFAULT_ROSTER, names=names)) == ('surviving',)


async def test_observer_process_survives_deleted_interest_and_keeps_serving(comms):
    declare(comms, 'surviving', 'deleted')
    original = comms.registry.require('deleted').incarnation
    names = frozenset({'surviving', 'deleted'})
    delivered = ObservedQueue()
    async with ObservationProcess(LocalRouteObservation(comms.route)) as process:
        process.start_receiving(delivered.observed, delivered.failed)
        process.request(ObserveThreads(names))
        process.request(ObserveViews(frozenset({original}), frozenset()))
        await delivered.until(lambda result: isinstance(result, ThreadsObserved) and result.changed == names)
        comms.registry.remove('deleted')
        missing = None
        retired = None
        async with asyncio.timeout(30):
            while missing is None or retired is None:
                result = await delivered.next()
                if isinstance(result, ThreadsObserved) and 'deleted' in result.changed:
                    missing = result
                elif isinstance(result, ViewsRetired):
                    retired = result
        assert missing.activity['deleted'] == DeletedThread('deleted')
        assert isinstance(missing.results['deleted'], ThreadPresented)
        assert missing.results['deleted'].presentation == NoThreadPresentation()
        assert retired.retired.threads == frozenset({original})
        surviving = comms.registry.require('surviving')
        comms.registry.declare(replace(surviving, title=GivenThreadText('Still updating after deletion')))
        updated = await delivered.until(lambda result: isinstance(result, ThreadsObserved)
                                        and 'surviving' in result.changed)
        assert isinstance(updated.activity['surviving'], ObservedActivity)
        assert process.peer.process.is_alive()
        async with asyncio.timeout(30):
            assert (await process.read(ReadNotifications(str(comms.root), LiveNotificationRead(())))).outcomes == {}


def test_one_revision_captures_each_thread_activity_once(comms):
    """Every notification request and thread read asked the activity and room stores again:
    376 opens a second on Tristan's observer. A revision now answers each name once."""
    declare(comms, 'surviving')
    comms.agents.set_activity('surviving', ActivityState.IDLE)
    revision = comms.views.revision()
    first = comms.views.observed_activity(revision, ('surviving', 'ghost'))
    assert set(first) == {'surviving', 'ghost'}
    comms.agents.set_activity('surviving', ActivityState.WORKING)
    assert comms.views.observed_activity(revision, ('surviving',)) == {'surviving': first['surviving']}
    later = comms.views.observed_activity(comms.views.revision(), ('surviving',))
    assert later['surviving'].timestamp > first['surviving'].timestamp


def test_activity_capture_survives_unrelated_revisions_and_reads_new_names(comms, monkeypatch):
    declare(comms, 'surviving', 'other')
    comms.agents.set_activity('surviving', ActivityState.IDLE)
    snapshot_type = type(comms.registry.snapshot())
    original = snapshot_type.observed_activity
    captures = []

    def captured(snapshot, agents, names):
        captures.append(frozenset(names))
        return original(snapshot, agents, names)

    monkeypatch.setattr(snapshot_type, 'observed_activity', captured)
    revision = comms.views.revision()
    first = comms.views.observed_activity(revision, ('surviving',))
    for _ in range(20):
        revision = replace(revision, bus_seq=revision.bus_seq + 1)
        assert comms.views.observed_activity(revision, ('surviving',)) == first
    assert captures == [frozenset({'surviving'})]
    assert set(comms.views.observed_activity(revision, ('surviving', 'other'))) == {'surviving', 'other'}
    assert captures[-1] == {'other'}
    comms.agents.set_activity('surviving', ActivityState.WORKING)
    changed = comms.views.observed_activity(comms.views.revision(), ('surviving',))
    assert changed['surviving'].timestamp > first['surviving'].timestamp
    assert len(captures) == 3


def test_a_busy_capture_ends_when_its_row_turns_stale_on_an_unchanged_revision(comms, monkeypatch):
    """A busy row turning idle with age moves no revision field, so a quiet bus showed an
    external thread working forever. The capture now expires with its earliest busy row."""
    clock = [1_000_000.0]
    monkeypatch.setattr(activity, 'time', SimpleNamespace(time=lambda: clock[0]))
    comms.registry.declare(ExternalThread('cli', frozenset(), Checkout(comms.root.parent)))
    comms.agents.set_activity('cli', ActivityState.WORKING)
    revision = comms.views.revision()
    assert comms.views.observed_activity(revision, ('cli',))['cli'].state.busy
    clock[0] = comms.agents.activity.stale_at(comms.agents.activity.current('cli'), active=False) + 1
    assert comms.views.revision() == revision
    assert not comms.views.observed_activity(revision, ('cli',))['cli'].state.busy


# --- test_display_reference_identity.py ---

def test_references_name_every_identity_without_decoding_a_row(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    written = Registration(RegistryFile.path_in(tmp_path / "written"))
    for name in ("alpha", "beta"):
        written.declare(ExternalThread(name, frozenset(), Checkout(tmp_path)))
    written.rename("beta", "beta-renamed")
    expected = {name: thread.incarnation for name, thread in written.snapshot().named_members()}

    copied = RegistryFile.path_in(tmp_path / "copied")
    written.store.retain(copied.parent)

    def decoded(_row: StoredThreadRow) -> None:
        raise AssertionError("building display references decoded a thread row")

    monkeypatch.setattr(StoredThreadRow.thread, "func", decoded)
    references = CurrentDisplayReferences.from_registry(str(tmp_path), Registration(copied).snapshot())
    assert dict(references.members) == expected


# --- test_external_compaction_activity.py ---

def test_connected_compaction_stays_current_until_source_ends_or_reader_pauses(tmp_path, monkeypatch):
    clock = [time.time()]
    monkeypatch.setattr(activity, 'time', SimpleNamespace(time=lambda: clock[0]))
    with client_wire(tmp_path) as comms:
        comms.registry.declare(ExternalThread('cli', frozenset(), Checkout(tmp_path)))
        output = ThreadOutput(comms.transcripts.external('cli'), comms.agents)
        stream = ItemStream('session')

        def receive(method, **params):
            update = stream.receive(RpcNotification(
                method=method, params={'threadId': 'session', **params}))
            assert update is not None
            output.publish_batch([update])

        def observed():
            return comms.views.observed_activity(comms.views.revision(), ('cli',))['cli']

        with comms.registry.external_process('cli', ProcessIdentity.capture(os.getpid())):
            receive('item/started', turnId='turn', startedAtMs=int(clock[0] * 1000),
                    item={'type': 'contextCompaction', 'id': 'compact'})
            revision = comms.views.revision()
            clock[0] += 181
            assert comms.views.revision() == revision
            current = observed()
            assert current.state is ActivityState.WORKING
            assert current.detail == 'Compacting context'
            assert current.presentation('cli').summary == 'Working · Compacting context'

            receive('turn/completed', turn={'id': 'turn'})
            assert observed().state is ActivityState.IDLE

            receive('item/started', turnId='next', startedAtMs=int(clock[0] * 1000),
                    item={'type': 'contextCompaction', 'id': 'next-compact'})
            comms.registry.register(comms.registry.require('cli'), PausedBridgeThreadStatus())
            clock[0] += 181
            assert observed().state is ActivityState.IDLE


# --- test_field_codec_comparison.py ---

@dataclass(frozen=True)
class Observation:
    owner: RecordedThreadIncarnation
    revision: int
    reader: object = field(compare=False, repr=False)


@pytest.mark.parametrize("wrap", (
    lambda value: (value,),
    lambda value: [value],
    lambda value: frozenset((value,)),
    lambda value: {"observation": value},
))
def test_comparison_recurses_through_container_and_record_declarations(wrap):
    original = Observation(RecordedThreadIncarnation("before", 123.0), 1, object())
    renamed = Observation(RecordedThreadIncarnation("after", 123.0), 1, object())
    changed = Observation(RecordedThreadIncarnation("after", 123.0), 2, object())
    assert original == renamed and original != changed
    before, after, revised = (FieldCodec.comparison_digest(wrap(value))
                              for value in (original, renamed, changed))
    assert before == after and before != revised


class Position(IntEnum):
    FIRST = 1


@pytest.mark.parametrize("value", (Position.FIRST, 1, True, "value", Path("nested/path")))
def test_inherited_origin_does_not_replace_exact_scalar_or_enum_declarations(value):
    encoded = FieldCodec.encode(value, type(value))
    assert FieldCodec.decode(type(value), encoded) == value


def test_unordered_comparison_is_independent_of_insertion_order():
    left = {"first": frozenset(("b", "a")), "second": 2}
    right = {"second": 2, "first": frozenset(("a", "b"))}
    assert FieldCodec.comparison_digest(left) == FieldCodec.comparison_digest(right)


@dataclass(frozen=True)
class Born:
    created_at: Annotated[CreationTime, CreationSeconds, WireRequired()]


def test_represented_scalar_compares_through_its_declared_representation():
    recorded = Born(RecordedCreationTime(12.5))
    digest = FieldCodec.comparison_digest(recorded)
    assert digest == FieldCodec.comparison_digest(Born(RecordedCreationTime(12.5)))
    assert digest != FieldCodec.comparison_digest(Born(RecordedCreationTime(13.0)))


class Unowned:
    """A compared type the codec has no owner for."""


@dataclass(frozen=True)
class HoldsUnowned:
    label: str
    unowned: Unowned


def test_comparison_compiles_every_compared_field_and_refuses_an_unowned_type():
    with pytest.raises(TypeError, match="Unowned"):
        FieldCodec.compile_comparison(HoldsUnowned)
    assert StandingRule.names()  # discovery compiles every rule's comparison


# --- test_json_flag_record.py ---

@pytest.fixture(params=[
    (NativeThreadDefaults, NativeThreadDefaults(model=DeclaredModel('selected/model'), service_tier=ServiceTier.PRIORITY),
     NativeThreadDefaults(model=DeclaredModel('default/model'))),
    (RecordedThreadIncarnation, RecordedThreadIncarnation("selected-owner", 1.0),
     RecordedThreadIncarnation("default-owner", 2.0)),
])
def selected_record(request):
    return request.param


def test_records_round_trip_through_the_field_codec_and_flags(selected_record):
    record_type, selected, _ = selected_record
    assert json.loads(selected.to_json()) == FieldCodec.encode(selected)
    assert selected.cli_arguments == (record_type.value_flag, selected.to_json())
    assert record_type.from_json(selected.to_json()) == selected


def test_present_flags_replace_the_default_and_missing_flags_do_not_guess(selected_record):
    record_type, selected, default = selected_record
    assert record_type.from_arguments(selected.cli_arguments, default) == selected
    assert record_type.from_arguments(("unrelated-command", "--other-flag"), default) is default
    with pytest.raises(ValueError):
        record_type.from_arguments(())


def test_malformed_explicit_flags_never_return_a_default(selected_record):
    record_type, _, default = selected_record
    for arguments in ((record_type.value_flag,), (record_type.value_flag, "not json"),
                      (record_type.value_flag, '{"unknown":true}')):
        with pytest.raises(argparse.ArgumentError):
            record_type.from_arguments(arguments, default)


def test_required_parser_attachment_uses_the_declared_flag_and_destination(selected_record):
    record_type, selected, _ = selected_record
    parser = argparse.ArgumentParser()
    record_type.add_cli_arguments(parser, required=True, dest="selected")
    assert parser.parse_args(selected.cli_arguments).selected == selected
    with pytest.raises(SystemExit) as missing:
        parser.parse_args(())
    assert missing.value.code == 2


def test_settings_schema_still_comes_only_from_its_declared_data_fields():
    assert FieldCodec.record_schema(NativeThreadDefaults)["properties"].keys() == (
        FieldCodec.record_schema(ThreadSettings)["properties"].keys())


# --- test_message_bus_watch_seq.py ---

@pytest.mark.asyncio
async def test_real_message_bus_watch_recipient_suffix_and_rollback(bus):
    root = bus.path.parent
    registry = Registration(RegistryFile.path_in(root))
    people = {
        name: registry.declare(NativeThread(
            name, frozenset(), Checkout(root))).incarnation.require_recorded()
        for name in ("sender", "target", "idle")
    }
    messages = wire(root)
    primers = {
        name: append_reply(bus, people["sender"], people[name], f"prime {name}")
        for name in ("target", "idle")
    }
    tasks = []
    async with AsyncExitStack() as resources:
        streams = {
            name: await resources.enter_async_context(aclosing(messages.watch(name)))
            for name in ("target", "idle")
        }
        try:
            # A real first output proves native registration and the entire
            # inbox path are live before testing a subsequent committed wake.
            for name, stream in streams.items():
                first = await asyncio.wait_for(anext(stream), 5)
                assert first.reference == primers[name].reference
            target = asyncio.create_task(anext(streams["target"]))
            idle = asyncio.create_task(anext(streams["idle"]))
            tasks.extend((target, idle))
            await asyncio.sleep(0)
            assert not target.done() and not idle.done()

            first = append_reply(bus, people["sender"], people["target"], "new first")
            second = append_reply(bus, people["sender"], people["target"], "new second")
            assert (await asyncio.wait_for(target, 5)).reference == first.reference
            assert (await asyncio.wait_for(anext(streams["target"]), 5)).reference == second.reference
            target = asyncio.create_task(anext(streams["target"]))
            tasks.append(target)
            await asyncio.sleep(0)

            before = bus.revision()

            def rolled_back(seq, db):
                raise ValueError("controlled append rollback")

            with pytest.raises(ValueError, match="controlled append rollback"):
                bus.append(rolled_back)
            assert bus.revision() == before
            done, _ = await asyncio.wait((target, idle), timeout=0.2)
            assert not done, "unaddressed or rolled-back append yielded a message"
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)


# --- test_mutual_relation_identity.py ---

def test_new_relation_reuses_owned_incident_and_counterpart_behavior(*, thread_registration):
    first = NativeThread('first', frozenset(), Checkout(Path('/wt')), created_at=1)
    second = NativeThread('second', frozenset(), Checkout(Path('/wt')), created_at=2)
    replacement = NativeThread('second', frozenset(), Checkout(Path('/wt')), created_at=3)

    class ReviewRelation(MutualThreadRelation):
        relevance = GoalContactRelevance
        note = "Reviewing"

        def record(self, peer):
            return RelationRecord(peer.name, self.relevance, first.name, None, self.note, ())

        @property
        def owner_incarnation(self):
            return first.incarnation

        @property
        def peer_incarnation(self):
            return second.incarnation

    relation = ReviewRelation()
    assert relation.incident(first) and relation.incident(second)
    assert relation.counterpart(first) == second.incarnation
    assert relation.counterpart(second) == first.incarnation
    assert not relation.incident(replacement)
    assert relation.counterpart(replacement) is None
    assert relation.record(second.incarnation).peer == "second"


# --- test_named_model_pickle.py ---

@pytest.mark.parametrize("cls", [DeclaredModel, ChosenModel])
def test_named_model_survives_pickle_round_trip(cls):
    value = cls("antigravity/claude-opus-5-5")
    restored = pickle.loads(pickle.dumps(value))
    assert restored == value
    assert type(restored) is cls
    with pytest.raises(AttributeError):
        restored.text = "other"


# --- test_native_drain_readiness.py ---

def test_native_warning_keeps_fresh_notifications_and_active_paint_available():
    owner = OwnerIdentity(RecordedThreadIncarnation('receiver', 1.0), 2)
    diagnostic = NativeInputDrainDiagnostic(
        owner, NativePiTerminalFailure.__name__, 'known provider failure', recorded_at=1.0
    )
    event = Activity('receiver', ActivityState.IDLE, diagnostic=diagnostic)
    acquired = ObservedActivity.acquire(event, owner)
    ready = acquired.readiness
    ready.require_available()
    assert acquired.source_event().diagnostic is diagnostic
    assert FieldCodec.decode(DrainReadiness, FieldCodec.encode(ready)) == ready
    busy = replace(acquired, state=ActivityState.THINKING, detail='Handling fresh input')
    assert busy.presentation('receiver').status.details == (diagnostic.summary,)
    idle = acquired.presentation('receiver')
    assert idle.status.details == (diagnostic.summary,)
    successor = replace(owner, generation=3)
    assert not ObservedActivity.acquire(event, successor).readiness.source_diagnostic().holds_event_current()


@pytest.mark.parametrize('kind', [UnavailableDrainDiagnostic, StoppedDrainDiagnostic])
def test_real_inbox_failures_refuse_without_owning_message_labels(kind):
    owner = OwnerIdentity(RecordedThreadIncarnation('receiver', 1.0), 2)
    ready = kind(owner, 'OSError', 'real read failure', recorded_at=1.0).readiness_for(owner)
    with pytest.raises(RelationViolationError):
        ready.require_available()
    assert ready.presentation(
        Activity('receiver', ActivityState.IDLE).ordinary_presentation('receiver')
    ).status.details == (ready.diagnostic.summary,)


# --- test_owner_release_store.py ---

def test_release_survives_metadata_changes_and_reads_only_its_row(tmp_path):
    comms = wire(tmp_path)
    originals = [comms.registry.declare(NativeThread(name, frozenset(), Checkout(tmp_path)))
                 for name in ('worker', 'other')]
    before = comms.registry.snapshot()
    generation = before.claim_generation('worker')
    for thread in originals:
        comms.owners.stop(thread.name)
    snapshot = comms.registry.snapshot()
    # Stopping a thread with no live owner records no release (test_owner_release_restart),
    # so this store test writes each release through the store's own writer.
    comms.owners.releases.record(snapshot, tuple(
        (thread, before.claim_generation(thread.name)) for thread in originals))
    current = snapshot.threads['worker']
    comms.registry.register(replace(current, title=GivenThreadText('changed title'), task=GivenThreadText('changed task')),
                            status=snapshot.statuses['worker'])
    releases = comms.owners.releases
    # An invalid unrelated row must not even be decoded by this lookup.
    with releases.writing() as db:
        OwnerReleaseEvidence.update(db, where='name=?', parameters=('other',), after=0)
    record = releases.read_many(('worker',))['worker']
    assert record.current(comms.registry.snapshot(), originals[0], generation)
    assert record.incarnation() == originals[0].incarnation
    assert record.process_identity == originals[0].process_identity
    releases.remove_threads((originals[0],))
    assert isinstance(releases.read_many(('worker',))['worker'], NoRelease)


def test_empty_release_store_is_not_proof(tmp_path):
    comms = wire(tmp_path)
    thread = comms.registry.declare(NativeThread('worker', frozenset(), Checkout(tmp_path)))
    record = comms.owners.releases.read_many((thread.name,))[thread.name]
    assert isinstance(record, NoRelease)
    assert not record.current(comms.registry.snapshot(), thread, 1)
    assert not record.matches(thread)
    with comms.owners.releases.snapshot() as db:
        assert OwnerReleaseEvidence.count(db) == 0


# --- test_private_runtime_bootstrap_native.py ---

tmp_path = private_root_fixture


@pytest.mark.parametrize("base_only_owner", [False, True])
def test_production_peer_wake_and_restart(tmp_path, monkeypatch, base_only_owner):
    package = os.environ.get("AC_NATIVE_COPIED_PACKAGE")
    if not package:
        pytest.skip("Prepared native package required")
    requests = []
    failures = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            try:
                request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                assert self.headers["Authorization"] == "Bearer offline-only-fixture"
                assert request["model"] == "fixture"
                requests.append(request)
                assert len(requests) <= 2, "Restart or idle owner replayed an input"
                chunk = {
                    "id": f"bootstrap-{len(requests)}",
                    "object": "chat.completion.chunk",
                    "created": 1,
                    "model": "fixture",
                    "choices": [
                        {
                            "index": 0,
                            "delta": {
                                "role": "assistant",
                                "content": f"BOOTSTRAP_REPLY_{len(requests)}",
                            },
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": {"prompt_tokens": 100, "completion_tokens": 10, "total_tokens": 110},
                }
                body = f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n".encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            except Exception as error:
                failures.append(repr(error))
                self.send_error(400, "Loopback assertion failed")

        def log_message(self, *_args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    serving = threading.Thread(target=server.serve_forever, daemon=True)
    serving.start()
    config = tmp_path / "pi"
    config.mkdir(mode=0o700)
    (config / "models.json").write_text(
        json.dumps(
            {
                "providers": {
                    "selected-offline": {
                        "baseUrl": f"http://127.0.0.1:{server.server_port}/v1",
                        "api": "openai-completions",
                        "models": [
                            {
                                "id": "fixture",
                                "name": "Loopback fixture",
                                "contextWindow": 32768,
                                "maxTokens": 2048,
                            }
                        ],
                    }
                }
            }
        )
    )
    (config / "auth.json").write_text(
        json.dumps({"selected-offline": {"type": "api_key", "key": "offline-only-fixture"}})
    )
    monkeypatch.setenv("PI_CODING_AGENT_DIR", str(config))
    monkeypatch.setenv("AGENT_COMMS_AGENT_MODELS", "selected-offline/fixture")
    monkeypatch.setenv(
        "AGENT_COMMS_AGENT_ARGS", "--offline --no-extensions --no-skills --no-context-files"
    )
    for name in ("PI_PROMPT", "PI_PARENT_ID", "AGENT_COMMS_THREAD"):
        monkeypatch.delenv(name, raising=False)
    comms = wire(tmp_path / "wire")
    for name in ("sender", "recipient"):
        comms.registry.declare(
            NativeThread(name, frozenset(), Checkout(tmp_path), model=DeclaredModel('selected-offline/fixture'), thinking_level=OffThinkingLevel)
        )
    # Ordinary publication must reach the same bootstrap as explicit protocol install.
    first = comms.messaging.send("sender", "recipient", "BOOTSTRAP_FIRST").message
    if base_only_owner:
        # Model the reported partial install on this disposable root only.
        (comms.root / "coordination.sqlite3").unlink()
        with Coordination(str(comms.root / "coordination.sqlite3")):
            pass

    def until(predicate):
        deadline = time.monotonic() + 40
        while time.monotonic() < deadline:
            assert not failures, failures
            if predicate():
                return
            time.sleep(0.05)
        raise AssertionError(
            f"Native wake timed out; requests={requests!r}; "
            f"owner={comms.registry.require('recipient')!r}"
        )

    def replies():
        return [message for message in read_history(comms) if message.sender == "recipient"]

    try:
        comms.owners.start_many(("recipient",))
        until(lambda: len(replies()) == 1 and not comms.registry.require('recipient').executing)
        assert replies()[0].body == "BOOTSTRAP_REPLY_1" and replies()[0].target == "sender"
        original = comms.registry.require("recipient")
        with sqlite3.connect(comms.root / "coordination.sqlite3") as db:
            (session,) = db.execute("SELECT session_file FROM native_runtime_input").fetchone()
        assert Path(session).is_file()
        comms.owners.stop("recipient")
        assert not comms.registry.require("recipient").process_alive
        comms.owners.start_many(("recipient",))
        assert comms.registry.require("recipient").process_identity != original.process_identity
        second = comms.messaging.send("sender", "recipient", "BOOTSTRAP_SECOND").message
        until(lambda: len(replies()) == 2 and not comms.registry.require('recipient').executing)
        assert replies()[1].body == "BOOTSTRAP_REPLY_2" and replies()[1].target == "sender"
        assert len(requests) == 2 and not failures
        for request, message in zip(requests, (first, second), strict=True):
            users = [item for item in request["messages"] if item["role"] == "user"]
            assert message.body in str(users[-1]["content"])
        # Persisted current native inputs prove both source deliveries survived reopen.
        with sqlite3.connect(comms.root / "coordination.sqlite3") as db:
            rows = db.execute(
                "SELECT input_id, session_entry_id FROM native_runtime_input"
            ).fetchall()
        assert len(rows) == 2 and all(entry for _, entry in rows)
        assert len({input_id for input_id, _ in rows}) == 2
    finally:
        comms.owners.stop("recipient")
        server.shutdown()
        server.server_close()
        serving.join(timeout=2)


# --- test_project_source_identity.py ---

@pytest.fixture
def project_source(tmp_path):
    current, destination = tmp_path / "current", tmp_path / "destination"
    current.mkdir()
    destination.mkdir()
    comms = wire(tmp_path / "wire")
    original = comms.registry.declare(NativeThread("source", frozenset(), Checkout(current)))
    return comms, original, destination


def test_captured_project_target_follows_its_original_rename(project_source):
    comms, original, destination = project_source
    comms.registry.rename(original.name, "renamed")
    changed = comms.threads.set_project(original.incarnation, str(destination))
    current = comms.registry.require("renamed")
    assert changed.thread == current.name == "renamed"
    assert current.incarnation == original.incarnation
    assert current.worktree == Checkout(destination)
    assert current.earlier_projects == (original.worktree,)


def test_recreated_name_cannot_receive_the_original_project_change(project_source):
    comms, original, destination = project_source
    with comms.registry.store.editing() as edit:
        edit.document.remove(original.name)
        edit.commit()
    replacement = comms.registry.declare(NativeThread(
        original.name, frozenset(), original.worktree))
    assert replacement.incarnation != original.incarnation
    with pytest.raises(RelationViolationError):
        comms.threads.set_project(original.incarnation, str(destination))
    assert comms.registry.require(replacement.name) == replacement
    assert not comms.registry.require(replacement.name).earlier_projects


def test_same_birth_metadata_does_not_retire_a_project_target(project_source):
    comms, original, destination = project_source
    titled = comms.registry.declare(replace(original, title=GivenThreadText("new title")))
    changed = comms.threads.set_project(original.incarnation, str(destination))
    current = comms.registry.require(original.name)
    assert changed.changed and current.worktree == Checkout(destination)
    assert current.title == titled.title
    assert current.incarnation == original.incarnation


# --- test_registration_transitions.py ---

def _metadata(registry, leased, lease, tmp_path):
    return replace(leased, title=GivenThreadText('new title'), tags=frozenset({'changed'})), {}


def _session(registry, leased, lease, tmp_path):
    return replace(leased, session_file=RegistrySessionLocation.from_path(str(tmp_path / 'new.jsonl'), tmp_path)), {}


def _restart(registry, leased, lease, tmp_path):
    return leased, {'new_owner': True}


def _stop(registry, leased, lease, tmp_path):
    return leased, {'status': StoppedThreadStatus()}


def _new_turn(registry, leased, lease, tmp_path):
    assert registry.release_turn(lease)[0]
    return registry.lease_local_turn('owner', TurnId('5f54227b74fbba7743c47cd286b4873f'))[0], {}


@pytest.mark.parametrize('transition, advances_owner, preserves_record', [
    (_metadata, False, True),
    (_session, False, True),
    (_restart, True, True),
    (_stop, True, True),
    (_new_turn, False, False),
])
def test_registration_transition_preserves_or_revokes_exact_lease(
    tmp_path, transition, advances_owner, preserves_record,
):
    registry = Registration(RegistryFile.path_in(tmp_path))
    thread = NativeThread('owner', frozenset({'team'}), Checkout(tmp_path), process_identity=ProcessIdentity.capture(os.getpid()))
    registry.register(thread)
    leased, _ = registry.lease_local_turn('owner', TurnId('9b473845f684444f80a26586ae298d2b'))
    lease = leased.require_turn_lease()
    before = registry.snapshot()
    updated, kwargs = transition(registry, leased, lease, tmp_path)
    registry.register(updated, **kwargs)
    after = registry.snapshot()
    assert (after.owner_generations['owner'] > before.owner_generations['owner']) == advances_owner
    assert (after.claim_generation('owner') > before.claim_generation('owner')) == advances_owner
    assert (after.threads['owner'].turn_record == lease.record) == preserves_record
    assert (after.threads['owner'].turn_lease == lease) == (preserves_record and not advances_owner)
    # The original lease may retire a revoked record, but never attest completion
    # after restart/stop revoked its input claim.
    released, completion = registry.release_turn(lease)
    assert released == preserves_record
    assert (completion != NoFinishedTurn()) == (preserves_record and not advances_owner)


def tools(version, *names):
    return ReportedTools(version, frozenset(ToolName(name) for name in names))


@pytest.mark.parametrize('restart, before, after, lost', [
    ('new-owner', tools('1', 'a', 'b'), tools('1', 'a'), ('missing tools b; runtime 1',)),
    ('stop-start', tools('1', 'a', 'b'), tools('1', 'a'), ('missing tools b; runtime 1',)),
    ('stop-stop-start', tools('1', 'a', 'b'), tools('1', 'a'), ('missing tools b; runtime 1',)),
    ('stop-start', tools('1', 'a', 'b'), tools('1', 'a', 'b'), ()),
    ('new-owner', UnreportedTools('1'), UnreportedTools('1'), ()),
    ('new-owner', UnreportedTools('1'), UnreportedTools('2'), ('runtime 1 -> 2, tool set unreported',)),
])
def test_owner_restart_compares_tools_with_last_real_record(tmp_path, restart, before, after, lost):
    registry = Registration(RegistryFile.path_in(tmp_path))
    registry.register(NativeThread('owner', frozenset(), Checkout(tmp_path)))
    registry.observe_offered_tools(registry.require('owner').incarnation, before)
    stops = restart.count('stop')
    for _ in range(stops):
        registry.register(registry.require('owner'), status=StoppedThreadStatus())
    registry.register(registry.require('owner'), new_owner=True)
    current = registry.require('owner')
    assert current.offered_before_restart == before
    registry.observe_offered_tools(current.incarnation, after)
    assert registry.require('owner').lost_tools() == lost


def test_rename_preserves_exact_turn_release_but_not_reused_identity(tmp_path):
    registry = Registration(RegistryFile.path_in(tmp_path))
    thread = NativeThread('owner', frozenset(), Checkout(tmp_path), process_identity=ProcessIdentity.capture(os.getpid()))
    registry.register(thread)
    leased, _ = registry.lease_local_turn('owner', TurnId('058be655fae2a4c37a21d2c091ba7661'))
    lease = leased.require_turn_lease()
    registry.rename('owner', 'renamed')
    released, finished = registry.release_turn(lease)
    assert released and finished.identity.incarnation.name == 'renamed'
    next_turn, _ = registry.lease_local_turn('renamed', TurnId('058be655fae2a4c37a21d2c091ba7661'))
    assert registry.release_turn(lease) == (False, NoFinishedTurn())
    assert registry.require('renamed').turn_lease == next_turn.turn_lease


def test_idle_restart_fence_cannot_borrow_metadata_or_claim(tmp_path):
    registry = Registration(RegistryFile.path_in(tmp_path))
    registry.register(NativeThread('owner', frozenset(), Checkout(tmp_path)))
    original = registry.snapshot()
    expected = original.threads['owner']
    claim_scope = original.claim_generation('owner')
    registry.register(replace(expected, title=GivenThreadText('changed')))
    with pytest.raises(RelationViolationError):
        with registry.store.editing() as edit:
            edit.fence_restart_owners(((expected, claim_scope),))
    current = registry.require('owner')
    registry.register(current, new_owner=True)
    with pytest.raises(RelationViolationError):
        with registry.store.editing() as edit:
            edit.fence_restart_owners(((current, claim_scope),))
    generation = registry.snapshot().claim_generation('owner')
    with registry.store.editing() as edit:
        assert edit.fence_restart_owners(((current, generation),))[0][1] > generation
    assert registry.status('owner').stopped_items(True)


def test_batch_idle_fence_refuses_busy_second_without_partial_commit(tmp_path):
    registry = Registration(RegistryFile.path_in(tmp_path))
    for name in ("first", "second"):
        registry.register(NativeThread(name, frozenset(), Checkout(tmp_path), process_identity=ProcessIdentity.capture(os.getpid())))
    before = registry.snapshot()
    selected = tuple((before.threads[name], before.claim_generation(name)) for name in ("first", "second"))
    registry.lease_local_turn('second', TurnId('c9bc072f4fa8189466c2a8f2c36a56a4'))
    protected = registry.snapshot()
    with pytest.raises(RelationViolationError):
        with registry.store.editing() as edit:
            edit.fence_restart_owners(selected)
    assert registry.snapshot() == protected


def test_restart_fence_ends_a_wedged_turn_the_way_stop_does(tmp_path, monkeypatch):
    registry = Registration(RegistryFile.path_in(tmp_path))
    registry.register(NativeThread("owner", frozenset(), Checkout(tmp_path), process_identity=ProcessIdentity.capture(os.getpid())))
    registry.lease_local_turn("owner", TurnId("c9bc072f4fa8189466c2a8f2c36a56a4"))
    busy = registry.snapshot()
    selected = ((busy.threads["owner"], busy.claim_generation("owner")),)
    with pytest.raises(RelationViolationError):
        with registry.store.editing() as edit:
            edit.fence_restart_owners(selected)  # a turn that just wrote is working, not wedged
    monkeypatch.setattr(ActiveTurn, "wedged_after", 0.0)  # its transcript has been silent past the limit
    with registry.store.editing() as edit:
        edit.fence_restart_owners(selected)
    assert registry.status("owner").stopped_items(True)
    assert not registry.require("owner").executing


# --- test_registry_snapshot_revision.py ---

def test_absence_and_recreation_have_distinct_snapshots(tmp_path):
    registry = Registration(RegistryFile.path_in(tmp_path))
    empty = registry.snapshot()
    assert registry.snapshot() is empty
    registry.register(NativeThread(name="worker", tags=frozenset(), worktree=Checkout(tmp_path)))
    populated = registry.snapshot()
    assert populated is not empty
    registry.store.path.unlink()
    absent = registry.snapshot()
    assert absent is not populated
    assert not absent.threads
    assert registry.snapshot() is absent
    registry.register(NativeThread(name="new", tags=frozenset(), worktree=Checkout(tmp_path)))
    assert set(registry.snapshot().threads) == {"new"}
    assert not absent.threads


# --- test_session_components.py ---

def test_thread_service_tier_defaults_standard_and_preserves_explicit_priority(*, thread_registration):

    encoded = FieldCodec.encode(thread_registration.declare(NativeThread('legacy', frozenset(), Checkout(Path('.')))))
    assert encoded.pop("service_tier") == "standard"
    assert encoded.pop("context_edit_policy") == "optional"
    restored = FieldCodec.decode(Thread, encoded)
    assert restored.service_tier is ServiceTier.STANDARD
    assert restored.context_edit_policy is ContextEditPolicy.OPTIONAL
    priority = thread_registration.declare(NativeThread('priority', frozenset(), Checkout(Path('.')), service_tier=ServiceTier.PRIORITY))
    assert FieldCodec.decode(Thread, FieldCodec.encode(priority)).service_tier is ServiceTier.PRIORITY
    required = thread_registration.declare(NativeThread(
        'required-context-edit', frozenset(), Checkout(Path('.')),
        context_edit_policy=ContextEditPolicy.REQUIRED_EACH_TURN,
    ))
    assert FieldCodec.decode(
        Thread, FieldCodec.encode(required)
    ).context_edit_policy is ContextEditPolicy.REQUIRED_EACH_TURN
    with pytest.raises(RelationViolationError):
        priority.require_original_model_configuration(restored)


