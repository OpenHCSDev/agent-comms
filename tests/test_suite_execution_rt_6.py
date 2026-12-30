from conftest import rollback_journal_coordination
"""Consolidated execution behavioral regression suite (13 modules, 55 tests)."""

import pickle
from dataclasses import replace
import pytest
from agent_comms.errors import RouteChangedError, UnregisteredThreadError
from agent_comms.execution.input_attempt import UnobservedInputDeliveryScope, UnresolvedInput
from agent_comms.execution.input_disposition import DeliveryOverview
from agent_comms.execution.input_key import AcpInputKey
from agent_comms.messaging.notification_progress import SendingProgress
from python_introspect.nominal.field_codec import FieldCodec
from agent_comms.nominal.field_codec import InputId
from agent_comms.registry.thread_presentation import (
    IdleThreadPresentationStatus,
    NoThreadPresentation,
    OtherRouteThread,
    SessionDisconnected,
    StatusPending,
    ThreadPresentationStatus,
    WorkingThreadPresentationStatus,
)
from agent_comms.ui_model.delivery import DeliveryView, ReadDeliveryView
from agent_comms.ui_model.status import ThreadStatusModel
import asyncio
import json
import os
from pathlib import Path
from agent_comms.execution.input_attempt import BoundUnknownInput
from agent_comms.execution.input_disposition import InputDispositions
from agent_comms.execution.process_platform import ProcessIdentity
from agent_comms.execution.input_key import AcpInputKey, BusInputKey
from agent_comms.execution.reported_turn import ReportedTurn
from agent_comms.messaging.message_page import PageBounds
from python_introspect.nominal.field_codec import FieldCodec
from agent_comms.nominal.field_codec import InputId, TurnId
from python_introspect.nominal.text_digest import TextDigest
from agent_comms.planning.goal_actions import SetGoalAction
from agent_comms.planning.goal_waits import RecordedGoalWait
from agent_comms.projects.checkouts import Checkout
from agent_comms.registry.threads import NativeThread
from agent_comms.transport.tool_caller import NoThreadCaller, ThreadCaller
from agent_comms.transport.tool_invocation import invoke_tool
from goal_owner_fixture import canonical_goal_wire
from stored_inputs import insert_inputs, stored_inputs
import sqlite3
from agent_comms.coordination.coordinator import Coordination
from agent_comms.coordination.database import CoordinationStore
from agent_comms.execution.channel_coding_tools import CodingToolSocket
from agent_comms.execution.queued_input import InitialInput
from agent_comms.execution.selected.tool_broker import verify_sent_full_input
from agent_comms.nominal.field_codec import InputId
from agent_comms.transport.native_tool_call import AwaitingClaim, ExecutingCall, SelectedToolBusy
from agent_comms.transport.native_tools import NativeToolDeclaration
from agent_comms.transport.tool_declaration import SelectedToolDenied
from agent_comms_hooks import ToolRefusedError
from conftest import answer_rules
from native_backend_fixture import native_backend_fixture
from agent_comms.execution.acp_failure import NoRetry
from agent_comms.execution.backend import TurnOutput
from agent_comms.execution.input_key import TurnInputKey
from agent_comms.execution.native_arguments import SelectedModel
from agent_comms.execution.native_failures import NativePiUnavailable
from agent_comms.execution.native_pi import NativeEmptyAnswer
from agent_comms.execution.native_startup import NativeStartupPolicy
from agent_comms.execution.pi_counts import UsageAccount
from agent_comms.execution.pi_events import NativeRetryEnd
from agent_comms.execution.pi_payloads import FailedProviderRetry, PiMessage, SucceededProviderRetry
from agent_comms.execution.queued_input import AcceptedTurn
from agent_comms.execution.tracked_turn import (
    CompletedTrackedTerminal,
    PendingTrackedTerminal,
    TrackedTurnSession,
)
from agent_comms.execution.turn_failure import (
    ModelRequestFailed,
    NativePiTerminalFailure,
    NoTurnFailure,
    RetryableModelRequestFailure,
)
from agent_comms.execution.turn_goal_permission import OwnerGoalPermission, TurnGoalPermission
from agent_comms.execution.turn_inbox import SteerInputPolicy
from agent_comms.execution.turn_input_source import AcceptedFollowingInput, DeliveredFollowingInput
from agent_comms.execution.turn_watchdog import DEFAULT_MODEL_WAIT, ProgressWatchdog
from agent_comms.nominal.field_codec import InputId, TurnId
from agent_comms.planning.goal_authority import NoGoalAuthority
from agent_comms.execution.acp import CommsAgent
from agent_comms.comms import wire
from agent_comms.execution.acp_extension import TranscriptSnapshotUpdate, decode_updates
from agent_comms.execution.pi_payloads import PiMessage, UserMessage
from agent_comms.execution.session_file import RegistrySessionLocation
from agent_comms.execution.transcript_routes import (
    DisplayText,
    InputDisplay,
    NoDisplayText,
    SentInputText,
    TranscriptProjection,
)
from agent_comms.execution.turn_item import FreshNativeIdText
from agent_comms.nominal.field_codec import AcpSessionId
from agent_comms.transport.native_tool_transport import AcpUpdateSink
from bus_record_fixture import FIRST_INPUT_ID, SECOND_INPUT_ID, THIRD_INPUT_ID
from conftest import installed_comms, transcript_records
import logging
import multiprocessing
from functools import partial
from agent_comms.execution.controller import NO_CONTROLLER
from agent_comms.execution.native_arguments import GivenBinary
from agent_comms.messaging.notification_reads import LiveNotificationRead
from agent_comms.ui_model.observation import (
    ObservationProcess,
    ObserverDied,
    ReadNotifications,
    StopObserving,
)
from agent_comms.ui_model.observation_service import LocalRouteObservation
from delivery_owner_fixture import canonical_agent, start_headless_owner
from test_runtime import until
from contextlib import closing
from agent_comms.coordination.errors import StaleRevision
from agent_comms.execution.acp_extension import TranscriptSnapshotUpdate
from agent_comms.execution.transcript_routes import NoDisplayText
from agent_comms.registry.thread_text import (
    ForkedParent,
    GivenThreadText,
)
from bus_record_fixture import FIRST_INPUT_ID, SECOND_INPUT_ID
from conftest import installed_comms
from agent_comms.errors import RelationViolationError
from agent_comms.execution.transcript_routes import (
    DisplayText,
    InputDisplay,
    NoDisplayText,
    SentInputText,
    TranscriptRoutes,
)
from agent_comms.execution.turn_item import FreshNativeId
from agent_comms.messaging.routing import MessageRoute, TurnRouting
from bus_record_fixture import INPUT_ID
from agent_comms.execution.native_input_record import TriageNativeExecution
from agent_comms.execution.native_runtime_input import NativeRuntimeInput
from agent_comms.execution.selected.triage import (
    FullSelectedTriage,
    IgnoreSelectedTriage,
    InvalidTriageDecision,
    RejectedTriageOutcome,
    SelectedTriage,
)
from test_coordinated_runtime import tmp_path  # noqa: F401
from test_live_context_notifications import acknowledge_context, recorded_input_context
from test_native_failure_recovery import prepared_native_triage
from agent_comms.execution.process_identity import NoProcess
from agent_comms.execution.reported_turn import NoReportedTurn
from agent_comms.execution.turn_lease import (
    ActiveTurn,
    FinishedTurn,
    NoTurn,
    NoTurnRecord,
    TurnDeclaration,
)
from agent_comms.execution.turn_phase import ToolRunningPhase
from python_introspect.nominal.field_codec import FieldCodec
from agent_comms.nominal.field_codec import TurnId
from agent_comms.registry.thread_identity import (
    NoObservedTurn,
    RecordedThreadIncarnation,
    TurnFence,
    TurnIdentity,
)
from agent_comms.execution.turn_failure import (
    InputIdUnavailable,
    ModelRequestFailed,
    ProviderRetryExhausted,
)
from typing import get_type_hints
from agent_comms.execution.turn_lease import FinishedTurnFence
from agent_comms.execution.turn_lease import NoFinishedTurn
from agent_comms.execution.turn_lease import StoredTurnRecord
from agent_comms.execution.turn_lease import TurnCompletion
from agent_comms.execution.controller import UNBOUND_CONTROLLER
from agent_comms.execution.input_drain import WakeScheduleCheck
from agent_comms.messaging.routing import ScheduledTurn
from stored_inputs import stored_inputs


