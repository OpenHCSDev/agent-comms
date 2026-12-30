"""Consolidated execution behavioral regression suite (20 modules, 55 tests)."""

import asyncio
import pytest
from agent_comms.coordination.errors import RecoveryBlocked, StaleFence
from agent_comms.coordination.tables.attempts import NoPreviousAttempt
from agent_comms.errors import TodoError
from agent_comms.execution import agent_events as events
from agent_comms.execution.agent_backend import InputStartListener, NoInputStartListener
from agent_comms.execution.finish_signal import EventFinishSignal, FinishSignal, NoFinishSignal
from agent_comms.execution.input_drain import DrainedSession
from agent_comms.execution.native_child import NoInputForwarder
from agent_comms.execution.native_session_reopen import NoSessionRetention
from agent_comms.execution.native_startup import (
    MeasuredSessionLoad,
    SessionLoad,
    UnmeasuredSessionLoad,
)
from agent_comms.execution.pi_commands import GetState
from agent_comms.execution.pi_wire import AnonymousRequest, RequestId
from agent_comms.execution.turn_goal_permission import (
    OwnerGoalPermission,
    TurnGoalPermission,
)
from agent_comms.execution.turn_inbox import (
    SendNow,
    TurnInbox,
)
from agent_comms.execution.turn_input_source import SelectedOriginalInput
from agent_comms.execution.turn_item import PiRequestKey
from agent_comms.execution.turn_stats import (
    RequestedStats,
    StatsRequest,
)
from python_introspect.nominal.field_codec import FieldCodec
from agent_comms.nominal.field_codec import AcpSessionId, InputId
from agent_comms.planning.goal_authority import NoGoalAuthority
from agent_comms.planning.orders import NoTodoHolder
from agent_comms.projects.change_report import FileLine, NoSourceReference
from asked_person_fixture import sample_live_cursor_scope, sample_live_queue_scope
from agent_comms.execution.acp_extension import (
    AvailableQueueProjection,
    ClearQueueRequest,
    CommsRequest,
    CompactionChangedUpdate,
    CompactionCommittedUpdate,
    CompactRequest,
    ContextAnnotatedUpdate,
    CoordinationChangedUpdate,
    CursorAdvancedUpdate,
    CursorEnvelope,
    GoalChangedUpdate,
    IdentifiedInputStarted,
    InputDeliveryChangedUpdate,
    LiveQueueScope,
    McpClientAcknowledgementUpdate,
    NativeOutputCommittedUpdate,
    NativeRoundCommittedUpdate,
    PromptCancelledUpdate,
    QueueChangedUpdate,
    QueueItem,
    QueuePromptRequest,
    SelectedWriteAcceptedUpdate,
    SelectedWriteRequest,
    SendNowRequest,
    SteerPromptRequest,
    TextNoticeUpdate,
    TranscriptChangedUpdate,
    TranscriptDraftUpdate,
    TranscriptSnapshotUpdate,
    TurnChangedUpdate,
    UnavailableCursorObservation,
    UnidentifiedInputStarted,
    decode_request,
    decode_updates,
    encode_request,
)
from agent_comms.execution.acp_failure import (
    ACPFailure,
    BackendDeliveryFailure,
    InputFailedUpdate,
    RequestFailedUpdate,
)
from agent_comms.execution.agent_events import CompactionStart
from agent_comms.execution.pi_native_backend import PiNativeBackend
from agent_comms.execution.process_platform import ProcessIdentity
from agent_comms.execution.context_reading import UnmeasuredContext
from agent_comms.execution.native_output import AssistantOutput, NativeRecordLocation
from agent_comms.execution.session_cut import PresentSessionCut
from agent_comms.execution.native_session_reopen import PiSessionId
from agent_comms.execution.pi_wire import McpLiveAcknowledgement
from agent_comms.execution.session_updates import (
    AgentCommsUpdate,
    encode_updates,
)
from agent_comms.execution.text_route_update import TextRouteUpdate
from agent_comms.execution.transcript_sources import NativeTranscriptCursor
from agent_comms.execution.turn_context import (
    ContextManifest,
    NextContextTurn,
)
from agent_comms.execution.turn_item import NativeItemId
from agent_comms.execution.turn_lease import (
    ActiveTurn,
    FinishedTurn,
    TurnState,
)
from agent_comms.messaging.sent_message import AssignedSourceIdentity
from agent_comms.nominal.field_codec import (
    AcpSessionId,
    AssignmentId,
    ClaimId,
    InputId,
    MessageId,
    RootId,
    TurnId,
)
from agent_comms.planning.goal_presentation import IdleGoalExecution
from agent_comms.planning.goals import NoGoal
from agent_comms.projects.checkouts import Checkout
from agent_comms.registry.cli_identity import UnreportedCliIdentity
from agent_comms.registry.thread_connection import CliConnection, NativeConnection
from agent_comms.registry.thread_model import CliInboxThreadModel, DeclaredModel, HarnessThreadModel
from agent_comms.registry.thread_identity import (
    ClaimedIdentity,
    RecordedThreadIncarnation,
)
from agent_comms.registry.threads import NativeThread
from agent_comms.storage.file_observation import FileRevision, MissingFile
from agent_comms.transcript.transcript_drafts import NoDraft
from agent_comms.transcript.transcript_wire import NativeCommittedPrefix
from agent_comms.transport.attachment_scope import LiveCursorScope
from conftest import installed_comms
import os
import time
from agent_comms.comms import wire
from agent_comms.execution.turn_phase import (
    CompactionPhase,
    IdlePhase,
    ModelWaitPhase,
    ProviderRetryPhase,
    ToolRunningPhase,
)
from agent_comms.nominal.field_codec import ToolCallId, TurnId
from agent_comms.registry.activity import (
    Activity,
    ActivityState,
)
from dataclasses import replace
from agent_comms.cli_bridges.runtime_updates import ThreadOutput
from agent_comms.execution.pi_events import ToolExecutionStart
from agent_comms.execution.provider_records import (
    CodelessProviderDiagnosticError,
    ReportedText,
)
from agent_comms.execution.transcript_sources import ExternalTranscript
from agent_comms.execution.turn_phase import (
    FailedPhase,
    IdlePhase,
    ModelWaitPhase,
    ToolRunningPhase,
)
from agent_comms.messaging.display_order import LastActivityThreadSort
from python_introspect.nominal.field_codec import FieldCodec
from agent_comms.nominal.field_codec import ToolCallId, TurnId
from agent_comms.registry.activity import (
    Activity,
    ActivityState,
    ObservedActivity,
    ReadyDrainReadiness,
)
from agent_comms.registry.threads import ExternalThread, NativeThread
from agent_comms.ui_model.observation import ObserveSidebar, SidebarObserved
from agent_comms.ui_model.sidebar import SidebarModel
import subprocess
from pathlib import Path
from agent_comms.execution.child_process import SystemdUserManager
from agent_comms.execution.systemd_unit import AgentsSlice
import stat
import sys
from agent_comms.execution.child_process import Platform
from contextlib import AsyncExitStack
from agent_comms.execution.acp import CommsAgent
from agent_comms.coordination.errors import StaleFence
from agent_comms.execution.native_input_owner import RegistryOwner
from agent_comms.execution.owned_turn import OwnedTurn
from agent_comms.execution.runtime_observations import AgentInfo, NativeSessionPathObservation
from agent_comms.execution.session_file import RegistrySessionLocation
from agent_comms.execution.turn_input_source import NoTurnAcceptance
from agent_comms.execution.turn_lease import NoTurnLease
from agent_comms.execution.turn_phase import PreparingPhase
from agent_comms.nominal.field_codec import AcpSessionId, TurnId
from agent_comms.planning.goal_actions import SetGoalAction
from agent_comms.registry.thread_model import DeclaredModel
from agent_comms.registry.threads import ChosenModel, NativeThread, NextTurnConfiguration
from acp.schema import AuthCapabilities, ClientCapabilities
from agent_comms.execution.native_arguments import GivenBinary
from agent_comms.execution.native_arguments import GivenArguments
from agent_comms.transport.tool_caller import ThreadCaller
from agent_comms.execution.async_retirement import ChildRetirementCancelled, ChildRetirementError
from agent_comms.execution.native_child import RetiringNative
from native_backend_fixture import native_backend_fixture
from agent_comms.execution.queued_input import InitialInput
from agent_comms.execution.turn_failure import (
    BackendFailed,
    FailedTurnResolution,
)
from agent_comms.nominal.field_codec import InputId
from agent_comms.planning.goal_generation import (
    BlockedGeneration,
    ReadyGeneration,
)
from delivery_owner_fixture import reply_turn_finished
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from threading import Event
from typing import ClassVar
from agent_comms.cli_bridges.history import History, OfflineHistory
from agent_comms.cli_verbs.restore_owner import RestoreOwnerCliCommand
from agent_comms.errors import RelationViolationError
from agent_comms.execution.imported_conversation import KeptPiSession
from agent_comms.execution.imported_messages import ImportLimits
from agent_comms.installer.harness_install import Harness, PiHarness
from agent_comms.registry.thread_status import StoppedThreadStatus
from agent_comms.registry.thread_text import AnySession
import inspect
import threading
from contextlib import asynccontextmanager
from agent_comms.execution.async_retirement import ChildRetirementFailed
from agent_comms.execution.child_process import ReadWork
import sqlite3
from contextlib import closing
from agent_comms.comms import Comms, wire
from agent_comms.coordination.database import CoordinationStore
from agent_comms.coordination.session import NativeCapture
from agent_comms.execution.native_input_proof import NativeContextJournal, NativeInputProof
from agent_comms.execution.turn_item import FreshNativeId
from agent_comms.installer.backup import bus_files
from agent_comms.messaging.envelope_claim_transitions import ExistingFileClaim, NativeClaim
from agent_comms.nominal.field_codec import (
    ClaimId,
    GoalId,
    InputId,
    TurnId,
)
from agent_comms.planning.orders import TodoStore
from agent_comms.projects.repository_name import RepositoryName
from agent_comms.storage.locked_store import (
    DeclaredFile,
    DurableFile,
    LiveFilesRequest,
    RootFile,
    RuntimeFile,
    SQLiteFile,
)
from agent_comms.storage.recorded_time import RecordedEventTime
from agent_comms.storage.typed_table import ReconciledFile
from bus_record_fixture import prepare_native_comms
from test_todos import order
from agent_comms.coordination.errors import IdentityConflict, PublicationActivationBlocked
from agent_comms.execution.cursor_owner import UnstartedCursor
from agent_comms.execution.proven_source_coverage import SourceCoverage
from agent_comms.messaging.channel_targets import CommandTarget
from agent_comms.messaging.channels import AnyChannel
from conftest import accept_initial
from test_private_human_ingress import _root
from agent_comms.execution.channel_input_batch import InputBatch
from agent_comms.execution.input_disposition import InputDispositions
from agent_comms.execution.input_key import AcpInputKey
from agent_comms.messaging.messages import InfoKind, Message
from stored_inputs import stored_inputs
from agent_comms.coordination.cohort import DrainRecipient, pending_sealed_assignments
from agent_comms.coordination.coordinator import Coordination
from agent_comms.execution.queued_input import DeliveredInput
from agent_comms.nominal.field_codec import TurnId
from python_introspect.nominal.lifecycle_capability import Active
from agent_comms.waking.wake_policy import MessageAudience
from conftest import publish_initial
from test_acp_private_nk_delivery import _session
from test_coordinated_runtime import tmp_path as private_root_fixture
from agent_comms.execution.native_arguments import (
    ConfiguredBinary,
    GivenArguments,
    InheritedArguments,
    NativeArguments,
)
from agent_comms.execution.pi_vocabulary import OffThinkingLevel
from agent_comms.registry.thread_model import (
    DeclaredModel,
    ThreadModel,
)
from agent_comms.execution.watch_passes import ConnectorWatch, Watch
from agent_comms.execution.worker.__main__ import team_heartbeat_host
from agent_comms.team.team_heartbeat import TeamHeartbeat
from agent_comms.execution.pi_durable_backend import DurableDatabase, Inspect, PiDurableBackend
from agent_comms.execution.session_file import NoSessionFile, RegistrySessionLocation
from agent_comms.execution.turn_bound import LastTurns
from agent_comms.execution.turn_runner import TurnRunner
from agent_comms.execution.unstarted_runtime import UnstartedRuntime
from python_introspect.nominal.field_codec import FieldCodec
from agent_comms.registry.threads import NativeThread, Thread


