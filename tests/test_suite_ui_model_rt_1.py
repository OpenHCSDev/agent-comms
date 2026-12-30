"""Consolidated ui_model behavioral regression suite (8 modules, 25 tests)."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from queue import SimpleQueue
from threading import Event, Thread
from agent_comms.comms import wire
from python_introspect.nominal.field_codec import MalformedRecord
from agent_comms.nominal.field_codec import AcpSessionId
from agent_comms.projects.checkouts import Checkout
from agent_comms.registry.threads import NativeThread
from agent_comms.transcript.transcript_wire import NotifiedThreadPresentation
from agent_comms.transport.tools.sidebar import (
    CommsChannelTool,
    CommsRegistrySliceTool,
    CommsThreadPresentationTool,
)
import pytest
from agent_comms.ui_model.observation import (
    CoreReadAnswered,
    CoreReadOperation,
    ObservationProcess,
    ObserverUnattached,
    UnencodableReply,
)
from agent_comms.ui_model.observation_service import LocalRouteObservation
import socket
from agent_comms.messaging.message_notification import (
    CapturedNotificationWindow,
    NoNotificationWindow,
)
from agent_comms.ui_model.observation import (
    ObserveSidebar,
    ReadAnswered,
    SidebarResult,
    ViewerEnd,
)
from agent_comms.ui_model.observation_service import (
    ObservationService,
    ServiceEnd,
)
from observation_pass_fixture import watched_pass
import multiprocessing
from agent_comms.ui_model.observation import (
    ObservationEnded,
    ObservationProcess,
    ObserverDied,
    ObserverRetired,
    StopObserving,
)
from itertools import count
from multiprocessing import Pipe
from pathlib import Path
from agent_comms.messaging.revision_views import StatusView
from agent_comms.presentation import WireRevision
from agent_comms.storage.file_observation import FileRevision
from agent_comms.ui_model.observation import (
    ObservationStep,
    ObserveNotifications,
    ObserveSidebar,
    ObserveTeamHud,
    ObserveThreads,
)
from agent_comms.ui_model.observation_service import (
    NotificationReading,
    ObservationService,
    ReadingObservation,
    SidebarReading,
    TeamHudReading,
    ThreadReading,
)
from native_unread_fixture import has_indexing_unread
from agent_comms.registry.threads import ExternalThread
from agent_comms.ui_model.sidebar import ObservedSidebar, SidebarModel
from agent_comms.ui_model.unread import ExactUnread, IndexingUnread, UnreadPresentation
from conftest import installed_comms
import pickle
from python_introspect.nominal.field_codec import FieldCodec, MalformedRecord
from agent_comms.ui_model.observation import ObserveSidebar, ViewerEnd
from agent_comms.ui_model.observation_service import ServiceEnd
from agent_comms.ui_model.observation_wire import PeerRecordUnreadable
from aiohttp import WSMsgType, web
from aiohttp.test_utils import TestClient, TestServer
from agent_comms.ui_model.observation_wire import RelayConnection, relay_frames
import errno
import io
from agent_comms.coordination.errors import ContendedRead
from agent_comms.registry.registry_store import RegistryStore
from agent_comms.storage.store_files import StoreGuard, StoreLockBusyError, StoreLockContention
from agent_comms.transport.tools.sidebar import CommsRegistryTool
from agent_comms.ui_model.observation import (
    CoreReadAnswered,
    CoreReadOperation,
    ReadBusy,
    ReadRefused,
)
from agent_comms.ui_model.observation_service import ObservationService
from test_locked_store import _hold_store_write, event, process


# --- test_core_read_reply.py ---

async def test_malformed_reply_releases_actual_waiting_worker(tmp_path, monkeypatch):
    comms = wire(tmp_path / "wire")
    comms.channels.create_tag("test-reply")
    original_received = CoreReadAnswered.received
    reply_received = Event()
    worker_finished = Event()
    errors = SimpleQueue()

    async def corrupt_reply(answer, process, observed):
        reply_received.set()
        await original_received(replace(answer, wire={"not": "a channel"}), process, observed)

    monkeypatch.setattr(CoreReadAnswered, "received", corrupt_reply)

    async with LocalRouteObservation.awaited(comms.route) as process:
        request = CoreReadOperation(str(comms.root), CommsChannelTool(name="#test-reply"))

        def ask():
            try:
                process.read_from_thread(request)
            except BaseException as error:
                errors.put(error)
            finally:
                worker_finished.set()

        worker = Thread(target=ask, daemon=True)
        worker.start()
        assert await asyncio.to_thread(reply_received.wait, 15), "the child never answered"
        assert await asyncio.to_thread(worker_finished.wait, 5), "malformed reply stranded its worker"
        await asyncio.to_thread(worker.join, 5)
        assert not worker.is_alive()
        assert isinstance(errors.get_nowait(), MalformedRecord)
        assert process.reads == {}

    assert process.peer.process.exitcode == 0


def asked_from_a_worker(process: ObservationProcess, request: CoreReadOperation):
    """One worker thread's read, with whatever it ended in."""
    outcome = SimpleQueue()

    def ask():
        try:
            outcome.put(process.read_from_thread(request))
        except BaseException as error:
            outcome.put(error)

    worker = Thread(target=ask, daemon=True)
    worker.start()
    return worker, outcome