# --- test_thread_presentation.py ---

@pytest.mark.parametrize("presentation", [
    NoThreadPresentation(), StatusPending().presentation("worker"),
])
def test_presentation_family_preserves_member_through_transport_and_paint(presentation):
    decoded = pickle.loads(pickle.dumps(presentation))
    assert decoded == presentation
    assert decoded.same_status(presentation)
    assert decoded.same_observation(presentation)
    painted = SessionDisconnected("viewer closed").over(decoded)
    assert type(painted) is type(decoded)
    assert painted.read_identity is decoded.read_identity
    assert painted.notifications == decoded.notifications
    assert painted.binding == decoded.binding


def test_missing_presentation_owns_source_absence_and_retired_status(comms):
    presentations = comms.views.thread_presentations(("missing",))
    absent = presentations.read("missing")
    assert absent == presentations.view("missing") == NoThreadPresentation()
    assert absent.published() is absent
    assert absent.sent_notifications() == ()
    assert absent.label == ""
    painted = ThreadStatusModel.known("missing", absent)
    retired = ThreadStatusModel.known("missing", NoThreadPresentation())
    assert isinstance(painted.presentation, NoThreadPresentation)
    assert painted.lines == retired.lines
    assert painted.summary == retired.summary
    assert painted.presentation.same_status(retired.presentation)
    assert painted.presentation.label == retired.presentation.label
    with pytest.raises(UnregisteredThreadError):
        painted.presentation.require("missing")
    readable = {}
    absent.collect_revision_input("missing", readable)
    assert readable == {}
    with pytest.raises(UnregisteredThreadError, match="Thread presentation unavailable: missing"):
        presentations.require("missing")


def test_other_route_status_presents_the_route_owners_explanation():
    row = ThreadStatusModel.other_route("x")
    assert row.name == "x"
    assert isinstance(row.status, OtherRouteThread)
    assert row.lines == row.summary == (RouteChangedError.reader_sentence,)
    assert row.presentation.title == "x"


@pytest.mark.parametrize("original", [
    IdleThreadPresentationStatus(), WorkingThreadPresentationStatus(),
    SendingProgress(23), SessionDisconnected("original disconnect"),
])
def test_attention_preserves_the_original_member_and_fields(original):
    status = original.with_attention("Inbox unavailable").with_attention("Original failure")
    assert type(status) is type(original)
    assert status == replace(original, details=("Inbox unavailable", "Original failure"))
    assert status.is_working() == original.is_working()
    assert FieldCodec.decode(ThreadPresentationStatus, FieldCodec.encode(status)) == status
    assert status.without_work() == IdleThreadPresentationStatus(details=status.details)
    assert not original.details


@pytest.mark.parametrize("status", [
    IdleThreadPresentationStatus(), WorkingThreadPresentationStatus(), SendingProgress(23),
])
def test_status_renders_attention_without_hiding_work(status):
    status = status.with_attention("Inbox unavailable", "Original failure")
    shown = status.activity_presentation("worker", "working", "Running tool")
    assert shown.label == ("worker" if status.is_working() else "! worker")
    assert shown.summary == ("Working · Running tool" if status.is_working() else "Inbox unavailable")
    row = ThreadStatusModel.known("worker", shown)
    assert row.lines == (("Working · Running tool", "Inbox unavailable", "Original failure")
                         if status.is_working() else ("Inbox unavailable", "Original failure"))
    assert row.status is status


@pytest.mark.parametrize("replacement", [False, True])
def test_idle_attention_is_carried_once_through_idle_presentation(replacement):
    status = IdleThreadPresentationStatus().with_attention("Inbox unavailable")
    ordinary = status.activity_presentation("worker", "idle", "")
    shown = status.when_idle(ordinary, lambda current: (
        IdleThreadPresentationStatus().activity_presentation(current.title, "idle", "")
        if replacement else current
    ))
    assert shown.status.details == ("Inbox unavailable",)
    assert shown.summary == "Inbox unavailable"
    assert shown.marker == "!"


@pytest.mark.parametrize("working", [False, True])
def test_input_delivery_keeps_its_explanation_and_original_work(working):
    status = WorkingThreadPresentationStatus() if working else IdleThreadPresentationStatus()
    ordinary = status.activity_presentation("worker", "thinking", "Actual work")
    delivery = ReadDeliveryView(DeliveryOverview(
        # No sequence= here: a bus input's key IS its sequence (input_attempt.py:254),
        # and this call kept passing the field that fold removed, so the test had been
        # raising TypeError in its own setup rather than checking anything.
        inputs=(UnresolvedInput(
            target="worker", text="An input that is not confirmed",
            input_id=AcpInputKey(InputId.mint()), status="unknown",
        ),), historical_count=0, dismissed_historical_count=0, historical_inputs=(),
        current_scope=UnobservedInputDeliveryScope,
    ))
    shown = delivery.presentation(ordinary)
    assert shown.status.details == (delivery.summary,)
    assert shown.summary == (ordinary.summary if working else delivery.summary)
    failed = DeliveryView().failed(ValueError("Original read failure"))
    shown = failed.presentation(ordinary)
    assert shown.status.details == ("Original read failure",)
    assert shown.summary == (ordinary.summary if working else "Original read failure")


def test_delivery_history_changes_between_unread_and_read_with_notices():
    unread = DeliveryView()
    read = ReadDeliveryView(DeliveryOverview(
        inputs=(), historical_count=3, dismissed_historical_count=0, historical_inputs=(),
        current_scope=UnobservedInputDeliveryScope,
    ))
    assert unread.history_changed(read)
    assert read.history_changed(unread)
    assert not unread.history_changed(DeliveryView())


# --- test_tool_output.py ---

OWNER_INPUT_KEY = AcpInputKey(InputId.mint())


def seed_unknown(comms, count, text):
    dispositions = InputDispositions(comms.root)
    rows = {
        f"bus:{index}": FieldCodec.encode(
            BoundUnknownInput(
                key=BusInputKey(index),
                sequence=index,
                owner="b",
                claim_generation=index,
                target="b",
                source_text=f"{index}: {text}",
                turn_id=TurnId('9f73871819f6ae95a1bbcac63e1880f4'),
                native_id=InputId("f" * 32),
                sent_digest=TextDigest.of("private-native-prompt"),
            )
        )
        for index in range(1, count + 1)
    }
    insert_inputs(comms.root, rows)
    return dispositions


@pytest.fixture
def inbox_comms(root):

    comms = canonical_goal_wire(root)
    for name in ("a", "b"):
        comms.registry.declare(NativeThread(name=name, tags=frozenset(), worktree=Checkout(Path('/wt'))))
    return comms


@pytest.mark.parametrize("count,text", [
    pytest.param(1, "Earlier unresolved message", id="small"),
    pytest.param(930, "historical input " * 65, id="many-inputs"),
    pytest.param(1, "🧪漢" * 40_000, id="large-unicode"),
])
def test_uncertain_inputs_do_not_stop_the_message_page_draining(inbox_comms, count, text):
    comms = inbox_comms
    ledger = seed_unknown(comms, count, text)
    comms.messaging.send("a", "b", "An unread new message")
    authority_before = ledger.path.read_bytes()
    expected = {
        "messages": [message.to_wire() for message in comms.bus.inbox("b").page.messages],
        "remaining": 0,
        "unresolved_inputs": FieldCodec.encode(comms.goals.unresolved_inputs("b")),
    }

    result = invoke_tool(comms, "comms_inbox", {"thread": "b"}, caller=NoThreadCaller())

    assert result == expected
    assert comms.bus.pending_count("b") == 1  # Reading records nothing.
    assert ledger.path.read_bytes() == authority_before
    assert "private-native-prompt" not in json.dumps(result)
    assert "native_id" not in json.dumps(result)


