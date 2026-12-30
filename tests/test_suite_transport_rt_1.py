"""Consolidated transport behavioral regression suite (12 modules, 53 tests)."""

import asyncio
import os
from multiprocessing import forkserver
from aiohttp import WSMsgType
from aiohttp.test_utils import TestClient, TestServer
from agent_comms.comms import Comms
from python_introspect.nominal.field_codec import FieldCodec
from agent_comms.projects.checkouts import Checkout
from agent_comms.registry.threads import NativeThread
from agent_comms.transport.connector_server import Connector, ForkserverHelper, ObservationRelay
from agent_comms.transport.connector_store import ConnectorStore, UiReadAccess
from agent_comms.ui_model.observation import (
    ObservationRequest,
    ObserveSidebar,
    ServiceResult,
    SidebarResult,
)
from agent_comms.ui_model.observation_service import OBSERVATION_PRELOAD_MODULE
from bus_record_fixture import prepare_native_comms
from pathlib import Path
import pytest
from agent_comms.errors import UnregisteredThreadError
from agent_comms.transport.tool_caller import ThreadCaller
from agent_comms.transport.tool_invocation import invoke_tool
from agent_comms.comms import wire
from agent_comms.planning.goal_actions import (
    ActiveGoalAction,
    GoalPrecondition,
    ModelInvocable,
    OwnerInvocable,
    PausedGoalAction,
    SetGoalAction,
)
from agent_comms.planning.goal_scope import OneGoal
from agent_comms.transport.request import ToolRequest
from agent_comms.transport.tools.goals import CommsGoalTool, CommsResumeGoalTool
from yarl import URL
from agent_comms.coordination.errors import (
    CoordinationReadUnavailable,
    DMPaintedBoundChanged,
    ReadAgain,
    Refused,
)
from agent_comms.errors import RelationViolationError
from agent_comms.storage.maintenance_barrier import MaintenanceHeldError
from agent_comms.transport.mcp_wire import ToolsCallReply, ToolsCallResult
from agent_comms.transport.remote_core import ConnectorObserverClosed, ServiceFailed
from agent_comms.ui_model.observation_wire import PeerClosed
from metaclass_registry.declared_family import UnknownFamilyMember
from agent_comms.registry.thread_identity import ToolName
from agent_comms.transport.tool_caller import NoThreadCaller
from agent_comms.transport.tool_declaration import NativeRequestTools
from agent_comms.transport.served_tools.served import ServedCommsDiscoverTool as CommsDiscoverTool
from agent_comms.transport.tools.commands import NamedToolLookup, SearchToolLookup
import json
from dataclasses import dataclass
import acp
from acp.schema import ToolCallStart
import agent_comms.execution.agent_events as events
from agent_comms.cli_bridges.codex_protocol import FileChange, UpdatedFile
from agent_comms.cli_bridges.opencode_parts import ToolPart
from agent_comms.cli_bridges.tool_calls import ToolCall
from agent_comms.execution.acp import SdkSessionConnection
from agent_comms.execution.agent_event_updates import AcpEventConsumer
from agent_comms.execution.turn_item import NativeItemId
from python_introspect.nominal.field_codec import FieldCodec
from agent_comms.nominal.field_codec import ToolCallId
from agent_comms.registry.thread_identity import UnobservedTools
from agent_comms.transcript.transcript_events import (
    ToolEndTranscript,
    ToolStartTranscript,
    TranscriptEvent,
)
from agent_comms.transport.native_tools import (
    BashTool,
    CodingTool,
    EditTool,
    FilePatchTool,
    NativeExecutableTool,
    NativeToolDeclaration,
    ReadTool,
    WriteTool,
)
from agent_comms.transport.tool_declaration import (
    EditAction,
    ExecuteAction,
    NativeRequestTools,
    OtherAction,
    ReadAction,
    ReplacementEdit,
    SearchAction,
    ToolDeclaration,
    UndeclaredTool,
)
from agent_comms.transport.tool_declaration import SelectedToolDenied
from agent_comms.transport.tool_request import NativeToolRequest
from agent_comms.transport.tools.send import CommsSendTool
from conftest import transcript_records
from delivery_owner_fixture import canonical_agent
from agent_comms.messaging.messages import CommittedMessageError
from agent_comms.transport.connector import ConnectorSendTool
from agent_comms.messaging.channel_targets import CommandTarget
from agent_comms.planning.owner_requests import RequestDirective
from agent_comms.storage.typed_table import RowNotFoundError
from agent_comms.transport.connector_caller import DirectorCaller
from goal_owner_fixture import canonical_goal_wire
import socket
import time
from aiohttp import ClientTimeout, web
from aiohttp.test_utils import TestServer
from agent_comms.transport.connector_profile import EndpointRoute, ResolvedRoute
from agent_comms.transport.connector_server import Connector
from agent_comms.transport.remote_core import (
    ConnectorClient,
    ConnectorObservationPeer,
    ObservationRetired,
)
from agent_comms.ui_model.observation import (
    ObservationProcess,
    ObserveSidebar,
    SidebarResult,
    ViewerEnd,
)
from agent_comms.ui_model.observation_wire import ConnectionClosed, ServiceReported
from agent_comms.cli_verbs.cli_commands import ThreadArchivedResult
from agent_comms.messaging.channels import Channel
from agent_comms.messaging.published_message import MessagePublished
from agent_comms.transport.served_tools.served import (
    CommsAuthoredTaskTool,
    ServedCommsArchiveTool,
    ServedCommsDecisionTool,
)
from agent_comms.transport.tool_request import HumanToolRequest, PublishingToolRequest, ServedRequest
from agent_comms.transport.tool_result import ToolResult
from agent_comms.transport.tools.commands import TaskPublished
from agent_comms.transport.tools.orders import (
    CommsBoardTool,
    TeamBoard,
)
from agent_comms.transport.tools.sidebar import (
    ChannelOrderSet,
    CommsSortChannelsTool,
    CommsSortChannelTool,
    CommsUserSendTool,
)
from dataclasses import replace
from python_introspect.nominal.field_codec import FieldCodec
from agent_comms.nominal.field_codec import RootId, UiGrantId
from agent_comms.transport.connector_profile import (
    MCP_PATH,
    BearerSecret,
    HttpsMcpEndpoint,
    UiConnectionProfile,
    UiCredential,
)
from agent_comms.transport.held_ui_profiles import (
    HeldUiProfiles,
    MisdirectedProfile,
    OpenableProfile,
)
from agent_comms.transport.tailnet_buses import PeerHoldsBus, TailnetPeer
from agent_comms.transport.tailnet_profiles import (
    HoldingPeerProfile,
    OfferedPeerProfile,
    PeerAnsweredNothing,
    PeerRefusedProfile,
    TailnetProfiles,
)
from agent_comms.transport.served_tools.served_tailnet import HostTailnetProfiles
import subprocess
from python_introspect.nominal.field_codec import FieldCodec
from agent_comms.nominal.field_codec import UiGrantId
from agent_comms.transport.connector_caller import UiCaller, UiReadCaller
from agent_comms.transport.core_access import LocalCoreAccess
from agent_comms.transport.tailnet_buses import (
    NamedHost,
    PeerBus,
    PeerHoldsBus,
    PeerOffline,
    PeerUnreachable,
    PeerWithoutBus,
    ProbedPeer,
    TailnetBuses,
    TailnetPeer,
)
from agent_comms.transport.tailnet_profiles import AskedPeer, PeerRefusedProfile, TailnetProfiles
from agent_comms.transport.tool_request import ServedRequest
from agent_comms.transport.tools.tailnet import (
    CommsTailnetBusesTool,
    CommsTailnetProfileTool,
    TailnetBusesRead,
)
from agent_comms_hooks import ToolRefusedError
from typing import get_args