async def test_a_read_asked_before_attachment_waits_for_it(tmp_path):
    """On 2026-11-10 Toad made an observation current, scheduled its attachment, and its tab
    restore read from a worker in between: the launch failed with ObserverUnattached."""
    comms = wire(tmp_path / "wire")
    comms.channels.create_tag("early-read")
    async with ObservationProcess(LocalRouteObservation(comms.route)) as process:
        request = CoreReadOperation(str(comms.root), CommsChannelTool(name="#early-read"))
        worker, outcome = asked_from_a_worker(process, request)
        await asyncio.sleep(0.2)
        assert worker.is_alive(), "the early read refused instead of waiting"
        process.start_receiving(process.observed, process.failed)
        await asyncio.to_thread(worker.join, 15)
        answered = outcome.get_nowait()
        assert not isinstance(answered, BaseException), answered


async def test_a_read_with_no_attachment_coming_still_refuses_by_name(tmp_path, monkeypatch):
    monkeypatch.setattr(ObservationProcess, "attach_seconds", 0.1)
    comms = wire(tmp_path / "wire")
    async with ObservationProcess(LocalRouteObservation(comms.route)) as process:
        request = CoreReadOperation(str(comms.root), CommsChannelTool(name="#never"))
        worker, outcome = asked_from_a_worker(process, request)
        await asyncio.to_thread(worker.join, 5)
        with pytest.raises(ObserverUnattached, match="attached no reader"):
            raise outcome.get_nowait()


async def test_a_thread_presentation_read_decodes_across_the_child(tmp_path):
    """Core serves a thread presentation as the published NotifiedThreadPresentation. On
    2026-11-10 the read declared the parent ThreadPresentation, so the reply's notifications and
    read_identity were refused as unknown fields on every local Toad read."""

    comms = wire(tmp_path / "wire")
    comms.registry.declare(NativeThread("presented", frozenset(), Checkout(tmp_path)))
    async with LocalRouteObservation.awaited(comms.route) as process:
        request = CoreReadOperation(str(comms.root), CommsThreadPresentationTool(thread="presented"))
        presentation = await asyncio.to_thread(process.read_from_thread, request)
    assert isinstance(presentation, NotifiedThreadPresentation)


async def test_an_unencodable_reply_fails_its_own_read_and_the_child_keeps_answering(tmp_path):
    """On 2026-11-10 Toad asked a registry slice with an AcpSessionId among its thread names; the
    reply's str-typed ``asked`` could not be encoded, and the whole child died with every UI
    read in flight. The caller gets the failure now, and the next read is still answered."""

    comms = wire(tmp_path / "wire")
    comms.registry.declare(NativeThread("sliced", frozenset(), Checkout(tmp_path)))
    async with LocalRouteObservation.awaited(comms.route) as process:
        bad = CoreReadOperation(
            str(comms.root), CommsRegistrySliceTool(threads=(AcpSessionId("sliced"),)))
        with pytest.raises(UnencodableReply, match="CommsRegistrySliceTool answered a RegistrySlice"):
            await asyncio.to_thread(process.read_from_thread, bad)
        good = CoreReadOperation(str(comms.root), CommsRegistrySliceTool(threads=("sliced",)))
        sliced = await asyncio.to_thread(process.read_from_thread, good)
    assert "sliced" in sliced.threads