@pytest.mark.parametrize("limit", [0, -1])
def test_invalid_page_limit_refuses_before_reading(inbox_comms, limit):
    comms = inbox_comms
    ledger = seed_unknown(comms, 1, "body" * 20_000)
    comms.messaging.send("a", "b", "Still unread after failure")
    authority_before = ledger.path.read_bytes()

    with pytest.raises(ValueError):
        invoke_tool(comms, "comms_inbox", {"thread": "b", "limit": limit}, caller=NoThreadCaller())
    assert comms.bus.pending_count("b") == 1
    assert ledger.path.read_bytes() == authority_before


@pytest.mark.parametrize("large_body", ["large relevant reply " * 5_000, "🧪" * 3_000])
def test_large_standby_review_returns_complete_messages_without_files(
    inbox_comms, monkeypatch, large_body
):
    turn_id = TurnId.mint()
    comms = inbox_comms
    monkeypatch.setenv("AGENT_COMMS_THREAD", "b")
    goal = comms.goals.update_goal(
        "b", SetGoalAction(text="Wait for a after reviewing its replies")
    )
    messages = [
        comms.messaging.send("a", "b", body).message
        for body in (large_body, "Previously reviewed reply")
    ]
    dispositions = InputDispositions(comms.root)
    for message in messages:
        dispositions.record(
            BusInputKey(message.seq),
            seq=message.seq,
            owner="b",
            claim_scope=1,
            target="b",
            text=message.body,
        )
    dispositions.record(
        OWNER_INPUT_KEY,
        seq=None,
        owner="b",
        claim_scope=1,
        target="b",
        text="Uncertain owner follow-up",
    )
    dispositions.review_for_goal(
        (BusInputKey(messages[1].seq),),
        owners=frozenset({"b"}),
        goal_id=goal.id,
        goal_revision=goal.revision,
        turn_id=ReportedTurn(turn_id),
    )
    review = comms.goals.goal_input_review("b", goal.id, ["a"])
    before = stored_inputs(dispositions.root)
    result = invoke_tool(
        comms,
        "comms_inbox",
        {"thread": "b", "standby": {"goal_id": goal.id, "wait_for": ["a"]}}, caller=NoThreadCaller(),
    )
    assert result["standby_review"] == FieldCodec.encode(review)
    # Nothing took either message, so every message the page did not show remains.
    assert result["remaining"] == len(messages) - len(result["messages"])
    assert stored_inputs(dispositions.root) == before
    report = {
        "goal_id": goal.id,
        "status": "standby",
        "progress": "Waiting for a",
        "wait_for": ["a"],
    }
    with pytest.raises(ValueError):
        invoke_tool(comms, "comms_goal", report, caller=ThreadCaller("b"))
    assert stored_inputs(dispositions.root) == before
    full_review = result["standby_review"]
    assert full_review["messages"][0]["text"] == messages[0].body
    comms.registry.register(
        replace(comms.registry.require("a"), process_identity=ProcessIdentity.capture(os.getpid()))
    )
    comms.agents.begin_turn("a", TurnId('4daf63889e45125a5366649d6a99e6f1'))
    invoke_tool(comms, "comms_goal", {**report, "reviewed_inputs": full_review["reviewed_inputs"]}, caller=ThreadCaller("b"))
    assert isinstance(comms.goals.goal_wait("b"), RecordedGoalWait)
    assert all(
        stored_inputs(dispositions.root).rows[BusInputKey(message.seq)].declared_name == "reserved"
        for message in messages
    )
    assert stored_inputs(dispositions.root).rows[OWNER_INPUT_KEY].declared_name == "reserved"
    assert not stored_inputs(dispositions.root).rows.get(OWNER_INPUT_KEY).goal_reviews


def test_dependency_review_and_ack_survive_large_excluded_history(
    inbox_comms, monkeypatch
):
    turn_id = TurnId.mint()
    comms = inbox_comms
    monkeypatch.setenv("AGENT_COMMS_THREAD", "b")
    # The reviewed standby liveness gate refuses a declared dependency with
    # no active turn. Give "a" a live in-process turn for this fixture only.
    comms.registry.declare(
        replace(comms.registry.require("a"), process_identity=ProcessIdentity.capture(os.getpid()))
    )
    comms.agents.begin_turn("a", TurnId('90b11de4e45af4329532e30ce2beb544'))
    goal = comms.goals.update_goal("b", SetGoalAction(text="Review a and wait for its next reply"))
    dispositions = InputDispositions(comms.root)
    for index in range(930):
        dispositions.record(
            AcpInputKey(InputId(f"{index:032x}")),
            seq=None,
            owner="b",
            claim_scope=1,
            target="b",
            text="Uncertain owner input " * 45,
        )
    messages = [
        comms.messaging.send("a", "b", body).message
        for body in ("Already reviewed", "Complete new reply: " + "x" * 548)
    ]
    for message in messages:
        dispositions.record(
            BusInputKey(message.seq),
            seq=message.seq,
            owner="b",
            claim_scope=1,
            target="b",
            text=message.body,
        )
    dispositions.review_for_goal(
        (BusInputKey(messages[0].seq),),
        owners=frozenset({"b"}),
        goal_id=goal.id,
        goal_revision=goal.revision,
        turn_id=ReportedTurn(turn_id),
    )
    before = stored_inputs(dispositions.root)
    result = invoke_tool(
        comms, "comms_inbox", {"thread": "b", "standby": {"goal_id": goal.id, "wait_for": ["a"]}}, caller=NoThreadCaller()
    )
    review = result["standby_review"]
    assert [row["text"] for row in review["messages"]] == [messages[1].body]
    assert review["reviewed_inputs"] == [f"bus:{messages[1].seq}"]
    assert review["goal_id"] == goal.id and review["wait_for"] == ["a"]
    assert len(review["already_reviewed_inputs"]) == 1
    assert len(review["excluded_inputs"]) == 930
    assert comms.bus.pending_count("b") == len(messages)  # Reading records nothing.
    assert result["remaining"] == len(messages) - len(result["messages"])
    assert stored_inputs(dispositions.root) == before
    assert review == FieldCodec.encode(comms.goals.goal_input_review("b", goal.id, ["a"]))
    report = {
        "goal_id": goal.id,
        "status": "standby",
        "progress": "Wait for next reply",
        "wait_for": ["a"],
        "reviewed_inputs": review["reviewed_inputs"],
    }
    with pytest.raises(ValueError):
        invoke_tool(
            comms, "comms_goal",
            {**report, "reviewed_inputs": [str(AcpInputKey(InputId("0" * 32)))]},
            caller=ThreadCaller("b"),
        )
    assert stored_inputs(dispositions.root) == before
    # A reply arriving after this snapshot still blocks standby atomically.
    late = comms.messaging.send("a", "b", "New evidence after inbox inspection").message
    dispositions.record(
        BusInputKey(late.seq), seq=late.seq, owner="b", claim_scope=1, target="b", text=late.body
    )
    after_arrival = stored_inputs(dispositions.root)
    with pytest.raises(ValueError):
        invoke_tool(comms, "comms_goal", report, caller=ThreadCaller("b"))
    assert stored_inputs(dispositions.root) == after_arrival
    fresh = invoke_tool(
        comms, "comms_inbox", {"thread": "b", "standby": {"goal_id": goal.id, "wait_for": ["a"]}}, caller=NoThreadCaller()
    )["standby_review"]
    assert fresh["reviewed_inputs"] == [f"bus:{messages[1].seq}", f"bus:{late.seq}"]
    invoke_tool(comms, "comms_goal", {**report, "reviewed_inputs": fresh["reviewed_inputs"]}, caller=ThreadCaller("b"))
    assert isinstance(comms.goals.goal_wait("b"), RecordedGoalWait)
    assert (stored_inputs(dispositions.root).rows[
        BusInputKey(messages[1].seq)].declared_name == "reserved")
    assert not stored_inputs(dispositions.root).rows.get(
        AcpInputKey(InputId("0" * 32))).goal_reviews