# --- test_connector_observe.py ---

async def test_a_ui_grant_receives_its_sidebar_over_the_observe_socket(tmp_path, comms: Comms) -> None:
    prepare_native_comms(comms)
    store = ConnectorStore.at(tmp_path / "auth")
    namespace = comms.registry.store.privacy().namespace
    credential = store.update(lambda grants: grants.ui_issued(namespace, 60, UiReadAccess))
    connector = Connector(store, "http://127.0.0.1:18766", comms.root)
    wanted = ObserveSidebar(Checkout(comms.root.parent), True, True)
    async with TestServer(connector.application()) as server, TestClient(server) as client:
        async with client.ws_connect(
            "/observe", headers={"Authorization": f"Bearer {credential.token}"},
        ) as viewer:
            frame = FieldCodec.compact(FieldCodec.encode_document(wanted, ObservationRequest))
            await viewer.send_bytes(frame.encode())

            async def sidebar() -> SidebarResult:
                while True:
                    message = await viewer.receive()
                    assert message.type is WSMsgType.BINARY, message
                    result = FieldCodec.decode_document(
                        ServiceResult, FieldCodec.parse(message.data.decode()))
                    if isinstance(result, SidebarResult):
                        return result

            answered = await asyncio.wait_for(sidebar(), timeout=60)
            assert answered.request == wanted


async def test_a_stopping_connector_ends_an_open_observation(tmp_path, comms: Comms) -> None:
    """This socket joined no registry, so the stop could not see it: begin_shutdown closed
    every open inbox watch and never reached the observation. What a socket the stop cannot
    end costs is aiohttp's shutdown_timeout, and that bill was paid once already, on
    2026-11-06, by a watch handler busy away from its socket; the lesson sits in
    OpenWatch.ended() one module over. This is that shape, not that measurement.

    Note the other meaning of the word here: the shutdown fixture's ShutdownWatch.observe is
    a background pass's phase, not this route, so nothing was covering this socket.

    Every long-lived socket now joins one list and the stop walks that list, so a route
    cannot open one the stop does not know about."""
    prepare_native_comms(comms)
    store = ConnectorStore.at(tmp_path / "auth")
    namespace = comms.registry.store.privacy().namespace
    credential = store.update(lambda grants: grants.ui_issued(namespace, 60, UiReadAccess))
    connector = Connector(store, "http://127.0.0.1:18766", comms.root)
    application = connector.application()
    async with TestServer(application) as server, TestClient(server) as client:
        async with client.ws_connect(
            "/observe", headers={"Authorization": f"Bearer {credential.token}"},
        ):
            async with asyncio.timeout(60):
                while not connector.open_viewers:
                    await asyncio.sleep(0.01)
            held, = connector.open_viewers
            assert not held.watching("claude-ai"), "an observation is nobody's inbox watch"

            await connector.begin_shutdown(application)

            assert held.viewer.closed, "the stop left the observation's socket open"
            # The handler is left cancelling, so waiting for it is the assertion: a handler
            # the stop cannot end is exactly what sat through aiohttp's shutdown_timeout.
            async with asyncio.timeout(10):
                while not held.handler.done():
                    await asyncio.sleep(0.01)


async def test_the_observe_socket_challenges_a_missing_bearer(tmp_path, comms: Comms) -> None:
    connector = Connector(ConnectorStore.at(tmp_path / "auth"), "http://127.0.0.1:18766", comms.root)
    async with TestServer(connector.application()) as server, TestClient(server) as client:
        response = await client.get("/observe")
        assert response.status == 401
        assert "resource_metadata" in response.headers["WWW-Authenticate"]


def test_a_relay_kills_a_service_that_does_not_exit() -> None:
    import multiprocessing
    import time


    relay = ObservationRelay.__new__(ObservationRelay)
    relay.process = multiprocessing.get_context("spawn").Process(target=time.sleep, args=(60,))
    relay.process.start()
    relay.exit_seconds = 0.2
    relay.retire()
    assert relay.process.exitcode is not None


async def test_a_message_on_the_bus_reaches_the_observer(tmp_path, comms: Comms) -> None:
    """The first thing the remote-bus plan's slice2 asks to see: one message on that bus
    updating what a UI across the connector holds.

    The sidebar case above proves a grant can read; this proves it is told when the bus
    changes, which is the difference between a remote read and a remote view.

    It settles first, because a sidebar observation reads in stages (RosterSidebarRead,
    then the full read) and answers twice on its own: asserting a second frame after a send
    passed with the send removed, which is no assertion at all.
    """
    prepare_native_comms(comms)
    for name in ("alice", "bob"):
        comms.registry.declare(NativeThread(name, frozenset({"api"}), Checkout(tmp_path)))
    store = ConnectorStore.at(tmp_path / "auth")
    namespace = comms.registry.store.privacy().namespace
    credential = store.update(lambda grants: grants.ui_issued(namespace, 60, UiReadAccess))
    connector = Connector(store, "http://127.0.0.1:18766", comms.root)
    wanted = ObserveSidebar(Checkout(comms.root.parent), True, True)

    async with TestServer(connector.application()) as server, TestClient(server) as client:
        async with client.ws_connect(
            "/observe", headers={"Authorization": f"Bearer {credential.token}"},
        ) as viewer:
            frame = FieldCodec.compact(FieldCodec.encode_document(wanted, ObservationRequest))
            await viewer.send_bytes(frame.encode())

            async def observed(seconds: float) -> SidebarResult | None:
                """The next sidebar this observer is told, or nothing within `seconds`."""
                try:
                    async with asyncio.timeout(seconds):
                        while True:
                            message = await viewer.receive()
                            assert message.type is WSMsgType.BINARY, message
                            result = FieldCodec.decode_document(
                                ServiceResult, FieldCodec.parse(message.data.decode()))
                            if isinstance(result, SidebarResult):
                                return result
                except TimeoutError:
                    return None

            settled = await asyncio.wait_for(observed(60), timeout=60)
            assert settled is not None, "the observer was never told anything"
            while (again := await observed(3)) is not None:
                settled = again  # Its own staged reads, which are not the change under test.

            comms.messaging.send("alice", "bob", "REMOTE_VIEW_UPDATE")
            told = await observed(30)

    assert told is not None, (
        "the bus changed and the observer was told nothing, so a remote view would sit on "
        f"the sidebar it settled with: {settled.revision}")
    assert told.revision != settled.revision, "and the revision it carries is the new one"
    assert told.request == wanted, "and it is still the interest the UI asked for"