# --- test_absence_owners.py ---

def test_drain_lifecycle_keeps_inbox_and_original_in_one_owner():
    state = DrainedSession(identifier=AcpSessionId("drain"))
    assert not state.turn_open() and not state.turn.started_turns()
    with pytest.raises(KeyError):
        state.turn.require_inbox()
    state.to_turn(SendNow((InputId.mint(),)))
    inbox = state.open_inbox()
    assert state.open_inbox() is inbox and inbox.empty()
    assert state.turn_open() and not state.turn.started_turns()
    with pytest.raises(KeyError):
        state.require_first_source()
    original = SelectedOriginalInput.answering(
        "original input", TurnGoalPermission(OwnerGoalPermission(NoGoalAuthority())))
    state.capture_first_source(original)
    assert state.turn.started_turns() and state.require_first_source() is original
    item = SendNow((InputId.mint(),))
    state.to_turn(item)
    assert inbox.get_nowait() is item
    # A duplicate/stale cleanup cannot retire the next turn's inbox or source.
    assert not state.retire_turn(TurnInbox()).open_turns()
    assert state.turn.require_inbox() is inbox and state.require_first_source() is original
    retired = state.retire_turn(inbox)
    assert retired.require_source() is original
    assert not state.turn_open() and not state.turn.started_turns()
    assert state.open_inbox() is not inbox


def test_absent_holder_and_attempt_preserve_refusals_without_runtime_probes():

    holder = NoTodoHolder()
    assert holder.current_assignments() == ()
    holder.require_trace("first owner", NoSourceReference())
    with pytest.raises(TodoError):
        holder.previous_assignment()
    attempt = NoPreviousAttempt()
    attempt.require_newer_owner(1)
    with pytest.raises(StaleFence):
        attempt.require_attempt()
    with pytest.raises(RecoveryBlocked):
        attempt.require_retry(None)


async def test_native_absence_does_not_admit_a_wait_or_a_forwarding_job():
    assert isinstance(FinishSignal.from_event(None), NoFinishSignal)
    assert NoFinishSignal().waiters() == ()
    event = asyncio.Event()
    finish = EventFinishSignal(event)
    assert RequestedStats().finish_waiters(finish) == ()
    (waiter,) = StatsRequest().finish_waiters(finish)
    event.set()
    assert await waiter
    listener = NoInputStartListener()
    assert listener.original("native", "input") and listener.started_events == ()
    assert listener.following("public", "native", "input")
    seen = []
    class RecordingStarts(InputStartListener):
        started_events = (events.OriginalInputStarted(),)

        def original(self, native_id: str, text: str) -> bool:
            seen.append((None, native_id, text))
            return False

        def following(self, public_id: InputId, native_id: str, text: str) -> bool:
            seen.append((public_id, native_id, text))
            return False

    public_id = InputId.mint()
    reporting = RecordingStarts()
    assert not reporting.original("native", "input")
    assert not reporting.following(public_id, "following-native", "next")
    assert seen == [(None, "native", "input"), (public_id, "following-native", "next")]
    assert len(reporting.started_events) == 1
    calls = []
    async def forward():
        calls.append("start")
        await asyncio.Event().wait()
    absent = NoInputForwarder()
    assert absent.tasks == ()
    assert not await absent.finish_if_done(None, ())
    await absent.finish()
    running = absent.start(forward)
    assert running.start(forward) is running
    await asyncio.sleep(0)
    assert calls == ["start"]
    await running.finish()
    assert all(task.done() for task in running.tasks)


async def test_unobserved_private_state_and_unmeasured_session_have_no_authority(tmp_path):
    state = DrainedSession(identifier=AcpSessionId("unobserved"))
    assert not state.inbox.quiet
    await state.turn.finish_original(None)
    state.open_inbox()
    await state.turn.finish_original(None)
    assert not NoSessionRetention().retain(None, None)
    missing = SessionLoad.capture(str(tmp_path / "missing.jsonl"))
    assert isinstance(missing, UnmeasuredSessionLoad)
    assert missing.diagnostic == {}
    saved = tmp_path / "saved.jsonl"
    saved.write_bytes(b"saved session")
    measured = SessionLoad.capture(str(saved))
    assert isinstance(measured, MeasuredSessionLoad)
    assert measured.diagnostic == {"session_bytes": len(b"saved session")}


def test_source_reference_owns_missing_trace_without_changing_file_line_wire():
    missing = NoSourceReference()
    with pytest.raises(ValueError):
        missing.require("read the failing path")
    assert missing.located() == ()
    location = FileLine("source.py", 17)
    assert location.require("not missing") is location
    assert location.located() == (location,)
    assert FieldCodec.encode(location) == "source.py:17"


def test_optional_rpc_id_is_refused_when_an_input_requires_correlation():
    command = GetState(id=AnonymousRequest())
    assert "id" not in command.to_rpc()
    with pytest.raises(ValueError):
        command.require_id()
    assert GetState(id=RequestId(PiRequestKey("correlated"))).require_id() == "correlated"


# --- test_acp_extension.py ---