def test_inbox_page_bound_keeps_the_next_page_unread(inbox_comms):
    comms = inbox_comms
    expected = [comms.messaging.send("a", "b", str(index)).message for index in range(5)]
    page = comms.bus.inbox_at("b", comms.registry.snapshot(), bounds=PageBounds(limit=2))
    assert page.page.messages == tuple(expected[:2])
    assert page.remaining == 3
    untaken = comms.bus.untaken_at("b", comms.registry.snapshot(), bounds=PageBounds(limit=2))
    assert untaken.page == page.page
    for _ in range(2):
        result = invoke_tool(
            comms, "comms_inbox", {"thread": "b", "limit": 2}, caller=NoThreadCaller(),
        )
        assert result["messages"] == [message.to_wire() for message in expected[:2]]
        assert result["remaining"] == 3
        assert comms.bus.pending_count("b") == 5


@pytest.mark.asyncio
async def test_watch_drains_multiple_pages_without_another_file_event(inbox_comms):
    comms = inbox_comms
    expected = [comms.messaging.send("a", "b", str(index)).message for index in range(201)]
    watcher = comms.watch("b")
    try:
        async with asyncio.timeout(5):
            received = [await anext(watcher) for _ in expected]
    finally:
        await watcher.aclose()
    assert received == expected
    assert comms.bus.pending_count("b") == len(expected)


# --- test_tool_refusal_reasons.py ---

def reply(error: Exception) -> str:
    """What the agent reads as the tool result when the owner refuses a call."""
    return CodingToolSocket.failure_response(error)["error"]