async def test_a_thread_read_is_served_by_the_child_and_never_kills_it(tmp_path):
    """LocalCoreAccess sends every ReadRequest to the child, thread reads included. On 2026-11-18
    the child served only CoreRead, so comms_transcript_page (a thread read) raised
    UnknownFamilyMember and killed the observer: every local view's live updates died with it
    and the UI restarted it on its next read. The child serves ReadTool, the family the UI routes
    on, and keeps answering after the thread read."""
    from agent_comms.transport.tools.reads import TranscriptPageRead
    from agent_comms.ui_model.observation_wire import ObserverProcessDied

    comms = wire(tmp_path / "wire")
    comms.registry.declare(NativeThread("paged", frozenset(), Checkout(tmp_path)))
    async with LocalRouteObservation.awaited(comms.route) as process:
        page = CoreReadOperation(str(comms.root), TranscriptPageRead(thread="paged"))
        try:
            await asyncio.to_thread(process.read_from_thread, page)
        except Exception as refused:
            assert not isinstance(refused, ObserverProcessDied), refused
        after = CoreReadOperation(str(comms.root), CommsThreadPresentationTool(thread="paged"))
        assert isinstance(await asyncio.to_thread(process.read_from_thread, after),
                          NotifiedThreadPresentation)


async def test_saturating_the_default_executor_never_deadlocks_observation_receive(tmp_path):
    """Toad #2209 root cause: when callers fill the loop's default executor with blocking
    ``read_from_thread`` calls, ``ObservationProcess.receive`` must still read replies on its
    own dedicated thread instead of queueing behind its own callers on ``asyncio.to_thread``."""

    comms = wire(tmp_path / "wire")
    comms.registry.declare(NativeThread("saturated", frozenset(), Checkout(tmp_path)))
    loop = asyncio.get_running_loop()
    loop.set_default_executor(ThreadPoolExecutor(max_workers=2, thread_name_prefix="bounded-default"))
    async with LocalRouteObservation.awaited(comms.route) as process:
        request = CoreReadOperation(str(comms.root), CommsThreadPresentationTool(thread="saturated"))
        replies = await asyncio.wait_for(
            asyncio.gather(*(asyncio.to_thread(process.read_from_thread, request) for _ in range(6))),
            timeout=10,
        )
    assert len(replies) == 6
    assert all(isinstance(reply, NotifiedThreadPresentation) for reply in replies)


# --- test_observation_encoded.py ---

async def test_sidebar_interest_and_its_answer_cross_the_encoded_channel(comms):
    service_socket, viewer_socket = socket.socketpair()
    with ServiceEnd(service_socket.detach()) as service_end, ViewerEnd(viewer_socket.detach()) as viewer:
        service = ObservationService(comms, service_end)
        wanted = ObserveSidebar(Checkout(comms.root.parent), True, True)
        try:
            viewer.send(wanted)
            service.receive()
            await watched_pass(service)
            answers = []
            while viewer.poll():
                answers.append(viewer.recv())
            sidebar = [answer for answer in answers if isinstance(answer, SidebarResult)]
            assert sidebar and sidebar[-1].request == wanted
        finally:
            service.retire()
            comms.views.transcript_reads.close()


def test_every_read_answer_crosses_the_encoded_channel_as_itself() -> None:
    """A read answers with a declared member, so the viewer receives the same answer."""

    service_socket, viewer_socket = socket.socketpair()
    with ServiceEnd(service_socket.detach()) as service_end, ViewerEnd(viewer_socket.detach()) as viewer:
        for request_id, value in enumerate((CapturedNotificationWindow({}, ()), NoNotificationWindow(), None)):
            sent = ReadAnswered.of(request_id, value)
            service_end.send(sent)
            assert viewer.recv() == sent