async def test_an_observer_that_reconnects_sees_what_changed_while_it_was_gone(
    tmp_path, comms: Comms,
) -> None:
    """Slice2's disconnect and reconnect: a UI whose socket drops and comes back sees the
    bus as it is now, not as it was when it left.

    Two measured facts shape this. A sidebar keeps answering, so settling waits out a
    window rather than waiting for quiet, which is a loop with no end. And the signal is
    the bus unread the frame's own snapshot carries: a revision moves on its own
    (`WireRevision.expiry_tick`), and a row's `unread` counts transcript reads, which a
    message on the bus never touches.
    """
    prepare_native_comms(comms)
    comms.registry.declare(NativeThread("alice", frozenset({"api"}), Checkout(tmp_path)))
    store = ConnectorStore.at(tmp_path / "auth")
    namespace = comms.registry.store.privacy().namespace
    credential = store.update(lambda grants: grants.ui_issued(namespace, 60, UiReadAccess))
    connector = Connector(store, "http://127.0.0.1:18766", comms.root)
    worktree = Checkout(comms.root.parent)
    wanted = ObserveSidebar(worktree, True, True)
    frame = FieldCodec.compact(FieldCodec.encode_document(wanted, ObservationRequest)).encode()
    reader = comms.messaging.user_identity(worktree).name

    async def sidebar(viewer) -> SidebarResult:
        """The sidebar this viewer holds after its staged reads: every frame within one
        window, keeping the last, so what is compared is what a UI ends up showing."""
        answered: SidebarResult | None = None
        try:
            async with asyncio.timeout(20):
                while True:
                    message = await viewer.receive()
                    assert message.type is WSMsgType.BINARY, message
                    result = FieldCodec.decode_document(
                        ServiceResult, FieldCodec.parse(message.data.decode()))
                    if isinstance(result, SidebarResult):
                        answered = result
        except TimeoutError:
            assert answered is not None, "the observer was told nothing in its window"
            return answered

    async with TestServer(connector.application()) as server, TestClient(server) as client:
        headers = {"Authorization": f"Bearer {credential.token}"}
        async with client.ws_connect("/observe", headers=headers) as viewer:
            await viewer.send_bytes(frame)
            before = await sidebar(viewer)

        # The socket is gone, and the bus moves on without it.
        comms.messaging.send("alice", reader, "CHANGED_WHILE_DISCONNECTED")

        async with client.ws_connect("/observe", headers=headers) as viewer:
            await viewer.send_bytes(frame)
            after = await sidebar(viewer)

    def unread(result: SidebarResult) -> int:
        return result.snapshot.unread["alice"].count

    assert unread(after) > unread(before), (
        "a reconnected observer was answered as the bus was when its socket dropped, so a "
        f"UI that reconnects would miss every message it was away for: alice's conversation "
        f"held {unread(before)} unread before and {unread(after)} after")
    assert after.request == wanted, "and it is still the interest the UI asked for"


def test_connector_helper_start_preloads_observation_forkserver_and_retires_cleanly() -> None:
    """Connector's /observe helper uses a preloaded forkserver and retires it on shutdown."""
    start = Connector.helper_start
    assert isinstance(start, ForkserverHelper)
    assert OBSERVATION_PRELOAD_MODULE in start.preload
    start.prepare()
    pid = forkserver._forkserver._forkserver_pid  # type: ignore[attr-defined]
    assert pid is not None
    start.retire()
    assert forkserver._forkserver._forkserver_pid is None  # type: ignore[attr-defined]
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        pass
    else:
        raise AssertionError(f"Forkserver process {pid} survived retire()")


# --- test_conversation_history_tool.py ---

def conversation(comms):
    for name in ("claude-ai", "colleague", "user", "other"):
        comms.registry.declare(NativeThread(
            name=name, tags=frozenset(), worktree=Checkout(Path("/work"))))
    expected = []
    for number in range(5):
        sender, target = (("claude-ai", "colleague") if number % 2 == 0
                          else ("colleague", "claude-ai"))
        expected.append(comms.messaging.send(sender, target, f"message {number}").message)
        comms.messaging.send("other", "colleague", f"unrelated {number}")
    return expected


def test_newest_first_pages_are_exclusive_and_conversation_scoped(comms):
    expected = conversation(comms)
    caller = ThreadCaller("claude-ai")
    first = invoke_tool(comms, "comms_history", {"peer": "colleague", "limit": 2}, caller=caller)
    second = invoke_tool(comms, "comms_history", {
        "peer": "colleague", "limit": 2, "before": first["before"],
    }, caller=caller)
    assert [m["id"] for m in first["dm"]] == [m.message_id for m in reversed(expected[-2:])]
    assert [m["id"] for m in second["dm"]] == [m.message_id for m in reversed(expected[-4:-2])]
    assert first["has_older"] and second["has_older"]
    assert len(first["dm"]) == len(second["dm"]) == 2


def test_explicit_user_conversation_does_not_read_the_callers_conversation(comms):
    conversation(comms)
    sent = comms.messaging.send("user", "colleague", "from user").message
    page = invoke_tool(comms, "comms_history", {
        "peer": "colleague", "participant": "user", "limit": 2,
    }, caller=ThreadCaller("claude-ai"))
    assert [m["id"] for m in page["dm"]] == [sent.message_id]
    assert page["has_older"] is False


def test_history_refuses_an_unregistered_peer(comms):
    conversation(comms)
    with pytest.raises(UnregisteredThreadError):
        invoke_tool(comms, "comms_history", {"peer": "missing"}, caller=ThreadCaller("claude-ai"))


# --- test_goal_owner_pause.py ---

def test_owner_pause_survives_reopen_and_explains_stale_model_report(tmp_path):
    comms = wire(tmp_path)
    comms.registry.declare(NativeThread(name='worker', tags=frozenset(), worktree=Checkout(tmp_path)))
    goal = comms.goals.update_goal("worker", SetGoalAction(text="Read fifty files"))
    comms.goals.update_goal(
        "worker", PausedGoalAction(expect=GoalPrecondition(goal_id=OneGoal(goal.id))), actor=OwnerInvocable
    )
    reopened = wire(tmp_path)
    paused = reopened.registry.require("worker").goal
    assert paused.state.declared_name == "paused"
    assert reopened.registry.require("worker").goal.state.pause_source.declared_name == "owner"
    assert reopened.views.list_threads()[0].thread.goal.state.pause_source.declared_name == "owner"
    with pytest.raises(ValueError):
        CommsGoalTool.invoke(reopened, {"goal_id": goal.id, "status": "active", "progress": "4/50"}, caller=ThreadCaller("worker"))
    with pytest.raises(ValueError):
        CommsResumeGoalTool.invoke(reopened, {"goal_id": goal.id, "progress": "I should continue"}, caller=ThreadCaller("worker"))
    assert reopened.registry.require("worker").goal == paused
    active = reopened.goals.update_goal(
        "worker", ActiveGoalAction(expect=GoalPrecondition(goal_id=OneGoal(goal.id))), actor=OwnerInvocable
    )
    active.require_active()
    assert reopened.registry.require('worker').goal.state.pause_source is None


