"""Consolidated execution behavioral regression suite (15 modules, 55 tests)."""

from dataclasses import dataclass, replace
import pytest
from metaclass_registry.mro_dispatch import MroDispatch, handles
import agent_comms.execution.agent_events as events
from agent_comms.execution.pending_requests import PendingRequests
from agent_comms.execution.pi_commands import SetModel, SetThinkingLevel
from agent_comms.execution.pi_events import Response
from agent_comms.execution.pi_wire import RequestId
from agent_comms.execution.turn_failure import AuthorityChanged
from agent_comms.execution.turn_item import PiRequestKey
import json
import sys
from pathlib import Path
from agent_comms.cli_support.cli_runtime import CliInvocation
from agent_comms.comms import Comms, wire
from agent_comms.errors import UnreceivedAnswerError
from agent_comms.cli_verbs.check_root import CheckRoot
from agent_comms.execution.process_identity import NoProcess
from agent_comms.execution.native_entries import NativeEntry
from agent_comms.execution.transcript_sources import ExternalTranscript
from agent_comms.execution.turn_item import (
    NativeItemId,
    NativeTurnId,
)
from agent_comms.messaging.sending import TeamReceipts
from agent_comms.projects.checkouts import Checkout
from agent_comms.registry.thread_status import (
    RunningThreadStatus,
    StoppedThreadStatus,
)
from agent_comms.registry.thread_text import ForkedParent
from agent_comms.registry.threads import NativeThread
from agent_comms.team.pi_rule_gate import PiRedeal
from agent_comms.team.rule_deal import StartedDeal
from agent_comms.transcript.transcript_events import (
    AssistantTranscript,
    NoticeTranscript,
    UserTranscript,
)
from bus_record_fixture import append_reply
from conftest import copy_committed_tree
from dataclasses import replace
from agent_comms.cli_bridges.history import OfflineHistory
from agent_comms.comms import wire
from agent_comms.errors import RelationViolationError
from agent_comms.execution.native_session_reopen import NativeSessionIdentity, PiSessionId
from agent_comms.execution.pi_payloads import NativeContextData
from agent_comms.execution.session_file import RegistrySessionLocation, SessionFile
from agent_comms.installer.backup import StoreBackup
from agent_comms.installer.harness_install import CodexHarness
from python_introspect.nominal.field_codec import FieldCodec
from agent_comms.registry.thread_text import AnySession
from conftest import ui_core_read
from agent_comms.transport.tools.sidebar import CommsContextInspectionTool, ContextInspectionRead
from agent_comms.errors import (
    HumanClaimBlockedError,
    HumanSendRefusedError,
)
from agent_comms.execution.acp_extension import (
    BackendDeliveryFailure,
    ClaimBlockedFailure,
    decode_updates,
)
from agent_comms.execution.acp_failure import InputFailedUpdate
from agent_comms.execution.session_updates import encode_updates
from agent_comms.messaging.delivery_failure import delivery_failure
import asyncio
import os
from agent_comms.execution.agent_backend import (
    FailedCompaction,
    NothingToCompaction,
    PlacedCompaction,
    StaleCompaction,
)
from agent_comms.execution.agent_events import Chunk, Error, Thinking, ToolStart
from agent_comms.execution.native_arguments import SelectedModel
from agent_comms.execution.native_entries import NativeEntry, StoredEntry
from agent_comms.execution.pi_counts import PiCount, UnreportedCount
from agent_comms.execution.pi_payloads import PiContextUsage, ReportedContextUsage
from agent_comms.execution.transcript_routes import TranscriptProjection
from agent_comms.execution.launch_runtime import RestartEnvironment
from agent_comms.execution.native_session_files import set_native_model_context_window
from agent_comms.execution.pi_commands import GetSessionStats, SetModel
from agent_comms.execution.pi_durable_backend import (
    CompactDurable,
    DurableDatabase,
    Inspect,
    PiDurableBackend,
    Settle,
)
from agent_comms.execution.pi_events import DurablePiEvent, PiEvent, UnknownPiEvent
from agent_comms.execution.pi_rpc import PiRpcChannel
from agent_comms.execution.provider_records import ReportedText
from agent_comms.execution.session_file import RegistrySessionLocation
from python_introspect.nominal.field_codec import FieldCodec, MalformedRecord
from agent_comms.registry.thread_model import DeclaredModel
from agent_comms.storage.recorded_time import UnrecordedTimeError
from agent_comms.transport.tool_declaration import ReadAction
from agent_comms.execution.pi_events import (
    ConfirmedUiChoice,
    ConfirmUiRequest,
    ExtensionUiRequest,
    PiEvent,
    ValueUiChoice,
)
from agent_comms.execution.fresh_private_session import create_fresh_private_session
from agent_comms.execution.native_entries import STRICT_SESSION_VERSION, NativeEntry, SessionEntry
from agent_comms.execution.input_disposition import InputDispositions
from agent_comms.execution.process_platform import ProcessIdentity
from agent_comms.execution.input_key import AcpInputKey, BusInputKey, InputKeyText
from agent_comms.messaging.channel_targets import CommandTarget
from agent_comms.messaging.read_basis import NamedViewer
from python_introspect.nominal.field_codec import FieldCodec, MalformedRecord
from agent_comms.nominal.field_codec import InputId, TurnId
from python_introspect.nominal.lifecycle_capability import Unresolved
from agent_comms.planning.goal_actions import (
    ActiveGoalAction,
    GoalPrecondition,
    OwnerInvocable,
    PausedGoalAction,
    SetGoalAction,
    StandbyGoalAction,
)
from agent_comms.planning.goal_execution import GoalExecution
from agent_comms.planning.goal_scope import OneGoal
from agent_comms.transport.tool_caller import ThreadCaller
from agent_comms.transport.tools.goals import CommsGoalTool
from agent_comms.transport.tools.inbox import CommsInboxTool
from conftest import installed_comms, publish_initial
from stored_inputs import stored_inputs
from agent_comms.execution.diagnostics import record_terminal_failure
from agent_comms.execution.turn_failure import NativePreflightTimeout
from agent_comms.nominal.field_codec import TurnId
import base64
from acp import RequestError
from acp.schema import (
    BlobResourceContents,
    EmbeddedResourceContentBlock,
    ImageContentBlock,
    PromptRequest,
    TextContentBlock,
)
from agent_comms.execution.image_input import MAX_IMAGE_BYTES, ImageInput
from agent_comms.execution.image_inputs import prompt_images
from agent_comms.execution.native_arguments import GivenArguments, GivenBinary
from bus_history import read_history
from delivery_owner_fixture import canonical_agent
from acp.schema import TextContentBlock
from agent_comms.coordination.errors import ReloadRequired, StaleFence
from agent_comms.execution.acp_extension import (
    GoalSnapshotReply,
    QueuePromptRequest,
    TurnChangedUpdate,
    UpdateMetadata,
    encode_request,
)
from agent_comms.execution.input_attempt import (
    OwnerQueueInputDeliveryScope,
    UnobservedInputDeliveryScope,
    UnresolvedInputReference,
)
from agent_comms.execution.input_key import AcpInputKey, BusInputKey
from agent_comms.execution.reported_turn import ReportedTurn
from agent_comms.messaging.owner_scoped_read import (
    OwnerScopedRead,
)
from python_introspect.nominal.field_codec import FieldCodec
from agent_comms.nominal.field_codec import GoalId, InputId, TurnId
from agent_comms.planning.goal_actions import SetGoalAction
from agent_comms.planning.goals import NoGoal
from agent_comms.registry.thread_status import (
    ConnectedThreadStatus,
    StoppedThreadStatus,
    ThreadStatus,
)
from agent_comms.registry.threads import ExternalThread, NativeThread, Thread
from agent_comms.transport.owner_connection import OwnerIdentityChangedError
from agent_comms.transport.tool_caller import ToolCaller
from agent_comms.transport.served_tools.ui_reads import (
    ServedInputDeliveryRead,
    ServedOwnerGoalRead,
)
from agent_comms.transport.tools.reads import InputDeliveryRead, OwnerGoalRead
from agent_comms.ui_model.observation import ReadAnswered, ReadOwnerOperation, ReadRefused
from bus_record_fixture import prepare_native_comms
from delivery_owner_fixture import (  # noqa: F401
    canonical_delivery_owner,
    qualified_owner_launch,
    start_headless_owner,
)
import shlex
from functools import partial
from time import perf_counter
from agent_comms.comms import Comms
from agent_comms.coordination.coordinator import Coordination
from agent_comms.execution.backend import TurnSession
from agent_comms.execution.queued_input import InitialInput
from agent_comms.execution.turn_inbox import SteerInputPolicy
from agent_comms.installer.native_package import VerifiedNativePackage
from agent_comms.installer.practice import PracticeCopy
from agent_comms.nominal.field_codec import InputId
from agent_comms.storage.locked_store import RootFile
from conftest import answer_rules
from native_backend_fixture import native_backend_fixture, wait_for
import time
from agent_comms.execution.child_process import Platform
from agent_comms.installer.interpreter_operation import (
    GitPhase,
    InstallClock,
    LaunchedPhaseTiming,
    LauncherPhase,
    PhaseTiming,
    ProcessLauncherPhase,
)
from agent_comms.nominal.field_codec import ToolCallId
from agent_comms.registry.thread_identity import RecordedThreadIncarnation
from agent_comms.storage.recorded_time import RecordedEventTime, UnrecordedEventTime
from agent_comms.transcript.transcript_events import AssistantTranscript, ToolStartTranscript
import sqlite3
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from acp.schema import SessionNotification, TextContentBlock
from agent_comms.execution.acp import CommsClient
from agent_comms.execution.acp_extension import (
    CursorAdvancedUpdate,
    TurnChangedUpdate,
    VerifiedCursorObservation,
    decode_updates,
)
from agent_comms.execution.launch_runtime import RestoredRuntime
from agent_comms.execution.native_input_record import TriageNativeExecution
from agent_comms.execution.owner_cutover import PreserveOwnerRuntime
from agent_comms.execution.owner_restart import OwnerRestartRequest
from agent_comms.execution.pi_vocabulary import OffThinkingLevel
from agent_comms.execution.restart_scope import OwnersNamed
from agent_comms.execution.turn_lease import NoTurnRecord
from python_introspect.nominal.lifecycle_capability import Executing
from agent_comms.transport.native_tool_transport import AcpUpdateSink
from bus_record_fixture import configure_local_native, prepare_native_comms, start_source_owner


# --- test_agent_events.py ---

async def test_mro_specific_before_shared_and_consumer_override():
    class Left(events.AgentEvent):
        pass

    class Right(events.AgentEvent):
        pass

    @dataclass(frozen=True)
    class Diamond(Left, Right):
        pass

    seen = []

    class Consumer(MroDispatch):
        @handles(Left)
        async def left(self, event):
            seen.append("left")

        @handles(Right)
        async def right(self, event):
            seen.append("right")

        @handles(events.AgentEvent)
        async def root(self, event):
            seen.append("root")

    class Override(Consumer):
        @handles(Left)
        async def left(self, event):
            seen.append("override")

    await Override().dispatch(Diamond())
    assert seen == ["override", "right", "root"]


def test_unannotated_c3_override_masks_handler_and_instance_binding_remains_live():
    @dataclass(frozen=True)
    class Value(events.AgentEvent):
        pass

    seen = []

    class Left(MroDispatch):
        @handles(Value)
        def masked(self, value):
            raise AssertionError("The unannotated override must suppress this handler")

    class Right(MroDispatch):
        @handles(Value)
        def masked(self, value):
            raise AssertionError("C3 must not fall through to another base declaration")

        @handles(Value, events.AgentEvent)
        def kept(self, value):
            seen.append("declared")

    class Consumer(Left, Right):
        masked = None

    first, second = Consumer(), Consumer()
    # Instance behavior still binds at invocation. A borrowed instance method
    # need not repeat the class's handler-membership declaration.
    first.kept = lambda value: seen.append("borrowed")
    value = Value()
    assert first.dispatch_sync(value) is value
    assert second.dispatch_sync(value) is value
    assert seen == ["borrowed", "borrowed", "declared", "declared"]