# --- test_observation_ending.py ---

class Peer:
    def __init__(self, connection):
        self.connection = connection

    def retire(self):
        pass


class Source:
    def __init__(self, connection):
        self.connection = connection

    def observation_peer(self, codec):
        return Peer(self.connection)


def process_with_closed_connection():
    mine, theirs = multiprocessing.Pipe()
    process = ObservationProcess(Source(mine))
    mine.close()
    theirs.close()
    return process


def test_the_terminal_outcomes_share_one_base():
    assert issubclass(ObserverRetired, ObservationEnded)
    assert issubclass(ObserverDied, ObservationEnded)


def test_a_goodbye_to_a_closed_peer_does_not_raise():
    process = process_with_closed_connection()
    with pytest.raises(ObservationEnded):
        process.request(StopObserving())
    process.stop_observing()


def test_an_unrelated_failure_still_propagates():
    process = process_with_closed_connection()

    def broken(request):
        raise ValueError("not an observation outcome")

    process.request = broken
    with pytest.raises(ValueError):
        process.stop_observing()


# --- test_observation_fairness.py ---

class EndlessReading(ReadingObservation):
    view = StatusView()

    def __init__(self, request):
        super().__init__(request)
        self.visits = 0
        self.finished = False

    def read(self, comms, revision):
        try:
            for _ in count():
                self.visits += 1
                yield ObservationStep()
        finally:
            self.finished = True


async def test_observation_pass_advances_each_interest_once(comms):
    client, observer = Pipe()
    with client, observer:
        service = ObservationService(comms, observer)
        endless = EndlessReading(ObserveThreads(frozenset()))
        sidebar = SidebarReading(ObserveSidebar(Checkout(comms.root.parent), True, True))
        service.interest.observations = {EndlessReading: endless, SidebarReading: sidebar}
        revision = comms.views.revision()
        try:
            for expected in range(1, 4):
                await service.interest.observe(service, revision, set())
                assert endless.visits == expected
            while service.unwritten and not service.closed:
                if not await service.write_one():
                    break
            assert client.poll()
            assert client.recv().request == sidebar.request
            service.interest.remove(EndlessReading)
            assert endless.finished
        finally:
            service.retire()
            comms.views.transcript_reads.close()


class CountedThreadReading(ThreadReading):
    def __init__(self, request):
        super().__init__(request)
        self.read_count = 0

    def read(self, comms, revision):
        self.read_count += 1
        yield from super().read(comms, revision)


async def test_completed_thread_read_waits_for_changed_revision(comms):
    client, observer = Pipe()
    with client, observer:
        service = ObservationService(comms, observer)
        reading = CountedThreadReading(ObserveThreads(frozenset()))
        service.interest.observations = {CountedThreadReading: reading}
        try:
            for _ in range(3):
                await watched_pass(service)
                assert reading.read_count == 1
                assert not service.changed.is_set()
            comms.channels.create_tag("revision-changed")
            for _ in range(3):
                await watched_pass(service)
                assert reading.read_count == 2
                assert not service.changed.is_set()
        finally:
            service.retire()
            comms.views.transcript_reads.close()


class CountReads:
    def after_read(self, service):
        """This family test counts revision-driven reads, not asynchronous preparation."""

    def read(self, comms, revision):
        self.visits += 1
        yield ObservationStep()