def test_model_cannot_pause(tmp_path):
    comms = wire(tmp_path)
    comms.registry.declare(NativeThread(name='worker', tags=frozenset(), worktree=Checkout(tmp_path)))
    goal = comms.goals.update_goal("worker", SetGoalAction(text="Read fifty files"))
    with pytest.raises(ValueError):
        comms.goals.update_goal(
            "worker",
            PausedGoalAction(expect=GoalPrecondition(goal_id=OneGoal(goal.id))),
            actor=ModelInvocable,
        )


# --- test_mcp_error_recovery.py ---

@pytest.mark.parametrize('error,expected', [
    (MaintenanceHeldError('maintenance'), MaintenanceHeldError),
    (CoordinationReadUnavailable('busy source'), CoordinationReadUnavailable),
    # A declared error arrives as itself: a stale page read stays a reload (ReadAgain), which
    # the remote UI answers by reloading, never a failed call shown as an error.
    (DMPaintedBoundChanged(), DMPaintedBoundChanged),
    (Refused(3, 'no such channel'), Refused),
    (RuntimeError('broken service'), RelationViolationError),
])
def test_a_remote_failure_keeps_its_declared_recovery(error, expected):
    reply = ToolsCallReply(jsonrpc='2.0', id=1, result=ToolsCallResult.failed(error))
    with pytest.raises(expected, match=str(error)):
        reply.structured()


def test_a_remote_stale_page_read_is_the_read_again_a_ui_reloads_on():
    """Toad's page marking reloads on ReadAgain; over the connector the refusal must still be
    one (phone, 2026-12-02: three error notices for a page a new message had changed)."""
    reply = ToolsCallReply(jsonrpc='2.0', id=1, result=ToolsCallResult.failed(DMPaintedBoundChanged()))
    with pytest.raises(ReadAgain):
        reply.structured()


@pytest.mark.parametrize('ending', [PeerClosed(), ServiceFailed('original service traceback')])
def test_an_ended_observation_defers_reads_and_retains_its_report(ending):
    error = ConnectorObserverClosed(URL('https://core.example/observe'), ending)
    assert isinstance(error, CoordinationReadUnavailable)
    assert error.ending is ending
    assert ending.describe() in str(error)


# --- test_native_tool_catalog.py ---

def test_the_native_tool_catalog_builds_every_tool_schema():
    catalog = NativeRequestTools.catalog
    assert len(catalog) == len(NativeRequestTools.members_with(NativeRequestTools))


def test_tool_discovery_loads_the_requested_declarations_without_changing_the_bus(comms):
    import pytest


    before = comms.registry.snapshot(), comms.bus.bus.revision()
    names = (ToolName("comms_order"), ToolName("comms_send"), ToolName("comms_order"))
    selected = CommsDiscoverTool(selection=NamedToolLookup(names)).apply(comms, NoThreadCaller())
    assert tuple(tool.name for tool in selected.tools) == names[:2]
    search = CommsDiscoverTool(selection=SearchToolLookup("message outcomes")).apply(comms, NoThreadCaller())
    assert ToolName("comms_message_outcomes") in tuple(tool.name for tool in search.tools)
    assert FieldCodec.encode(selected)["tools"][0]["name"] == "comms_order"
    with pytest.raises(UnknownFamilyMember):
        CommsDiscoverTool(selection=NamedToolLookup((ToolName("no_such_tool"),))).apply(comms, NoThreadCaller())
    assert (comms.registry.snapshot(), comms.bus.bus.revision()) == before


# --- test_native_tool_declarations.py ---

async def test_new_tool_declaration_drives_presentation_without_coding_permission(acp_tools):
    @dataclass(frozen=True, kw_only=True)
    class InspectFixtureTool(SearchAction, ToolDeclaration):
        label = "Inspect"
        query: str

        def reads(self):
            return self.query

    try:
        event = events.ToolStart.from_call("case", "inspect_fixture", {"query": "new declaration"})
        assert (event.title, event.kind) == ("Inspect new declaration", SearchAction)
        owner, received = acp_tools
        await AcpEventConsumer(owner, "declared-tool", owner.sessions.client).dispatch(event)
        async with asyncio.timeout(3):
            update = await received.get()
        assert isinstance(update, ToolCallStart)
        assert (update.kind, update.title, update.raw_input) == (
            "search",
            "Inspect new declaration",
            {"query": "new declaration"},
        )
        with pytest.raises(ValueError):
            CodingTool.from_call("inspect_fixture", {"query": "new declaration"}, call_id="case",
                                offered=UnobservedTools())
        case = FieldCodec.decode(ToolCallId, "case")
        examples = (ReadTool(call_id=case, path="file"), BashTool(call_id=case, command="pwd"),
            EditTool(call_id=case, path="file", edits=(ReplacementEdit("before", "after"),)),
            WriteTool(call_id=case, path="file", content="value"))
        assert {type(tool) for tool in examples} == set(CodingTool.members_with(CodingTool))
        for tool in examples:
            call = type(tool).from_call(tool.declared_name, tool.arguments, call_id=case,
                                        offered=UnobservedTools())
            assert type(call) is type(tool)
            event = events.ToolStart.from_call("case", tool.declared_name, call.arguments)
            assert event.kind is tool.declared_action() and event.args == tool.arguments
            assert call.call_id == "case" and call.arguments == tool.arguments and tool.reads() in event.title
        unknown = events.ToolStart.from_call("unknown", "external_extension", {"private": "preserved"})
        assert (unknown.title, unknown.kind, unknown.args) == (
            "external_extension",
            OtherAction,
            {"private": "preserved"},
        )
    finally:
        InspectFixtureTool.withdraw()


@pytest.mark.parametrize("name,label", [("grep", "Search"), ("glob", "Find")])
async def test_pattern_search_metadata_reaches_official_acp(acp_tools, name, label):

    arguments = {"pattern": "shared preview"}
    event = events.ToolStart.from_call("pattern-case", name, arguments)
    recorded = transcript_records.event(ToolStartTranscript, position=0, tool_call_id="pattern-case", tool_name=name, raw_input=arguments, tool=ToolDeclaration.record(name, arguments, call_id="pattern-case"))
    assert (event.title, event.kind) == (f"{label} shared preview", SearchAction)
    assert (recorded.title, recorded.kind) == (event.title, event.kind)
    owner, received = acp_tools
    await AcpEventConsumer(owner, "pattern-tool", owner.sessions.client).dispatch(event)
    async with asyncio.timeout(3):
        update = await received.get()
    assert isinstance(update, ToolCallStart)
    assert (update.kind, update.title, update.raw_input) == (
        "search", f"{label} shared preview", arguments,
    )
    with pytest.raises(ValueError):
        CodingTool.from_call(name, arguments, call_id="pattern-case", offered=UnobservedTools())