@pytest.mark.parametrize("synchronous", [False, True])
async def test_selected_handlers_preserve_replacements_and_identity(synchronous):
    @dataclass(frozen=True)
    class Value(events.AgentEvent):
        text: str

    selected = []
    seen = []
    borrowed = object()

    class SyncConsumer(MroDispatch):
        def handlers_for(self, value):
            selected.append(value)
            yield from super().handlers_for(value)

        @handles(Value)
        def specific(self, value, context):
            assert context is borrowed
            if value.text == "wrong":
                return events.Notice("wrong event")
            return replace(value, text="replacement")

        @handles(events.AgentEvent)
        def shared(self, value, context):
            assert context is borrowed
            seen.append(value.text)

    class AsyncConsumer(SyncConsumer):
        @handles(Value)
        async def specific(self, value, context):
            return super().specific(value, context)

        @handles(events.AgentEvent)
        async def shared(self, value, context):
            return super().shared(value, context)

    consumer = SyncConsumer() if synchronous else AsyncConsumer()
    value = Value("original")
    result = (consumer.dispatch_sync(value, borrowed) if synchronous
              else await consumer.dispatch(value, borrowed))
    assert selected == [value]
    assert seen == ["replacement"]
    assert result == Value("replacement")
    with pytest.raises(TypeError):
        if synchronous:
            consumer.dispatch_sync(Value("wrong"), borrowed)
        else:
            await consumer.dispatch(Value("wrong"), borrowed)


@pytest.mark.parametrize("synchronous", [False, True])
async def test_handler_can_consume_without_returning_a_publication(synchronous):
    @dataclass(frozen=True)
    class PrivateObservation(events.AgentEvent):
        pass

    seen = []

    class SyncConsumer(MroDispatch):
        @handles(PrivateObservation)
        def consume(self, value):
            seen.append("consumed")
            return self.DISCARD

        @handles(events.AgentEvent)
        def must_not_run(self, value):
            seen.append("published")

    class AsyncConsumer(SyncConsumer):
        @handles(PrivateObservation)
        async def consume(self, value):
            return super().consume(value)

        @handles(events.AgentEvent)
        async def must_not_run(self, value):
            return super().must_not_run(value)

    consumer = SyncConsumer() if synchronous else AsyncConsumer()
    value = PrivateObservation()
    result = (consumer.dispatch_sync(value) if synchronous else await consumer.dispatch(value))
    assert result is None
    assert seen == ["consumed"]


def test_done_reports_its_failure_reason_code():
    done = events.Done("failed", False, AuthorityChanged("failed"), {"elapsed_ms": 3})
    assert done.reason_code == "authority_changed"
    assert done.diagnostic == {"elapsed_ms": 3}


@pytest.mark.parametrize("ok", (True, False))
def test_done_calls_the_captured_failure_constructor_only_on_failure(ok: bool) -> None:
    terminal = events.Done("finished", ok)
    error = events.Error("provider error")
    failure = events.UnresolvedNativeTurnOutcome()
    invoked: list[events.Done] = []

    def resolve_failure(
        actual: events.Done, observed: events.Error | None,
    ) -> events.NativeTurnOutcome:
        assert actual is terminal and observed is error
        invoked.append(actual)
        return failure

    resolved = terminal.resolve(error, resolve_failure)
    assert resolved.ok is ok
    assert invoked == ([] if ok else [terminal])
    if ok:
        assert isinstance(resolved.outcome, events.SuccessfulNativeTurnOutcome)
    else:
        assert resolved.outcome is failure


async def test_request_correlation_separates_families_and_ignores_late_results():
    pending = PendingRequests()
    wire_id = "same"
    key = PiRequestKey(wire_id)
    model_command = SetModel(id=RequestId(key), provider="test", model_id="one")
    thinking_command = SetThinkingLevel(id=RequestId(key), level="off")
    model = pending.add(SetModel, key, request=model_command)
    thinking = pending.add(SetThinkingLevel, key, request=thinking_command)
    with pytest.raises(ValueError):
        pending.add(SetModel, key, request=model_command)
    refused = Response.from_wire({"type": "response", "id": wire_id, "command": "set_model",
                                  "success": False, "error": "unavailable"})
    assert pending.take(SetModel, key, refused) is model_command
    assert await model.response() is refused
    assert not thinking.future.done()
    accepted = Response.from_wire({"type": "response", "id": wire_id, "command": "set_thinking_level",
                                   "success": True})
    assert pending.take(SetThinkingLevel, key, accepted) is thinking_command
    assert await thinking.response() is accepted
    assert pending.take(SetThinkingLevel, key, refused) is None
    cancelled = pending.add(
        SetModel, PiRequestKey("cancelled"), request=SetModel(id=RequestId(PiRequestKey("cancelled")))
    )
    cancelled.future.cancel()
    assert pending.take(SetModel, PiRequestKey("cancelled"), refused) is cancelled.request


# --- test_check_root.py ---

@pytest.fixture
def source(scratch_root, durable_home):
    root = scratch_root / "source"
    c = wire(root)
    for name in ("A", "B", "other"):
        c.registry.declare(NativeThread(name, frozenset({"comms"}), Checkout(scratch_root)),
                           StoppedThreadStatus())
    c.messaging.send("A", "B", "old history is not a new input")
    c.registry.register(c.registry.require("other"), RunningThreadStatus())
    c.registry.rename("other", "unselected")
    return c


@pytest.mark.parametrize("timestamp", (None, 1_760_000_000.125))
def test_external_projection_preserves_event_clocks_or_refuses_unknown(source, scratch_root, timestamp):
    saved_turn_id = NativeTurnId('saved')
    owner = source.registry.require("B")
    external = ExternalTranscript(source.root, owner.incarnation)
    events = (
        UserTranscript("source request " * 1500, position=1, timestamp=timestamp),
        AssistantTranscript("source reply", position=2,
                            timestamp=None if timestamp is None else timestamp + 1.125),
        NoticeTranscript("not portable conversation", position=3, timestamp=timestamp),
        UserTranscript("", position=4, timestamp=timestamp),
    )
    root = scratch_root / "external-window"
    if timestamp is None:
        # Current records require a clock at their storage boundary, before copying.
        with pytest.raises(TypeError):
            external.finish(turn_id=saved_turn_id, item_id=NativeItemId("item"), events=events)
        with external.reading() as original:
            assert not original.has_records(original.cut().offset)
        assert not root.exists()
        return
    external.finish(turn_id=saved_turn_id, item_id=NativeItemId("item"), events=events)
    with CheckRoot(source, (owner.name,), root).open() as copied:
        session = Path(copied.registry.require(owner.name).runtime.path)
        rows = [NativeEntry.read(line) for line in session.read_bytes().splitlines()]
        assert [entry.message.text for entry in rows[1:]] == [event.text for event in events[:2]]
        assert [entry.timestamp.at.timestamp() for entry in rows[1:]] == [
            event.timestamp for event in events[:2]
        ]
    with external.reading() as original:
        assert tuple(original.reverse(original.cut().offset))[0].events == events
    assert not root.exists()


def test_check_roots_contain_new_child_allocations_and_actual_rule_publication(
    source: Comms, scratch_root: Path,
):

    source_policy = source.registry.storage_rule
    scratches = []
    for label in ("first-copy", "second-copy"):
        root = scratch_root / label
        with CheckRoot(source, ("A",), root).open() as copied:
            # Another process/client must load the persisted policy, not a patched Registration.
            reopened = wire(copied.root)
            parent = reopened.registry.require("A")
            child = reopened.registry.declare_child(parent, lambda current: NativeThread(
                "fork", frozenset({"comms"}), current.worktree,
                parent=ForkedParent(current.name)))
            allocation = reopened.registry.storage_rule.roots_of(child)
            assert allocation.scratch.is_relative_to(root)
            assert reopened.registry.storage_rule.checkout_base.is_relative_to(root)
            assert reopened.registry.storage_rule.roots_of(parent).scratch.is_relative_to(root)
            gate = PiRedeal.of(reopened, child)
            assert gate.stem.is_relative_to(allocation.scratch)
            gate.redeal(StartedDeal())
            assert gate.record.is_file()
            assert gate.audit.is_relative_to(root)
            scratches.append(allocation.scratch)
            assert source.registry.storage_rule == source_policy
        assert not root.exists()
    assert scratches[0] != scratches[1]


def test_wrapped_nonzero_exit_removes_root_and_is_the_cli_exit(source, scratch_root, capsys):
    root = scratch_root / "command"
    status = CliInvocation().invoke(["--root", str(source.root), "check-root", "--threads", "B", "--into", str(root),
                   "--", sys.executable, "-c",
                   "import pathlib,sys; assert pathlib.Path(sys.argv[1]).is_dir(); sys.exit(7)", "{root}"], sys.stdout)
    assert status == 7
    assert json.loads(capsys.readouterr().out)["return_code"] == 7
    assert not root.exists()


def test_bounded_check_history_keeps_the_original_answered_before_its_tail(source, scratch_root):
    original = source.bus.bus.lookup(1)
    for index in range(CheckRoot.max_records - 1):
        source.messaging.send("A", "B", f"Recent context {index}")
    reply = source.messaging.send("B", "A", "Answer the older question", answers=(original.reference,)).message
    root = scratch_root / "linked-window"
    with CheckRoot(source, ("B",), root).open() as copied:
        assert len(tuple(copied.bus.bus.message_history())) == CheckRoot.max_records
        assert copied.bus.bus.lookup(original.seq).reference == original.reference
        assert copied.bus.bus.lookup(reply.seq).answers == (original.reference,)
        assert tuple(message.reference for message in copied.bus.bus.replies(
            (original.reference,),
        )) == (reply.reference,)
    assert not root.exists()


def test_check_history_never_pulls_an_answered_message_from_outside_its_scope(source, scratch_root):
    # unit-busdel's check root refused on live answer 23164, whose original 22950 was a DM
    # between two other threads: the copy keeps the answer and names no undisclosed message.
    # Send now refuses this answer; the record stands for ones appended before it did.
    original = source.messaging.send("unselected", "A", "Unselected private context").message
    people = source.registry.snapshot()
    reply = append_reply(
        source.bus.bus, people.require("B").incarnation.require_recorded(),
        people.require("A").incarnation.require_recorded(),
        "A reference does not expand the selected scope", answers=(original.reference,))
    root = scratch_root / "outside-window"
    before = source.bus.bus.revision()
    with CheckRoot(source, ("B",), root).open() as copied:
        history = tuple(copied.bus.bus.message_history())
        assert original.seq not in {message.seq for message in history}
        assert copied.bus.bus.lookup(reply.seq).answers == ()
        assert all(thread.process_identity == NoProcess()
                   for thread in copied.registry.snapshot().threads.values())
    assert source.bus.bus.revision() == before
    assert not root.exists()


def test_a_message_answers_only_what_its_sender_received(source):
    # Live 23164: unit-busdel answered 22950, fork-ledgerfold's DM to unit-installer.
    private = source.messaging.send("unselected", "A", "Unselected private context").message
    with pytest.raises(UnreceivedAnswerError, match=f"B never received {private.message_id}"):
        source.messaging.send("B", "A", "Not mine to answer", answers=(private.reference,))
    source.channels.create_tag("comms")
    channel = source.messaging.send("A", "#comms", "A channel question").message
    for sender, original in (("A", private), ("B", channel)):
        reply = source.messaging.send(sender, "unselected", "Answered",
                                      answers=(original.reference,)).message
        assert source.bus.bus.lookup(reply.seq).answers == (original.reference,)