@pytest.mark.parametrize('member,interest,own_field,unrelated_field', [
    (SidebarReading, ObserveSidebar(Checkout(Path('worktree')), True, True), 'bus_seq', 'team_frames'),
    (TeamHudReading, ObserveTeamHud(), 'team_frames', 'external_transcripts'),
    (NotificationReading, ObserveNotifications(frozenset()), 'reads', 'team_frames'),
    (ThreadReading, ObserveThreads(frozenset()), 'bus_seq', 'team_frames'),
])
async def test_reading_family_only_advances_for_its_declared_view(
    comms, tmp_path, member, interest, own_field, unrelated_field,
):
    marker = tmp_path / 'changed-source'
    marker.write_text('changed')
    file_revision = FileRevision.capture(marker).revisions()
    changes = {'bus_seq': 1, 'team_frames': file_revision, 'reads': file_revision,
               'external_transcripts': file_revision}
    counted = type(f'ViewCounted{member.__name__}', (CountReads, member), {})
    reading = counted(interest)
    reading.visits = 0
    client, observer = Pipe()
    with client, observer:
        service = ObservationService(comms, observer)
        original = WireRevision.empty()
        try:
            for _ in range(3):
                reading.step(service, original)
            assert reading.visits == 1
            unrelated = replace(original, **{unrelated_field: changes[unrelated_field]})
            for _ in range(3):
                reading.step(service, unrelated)
            assert reading.visits == 1
            own = replace(unrelated, **{own_field: changes[own_field]})
            for _ in range(3):
                reading.step(service, own)
            assert reading.visits == 2
        finally:
            reading.close()
            counted.withdraw()
            service.retire()
            comms.views.transcript_reads.close()


def test_reading_without_a_declared_view_fails_at_class_creation():
    with pytest.raises(TypeError, match='must declare its revision view'):
        class UndeclaredReading(ReadingObservation):
            def read(self, comms, revision):
                yield ObservationStep()


async def test_notification_reading_runs_ahead_of_sidebar_reading(comms):
    order: list[str] = []

    class RecordingSidebar(SidebarReading):
        def read(self, comms, revision):
            order.append("sidebar")
            yield ObservationStep()

    class RecordingNotifications(NotificationReading):
        def read(self, comms, revision):
            order.append("notifications")
            yield ObservationStep()

    client, observer = Pipe()
    with client, observer:
        service = ObservationService(comms, observer)
        sidebar = RecordingSidebar(ObserveSidebar(Checkout(comms.root.parent), True, True))
        notifications = RecordingNotifications(ObserveNotifications(frozenset()))
        service.interest.observations = {
            RecordingSidebar: sidebar,
            RecordingNotifications: notifications,
        }
        revision = comms.views.revision()
        try:
            await service.interest.observe(service, revision, set())
            assert order == ["notifications", "sidebar"]
        finally:
            service.retire()
            comms.views.transcript_reads.close()


# --- test_p730_unread.py ---

def test_indexing_roster_and_exact_count_share_required_maps(tmp_path):
    comms = installed_comms(tmp_path)
    comms.registry.declare(ExternalThread(
        "peer", frozenset(), Checkout(tmp_path / "peer")))
    archived_peer = ExternalThread("archived-peer", frozenset(), Checkout(tmp_path / "archived"))
    comms.registry.declare(archived_peer)
    comms.registry.archive("archived-peer")
    comms.channels.create_tag("old")
    comms.channels.set_channel_archived("#old", True)
    viewer = comms.messaging.user_identity(Checkout(tmp_path)).name
    roster = comms.views.presentation.roster(viewer)
    assert isinstance(roster.unread["peer"], IndexingUnread)
    assert isinstance(roster.unread["archived-peer"], IndexingUnread)
    assert isinstance(roster.channel_unread["#old"], IndexingUnread)
    assert isinstance(ObservedSidebar(roster).peer_unread(archived_peer.incarnation), IndexingUnread)
    assert isinstance(ObservedSidebar(roster).channel_unread("#old"), IndexingUnread)
    assert all(isinstance(value, IndexingUnread) for value in roster.channel_unread.values())
    assert has_indexing_unread(roster)
    with pytest.raises(KeyError):
        UnreadPresentation.for_bus(roster, "missing")
    with pytest.raises(KeyError):
        UnreadPresentation.for_channel(roster, "#missing")

    before = comms.views.viewer_snapshot(Checkout(tmp_path))
    assert before.unread["peer"] == ExactUnread(0)
    assert before.unread["archived-peer"] == ExactUnread(0)
    assert before.channel_unread["#any"] == ExactUnread(0)
    assert before.channel_unread["#old"] == ExactUnread(0)
    assert set(roster.unread) == set(before.unread)
    assert set(roster.channel_unread) == set(before.channel_unread)
    assert not has_indexing_unread(before)
    comms.messaging.send("peer", viewer, "a fresh private message")
    after = comms.views.viewer_snapshot(Checkout(tmp_path))
    assert after.unread["peer"] == ExactUnread(1)
    assert not has_indexing_unread(after)
    channels, threads = SidebarModel.derive(after)
    assert threads["peer"].unread == after.unread["peer"]
    assert channels["#any"].unread == after.channel_unread["#any"]