def test_declared_family_roundtrip_and_strict_boundary(tmp_path):
    comms = installed_comms(tmp_path)
    comms.registry.declare(NativeThread('pilot', frozenset(), Checkout(tmp_path)))
    read = comms.transcripts.capture_page_read("pilot")
    owner = ClaimedIdentity(RecordedThreadIncarnation("pilot", 1.0), 1)
    queue_scope = sample_live_queue_scope("pilot", owner)
    sample_path = tmp_path / "session.jsonl"
    sample_path.write_text("{}\n")
    committed = NativeCommittedPrefix(
        NativeRecordLocation(PiSessionId("session"), str(tmp_path / "session.jsonl"),
                             NativeItemId("entry"), 1, 3),
        PresentSessionCut(FileRevision.from_stat(sample_path.stat()), 3),
        AssignedSourceIdentity(read.identity.root, read.identity.thread.incarnation),
    )
    samples = (
        ContextAnnotatedUpdate(
            ContextManifest(thread=owner.incarnation, turn=NextContextTurn(), segments=(), counter="source-codec-control"),
            (),
        ),
        RequestFailedUpdate(ACPFailure.from_detail(-32603, "The usage limit has been reached")),
        PromptCancelledUpdate(None),
        TextNoticeUpdate(),
        SelectedWriteAcceptedUpdate(ClaimId("c" * 32), 1, AssignmentId("d" * 32)),
        CursorAdvancedUpdate(
            CursorEnvelope(
                sample_live_cursor_scope("pilot", owner),
                1,
                UnavailableCursorObservation(),
            )
        ),
        QueueChangedUpdate(
            queue_scope, 1, AvailableQueueProjection((QueueItem(InputId.mint(), "text"),)),
        ),
        IdentifiedInputStarted("text", queue_scope, 2, InputId("b" * 32), InputId("a" * 32)),
        UnidentifiedInputStarted("text", queue_scope, 2, InputId("b" * 32)),
        CoordinationChangedUpdate(
            owner.incarnation,
            "/home/ts/wt/pilot",
            ProcessIdentity(123, 1),
            Checkout(tmp_path),
            "openai-codex/gpt-6.1-sol",
            None,
            "Pilot",
            UnmeasuredContext(),
            DeclaredModel("openai-codex/gpt-6.1-sol"),
            NativeConnection(DeclaredModel("openai-codex/gpt-6.1-sol"), ProcessIdentity(123, 1),
                             "Running", PiNativeBackend,
                             owner=comms.registry.snapshot().owner_identity('pilot')),
        ),
        CoordinationChangedUpdate(
            owner.incarnation,
            "/home/ts/wt/pilot",
            ProcessIdentity(123, 1),
            Checkout(tmp_path),
            "cli-inbox",
            None,
            "Pilot",
            UnmeasuredContext(),
            CliInboxThreadModel(),
            CliConnection(HarnessThreadModel("claude_code:claude-opus-4-6"), ProcessIdentity(321, 1),
                          "Connected", UnreportedCliIdentity(), "8f1c", str(tmp_path),
                          owner=comms.registry.snapshot().owner_identity('pilot')),
        ),
        GoalChangedUpdate(NoGoal(), IdleGoalExecution()),
        CompactionChangedUpdate(CompactionStart()),
        CompactionCommittedUpdate("summary"),
        TranscriptSnapshotUpdate(read.read(), read.identity),
        TranscriptDraftUpdate(read.identity, NoDraft()),
        InputDeliveryChangedUpdate(),
        NativeOutputCommittedUpdate(committed, AssistantOutput()),
        NativeRoundCommittedUpdate(committed),
        McpClientAcknowledgementUpdate(
            TurnId.mint(), McpLiveAcknowledgement(
                1, "pi-mcp-client", InputId("a" * 32), "running", "turn", ()
            )
        ),
        TurnChangedUpdate(
            TurnState(
                ActiveTurn(
                    TurnId('9b473845f684444f80a26586ae298d2b'),
                    ProcessIdentity(123, 1),
                    started_at=1.0,
                )
            )
        ),
        TurnChangedUpdate(TurnState(finished=FinishedTurn(TurnId('9b473845f684444f80a26586ae298d2b')))),
        TextRouteUpdate(),
        TranscriptChangedUpdate(NativeTranscriptCursor("session.jsonl", 42, file=MissingFile())),
        InputFailedUpdate("prompt", BackendDeliveryFailure("provider refused")),
    )
    assert {type(item) for item in samples} == set(AgentCommsUpdate.members_with(AgentCommsUpdate))
    for sample in samples:
        try:
            assert decode_updates(encode_updates(sample)) == (sample,)
        except (TypeError, ValueError) as error:
            error.add_note(f"ACP sample {type(sample).__name__}: {encode_updates(sample)!r}")
            raise
    assert decode_updates(encode_updates(*samples)) == samples
    for invalid in (
        {"agentComms": {"turnStarted": True}},
        {"agentComms": {"updates": [{"kind": "unregistered"}]}},
        {"agentComms": {"updates": [], "extra": True}},
    ):
        with pytest.raises((TypeError, ValueError)):
            decode_updates(invalid)


def test_request_family_strict_boundary():

    samples = (
        QueuePromptRequest("queue", True),
        SteerPromptRequest("steer", False),
        CompactRequest("focus"),
        ClearQueueRequest(),
        SendNowRequest(),
        SelectedWriteRequest(
            source_seq=1, source_message_id=MessageId.mint("message"),
            resource="/file", contents="bytes",
        ),
    )
    assert {type(value) for value in samples} == set(CommsRequest.members_with(CommsRequest))
    for value in samples:
        assert decode_request(encode_request(value)) == value
    for value in (
        {"agentComms": {"clearQueue": True}},
        {"agentComms": {"request": {"kind": "compact", "unknown": True}}},
    ):
        with pytest.raises(ValueError):
            decode_request(value)


# --- test_active_turn.py ---

def test_running_native_activity_is_derived_from_current_turn_phase(tmp_path):
    comms = wire(tmp_path)
    comms.registry.declare(
        NativeThread('worker', frozenset(), Checkout(tmp_path), process_identity=ProcessIdentity.capture(os.getpid()))
    )
    first = comms.agents.begin_turn(
        "worker", TurnId('a7937b64b8caa58f03721bb6bacf5c78'), "Long-running work"
    ).turn_lease
    before = comms.registry.snapshot()
    comms.registry.declare(NativeThread('worker', frozenset(), Checkout(tmp_path)))
    after = comms.registry.snapshot()
    assert after.owner_generations == before.owner_generations
    assert after.claim_generation('worker') == before.claim_generation('worker')
    assert after.threads["worker"].turn_lease == first
    assert comms.registry.require("worker").require_process().pid == os.getpid()
    comms.agents.activity.emit(
        Activity("worker", ActivityState.WORKING, "Still working", time.time() - 1000)
    )
    view = comms.views.thread_views()[0]
    assert view.thread.executing and view.presentation.status.is_working()
    current = comms.agents.activity_of("worker", snapshot=comms.registry.snapshot())
    assert current.state is ActivityState.STARTING
    assert current.detail == "Long-running work"
    def activity():
        return comms.agents.activity_of("worker", snapshot=comms.registry.snapshot())

    comms.agents.observe_native_phase(first, ModelWaitPhase())
    assert activity().state is ActivityState.THINKING
    comms.agents.transition_turn(first, ToolRunningPhase(tools=((ToolCallId("call"), "bash"),)))
    assert "bash" in activity().presentation("Worker").summary
    for excursion in (CompactionPhase(), ProviderRetryPhase()):
        comms.agents.observe_native_phase(first, ModelWaitPhase())
        assert activity().state is ActivityState.THINKING
        comms.agents.observe_native_phase(first, excursion)
        assert activity().detail == excursion.label
    comms.agents.observe_native_phase(first, ModelWaitPhase())
    assert activity().state is ActivityState.THINKING

    comms.agents.finish_turn(first)
    assert activity().presentation("Worker").summary == IdlePhase.label
    assert not comms.views.thread_views()[0].presentation.status.is_working()
    comms.agents.begin_turn("worker", TurnId('16367aacb67a4a017c8da8ab95682ccb'))
    comms.agents.finish_turn(first)
    assert (
        comms.registry.require("worker").turn_record.read().require_active().id
        == '16367aacb67a4a017c8da8ab95682ccb'
    )


# --- test_activity_text.py ---

@pytest.mark.parametrize("length", [0, Activity.detail_limit - 1, Activity.detail_limit,
                                    Activity.detail_limit + 1, Activity.detail_limit * 50])
def test_new_activity_bounds_text_without_changing_short_text(length):
    detail = "é" * length
    activity = Activity.create("worker", ActivityState.WORKING, detail)
    assert len(activity.detail) <= Activity.detail_limit
    if length <= Activity.detail_limit:
        assert activity.detail == detail
    else:
        assert activity.detail.endswith("…")
        assert activity.detail.removesuffix("…") in detail
    assert FieldCodec.decode(Activity, FieldCodec.encode(activity)) == activity


@pytest.mark.parametrize("activity", [
    Activity("worker", ActivityState.THINKING, timestamp=123.0),
    ObservedActivity("worker", ActivityState.THINKING, timestamp=123.0,
                     readiness=ReadyDrainReadiness()),
])
def test_projection_preserves_source_identity_and_strict_record_validation(activity):
    detail = "tool_" + "x" * Activity.detail_limit
    projected = activity.with_status(ActivityState.WORKING, detail)
    assert type(projected) is type(activity)
    assert projected.thread == activity.thread
    assert projected.timestamp == activity.timestamp
    assert projected.detail.endswith("…")
    assert activity.detail == ""
    if isinstance(activity, ObservedActivity):
        assert projected.readiness is activity.readiness
    raw = FieldCodec.encode(activity)
    raw["detail"] = detail
    with pytest.raises(ValueError):
        FieldCodec.decode(type(activity), raw)
    with pytest.raises(ValueError):
        Activity.from_wire(FieldCodec.encode(Activity("worker", ActivityState.WORKING)) | {"detail": detail})


def test_native_status_reads_long_preparation_first_and_parallel_tools(comms):
    thread = comms.registry.declare(NativeThread('worker', frozenset(), Checkout(comms.root), process_identity=ProcessIdentity.capture(os.getpid())))
    detail = "preparing_" + "p" * Activity.detail_limit
    lease = comms.agents.begin_turn(
        thread.name, TurnId('a9f5f927d05a07e19a018da42f972ef5'), detail
    ).turn_lease
    try:
        assert comms.registry.require(thread.name).turn_state.active.phase.detail == detail
        assert comms.agents.activity_of(thread.name, snapshot=comms.registry.snapshot()).detail.endswith("…")
        phase = ModelWaitPhase()
        for index in range(2):
            title = f"tool_{index}_" + "x" * Activity.detail_limit
            phase = ToolExecutionStart(tool_call_id=ReportedText(str(index)), tool_name=ReportedText(title)).on(phase)
            comms.agents.observe_native_phase(lease, phase)
            activity = comms.agents.activity_of(thread.name, snapshot=comms.registry.snapshot())
            assert activity.state is ActivityState.WORKING
            assert activity.detail.startswith(f"tool_{index}_")
            assert len(activity.detail) == Activity.detail_limit
            assert phase.summary == title
    finally:
        comms.agents.finish_turn(lease)


def test_a_provider_failure_shows_its_phase_and_leaves_the_turn_to_its_owner(comms):
    thread = comms.registry.declare(NativeThread('provider-failure', frozenset(), Checkout(comms.root), process_identity=ProcessIdentity.capture(os.getpid())))
    lease = comms.agents.begin_turn(
        thread.name, TurnId('dcd2bcad2e6989f2c586e96751d5379d')
    ).turn_lease
    try:
        failed = FailedPhase(error=CodelessProviderDiagnosticError("WebSocket error"))
        comms.agents.observe_native_phase(lease, failed)
        owner = comms.registry.require(thread.name)
        assert owner.turn_state.active.phase == failed
        # The owner still holds its turn, so it can report the provider's error.
        assert owner.require_turn_lease() == lease
        assert comms.agents.observe_native_phase(lease, ModelWaitPhase()) == ()
    finally:
        comms.agents.finish_turn(lease)