@pytest.mark.parametrize("name,label,kind", [
    ("read", "Read", ReadAction), ("bash", "Run", ExecuteAction),
    ("edit", "Edit", EditAction), ("write", "Write", EditAction),
])
def test_recorded_metadata_does_not_require_an_executable_request(name, label, kind):

    foreign = {"file_path": "external.txt"}
    start = transcript_records.event(ToolStartTranscript, position=0, tool_call_id="saved", tool_name=name, raw_input=foreign)
    end = transcript_records.event(ToolEndTranscript, position=1, tool_call_id="saved", tool_name=name, text="saved result")
    assert (start.title, start.kind, start.raw_input) == (label, kind, foreign)
    assert (end.title, end.kind) == (label, kind)
    assert events.ToolStart.from_call("saved", name, foreign).title == label
    for invalid in (17, None, [["path", "external.txt"]]):
        with pytest.raises((TypeError, ValueError)):
            FieldCodec.decode(ToolStartTranscript, {**FieldCodec.encode(start), "raw_input": invalid})
    refused = NativeToolDeclaration.decode("execution", name, foreign)
    with pytest.raises(SelectedToolDenied):
        refused.allowed_claim()


def test_foreign_protocol_owners_decode_canonical_preview_arguments():

    start, end = FileChange(path="codex.txt", diff="@@ -1 +1 @@\\n-old\\n+new\\n",
                            kind=UpdatedFile()).events(NativeItemId("codex"), ToolCallId("codex"), True, transcript_records.timestamp.at.timestamp())
    assert start.title == "Edit codex.txt" and start.raw_input == {"path": "codex.txt"}
    assert start.tool == FilePatchTool(path="codex.txt")
    assert end.title == "Edit" and end.diff is not None
    assert FieldCodec.decode(TranscriptEvent, FieldCodec.encode(start)) == start
    part = ToolPart.model_validate({"type": "tool", "id": "part", "sessionID": "session",
        "messageID": "message", "callID": "open-code", "tool": "read",
        "state": {"status": "pending", "input": {"filePath": "open-code.txt"}}})
    call = part.state.call(part)
    assert call.title == "Read open-code.txt" and call.tool == ReadTool(call_id="open-code", path="open-code.txt")
    recorded, _ = call.finished("saved", True, 0, transcript_records.timestamp.at.timestamp())
    assert recorded.title == call.title and recorded.raw_input == {"path": "open-code.txt"}
    opaque = {"external": ["not", "Pi"]}
    scalar, _ = ToolCall("opaque", "external_custom", opaque).finished("saved", True, 0, transcript_records.timestamp.at.timestamp())
    assert scalar.title == "external_custom" and scalar.raw_input == opaque


def test_core_commands_share_native_identity_without_changing_external_decode():

    schemas = NativeRequestTools.catalog
    assert {schema["name"] for schema in schemas} == {
        request.declared_name for request in ToolRequest.members_with(NativeToolRequest)
    }
    assert json.loads(json.dumps(schemas)) == list(schemas)
    assert isinstance(ToolDeclaration.for_name("EXTERNAL_UNKNOWN"), UndeclaredTool)
    assert ToolDeclaration.for_name("EXTERNAL_UNKNOWN").label == "EXTERNAL_UNKNOWN"
    for request in ToolRequest.members_with(NativeToolRequest):
        arguments = {"to": "destination", "body": "decode-only"}
        call = NativeToolDeclaration.decode("isolated-call", request.declared_name, arguments)
        assert isinstance(call, NativeExecutableTool) and call.declared_name == request.declared_name
        assert call.call_id == "isolated-call" and call.arguments == arguments
        assert call.allowed_claim() is None
        assert call.digest() == f'{request.declared_name} {json.dumps(arguments)}'

    assert isinstance(FieldCodec.decode(ToolRequest, {"tool": "comms_send",
        "to": "destination", "body": "decode-only"}), CommsSendTool)
    with pytest.raises(ValueError):
        ToolRequest.member_named("read")


def test_native_call_fields_are_not_model_arguments():

    arguments = {"path": "file.py", "content": "value"}
    call = NativeToolDeclaration.decode("owned-call", "write", arguments)
    assert type(call) is WriteTool and call.call_id == "owned-call"
    assert call.arguments == arguments
    assert FieldCodec.encode(call) == {"tool": "write", **arguments}
    assert set(FieldCodec.record_schema(WriteTool)["properties"]) == set(arguments)
    refused = NativeToolDeclaration.decode("owned-call", "write", {**arguments, "call_id": "foreign"})
    with pytest.raises(SelectedToolDenied):
        refused.allowed_claim()


@pytest.fixture
async def acp_tools(tmp_path):
    owner = canonical_agent(wire(tmp_path / "sdk-wire"), auto_wake=False)
    received = asyncio.Queue()

    class Client(acp.Client):
        async def session_update(self, session_id, update, **kwargs):
            received.put_nowait(update)

    connections = set()

    async def serve(reader, writer):
        task = asyncio.current_task()
        connections.add(task)
        try:
            connection = SdkSessionConnection(owner, writer, reader, listening=False)
            try:
                await connection.listen()
            finally:
                await asyncio.shield(connection.close())
        finally:
            writer.close()
            await writer.wait_closed()
            connections.remove(task)

    server = await asyncio.start_server(serve, "127.0.0.1", 0)
    reader, writer = await asyncio.open_connection("127.0.0.1", server.sockets[0].getsockname()[1])
    client = acp.connect_to_agent(Client(), writer, reader)
    try:
        async with asyncio.timeout(10):
            await client.initialize(protocol_version=1)
        yield owner, received
    finally:
        writer.close()
        await writer.wait_closed()
        await client.close()
        server.close()
        for task in tuple(connections):
            task.cancel()
        await asyncio.gather(*tuple(connections), return_exceptions=True)
        await server.wait_closed()
        await owner.shutdown()


# --- test_owner_directives.py ---

def requesting_lead(tmp_path):
    comms = canonical_goal_wire(tmp_path)
    for name in ("colleague", "claude-ai"):
        comms.registry.declare(NativeThread(name, frozenset({"base"}), Checkout(tmp_path)))
    comms.goals.todos.add_request(
        comms.registry.require("colleague").incarnation, "Tristan's plans, in order")
    return comms


def overdue(comms, directive: RequestDirective):
    request, = comms.goals.todos.open_requests(comms.registry.require("colleague").incarnation)
    with comms.bus.bus.reading() as source:
        return tuple(due for due, _original in request.directive_messages(
            source, comms.registry.require("colleague").incarnation.require_recorded().lookup)
            if due.deadline < directive.deadline + 1)


def test_the_owners_message_is_a_directive_the_overdue_rule_reads(tmp_path):
    comms = requesting_lead(tmp_path)
    message = comms.messaging.send_user_message(CommandTarget.named('colleague'), "Send the order now.", worktree=Checkout(tmp_path))
    request, = comms.goals.todos.open_requests(comms.registry.require("colleague").incarnation)
    directives = request.directives
    assert [directive.seq for directive in directives] == [message.seq]
    assert overdue(comms, directives[0]) == directives


def test_an_owner_message_to_a_channel_records_no_directive(tmp_path):
    comms = requesting_lead(tmp_path)
    comms.channels.create_tag("base")
    comms.messaging.send_user_message(CommandTarget.named('#base'), "Everyone, stop now.", worktree=Checkout(tmp_path))
    request, = comms.goals.todos.open_requests(comms.registry.require("colleague").incarnation)
    assert request.directives == ()