# --- test_peer_version_skew.py ---

def test_a_field_this_end_does_not_know_says_which_to_update():
    """2026-11-30: the bus sent rows with a new field, and the older phone app logged the bare
    record problem again and again without saying what to do."""
    request = ObserveSidebar(Checkout(Path("/project")), False, False)
    sent = FieldCodec.encode_document(request, ViewerEnd.sends)
    assert ServiceEnd.decode(FieldCodec.compact(sent).encode()) == request
    with pytest.raises(PeerRecordUnreadable) as refused:
        ServiceEnd.decode(FieldCodec.compact({**sent, "a_newer_field": 1, "another": 2}).encode())
    said = str(refused.value)
    assert "built from different versions" in said and "update the older one" in said
    assert ("a_newer_field" in said) is not ("another" in said), "one problem names the skew"
    assert "\n" not in said and len(said) < 250
    assert isinstance(refused.value, MalformedRecord)
    assert str(pickle.loads(pickle.dumps(refused.value))) == said, "the read process carries it to the app"


# --- test_relay_frames.py ---

def relaying(local: RelayConnection) -> TestServer:
    """A WebSocket endpoint that relays its socket to ``local``."""

    async def observe(request: web.Request) -> web.WebSocketResponse:
        peer = web.WebSocketResponse()
        await peer.prepare(request)
        try:
            await relay_frames(local, peer)
        finally:
            # The relay's owner closes the local side once it has the reason, as both owners do.
            local.close()
        return peer

    application = web.Application()
    application.router.add_get("/observe", observe)
    return TestServer(application)


async def test_the_local_side_ending_closes_the_socket() -> None:
    near, far = socket.socketpair()
    async with relaying(RelayConnection(near.detach())) as server, TestClient(server) as client:
        viewer = await client.ws_connect("/observe")
        far.close()
        message = await asyncio.wait_for(viewer.receive(), 10)
        assert message.type in (WSMsgType.CLOSE, WSMsgType.CLOSED)


async def test_the_peer_closing_ends_the_local_connection() -> None:
    near, far = socket.socketpair()
    with far:
        async with relaying(RelayConnection(near.detach())) as server, TestClient(server) as client:
            viewer = await client.ws_connect("/observe")
            await viewer.close()
            far.settimeout(10)
            assert await asyncio.to_thread(far.recv, 1) == b""


class CountedConnection(RelayConnection):
    """Counts socket calls that entered and that returned, in the relay's worker threads.
    Its write deadline is short, so a test needs not wait the production 30 seconds."""

    write_timeout_seconds = 1

    def __init__(self, handle: int) -> None:
        super().__init__(handle)
        self.entered = self.returned = 0

    def recv_bytes(self, maxlength=None):
        self.entered += 1
        try:
            return super().recv_bytes(maxlength)
        finally:
            self.returned += 1

    def send_bytes(self, buf, offset=0, size=None):
        self.entered += 1
        try:
            return super().send_bytes(buf, offset, size)
        finally:
            self.returned += 1


class BlockedWriteConnection(CountedConnection):
    """Keeps a full-socket send blocked across event-loop turns without 30-second teardown stalls."""

    write_timeout_seconds = 5


async def test_a_local_side_that_stops_reading_never_blocks_the_loop() -> None:
    near, far = socket.socketpair()
    local = BlockedWriteConnection(near.detach())
    with far:
        async with relaying(local) as server, TestClient(server) as client:
            try:
                viewer = await client.ws_connect("/observe")
                # Far never reads: the socket buffer fills and the relay's write waits in its thread.
                for _ in range(64):
                    await viewer.send_bytes(b"x" * 65536)
                for _ in range(100):
                    if local.entered > local.returned:
                        break
                    await asyncio.sleep(0.02)
                assert local.entered > local.returned, "no socket call was blocked"
                ticks = 0
                for _ in range(20):
                    await asyncio.sleep(0.005)
                    ticks += 1
                assert ticks == 20 and local.entered > local.returned, (
                    "the event loop stalled behind a blocked socket write"
                )
                far.close()
                message = await asyncio.wait_for(viewer.receive(), 10)
                assert message.type in (WSMsgType.CLOSE, WSMsgType.CLOSED)
            finally:
                far.close()