def test_acting_for_a_team_answers_what_that_team_received(source):
    # 10-30: 35 asks owed by retired codex-greentext refused every successor and its forks
    # because the gate asked "did you receive it" instead of "do you act for who did".
    retired_ask = source.messaging.send("unselected", "A", "Ask the retired teammate").message
    people = source.registry.snapshot()
    retired = people.require("A").incarnation.require_recorded()
    peer = people.require("B").incarnation.require_recorded()
    peer_authority = peer.as_colleague()
    fork = people.require("unselected").incarnation.require_recorded().acting_for(peer_authority)
    for actor in (peer_authority, fork):
        reply = source.messaging.send(
            "B", "unselected", "Answered for the retired teammate",
            answers=(retired_ask.reference,),
            answerer=TeamReceipts(actor, (retired,))).message
        assert source.bus.bus.lookup(reply.seq).answers == (retired_ask.reference,)
    with pytest.raises(UnreceivedAnswerError, match=f"B never received {retired_ask.message_id}"):
        source.messaging.send("B", "unselected", "Not my teammate",
                              answers=(retired_ask.reference,),
                              answerer=TeamReceipts(peer, (retired,)))


def test_a_check_root_answers_a_dm_received_before_the_copy(source, scratch_root):
    # A copy written as public records had no receipts, so send refused every old answer.
    original = source.bus.bus.lookup(1)
    with CheckRoot(source, ("A", "B"), scratch_root / "received").open() as copied:
        reply = copied.messaging.send("B", "A", "Answered inside the copy",
                                      answers=(original.reference,)).message
        assert copied.bus.bus.lookup(reply.seq).answers == (original.reference,)


# --- test_context_inspection_binding.py ---

@pytest.fixture
def imported_inspection(comms, tmp_path):
    source = tmp_path / "codex-session.jsonl"
    records = (
        {"type": "session_meta", "payload": {"id": "original", "cwd": str(tmp_path)}},
        {"type": "compacted", "payload": {"message": "Imported summary", "replacement_history": [
            {"type": "message", "role": "system", "content": "Original imported instruction"},
        ]}},
        {"type": "response_item", "payload": {"type": "message", "role": "user", "content": [
            {"type": "input_text", "text": "Original imported question"},
        ]}},
    )
    source.write_text("".join(json.dumps({"timestamp": "2026-10-18T00:00:00Z", **record}) + "\n"
                              for record in records))
    imported = comms.threads.import_thread(
        OfflineHistory.stored(CodexHarness, source, AnySession()), name="imported")
    read = ui_core_read(comms, CommsContextInspectionTool(owner=imported.thread))
    assert read.imported
    return comms, read


def roundtrip(read: ContextInspectionRead) -> ContextInspectionRead:
    return FieldCodec.decode(ContextInspectionRead, FieldCodec.parse(
        FieldCodec.compact(FieldCodec.encode(read))))