def test_claude_ai_send_records_exactly_one_directive(tmp_path):
    comms = requesting_lead(tmp_path)
    invoke_tool(comms, "comms_send",
                {"to": "colleague", "body": "Send the order now."},
                caller=DirectorCaller("claude-ai"))
    request, = comms.goals.todos.open_requests(comms.registry.require("colleague").incarnation)
    directives = request.directives
    assert len(directives) == 1
    assert overdue(comms, directives[0]) == directives


def test_connector_keeps_the_selected_request_when_notification_fails(tmp_path):
    comms = requesting_lead(tmp_path)
    store = comms.goals.todos
    original, = store.open_requests(comms.registry.require("colleague").incarnation)
    newer = store.add_request(original.teammate, "An independent newer request")
    signal, = comms.bus.bus.source_paths(comms.root)
    signal.unlink(missing_ok=True)
    signal.parent.mkdir(exist_ok=True)
    signal.mkdir()
    with pytest.raises(CommittedMessageError) as failed:
        ConnectorSendTool(
            target="colleague", request=original.id,
            body="Read the request owner and report the result.",
        ).apply(comms, DirectorCaller("claude-ai"))
    committed = failed.value.record.message
    assert comms.bus.bus.lookup(committed.seq) == committed
    assert committed.task.requests == (original.id,)
    assert store.owner_request(original.id).directives == (RequestDirective.from_message(committed),)
    assert store.owner_request(newer.id).directives == ()


def test_recorded_directives_keep_repeated_sequences_and_refuse_an_older_bus_cut(tmp_path):
    comms = requesting_lead(tmp_path)
    with comms.bus.bus.reading() as older:
        message = comms.messaging.send_user_message(CommandTarget.named('colleague'), "Record the requested work", worktree=Checkout(tmp_path))
        request, = comms.goals.todos.open_requests(comms.registry.require("colleague").incarnation)
        comms.goals.todos.record_directive(request.id, RequestDirective(
            message.seq, message.timestamp + RequestDirective.window + 1))
        order = comms.goals.todos.owner_request(request.id)
        assert len(order.directives) == 2
        with pytest.raises(RowNotFoundError):
            order.directive_messages(
                older, comms.registry.require("colleague").incarnation.require_recorded().lookup)
    with comms.bus.bus.reading() as source:
        assert tuple(directive for directive, _ in order.directive_messages(
            source, comms.registry.require("colleague").incarnation.require_recorded().lookup)) == order.directives


# --- test_remote_observation.py ---

@dataclass(frozen=True)
class Endpoint:
    url: URL


@dataclass(frozen=True)
class Credential:
    token: str


@dataclass(frozen=True)
class ConnectorSourceStub(ConnectorClient):
    """The peer reads only the endpoint, credential, route and TLS trust; the test server is plain
    HTTP, which the owner's HTTPS profile refuses, so the test names them directly."""

    endpoint: Endpoint
    credential: Credential
    route: EndpointRoute = ResolvedRoute()


async def test_an_observation_process_receives_its_sidebar_from_a_remote_core(tmp_path, comms: Comms) -> None:
    prepare_native_comms(comms)
    store = ConnectorStore.at(tmp_path / "auth")
    namespace = comms.registry.store.privacy().namespace
    granted = store.update(lambda grants: grants.ui_issued(namespace, 60, UiReadAccess))
    connector = Connector(store, "http://127.0.0.1:18766", comms.root)
    wanted = ObserveSidebar(Checkout(comms.root.parent), True, True)
    async with TestServer(connector.application()) as server:
        source = ConnectorSourceStub(Endpoint(server.make_url("/mcp")), Credential(granted.token))
        sidebar: asyncio.Future[SidebarResult] = asyncio.get_running_loop().create_future()

        async def observed(result) -> None:
            if isinstance(result, SidebarResult) and not sidebar.done():
                sidebar.set_result(result)

        def failed(error: Exception) -> None:
            if not sidebar.done():
                sidebar.set_exception(error)

        async with ObservationProcess(source) as process:
            process.start_receiving(observed, failed)
            process.request(wanted)
            answered = await asyncio.wait_for(sidebar, timeout=60)
        assert answered.request == wanted


def test_retiring_a_peer_ends_its_relay_while_the_connector_is_still_connecting() -> None:
    """A listener that accepts but never answers the upgrade: retiring the peer must not wait."""
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        port = listener.getsockname()[1]
        peer = ConnectorSourceStub(Endpoint(URL(f"http://127.0.0.1:{port}")), Credential("t")).observation_peer(ViewerEnd)
        accepted, _ = listener.accept()
        with accepted:
            started = time.monotonic()
            peer.connection.close()
            peer.retire()
            assert not peer.thread.is_alive()
            assert time.monotonic() - started < 5
            assert ConnectionClosed().reported_by(peer).ending == ObservationRetired()


def test_an_ended_observation_reports_its_own_cause() -> None:
    """The service's traceback is reported as itself; a plain close reports the relay's recorded
    end, and waiting on the relay never rewrites that end as a retirement."""

    peer = ConnectorSourceStub(Endpoint(URL("http://127.0.0.1:9/mcp")), Credential("token")).observation_peer(ViewerEnd)
    try:
        peer.join()
        assert not peer.thread.is_alive()
        assert peer.ending != ObservationRetired()
        assert "Traceback: the service failed" in str(ServiceReported("Traceback: the service failed").reported_by(peer))
        closed = str(ConnectionClosed().reported_by(peer))
        assert peer.ending.describe() in closed and "Traceback" not in closed
    finally:
        peer.retire()


async def test_a_silent_observation_socket_ends_on_its_heartbeat(monkeypatch) -> None:
    """A half-open socket (e.g. phone backgrounded without TCP FIN) misses its heartbeat pong
    and ends the relay instead of wedging the observation forever."""
    monkeypatch.setattr(ConnectorObservationPeer, "heartbeat_seconds", 0.2)
    release = asyncio.Event()

    async def silent_observe(request: web.Request) -> web.WebSocketResponse:
        socket_response = web.WebSocketResponse(autoping=False)
        await socket_response.prepare(request)
        await release.wait()
        return socket_response

    app = web.Application()
    app.router.add_get("/observe", silent_observe)
    async with TestServer(app) as server:
        peer = ConnectorSourceStub(Endpoint(server.make_url("/mcp")), Credential("t")).observation_peer(ViewerEnd)
        try:
            started = time.monotonic()
            await asyncio.to_thread(peer.join)
            elapsed = time.monotonic() - started
            assert not peer.thread.is_alive()
            assert elapsed < 5.0
            assert peer.ending != ObservationRetired()
        finally:
            release.set()
            peer.connection.close()
            peer.retire()