async def test_ending_retires_a_write_blocked_on_a_full_socket() -> None:
    """The relay's end returns every worker thread, including one blocked in send_bytes."""
    near, far = socket.socketpair()
    local = CountedConnection(near.detach())
    async with relaying(local) as server, TestClient(server) as client:
        viewer = await client.ws_connect("/observe")
        for _ in range(64):
            await viewer.send_bytes(b"x" * 65536)
        await asyncio.sleep(0.3)
        assert local.entered > local.returned, "no socket call was blocked"
        await viewer.close()
        for _ in range(100):
            if local.entered == local.returned:
                break
            await asyncio.sleep(0.05)
        assert local.entered == local.returned, "a worker thread is still inside a socket call"
    far.close()


# --- test_store_lock_transport.py ---

def test_real_lock_failure_keeps_holders_and_cause_across_process_pipe(comms):
    registry = comms.registry.store
    ready, release = event(), event()
    with process(_hold_store_write, RegistryStore, registry.path, ready, release) as writer:
        try:
            assert ready.wait(5)
            with pytest.raises(StoreLockBusyError) as caught, registry.read_now():
                pytest.fail("The reader crossed the held writer")
            failure = caught.value
            assert f"PID {writer.pid}: " in str(failure)
            encoded = pickle.dumps(failure)
            copies = (pickle.loads(encoded), pickle._Unpickler(io.BytesIO(encoded)).load())
            reader, sender = multiprocessing.Pipe(duplex=False)
            with reader, sender:
                sender.send(ReadRefused(7, failure, "original store refusal"))
                copies += (reader.recv().error,)
                sender.send("observer still readable")
                assert reader.recv() == "observer still readable"
            for copy in copies:
                assert type(copy) is StoreLockBusyError
                assert isinstance(copy, BlockingIOError)
                assert isinstance(copy, ContendedRead)
                assert copy.errno == errno.EAGAIN
                assert copy.args == failure.args
                assert copy.strerror == failure.strerror
                assert copy.holders == failure.holders
                assert str(copy) == str(failure)
                assert type(copy.__cause__) is BlockingIOError
                assert copy.__cause__.errno == errno.EAGAIN
        finally:
            release.set()


async def test_observer_registry_read_stays_pending_until_writer_releases(comms, monkeypatch):
    registry = comms.registry.store
    before = registry.snapshot()
    request = CoreReadOperation(str(comms.root), CommsRegistryTool(), request_id=19)
    ready, release = event(), event()
    monkeypatch.setattr(StoreGuard, "contention", StoreLockContention(.025))
    service_end, viewer = multiprocessing.Pipe()
    with service_end, viewer:
        service = ObservationService(comms, service_end)
        try:
            with process(_hold_store_write, RegistryStore, registry.path, ready, release):
                try:
                    assert ready.wait(5)
                    viewer.send(request)
                    receiving = asyncio.create_task(asyncio.to_thread(viewer.recv))
                    await service.answer_pending(set())
                    while service.unwritten and not service.closed:
                        await service.write_one()
                    answer = await receiving
                    assert isinstance(answer, ReadBusy)
                    assert answer.request_id == request.request_id
                    assert service.pending[request.request_id] == request
                finally:
                    release.set()
            receiving = asyncio.create_task(asyncio.to_thread(viewer.recv))
            await service.answer_pending(set())
            while service.unwritten and not service.closed:
                await service.write_one()
            answered = await receiving
            assert isinstance(answered, CoreReadAnswered)
            assert answered.request_id == request.request_id
            assert request.request_id not in service.pending
            assert not service.closed
            assert registry.snapshot() == before
        finally:
            service.retire()