def test_complete_imported_inspection_keeps_native_session_path(imported_inspection, monkeypatch):
    comms, original = imported_inspection
    expected = original.entry.thread.runtime.path
    payload = NativeContextData(
        counter="pi.estimateTokens",
        identity=NativeSessionIdentity(PiSessionId("selected-native"), expected), segments=())
    original_open = Path.open

    def client_open(path, *args, **kwargs):
        if path.is_relative_to(comms.root):
            raise AssertionError("A remote inspection must not open the server filesystem")
        return original_open(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", client_open)
    decoded = roundtrip(original)
    assert decoded.page == original.page
    assert decoded.source == original.source
    assert decoded.annotations == original.annotations
    assert decoded.imported == original.imported
    assert payload.require_session_file(decoded.entry.thread.runtime.path) is payload
    assert decoded.entry.thread.runtime.path == expected


def test_complete_imported_inspection_keeps_launch_and_rejects_changed_session(imported_inspection):
    comms, original = imported_inspection
    decoded = roundtrip(original)
    assert decoded.entry.thread.same_launch(original.entry.thread)
    assert roundtrip(decoded).entry.thread.same_launch(decoded.entry.thread)
    changed = replace(decoded.entry.thread, session_file=RegistrySessionLocation.from_path(
        comms.root / "imported_sessions" / "another.jsonl", comms.root))
    assert not decoded.entry.thread.same_launch(changed)
    payload = NativeContextData(
        counter="pi.estimateTokens",
        identity=NativeSessionIdentity(PiSessionId("selected-native"), original.entry.thread.runtime.path),
        segments=())
    with pytest.raises(ValueError, match="different selected native session"):
        payload.require_session_file(changed.runtime.path)


def test_copied_bus_inspection_uses_its_own_session_root(imported_inspection):
    comms, original = imported_inspection
    copied_root = comms.root.parent / "copied-bus"
    copy_committed_tree(comms.root, copied_root)
    copied = wire(copied_root)
    read = roundtrip(ui_core_read(
        copied, CommsContextInspectionTool(owner=original.entry.thread.name)))
    relative = original.entry.thread.session_file.path
    assert read.entry.thread.runtime.path == str(copied_root / relative)
    assert read.entry.thread.incarnation == original.entry.thread.incarnation
    assert not read.entry.thread.same_launch(original.entry.thread)
    payload = NativeContextData(
        counter="pi.estimateTokens",
        identity=NativeSessionIdentity(PiSessionId("selected-native"), original.entry.thread.runtime.path),
        segments=())
    with pytest.raises(ValueError, match="different selected native session"):
        payload.require_session_file(read.entry.thread.runtime.path)


def test_portable_imported_session_still_requires_its_registry(imported_inspection):
    comms, original = imported_inspection
    saved = FieldCodec.encode(original.entry.thread.session_file)
    assert "root" not in saved
    decoded = FieldCodec.decode(SessionFile, saved)
    assert not decoded.path.is_absolute()
    with pytest.raises(RelationViolationError, match="must be bound by its registry"):
        decoded.location(original.entry.thread.backend)
    copied_root = comms.root.parent / "copied-bus"
    copied = decoded.bound_to(copied_root)
    assert copied.location(original.entry.thread.backend).path == str(copied_root / decoded.path)


# --- test_delivery_failure.py ---

@pytest.mark.parametrize(
    "error, member",
    (
        (OSError("refused"), BackendDeliveryFailure),
        (HumanSendRefusedError(ValueError("refused")), BackendDeliveryFailure),
        (HumanClaimBlockedError("reserved gap"), ClaimBlockedFailure),
    ),
)
def test_delivery_failure_decodes_once(error, member):
    value = delivery_failure(error)
    assert type(value) is member
    assert value.description == str(error)
    update = InputFailedUpdate("body", value)
    assert decode_updates(encode_updates(update)) == (update,)


class RefusingView:
    """The one presentation a conversation view keeps (Toad 62e938ce deleted delivery_blocked)."""

    def __init__(self) -> None:
        self.refused: list[tuple[str, str]] = []

    def delivery_refused(self, description: str, body: str) -> None:
        self.refused.append((description, body))


@pytest.mark.parametrize("error", (
    OSError("refused"), HumanSendRefusedError(ValueError("refused")),
    HumanClaimBlockedError("reserved gap"),
))
def test_every_delivery_failure_presents_as_the_refusal_a_view_keeps(error):
    view = RefusingView()
    delivery_failure(error).present(view, "body")
    assert view.refused == [(str(error), "body")]


# --- test_durable_host_records.py ---

def decode(wire):
    return PiRpcChannel.decode_record((json.dumps(wire) + '\n').encode(), strict=True, event_type=DurablePiEvent)


@pytest.mark.parametrize('result,expected', [
    ({'kind': 'nothing_to'}, NothingToCompaction()),
    ({'kind': 'placed', 'summary': 'summary', 'tokens_before': 30},
     PlacedCompaction('summary', PiCount.from_wire(30))),
    ({'kind': 'stale'}, StaleCompaction()),
    ({'kind': 'failed', 'message': 'failure'}, FailedCompaction('failure')),
])
def test_compaction_reply_decodes_directly_to_existing_outcome(result, expected):
    decoded = decode({'type': 'response', 'command': 'compact_durable', 'success': True,
                      'id': '7', 'data': {'outcome': result}})
    assert decoded.command is CompactDurable
    assert decoded.data.outcome == expected


@pytest.mark.parametrize('event,expected', [
    ({'type': 'message_update', 'usage': {}, 'assistantMessageEvent':
        {'type': 'text_delta', 'contentIndex': 0, 'delta': 'visible'}}, (Chunk('visible'),)),
    ({'type': 'message_update', 'usage': {}, 'assistantMessageEvent':
        {'type': 'thinking_delta', 'contentIndex': 1, 'delta': 'reasoning'}}, (Thinking('reasoning'),)),
    ({'type': 'tool_execution_start', 'toolCallId': 'call', 'toolName': 'read',
      'args': {'path': 'source.py'}},
     (ToolStart(id='call', name='read', title='Read source.py', kind=ReadAction, args={'path': 'source.py'}),)),
    ({'type': 'task_failed', 'taskId': 3, 'kind': 'tool', 'message': 'failed'}, (Error('failed'),)),
])
def test_event_fields_and_changes_are_decoded_at_frame_ingress(event, expected):
    decoded = decode(event)
    assert decoded.convert() == expected


def test_missing_delta_and_unknown_result_fields_fail_at_ingress():
    with pytest.raises((TypeError, ValueError)):
        decode({'type': 'message_update', 'usage': {}, 'assistantMessageEvent':
            {'type': 'text_delta', 'contentIndex': 0}})
    with pytest.raises(ValueError):
        decode({'type': 'response', 'command': 'compact_durable', 'success': True,
                'id': '1', 'data': {'outcome': {'kind': 'stale', 'message': 'extra'}}})
    assert decode({'type': 'message_update', 'usage': {}}).convert() == ()
    with pytest.raises((TypeError, ValueError)):
        PiEvent.from_wire({'type': 'auto_retry_end', 'attempt': 1})
    assert not isinstance(decode({'type': 'auto_retry_end', 'attempt': 1}), UnknownPiEvent)


def test_result_kind_is_bound_to_its_pending_command():
    async def journey():
        channel = PiRpcChannel(asyncio.StreamReader(), event_type=DurablePiEvent)
        command = CompactDurable(id=RequestId(PiRequestKey('9')))
        receipt = channel.track(command)
        with pytest.raises((TypeError, ValueError)):
            decode({'type': 'response', 'command': 'compact_durable', 'id': '9',
                    'success': True, 'data': {'tokens': 0, 'window': None}})
        assert not receipt.future.done()
        error = decode({'type': 'response', 'command': 'compact_durable', 'id': '9',
                        'success': False, 'error': 'failed'})
        assert channel.correlate(error) == command
        assert (await receipt.response()).error == ReportedText('failed')
        with pytest.raises(MalformedRecord):
            channel.correlate(error)
    asyncio.run(journey())


def test_native_and_durable_entries_keep_their_original_clock_owners():
    messages = (
        {"role": "user", "timestamp": 1760000000123, "content": "first"},
        {"role": "assistant", "timestamp": 1760000000456,
         "content": [{"type": "text", "text": "second"}]},
    )
    with pytest.raises(ValueError):
        NativeEntry.from_wire({"type": "message", "id": "native", "message": messages[0]})
    entry = StoredEntry.from_wire({"id": 1, "model": list(messages)})
    events = entry.events(TranscriptProjection(position=1))
    assert [event.text for event in events] == ["first", "second"]
    assert [event.timestamp for event in events] == [1760000000.123, 1760000000.456]
    assert [FieldCodec.encode(message)["timestamp"] for message in entry.messages] == [
        message["timestamp"] for message in messages
    ]
    undated = StoredEntry.from_wire({"id": 2, "model": [{"role": "user", "content": "undated"}]})
    with pytest.raises(UnrecordedTimeError):
        undated.events(TranscriptProjection(position=2))


def test_real_host_context_and_request_error_remain_typed_and_live(tmp_path, thread_registration, durable_home,
                                                                  durable_host_packages):
    async def journey():
        backend = PiDurableBackend()
        location = DurableDatabase(str(tmp_path / 'records.sqlite3'))
        thread = NativeThread('records', frozenset(), Checkout(tmp_path), backend=PiDurableBackend,
                        session_file=RegistrySessionLocation.from_path(location.path, tmp_path))
        try:
            outcome = await backend.compact(thread, 'retain the empty plan')
            assert isinstance(outcome, FailedCompaction)
            await backend.close_idle()
            first, second = await asyncio.gather(backend.open(thread), backend.open(thread))
            assert first is second
            assert (await (await backend.open(thread)).request(Inspect())).work == ()
            with pytest.raises(RuntimeError):
                await backend.child.request(Settle('task:missing', 'ABANDON'))
            assert (await backend.child.request(Inspect())).work == ()
            assert (await backend.child.request(GetSessionStats())).context_usage == ReportedContextUsage(
                PiContextUsage(UnreportedCount(), UnreportedCount())
            )
            assert (await backend.child.request(Inspect())).work == ()
            assert backend.child.proc.alive()
        finally:
            await backend.close_idle()
    asyncio.run(journey())


def test_real_host_reloads_selected_model_context(tmp_path, thread_registration, durable_home,
                                                  durable_host_packages):
    configuration = RestartEnvironment.inherit(os.environ).models_file
    selected = SelectedModel("openai-codex", "gpt-5.6-sol")
    set_native_model_context_window(configuration, selected, 1_050_000)

    async def journey():
        backend = PiDurableBackend()
        location = DurableDatabase(str(tmp_path / "model-context.sqlite3"))
        thread = NativeThread(
            "model-context", frozenset(), Checkout(tmp_path), backend=PiDurableBackend,
            model=DeclaredModel(selected.qualified),
            session_file=RegistrySessionLocation.from_path(location.path, tmp_path),
        )
        try:
            host = await backend.open(thread)
            before = (await host.request(GetSessionStats())).context_usage
            assert before.value.context_window.matches(1_050_000)

            set_native_model_context_window(configuration, selected, 900_000)
            await host.request(SetModel(provider=selected.provider, model_id=selected.model))
            after = (await host.request(GetSessionStats())).context_usage
            assert after.value.context_window.matches(900_000)
        finally:
            await backend.close_idle()

    asyncio.run(journey())


# --- test_extension_ui_request.py ---

def test_a_confirm_request_dispatches_on_its_method_and_answers_with_the_shared_replies():
    wire = {
        "type": "extension_ui_request",
        "method": "confirm",
        "id": "r1",
        "title": "Review",
        "message": "Once",
    }
    request = PiEvent.from_wire(wire)
    assert type(request) is ConfirmUiRequest
    assert request.to_wire() == wire
    assert ConfirmedUiChoice(True).response(request).confirmed is True
    assert ValueUiChoice("unrelated").response(request).cancelled is True
    assert request.question("turn").title == "Review"


def test_an_undeclared_method_stays_the_bare_request_without_reply_authority():
    request = PiEvent.from_wire({"type": "extension_ui_request", "method": "nope", "id": "r2"})
    assert type(request) is ExtensionUiRequest


# --- test_fresh_private_session.py ---

def test_fresh_session_creates_unique_private_sdk_headers(tmp_path: Path) -> None:
    first = create_fresh_private_session(tmp_path, worktree=tmp_path)
    second = create_fresh_private_session(tmp_path, worktree=tmp_path)
    directory = first.path.parent
    assert first != second and first.path != second.path
    for session in (first, second):
        encoded = session.path.read_bytes()
        assert encoded.endswith(b"\n") and len(encoded.splitlines()) == 1
        header = NativeEntry.from_wire(json.loads(encoded))
        assert isinstance(header, SessionEntry)
        assert (header.id, header.version, header.cwd.text_or('')) == (session.session_id, STRICT_SESSION_VERSION, str(tmp_path))
        assert session.path.stat().st_mode & 0o777 == 0o600
    assert directory.stat().st_mode & 0o777 == 0o700


# --- test_goal_input_review.py ---

OWNER_INPUT_KEY = AcpInputKey(InputId.mint())


def test_inspected_canonical_dependencies_allow_standby_without_replay(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_COMMS_THREAD", "worker")
    comms = wire(tmp_path / "wire")
    for name in ("worker", "parent", "other"):
        comms.registry.declare(
            NativeThread(name, frozenset(), Checkout(tmp_path), process_identity=ProcessIdentity.capture(os.getpid()))
        )
    comms.agents.begin_turn("parent", TurnId('aa7988bb017ade70857b6b2966e64ea2'))
    goal = comms.goals.update_goal("worker", SetGoalAction(text="Delegate and wait"))
    messages = [
        publish_initial(comms, "parent", "worker", text)
        for text in ("Set standby", "Yes wait")
    ]
    ledger = InputDispositions(comms.root)
    claim_scope = comms.registry.snapshot().claim_generation("worker")
    ledger.record(
        OWNER_INPUT_KEY,
        seq=None,
        owner="worker",
        claim_scope=claim_scope,
        target="worker",
        text="An uncertain user follow-up",
    )
    args = {
        "goal_id": goal.id,
        "status": "standby",
        "progress": "Waiting for later reply",
        "wait_for": ["parent"],
    }
    with pytest.raises(ValueError):
        CommsGoalTool.invoke(comms, args, caller=ThreadCaller("worker"))
    before = ledger.path.read_bytes()
    messages = comms.bus.inbox("worker").page.messages
    comms.bus.mark_read_through("worker", messages[-1].seq)
    result = CommsInboxTool.invoke(comms, {"thread": "worker", "standby": {"goal_id": goal.id, "wait_for": ["parent"]}}, caller=ThreadCaller("worker"))
    # A human read hides nothing from the agent: only what its runtime took leaves its inbox.
    assert result["messages"] == [message.to_wire() for message in messages]
    review = result["standby_review"]
    # The review names each input by its public key, "bus:<sequence>"; the old bare
    # "sequence" field was renamed to inputId and this assertion still asked for it.
    assert [row["inputId"] for row in review["messages"]] == [f"bus:{m.seq}" for m in messages]
    assert review["excluded_inputs"][0]["reason"] == "owner_input_without_bus_sequence"
    assert ledger.path.read_bytes() == before  # Inspection cannot adopt or schedule inputs.
    keys = review["reviewed_inputs"]
    for invalid in ([str(OWNER_INPUT_KEY)], [str(BusInputKey(999999))]):
        with pytest.raises(ValueError):
            CommsGoalTool.invoke(comms, {**args, "reviewed_inputs": invalid}, caller=ThreadCaller("worker"))
    with pytest.raises(ValueError):
        CommsGoalTool.invoke(comms, {**args, "reviewed_inputs": keys[1:]}, caller=ThreadCaller("worker"))
    assert ledger.path.read_bytes() == before  # Failed partial review commits nothing.
    unrelated = comms.messaging.send("other", "worker", "Not a declared dependency").message
    ledger.record(
        BusInputKey(unrelated.seq),
        seq=unrelated.seq,
        owner="worker",
        claim_scope=claim_scope,
        target="worker",
        text=unrelated.body,
    )
    scoped = comms.goals.goal_input_review("worker", goal.id, ["parent"])
    assert [str(key) for key in scoped.reviewed_inputs] == keys and len(scoped.excluded_inputs) == 2
    with pytest.raises(ValueError):
        CommsGoalTool.invoke(comms, {**args, "reviewed_inputs": [*keys, f"bus:{unrelated.seq}"]}, caller=ThreadCaller("worker"))
    result = CommsGoalTool.invoke(comms, {**args, "reviewed_inputs": keys}, caller=ThreadCaller("worker"))
    assert FieldCodec.decode(GoalExecution, result["goal_execution"]).standby()
    again = comms.goals.goal_input_review("worker", goal.id, ["parent"])
    assert again.reviewed_inputs == ()
    assert [str(row.input_id) for row in again.already_reviewed_inputs] == keys
    for message, key in zip(messages, keys, strict=True):
        row = stored_inputs(ledger.root).rows[InputKeyText.from_text(key)]
        row.require(Unresolved, ValueError("review required"))
        assert row.accepts_reservation()
        assert row.source_text == message.body
        assert row.claim_generation == claim_scope and row.reviewed_for_goal(goal.id)
    assert not stored_inputs(ledger.root).rows[OWNER_INPUT_KEY].goal_reviews
    generation = comms.goals.open_goal_store().snapshot(goal.id)
    assert generation is not None and generation.lifecycle.has_ready_grant(True)
    assert generation.attempt_id.present() == ()
    reopened = wire(comms.root)
    reopened.goals.update_goal("worker", ActiveGoalAction(expect=GoalPrecondition(goal_id=OneGoal(goal.id))))
    reopened.goals.update_goal(
        "worker", StandbyGoalAction(expect=GoalPrecondition(goal_id=OneGoal(goal.id)), wait_for=("parent",))
    )
    fresh = comms.messaging.send("parent", "worker", "New result").message
    assert reopened.goals.goal_input_review("worker", goal.id, ["parent"]).reviewed_inputs == (
        BusInputKey(fresh.seq),
    )
    comms.goals.update_goal(
        "worker", PausedGoalAction(expect=GoalPrecondition(goal_id=OneGoal(goal.id))), actor=OwnerInvocable
    )
    with pytest.raises(ValueError):
        CommsGoalTool.invoke(comms, {**args, "reviewed_inputs": keys}, caller=ThreadCaller("worker"))
    assert comms.registry.require("worker").goal.state.declared_name == "paused"


@pytest.mark.parametrize("rebound", ["worker", "parent"])
def test_standby_excludes_retained_rebound_history_but_retains_rename(tmp_path, rebound):
    comms = installed_comms(tmp_path)
    for name in ("worker", "parent"):
        comms.registry.declare(
            NativeThread(name, frozenset(), Checkout(tmp_path), process_identity=ProcessIdentity.capture(os.getpid()))
        )
    old = comms.messaging.send("parent", "worker", "Old incarnation").message
    comms.registry.unregister(rebound)
    comms.registry.remove(rebound)
    comms.registry.declare(
        NativeThread(rebound, frozenset(), Checkout(tmp_path), process_identity=ProcessIdentity.capture(os.getpid()))
    )
    comms.agents.begin_turn("parent", TurnId('18ab1892f9f48635ac465d11156044ce'))
    goal = comms.goals.update_goal("worker", SetGoalAction(text="Current goal"))
    assert comms.goals.goal_input_review("worker", goal.id, ["parent"]).reviewed_inputs == ()
    action = StandbyGoalAction(expect=GoalPrecondition(goal_id=OneGoal(goal.id)), wait_for=("parent",))
    comms.goals.update_goal("worker", action)
    current = comms.messaging.send("parent", "worker", "Current incarnation").message
    comms.registry.rename("parent", "renamed-parent")
    review = comms.goals.goal_input_review("worker", goal.id, ["renamed-parent"])
    assert review.reviewed_inputs == (BusInputKey(current.seq),)
    assert old in list(comms.views.history_page(CommandTarget.named("worker"), viewer=NamedViewer("renamed-parent")).messages)


def test_inbox_standby_is_one_record(wired, monkeypatch):
    monkeypatch.setenv("AGENT_COMMS_THREAD", "fixer")
    goal = wired.goals.update_goal("fixer", SetGoalAction(text="Wait for the parent"))
    wired.messaging.send("PR111", "fixer", "Reply").message
    standby = {"goal_id": goal.id, "wait_for": ["PR111"]}
    for half in ({"goal_id": goal.id}, {"wait_for": ["PR111"]}):
        with pytest.raises(MalformedRecord):
            CommsInboxTool.invoke(wired, {"thread": "fixer", "standby": half}, caller=ThreadCaller("fixer"))
    result = CommsInboxTool.invoke(wired, {"thread": "fixer", "standby": standby}, caller=ThreadCaller("fixer"))
    assert len(result["messages"]) == 1  # A refused half record read nothing.
    assert (result["standby_review"]["goal_id"], result["standby_review"]["wait_for"]) == (goal.id, ["PR111"])


def test_standby_accepts_inbox_keys_delivered_since_the_inbox_cut(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_COMMS_THREAD", "worker")
    comms = wire(tmp_path / "wire")
    for name in ("worker", "parent"):
        comms.registry.declare(
            NativeThread(name, frozenset(), Checkout(tmp_path),
                   process_identity=ProcessIdentity.capture(os.getpid()))
        )
    comms.agents.begin_turn("parent", TurnId('aa7988bb017ade70857b6b2966e64ea2'))
    goal = comms.goals.update_goal("worker", SetGoalAction(text="Delegate and wait"))
    early = publish_initial(comms, "parent", "worker", "Early answer")
    late = comms.messaging.send("parent", "worker", "Steered into the turn").message
    ledger = InputDispositions(comms.root)
    claim_scope = comms.registry.snapshot().claim_generation("worker")
    ledger.record(BusInputKey(late.seq), seq=late.seq, owner="worker", claim_scope=claim_scope,
                  target="worker", text=late.body)
    review = CommsInboxTool.invoke(
        comms, {"thread": "worker",
                "standby": {"goal_id": goal.id, "wait_for": ["parent"]}},
        caller=ThreadCaller("worker"))["standby_review"]
    keys = review["reviewed_inputs"]
    assert keys == [str(BusInputKey(early.seq)), str(BusInputKey(late.seq))]
    # pi-mi 10-24: bus:21929 was steered into its turn between comms_inbox and comms_goal.
    turn, native = TurnId('5d0c1f2bd8a64e0f9a7b3c2d1e0f4a5b'), InputId("c" * 32)
    assert ledger.bind(BusInputKey(late.seq), claim_scope=claim_scope, turn_id=turn,
                       native_id=native, text=late.body)
    assert ledger.started(BusInputKey(late.seq), turn_id=turn, native_id=native, text=late.body)
    args = {"goal_id": goal.id, "status": "standby", "progress": "Waiting", "wait_for": ["parent"]}
    with pytest.raises(ValueError):
        CommsGoalTool.invoke(comms, {**args, "reviewed_inputs": [str(BusInputKey(999999))]},
                      caller=ThreadCaller("worker"))
    result = CommsGoalTool.invoke(comms, {**args, "reviewed_inputs": keys}, caller=ThreadCaller("worker"))
    assert FieldCodec.decode(GoalExecution, result["goal_execution"]).standby()
    assert stored_inputs(ledger.root).rows[BusInputKey(early.seq)].reviewed_for_goal(goal.id)


# --- test_headless_diagnostics.py ---

def test_terminal_diagnostic_excludes_untrusted_payloads(tmp_path):
    path = record_terminal_failure(
        tmp_path,
        subject=TurnId.mint(),
        thread="worker",
        sequences=(6943,),
        failure=NativePreflightTimeout("Pi did not answer its preflight within 5 s"),
        measurements={
            "wait_ms": 5000,
            "session_bytes": 88255627,
            "exit_code": -15,
            "token": "SECRET",
            "spawn_ms": "SECRET",
        },
    )
    raw = path.read_text()
    value = json.loads(raw)
    assert value["failure"] == NativePreflightTimeout.declared_name
    assert value["text"] == "Pi did not answer its preflight within 5 s"
    assert value["measurements"] == {"wait_ms": 5000, "session_bytes": 88255627, "exit_code": -15}
    assert value["sequences"] == [6943]
    assert "SECRET" not in raw
    if os.name == "posix":
        assert path.stat().st_mode & 0o777 == 0o600
        assert path.parent.stat().st_mode & 0o777 == 0o700


# --- test_image_inputs.py ---

PNG = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aDqkAAAAASUVORK5CYII="


IMAGE = ImageContentBlock(type="image", data=PNG, mime_type="image/png")


def test_standard_acp_image_and_embedded_resource_are_projected():
    assert prompt_images(PromptRequest(session_id="images", prompt=[IMAGE])) == (
        ImageInput(PNG, "image/png"),
    )
    resource = EmbeddedResourceContentBlock(
        type="resource",
        resource=BlobResourceContents(uri="file:///image.png", blob=PNG, mime_type="image/png"),
    )
    assert prompt_images(PromptRequest(session_id="images", prompt=[resource])) == (
        ImageInput(PNG, "image/png"),
    )


@pytest.mark.parametrize(
    "blocks",
    [
        [ImageContentBlock(type="image", data="not base64!", mime_type="image/png")],
        [ImageContentBlock(type="image", data="", mime_type="image/png")],
        [ImageContentBlock(type="image", data=PNG, mime_type="image/svg+xml")],
        [IMAGE] * 9,
    ],
)
def test_invalid_images_fail_instead_of_being_dropped(blocks):
    with pytest.raises(ValueError):
        prompt_images(PromptRequest(session_id="images", prompt=blocks))


def test_combined_image_budget():
    data = base64.b64encode(b"x" * (MAX_IMAGE_BYTES // 2 + 1)).decode()
    with pytest.raises(ValueError):
        prompt_images(
            PromptRequest(
                session_id="images",
                prompt=[ImageContentBlock(type="image", data=data, mime_type="image/png")] * 2,
            )
        )


async def make_agent(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_COMMS_AGENT_MODELS", "test/model")
    agent = canonical_agent(
        wire(tmp_path / "wire"), agent_bin=GivenBinary("pi-image-stub"), agent_args=GivenArguments(("--model", "test/model",)), auto_wake=False
    )
    await agent.new_session(cwd=str(tmp_path / "project"), mcp_servers=[])
    return agent


async def test_routed_image_rejected_before_bus_side_effects(tmp_path, monkeypatch, native_runtime_package):
    agent = await make_agent(tmp_path, monkeypatch)
    try:
        with pytest.raises(RequestError):
            await agent.prompt("project", [TextContentBlock(type="text", text="#all look"), IMAGE])
        assert not read_history(agent._comms)

    finally:
        agent.sessions.proxies.clear()
        await agent.shutdown()


# --- test_input_delivery_history.py ---

UI_KEY = AcpInputKey(InputId.mint())


def seed(comms, name):
    goal_id = GoalId.mint()
    turn_id = TurnId.mint()
    owners = frozenset({name})
    ledger = InputDispositions(comms.root)
    for key, seq in (
        (BusInputKey(1), 1), (BusInputKey(2), 2), (BusInputKey(7), 7),
        (BusInputKey(8), 8), (UI_KEY, None),
    ):
        ledger.record(key, seq=seq, owner=name, claim_scope=1, target=name, text=f"Text {key}")
    ledger.bind(
        BusInputKey(2),
        claim_scope=1,
        turn_id=TurnId('e3b98a4da31a127d4bde6e43033f66ba'),
        native_id=InputId("a" * 32),
        text="Text bus:2",
    )
    ledger.review_for_goal(
        (BusInputKey(1),), owners=owners, goal_id=goal_id, goal_revision=1,
        turn_id=ReportedTurn(turn_id),
    )
    return ledger


def test_history_clear_is_notice_only_and_survives_rename_and_reopen(tmp_path):
    comms = wire(tmp_path)
    comms.registry.declare(NativeThread('owner', frozenset(), Checkout(tmp_path)))
    comms.registry.declare(NativeThread('peer', frozenset(), Checkout(tmp_path)))
    ledger = seed(comms, "owner")
    scope = OwnerQueueInputDeliveryScope(frozenset({BusInputKey(2), BusInputKey(8), UI_KEY}))
    ledger.record(BusInputKey(3), seq=3, owner="peer", claim_scope=1, target="peer", text="Peer")
    document = stored_inputs(ledger.root)
    before = document.unknown(frozenset({"owner"}))
    overview = comms.goals.input_delivery("owner", scope=scope)
    assert [row.input_id for row in overview.inputs] == [BusInputKey(2), BusInputKey(8), UI_KEY]
    assert overview.historical_count == 2
    assert overview.dismissed_historical_count == 0
    assert overview.historical_inputs == ()
    assert stored_inputs(ledger.root) == document
    detail = comms.goals.input_delivery("owner", include_history=True, scope=scope)
    assert [r.input_id for r in detail.historical_inputs] == [BusInputKey(1), BusInputKey(7)]
    assert not any(r.notice_dismissed for r in detail.historical_inputs)
    comms.registry.rename("owner", "renamed")
    assert comms.goals.input_delivery("renamed", scope=scope) == overview
    result = comms.goals.dismiss_historical_inputs("renamed", scope=scope)
    assert result.historical_count == 0 and result.dismissed_historical_count == 2
    assert result.inputs == overview.inputs
    assert not stored_inputs(ledger.root).rows[BusInputKey(3)].notice_dismissed
    assert (
        tuple(
            replace(row, notice_dismissed=False)
            for row in stored_inputs(ledger.root).unknown(frozenset({"owner"}))
        )
        == before
    )
    reopened = wire(tmp_path)
    assert reopened.goals.input_delivery("renamed", scope=scope) == result
    assert reopened.goals.unresolved_inputs("renamed") == tuple(UnresolvedInputReference.of(r) for r in before)
    assert all(
        r.notice_dismissed
        for r in reopened.goals.input_delivery(
            "renamed", include_history=True, scope=scope
        ).historical_inputs
    )
    assert reopened.goals.dismiss_historical_inputs("renamed", scope=scope) == result
    assert ledger.bind(
        BusInputKey(7),
        claim_scope=1,
        turn_id=TurnId('c44474038d459e40e4714afefa7bf8da'),
        native_id=InputId("b" * 32),
        text="Text bus:7",
    )
    assert BusInputKey(7) not in [
        r.input_id
        for r in reopened.goals.input_delivery("renamed", scope=scope).inputs
    ]
    assert stored_inputs(ledger.root).rows[BusInputKey(7)].native_id == "b" * 32


async def test_mcp_and_the_ui_read_input_delivery_from_the_live_owner_queue(tmp_path, qualified_owner_launch):
    """2026-10-24: the colleague hand-wrote SQL to list pi-mi's lost inputs; the tool then
    answered from the connector's own process, where no owner queue exists. Both boundaries
    now carry one InputDeliveryRead to the owner and receive the owner's own answer."""
    async with canonical_delivery_owner(tmp_path) as (comms, agent, _, _):
        # A live read is answered by the session the owner's lease holds
        # (SessionLifecycle.require_owned_session); a status alone binds none.
        await start_headless_owner(agent, "alpha", qualified_owner_launch)
        comms.agents.begin_turn("alpha", TurnId.mint(), "Held native fixture")
        agent.inputs.state("alpha").open_inbox()
        await agent.prompt("alpha", [TextContentBlock(type="text", text="queued")],
                           field_meta=encode_request(QueuePromptRequest("queued")))
        InputDispositions(comms.root).record(
            BusInputKey(91), seq=91, owner="alpha", claim_scope=1, target="alpha", text="Off queue")
        owner = comms.registry.require("alpha")
        scope = await agent.inputs.delivery_scope("alpha")
        assert type(scope) is OwnerQueueInputDeliveryScope
        unobserved = comms.goals.input_delivery("alpha")
        assert BusInputKey(91) in [row.input_id for row in unobserved.inputs]
        answers = {}
        for include_history in (False, True):
            owned = comms.goals.input_delivery("alpha", include_history=include_history, scope=scope)
            async with asyncio.timeout(30):
                mcp = await asyncio.to_thread(
                    ServedInputDeliveryRead.invoke, comms,
                    {"thread": "alpha", "include_history": include_history},
                    caller=ToolCaller.from_actor("sender"))
                ui = await ReadOwnerOperation(
                    str(comms.root), owner.incarnation, InputDeliveryRead(include_history=include_history),
                ).answer(comms)
            assert mcp == FieldCodec.encode(owned)
            assert ui.value == owned
            answers[include_history] = owned
        assert BusInputKey(91) not in [row.input_id for row in answers[False].inputs]
        assert answers[False].historical_inputs == ()
        assert BusInputKey(91) in [row.input_id for row in answers[True].historical_inputs]
        assert replace(answers[True], historical_inputs=()) == answers[False]
        comms.registry.register(replace(owner, process_identity=NoProcess()), StoppedThreadStatus())
        original = stored_inputs(comms.root)
        original_bytes = InputDispositions(comms.root).path.read_bytes()
        for include_history in (False, True):
            retained = comms.goals.input_delivery("alpha", include_history=include_history)
            mcp = await asyncio.to_thread(
                ServedInputDeliveryRead.invoke, comms,
                {"thread": "alpha", "include_history": include_history},
                caller=ToolCaller.from_actor("sender"))
            ui = await ReadOwnerOperation(
                str(comms.root), owner.incarnation, InputDeliveryRead(include_history=include_history),
            ).answer(comms)
            assert mcp == FieldCodec.encode(retained)
            assert ui.value == retained
            assert retained.current_scope is UnobservedInputDeliveryScope
            assert BusInputKey(91) in [row.input_id for row in retained.inputs]
        assert stored_inputs(comms.root) == original
        assert InputDispositions(comms.root).path.read_bytes() == original_bytes


async def test_mcp_and_the_ui_read_the_owner_goal_from_the_live_owner(tmp_path, qualified_owner_launch):
    """The owner answers comms_owner_goal under its own registration and session: MCP and the
    UI's owner envelope receive the owner's own projection, its turn metadata included, for an
    empty goal and for a set one."""
    async with canonical_delivery_owner(tmp_path) as (comms, agent, _, _):
        # A live read is answered by the session the owner's lease holds
        # (SessionLifecycle.require_owned_session); a status alone binds none.
        await start_headless_owner(agent, "alpha", qualified_owner_launch)
        comms.agents.begin_turn("alpha", TurnId.mint(), "Held native fixture")
        owner = comms.registry.require("alpha")
        replies = []
        for change in (lambda: None,
                       lambda: comms.goals.update_goal("alpha", SetGoalAction(text="Ship the read"))):
            change()
            owned = GoalSnapshotReply.from_snapshot(
                comms.goals.goal_snapshot("alpha"),
                UpdateMetadata.of(TurnChangedUpdate(agent.turns.turn_state("alpha"))))
            async with asyncio.timeout(30):
                mcp = await asyncio.to_thread(
                    ServedOwnerGoalRead.invoke, comms, {"thread": "alpha"},
                    caller=ToolCaller.from_actor("sender"))
                ui = await ReadOwnerOperation(
                    str(comms.root), owner.incarnation, OwnerGoalRead()).answer(comms)
            assert mcp == FieldCodec.encode(owned)
            assert ui.value == owned
            assert ui.value.meta.batch.updates == (TurnChangedUpdate(agent.turns.turn_state("alpha")),)
            replies.append(owned)
        assert replies[0].goal == NoGoal()
        assert replies[1].goal.text == "Ship the read"
        comms.registry.register(replace(owner, process_identity=NoProcess()), StoppedThreadStatus())
        with pytest.raises(RelationViolationError):
            async with asyncio.timeout(30):
                await asyncio.to_thread(ServedOwnerGoalRead.invoke, comms, {"thread": "alpha"},
                                        caller=ToolCaller.from_actor("sender"))


@pytest.mark.parametrize("execution,status", (
    (NativeThread, StoppedThreadStatus()),
    (ExternalThread, ConnectedThreadStatus()),
))
async def test_unavailable_native_queue_reads_retained_evidence_without_a_socket(
    tmp_path: Path, execution: type[Thread], status: ThreadStatus,
) -> None:
    comms: Comms = wire(tmp_path)
    thread = comms.registry.declare(execution(
        'owner', frozenset(), Checkout(tmp_path),
        process_identity=ProcessIdentity.current()))
    comms.registry.register(thread, status)
    ledger = seed(comms, "owner")
    comms.goals.dismiss_historical_inputs(
        "owner", scope=OwnerQueueInputDeliveryScope(frozenset({BusInputKey(2), BusInputKey(8), UI_KEY})),
    )
    original = stored_inputs(comms.root)
    original_bytes = ledger.path.read_bytes()
    for include_history in (False, True):
        expected = comms.goals.input_delivery("owner", include_history=include_history)
        actual = await asyncio.to_thread(
            ServedInputDeliveryRead.invoke, comms,
            {"thread": "owner", "include_history": include_history},
            caller=ToolCaller.from_actor("peer"),
        )
        ui = await ReadOwnerOperation(
            str(comms.root), thread.incarnation, InputDeliveryRead(include_history=include_history),
        ).answer(comms)
        assert actual == FieldCodec.encode(expected)
        assert isinstance(ui, ReadAnswered)
        assert ui.value == expected
        assert expected.current_scope is UnobservedInputDeliveryScope
        assert expected.dismissed_historical_count == 2
    assert await asyncio.to_thread(
        ServedInputDeliveryRead.invoke, comms, {"thread": "owner"},
        caller=ToolCaller.from_actor("peer"),
    ) == FieldCodec.encode(comms.goals.input_delivery("owner", include_history=True))
    comms.goals.dismiss_historical_inputs("owner")
    assert stored_inputs(comms.root) == original
    assert ledger.path.read_bytes() == original_bytes


@pytest.mark.parametrize("recreate", (False, True))
async def test_retained_read_refuses_a_changed_recipient(tmp_path: Path, recreate: bool) -> None:
    comms: Comms = wire(tmp_path)
    owner = comms.registry.declare(NativeThread('owner', frozenset(), Checkout(tmp_path)))
    operation = InputDeliveryRead()
    cut = comms.registry.store.snapshot_with_authority()
    if recreate:
        comms.registry.unregister("owner")
        comms.registry.begin_delete("owner")
        with comms.registry.store.editing() as edit:
            edit.document.remove_originals((owner,))
            edit.commit()
        comms.registry.declare(NativeThread('owner', frozenset(), Checkout(tmp_path)))
    else:
        comms.registry.rename("owner", "renamed")
    with pytest.raises((OwnerIdentityChangedError, StaleFence)):
        await OwnerScopedRead.serving(operation).answer(comms, owner.incarnation, cut)
    ui = await ReadOwnerOperation(str(comms.root), owner.incarnation, operation).answer(comms)
    assert isinstance(ui, ReadRefused)
    assert isinstance(ui.error, OwnerIdentityChangedError)


@pytest.mark.parametrize("operation", tuple(
    operation() for operation in OwnerScopedRead.members_with(OwnerScopedRead)
))
async def test_captured_owner_read_refuses_an_absent_root_before_its_first_witness(
    tmp_path: Path, operation: OwnerScopedRead,
) -> None:
    root = tmp_path / "wire"
    comms: Comms = prepare_native_comms(wire(root))
    owner = comms.registry.declare(NativeThread('owner', frozenset(), Checkout(tmp_path)))
    cut = comms.registry.store.snapshot_with_authority()
    root.rename(tmp_path / "retained-original")
    with pytest.raises(OwnerIdentityChangedError):
        await OwnerScopedRead.serving(operation).answer(comms, owner.incarnation, cut)
    ui = await ReadOwnerOperation(str(root), owner.incarnation, operation).answer(comms)
    assert isinstance(ui, ReadRefused)


async def test_retained_read_refuses_replaced_root_and_foreign_ui_root(tmp_path: Path) -> None:
    root = tmp_path / "wire"
    comms: Comms = prepare_native_comms(wire(root))
    owner = comms.registry.declare(NativeThread('owner', frozenset(), Checkout(tmp_path)))
    operation = InputDeliveryRead()
    foreign = await ReadOwnerOperation(str(tmp_path / "foreign"), owner.incarnation, operation).answer(comms)
    assert isinstance(foreign, ReadRefused)
    assert isinstance(foreign.error, ReloadRequired)
    cut = comms.registry.store.snapshot_with_authority()
    root.rename(tmp_path / "original")
    replacement = prepare_native_comms(wire(root))
    replacement.registry.declare(owner)
    with pytest.raises(StaleFence):
        await OwnerScopedRead.serving(operation).answer(comms, owner.incarnation, cut)


def test_no_owner_queue_observation_never_dismisses_inputs(tmp_path):
    comms = wire(tmp_path)
    comms.registry.declare(NativeThread('owner', frozenset(), Checkout(tmp_path)))
    ledger = InputDispositions(tmp_path)
    ledger.record(BusInputKey(1), seq=1, owner="owner", claim_scope=1, target="owner", text="Hello")
    before = ledger.path.read_bytes()
    assert comms.goals.dismiss_historical_inputs("owner").historical_count == 0
    assert len(comms.goals.input_delivery("owner").inputs) == 1
    assert ledger.path.read_bytes() == before
    assert comms.goals.input_delivery("owner").current_scope is UnobservedInputDeliveryScope


# --- test_input_delivery_latency.py ---

async def test_message_injects_into_next_tool_call(
    private_comms: Comms, tmp_path: Path, native_runtime_package: VerifiedNativePackage,
) -> None:
    async with native_backend_fixture(tmp_path, package=native_runtime_package) as native:
        # Copy through the stores' declared copy operation, including SQLite WALs.
        # Neither the source fixture nor a working agent receives the message.
        practice = PracticeCopy(private_comms.root, native.root)
        practice.include(tuple(RootFile.existing_in(private_comms.root)))
        await native.author_history()
        async with native.open_owner(
            auto_wake=True, native_options=(),
        ) as (agent, session):
            comms = agent._comms
            comms.threads.claim_thread('sender', tags=frozenset(), worktree=Checkout(native.project))
            worker = agent.sessions.require(session)
            answer_rules(comms, worker)
            # The thread's scratch is where its storage rule lets its tools write.
            scratch = comms.registry.storage_rule.roots_of(comms.registry.require(worker)).scratch
            release = scratch / 'release-tool'
            ready = scratch / 'tool-running'
            returned = scratch / 'tool-returned'
            os.mkfifo(release, mode=0o600)
            release_fd = os.open(release, os.O_RDWR | os.O_NONBLOCK)
            try:
                native.provider.tool_call = ('bash', {'command': (
                    f'printf running > {shlex.quote(str(ready))}; '
                    f'IFS= read -r released < {shlex.quote(str(release))}; '
                    f'printf returned > {shlex.quote(str(returned))}; '
                    'printf "%s\\n" "$released"'
                )})
                turn = asyncio.create_task(InitialInput.run(
                    agent.inputs, session, worker, 'Run the held bash tool, then answer.',
                    display_text='Run the held bash tool, then answer.', input_id=InputId.mint(),
                ))
                try:
                    # A refused tool ends the turn, so its refusal is the failure, not a 30 s wait.
                    await wait_for(lambda: ready.exists() or turn.done())
                    assert ready.exists(), native.provider.requests[-1]['messages'][-1]
                    running = TurnSession.active[turn]
                    forwarding = running.inputs
                    assert not returned.exists()
                    assert not turn.done()
                    marker = 'P827 private-bus message sent while the real bash tool is running'
                    # Start BEFORE send: this upper-bounds commit-to-steer latency
                    # without pretending a row-insertion timestamp is a commit clock.
                    send_started = perf_counter()
                    async with asyncio.timeout(2):
                        await Coordination.run_worker(partial(
                            comms.messaging.send, 'sender', session, marker,
                        ))
                        def written():
                            return tuple(
                                entry for entry in forwarding.pending.values()
                                if marker in entry.request.input.content.text
                            )
                        await wait_for(written)
                        # The native acknowledgement proves it reached the child's queue.
                        await written()[0].response()
                        queued = perf_counter()
                    assert len(written()) == 1
                    assert written()[0].request.input.when_busy is SteerInputPolicy
                    assert queued - send_started < 2
                    assert not returned.exists(), 'The native tool returned before steer acknowledgement'
                    assert not turn.done()
                finally:
                    # Always release the actual tool, including a latency failure.
                    os.write(release_fd, b'released\n')
                    async with asyncio.timeout(30):
                        await turn
                assert returned.exists()
                assert marker in json.dumps(native.provider.requests[-1])
                assert 'released' in json.dumps(native.provider.requests[-1])
                assert comms.registry.require(worker).turn_generation == 1
            finally:
                os.close(release_fd)


# --- test_installer_launcher_wire.py ---

LAUNCHER_PHASES = [
    {"phase": {"kind": "launcher", "detail": ""}, "seconds": 1.0, "elapsed_seconds": 1.0},
    {
        "phase": {"kind": "git", "detail": "git -C /x fetch -q origin"},
        "seconds": 1.0,
        "elapsed_seconds": 1.0,
    },
    {
        "phase": {"kind": "prepare", "detail": "target checkout"},
        "seconds": 1.0,
        "elapsed_seconds": 1.0,
    },
]


def test_deployed_launcher_timings_keep_their_labels():
    timings = FieldCodec.decode(list[LaunchedPhaseTiming], LAUNCHER_PHASES)

    assert [timing.timing().phase.label() for timing in timings] == [
        "LauncherPhase",
        "GitPhase: git -C /x fetch -q origin",
        "PreparePhase: target checkout",
    ]


def test_typed_git_phase_encodes_the_deployed_launcher_wire():
    timing = PhaseTiming(GitPhase(Path("/x"), ("fetch", "-q", "origin")), 1.0, 1.0)

    assert FieldCodec.encode(timing.launched()) == LAUNCHER_PHASES[1]


def test_a_launch_inside_a_long_lived_process_does_not_count_the_process_age():
    platform = Platform.current()
    age = time.monotonic() - platform.started_at(platform.identity(os.getpid()))
    clock = InstallClock()

    with LauncherPhase().running(clock) as hosted:
        pass
    with ProcessLauncherPhase().running(clock) as launched:
        pass

    assert age > 0.1
    assert hosted.seconds < 0.05
    assert launched.seconds >= age


def test_a_process_launcher_timing_keeps_the_deployed_launcher_wire():
    timing = PhaseTiming(ProcessLauncherPhase(), 1.0, 1.0)

    assert FieldCodec.encode(timing.launched()) == LAUNCHER_PHASES[0]


# --- test_last_tool_call.py ---

def test_newest_tool_call_time_and_comparisons_cross_midnight(tmp_path):
    turn = NativeTurnId('turn')
    transcript = ExternalTranscript(tmp_path, RecordedThreadIncarnation("worker", 1.0))
    assert transcript.last_tool_call() == UnrecordedEventTime()
    assert not transcript.path.exists()
    transcript.finish(turn_id=turn, item_id=NativeItemId("first"), events=(
        ToolStartTranscript(position=0, tool_call_id=ToolCallId("first"), tool_name="bash", timestamp=86390.0),))
    transcript.finish(turn_id=turn, item_id=NativeItemId("text"),
        events=(AssistantTranscript("newer text", position=0, timestamp=86420.0),))
    assert transcript.last_tool_call() == RecordedEventTime(86390.0)
    transcript.finish(turn_id=turn, item_id=NativeItemId("second"), events=(
        ToolStartTranscript(position=0, tool_call_id=ToolCallId("second"), tool_name="bash", timestamp=86410.0),))
    latest = transcript.last_tool_call()
    assert latest.since(86399.0)
    assert not latest.before(86400.0)


# --- test_native_channel_reply_roundtrip.py ---

@pytest.mark.timeout(180)
@pytest.mark.parametrize(
    ("restart_after_reply", "reject_triage", "broadcast"),
    [(False, False, False), (True, False, False), (False, True, False), (False, False, True)],
    ids=["reply", "saved-restart", "rejected-triage-continuity", "parallel-channel"],
)
async def test_native_channel_reply_automatically_reaches_original_sender(tmp_path, monkeypatch, restart_after_reply, reject_triage, broadcast, *, source_reads, native_runtime_package):
    runtime = RestoredRuntime(Path(sys.executable))
    requests = []
    failures = []
    request_times = []
    request_inputs = []
    committed = set()
    parallel_triage = threading.Event()
    seed_count = 2 if restart_after_reply else 0

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            try:
                request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                assert self.headers["Authorization"] == "Bearer local-only"
                requests.append(request)
                request_times.append(time.monotonic())
                assert len(requests) <= (8 if broadcast else 2 + seed_count + restart_after_reply + 3 * reject_triage), "Reply observation caused replay or ping-pong"
                # The current original native reservation owns stage. Join its
                # exact ID to the saved input; prompt prose is not a stage codec.
                from agent_comms.coordination.coordinator import Coordination
                from agent_comms.coordination.tables.assignments import WakeAssignment
                from agent_comms.execution.native_runtime_input import NativeRuntimeInput
                from agent_comms.execution.native_transcript import NativeTranscript

                # Pi commits each tracked input in a request's context (session
                # entry, generation, context digest) right before sending it
                # (native-input.patch), and Core records that commit from Pi's
                # emitted record. So the input this request carries is the one
                # recorded since the previous request; a seed or continuity
                # request carries none. The record can trail the request.
                deadline = time.monotonic() + 2
                while True:
                    with Coordination(comms.root / "coordination.sqlite3") as store:
                        with store.session.read():
                            pending = tuple(row for row in NativeRuntimeInput.select(
                                store.session._connection,
                                where=(
                                    "owner_lookup=? AND session_id IS NOT NULL AND session_entry_id IS NOT NULL"
                                    if broadcast else "session_id IS NOT NULL AND session_entry_id IS NOT NULL"
                                ),
                                parameters=((comms.registry.require(request["model"]).incarnation.lookup,) if broadcast else ()),
                            ) if row.input_id not in committed)
                    if pending or time.monotonic() > deadline:
                        break
                    time.sleep(0.02)
                committed.update(row.input_id for row in pending)
                with Coordination(comms.root / "coordination.sqlite3") as store:
                    with store.session.read():
                        # The commit's transcript entry must be the session's latest tracked user.
                        current_inputs = tuple((row, next(
                            entry for entry in NativeTranscript(Path(row.session_file)).tail()
                            if entry.input_boundary).require_tracked_user()) for row in pending)
                        pending = tuple((row, user) for row, user in current_inputs if row.input_id == user.require_input_id())
                        if not pending:
                            assert not broadcast
                            request_text = json.dumps(request.get("messages", ()))
                            assert (
                                "RETAINED_NATIVE_HISTORY_" in request_text
                                or "CONTINUITY_HUMAN_INPUT" in request_text
                            )
                            original = None
                            is_triage = requires_answer = False
                        else:
                            assert len(pending) == 1, tuple(
                                (row.input_id, row.stage.declared_name, row.session_file, str(row.session_id))
                                for row, _ in pending)
                            original, user = pending[0]
                            assert user.require_input_id() == original.input_id
                            is_triage = original.stage is TriageNativeExecution
                            assignments = tuple(WakeAssignment.one(
                                store.session._connection, assignment_id=identity
                            ) for identity in original.execution.source_assignment_ids(
                                store.session._connection, original.input_id
                            ))
                            requires_answer = any(
                                row.source == question.reference for row in assignments
                            ) if broadcast else False
                if broadcast:
                    assert original is not None
                    request_inputs.append({"input_id": original.input_id,
                                           "stage": original.stage.declared_name,
                                           "owner": comms.registry.snapshot().born(original.owner_lookup).name})
                if broadcast and len(requests) <= 2:
                    # Both actual owners must reach the endpoint while the
                    # first request is still open. No model turn may retain
                    # global bus/claim_scope ownership through its response.
                    if len(requests) == 2:
                        parallel_triage.set()
                    assert parallel_triage.wait(5), "Independent owner blocked behind another native request"
                text = (
                    ('{"decision":"FULL"}' if broadcast and requires_answer
                     else '{"decision":"IGNORE"}')
                    if is_triage
                    else "ROUNDTRIP_NATIVE_REPLY"
                )
                if reject_triage and len(requests) in (2, 3):
                    # Lower-case bare decision violates both JSON and exact declared-name
                    # parsing (0e28697687). An unreadable decision earns one re-ask (request 3);
                    # a second unreadable answer fails the claim.
                    text = "ignore"
                chunk = {
                    "id": f"roundtrip-{len(requests)}",
                    "object": "chat.completion.chunk",
                    "created": 1,
                    "model": "fixture",
                    "choices": [{"index": 0, "delta": {"content": text}, "finish_reason": "stop"}],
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
                self.send_error(400, "Local fixture assertion failed")

        def log_message(self, *_args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    serving = threading.Thread(target=server.serve_forever, daemon=True)
    serving.start()
    configure_local_native(
        tmp_path / "config", monkeypatch, provider="roundtrip-local", port=server.server_port,
        models=("questioner", "answerer", "answerer2") if broadcast else ("fixture",),
    )
    comms = prepare_native_comms(wire(tmp_path / "wire"))
    projects = {}
    for name in (("questioner", "answerer", "answerer2") if broadcast else ("questioner", "answerer")):
        project = tmp_path / name
        project.mkdir()
        projects[name] = project
        comms.registry.declare(
            NativeThread(name, frozenset({'team'}), Checkout(project), model=DeclaredModel(f'roundtrip-local/{name}' if broadcast else 'roundtrip-local/fixture'), thinking_level=OffThinkingLevel)
        )
    root_id = comms.registry.store.prepare_native_root().namespace
    attachment = CommsClient(
        comms,
        auto_wake=True
    )
    facts = []

    class Client(AcpUpdateSink):
        async def publish_update(self, **kwargs):
            notification = SessionNotification.model_validate(kwargs)
            facts.extend(decode_updates(notification.update.field_meta))
            return True

    attachment.on_connect(Client())

    async def until(predicate, description):
        try:
            async with asyncio.timeout(25):
                while not predicate():
                    assert not failures, failures
                    await asyncio.sleep(0.05)
        except TimeoutError:
            print("TIMEOUT", description, "ACP facts", repr(facts), flush=True)
            print("wire history", read_history(comms), flush=True)
            for diagnostic in sorted((comms.root / "diagnostics").glob("*")):
                if diagnostic.is_file():
                    print(diagnostic.name, diagnostic.read_text(), flush=True)
            with sqlite3.connect(comms.root / "coordination.sqlite3") as db:
                print(
                    "native receipts",
                    db.execute("SELECT * FROM native_runtime_input").fetchall(),
                    flush=True,
                )
            raise

    try:
        for name in projects:
            await asyncio.to_thread(start_source_owner, comms, name, runtime)
        await attachment.load_session(cwd=str(projects["questioner"]), session_id="questioner")
        if restart_after_reply:
            for name, project in projects.items():
                await attachment.load_session(cwd=str(project), session_id=name)
                async with asyncio.timeout(35):
                    seed = await attachment.prompt(
                        session_id=name,
                        prompt=[
                            TextContentBlock(type="text", text=f"RETAINED_NATIVE_HISTORY_{name}")
                        ],
                    )
                assert seed.stop_reason == "end_turn"
                assert comms.registry.require(name).session_file
            assert len(requests) == seed_count
        facts.clear()
        question = comms.messaging.send(
            "questioner", "#team", "ROUNDTRIP_QUESTION" if broadcast else "@answerer ROUNDTRIP_QUESTION"
        ).message
        if broadcast:
            from agent_comms.coordination.coordinator import Coordination
            from agent_comms.coordination.tables.assignments import WakeAssignment

            await until(lambda: len(read_history(comms, "#team")) == 3,
                        "Both independent native replies published")
            replies = read_history(comms, "#team")[1:]
            assert {row.sender for row in replies} == {"answerer", "answerer2"}
            assert all(row.body == "ROUNDTRIP_NATIVE_REPLY" for row in replies)
            assert len({row.message_id for row in replies}) == 2
            assert parallel_triage.is_set() and request_times[1] - request_times[0] < 5

            def settled():
                with Coordination(str(comms.root / "coordination.sqlite3")) as store:
                    with store.session.read():
                        rows = WakeAssignment.select(store.session._connection)
                        return len(rows) == 6 and all(not row.lifecycle.successors() for row in rows)

            await until(settled, "Original and every peer-reply claim settled")
            with sqlite3.connect(comms.root / "coordination.sqlite3") as db:
                rows = db.execute("SELECT input_id, session_file, session_entry_id FROM native_runtime_input").fetchall()
            assert 7 <= len(rows) <= 8 and all(row[2] for row in rows)
            assert len({row[0] for row in rows}) == len(rows)
            assert len({row[1] for row in rows}) == 3
            await asyncio.sleep(1.2)
            assert 7 <= len(requests) <= 8 and not failures
            assert len(read_history(comms, "#team")) == 3
            # The real request reader owns every timing sample. They must
            # survive independently of registry phase changes and publication.
            observations = [json.loads(line)
                            for path in (comms.root / "diagnostics").glob("*.requests.jsonl")
                            for line in path.read_text().splitlines()]
            native = [row for row in observations if "native" in row]
            # Samples group by their own request. Which input a request carries
            # is owned by its committed context, never copied into its timing.
            requests_observed = {}
            for row in native:
                requests_observed.setdefault(row["native"]["requestId"], []).append(row)
            assert sorted(group[0]["turn"]["identity"]["incarnation"]["name"]
                          for group in requests_observed.values()) == sorted(
                row["owner"] for row in request_inputs)
            for samples in requests_observed.values():
                assert {"preparing", "dispatch", "first_event", "finished"} <= {
                    row["native"]["stage"] for row in samples
                }
                assert len({json.dumps(row["turn"], sort_keys=True) for row in samples}) == 1
                assert len({tuple(row["native_process"].items()) for row in samples}) == 1
            for original in request_inputs:
                acquisitions = [row["acquisition"] for row in observations
                                if row.get("input_id") == original["input_id"]
                                and "acquisition" in row]
                assert len(acquisitions) == 1
                selection = acquisitions[0]["operations"]["native_launch_selection"]
                # Each original input owns its acquisition counters
                # (PrivateSendClaim.reserve, diagnostics.py: "The original input
                # owns these counters, not the recipient's cursor lifetime"), so
                # each records exactly one launch selection of its own.
                assert selection["count"] == 1 and selection["total_ns"] > 0
            return
        await until(lambda: len(requests) >= seed_count + 1, "B actual native request")
        await until(
            lambda: len(read_history(comms, "#team")) >= 2, "B published actual reply"
        )
        reply = read_history(comms, "#team")[-1]
        assert reply.sender == "answerer" and reply.body == "ROUNDTRIP_NATIVE_REPLY"
        # No user prompt, explicit inbox drain, participant insertion, or selected claim seeding.
        await until(lambda: len(requests) == seed_count + 2 + reject_triage, "A automatically observed native reply")
        users = [item for item in requests[seed_count + 1]["messages"] if item["role"] == "user"]
        assert reply.body in json.dumps(users[-1]["content"])
        # The same response remains available through canonical natural-turn awareness.
        # Reading this projection proves neither model delivery nor ACK; native delivery
        # above must have happened automatically before inspecting pointers.
        owner = comms.registry.require("questioner")
        received = comms.bus.bus.received(owner.incarnation.lookup)
        assert reply.reference in [record.reference for record in received]

        def selected_turn_finished():
            states = [fact.state for fact in facts if isinstance(fact, TurnChangedUpdate)]
            return any(
                not bool(state.active.items_with(Executing, state.active))
                and state.finished != NoTurnRecord()
                for state in states
            )

        await until(selected_turn_finished, "Selected turn end published to the open session")
        await until(
            lambda: any(
                isinstance(fact, CursorAdvancedUpdate)
                and isinstance(fact.envelope.observation, VerifiedCursorObservation)
                and fact.envelope.observation.cursor.injected_seq == reply.seq
                for fact in facts
            ),
            "A ACP feedback proves exact reply injection",
        )
        with sqlite3.connect(comms.root / "coordination.sqlite3") as db:
            rows = db.execute(
                "SELECT input_id, session_file, session_entry_id FROM native_runtime_input"
            ).fetchall()
        delivered = [
            fact.envelope.observation.cursor
            for fact in facts
            if isinstance(fact, CursorAdvancedUpdate)
            if isinstance(fact.envelope.observation, VerifiedCursorObservation)
            if fact.envelope.observation.cursor.injected_seq == reply.seq
        ]
        # A rejected result adds a non-waking alert to the canonical source
        # prefix; injection still names the exact original reply.
        assert delivered[-1].covered_seq == reply.seq + reject_triage
        assert delivered[-1].reference_stage is TriageNativeExecution
        assert delivered[-1].reference.require_recorded().input_id in {row[0] for row in rows}
        # A rejected triage adds its one replacement input for the same reply.
        assert len(rows) == 2 + reject_triage and all(row[2] for row in rows)
        assert len({row[0] for row in rows}) == 2 + reject_triage
        assert len({row[1] for row in rows}) == 2  # Two actual native owners/children.
        await asyncio.sleep(1.2)  # Beyond the watcher fallback interval; no recursive wake/replay.
        assert len(requests) == seed_count + 2 + reject_triage and not failures
        await until(
            lambda: len(read_history(comms, "#team")) == 2 + reject_triage,
            "Canonical reply and any rejected-result alert published",
        )
        if reject_triage:
            from agent_comms.coordination.assignment_states import FailedAssignment
            from agent_comms.coordination.coordinator import Coordination
            from agent_comms.execution.historical_native_inputs import read_historical_native_inputs

            with Coordination(str(comms.root / "coordination.sqlite3")) as store:
                rejected = read_historical_native_inputs(
                    store,
                    wire_root_id=root_id,
                    recipient_lookup=owner.incarnation.lookup,
                    source_seq=reply.seq,
                    source_reads=source_reads,
                )
                assert len(rejected) == 1 and rejected[0].proves_triage_source(rejected)
                claim = store.assignments.get(rejected[0].assignment_id)
                assert type(claim.lifecycle) is FailedAssignment
                rejected_input = rejected[0].input_id
            body = read_history(comms, "#team")[-1].body
            assert "invalid triage decision" in body
            # The terminal names what actually arrived and what is accepted, so the reader
            # can send a valid decision instead of reading the session file to find out.
            assert "Received: 'ignore'" in body
            assert "IGNORE" in body and "FULL" in body
            fresh = comms.messaging.send("answerer", "#team", "CONTINUITY_FRESH_SOURCE").message
            await until(lambda: len(requests) == 4, "Fresh channel source authorized without retrying rejected input")
            await until(
                lambda: any(isinstance(fact, CursorAdvancedUpdate)
                            and isinstance(fact.envelope.observation, VerifiedCursorObservation)
                            and fact.envelope.observation.cursor.injected_seq == fresh.seq
                            for fact in facts),
                "ACP proves fresh source after rejected triage",
            )
            async with asyncio.timeout(35):
                answer = await attachment.prompt(
                    session_id="questioner",
                    prompt=[TextContentBlock(type="text", text="CONTINUITY_HUMAN_INPUT")],
                )
            assert answer.stop_reason == "end_turn" and len(requests) == 5
            assert "CONTINUITY_HUMAN_INPUT" in json.dumps(requests[-1])
            with sqlite3.connect(comms.root / "coordination.sqlite3") as db:
                assert db.execute("SELECT count(*) FROM native_runtime_input WHERE input_id=?",
                                  (rejected_input,)).fetchone() == (1,)
                assert db.execute("SELECT count(*) FROM native_runtime_input WHERE session_id IS NULL").fetchone() == (0,)
        if restart_after_reply:
            # Continue the same real owner/ACP/native journey from saved state.
            await until(
                lambda: all(not comms.registry.require(name).executing for name in projects),
                "Both native turns released before guarded restart",
            )
            before = comms.registry.snapshot()
            saved = {
                name: Path(before.threads[name].runtime.read_key).read_bytes() for name in projects
            }
            await attachment.shutdown()
            restart = OwnerRestartRequest(OwnersNamed(tuple(projects)), launch_runtime=runtime)
            await asyncio.to_thread(PreserveOwnerRuntime().restart, comms.owners, restart)
            after = comms.registry.snapshot()
            for name in projects:
                old, current = before.threads[name], after.threads[name]
                assert current.incarnation == old.incarnation
                assert current.process_identity != old.process_identity
                assert after.claim_generation(name) > before.claim_generation(name)
                assert current.session_file == old.session_file
                assert Path(current.runtime.read_key).read_bytes() == saved[name]
            assert len(requests) == seed_count + 2, "Restart replayed saved input"
            attachment = CommsClient(
                comms, auto_wake=True
            )
            attachment.on_connect(Client())
            await attachment.load_session(cwd=str(projects["questioner"]), session_id="questioner")
            async with asyncio.timeout(35):
                answer = await attachment.prompt(
                    session_id="questioner",
                    prompt=[TextContentBlock(type="text", text="EXPLICIT_POST_RESTART_INPUT")],
                )
            assert answer.stop_reason == "end_turn"
            assert len(requests) == seed_count + 3
            assert not failures, failures
            entries = [json.loads(line) for line in Path(after.threads["questioner"].runtime.read_key).read_text().splitlines()]
            inputs = [row['message'] for row in entries if row['type'] == 'message' and row['message']['role'] == 'user']
            assert sum('EXPLICIT_POST_RESTART_INPUT' in json.dumps(row['content']) for row in inputs) == 1
            assert Path(after.threads["questioner"].runtime.read_key).read_bytes().startswith(saved['questioner'])
    finally:
        await attachment.shutdown()
        try:
            await asyncio.to_thread(comms.owners.stop, *projects)
        finally:
            server.shutdown()
            server.server_close()
            serving.join(timeout=2)
        assert all(not comms.registry.require(name).process_alive for name in projects)