async def test_a_stalled_upgrade_times_out_and_resets_connections() -> None:
    """A silent TCP listener that never answers the WebSocket upgrade fails within the route's
    connect timeout and invalidates kept HTTPS connections instead of hanging 300s."""
    resets: list[int] = []

    @dataclass(frozen=True)
    class FastTimeoutRoute(ResolvedRoute):
        def socket_session(self, *, timeout=None, ssl=None):
            return super().socket_session(
                timeout=ClientTimeout(total=None, connect=0.4, sock_connect=0.4, sock_read=0.4),
                ssl=ssl,
            )

    @dataclass(frozen=True)
    class TrackingSource(ConnectorSourceStub):
        def reset_connections(self) -> None:
            resets.append(1)

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        port = listener.getsockname()[1]
        source = TrackingSource(
            Endpoint(URL(f"http://127.0.0.1:{port}/mcp")),
            Credential("t"),
            route=FastTimeoutRoute(),
        )
        peer = source.observation_peer(ViewerEnd)
        accepted, _ = listener.accept()
        try:
            started = time.monotonic()
            await asyncio.to_thread(peer.join)
            elapsed = time.monotonic() - started
            assert not peer.thread.is_alive()
            assert elapsed < 3.0
            assert peer.ending != ObservationRetired()
            assert resets == [1]
        finally:
            accepted.close()
            peer.connection.close()
            peer.retire()


# --- test_remote_tool_replies_decode.py ---

def test_every_publishing_and_human_tool_declares_a_concrete_result():
    abstract = sorted(
        tool.__name__
        for tool in ServedRequest.members_with(ServedRequest)
        if issubclass(tool, (PublishingToolRequest, HumanToolRequest))
        and tool.result_type() is ToolResult
    )
    assert abstract == []


def test_the_channel_sorts_a_remote_ui_calls_decode_their_replies():

    assert CommsSortChannelsTool.result_type() is ChannelOrderSet
    assert CommsSortChannelTool.result_type() is Channel


def test_a_result_declared_on_one_parent_refines_the_default_another_parent_inherits():

    # ThreadToolRequest's header leaves the result at the family default; the publishing parent
    # declares TaskPublished. The declared result wins on the tool and on its subclasses.
    assert CommsAuthoredTaskTool.result_type() is TaskPublished
    assert ServedCommsDecisionTool.result_type() is TaskPublished


def test_a_human_send_reply_decodes_into_its_published_message():

    assert CommsUserSendTool.result_type() is MessagePublished


def test_a_result_declared_only_on_apply_is_the_one_a_remote_reply_decodes_into():

    # Neither header names a result; each tool's apply does. A remote board or archive reply
    # used to decode into the bare ToolResult, dropping every field the caller reads.
    assert CommsBoardTool.result_type() is TeamBoard
    assert ServedCommsArchiveTool.result_type() is ThreadArchivedResult


# --- test_tailnet_profiles.py ---

GAMING = PeerHoldsBus(TailnetPeer("ts-gaming", "100.119.57.99", True), 43)


def profile_text() -> str:
    profile = UiConnectionProfile(
        HttpsMcpEndpoint(URL("https://ts-gaming.tail553874.ts.net:8443")),
        UiCredential(UiGrantId("7f3a9c2b" * 4), RootId("0" * 32), 1793000000.0,
                     BearerSecret("secret-token")))
    return FieldCodec.compact(FieldCodec.encode(profile), allow_nan=False)


def test_the_ask_runs_the_peers_own_connector_over_ssh():
    command = HostTailnetProfiles.ask_command(GAMING)
    assert command[0] == "ssh" and "100.119.57.99" in command
    assert command[-1].endswith("agent-comms-connector offer-ui --access ui_access"), (
        f"the peer decides its own root and endpoint, so the ask names neither: {command}")
    assert "BatchMode=yes" in command, "a peer wanting a password is a failure, not a prompt"


def test_a_profile_comes_back_held_under_the_peer(tmp_path, monkeypatch):
    monkeypatch.setattr(HeldUiProfiles, "directory", classmethod(lambda cls: tmp_path))
    offered = TailnetProfiles.asked(GAMING, 0, profile_text() + "\n")
    assert isinstance(offered, OfferedPeerProfile)
    assert not list(tmp_path.iterdir()), "Core returns a profile, not a path on its own host"
    asked = offered.hold()
    assert isinstance(asked, HoldingPeerProfile) and asked.reason() == ""
    assert asked.path == tmp_path / "ts-gaming.json"
    held = UiConnectionProfile.read(asked.path)
    assert str(held.endpoint.url) == "https://ts-gaming.tail553874.ts.net:8443"
    assert held.credential.token == BearerSecret("secret-token")


def test_a_peer_serving_only_a_funnel_says_no_in_its_own_words():
    refusal = ("No tailnet-only endpoint serves 127.0.0.1:18766; served instead: "
               "https://ts-gaming.tail553874.ts.net · public (Funnel). Serve it to the tailnet")
    asked = TailnetProfiles.asked(GAMING, 0, refusal)
    assert isinstance(asked, PeerRefusedProfile)
    assert "would not hand out a profile" in asked.reason()
    assert "public (Funnel)" in asked.reason(), "the peer's own sentence reaches the picker"


@pytest.mark.parametrize("status, output", (
    (255, "ssh: connect to host 100.119.57.99 port 22: Connection refused"),
    (2, "agent-comms-connector: invalid choice: 'offer-ui'"),
    (0, ""),
))
def test_a_channel_that_answered_nothing_is_not_a_refusal(status, output):
    asked = TailnetProfiles.asked(GAMING, status, output)
    assert isinstance(asked, PeerAnsweredNothing)
    assert "gave no profile" in asked.reason()


def test_a_reply_that_is_not_a_profile_at_all_is_named_as_such():
    asked = TailnetProfiles.asked(GAMING, 0, json.dumps({"something": "else"}))
    assert isinstance(asked, PeerAnsweredNothing)
    assert asked.found is GAMING


def test_a_held_profile_pointing_anywhere_but_mcp_is_not_openable(tmp_path, monkeypatch):
    """The 404 Tristan hit: a profile minted for the bare origin, held beside good ones.

    It decodes and its grant is live, so the only thing wrong with it is where it points,
    and the family says so rather than offering a row that posts to / and fails.
    """
    monkeypatch.setattr(HeldUiProfiles, "directory", classmethod(lambda cls: tmp_path))
    live = time.time() + 3600
    held = FieldCodec.decode(UiConnectionProfile, FieldCodec.parse(profile_text().encode()))
    unexpired = replace(held, credential=replace(held.credential, expires_at=live))
    at_origin = replace(unexpired,
                        endpoint=HttpsMcpEndpoint(unexpired.endpoint.url.with_path("/")))
    at_mcp = replace(unexpired,
                     endpoint=HttpsMcpEndpoint(unexpired.endpoint.url.with_path(MCP_PATH)))

    misdirected = HeldUiProfiles.entry(at_origin.write_new(tmp_path / "origin.json"), live - 1)
    openable = HeldUiProfiles.entry(at_mcp.write_new(tmp_path / "mcp.json"), live - 1)
    assert isinstance(misdirected, MisdirectedProfile)
    assert "not /mcp" in misdirected.label(), "the row says where it points"
    assert isinstance(openable, OpenableProfile)