def test_native_and_cli_activity_publish_member_order_and_ignore_unchanged_phases(comms):
    native = comms.registry.declare(NativeThread('native-clock', frozenset({'clock'}), Checkout(comms.root), process_identity=ProcessIdentity.capture(os.getpid())))
    cli = comms.registry.declare(ExternalThread('cli-clock', frozenset({'clock'}), Checkout(comms.root)))
    comms.channels.set_channel_sort("#clock", LastActivityThreadSort)
    output = ThreadOutput(ExternalTranscript(comms.root, cli.incarnation), comms.agents)
    request = ObserveSidebar(Checkout(comms.root), True, False)

    def observed():
        snapshot = comms.views.viewer_snapshot(Checkout(comms.root))
        return SidebarObserved(comms.views.revision(), request, snapshot, SidebarModel.derive(snapshot))

    def members(result):
        return result.derived[0]["#clock"].members

    output.enter(ToolRunningPhase("unchanged"))
    lease = comms.agents.begin_turn(
        native.name, TurnId('aa9a56b081b3220f2cdf16fe278c351d')
    ).turn_lease
    try:
        started = observed()
        assert members(started) == (native.name, cli.name)
        assert comms.agents.activity_of(native.name, snapshot=comms.registry.snapshot()).timestamp >= comms.registry.require(native.name).turn_state.active.started_at
        output.enter(ToolRunningPhase("unchanged"))
        external = observed()
        assert members(external) == (cli.name, native.name)
        assert not external.same_observation(started)
        phase = ModelWaitPhase().tool_started(ToolCallId("clock-tool"), "Clock progress")
        comms.agents.observe_native_phase(lease, phase)
        progressed = observed()
        assert members(progressed) == (native.name, cli.name)
        assert not progressed.same_observation(external)
        clock = comms.agents.activity_of(native.name, snapshot=comms.registry.snapshot()).timestamp
        assert comms.agents.observe_native_phase(lease, phase) == ()
        assert comms.agents.activity_of(native.name, snapshot=comms.registry.snapshot()).timestamp == clock
        assert observed().same_observation(progressed)
    finally:
        comms.agents.finish_turn(lease)
    finished = comms.agents.activity_of(native.name, snapshot=comms.registry.snapshot()).timestamp
    assert comms.agents.observe_native_phase(lease, ModelWaitPhase()) == ()
    assert comms.agents.activity_of(native.name, snapshot=comms.registry.snapshot()).timestamp == finished


def test_cli_keeps_whitespace_formatting_but_uses_activity_bound(comms):
    thread = comms.registry.declare(ExternalThread('cli-worker', frozenset(), Checkout(comms.root), process_identity=ProcessIdentity.capture(os.getpid())))
    output = ThreadOutput(ExternalTranscript(comms.root, thread.incarnation), comms.agents)
    output.enter(ToolRunningPhase("  tool:\n\t" + "x" * Activity.detail_limit))
    activity = comms.agents.activity_of(thread.name, snapshot=comms.registry.snapshot())
    assert activity.detail.startswith("tool: x")
    assert activity.detail.endswith("…")
    assert len(activity.detail) == Activity.detail_limit
    assert "\n" not in activity.detail and "\t" not in activity.detail
    output.enter(ToolRunningPhase("  short:\n\ttext  "))
    assert comms.agents.activity_of(thread.name, snapshot=comms.registry.snapshot()).detail == "short: text"
    shown = comms.views.thread_presentations((thread.name,)).require(thread.name)
    assert shown.status.is_working()
    attention = replace(shown, status=shown.status.with_attention())
    assert ExternalThread.presentation(thread, comms.registry.snapshot().status(thread.name), attention, attention.binding) == attention
    output.enter(IdlePhase())
    assert not comms.views.thread_presentations((thread.name,)).require(thread.name).status.is_working()


# --- test_agent_slice.py ---

@pytest.mark.parametrize(("cores", "quota"), [(12, 1000), (8, 600)])
def test_agent_slice_cpu_reservation(monkeypatch: pytest.MonkeyPatch, cores: int, quota: int) -> None:
    monkeypatch.setattr(os, "cpu_count", lambda: cores)
    definition = AgentsSlice.unit_text()
    assert definition == (
        f"[Slice]\n"
        f"CPUQuota={quota}%\n"
        f"CPUWeight=50\n"
        f"MemoryAccounting=yes\n"
        f"MemoryHigh={AgentsSlice.memory_high}\n"
        f"MemoryMax={AgentsSlice.memory_max}\n"
        f"MemorySwapMax={AgentsSlice.memory_swap_max}\n"
    )