def test_edit_of_a_missing_file_inside_the_project_says_it_does_not_exist(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    edit = NativeToolDeclaration.decode(
        "call", "edit", {"path": "absent.py", "edits": [{"oldText": "1", "newText": "2"}]}
    )
    with pytest.raises(ToolRefusedError) as refused:
        edit.allowed_claim().normalized(project)
    assert reply(refused.value) == f"File does not exist: {project / 'absent.py'}"


def test_a_terminal_before_any_claim_records_the_refusal_instead_of_failing_the_turn(tmp_path):
    """A call the harness refused never reaches consume, so it owes no terminal.

    AwaitingClaim.consume moves the claim to UncertainClaim before awaiting the action,
    so a claim still awaiting at terminal proves the action never started. Raising there
    turned a refused call into a failed turn under a message naming the wrong cause.
    """
    def pending():
        return NativeToolDeclaration.decode(
            "call", "edit", {"path": "owner.py", "edits": [{"oldText": "1", "newText": "2"}]}
        )

    refused = pending()
    assert isinstance(refused.progress.claim_scope, AwaitingClaim)
    refused.progress.observation = ExecutingCall()
    refused.finish("edit", True, tmp_path / "coordination.sqlite3", InputId.mint(), 0)

    succeeded = pending()
    succeeded.progress.observation = ExecutingCall()
    with pytest.raises(SelectedToolDenied, match="succeeded without owner claim_scope"):
        succeeded.finish("edit", False, tmp_path / "coordination.sqlite3", InputId.mint(), 0)


def test_busy_coordination_database_is_reported_as_busy(tmp_path, private_comms):
    path = rollback_journal_coordination(CoordinationStore.path_in(private_comms.root))
    with Coordination(str(path)) as store:
        writer = sqlite3.connect(path, isolation_level=None)
        try:
            writer.execute("BEGIN EXCLUSIVE")
            with pytest.raises(SelectedToolBusy) as busy:
                verify_sent_full_input(store, None, "owner", InputId.mint())
            writer.execute("ROLLBACK")
            assert "busy" in reply(busy.value)
            # With the database free the same call reaches the real check.
            with pytest.raises(SelectedToolDenied):
                verify_sent_full_input(store, None, "owner", InputId.mint())
        finally:
            writer.close()


@pytest.mark.asyncio
async def test_owned_native_edit_of_a_missing_file_returns_the_refusal(
        tmp_path, native_runtime_package):
    """An acquired native owner returns admission's error through its actual socket."""
    import asyncio
    import json


    async with native_backend_fixture(tmp_path, package=native_runtime_package) as saved:
        await saved.author_history()
        async with saved.open_owner(native_options=(), auto_wake=False) as (agent, session_id):
            worker = agent.sessions.require(session_id)
            registry = agent._comms.registry
            owner = registry.require(worker)
            missing = registry.storage_rule.roots_of(owner).scratch / "absent.py"
            assert not missing.exists()
            saved.provider.tool_call = (
                "edit", {"path": str(missing), "edits": [{"oldText": "1", "newText": "2"}]},
            )
            answer_rules(agent._comms, worker)
            async with asyncio.timeout(40):
                await InitialInput.run(
                    agent.inputs, session_id, worker, "Exercise the missing-file edit",
                    display_text="Exercise the missing-file edit", input_id=InputId.mint(),
                )
            # Pi's own session writer records the real tool result; no policy,
            # turn, permission token or tool-execution event is fabricated here.
            messages = (json.loads(line) for line in saved.session.read_text().splitlines())
            results = [row["message"] for row in messages
                       if row.get("type") == "message"
                       and row["message"].get("role") == "toolResult"]
            assert len(results) == 1
            result = results[0]
            assert result["toolName"] == "edit"
            assert result["isError"] is True
            assert f"File does not exist: {missing}" in "\n".join(
                part["text"] for part in result["content"] if part["type"] == "text"
            )
            assert saved.provider.posts == 2, "The native turn must resume after its refusal"
            assert not missing.exists()


# --- test_tracked_native_retry.py ---

def tracked_turn(output, terminal):
    turn = object.__new__(TrackedTurnSession)
    turn.output, turn.terminal = output, terminal
    turn.finished = False
    turn.usage, turn.explicit_interrupt = UsageAccount(), False
    turn.watchdog = ProgressWatchdog(DEFAULT_MODEL_WAIT, 1, 1, NativeStartupPolicy())
    turn.watchdog.launching(lambda: 0.0, None)
    return turn


async def test_recovered_native_request_replaces_prior_refusal_terminal():
    turn = tracked_turn(TurnOutput(failure=ModelRequestFailed("provider refusal")),
                        PendingTrackedTerminal())

    event = NativeRetryEnd.from_wire({
        "type": "native_retry_end", "success": True, "attempt": 1
    })
    assert isinstance(event.outcome, SucceededProviderRetry)
    assert event.to_wire() == {
        "type": "native_retry_end", "success": True, "attempt": 1
    }
    await turn.apply_native_event(event)

    assert turn.output.failure == NoTurnFailure()
    assert not turn.finished
    assert turn.output.retry_result == NoRetry()
    assert isinstance(turn.terminal, PendingTrackedTerminal)


@pytest.mark.parametrize("previous", [NoTurnFailure(), ModelRequestFailed("prior refusal")])
async def test_exhausted_native_request_records_required_final_error(previous):
    turn = tracked_turn(TurnOutput(failure=previous), PendingTrackedTerminal())
    event = NativeRetryEnd.from_wire({
        "type": "native_retry_end",
        "success": False,
        "attempt": 3,
        "finalError": "final refusal",
    })

    assert isinstance(event.outcome, FailedProviderRetry)
    assert event.to_wire() == {
        "type": "native_retry_end",
        "success": False,
        "attempt": 3,
        "finalError": "final refusal",
    }
    await turn.apply_native_event(event)

    assert turn.finished
    assert turn.output.declared_failure == ModelRequestFailed("final refusal")
    with pytest.raises(NativePiTerminalFailure) as caught:
        turn.output.raise_if_failed(None, SelectedModel("configured", "model"))
    assert not isinstance(caught.value.failure, RetryableModelRequestFailure)
    message = PiMessage.from_wire({
        "role": "assistant", "content": [], "stopReason": "error",
        "errorMessage": "final refusal",
    })
    [event async for event in message.stop_reason.apply(turn, message)]
    assert turn.output.declared_failure == ModelRequestFailed("final refusal")


def test_failed_native_retry_end_requires_final_error_at_decode():
    with pytest.raises(ValueError):
        NativeRetryEnd.from_wire({
            "type": "native_retry_end", "success": False, "attempt": 3
        })


def following(kind):
    values = dict(keys=(), acceptance=AcceptedTurn(InputId.mint()),
                  goal_permission=TurnGoalPermission(OwnerGoalPermission(NoGoalAuthority())))
    return kind(**values, origins=()) if kind is DeliveredFollowingInput else kind(**values)


@pytest.mark.parametrize("kind", [AcceptedFollowingInput, DeliveredFollowingInput])
def test_following_display_uses_the_first_record_or_the_supplied_text(tmp_path, kind):
    dispositions = InputDispositions(tmp_path)
    source = following(kind)
    assert source.display(dispositions, "fallback") == "fallback"
    key = TurnInputKey(TurnId.mint())
    source = replace(source, keys=(key,))
    assert source.display(dispositions, "fallback") == "fallback"
    dispositions.record(key, seq=None, owner="worker", claim_scope=1,
                        target="worker", text="saved source")
    assert source.display(dispositions, "wrapped input") == "saved source"
    missing = TurnInputKey(TurnId.mint())
    assert replace(source, keys=(missing, key)).display(dispositions, "fallback") == "fallback"


@pytest.mark.parametrize("text", ["", '{"decision":"IGNORE"}', "Background answer"])
def test_delivered_notice_preserves_original_but_real_steering_can_revise(text):
    notice = following(DeliveredFollowingInput)
    steering = following(AcceptedFollowingInput)
    assert notice.when_busy is SteerInputPolicy
    assert steering.when_busy is SteerInputPolicy
    response = notice.continue_response(CompletedTrackedTerminal("Requested answer"), ["Requested answer"])
    response = response.tool_round().append(text)
    assert response.require_response([text]) == "Requested answer"
    response = notice.continue_response(response, [text]).append("Another background answer")
    assert response.require_response(["Another background answer"]) == "Requested answer"
    response = steering.continue_response(response, []).append("Revised requested answer")
    assert response.require_response(["Revised requested answer"]) == "Revised requested answer"


@pytest.mark.parametrize("response,parts", [
    (CompletedTrackedTerminal("Unmatched original"), ["Different streamed text"]),
])
@pytest.mark.parametrize("text", ["", '{"decision":"IGNORE"}', "Background answer"])
def test_notice_cannot_supply_an_unproved_original_answer(response, parts, text):
    response = following(DeliveredFollowingInput).continue_response(response, parts)
    response = response.tool_round().append(text)
    failure = NativeEmptyAnswer if not text else NativePiUnavailable
    with pytest.raises(failure):
        response.require_response([text])
    response = following(AcceptedFollowingInput).continue_response(response, [text])
    response = response.append("Real user requested this answer")
    assert response.require_response(["Real user requested this answer"]) == "Real user requested this answer"


def test_midtool_delivered_message_does_not_erase_pending_selected_answer():
    # Pi starts the steered DM after the bash result and before the only final.
    # The original selected message and the DM share this completed response;
    # the response publisher already links a started same-route DM once.
    pending = PendingTrackedTerminal().tool_round()
    pending = following(DeliveredFollowingInput).continue_response(pending, [])
    with pytest.raises(NativePiUnavailable):
        pending.require_response([])
    completed = pending.append("Shared final answer")
    assert completed.require_response(["Shared final answer"]) == "Shared final answer"


async def test_successful_provider_recovery_does_not_discard_retained_requested_answer():
    turn = tracked_turn(TurnOutput(failure=ModelRequestFailed("503 overloaded")),
                        following(DeliveredFollowingInput).continue_response(
                            CompletedTrackedTerminal("Requested answer"), ["Requested answer"]))
    await turn.apply_native_event(NativeRetryEnd.from_wire({
        "type": "native_retry_end", "success": True, "attempt": 1,
    }))
    assert turn.output.failure == NoTurnFailure()
    turn.terminal = turn.terminal.append("")
    assert turn.terminal.require_response([]) == "Requested answer"


# --- test_transcript_input_display.py ---

GOAL_PROMPT = (
    "Persistent goal deadbeef: Read files until stopped.\n"
    "Coordination context: private owner instructions\n\n"
    "Continue working toward the active goal."
)


def saved_row(native_id, text, *, images=False, role="user"):
    content = [{"type": "text", "text": text}]
    if images:
        content.append({"type": "image", "mimeType": "image/png", "data": "secret-image"})
    return transcript_records.message(
        {"role": role, "inputId": str(native_id), "content": content},
        id=FreshNativeIdText.decode(native_id[:8]),
    )


def test_saved_goal_prompt_hidden_but_followup_and_images_survive_reopen(tmp_path):
    comms = installed_comms(tmp_path / "wire")
    comms.registry.declare(NativeThread('worker', frozenset(), Checkout(tmp_path)))
    # These annotations are committed before sending, before Pi creates its first file.
    comms.transcripts.routes.record_input_display(FIRST_INPUT_ID, NoDisplayText())
    comms.transcripts.routes.record_input_display(
        SECOND_INPUT_ID, DisplayText("Please inspect this image\nthen continue.")
    )
    # Send now checks the same already-bound ID again; it cannot change its display.
    comms.transcripts.routes.record_input_display(
        SECOND_INPUT_ID, DisplayText("User follow-up: private wrapper"))
    session = tmp_path / "session.jsonl"
    rows = [
        saved_row(FIRST_INPUT_ID, GOAL_PROMPT),
        saved_row(
            SECOND_INPUT_ID, "User follow-up:\nPlease inspect this image\nthen continue.",
            images=True,
        ),
        # A genuine user may quote these exact words; never filter by prefix.
        saved_row(THIRD_INPUT_ID, GOAL_PROMPT),
        saved_row(FIRST_INPUT_ID, "assistant reply", role="assistant"),
    ]
    session.write_text("".join(json.dumps(row) + "\n" for row in rows))
    comms.threads.attach_session((attachment_owner := comms.registry.require("worker")), str(session), process=attachment_owner.process_identity)
    reopened = wire(comms.root)
    events = reopened.transcripts.capture_page_read("worker").read().events
    assert [event.text for event in events if event.declared_name == "context"] == [
        GOAL_PROMPT,
        "User follow-up:\nPlease inspect this image\nthen continue.",
    ]
    assert [
        (event.declared_name, event.text) for event in events if event.declared_name != "context"
    ] == [
        ("user", "Please inspect this image\nthen continue."),
        ("user", "[Image attachment: image/png]"),
        ("user", GOAL_PROMPT),
        ("assistant", "assistant reply"),
    ]


def test_incomplete_durable_annotation_schema_is_not_repaired(tmp_path):
    comms = wire(tmp_path / "wire")
    comms.transcripts.routes.record_input_display(FIRST_INPUT_ID, DisplayText("first input"))
    path = comms.transcripts.routes.path
    with sqlite3.connect(path) as connection:
        connection.execute("DROP TABLE transcript_route")
    before = path.read_bytes()
    reopened = wire(comms.root)
    with pytest.raises(ValueError):
        reopened.transcripts.routes.record_input_display(SECOND_INPUT_ID, NoDisplayText())
    with pytest.raises(ValueError), reopened.transcripts.routes.for_session("session") as routes:
        routes.input_display(FIRST_INPUT_ID)
    assert path.read_bytes() == before


@pytest.mark.asyncio
async def test_acp_saved_transcript_replay_hides_only_owned_internal_input(tmp_path):
    comms = installed_comms(tmp_path / "wire")
    session = tmp_path / "session.jsonl"
    session.write_text(
        "".join(
            json.dumps(row) + "\n"
            for row in [
                saved_row(FIRST_INPUT_ID, GOAL_PROMPT),
                saved_row(SECOND_INPUT_ID, "User follow-up:\ntest2"),
                saved_row(THIRD_INPUT_ID, "Done reading", role="assistant"),
            ]
        )
    )
    comms.registry.declare(NativeThread('worker', frozenset(), Checkout(tmp_path), session_file=RegistrySessionLocation.from_path(str(session), comms.root)))
    comms.transcripts.routes.record_input_display(FIRST_INPUT_ID, NoDisplayText())
    comms.transcripts.routes.record_input_display(SECOND_INPUT_ID, DisplayText("test2"))
    agent = CommsAgent(wire(comms.root), auto_wake=False)
    updates = []
    destinations = []
    destination = AcpSessionId("input-display-destination")

    class Client(AcpUpdateSink):
        async def publish_update(self, *, session_id, update):
            destinations.append(session_id)
            updates.append(update)
            return True

    try:
        await agent.sessions.transcript.replay(
            "worker", session_id=destination, client=Client(),
        )
        assert destinations == [destination]
        facts = decode_updates(updates[0].field_meta)
        snapshot, = (fact for fact in facts if isinstance(fact, TranscriptSnapshotUpdate))
        events = snapshot.page.events
        assert [event.text for event in events if event.declared_name == "context"] == [
            GOAL_PROMPT,
            "User follow-up:\ntest2",
        ]
        assert [
            (event.declared_name, event.text) for event in events if event.declared_name != "context"
        ] == [
            ("user", "test2"),
            ("assistant", "Done reading"),
        ]
    finally:
        await agent.shutdown()


@pytest.mark.parametrize(("content", "expected"), [
    ({}, False), ({"content": None}, False),
    ({"content": ""}, True), ({"content": []}, True),
])
def test_empty_reported_content_is_not_omitted(content, expected):
    message = UserMessage.from_wire({"role": "user", **content})
    display = InputDisplay(
        FIRST_INPUT_ID, NoDisplayText(), sent_text_digest=SentInputText("").digest,
    )
    assert message.matches_display(display.sent_text_digest) is expected
    assert message.to_wire()["content"] == content.get("content")


def test_adjacent_assistant_text_parts_preserve_one_markdown_message(tmp_path):
    events = PiMessage.from_wire(
        {
            "role": "assistant",
            "content": [
                {"type": "text", "text": "## Summary\n\n**Bold"},
                {"type": "text", "text": " text**\n\n- First\n- Second\n"},
                {"type": "thinking", "thinking": "separate reasoning"},
                {"type": "text", "text": "After reasoning."},
            ],
        }
    ).transcript_events(TranscriptProjection(position="assistant"), transcript_records.timestamp.at.timestamp())
    assert [(event.declared_name, event.text) for event in events] == [
        ("assistant", "## Summary\n\n**Bold text**\n\n- First\n- Second\n"),
        ("thinking", "separate reasoning"),
        ("assistant", "After reasoning."),
    ]


# --- test_transcript_observation_lifetime.py ---

@pytest.fixture
async def headless_owner(comms, tmp_path, caplog, native_runtime_package):
    owner = canonical_agent(comms, agent_bin=GivenBinary('pi'),
                            auto_wake=False)
    try:
        thread = await Coordination.run_worker(
            partial(owner.sessions.declare_thread, str(tmp_path))
        )
        # canonical_agent connects a FakeClient; a headless owner has no client at all.
        owner.on_connect(NO_CONTROLLER)
        await start_headless_owner(owner, thread.name, owner.inputs.configuration.launch)
        yield owner
    finally:
        await owner.shutdown()
    assert not [record for phase in ('setup', 'call', 'teardown')
                for record in caplog.get_records(phase) if record.levelno >= logging.ERROR]


def observation_children():
    return tuple(child for child in multiprocessing.active_children()
                 if child.name == 'agent-comms-observation')


async def test_headless_bind_has_no_observation_process(headless_owner, tmp_path):
    session, = headless_owner.sessions.published
    state = headless_owner.inputs.state(session).owned()
    await headless_owner.sessions.start_owner(state.configuration.launch, state.owner)
    assert headless_owner.sessions.client is NO_CONTROLLER
    assert headless_owner.sessions.require(session) == session
    assert observation_children() == ()


async def test_subscriptions_read_history_without_an_observation_process(headless_owner):
    """The owner reads its own stores: attached clients never cost it an interpreter."""
    owner = headless_owner
    session, = owner.sessions.published
    thread = owner._comms.registry.require(owner.sessions.require(session))
    frontend = canonical_agent(owner._comms, auto_wake=False)
    first = frontend._create_runtime_proxy(thread, session)
    second = frontend._create_runtime_proxy(thread, session)
    try:
        await first.subscribe()
        await second.subscribe()
        await until(lambda: len(owner._runtime.clients.get(session, ())) == 2)
        assert observation_children() == ()
    finally:
        await first.close()
        await second.close()
        await frontend.shutdown()


async def test_broken_pipe_ends_subscription_with_observer_died(headless_owner):
    process = ObservationProcess(LocalRouteObservation(headless_owner._comms.route))
    pending = asyncio.create_task(process.read(
        ReadNotifications(str(headless_owner._comms.root), LiveNotificationRead(()))))
    try:
        await asyncio.sleep(0)
        process.peer.process.terminate()
        process.peer.process.join(timeout=10)
        assert not process.peer.process.is_alive()
        with pytest.raises(ObserverDied) as failed_send:
            process.request(StopObserving())
        with pytest.raises(ObserverDied) as failed_read:
            await pending
        assert failed_send.value is failed_read.value is process.status
        assert process.ended(None) is failed_send.value
        assert failed_send.value.process is process.peer.process
        assert process.reads == {}
    finally:
        await process.close()
        if not pending.done():
            pending.cancel()
            await asyncio.gather(pending, return_exceptions=True)


# --- test_transcript_read_identity.py ---

@pytest.mark.parametrize("journal_mode", ["DELETE", "WAL"])
def test_saved_input_annotation_revokes_page_without_journal_change(tmp_path, journal_mode):
    comms = installed_comms(tmp_path / "wire")
    path = tmp_path / "native.jsonl"
    native_id = FIRST_INPUT_ID
    path.write_text(json.dumps({
        "type": "message", "id": "entry", "timestamp": "2026-10-19T00:00:00Z", "message": {
            "role": "user", "inputId": native_id, "content": "private wrapper",
        },
    }) + "\n")
    comms.registry.declare(NativeThread('worker', frozenset(), Checkout(tmp_path), session_file=RegistrySessionLocation.from_path(str(path), comms.root)))
    comms.transcripts.routes.record_input_display(SECOND_INPUT_ID, NoDisplayText())
    with closing(sqlite3.connect(comms.transcripts.routes.path)) as connection:
        assert connection.execute("PRAGMA journal_mode=" + journal_mode).fetchone()[0] == journal_mode.lower()
        captured = comms.transcripts.capture_page_read("worker")
        assert captured.read().events[0].declared_name == "user"
        original = path.read_bytes()
        comms.transcripts.routes.record_input_display(native_id, NoDisplayText())
        assert path.read_bytes() == original
        assert not captured.current()
        with pytest.raises(StaleRevision):
            captured.read()
        assert comms.transcripts.capture_page_read("worker").read().events[0].declared_name == "context"


def test_native_append_preserves_captured_cut_and_fork_source_change_revokes_it(tmp_path):
    comms = installed_comms(tmp_path / "wire")
    parent = tmp_path / "parent.jsonl"
    parent.write_text(json.dumps({"type": "message", "id": "parent-1", "timestamp": "2026-10-19T00:00:00Z", "message": {
        "role": "assistant", "content": [{"type": "text", "text": "parent answer"}],
    }}) + "\n")
    comms.registry.declare(NativeThread('parent', frozenset(), Checkout(tmp_path), session_file=RegistrySessionLocation.from_path(str(parent), comms.root)))
    comms.registry.declare(NativeThread('child', frozenset(), Checkout(tmp_path), parent=ForkedParent('parent'), task=GivenThreadText('continue')))
    captured = comms.transcripts.capture_page_read("child")
    assert any(event.text == "parent answer" for event in captured.read().events)
    with parent.open("a") as output:
        output.write(json.dumps({"type": "message", "id": "parent-2", "timestamp": "2026-10-19T00:00:01Z", "message": {
            "role": "assistant", "content": [{"type": "text", "text": "later answer"}],
        }}) + "\n")
    assert not captured.current()
    assert captured.content_current()
    captured_answers = [
        event.text for event in captured.read().events if event.declared_name == "assistant"
    ]
    assert captured_answers == ["parent answer"]
    fresh = comms.transcripts.capture_page_read("child")
    assert any(event.text == "later answer" for event in fresh.read().events)
    child = tmp_path / "child.jsonl"
    child.write_text(json.dumps({"type": "message", "id": "child-1", "timestamp": "2026-10-19T00:00:00Z", "message": {
        "role": "assistant", "content": [{"type": "text", "text": "child answer"}],
    }}) + "\n")
    comms.threads.attach_session((attachment_owner := comms.registry.require("child")), str(child), process=attachment_owner.process_identity)
    with pytest.raises(StaleRevision):
        fresh.read()
    assert [event.text for event in comms.transcripts.capture_page_read("child").read().events] == ["child answer"]


def test_native_rewrite_inside_captured_cut_revokes_the_read(tmp_path):
    comms = installed_comms(tmp_path / "wire")
    path = tmp_path / "native.jsonl"
    original = json.dumps({"type": "message", "id": "entry", "timestamp": "2026-10-19T00:00:00Z", "message": {
        "role": "assistant", "content": [{"type": "text", "text": "first answer"}],
    }}) + "\n"
    replacement = original.replace("first answer", "other answer")
    assert len(replacement) == len(original)
    path.write_text(original)
    comms.registry.declare(NativeThread('worker', frozenset(), Checkout(tmp_path), session_file=RegistrySessionLocation.from_path(str(path), comms.root)))
    captured = comms.transcripts.capture_page_read("worker")

    path.write_text(replacement)

    assert not captured.content_current()
    with pytest.raises(StaleRevision):
        captured.read()


def test_thread_activity_and_annotations_do_not_replay_saved_content(tmp_path):
    from dataclasses import replace


    comms = installed_comms(tmp_path / "wire")
    path = tmp_path / "native.jsonl"
    path.write_text(json.dumps({"type": "message", "id": "entry", "timestamp": "2026-10-19T00:00:00Z", "message": {
        "role": "assistant", "content": [{"type": "text", "text": "Original retained answer"}],
    }}) + "\n")
    comms.registry.declare(NativeThread('worker', frozenset(), Checkout(tmp_path), session_file=RegistrySessionLocation.from_path(str(path), comms.root)))
    captured = comms.transcripts.capture_page_read("worker")
    original = captured.read()
    comms.registry.heartbeat("worker")
    assert captured.current()
    comms.registry.register(replace(comms.registry.require("worker"), title=GivenThreadText("Updated annotation")))
    # The original source owner still fences native bytes, routes, publication
    # proof and incarnation. A heartbeat changes annotations, not those bytes.
    assert not captured.current()
    assert captured.read() == original
    fresh = comms.transcripts.capture_page_read("worker")
    assert fresh.identity.same_content(captured.identity)
    assert TranscriptSnapshotUpdate.capture(comms.transcripts, "worker").page == fresh.read()


# --- test_transcript_routes_index.py ---

def test_current_annotations_reopen_and_replace_only_addressed_entry(tmp_path):
    path = tmp_path / "annotations"
    owner = TranscriptRoutes(path)
    first_id, second_id, absent_id = (FreshNativeId.fresh() for _ in range(3))
    with owner.for_session("session") as routes:
        assert first_id.routing_in(routes).present() == ()
    assert not path.exists()
    first = TurnRouting(reply=MessageRoute("worker", ("#first",)))
    replacement = TurnRouting(reply=MessageRoute("worker", ("#replacement",)))
    owner.record("session", (first_id, second_id), first)
    TranscriptRoutes(path).record("session", (first_id,), replacement)
    with TranscriptRoutes(path).for_session("session") as routes:
        assert first_id.routing_in(routes) == replacement
        assert second_id.routing_in(routes) == first
        assert absent_id.routing_in(routes).present() == ()


def test_binding_preserves_first_display_and_rejects_different_input(tmp_path):
    owner = TranscriptRoutes(tmp_path)
    owner.record_input_display(INPUT_ID, DisplayText("human display"))
    owner.record_input_display(INPUT_ID, DisplayText("wrapped display"), sent_text=SentInputText("exact sent text"))
    with pytest.raises(RelationViolationError):
        owner.record_input_display(INPUT_ID, DisplayText("overwrite"), sent_text=SentInputText("different text"))
    with TranscriptRoutes(tmp_path).for_session("session") as routes:
        row = routes.input_display(INPUT_ID)
        assert row.text == "human display"
        assert row.sent_text_digest.matches("exact sent text")
        assert not row.sent_text_digest.matches("different text")
    with owner.snapshot() as connection:
        assert tuple(connection.execute(
            f'SELECT text, routing, sent_text_digest FROM "{InputDisplay.declared_name}"'
        ).fetchone()) == ("human display", None, TextDigest.of("exact sent text").value)


def test_empty_display_is_present_and_internal_display_remains_absent(tmp_path):
    owner = TranscriptRoutes(tmp_path)
    owner.record_input_display(INPUT_ID, DisplayText(""), sent_text=SentInputText(""))
    with owner.for_session("session") as routes:
        assert routes.input_display(INPUT_ID).text.present() == (DisplayText(""),)
        assert routes.input_display(INPUT_ID).sent_text_digest.matches("")
    internal = TranscriptRoutes(tmp_path / "internal")
    internal.record_input_display(INPUT_ID, NoDisplayText())
    with internal.for_session("session") as routes:
        assert routes.input_display(INPUT_ID).text.present() == ()


def test_reading_an_installed_store_writes_nothing(tmp_path, monkeypatch):
    routing = TurnRouting(reply=MessageRoute("worker", ("#first",)))
    entry_id = FreshNativeId.fresh()
    TranscriptRoutes(tmp_path).record("session", (entry_id,), routing)
    TranscriptRoutes(tmp_path).record_input_display(INPUT_ID, DisplayText("shown"), sent_text=SentInputText("sent"))
    statements: list[str] = []
    connect = sqlite3.connect

    def traced(*arguments, **options):
        connection = connect(*arguments, **options)
        connection.set_trace_callback(statements.append)
        return connection

    monkeypatch.setattr(sqlite3, "connect", traced)
    reader = TranscriptRoutes(tmp_path)
    with reader.for_session("session") as routes:
        assert entry_id.routing_in(routes) == routing
        assert routes.input_display(INPUT_ID).sent_text_digest.matches("sent")
    written = [sql for sql in statements
               if sql.lstrip().split(None, 1)[0].upper()
               in {"CREATE", "ALTER", "DROP", "INSERT", "UPDATE", "DELETE", "REPLACE"}]
    assert statements and written == []


def test_reading_a_differing_schema_refuses_without_repair(tmp_path):
    TranscriptRoutes(tmp_path).record_input_display(INPUT_ID, DisplayText("shown"))
    path = TranscriptRoutes(tmp_path).path
    with sqlite3.connect(path) as connection:
        connection.execute("DROP TABLE transcript_route")
    before = path.read_bytes()
    with pytest.raises(ValueError, match="differs from its declaration"):
        TranscriptRoutes(tmp_path).for_session("session")
    assert path.read_bytes() == before


# --- test_triage_reask.py ---

def refusal() -> str:
    return RejectedTriageOutcome(InvalidTriageDecision("bad"), "nonsense").reason()


@pytest.mark.parametrize("reply,decision", [
    ('{"decision": "FULL"}', FullSelectedTriage()),
    ("FULL", FullSelectedTriage()),            # what curate-laptop1b's model kept answering
    ("  IGNORE\n", IgnoreSelectedTriage()),
])
def test_a_reply_that_is_one_declared_name_is_that_decision(reply: str, decision: SelectedTriage):
    assert SelectedTriage.parse(reply) == decision


@pytest.mark.parametrize("reply", ["full", "FULL, I think", '"FULL"', "IGNORE FULL", "", "MAYBE"])
def test_a_reply_that_says_anything_else_is_still_refused(reply: str):
    with pytest.raises(InvalidTriageDecision):
        SelectedTriage.parse(reply)


async def test_an_unreadable_decision_leaves_the_claim_deferred(tmp_path: Path):
    async with prepared_native_triage(tmp_path) as claim:
        context = await recorded_input_context(claim)
        await acknowledge_context(claim, context)
        captured = tuple(claim.stage.assignments)
        with Coordination(claim.store_path) as store:
            claim.stage.burn_turn(store, claim.selected.identity, claim.input_id,
                                  claim.token_digest, context)
            # The claims are not failed: the reader still owes a decision.
            failed = "FailedAssignment"
            for original in captured:
                current = store.assignments.get(original.assignment_id)
                assert type(current.lifecycle).__name__ != failed, (
                    f"an unreadable decision failed the claim: {current.lifecycle}"
                )
            retained = NativeRuntimeInput.require(store.session._connection, input_id=claim.input_id)
            assert retained.require_context_proof() == context


async def test_one_claim_takes_an_original_ask_and_one_replacement(tmp_path: Path):
    async with prepared_native_triage(tmp_path) as claim:
        context = await recorded_input_context(claim)
        await acknowledge_context(claim, context)
        with Coordination(claim.store_path) as store:
            # The unreadable answer is closed first; that is what returns the claim to
            # triage-pending and makes one replacement legal.
            claim.stage.burn_turn(store, claim.selected.identity, claim.input_id,
                                  claim.token_digest, context)
            stage = claim.stage.refreshed(store)
            replacement = stage.reserve(store, claim.selected.identity, claim.token_digest,
                                        claim.prompt.text, attempt=1)
            assert replacement != claim.input_id
            assert len(NativeRuntimeInput.select(store.session._connection)) == 2
            with pytest.raises(Exception):
                stage.refreshed(store).reserve(store, claim.selected.identity,
                                               claim.token_digest, claim.prompt.text, attempt=1)


async def test_the_replacement_alone_proves_the_source(tmp_path: Path):

    async with prepared_native_triage(tmp_path) as claim:
        context = await recorded_input_context(claim)
        await acknowledge_context(claim, context)
        with Coordination(claim.store_path) as store:
            claim.stage.burn_turn(store, claim.selected.identity, claim.input_id,
                                  claim.token_digest, context)
            db = store.session._connection
            # Between the burn and the replacement's reservation the claim is triage-pending
            # again; an inbox read in that window must not take the burned input as proof.
            assert TriageNativeExecution().retried_in(db, claim.input_id)
            replacement = claim.stage.refreshed(store).reserve(
                store, claim.selected.identity, claim.token_digest, claim.prompt.text, attempt=1)
            # Historical evidence keeps one triage input per source: the burned original is
            # superseded, as a FULL attempt behind a later one is.
            assert TriageNativeExecution().retried_in(db, claim.input_id)
            assert not TriageNativeExecution().retried_in(db, replacement)


# --- test_turn_declaration.py ---

@pytest.mark.parametrize('turn', [
    NoTurn(),
    ActiveTurn(TurnId('9b473845f684444f80a26586ae298d2b'),
               ProcessIdentity(123, 1), started_at=1.0),
])
def test_turn_family_round_trip_keeps_its_original_wire_form(turn):
    encoded = FieldCodec.encode(turn, TurnDeclaration)
    assert FieldCodec.decode(TurnDeclaration, encoded) == turn
    assert TurnDeclaration.from_wire(encoded) == turn


def test_idle_turn_answers_without_an_active_record():
    idle = NoTurn()
    assert FieldCodec.encode(idle) is None
    idle.require_idle()
    assert idle.reported_turn == NoReportedTurn()
    assert not idle.matches(TurnId('9b473845f684444f80a26586ae298d2b'))
    assert not idle.started_by(10000)
    identity = TurnIdentity(RecordedThreadIncarnation("owner", 1.0), 1)
    turn_id = TurnId.mint()
    missing = NoObservedTurn()
    fence = TurnFence(identity, turn_id, 1)
    assert idle.observed_turn(NoTurnRecord(), identity, 1) == missing
    assert idle.observed_turn(FinishedTurn(turn_id), identity, 1) == fence
    assert missing == NoObservedTurn() and not missing.can_attest(1)
    assert missing != fence and fence != missing
    assert idle.without_claim() is idle
    assert not tuple(idle.phase_effects(ToolRunningPhase()))
    idle.validate_owner(NoProcess(), 0)
    idle.require_current(1, 1)
    with pytest.raises(RelationViolationError):
        idle.require_active()
    with pytest.raises(RelationViolationError):
        idle.require_turn(TurnId('9b473845f684444f80a26586ae298d2b'))


# --- test_turn_failure_privacy.py ---

@pytest.mark.parametrize('kind', [InputIdUnavailable, ModelRequestFailed, ProviderRetryExhausted])
@pytest.mark.parametrize('sensitive', [False, True])
def test_recorded_failure_has_one_safe_text_and_keeps_its_behavior(kind, sensitive):
    original = kind('private provider response body')
    output = TurnOutput(sensitive=sensitive)
    output.record_failure(original)
    stored = output.declared_failure
    expected = output.redact(original.text)
    assert stored is not original and type(stored) is kind
    assert original.text == 'private provider response body'
    assert stored.text == output.failure_text == expected
    assert output.terminal_text(False, 'private stderr', 1) == expected
    assert stored.declared_name == original.declared_name
    assert stored.declared_position() == original.declared_position()
    if sensitive:
        assert original.text not in repr(output)


def test_redacted_copy_keeps_failure_precedence_and_inherited_copy_operation():
    output = TurnOutput(sensitive=True)
    output.record_failure(InputIdUnavailable('private startup failure'))
    selected = output.declared_failure
    output.record_failure(ModelRequestFailed('another private failure'))
    assert output.declared_failure is selected
    output.startup_error('private native stderr')
    assert output.declared_failure is selected
    changed = selected.with_startup_diagnostics('ordinary startup evidence')
    assert type(changed) is InputIdUnavailable
    assert changed.text == selected.text + '\nBackend startup reported:\nordinary startup evidence'


def test_later_failure_of_the_same_kind_keeps_the_first_text():
    output = TurnOutput()
    output.record_failure(ModelRequestFailed('first provider failure'))
    first = output.declared_failure
    output.record_failure(ModelRequestFailed('later provider failure'))
    assert output.declared_failure is first
    assert output.failure_text == 'first provider failure'


# --- test_turn_registry_annotations.py ---

@pytest.mark.parametrize("callback", (
    StoredTurnRecord.registry.fget,
    TurnCompletion.idle_sources,
    NoFinishedTurn.idle_sources,
    FinishedTurnFence.idle_sources,
))
def test_turn_registry_callback_annotations(callback):
    assert get_type_hints(callback)


# --- test_wake_lifetime.py ---

async def test_wake_lock_wait_shutdown_keeps_input_unsent_and_controller_private(tmp_path):
    comms = wire(tmp_path)
    comms.registry.declare(
        NativeThread('owner', frozenset(), Checkout(tmp_path), process_identity=ProcessIdentity.capture(os.getpid()))
    )
    agent = CommsAgent(comms, auto_wake=True)
    agent.sessions.publish(AcpSessionId("owner"), comms.registry.require("owner"))
    inputs = agent.inputs
    controller = object()
    token = inputs.runtime.controller.set(controller)
    lock = inputs.state("owner").turn_lock
    await lock.acquire()
    queued = ScheduledTurn("Never dispatch this cancelled wake")
    inputs.state("owner").pending_turns = [queued]
    try:

        async def observe_controller():
            assert inputs.runtime.controller.get() is UNBOUND_CONTROLLER

        await inputs.runtime.background(observe_controller())
        assert inputs.runtime.controller.get() is controller
        check = WakeScheduleCheck(session_id="owner", inputs=inputs)
        check.schedule()
        task = inputs.state("owner").wake_task
        check.schedule()
        assert inputs.state("owner").wake_task is task
        await asyncio.sleep(0)
        assert not task.done()
        assert inputs.state("owner").pending_turns == [queued]
        await asyncio.wait_for(inputs.close(), 1)
        assert task.cancelled()
        assert inputs.state("owner").pending_turns == [queued]
        assert not stored_inputs(inputs.dispositions.root).rows
        assert not any(state.turn_task.busy for state in inputs.drained.values())
        check.schedule()
        assert not any(state.wake_task for state in inputs.drained.values())
        assert inputs.runtime.controller.get() is controller
    finally:
        lock.release()
        inputs.runtime.controller.reset(token)
        await agent.shutdown()