def test_asking_again_replaces_what_was_held_and_revokes_it(tmp_path, monkeypatch):
    """Every pick minted another grant, and the old one stayed live with a row beside the
    new one that looked exactly the same."""
    monkeypatch.setattr(HeldUiProfiles, "directory", classmethod(lambda cls: tmp_path))
    asked: list[tuple[str, ...]] = []
    monkeypatch.setattr(TailnetProfiles, "run",
                        classmethod(lambda cls, command: asked.append(tuple(command)) or (0, profile_text())))

    first = HostTailnetProfiles.ask(GAMING, TailnetProfiles.held_grants(GAMING)).hold()
    held = sorted(path.name for path in tmp_path.iterdir())
    second = HostTailnetProfiles.ask(GAMING, TailnetProfiles.held_grants(GAMING)).hold()

    assert held == ["ts-gaming.json"] and first.path == second.path
    assert sorted(path.name for path in tmp_path.iterdir()) == ["ts-gaming.json"], (
        "one bus, one held profile, however many times it is asked")
    revokes = [command for command in asked if "revoke-ui" in command[-1]]
    assert len(revokes) == 1, f"the replaced grant is ended on the peer: {asked}"
    assert "7f3a9c2b" in revokes[0][-1], "by the id the replaced profile named"


# --- test_tailnet_tools.py ---

PEER = TailnetPeer("a-discovered-peer", "100.64.1.2", True)


BUS = PeerHoldsBus(PEER, 7)


def test_every_discovery_outcome_crosses_the_existing_wire():
    # Membership, including future members, belongs to PeerBus, not a union at the RPC.
    outcomes = (BUS, PeerOffline(PEER), PeerUnreachable(PEER, "SSH refused"),
                PeerWithoutBus(PEER, "CLI absent"))
    # Every member a probe can REPORT, asked of the family. A machine a person typed in
    # is a PeerBus and not a discovery outcome, so it is not named here as an exception.
    assert {type(entry) for entry in outcomes} == set(PeerBus.members_with(ProbedPeer))
    result = TailnetBusesRead(outcomes)
    assert FieldCodec.decode(TailnetBusesRead, FieldCodec.encode(result)) == result


async def test_the_selected_core_performs_discovery(comms, tmp_path, monkeypatch):
    """Discovery runs wherever the read is answered, which is the selected Core and not the
    asking process. Replacing `seen` here therefore cannot reach it: the answer comes back
    from the child's own probe, which is the whole claim in this test's name."""
    import os, shutil
    from conftest import ui_core_reads
    if shutil.which("tailscale") is None:
        fake_bin = tmp_path / "fake-tailscale-bin"
        fake_bin.mkdir()
        stub = fake_bin / "tailscale"
        stub.write_text('#!/bin/sh\nprintf \'{"Peer":{}}\n\'\n')
        stub.chmod(0o755)
        monkeypatch.setenv("PATH", f"{fake_bin}:{os.environ.get('PATH', '')}")
    prepare_native_comms(comms)
    async with ui_core_reads(comms) as child_core:
        monkeypatch.setattr(TailnetBuses, "seen", classmethod(lambda cls: (BUS,)))
        answer = await child_core.call(CommsTailnetBusesTool())
    assert isinstance(answer, TailnetBusesRead)
    assert answer != TailnetBusesRead((BUS,)), "the asking process answered its own read"


def test_a_read_only_ui_cannot_issue_profiles(comms, monkeypatch):
    request = ServedRequest.serving(CommsTailnetProfileTool(found=BUS))
    prepare_native_comms(comms)
    namespace = comms.registry.store.privacy().namespace
    with pytest.raises(ToolRefusedError, match="reads only"):
        UiReadCaller(UiGrantId.mint(), namespace).invoke(request, comms)


def test_profile_requests_use_core_membership_and_return_values(comms, monkeypatch):
    monkeypatch.setattr(TailnetBuses, "peers", classmethod(lambda cls: (PEER,)))
    refused = PeerRefusedProfile(BUS, "peer's own refusal")
    calls = []
    monkeypatch.setattr(HostTailnetProfiles, "ask", classmethod(
        lambda cls, found, previous: calls.append((found, previous)) or refused))
    request = ServedRequest.serving(CommsTailnetProfileTool(found=BUS))
    prepare_native_comms(comms)
    namespace = comms.registry.store.privacy().namespace
    answer = UiCaller(UiGrantId.mint(), namespace).invoke(request, comms)
    assert FieldCodec.decode(AskedPeer, FieldCodec.encode(answer)) == refused
    assert calls == [(BUS, ())]
    monkeypatch.setattr(TailnetBuses, "peers", classmethod(lambda cls: ()))
    with pytest.raises(ValueError, match="no longer a peer"):
        UiCaller(UiGrantId.mint(), namespace).invoke(request, comms)
    assert len(calls) == 1, "caller-supplied addresses never become arbitrary host-side SSH"


@pytest.mark.parametrize("failure", (FileNotFoundError("tailscale absent"),
                                    subprocess.TimeoutExpired("tailscale", 24)))
def test_a_missing_or_stalled_cli_is_reported_not_an_empty_tailnet(monkeypatch, failure):
    def unavailable(*args, **kwargs):
        raise failure
    monkeypatch.setattr(subprocess, "run", unavailable)
    with pytest.raises(RuntimeError, match="tailscale"):
        TailnetBuses.peers()


def test_ssh_diagnostics_do_not_become_part_of_a_successful_json_answer(monkeypatch):
    import json
    answer = json.dumps({"threads": [{"name": "one"}]})
    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: subprocess.CompletedProcess(
        args[0], 0, answer, "Warning: Permanently added host to known hosts.\n"))
    assert TailnetBuses.probe(PEER) == PeerHoldsBus(PEER, 1)


def test_a_typed_address_must_name_a_peer_core_already_reports():
    """Typing adds a bus Core's tailnet reports and discovery did not offer, never an
    arbitrary ssh destination.

    The guard this holds was already in ServedCommsTailnetProfileTool - "a remote caller
    cannot turn a discovered row into arbitrary host-side SSH" - and adding a typed row is
    exactly what it exists to stop, so each member says which peer it means among Core's
    own and one guard covers both kinds.
    """

    peers = (PEER,)
    # Either spelling Tailscale itself uses resolves to the peer, not to the text.
    assert NamedHost.typed(PEER.name).on_tailnet(peers) == PEER
    assert NamedHost.typed(PEER.address).on_tailnet(peers) == PEER
    assert NamedHost.typed(f"  {PEER.name} ").on_tailnet(peers) == PEER

    for elsewhere in ("evil.example", "10.0.0.1", "localhost", ""):
        with pytest.raises(ValueError, match="not a peer on Core's tailnet"):
            NamedHost.typed(elsewhere).on_tailnet(peers)

    # A discovered row is checked the same way, so a stale one cannot be replayed - and
    # it says its own case, because that row WAS a peer when the probe saw it.
    assert BUS.on_tailnet(peers) == PEER
    with pytest.raises(ValueError, match="no longer a peer on Core's tailnet"):
        PeerHoldsBus(TailnetPeer("ghost", "1.2.3.4", True), 1).on_tailnet(peers)


# --- test_tool_replies.py ---

def test_every_tool_declares_a_tool_result():
    for tool in ServedRequest.members_with(ServedRequest):
        result = tool.result_type()
        assert all(issubclass(member, ToolResult) for member in (get_args(result) or (result,))), tool.declared_name