def test_agent_slice_unknown_cpu_count(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(os, "cpu_count", lambda: None)
    with pytest.raises(NotImplementedError, match="cannot determine number of cpus"):
        AgentsSlice.unit_text()


def test_agent_slice_launch_and_unchanged_install(tmp_path: Path, monkeypatch) -> None:
    reloads = []
    manager = SystemdUserManager(tmp_path / "runtime")

    def run(command, *, check, env):
        assert command == ("systemctl", "--user", "daemon-reload") and check
        assert env["XDG_RUNTIME_DIR"] == str(manager.runtime_directory)
        reloads.append(AgentsSlice.unit_file(tmp_path).read_text(encoding="utf-8"))
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(subprocess, "run", run)
    definition = AgentsSlice.unit_text()
    assert "CPUQuota=" in definition
    command = manager.command(("/usr/bin/true",))
    assert f"--slice={AgentsSlice.unit}" in command
    assert command[:len(AgentsSlice.run_prefix())] == AgentsSlice.run_prefix()
    assert "--scope" in command
    assert "--property=OOMPolicy=continue" in command
    assert command[-2:] == ("--", "/usr/bin/true")

    manager.prepare_units(home=tmp_path)
    installed = AgentsSlice.unit_file(tmp_path)
    assert installed.read_text(encoding="utf-8") == definition
    assert reloads == [definition]
    first_write = installed.stat().st_mtime_ns

    manager.prepare_units(home=tmp_path)
    assert installed.stat().st_mtime_ns == first_write
    assert reloads == [definition]

    installed.write_text("[Slice]\n", encoding="utf-8")
    manager.prepare_units(home=tmp_path)
    assert installed.read_text(encoding="utf-8") == definition
    assert reloads == [definition, definition]


def test_bounded_scope_command_and_stop(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    manager = SystemdUserManager(tmp_path / "runtime")
    command = manager.bounded_command(
        "agent-comms-run-demo.scope", ("/usr/bin/true",), seconds=12.3,
    )
    assert command[:len(AgentsSlice.run_prefix())] == AgentsSlice.run_prefix()
    assert "--scope" in command
    assert "--unit=agent-comms-run-demo.scope" in command
    assert "--property=OOMPolicy=kill" in command
    assert "--property=RuntimeMaxSec=13" in command
    assert f"--property=MemoryMax={AgentsSlice.background_run_memory_max}" in command
    assert command[-2:] == ("--", "/usr/bin/true")

    stopped: list[tuple[tuple[str, ...], bool]] = []

    def fake_run(argv, *, check, stdout, stderr, env):
        assert env["XDG_RUNTIME_DIR"] == str(manager.runtime_directory)
        stopped.append((tuple(argv), check))
        return subprocess.CompletedProcess(argv, 0)

    monkeypatch.setattr(subprocess, "run", fake_run)
    manager.stop_scope("agent-comms-run-demo.scope")
    assert stopped == [
        (("systemctl", "--user", "stop", "--no-block", "agent-comms-run-demo.scope"), False),
    ]


# --- test_android_platform.py ---

def test_android_selects_its_file_and_process_operations(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "platform", "android")
    platform = Platform.current()
    process = platform.identity(os.getpid())
    assert process.pid == os.getpid()
    assert platform.arguments(process)
    path = tmp_path / "private"
    path.write_text("retained")
    with path.open("rb") as stream:
        platform.make_private_descriptor(stream.fileno(), 0o600)
    platform.sync_file(path)
    platform.sync_directory(tmp_path)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert path.read_text() == "retained"


# --- test_atomic_turn_source_owner.py ---

@pytest.mark.asyncio
@pytest.mark.parametrize("goal_changed", [False, True])
async def test_begin_callback_and_native_attachment_share_original_owner(tmp_path, goal_changed):
    comms = installed_comms(tmp_path)
    comms.registry.declare(NativeThread('owner', frozenset(), Checkout(tmp_path), process_identity=ProcessIdentity.capture(os.getpid())))
    agent = CommsAgent(comms, auto_wake=False)
    if goal_changed:
        # A turn that starts with no goal keeps working when one is first assigned
        # (a902cd73); only a replacement of the goal it started under is stale.
        comms.goals.update_goal("owner", SetGoalAction(text="The goal this turn starts under"))
    await agent.sessions.bind_owned(comms.registry.require("owner"), AcpSessionId("owner-session"))
    turn = OwnedTurn(
        agent.turns, "owner-session", "owner", "new original input", acceptance=NoTurnAcceptance(),
    )
    async with AsyncExitStack() as resources:
        async with AsyncExitStack() as permits:
            assert comms.registry.require("owner").turn_lease == NoTurnLease()
            assert await turn.acquire(resources, permits)
            initial = turn.registry_owner
            assert isinstance(initial, RegistryOwner)
            assert initial.turn_lease == comms.registry.require("owner").turn_lease
            assert turn.progress.turn is turn
            comms.agents.transition_turn(turn.turn_lease, PreparingPhase("changed detail"))
            if goal_changed:
                comms.goals.update_goal("owner", SetGoalAction(text="A distinct goal during this turn"))
                # An informational source observation grants no new input.
                # The original input/selected claim_scope still refuses this goal.
                with pytest.raises(StaleFence):
                    initial.require_snapshot(comms.registry.snapshot(), "Original input changed")
            current = comms.registry.require("owner")
            status = comms.registry.status("owner")
            native_file = tmp_path / "observed-native.jsonl"
            native_file.write_text('{"type":"session","version":3,"id":"observed-native"}\n')
            saved = str(native_file)
            await turn.progress.before_native_metadata(AgentInfo(session_file=NativeSessionPathObservation.from_native(saved)))
            assert turn.registry_owner is not initial
            assert turn.thread.session_file == RegistrySessionLocation.from_path(saved, comms.root)
            assert turn.progress.thread is turn.thread
            assert turn.progress.turn_lease == initial.turn_lease
            assert comms.registry.require("owner").turn_lease == initial.turn_lease
            assert turn.thread.goal == current.goal
            assert turn.thread.turn_state == current.turn_state
            assert comms.registry.status("owner") == status
    assert comms.registry.require("owner").turn_lease == NoTurnLease()


@pytest.mark.parametrize("replacement", ["same-turn-id", "new-claim_scope"])
def test_source_attachment_refuses_replaced_original_owner(tmp_path, replacement):
    comms = wire(tmp_path)
    comms.registry.declare(NativeThread('owner', frozenset(), Checkout(tmp_path), process_identity=ProcessIdentity.capture(os.getpid())))
    original = comms.agents.begin_turn("owner", TurnId('058be655fae2a4c37a21d2c091ba7661'))
    assert comms.agents.finish_turn(original.turn_lease)
    if replacement == "new-claim_scope":
        comms.registry.register(comms.registry.require("owner"), new_owner=True)
    current = comms.agents.begin_turn("owner", TurnId('058be655fae2a4c37a21d2c091ba7661'))
    before = comms.registry.store.path.read_bytes()
    with pytest.raises(StaleFence):
        comms.registry.attach_native_session(original, str(tmp_path / "wrong.jsonl"))
    assert comms.registry.store.path.read_bytes() == before
    assert comms.agents.finish_turn(current.turn_lease)


def test_native_source_publication_retains_original_claim_across_rename(tmp_path):
    comms = wire(tmp_path)
    comms.registry.declare(NativeThread(
        'owner', frozenset(), Checkout(tmp_path),
        process_identity=ProcessIdentity.capture(os.getpid())))
    original = comms.agents.begin_turn('owner', TurnId('9848d76b0bc0fadfe6c6463059c2c99b'))
    comms.registry.rename('owner', 'renamed')
    snapshot = comms.registry.snapshot()
    assert original.require_source_snapshot(snapshot).name == 'renamed'
    assert RegistryOwner.capture(snapshot, 'owner', 'Original claim lost').claimed_generation == original.claimed_generation
    selected = comms.registry.attach_native_session(original, str(tmp_path / 'saved.jsonl'))
    assert selected.thread.name == 'renamed'
    assert comms.agents.finish_turn(original.turn_lease)
    comms.registry.register(comms.registry.require('renamed'), new_owner=True)
    with pytest.raises(StaleFence):
        original.require_snapshot(comms.registry.snapshot(), 'Replaced owner refused')


def test_native_source_publication_retains_captured_configuration(tmp_path):
    comms = wire(tmp_path)
    comms.registry.declare(NativeThread('owner', frozenset(), Checkout(tmp_path), process_identity=ProcessIdentity.capture(os.getpid()), model=DeclaredModel('test/old')))
    original = comms.agents.begin_turn("owner", TurnId('353fe4ec44fe236b973ecec2489ac459'))
    comms.threads.set_thread_configuration(
            comms.registry.require('owner'), NextTurnConfiguration(model=ChosenModel('test/next')))
    original.require_snapshot(comms.registry.snapshot(), "The claimed turn keeps its configuration")
    selected = comms.registry.attach_native_session(original, str(tmp_path / "saved.jsonl"))
    assert selected.thread.model == DeclaredModel("test/old")
    assert selected.thread.thinking_level == original.thread.thinking_level
    assert selected.turn_lease == original.turn_lease
    assert comms.registry.require("owner").model == DeclaredModel("test/next")
    assert comms.agents.finish_turn(original.turn_lease)


# --- test_auth.py ---

async def test_terminal_auth_is_only_advertised_when_supported(tmp_path):
    agent = CommsAgent(wire(tmp_path), agent_bin=GivenBinary("pi"), auto_wake=False)
    assert not (await agent.initialize(1, ClientCapabilities())).auth_methods
    methods = (await agent.initialize(
        1, ClientCapabilities(auth=AuthCapabilities(terminal=True))
    )).auth_methods
    method, = methods
    assert method.id == "pi-login"
    assert method.model_dump(by_alias=True)["type"] == "terminal"
    assert method.args == ["--login"]


# --- test_auto_title.py ---

async def test_new_pi_thread_requests_one_concise_title(
    private_comms, monkeypatch, native_runtime_package
):
    monkeypatch.setenv("AGENT_COMMS_AGENT_MODELS", "test/model")
    agent = CommsAgent(private_comms, agent_args=GivenArguments(("--model", "test/model",)), auto_wake=False)
    await agent.new_session("/tmp/project")
    assert agent._comms.registry.require("project").auto_title_pending
    monkeypatch.setenv("AGENT_COMMS_THREAD", "project")
    with pytest.raises(ValueError):
        agent._comms.threads.rename_self("hey-boss-can-you-help-me-with-this-entire-first-message", caller=ThreadCaller("project"))
    agent._comms.threads.rename_self("project-path-sync", caller=ThreadCaller("project"))
    thread = agent._comms.registry.require("project")
    assert thread.name == "project-path-sync" and not thread.auto_title_pending
    await agent.shutdown()


# --- test_backend_native_child.py ---

async def test_resource_release_failure_retains_exact_native_child(tmp_path, native_runtime_package):

    failure = RuntimeError("native resource release failed")
    with pytest.raises(RuntimeError) as fixture_failure:
        async with native_backend_fixture(tmp_path, package=native_runtime_package) as owner:
            assert (await owner.run("Before resource cleanup acknowledgement failure"))[-1].ok
            child = owner.persistent.child_state.child
            resource = child.resources.enter_context((tmp_path / "child-resource").open("w"))
            def fail_release():
                raise failure
            child.resources.callback(fail_release)
            with pytest.raises(RuntimeError) as stopped:
                await owner.persistent.close_idle()
            assert stopped.value is failure
            retirement = child._close_job
            assert retirement.done() and retirement.result().release_failure is failure
            assert child.proc.retired and resource.closed
            await child.proc.stderr_tail()
            assert not child.retired
            assert isinstance(owner.persistent.child_state, RetiringNative)
            assert owner.persistent.child_state.child is child
            with pytest.raises(RuntimeError) as repeated:
                await owner.persistent.close_idle()
            assert repeated.value is failure and child._close_job is retirement
    assert fixture_failure.value is failure


@pytest.mark.parametrize(("failure", "already_done", "gateway"), [
    (TimeoutError, False, False),
    (TimeoutError, True, True),
    (ChildRetirementCancelled, False, True),
    (ChildRetirementCancelled, True, False),
])
async def test_failed_owned_shutdown_preserves_original_outcome_without_retry(
    tmp_path, failure, already_done, gateway, native_runtime_package
):

    original_error = failure("owned shutdown failed")
    with pytest.raises(failure) as fixture_failure:
        async with native_backend_fixture(tmp_path, package=native_runtime_package) as owner:
            assert (await owner.run("Before owned shutdown failure"))[-1].ok
            child = owner.persistent.child_state.child
            calls = []
            def failed_resources():
                calls.append("release")
                raise original_error
            if gateway:
                child.transport.callback(failed_resources)
            else:
                child.resources.callback(failed_resources)
            with pytest.raises(failure) as caught:
                if already_done:
                    retiring = owner.persistent.child_state.retire()
                    observer = asyncio.create_task(child.shutdown())
                    await asyncio.gather(observer, return_exceptions=True)
                    await owner.persistent._finish_retirement(retiring)
                else:
                    await owner.persistent.close_idle()
            assert caught.value is original_error
            if failure is ChildRetirementCancelled:
                assert isinstance(caught.value, ChildRetirementError)
                assert not isinstance(caught.value, Exception)
            operation = child._close_job
            assert operation.done() and operation.result().release_failure is original_error
            assert not child.retired and child.proc.retired
            await child.proc.stderr_tail()
            assert isinstance(owner.persistent.child_state, RetiringNative)
            with pytest.raises(failure) as repeated:
                await owner.persistent.close_idle()
            assert repeated.value is original_error
            with pytest.raises(failure) as direct:
                await child.shutdown()
            assert direct.value is original_error
            with pytest.raises(failure) as handler:
                async with child.failures():
                    raise ValueError("independent diagnostic failure")
            assert handler.value is original_error
            assert child._close_job is operation and calls == ["release"]
            assert owner.provider.posts == len(owner.saved_inputs()) == 1
    assert fixture_failure.value is original_error


# --- test_blocked_goal_clears.py ---

def block_current_goal(comms, worker):
    goal = comms.goals.update_goal(worker, SetGoalAction(text="Keep working"))
    store = comms.goals.open_goal_store()
    ready = store.require_generation(goal.id)
    store.reserve(goal.id, ready.number).fail(store, FailedTurnResolution(BackendFailed))
    assert store.require_generation(goal.id).lifecycle == BlockedGeneration()
    return store, goal


@pytest.mark.asyncio
async def test_verified_turn_clears_a_backend_failed_goal(tmp_path, native_runtime_package):
    async with native_backend_fixture(tmp_path, package=native_runtime_package) as saved:
        await saved.author_history()
        async with saved.open_owner(native_options=(), auto_wake=False) as (agent, session_id):
            comms = agent._comms
            worker = agent.sessions.require(session_id)
            store, goal = block_current_goal(comms, worker)

            async with asyncio.timeout(40):
                await InitialInput.run(agent.inputs, session_id, worker, "Next message",
                                       display_text="Next message", input_id=InputId.mint())

            assert store.require_generation(goal.id).lifecycle == ReadyGeneration()


@pytest.mark.asyncio
async def test_verified_bus_turn_clears_a_backend_failed_goal(tmp_path, native_runtime_package):
    async with native_backend_fixture(tmp_path, package=native_runtime_package) as native:
        await native.author_history()
        async with native.open_owner(auto_wake=True) as (agent, session):
            comms = agent._comms
            store, goal = block_current_goal(comms, agent.sessions.require(session))
            comms.threads.claim_thread('sender', tags=frozenset(), worktree=Checkout(native.project))
            native.provider.text = 'Verified bus answer.'
            comms.messaging.send('sender', session, 'Next bus message')

            async with asyncio.timeout(60):
                await agent.inputs.drain_inbox(session)
                await reply_turn_finished(agent, session)

            assert native.provider.posts == 1
            assert store.require_generation(goal.id).lifecycle == ReadyGeneration()


# --- test_bulk_lifetimes.py ---

@dataclass(frozen=True, slots=True, kw_only=True)
class PausedPiSession(KeptPiSession):
    entered: Event
    proceed: Event

    def session_bytes(self, project: Path) -> bytes:
        self.entered.set()
        if not self.proceed.wait(5):
            raise TimeoutError("The controlled source copy was not released")
        return super(PausedPiSession, self).session_bytes(project)


@dataclass
class PreparedHistory(History, declared_name=None):
    snapshot: PausedPiSession
    harness: ClassVar[type[Harness]] = PiHarness

    def history(self):
        return OfflineHistory.stored(PiHarness, self.snapshot.source, AnySession()).history()

    def imported(self, limits: ImportLimits) -> PausedPiSession:
        return self.snapshot


@pytest.fixture
def paused_import(tmp_path):
    source = tmp_path / "source.jsonl"
    source.write_bytes(b'{"type":"session","version":3,"id":"original","cwd":"/original"}\n')
    snapshot = PausedPiSession(
        harness=PiHarness, source_id="original", project=str(tmp_path),
        messages_seen=0, source=source, entered=Event(), proceed=Event(),
    )
    yield PreparedHistory(snapshot)
    snapshot.proceed.set()


@pytest.mark.parametrize("collision", [False, True])
def test_import_source_copy_allows_other_writers_and_rechecks_name_before_publish(
    tmp_path, paused_import, collision,
):
    comms = installed_comms(tmp_path / "wire")
    source = paused_import.snapshot.source.read_bytes()
    with ThreadPoolExecutor(max_workers=2) as workers:
        imported = workers.submit(comms.threads.import_thread, paused_import, name="copied")
        try:
            assert paused_import.snapshot.entered.wait(5)
            name = "copied" if collision else "unrelated"
            competitor = workers.submit(comms.registry.declare, NativeThread(
                name, frozenset(), Checkout(tmp_path)))
            declared = competitor.result(timeout=2)
        finally:
            paused_import.snapshot.proceed.set()
        if collision:
            with pytest.raises(RelationViolationError):
                imported.result(timeout=5)
            assert comms.registry.require("copied") == declared
            assert not tuple((comms.root / "imported_sessions").iterdir())
        else:
            result = imported.result(timeout=5)
            assert Path(result.session_file).read_bytes() == source
            assert comms.registry.require("unrelated") == declared
    assert paused_import.snapshot.source.read_bytes() == source


def test_rehome_refuses_a_changed_original_before_publishing_the_staged_copy(
    tmp_path, paused_import,
):
    comms = installed_comms(tmp_path / "wire")
    original = comms.registry.declare(ExternalThread(
        "external", frozenset(), Checkout(tmp_path)))
    changed_project = tmp_path / "changed"
    changed_project.mkdir()
    with ThreadPoolExecutor(max_workers=2) as workers:
        rehomed = workers.submit(comms.threads.rehome_thread, paused_import, name=original.name)
        try:
            assert paused_import.snapshot.entered.wait(5)
            moved = workers.submit(comms.threads.set_project, original.incarnation, str(changed_project))
            moved.result(timeout=2)
        finally:
            paused_import.snapshot.proceed.set()
        with pytest.raises(RelationViolationError):
            rehomed.result(timeout=5)
    current = comms.registry.require(original.name)
    assert type(current) is ExternalThread
    assert current.project_path == changed_project
    assert not tuple((comms.root / "imported_sessions").iterdir())


def test_deleting_remains_fenced_while_cleanup_allows_unrelated_registry_writers(tmp_path):
    comms = installed_comms(tmp_path / "wire")
    session = tmp_path / "victim.jsonl"
    session.write_bytes(b"saved original")
    original = comms.registry.declare(NativeThread(
        "victim", frozenset(), Checkout(tmp_path),
        session_file=RegistrySessionLocation.from_path(str(session), comms.root)),
        StoppedThreadStatus())
    comms.ledger.merge({"victim": "remove this owned value"}, author=original.name)
    with ThreadPoolExecutor(max_workers=2) as workers:
        with comms.ledger.guarded_write():
            deleted = workers.submit(comms.threads.delete, original.name)
            deadline = time.monotonic() + 2
            while comms.registry.snapshot().status(original.name).declared_name != "deleting":
                assert time.monotonic() < deadline
                time.sleep(.01)
            other = workers.submit(comms.registry.declare, NativeThread(
                "unrelated", frozenset(), Checkout(tmp_path)))
            other.result(timeout=2)
            selected = comms.registry.require(original.name)
            assert not RestoreOwnerCliCommand.available_for_thread(
                selected, comms.registry.status(original.name))
            for operation in (comms.registry.unregister, comms.registry.archive,
                              comms.registry.remove, comms.owners.stop):
                with pytest.raises(RelationViolationError):
                    operation(original.name)
            with pytest.raises(RelationViolationError):
                comms.registry.register(original)
            with pytest.raises(RelationViolationError):
                comms.threads.delete(original.name)
            assert session.read_bytes() == b"saved original"
        result = deleted.result(timeout=5)
    assert result.deleted == original.name
    assert original.name not in comms.registry
    assert comms.registry.require("unrelated").project_path == tmp_path
    assert not session.exists()


# --- test_bus_async_retirement.py ---

class HeldFactory:
    """The original synchronous call stays inside its real worker until released."""

    def __init__(self, produce):
        self.produce = produce
        self.entered = threading.Event()
        self.release = threading.Event()
        self.calls = 0

    def __call__(self):
        self.calls += 1
        self.entered.set()
        assert self.release.wait(5), "test did not release its original factory"
        return self.produce()

    @asynccontextmanager
    async def running(self, bus):
        pending = asyncio.create_task(bus.when_open(self))
        try:
            assert await asyncio.to_thread(self.entered.wait, 5)
            yield pending
        finally:
            self.release.set()
            pending.cancel()
            await asyncio.gather(pending, return_exceptions=True)


class NativeAwaitable:
    """An Awaitable that is neither a native coroutine nor a Future."""

    def __init__(self):
        self.started = False

    def __await__(self):
        async def answer():
            self.started = True
            return 41
        return answer().__await__()


@pytest.mark.parametrize("kind", ("value", "coroutine", "future", "awaitable"))
async def test_original_bus_call_preserves_sync_and_async_answers(comms, kind):
    async def answer():
        return 41
    future = asyncio.get_running_loop().create_future()
    future.set_result(41)
    values = {"value": 41, "coroutine": answer, "future": future, "awaitable": NativeAwaitable()}
    value = values[kind]
    result = await comms.bus.when_open(answer if kind == "coroutine" else lambda: value)
    assert result == 41


@pytest.mark.parametrize("repeat", (False, True))
@pytest.mark.parametrize("kind", ("coroutine", "future"))
async def test_cancelled_factory_retires_its_returned_work_once(comms, kind, repeat):
    effects = []
    async def followup():
        effects.append("executed")
    value = followup() if kind == "coroutine" else asyncio.get_running_loop().create_future()
    factory = HeldFactory(lambda: value)
    try:
        async with factory.running(comms.bus) as pending:
            pending.cancel()
            await asyncio.sleep(0)
            if repeat:
                pending.cancel()
                await asyncio.sleep(0)
            assert not pending.done(), "the accepted factory must finish before cancellation escapes"
            factory.release.set()
            with pytest.raises(asyncio.CancelledError):
                await pending
        assert factory.calls == 1
        assert effects == []
        if kind == "coroutine":
            assert inspect.getcoroutinestate(value) == inspect.CORO_CLOSED
        else:
            assert value.cancelled()
    finally:
        if kind == "coroutine":
            value.close()
        else:
            value.cancel()


async def test_returned_running_task_finishes_its_cleanup_despite_repeated_cancellation(comms):
    started, retiring, release, finished = (asyncio.Event() for _ in range(4))
    async def work():
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            retiring.set()
            await release.wait()
            finished.set()
    original = asyncio.create_task(work())
    await started.wait()
    factory = HeldFactory(lambda: original)
    try:
        async with factory.running(comms.bus) as pending:
            pending.cancel()
            await asyncio.sleep(0)
            factory.release.set()
            await asyncio.wait_for(retiring.wait(), 2)
            pending.cancel()
            await asyncio.sleep(0)
            assert not pending.done()
            release.set()
            with pytest.raises(asyncio.CancelledError):
                await pending
        assert finished.is_set() and original.cancelled() and factory.calls == 1
    finally:
        release.set()
        original.cancel()
        await asyncio.gather(original, return_exceptions=True)


async def test_original_factory_failure_remains_the_cause_of_cancellation(comms):
    original = RuntimeError("original factory failed")
    def fail():
        raise original
    factory = HeldFactory(fail)
    async with factory.running(comms.bus) as pending:
        pending.cancel()
        await asyncio.sleep(0)
        factory.release.set()
        with pytest.raises(asyncio.CancelledError) as stopped:
            await pending
    assert stopped.value.__cause__ is original
    assert factory.calls == 1


async def test_failed_returned_retirement_is_not_hidden_by_cancellation(comms):
    original = ChildRetirementFailed("native cleanup acknowledgement failed")
    value = asyncio.get_running_loop().create_future()
    value.set_exception(original)
    factory = HeldFactory(lambda: value)
    async with factory.running(comms.bus) as pending:
        pending.cancel()
        await asyncio.sleep(0)
        factory.release.set()
        with pytest.raises(ChildRetirementFailed) as failed:
            await pending
    assert failed.value is original and factory.calls == 1


async def test_cancellation_after_async_start_uses_the_original_task(comms):
    started, finished = asyncio.Event(), asyncio.Event()
    calls = []
    async def work():
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            finished.set()
    def original():
        calls.append("factory")
        return work()
    pending = asyncio.create_task(comms.bus.when_open(original))
    try:
        await asyncio.wait_for(started.wait(), 2)
        pending.cancel()
        with pytest.raises(asyncio.CancelledError):
            await pending
        assert finished.is_set() and calls == ["factory"]
    finally:
        pending.cancel()
        await asyncio.gather(pending, return_exceptions=True)


async def test_declared_read_still_drops_a_blocked_thread():
    entered, release = threading.Event(), threading.Event()
    def read():
        entered.set()
        assert release.wait(5)
    pending = asyncio.create_task(ReadWork.run_async(read))
    try:
        assert await asyncio.to_thread(entered.wait, 2)
        pending.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(pending, .25)
        assert not release.is_set()
    finally:
        release.set()
        await asyncio.gather(pending, return_exceptions=True)


# --- test_bus_files.py ---

@pytest.fixture
def comms(tmp_path: Path) -> Comms:
    root = tmp_path / "bus"
    return prepare_native_comms(wire(root))


def test_published_change_signal_is_not_a_bus_resource(tmp_path: Path) -> None:
    path = CoordinationStore.path_in(tmp_path)
    with CoordinationStore(path):
        pass
    CoordinationStore.publish_change(path)

    resources = bus_files(LiveFilesRequest(tmp_path))
    paths = {resource.path for resource in resources}
    assert path.relative_to(tmp_path) in paths
    assert all(marker.relative_to(tmp_path) not in paths
               for marker in CoordinationStore.source_paths(tmp_path))


def test_every_bus_file_is_a_declared_root_file(tmp_path: Path, source_repository, comms: Comms) -> None:
    declared_files_goal_id = GoalId.mint()
    for name in ("owner", "peer"):
        comms.registry.declare(NativeThread(name, frozenset(), Checkout(tmp_path)))
    sent = comms.messaging.send("peer", "owner", "Declare the bus files").message
    resource = tmp_path / "owned.py"
    resource.write_text("owned\n")
    with NativeCapture(comms.bus) as boundary:
        owner = boundary.registry.require("owner")
        claim = comms.bus.publisher._publish_acquisition_unlocked(
            boundary.registry,
            owner,
            ExistingFileClaim(resource).normalized(tmp_path),
            NativeClaim(
                owner_claimed_generation=boundary.registry.claim_generation(owner.name),
                operation_id=ClaimId("a" * 32),
                turn_id=TurnId('76716892c3b5bb4cc8b0f07da1976c7e'),
                input_id=InputId.mint(),
            ),
            activity=boundary.activity,
        )
    assert claim.seq > sent.seq
    todo = TodoStore(comms.root).create(
        "P1", RepositoryName.from_wire("OpenHCSDev/agent-comms"),
        "Keep declared bus files", creator=owner, assigner=owner.incarnation, owner=owner,
        generation=declared_files_goal_id,
        request=comms.goals.todos.add_request(owner.incarnation, "Keep declared bus files").id,
        review_at=RecordedEventTime(1000.0), order=order(source_repository),
    )
    assert todo.id == "P1"
    declared = RootFile.paths_in(comms.root)
    # Directory traversal observes the outcome; it is not the production inventory.
    actual = {path for path in comms.root.rglob("*") if path.is_file()}
    assert actual <= declared, sorted(str(path.relative_to(comms.root)) for path in actual - declared)
    durable = DurableFile.paths_in(comms.root)
    runtime = RuntimeFile.paths_in(comms.root)
    assert declared == durable | runtime
    assert not durable & runtime


def journal_one_context(db: sqlite3.Connection) -> None:
    """Create the native context journal and commit one context row through its owner."""
    for statement in NativeContextJournal.schema_objects().values():
        db.execute(statement)
    db.commit()
    NativeContextJournal(
        input_id=InputId.mint(), session_id=PiSessionId("session"), session_entry_id=FreshNativeId("entry"),
        request_generation=1, llm_context_digest="c" * 64,
        committed_at_ms=1_791_964_800_001, schema=2, type="context_committed",
    ).insert(db)


@pytest.mark.parametrize("journal_mode", ("DELETE", "WAL"))
def test_parameterized_sqlite_resources_follow_their_file_owner(tmp_path: Path, journal_mode: str) -> None:
    proof = NativeInputProof.path_in(tmp_path, lookup="a" * 32, name="session.jsonl")
    proof.parent.mkdir(parents=True, mode=0o700)
    with sqlite3.connect(proof) as db:
        db.execute(f"PRAGMA journal_mode={journal_mode}")
        journal_one_context(db)
        actual = {path for path in tmp_path.rglob("*") if path.is_file()}
        assert len(actual) > 1  # The real SQLite writer has an open journal/WAL.
        assert actual <= NativeInputProof.files_in(tmp_path)
        assert DeclaredFile(NativeInputProof, proof.relative_to(tmp_path)) in bus_files(LiveFilesRequest(tmp_path))


def test_installer_reconciles_a_native_proof_journal_onto_its_declaration(tmp_path: Path) -> None:
    proof = NativeInputProof.path_in(tmp_path, lookup="a" * 32, name="session")
    proof.parent.mkdir(parents=True, mode=0o700)
    with sqlite3.connect(proof) as db:
        journal_one_context(db)
        # A journal written before the trigger names moved: triggers hold no rows.
        for name in ("insert", "update", "delete"):
            db.execute(f"DROP TRIGGER native_context_journal_{name}_before_abort")
        db.execute("CREATE TRIGGER native_context_journal_update BEFORE UPDATE ON "
                   "native_context_journal BEGIN SELECT RAISE(ABORT,'append only'); END")
    assert ReconciledFile.existing_in(tmp_path) == {proof: NativeInputProof}
    assert NativeInputProof.bus_root(proof) == tmp_path
    with closing(NativeInputProof.writer(proof, isolation_level=None)) as db:
        with SQLiteFile.write_transaction(db):
            NativeContextJournal.carry_schema(db)
        assert not NativeContextJournal.schema_differs(db)
        assert db.execute("SELECT count(*) FROM native_context_journal").fetchone() == (1,)


# --- test_certified_bootstrap.py ---

def test_fresh_root_claims_source_gaps_and_empty_cursor(tmp_path, *, source_reads):
    comms, store, root_id, lookups = _root(tmp_path)
    with store:
        assert comms.bus.bus.revision() == 0
        empty = SourceCoverage(
            comms.bus, store, wire_root_id=root_id, recipient_lookup=lookups["bob"]
        ).since(UnstartedCursor(), source_reads=source_reads)
        assert empty.covered_seq == 0 and empty.injected_source_seqs == ()
        sent = comms.messaging.send_user_message(CommandTarget.named('bob'), "fresh selected input", worktree=Checkout(tmp_path))
        reader = SourceCoverage(
            comms.bus, store, wire_root_id=root_id, recipient_lookup=lookups["bob"]
        )
        before = reader.since(UnstartedCursor(), source_reads=source_reads)
        assert before.blocked_seq == sent.seq and before.injected_source_seqs == ()
        accept_initial(comms.bus, root_id, sent.seq, store)
        selected = reader.since(UnstartedCursor(), source_reads=source_reads)
        assert selected.blocked_seq == sent.seq  # Selection cannot manufacture native proof.
        assert selected.covered_seq == 0 and selected.injected_source_seqs == ()
        assert wire(comms.root).bus.bus.revision() == sent.seq


def test_truncated_coverage_cannot_hide_an_unproven_source(tmp_path, *, source_reads):
    comms, store, root_id, lookups = _root(tmp_path)
    with store:
        first = comms.messaging.send_user_message(CommandTarget.named('bob'), "first original", worktree=Checkout(tmp_path))
        second = comms.messaging.send_user_message(CommandTarget.named('bob'), "second original", worktree=Checkout(tmp_path))
        reader = SourceCoverage(
            comms.bus, store, wire_root_id=root_id, recipient_lookup=lookups["bob"]
        )
        with pytest.raises(IdentityConflict):
            reader.read(limit=1, source_reads=source_reads)
        page = reader.read(limit=1, partial=True, source_reads=source_reads)
        assert page.more_sources and page.blocked_seq == first.seq
        assert page.covered_seq == 0 and page.injected_source_seqs == ()
        assert [message.seq for message in comms.views.history_page(AnyChannel.target()).messages] == [first.seq, second.seq]
        with pytest.raises(ValueError):
            reader.read(limit=True, source_reads=source_reads)


async def test_unconfigured_acp_attach_refuses_before_creating_owner(tmp_path):
    comms = wire(tmp_path / "wire")
    agent = CommsAgent(comms, auto_wake=False)
    with pytest.raises(PublicationActivationBlocked):
        await agent.new_session(cwd=str(tmp_path))
    assert not comms.registry.snapshot().threads


async def test_configured_acp_new_and_retained_attach_use_same_checked_root(
    tmp_path, native_runtime_package
):
    comms = prepare_native_comms(wire(tmp_path / "wire"))
    agent = CommsAgent(comms, auto_wake=False)
    try:
        fresh = await agent.new_session(cwd=str(tmp_path))
        assert fresh.session_id in comms.registry
        await agent.load_session(cwd=str(tmp_path), session_id=fresh.session_id)
        assert agent.sessions.require(fresh.session_id) == fresh.session_id
        assert comms.bus.bus.revision() == 0
    finally:
        await agent.shutdown()


# --- test_channel_input_batch.py ---

def test_channel_batch_exact_identity_and_no_false_multi_input_proof(tmp_path, *, thread_registration):
    owner = NativeThread('owner', frozenset(), Checkout(tmp_path))
    ledger = InputDispositions(tmp_path)
    origins = tuple(
        Message("peer", "#comms", f"text {seq}", InfoKind, seq=seq) for seq in (1, 2)
    )
    keys = tuple(message.bus_key(owner) for message in origins)
    for key, message in zip(keys, origins, strict=True):
        ledger.record(
            key,
            seq=message.seq,
            owner=owner.name,
            claim_scope=1,
            target=message.target,
            text=message.body,
        )
    prompt = "text 1\n\ntext 2"
    document = stored_inputs(ledger.root)
    assert InputBatch.capture(origins, keys, prompt, owner, document).allows_multiple
    for messages, input_keys, text in (
        (origins[:1], keys[:1], "text 1"),
        ((origins[0], origins[0]), keys, prompt),
        ((replace(origins[0], seq=0), origins[1]), keys, prompt),
        ((replace(origins[0], target="owner"), origins[1]), keys, prompt),
        (origins, tuple(reversed(keys)), prompt),
        (origins, keys, "corrected prompt"),
    ):
        assert not InputBatch.capture(messages, input_keys, text, owner, document).allows_multiple

    with pytest.raises(ValueError):
        InputBatch.capture(origins, (keys[0], AcpInputKey(InputId.mint())), prompt, owner, document)
    authorized = InputBatch.capture(origins, keys, prompt, owner, document)
    assert authorized.originals == document.originals(keys)
    assert authorized.keys == keys and authorized.prompt == prompt


# --- test_channel_joins_running_turn.py ---

tmp_path = private_root_fixture


async def accepted_channel_post(comms, root_id, body):
    owner = comms.registry.require("beta")
    message = publish_initial(comms, "sender", "#team", body)
    store_path = comms.root / "coordination.sqlite3"
    await DrainRecipient(
        bus=comms.bus, root_id=root_id, thread_name=owner.name,
    ).accepted(store_path)
    with Coordination(str(store_path)) as store:
        pending = pending_sealed_assignments(store, owner.incarnation.lookup)
    return owner, message, pending


async def test_agent_channel_post_joins_a_busy_turn(tmp_path):
    comms, agent, root_id, session_id = _session(tmp_path)
    try:
        comms.agents.begin_turn("beta", TurnId("5c1f0e2b9d8a4f6e8b7c6d5e4f3a2b1c"), "Existing work")
        await agent.sessions.bind_owned(comms.registry.require("beta"), session_id)
        state = agent.inputs.state(session_id)
        inbox = state.open_inbox()
        state.capture_first_source(SelectedOriginalInput.answering(
            "Existing work", TurnGoalPermission(OwnerGoalPermission(NoGoalAuthority()))))
        owner, message, pending = await accepted_channel_post(comms, root_id, "arrived mid-turn")
        assert [row.audience for row in pending] == [MessageAudience.COLLECTIVE]
        await DeliveredInput.deliver_pending(
            agent.inputs, session_id, owner, comms.bus, root_id, after_seq=0)
        delivered = inbox.get_nowait()
        assert "arrived mid-turn" in delivered.content.text
        assert f'"source_seq":{message.seq}' in delivered.content.text
    finally:
        await agent.shutdown()


async def test_agent_channel_post_waits_as_wake_work_for_an_idle_teammate(tmp_path):
    comms, agent, root_id, _session_id = _session(tmp_path)
    try:
        _owner, message, pending = await accepted_channel_post(comms, root_id, "wake me")
        assert [(row.wire_seq, row.audience) for row in pending] == [
            (message.seq, MessageAudience.COLLECTIVE)]
        assert isinstance(pending[0].lifecycle.mode, Active)  # The ordinary wake starts its turn.
    finally:
        await agent.shutdown()


# --- test_cli_thinking.py ---

def test_native_arguments_configured_has_one_default(monkeypatch):
    monkeypatch.delenv(NativeArguments.arguments_key, raising=False)
    monkeypatch.delenv(NativeArguments.binary_key, raising=False)
    assert ConfiguredBinary().configured() == NativeArguments.default_binary
    assert InheritedArguments().configured().argv == ()
    monkeypatch.setenv(NativeArguments.binary_key, "/fixture/pi")
    monkeypatch.setenv(NativeArguments.arguments_key, '--model "fixture/model" --thinking off')
    assert ConfiguredBinary().configured() == "/fixture/pi"
    assert ThreadModel.selected_by(InheritedArguments().configured()) == DeclaredModel("fixture/model")
    assert InheritedArguments().configured().thinking is OffThinkingLevel
    assert GivenArguments(()).configured().argv == ()


# --- test_core_heartbeat_owner.py ---

async def test_persistent_root_worker_owns_the_only_team_heartbeat(monkeypatch, comms) -> None:
    started = asyncio.Event()
    stopped = asyncio.Event()

    async def watch_worker(watch, opened_wire, passes) -> None:
        assert isinstance(watch, TeamHeartbeat)
        assert passes.path.is_relative_to(comms.root)
        with opened_wire() as opened:
            assert opened.root == comms.root
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            stopped.set()

    monkeypatch.setattr(Coordination, "watch_worker", staticmethod(watch_worker))

    async with team_heartbeat_host(comms):
        await asyncio.wait_for(started.wait(), 1)
        assert TeamHeartbeat not in Watch.members_with(ConnectorWatch)

    assert stopped.is_set()


# --- test_durable_runtime_location.py ---

@pytest.mark.parametrize('saved', [False, True])
def test_durable_thread_roundtrip_and_worker_selection(tmp_path, saved, *, thread_registration):
    location = DurableDatabase(str(tmp_path / 'session.sqlite3'))
    thread = thread_registration.declare(NativeThread('durable', frozenset(), Checkout(tmp_path), backend=PiDurableBackend, session_file=RegistrySessionLocation.from_path(location.read_key, tmp_path) if saved else NoSessionFile()))
    restored = FieldCodec.decode(Thread, FieldCodec.encode(thread))
    restored = replace(restored, session_file=restored.session_file.bound_to(tmp_path))
    assert restored.runtime == (location if saved else UnstartedRuntime(PiDurableBackend))
    assert restored.runtime.backend is PiDurableBackend
    class Runner:
        persistent_backends = {}
    runner = Runner()
    backend = TurnRunner.backend_for(runner, 'durable', restored)
    assert isinstance(backend, PiDurableBackend)
    assert TurnRunner.backend_for(runner, 'durable', restored) is backend


SEED = """
import { BACKGROUND_CONTEXT as context } from '@earendil-works/chord/context';
import { Harness, createRegistry } from '@earendil-works/pi-durable';
import { openNodeSqliteStorage } from '@earendil-works/pi-durable/storage/sqlite/node';
import { InMemoryCredentialStore } from '@earendil-works/pi-ai';
import { builtinModels } from '@earendil-works/pi-ai/providers/all';
const start = Number(process.argv[2]);
const harness = await Harness.open(await openNodeSqliteStorage(process.argv[1]), {
  registry: createRegistry(), models: builtinModels({credentials: new InMemoryCredentialStore()}),
}, context);
try {
  const root = await harness.root(context);
  await harness.commit(async tx => {
    for (let index = 0; index < 260; index++) {
      const role = index % 2 ? 'assistant' : 'user';
      await tx.appendEntry(root.id, {kind: `pi.${role}`, data: null,
        model: [{role, timestamp: start + index,
                 content: [{type: 'text', text: `entry ${index}`}]} ]});
    }
  }, context);
} finally { await harness.close(context); }
"""


def test_real_durable_history_pages_while_writer_owns_database(tmp_path, thread_registration, durable_home,
                                                                durable_host_packages):
    start = 1760000000000
    location = DurableDatabase(str(tmp_path / 'history.sqlite3'))
    seeded = subprocess.run(['node', '--input-type=module', '-e', SEED, location.path, str(start)],
                            cwd=durable_host_packages, capture_output=True, text=True, timeout=20)
    assert seeded.returncode == 0, seeded.stderr[-2000:]
    async def journey():
        backend = PiDurableBackend()
        thread = NativeThread('history', frozenset(), Checkout(tmp_path), backend=PiDurableBackend,
                        session_file=RegistrySessionLocation.from_path(location.path, tmp_path))
        host = await backend.open(thread)
        try:
            interrupted = await host.request(Inspect())
            def read():
                source = location.history_source(tmp_path, thread.incarnation)
                with source.reading() as reader:
                    cut = reader.cut()
                    records = tuple(reader.reverse(cut.offset))
                    assert len(records) == 260
                    assert [r.events[0].text for r in records[:4]] == ['entry 259', 'entry 258', 'entry 257', 'entry 256']
                    assert [r.events[0].timestamp for r in records[:4]] == [
                        (start + index) / 1000 for index in range(259, 255, -1)
                    ]
                    forward = tuple(reader.forward(0, cut.offset))
                    assert forward == tuple(reversed(records))
                    with reader.projection(None, None) as project:
                        assert tuple(project(iter(forward), max_records=10, max_bytes=1024))
                turns = source.turns(LastTurns(1))
                assert len(turns) == 1
                assert [event.text for event in turns[0].events] == ['entry 258', 'entry 259']
            await asyncio.to_thread(read)
            assert await host.request(Inspect()) == interrupted
        finally:
            await host.shutdown()
    asyncio.run(journey())


