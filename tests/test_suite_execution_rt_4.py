from agent_comms.registry.thread_identity import UserThreadRole
from agent_comms.execution.native_records import CompleteNativeRecord
"""Consolidated execution behavioral regression suite (14 modules, 55 tests)."""

from agent_comms.execution.native_startup import (
    MeasuredSessionLoad,
    NativeStartupPolicy,
    UnmeasuredSessionLoad,
)
import json
from dataclasses import fields, replace
from pathlib import Path
import pytest
from agent_comms.execution.native_entries import (
    MessageEntry,
    NativeEntry,
    UnknownEntry,
)
from agent_comms.execution.pi_payloads import UserMessage
from agent_comms.execution.transcript_routes import TranscriptProjection
from agent_comms.execution.native_input_proof import NativeContextProof
from agent_comms.execution.native_session_reopen import PiSessionId
from agent_comms.execution.native_transcript import NativeTranscript
from agent_comms.execution.turn_item import (
    FreshNativeId,
    NativeItemId,
)
from python_introspect.nominal.field_codec import FieldCodec, MalformedRecord
from agent_comms.nominal.field_codec import InputId, ToolCallId
from agent_comms.transcript.transcript_events import (
    AssistantTranscript,
    NoticeTranscript,
    ThinkingTranscript,
    ToolEndTranscript,
    ToolStartTranscript,
    TranscriptEvent,
    UserTranscript,
)
from conftest import transcript_records
import asyncio
import os
import signal
from functools import partial
from agent_comms.coordination.errors import ReloadRequired
from agent_comms.errors import RelationViolationError
from agent_comms.execution.input_attempt import UnobservedInputDeliveryScope
from agent_comms.execution.input_disposition import InputDispositions
from agent_comms.execution.input_key import BusInputKey
from agent_comms.installer.active_route import LocalRoute
from agent_comms.messaging.owner_scoped_read import (
    OwnerScopedRead,
)
from agent_comms.messaging.message_reference import MessageReference
from agent_comms.messaging.notification_reads import LiveNotificationRead
from agent_comms.nominal.field_codec import MessageId
from agent_comms.planning.goals import NoGoal
from agent_comms.projects.checkouts import Checkout
from agent_comms.registry.thread_identity import RecordedThreadIncarnation
from agent_comms.registry.threads import ExternalThread, NativeThread
from agent_comms.transport.serving.owned_read import OwnerLiveRead
from agent_comms.transport.owner_connection import OwnerIdentityChangedError
from agent_comms.transport.tools.reads import InputDeliveryRead, OwnerGoalRead
from agent_comms.ui_model.observation import (
    ObservationProcess,
    ObserverDied,
    ReadNotifications,
    ReadOwnerOperation,
    StopSidebar,
)
from agent_comms.ui_model.observation_service import LocalRouteObservation
from owner_socket_fixture import declare_owner
import shlex
import subprocess
import sys
from agent_comms.execution.child_outcome import ExitedOutcome
from python_introspect.nominal.field_codec import FieldCodec
from agent_comms.planning.order_checks import CountCheckResult, OrderCheck
from agent_comms.projects.work_branches import WorkBranches
from agent_comms.team.order import CheckRequest
from agent_comms_hooks.shell_commands import ShellCommand
from process_tree_fixture import TREE, identities
from contextlib import AsyncExitStack, ExitStack
from dataclasses import replace
from agent_comms.execution.acp import CommsAgent
from agent_comms.execution.backend import TurnSession
from agent_comms.execution.channel_coding_tools import OrdinaryGoalRule
from agent_comms.execution.process_platform import ProcessIdentity
from agent_comms.execution.controller import NO_CONTROLLER
from agent_comms.execution.owned_send import OwnedSend
from agent_comms.execution.owned_turn import OwnedTurn
from agent_comms.execution.queued_input import InitialInput, QueuedInput
from agent_comms.execution.reservation_rules import ReservationViolationError
from agent_comms.execution.turn_inbox import InputContent
from agent_comms.execution.turn_input_source import NoTurnAcceptance
from agent_comms.nominal.field_codec import AcpSessionId, InputId, OrderId
from agent_comms.planning.goal_actions import (
    BlockedGoalAction,
    ClearGoalAction,
    OwnerInvocable,
    PausedGoalAction,
    SetGoalAction,
)
from agent_comms.planning.order_goal_actions import (
    CreateProblemGoalAction,
    OrderGoalAction,
)
from agent_comms.planning.goal_states import ActiveGoal
from agent_comms.projects.repository_name import RepositoryName
from agent_comms.registry.threads import NativeThread
from agent_comms.storage.recorded_time import RecordedEventTime
from compaction_loopback import LoopbackProvider
from conftest import answer_rules, declare_team, installed_comms
from native_backend_fixture import native_backend_fixture, wait_for
from source_revision_fixture import SourceRepository
from test_todos import order
from asked_person_fixture import empty_owner_ready, run_permission_question
from agent_comms.coordination.errors import Refused
from agent_comms.errors import StaleAttemptError, UnresolvedAttemptError
from agent_comms.execution.owner_protocol import (
    ClientLine,
    OwnerAnnouncement,
    OwnerFailure,
    OwnerLine,
    OwnerQuestion,
    OwnerReady,
    OwnerResult,
    OwnerRpcError,
    OwnerUpdate,
)
from agent_comms.nominal.field_codec import GoalId
from agent_comms.planning.goal_attempts import ReservationConflictError
from agent_comms.planning.goal_ledger import MissingGoalGenerationError, StorageUncertainError
from agent_comms.execution.questions import (
    AllowOnceOption,
    FilledAnswer,
    FormQuestion,
    PermissionOptionId,
    PermissionQuestion,
    QuestionOption,
    SelectedAnswer,
    TextField,
)
from agent_comms.transport.runtime_server import ClientAnswer
from agent_comms.execution.worker import OWNER_NICENESS
import time
from agent_comms.comms import wire
from agent_comms.execution.process_identity import NoProcess
from agent_comms.execution.launch_runtime import RestoredRuntime
from agent_comms.execution.owner_cutover import PreserveOwnerRuntime
from agent_comms.execution.owner_lifecycle import OwnerLifecycle, OwnerRestartSelection
from agent_comms.execution.owner_restart import (
    FencedOwnerBatch,
    OwnerRestartRequest,
    StoppedOwnerFailure,
)
from agent_comms.execution.pi_vocabulary import OffThinkingLevel
from agent_comms.execution.restart_scope import OwnersNamed
from agent_comms.registry.owner_release import NoRelease
from agent_comms.registry.thread_model import DeclaredModel
from agent_comms.storage.store_files import ExclusiveLock, StoreLockContention, _store_lock
from bus_record_fixture import configure_local_native, prepare_native_comms, start_source_owner
from agent_comms.execution.launch_runtime import (
    LaunchRuntime,
    RestartEnvironment,
    SetVariable,
    UnsetVariable,
)
from agent_comms.execution.native_arguments import ConfiguredBinary, InheritedArguments
from agent_comms.execution.owner_lifecycle import OwnerRestartSelection
from agent_comms.execution.owner_restart import OwnerRestartHandoff, RetiredOwnerLaunch
from agent_comms.registry.owner_release import (
    OwnerReleaseEvidence,
    ProcessExitedOwnerCompletion,
    SessionRetiredOwnerCompletion,
)
from agent_comms.registry.registry_document import RegistryDocument, RegistrySnapshot
from agent_comms.registry.thread_identity import (
    GenerationCounter,
    OwnerIdentity,
)
from agent_comms.registry.registry_document import ThreadRows
from agent_comms.registry.thread_status import StoppedThreadStatus
from agent_comms.transport.owner_requests import RetainedOwnerLaunch
from agent_comms.projects.checkout_allocations import StorageRule
from agent_comms.transport.owner_connection import OwnerConnection
from agent_comms.execution.acp_failure import ACPFailure
from agent_comms.execution.input_attempt import (
    BoundUnknownInput,
    NotSentInput,
    ReservedInput,
    SentInput,
)
from agent_comms.execution.input_disposition import InputDispositions, InputDocument
from agent_comms.execution.input_key import AcpInputKey
from agent_comms.execution.turn_failure import (
    InputIdUnavailable,
    NativePreflightExit,
    NativePreflightTimeout,
    PromptSendFailed,
)
from agent_comms.execution.backend import TurnOutput
from agent_comms.nominal.field_codec import InputId, TurnId
from stored_inputs import stored_inputs
import sqlite3
import threading
from contextlib import AsyncExitStack
import agent_comms.execution.agent_events as events
from agent_comms.coordination.coordinator import Coordination
from agent_comms.coordination.database import ReadableStore
from agent_comms.coordination.errors import StaleFence
from agent_comms.execution.queued_input import DeliveredInput
from agent_comms.execution.turn_phase import CancellingPhase
from agent_comms.messaging.messages import AlertKind, ConversationRole, InfoKind, Message, NoticeRole
from agent_comms.storage.file_observation import FileRevision
from bus_history import read_history
from conftest import publish_initial
from delivery_owner_fixture import qualified_owner_launch, start_headless_owner
from test_acp_private_nk_delivery import _session
from test_coordinated_runtime import _root, tmp_path  # noqa: F401
import socket
from agent_comms.execution.build_observation import FileIdentity
from agent_comms.execution.child_process import Platform
from agent_comms.storage.private_path import (
    PrivateDirectoryRole,
    PrivateFileRole,
    PrivateSocketRole,
    TrustedAncestorRole,
)
from agent_comms.registry.registration import Registration
from agent_comms.storage.locked_store import RegistryFile


# --- test_native_startup.py ---

def test_readiness_wait_grows_with_session_size_up_to_the_cap():
    policy = NativeStartupPolicy()
    base, step = policy.readiness_seconds, policy.readiness_step_bytes

    def wait(load, base_seconds=base):
        return policy.readiness_timeout(load, base_seconds=base_seconds)

    for small in (UnmeasuredSessionLoad(), MeasuredSessionLoad(0), MeasuredSessionLoad(step)):
        assert wait(small) == base
    assert wait(MeasuredSessionLoad(step + 1)) == base + policy.readiness_step_seconds
    assert wait(MeasuredSessionLoad(1024 * step)) == policy.readiness_max_seconds
    below_cap = MeasuredSessionLoad(3 * step)
    assert wait(below_cap, base_seconds=0.05) == wait(below_cap) - base + 0.05


# --- test_native_transcript.py ---

STAMPED = 1790812800.0  # "2026-10-01T00:00:00.000Z", the time every fixture row records


def encoded(value):
    return json.dumps(value).encode() + b"\n"


def test_native_discriminator_is_separate_from_normalized_family_codec():
    entry = NativeEntry.read(
        encoded(
            {
                "type": "message", "timestamp": "2026-10-01T00:00:00.000Z",
                "id": "input",
                "message": {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "look"},
                        {"type": "image", "data": "aGVsbG8=", "mimeType": "image/png"},
                    ],
                },
            }
        )
    )
    assert isinstance(entry, MessageEntry) and isinstance(entry.message, UserMessage)
    normalized = FieldCodec.encode(entry)
    assert normalized["kind"] == "message" and normalized["message"]["kind"] == "user"
    assert "type" not in normalized and "role" not in normalized["message"]
    # The entry was read from its own bytes, so its record starts at offset 0; its two
    # parts share that position and are told apart by their ordinal in the record.
    assert entry.events(TranscriptProjection(position=0)) == [
        transcript_records.event(UserTranscript, "look", position=0),
        replace(transcript_records.event(UserTranscript, "[Image attachment: image/png]", position=0), ordinal=1),
    ]
    assert entry.message.parts[1].data == "aGVsbG8="


def test_unknown_and_partial_entries_keep_byte_boundaries(tmp_path):
    path = tmp_path / "session.jsonl"
    extension = {"type": "plugin-note", "timestamp": "2026-10-01T00:00:00.000Z", "custom": {"future": True}}
    path.write_bytes(
        encoded(extension)
        + encoded({"type": "message", "timestamp": "2026-10-01T00:00:00.000Z", "message": {"role": "assistant", "content": [{"type": "text", "text": "valid"}]}})
        + b'{"type":"message","message":'
    )
    reader = NativeTranscript(path)
    forward = list(reader.forward(0, path.stat().st_size))
    reverse = list(reader.reverse(path.stat().st_size))
    assert len(forward) == 3
    assert forward == list(reversed(reverse))
    assert isinstance(forward[0].entry, UnknownEntry) and forward[0].entry.payload == extension
    assert forward[0].events == []
    assert forward[1].events == [transcript_records.event(AssistantTranscript, "valid", position=forward[1].start)]
    assert forward[-1].entry is None and not isinstance(forward[-1], CompleteNativeRecord)
    assert forward[0].start == 0 and forward[-1].end == path.stat().st_size


@pytest.mark.parametrize("raw, error", [
    (encoded({"type": "message", "timestamp": "2026-10-01T00:00:00.000Z", "message": {"role": "assistant", "content": 42}}),
     ValueError),
    (b'{"type":"message"\n', MalformedRecord),
])
@pytest.mark.parametrize("read", [
    lambda reader, size: reader.forward(0, size),
    lambda reader, size: reader.reverse(size),
    lambda reader, size: reader.tail(),
], ids=["forward", "reverse", "tail"])
def test_corrupt_complete_entries_raise_in_every_read_direction(tmp_path, raw, error, read):
    path = tmp_path / "corrupt.jsonl"
    path.write_bytes(raw)
    with pytest.raises(error):
        tuple(read(NativeTranscript(path), path.stat().st_size))


@pytest.mark.parametrize(
    "event",
    [
        # Codec data: a byte offset and a provider item ID are both recorded positions.
        transcript_records.event(AssistantTranscript, "answer", position=0),
        transcript_records.event(ThinkingTranscript, "reason", position=512),
        transcript_records.event(NoticeTranscript, "compacted", position=NativeItemId("item-1")),
        transcript_records.event(ToolStartTranscript, position=1024, tool_call_id=ToolCallId("a"), tool_name="read", raw_input={"path": "x"}),
        transcript_records.event(ToolEndTranscript, position=1024, tool_call_id=ToolCallId("a"), tool_name="read", text="contents", ok=False),
    ],
)
def test_snapshot_family_roundtrip_has_only_owned_fields(event):
    payload = FieldCodec.encode(event)
    assert FieldCodec.decode(TranscriptEvent, payload) == event
    assert set(payload) <= {"kind", *(f.name for f in fields(event))}


def test_large_record_retained_in_tail_and_both_page_directions(tmp_path):
    path = tmp_path / "large.jsonl"
    bodies = ["before", "λ" * (300 * 1024), "after"]
    path.write_bytes(
        b"".join(
            encoded({"type": "message", "timestamp": "2026-10-01T00:00:00.000Z", "message": {"role": "assistant", "content": [{"type": "text", "text": body}]}})
            for body in bodies
        )
    )
    transcript = NativeTranscript(path)
    size = path.stat().st_size
    forward = list(transcript.forward(0, size))
    assert list(transcript.reverse(size)) == list(reversed(forward))
    assert list(transcript.tail()) == [record.entry for record in reversed(forward)]
    assert list(transcript.tail(max_bytes=size)) == list(transcript.tail())
    # The caller-requested byte window remains a view limit, not a record quota.
    assert list(transcript.tail(max_bytes=512)) == [forward[-1].entry]


@pytest.mark.parametrize(('stop_reason', 'body', 'parent', 'next_input', 'complete', 'answered'), (
    ('stop', 'A committed final', 'opening-input', False, True, True),
    ('toolUse', 'Before a tool', 'opening-input', False, True, False),
    ('aborted', 'Interrupted output', 'opening-input', False, True, False),
    ('error', 'Failed output', 'opening-input', False, True, False),
    ('stop', '', 'opening-input', False, True, False),
    ('stop', 'Another branch', 'older-input', False, True, False),
    ('stop', 'Another turn', 'next-input', True, True, False),
    ('stop', 'An unfinished record', 'opening-input', False, False, False),
))
def test_native_final_stays_inside_its_proved_input_and_ancestry(
    tmp_path: Path, stop_reason: str, body: str, parent: str, next_input: bool, complete: bool, answered: bool,
) -> None:
    path = tmp_path / 'answer.jsonl'
    session_id = PiSessionId.fresh()
    input_id = InputId.mint()
    prefix = encoded(dict(type='session', version=3, id=session_id, cwd=str(tmp_path),
                          timestamp='2026-10-01T00:00:00.000Z'))
    # Neither the forward answer read nor its bounded ancestry walk may decode old history.
    prefix += b'{an unrelated older row that is outside this input}\n'
    opening = encoded(dict(type='message', id='opening-input', parentId='older-input',
        timestamp='2026-10-01T00:00:00.000Z', message=dict(role='user', content='The opening question',
            inputId=input_id, inputDigest='b' * 64)))
    following = encoded(dict(type='message', id='next-input', parentId='opening-input',
        timestamp='2026-10-01T00:00:00.000Z', message=dict(role='user', content='A different question')))
    final = encoded(dict(type='message', id='answer', parentId=parent,
        timestamp='2026-10-01T00:00:00.000Z', message=dict(role='assistant',
            content=[dict(type='text', text=body)], stopReason=stop_reason)))
    path.write_bytes(prefix + opening + (following if next_input else b'') +
                     (final if complete else final.removesuffix(b'\n')))
    context = NativeContextProof(input_id=input_id, session_id=session_id,
        session_entry_id=FreshNativeId('opening-input'), request_generation=1, llm_context_digest='a' * 64,
        committed_at_ms=1761699600000, session_file=path, session_entry_start=len(prefix))
    assert NativeTranscript(path).completed_input(context) is answered


# --- test_observer_death.py ---

def owner_reads(family: type[OwnerScopedRead] = OwnerScopedRead):
    """The declared read family supplies the UI operations covered by each contract."""
    return tuple(
        pytest.param(partial(ReadOwnerOperation, operation=operation()), id=operation.declared_name)
        for operation in family.members_with(family)
    )


def empty_window(root) -> ReadNotifications:
    return ReadNotifications(str(root), LiveNotificationRead(()))


async def test_a_killed_observer_is_reported_once_with_its_signal_and_fails_awaited_reads(comms, durable_home):
    async with LocalRouteObservation.awaited(comms.route) as process:
        async with asyncio.timeout(30):
            assert (await process.read(empty_window(comms.root))).outcomes == {}  # the service runs
        child = process.peer.process.pid
        os.kill(child, signal.SIGSTOP)  # the read below stays unanswered until the child dies
        waiting = asyncio.ensure_future(process.read(empty_window(comms.root)))
        try:
            async with asyncio.timeout(30):
                _, stopped = await asyncio.to_thread(os.waitpid, child, os.WUNTRACED)
            assert os.WIFSTOPPED(stopped)
            await asyncio.sleep(0)
            assert len(process.reads) == 1 and not waiting.done()
            os.kill(child, signal.SIGKILL)
            with pytest.raises(ObserverDied) as died:
                async with asyncio.timeout(30):
                    await waiting
        finally:
            if process.peer.process.exitcode is None:
                os.kill(child, signal.SIGKILL)
            waiting.cancel()
            await asyncio.gather(waiting, return_exceptions=True)
        assert died.value.process.pid == child and died.value.process.exitcode == -signal.SIGKILL
        with pytest.raises(ObserverDied) as stopping:
            process.request(StopSidebar())  # what a closing view sends
        assert stopping.value is died.value
        with pytest.raises(ObserverDied) as later:
            await process.read(empty_window(comms.root))
        assert later.value is died.value


async def test_a_mismatched_notification_reference_is_left_out_and_the_observer_lives(comms, durable_home):
    async with LocalRouteObservation.awaited(comms.route) as process:
        # A reference whose record is another message is left out of the read (376ef3457).
        mismatched = await process.read(ReadNotifications(str(comms.root), LiveNotificationRead(
            (MessageReference(1, MessageId.mint("not-the-original")),)
        )))
        assert mismatched.outcomes == {}
        assert (await process.read(empty_window(comms.root))).outcomes == {}


@pytest.mark.parametrize("read_type", owner_reads(OwnerLiveRead))
async def test_unavailable_live_owner_reads_preserve_the_observer(comms, durable_home, read_type):
    owner = NativeThread("read-subject", frozenset(), Checkout(comms.root.parent))
    comms.registry.declare(owner)
    async with LocalRouteObservation.awaited(comms.route) as process:
        with pytest.raises(RelationViolationError):
            await process.read(read_type(str(comms.root), owner.incarnation))
        assert (await process.read(empty_window(comms.root))).outcomes == {}
        assert process.peer.process.is_alive()
        process.status.raise_if_failed()


@pytest.mark.parametrize("read_type", owner_reads())
async def test_an_unregistered_owner_cannot_supply_a_held_read_incarnation(comms, durable_home, read_type):
    owner = NativeThread("read-subject", frozenset(), Checkout(comms.root.parent))
    async with LocalRouteObservation.awaited(comms.route) as process:
        with pytest.raises(OwnerIdentityChangedError):
            await process.read(read_type(str(comms.root), owner.incarnation))
        assert (await process.read(empty_window(comms.root))).outcomes == {}
        assert process.peer.process.is_alive()
        process.status.raise_if_failed()


@pytest.mark.parametrize("execution", [NativeThread, ExternalThread])
async def test_retained_delivery_reads_preserve_the_observer_without_a_native_queue(
    comms, durable_home, execution,
):
    owner = execution("read-subject", frozenset(), Checkout(comms.root.parent))
    comms.registry.declare(owner)
    ledger = InputDispositions(comms.root)
    key = BusInputKey(1)
    ledger.record(key, seq=1, owner=owner.name, claim_scope=1, target=owner.name, text="Unconfirmed")
    original = ledger.path.read_bytes()
    async with LocalRouteObservation.awaited(comms.route) as process:
        result = await process.read(ReadOwnerOperation(
            str(comms.root), owner.incarnation, InputDeliveryRead(),
        ))
        assert result.current_scope is UnobservedInputDeliveryScope
        assert [row.input_id for row in result.inputs] == [key]
        assert ledger.path.read_bytes() == original
        assert (await process.read(empty_window(comms.root))).outcomes == {}
        assert process.peer.process.is_alive()
        process.status.raise_if_failed()


@pytest.mark.parametrize("read_type", owner_reads())
@pytest.mark.parametrize("other_root", [False, True])
async def test_stale_owner_reads_preserve_the_observer(comms, durable_home, read_type, other_root):
    owner = NativeThread("read-subject", frozenset(), Checkout(comms.root.parent))
    comms.registry.declare(owner)
    root = str(comms.root.parent / "another-wire") if other_root else str(comms.root)
    identity = owner.incarnation if other_root else RecordedThreadIncarnation(owner.name, 1.0)
    async with LocalRouteObservation.awaited(comms.route) as process:
        with pytest.raises(ReloadRequired if other_root else OwnerIdentityChangedError):
            await process.read(read_type(root, identity))
        assert (await process.read(empty_window(comms.root))).outcomes == {}
        assert process.peer.process.is_alive()
        process.status.raise_if_failed()


async def test_external_owner_goal_read_answers_from_bus_without_waiting_for_a_socket(
    comms, durable_home, runtime_processes,
):
    """An external bridge has a live process and no runtime socket: OwnerGoalRead answers
    the bus-held goal snapshot immediately instead of waiting for a native runtime socket."""
    owner = declare_owner(comms, "external-owner", runtime_processes[0].identity, ExternalThread)
    async with LocalRouteObservation.awaited(comms.route) as process:
        async with asyncio.timeout(30):
            reply = await process.read(ReadOwnerOperation(
                str(comms.root), owner.incarnation, OwnerGoalRead(),
            ))
        assert reply.goal == NoGoal()
        assert reply.meta.batch.updates == ()
        assert (await process.read(empty_window(comms.root))).outcomes == {}
        assert process.peer.process.is_alive()
        process.status.raise_if_failed()


async def test_an_observer_that_failed_is_reported_with_its_own_traceback_and_exit_status(tmp_path, durable_home):
    not_a_wire = tmp_path / "not-a-wire"
    not_a_wire.write_text("")
    async with LocalRouteObservation.awaited(LocalRoute(not_a_wire)) as process:
        with pytest.raises(ObserverDied) as died:
            async with asyncio.timeout(30):
                await process.read(empty_window(not_a_wire))
    assert died.value.process.exitcode == 1
    assert "Traceback" in died.value.error and "serve" in died.value.error
    assert died.value.error in str(died.value)


# --- test_order_check_writes.py ---

@pytest.mark.parametrize('command', ['git checkout main', 'git -C /repo switch work',
                                   'true && git checkout HEAD',
                                   'echo first\ngit checkout main',
                                   'echo first\n\ngit switch main'])
def test_saved_checks_decode_but_new_checks_refuse_revision_selection(command):
    saved = OrderCheck(Path('.'), command)
    assert FieldCodec.decode(OrderCheck, FieldCodec.encode(saved)) == saved
    with pytest.raises(ValueError):
        saved.require_writable()
    with pytest.raises(ValueError):
        CheckRequest.parse(f'. :: {command} -> 0')


def test_multiline_checks_keep_quoted_newlines_and_command_boundaries():
    command = "printf 'first\\nsecond'\n\ngrep -c obsolete owner.py"
    check = CheckRequest.parse(f'. :: {command} -> 0')
    assert check is not None and check.command == command
    assert [simple.words for simple in ShellCommand.split(command)] == [
        ('printf', 'first\\nsecond'), ('grep', '-c', 'obsolete', 'owner.py'),
    ]


@pytest.mark.parametrize('command', [
    'pytest tests/test_todos.py',
    'py.test tests/test_todos.py',
    '/venv/bin/pytest tests/test_todos.py',
    'python -m pytest tests/test_todos.py',
    'python3.14 -m pytest tests/test_todos.py',
    'timeout 300 bash -c "python -m pytest tests/test_todos.py"',
])
def test_saved_pytest_checks_decode_but_cannot_run(command, tmp_path):
    saved = OrderCheck(tmp_path, command)
    assert FieldCodec.decode(OrderCheck, FieldCodec.encode(saved)) == saved
    with pytest.raises(ValueError, match='integrator'):
        saved.require_writable()
    with pytest.raises(ValueError, match='integrator'):
        saved.run_at('HEAD', tmp_path, tmp_path / 'checkouts')
    assert not (tmp_path / 'checkouts').exists()


@pytest.mark.parametrize('command,expected', [('grep -c . owner.py', 3), ('printf missing', 0)])
def test_acceptance_refuses_passing_and_unmeasurable_checks(source_repository, tmp_path, command, expected):
    check = OrderCheck(source_repository.checkout, command, CountCheckResult(expected))
    with pytest.raises(ValueError):
        check.require_acceptance(WorkBranches.main, tmp_path / 'checks')
    assert not tuple((tmp_path / 'checks').iterdir())


@pytest.mark.parametrize('parent_exits', (False, True))
def test_check_retires_real_descendants_before_checkout_retirement(
        source_repository, tmp_path, monkeypatch, parent_exits):
    acknowledgement = tmp_path / 'check-tree.json'
    # The grandchild keeps its own pipe, never the check's captured error stream.
    program = TREE.replace('stdout=subprocess.PIPE)',
                           'stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)')
    if parent_exits:
        program = program.replace('time.sleep(60)\n', 'sys.exit(0)\n')
    command = shlex.join((sys.executable, '-c', program, str(acknowledgement)))
    check = OrderCheck(source_repository.checkout, command)
    monkeypatch.setattr(OrderCheck, 'timeout', 5)
    checkouts = tmp_path / 'checkouts'
    try:
        if parent_exits:
            result = check.run_at(source_repository.main_commit, source_repository.checkout, checkouts)
            assert result.outcome == ExitedOutcome(0) and result.stdout == b'tree ready\n'
        else:
            with pytest.raises(subprocess.TimeoutExpired):
                check.run_at(source_repository.main_commit, source_repository.checkout, checkouts)
        assert acknowledgement.is_file(), 'The real process tree must have started.'
        assert all(not member.alive() for member in identities(acknowledgement))
        assert not tuple(checkouts.iterdir())
    finally:
        # Baseline failures must not leave their unowned grandchildren on the host.
        if acknowledgement.exists():
            for member in identities(acknowledgement):
                if member.alive():
                    try:
                        member.signal(signal.SIGKILL)
                    except ProcessLookupError:
                        pass


def test_check_uses_configured_persistent_checkout_and_retains_real_result(source_repository, tmp_path):
    checkout_base = tmp_path / "persistent-checkouts"
    marker = tmp_path / "observed-checkouts"
    checkout = source_repository.checkout
    check = OrderCheck(checkout, f'pwd >> "{marker}"; echo 0', CountCheckResult(0))
    commit = source_repository.main_commit
    first = check.at(commit, checkout, checkout_base)
    assert check.at(commit, checkout, checkout_base) == first
    (actual,) = marker.read_text().splitlines()
    assert actual.startswith(str(checkout_base) + "/order-check-")
    assert not tuple(checkout_base.iterdir())
    assert len(check.recorded(commit, checkout)) == 1


# --- test_owned_turn_goal_replacement.py ---

class FollowingReadProvider(LoopbackProvider):
    """The second actual model request exercises the following input's read grant."""

    def response_chunks(self):
        if self.posts == 2:
            self.tool_call = ('read', {'path': 'probe.txt'})
        yield from super().response_chunks()


@pytest.mark.asyncio
async def test_turn_after_order_replacement_is_allowed(tmp_path, native_runtime_package):
    async with native_backend_fixture(
        tmp_path, package=native_runtime_package, provider_type=FollowingReadProvider,
    ) as saved:
        await saved.author_history()
        source = SourceRepository.create(tmp_path / 'source')
        (saved.project / 'probe.txt').write_text('following input reached the new turn\n')
        async with saved.open_owner(native_options=(), auto_wake=False) as (agent, session_id):
            comms = agent._comms
            worker = agent.sessions.require(session_id)
            declare_team(comms, NativeThread(
                'colleague', frozenset(), Checkout(saved.project),
                process_identity=ProcessIdentity.capture(os.getpid())))
            answer_rules(comms, worker)
            request = comms.goals.todos.add_request(
                comms.registry.require('colleague').incarnation, 'Repair following input').id
            comms.goals.update_goal(worker, CreateProblemGoalAction(
                problem='P1', order=order(source), request=request,
                review_at=RecordedEventTime(1000),
                assigner=comms.registry.require('colleague').incarnation,
                repo=RepositoryName.from_wire('org/repo'), text='Repair following input',
            ))
            saved.provider.response_gate = asyncio.Event()
            task = asyncio.create_task(InitialInput.run(
                agent.inputs, session_id, worker, 'Original input before replacement',
                display_text='Original input before replacement',
             input_id=InputId.mint()))
            try:
                await wait_for(lambda: saved.provider.posts == 1)
                sender = TurnSession.active[task].send_boundary
                assert isinstance(sender, OwnedSend)
                original_turn = sender.turn
                original_process = comms.registry.require(worker).process_identity
                todo = comms.goals.todos.get('P1')
                replaced = comms.goals.update_goal(worker, OrderGoalAction(
                    problem='P1', expected_revision=todo.revision,
                    assigner=comms.registry.require('colleague').incarnation, request=request, review_at=RecordedEventTime(2000),
                    order=replace(order(source), id=OrderId.mint()),
                ))
                # A replaced order keeps the running turn's authority; only following input waits.
                OrdinaryGoalRule.require(sender.goal_permission, replaced)
                async with QueuedInput.reserve(
                    agent.inputs, session_id, worker, text='Following input after replacement',
                    prompt='Following input after replacement', echo=True, images=(), controller=NO_CONTROLLER,
                 input_id=InputId.mint()) as reservation:
                    item = reservation.item
                    item.place(agent.inputs, session_id, agent.inputs.state(session_id).turn.require_inbox(),
                               InputContent(text=item.prompt))
                    reservation.release()
                saved.provider.response_gate.set()
                async with asyncio.timeout(40):
                    await task
                started = agent.inputs.dispositions.lookup(item.key)
                assert started.turn_id == original_turn
                assert comms.registry.require(worker).turn_generation == 1
                assert comms.registry.require(worker).process_identity == original_process
                assert comms.registry.require(worker).goal == replaced
                assert not comms.registry.require(worker).executing
                assert not agent.inputs.state(session_id).queued
                assert saved.provider.posts == 3  # original, following input with read, tool reply
                messages = saved.session.read_text()
                assert 'following input reached the new turn' in messages
                assert 'captured goal permission no longer applies' not in messages
                with pytest.raises(ReservationViolationError, match='acknowledgement is missing'):
                    sender.source('unknown-public-input')
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)


@pytest.mark.asyncio
async def test_clearing_goal_keeps_an_accepted_native_inputs_read_tool(
    tmp_path, native_runtime_package,
):
    async with native_backend_fixture(tmp_path, package=native_runtime_package) as saved:
        await saved.author_history()
        (saved.project / 'probe.txt').write_text('read after clearing the goal\n')
        async with saved.open_owner(native_options=(), auto_wake=False) as (agent, session_id):
            comms = agent._comms
            worker = agent.sessions.require(session_id)
            answer_rules(comms, worker)
            comms.goals.update_goal(worker, SetGoalAction(text='Finish the old assignment'))
            saved.provider.tool_call = ('read', {'path': 'probe.txt'})
            saved.provider.response_gate = asyncio.Event()
            task = asyncio.create_task(InitialInput.run(
                agent.inputs, session_id, worker, 'Read probe.txt for the next task',
                display_text='Read probe.txt for the next task', input_id=InputId.mint(),
            ))
            try:
                await wait_for(lambda: saved.provider.posts == 1)
                sender = TurnSession.active[task].send_boundary
                original_turn = sender.turn
                original_process = comms.registry.require(worker).process_identity
                comms.goals.update_goal(worker, ClearGoalAction(), actor=OwnerInvocable)
                saved.provider.response_gate.set()
                async with asyncio.timeout(40):
                    await task
                assert comms.registry.require(worker).turn_generation == 1
                assert comms.registry.require(worker).process_identity == original_process
                assert sender.turn == original_turn
                assert saved.provider.posts == 2  # original request, then successful tool reply
                messages = saved.session.read_text()
                assert 'read after clearing the goal' in messages
                assert 'captured goal permission no longer applies' not in messages
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)


WORKER_SESSION = AcpSessionId('worker-session')


@pytest.fixture
async def prepared_owner(tmp_path):
    comms = installed_comms(tmp_path)
    for name in ('colleague', 'worker'):
        comms.registry.declare(NativeThread(
            name, frozenset(), Checkout(tmp_path),
            process_identity=ProcessIdentity.capture(os.getpid())))
    agent = CommsAgent(comms, auto_wake=False)
    try:
        await agent.sessions.bind_owned(comms.registry.require('worker'), WORKER_SESSION)
        yield comms, agent
    finally:
        await agent.shutdown()


@pytest.mark.asyncio
async def test_goal_published_during_preparation_is_current_at_reservation(tmp_path, prepared_owner):
    source = SourceRepository.create(tmp_path / 'source')
    comms, agent = prepared_owner
    request = comms.goals.todos.add_request(
        comms.registry.require('colleague').incarnation, 'Repair the turn owner').id
    initial = comms.goals.update_goal('worker', CreateProblemGoalAction(
        problem='P1', order=order(source), request=request,
        review_at=RecordedEventTime(1000),
        assigner=comms.registry.require('colleague').incarnation,
        repo=RepositoryName.from_wire('org/repo'), text='Repair the turn owner',
    ))
    actor = comms.registry.require('colleague').incarnation
    old = OwnedTurn(agent.turns, WORKER_SESSION, 'worker', 'first input',
                    original_owner_input=True,
                    acceptance=NoTurnAcceptance())
    async with AsyncExitStack() as resources, AsyncExitStack() as permits:
        assert await old.acquire(resources, permits)
        OrdinaryGoalRule.require(old.original.goal_permission, initial)
        todo = comms.goals.todos.get('P1')
        replaced = comms.goals.update_goal('worker', OrderGoalAction(
            problem='P1', expected_revision=todo.revision, assigner=actor, request=request, review_at=RecordedEventTime(2000),
            order=replace(order(source), id=OrderId.mint()),
        ))
        OrdinaryGoalRule.require(old.original.goal_permission, replaced)

    # Exercise the real lease-to-reservation boundary without replacing any methods.
    # A second teammate publication during preparation makes the leased snapshot stale.
    current = OwnedTurn(agent.turns, WORKER_SESSION, 'worker', 'next input',
                        original_owner_input=True,
                        acceptance=NoTurnAcceptance())
    assert current.authorize()
    async with AsyncExitStack() as resources:
        permits = ExitStack()
        resources.callback(permits.close)
        assert current.prepare(resources, permits)
        todo = comms.goals.todos.get('P1')
        latest = comms.goals.update_goal('worker', OrderGoalAction(
            problem='P1', expected_revision=todo.revision, assigner=actor, request=request, review_at=RecordedEventTime(3000),
            order=replace(order(source), id=OrderId.mint()),
        ))
        assert current.thread.goal == replaced != latest
        current.reserve_input(current.prepared)
        try:
            assert current.original.keys != old.original.keys
            # This is the same goal check CodingToolOwner.allow runs before a tool.
            OrdinaryGoalRule.require(current.original.goal_permission, comms.registry.require('worker').goal)
        finally:
            current.settle_unbound()


@pytest.mark.asyncio
async def test_order_reactivating_a_blocked_goal_keeps_the_running_turn(tmp_path, prepared_owner):
    """The retry order's message is queued while the goal is blocked, so its owner input
    carries no active goal id and captures the blocked state; the order then makes the goal
    active, and that running turn keeps its tool calls."""
    source = SourceRepository.create(tmp_path / 'source')
    comms, agent = prepared_owner
    request = comms.goals.todos.add_request(
        comms.registry.require('colleague').incarnation, 'Repair the blocked teammate').id
    comms.goals.update_goal('worker', CreateProblemGoalAction(
        problem='P1', order=order(source), request=request,
        review_at=RecordedEventTime(1000),
        assigner=comms.registry.require('colleague').incarnation,
        repo=RepositoryName.from_wire('org/repo'), text='Repair the blocked teammate',
    ))
    comms.goals.update_goal(
        'worker', BlockedGoalAction(block_reason='Backend turn ended without a result.')
    )
    actor = comms.registry.require('colleague').incarnation
    # QueuedInputContext.active_goal_id of a blocked goal, as queued_input.py passes it.
    turn = OwnedTurn(agent.turns, WORKER_SESSION, 'worker', 'retry order message',
                     original_owner_input=True,
                     acceptance=NoTurnAcceptance())
    async with AsyncExitStack() as resources, AsyncExitStack() as permits:
        assert await turn.acquire(resources, permits)
        todo = comms.goals.todos.get('P1')
        retried = comms.goals.update_goal('worker', OrderGoalAction(
            problem='P1', expected_revision=todo.revision, assigner=actor, request=request, review_at=RecordedEventTime(2000),
            order=replace(order(source), id=OrderId.mint()),
        ))
        assert retried.state == ActiveGoal()
        # The same check CodingToolOwner.allow runs before each of the turn's tool calls.
        OrdinaryGoalRule.require(turn.original.goal_permission, comms.registry.require('worker').goal)


@pytest.mark.asyncio
async def test_an_owner_pause_holds_off_a_correction_of_the_goals_own_order(
    tmp_path, prepared_owner,
):
    """A correction asks no consent, but a pause is the goal's own state and refuses it."""
    source = SourceRepository.create(tmp_path / 'source')
    comms, _ = prepared_owner
    colleague = comms.registry.require('colleague').incarnation
    request = comms.goals.todos.add_request(colleague, 'Repair the paused teammate').id
    comms.goals.update_goal('worker', CreateProblemGoalAction(
        problem='P1', order=order(source), request=request,
        review_at=RecordedEventTime(1000), assigner=colleague,
        repo=RepositoryName.from_wire('org/repo'), text='Repair the paused teammate',
    ))
    paused = comms.goals.update_goal('worker', PausedGoalAction(), actor=OwnerInvocable)
    todo = comms.goals.todos.get('P1')
    with pytest.raises(ValueError) as refused:
        comms.goals.update_goal('worker', OrderGoalAction(
            problem='P1', expected_revision=todo.revision, assigner=colleague, request=request,
            review_at=RecordedEventTime(2000), order=replace(order(source), id=OrderId.mint()),
        ))
    assert str(refused.value) == paused.state.pause_source.instruction()
    assert comms.registry.require('worker').goal == paused
    assert comms.goals.todos.get('P1') == todo


# --- test_owner_lines.py ---

def test_every_declared_line_round_trips_through_its_family():
    owner_lines = (
        OwnerAnnouncement(),
        empty_owner_ready(),
        OwnerUpdate(update={"sessionUpdate": "agent_message_chunk"}, meta={"agentComms": {}}),
        OwnerQuestion(id="p", question=run_permission_question((
            QuestionOption(
                id=PermissionOptionId("allow"), label="Allow", kind=AllowOnceOption()),
        ))),
        OwnerQuestion(id="f", question=FormQuestion(
            message="Name?", fields=(TextField(name="value", title="Name", default="x"),))),
        OwnerResult(result=["any", {"json": 1}]),
        OwnerFailure(error="refused", rpc_error=OwnerRpcError(-32602, "Invalid params", {"r": 1})),
        OwnerFailure(error="plain"),
    )
    assert {type(line) for line in owner_lines} == set(OwnerLine.members_with(OwnerLine))
    for line in owner_lines:
        assert OwnerLine.read(line.wire()) == line
    client_lines = (
        ClientAnswer.cancelled("p"),
        ClientAnswer(id="p", answer=SelectedAnswer(option_id=PermissionOptionId("allow"))),
        ClientAnswer(id="f", answer=FilledAnswer(content={"value": "hi"})),
    )
    assert {type(line) for line in client_lines} == set(ClientLine.members_with(ClientLine))
    for line in client_lines:
        assert ClientLine.read(line.wire()) == line


@pytest.mark.parametrize("refusal", (
    UnresolvedAttemptError("The attempt is unresolved."),
    StaleAttemptError("The attempt changed."),
    ReservationConflictError("The generation is reserved."),
    MissingGoalGenerationError(GoalId.mint()),
))
def test_expected_attempt_refusals_keep_their_rpc_contract(refusal):
    decoded = OwnerLine.read(OwnerFailure.refused(refusal).wire())
    with pytest.raises(Refused) as raised:
        decoded.reply()
    assert raised.value.code == refusal.code
    assert raised.value.message == refusal.message


def test_storage_uncertainty_is_not_an_invalid_goal_request():
    failure = StorageUncertainError("Write outcome is uncertain.")
    decoded = OwnerLine.read(OwnerFailure.of(failure).wire())
    with pytest.raises(RuntimeError, match="Write outcome is uncertain") as raised:
        decoded.reply()
    assert not isinstance(raised.value, Refused)


# --- test_owner_priority.py ---

def _priority_after_lowering(start: int) -> int:
    script = (
        "import os; from agent_comms.execution.worker import lower_priority; "
        "lower_priority(); print(os.getpriority(os.PRIO_PROCESS, 0))"
    )
    result = subprocess.run(
        [sys.executable, "-c", script], check=True, capture_output=True, text=True,
        preexec_fn=lambda: os.setpriority(os.PRIO_PROCESS, 0, start),
    )
    return int(result.stdout)


def test_owner_lowers_its_priority_to_background():

    assert _priority_after_lowering(0) == OWNER_NICENESS


def test_owner_keeps_a_lower_inherited_priority():
    assert _priority_after_lowering(15) == 15


# --- test_owner_release_restart.py ---

def source_runtime() -> RestoredRuntime:
    return RestoredRuntime(Path(sys.executable))


def restart_worker(owners: OwnerLifecycle, **arguments):
    return PreserveOwnerRuntime().restart(owners, OwnerRestartRequest(
        OwnersNamed(("worker",)), launch_runtime=source_runtime(), **arguments,
    ))


@pytest.fixture
def hosted_owner(tmp_path, monkeypatch):
    """A real host holding worker; nothing here is prompted, so its provider is never dialed."""
    configure_local_native(
        tmp_path / "config", monkeypatch, provider="release-local", port=9, models=("fixture",),
    )
    comms = prepare_native_comms(wire(tmp_path / "wire"))
    project = tmp_path / "project"
    project.mkdir()
    comms.registry.declare(NativeThread(
        "worker", frozenset(), Checkout(project),
        model=DeclaredModel("release-local/fixture"), thinking_level=OffThinkingLevel,
    ))
    start_source_owner(comms, "worker", source_runtime())
    original = comms.registry.require("worker")
    yield comms, original


def test_stop_before_first_worker_keeps_the_exact_owner_fence(tmp_path):

    comms = wire(tmp_path / "wire")
    declared = comms.registry.declare(NativeThread('worker', frozenset(), Checkout(tmp_path)))
    generation = comms.registry.snapshot().claim_generation(declared.name)
    comms.owners.stop(declared.name)
    snapshot = comms.registry.snapshot()
    assert snapshot.statuses[declared.name].stopped_items(True)
    assert snapshot.threads[declared.name].process_identity == NoProcess()
    release = comms.owners.releases.read_many((declared.name,))[declared.name]
    assert isinstance(release, NoRelease)
    assert not release.current(snapshot, declared, generation)
    assert snapshot.claim_generation(declared.name) > generation

    waiting = comms.registry.declare(NativeThread('waiting', frozenset(), Checkout(tmp_path)))
    before = comms.registry.snapshot().claim_generation(waiting.name)
    comms.registry.register(
        replace(waiting, process_identity=ProcessIdentity.capture(os.getpid())),
        new_owner=True,
    )
    with pytest.raises(RelationViolationError):
        comms.registry.snapshot().require_stopping_owner(waiting, before)


def test_stop_of_crashed_owner_records_exact_release(hosted_owner):
    comms, original = hosted_owner
    os.kill(original.require_process().pid, signal.SIGKILL)
    deadline = time.monotonic() + 5
    while original.process_alive:
        assert time.monotonic() < deadline, "The killed host stayed alive"
        time.sleep(0.01)
    comms.owners.stop("worker")
    snapshot = comms.registry.snapshot()
    acknowledgement = comms.owners.releases.read_many(("worker",))["worker"]
    assert acknowledgement.current(snapshot, original, acknowledgement.before)
    assert snapshot.statuses["worker"].stopped_items(True)


@pytest.mark.parametrize("mode", ["restart", "guarded", "stop"])
def test_released_process_must_exit_before_replacement(hosted_owner, mode):
    comms, original = hosted_owner
    arguments = {}
    if mode == "guarded":
        arguments["expected"] = OwnerRestartSelection.capture(comms.registry.snapshot(), "worker")
    if mode == "stop":
        comms.owners.stop("worker")
    else:
        (result,) = restart_worker(comms.owners, **arguments)
        replacement = comms.registry.require("worker")
        assert replacement.process_alive
        assert replacement.process_identity != original.process_identity
        assert result.previous_pid == original.require_process().pid
    assert not original.process_alive
    acknowledgement = comms.owners.releases.read_many(("worker",))["worker"]
    assert acknowledgement.process_identity == original.process_identity
    assert acknowledgement.after > acknowledgement.before


class OwnerChangesAfterRetirement(OwnerLifecycle):
    """A real retirement, then a real registry edit before the restart reads the release."""

    def __init__(self, comms, change) -> None:
        super().__init__(comms.root, comms.registry, comms.bus, comms.goals, comms.messaging)
        self.change = change

    def _stop_processes(self, owners) -> None:
        super()._stop_processes(owners)
        self.change(self, self.registry.require("worker"))


def rebirth(owners: OwnerLifecycle, current) -> None:
    released = owners.releases.read_many(("worker",))["worker"].process_identity
    owners.registry.register(replace(
        current, process_identity=replace(released, start_time=released.start_time + 1),
    ), new_owner=True)


def reclaim(owners: OwnerLifecycle, current) -> None:
    owners.registry.register(current, new_owner=True)


def forget_release(owners: OwnerLifecycle, current) -> None:
    owners.releases.remove_threads((current,))


@pytest.mark.parametrize(("change", "words"), [
    (rebirth, "Completed retirement differs from the selected original owner"),
    (reclaim, "Completed retirement differs from the selected original owner"),
    (forget_release, "Completed owner retirement is missing"),
])
def test_changed_owner_after_release_refuses_replacement(hosted_owner, change, words):
    comms, original = hosted_owner
    with pytest.raises(StoppedOwnerFailure) as caught:
        restart_worker(OwnerChangesAfterRetirement(comms, change))
    failure = caught.value
    assert isinstance(failure.__cause__, RelationViolationError)
    # Toad shows a RuntimeError on the thread; its text names the cause.
    assert isinstance(failure, RuntimeError) and words in str(failure)
    phase = failure.stopped
    assert isinstance(phase, FencedOwnerBatch)
    assert len(phase.captured) == len(phase.unconfirmed) == 1
    assert phase.captured[0][0].process_identity == original.process_identity
    assert phase.retired == ()
    assert phase.launches[0].process == original.process_identity
    assert not comms.registry.require("worker").process_alive, "A stale fence launched a replacement"
    with _store_lock(comms.bus.bus.path, ExclusiveLock(), StoreLockContention(0)):
        pass  # the failed restart released the wire itself


# --- test_owner_restart_handoff.py ---

@pytest.mark.parametrize("source", [{}, {"PYTHONPATH": ""}, {"PYTHONPATH": "/source"}])
def test_import_path_preserves_absent_and_empty_then_removes_explicitly(source):
    configuration = RestartEnvironment.inherit(source)
    encoded = configuration.encode()
    assert {key: value for key, value in encoded.items() if key == "PYTHONPATH"} == source
    assert FieldCodec.decode(RestartEnvironment, encoded) == configuration
    assert "PYTHONPATH" not in configuration.without_pythonpath().apply_runtime(source)


@pytest.mark.parametrize(('inherited', 'expected'), [
    (UnsetVariable(), '/runtime/bin' + os.pathsep + os.defpath),
    (SetVariable(''), '/runtime/bin:'),
    (SetVariable('/usr/bin'), '/runtime/bin:/usr/bin'),
    (SetVariable('/runtime/bin:/usr/bin:/runtime/bin'), '/runtime/bin:/usr/bin'),
])
def test_runtime_path_is_idempotent_and_keeps_other_search_entries(inherited, expected):
    interpreter = Path('/runtime/bin/python')
    original = RestartEnvironment(path=inherited)
    configured = original.for_interpreter(interpreter)
    path = configured.path.otherwise('')
    entries = path.split(os.pathsep)
    assert entries[0] == '/runtime/bin'
    assert entries.count('/runtime/bin') == 1
    assert path == expected
    assert configured.for_interpreter(interpreter) == configured
    applied = configured.apply_runtime({'PATH': inherited.otherwise(''), 'AUTHORED_CREDENTIAL': 'kept'})
    assert applied['PATH'] == expected
    assert applied['AUTHORED_CREDENTIAL'] == 'kept'


def stopped():
    # A declared absent synthetic process, never a borrowed original identity.
    thread = NativeThread("authored", frozenset(), Checkout(Path("/authored")),
                    process_identity=ProcessIdentity(2147483647, 1), created_at=1.0)
    snapshot = RegistrySnapshot.capture(RegistryDocument(
        threads=ThreadRows.from_threads({thread.name: thread}), statuses={thread.name: StoppedThreadStatus()},
        last_seen={thread.name: 1.0},
        owners=GenerationCounter(4, {thread.name: 4}),
        claims=GenerationCounter(5, {thread.name: 5}),
    ))
    return thread, snapshot


def test_retired_witness_cannot_borrow_live_or_replaced_claim():
    thread, snapshot = stopped()
    launch = RetainedOwnerLaunch(thread.require_process(), "/authored/python",
                                 {"AGENT_COMMS_AGENT_BIN": "/authored/pi"})
    owner = RetiredOwnerLaunch.capture_retired(snapshot, thread, launch, ProcessExitedOwnerCompletion())
    assert owner.require_current(snapshot) is thread
    selection = OwnerRestartSelection(
        owner.authority.owner, launch.process, owner.authority.claim.claimed_generation,
        launch.interpreter,
    )
    with pytest.raises(RelationViolationError):
        selection.require_current(snapshot)
    changed = (
        replace(snapshot, owner_generations={thread.name: 6}),
        replace(snapshot, _claimed_generations={thread.name: 6}),
        replace(snapshot, threads=ThreadRows.from_threads({thread.name: replace(thread, created_at=2.0)})),
        replace(snapshot, threads=ThreadRows.from_threads({thread.name: replace(
            thread, process_identity=ProcessIdentity(2147483646, 1))})),
    )
    for substituted in changed:
        with pytest.raises(RelationViolationError):
            owner.require_current(substituted)


def test_handoff_codec_preserves_complete_stopped_witness_and_original_launch():
    thread, snapshot = stopped()
    environment = {
        "AGENT_COMMS_THREAD": thread.name, "AGENT_COMMS_AGENT_BIN": "/authored/pi",
        "AGENT_COMMS_AGENT_ARGS": "--no-tools 'authored value'",
        "PI_CODING_AGENT_DIR": "/authored/config",
        "AGENT_COMMS_NATIVE_CONFIG_DIR": "/authored/config",
        "AUTHORED_CREDENTIAL": "in-memory-only",
    }
    launch = RetainedOwnerLaunch(thread.require_process(), "/authored/python", environment)
    owner = RetiredOwnerLaunch.capture_retired(snapshot, thread, launch, ProcessExitedOwnerCompletion())
    runtime = RestartEnvironment.inherit(environment)
    original = OwnerRestartHandoff("/authored", (owner,), runtime, ConfiguredBinary(), InheritedArguments(), LaunchRuntime(Path("/target/bin/python")))
    encoded = FieldCodec.encode(original)
    decoded = FieldCodec.decode(OwnerRestartHandoff, encoded)
    assert decoded == original
    assert decoded.owners[0].require_current(snapshot) is thread
    assert decoded.owners[0].launch.arguments == ("--no-tools", "authored value")
    assert decoded.owners[0].launch.environment["AUTHORED_CREDENTIAL"] == "in-memory-only"
    unrelated = replace(launch, process=ProcessIdentity(2147483646, 1))
    with pytest.raises(RelationViolationError):
        replace(owner, launch=unrelated).require_current(snapshot)


@pytest.mark.parametrize(("environment", "arguments"), [
    ({}, ()),
    ({"AGENT_COMMS_AGENT_ARGS": ""}, ()),
    ({"AGENT_COMMS_AGENT_ARGS": "--no-tools 'authored value'"}, ("--no-tools", "authored value")),
])
def test_retained_arguments_restart_from_the_original_environment(environment, arguments):
    launch = RetainedOwnerLaunch(ProcessIdentity(2147483647, 1), "/authored/python", environment)
    assert launch.arguments == arguments
    assert InheritedArguments().restarted(launch.arguments).argv == arguments


def test_retirement_capture_refuses_changed_original_incarnation():
    thread, snapshot = stopped()
    launch = RetainedOwnerLaunch(thread.require_process(), "/authored/python",
                                 {"AGENT_COMMS_AGENT_BIN": "/authored/pi"})
    with pytest.raises(RelationViolationError):
        RetiredOwnerLaunch.capture_retired(snapshot, replace(thread, created_at=2.0), launch, ProcessExitedOwnerCompletion())


def test_a_release_naming_no_process_retires_a_thread_that_holds_none():
    # Stops before #3669 recorded a dead owner's release with no process; the thread
    # holds none either, so it is retired and may start (no "no released process").
    thread, snapshot = stopped()
    unbound = replace(thread, process_identity=NoProcess())
    snapshot = replace(snapshot, threads=ThreadRows.from_threads({thread.name: unbound}))
    release = OwnerReleaseEvidence(thread.name, thread.incarnation.wire_birth, NoProcess(), 4, 5)
    release.completion.require_loss(snapshot, release)
    release.require_retired_for(snapshot)
    held = replace(snapshot, threads=ThreadRows.from_threads({thread.name: thread}))
    with pytest.raises(RelationViolationError):
        release.require_retired_for(held)


def test_a_retired_session_is_judged_by_the_registry_not_the_stopped_copy():
    # A stop settles with the Thread it captured before the session retired, which still
    # names the live process; retirement reads the registry, which holds none.
    thread, snapshot = stopped()
    retired = OwnerIdentity(thread.incarnation, 3)
    release = OwnerReleaseEvidence(thread.name, thread.incarnation.wire_birth, thread.process_identity,
                                   4, 5, SessionRetiredOwnerCompletion(retired))
    unbound = replace(snapshot, threads=ThreadRows.from_threads(
        {thread.name: replace(thread, process_identity=NoProcess())}))
    release.require_retired_for(unbound)
    with pytest.raises(RelationViolationError, match="acquired another process"):
        release.require_retired_for(snapshot)


# --- test_owner_without_socket.py ---

def test_a_live_process_without_a_runtime_socket_is_an_unreachable_owner(tmp_path):
    root = tmp_path / "wire"
    root.mkdir(mode=0o700)
    StorageRule().prepare_isolated(root)
    (root / "runtime").mkdir(mode=0o700, exist_ok=True)
    alive = ProcessIdentity.capture(os.getpid())
    with pytest.raises(ConnectionError, match="serves no owner runtime socket"):
        with OwnerConnection.dispatching(root, alive, None):
            pass


# --- test_preflight_feedback.py ---

PARTIAL_WRITE_KEY = AcpInputKey(InputId.mint())


@pytest.mark.parametrize('kind', [NativePreflightExit, NativePreflightTimeout])
def test_preflight_diagnostics_keep_original_phase(kind):
    output = TurnOutput()
    output.record_failure(kind('Original preflight phase and timing'))
    output.startup_error('Native startup cause\n')
    assert output.failure_text == 'Original preflight phase and timing\nBackend startup reported:\nNative startup cause'
    output = TurnOutput(sensitive=True)
    output.record_failure(kind('Private phase'))
    output.startup_error('private image bytes')
    assert 'Private phase' not in output.failure_text
    assert 'private image bytes' not in output.failure_text
    assert type(output.failure) is kind
    assert 'Private phase' not in repr(output)
    assert 'private image bytes' not in repr(output)
    ordinary = TurnOutput(failure=PromptSendFailed('Transport cause'))
    ordinary.startup_error('unrelated startup text')
    assert ordinary.failure_text == 'Transport cause'


def test_delivery_projection_requires_complete_homogeneous_actual_rows():
    key, missing = AcpInputKey(InputId.mint()), AcpInputKey(InputId.mint())
    reserved = ReservedInput(key, None, 'owner', 1, 'owner', 'input')
    unsent = reserved.finish_unbound().require_moved('Reserved input stayed reserved').state
    assert isinstance(unsent, NotSentInput)
    document = InputDocument(rows={key: unsent})
    assert document.shared_state((key,)) is NotSentInput
    assert document.shared_state((key, missing)) is None
    assert document.shared_state(()) is None
    assert document.shared_state(('missing',)) is None


def test_post_dispatch_failure_preserves_bound_uncertainty(tmp_path):

    store = InputDispositions(tmp_path)
    store.record(PARTIAL_WRITE_KEY, seq=None, owner='owner', claim_scope=1,
                 target='owner', text='original input')
    assert store.bind(
        PARTIAL_WRITE_KEY,
        claim_scope=1,
        turn_id=TurnId('9b473845f684444f80a26586ae298d2b'),
        native_id=InputId('a' * 32),
        text='original input',
    )
    before = stored_inputs(store.root).lookup(PARTIAL_WRITE_KEY)
    assert isinstance(before, SentInput)
    assert isinstance(before, BoundUnknownInput)
    output = TurnOutput(failure=InputIdUnavailable('Native prompt write failed after dispatch'))
    output.startup_error('BrokenPipeError: pipe closed during write')
    assert 'not sent' not in output.failure_text.lower()
    assert 'BrokenPipeError' in output.failure_text
    after = store.settle_unbound((PARTIAL_WRITE_KEY,))
    assert after.lookup(PARTIAL_WRITE_KEY) == before
    from dataclasses import replace
    feedback = replace(ACPFailure.from_detail(-32603, output.failure_text),
                       input_state=after.shared_state((PARTIAL_WRITE_KEY,)))
    assert feedback.input_state is BoundUnknownInput
    assert 'Unknown' in feedback.feedback
    assert 'not sent' not in feedback.feedback.lower()


# --- test_private_idle_drain.py ---

@pytest.mark.asyncio
async def test_observation_waits_for_the_held_coordinator_snapshot(tmp_path):
    comms, agent, root_id, _ = _session(tmp_path)
    # Retire this fixture's idle readers before choosing its blocking journal mode.
    ReadableStore(comms.root / "coordination.sqlite3").idle_handles.retire()
    held, release = threading.Event(), threading.Event()

    def holder():
        with sqlite3.connect(comms.root / "coordination.sqlite3", isolation_level=None) as db:
            # Rollback-journal writers hold new readers; WAL writers do not.
            assert db.execute("PRAGMA journal_mode=DELETE").fetchone() == ("delete",)
            db.execute("BEGIN EXCLUSIVE")
            held.set()
            assert release.wait(5)
            db.execute("ROLLBACK")

    owner = threading.Thread(target=holder)
    owner.start()
    assert held.wait(2)
    # A busy original source is pending, not an unavailable inbox. Cancelling
    # one waiter must leave the holder and the other observations intact.
    tasks = [asyncio.create_task(agent.inputs._observe_private_revision("beta", root_id))
             for _ in range(3)]
    try:
        await asyncio.sleep(0.08)
        assert not any(task.done() for task in tasks)
        tasks[0].cancel()
        await asyncio.sleep(0.04)
        assert not any(task.done() for task in tasks[1:])
    finally:
        release.set()
        owner.join(5)
    with pytest.raises(asyncio.CancelledError):
        await tasks[0]
    observed = await asyncio.wait_for(asyncio.gather(*tasks[1:]), 5)
    assert observed[0] == observed[1]


@pytest.mark.asyncio
async def test_empty_delivery_recovery_does_not_wait_for_wire_writer(tmp_path):

    comms, agent, root_id = _covered_session(tmp_path)
    entered, release = threading.Event(), threading.Event()

    def writer():
        with comms.bus.bus.writing():
            entered.set()
            assert release.wait(5)

    writer_thread = threading.Thread(target=writer)
    writer_thread.start()
    assert entered.wait(2)
    task = asyncio.create_task(DeliveredInput.recover_interrupted(
        agent.inputs, agent.inputs.state("beta"), comms.registry.entry("beta").entry, root_id,
    ))
    try:
        # The real write lock is held; an empty recovery must finish without it.
        done, _ = await asyncio.wait({task}, timeout=1)
        assert task in done
        assert task.result() == 0
    finally:
        release.set()
        writer_thread.join(5)
        await task


@pytest.mark.asyncio
async def test_turn_publication_joins_cancellation_before_lease_release(
    tmp_path: Path, qualified_owner_launch: RetainedOwnerLaunch,
) -> None:
    comms, agent, _root_id, _ = _session(tmp_path)
    origin = Message("user", "#team", "publication ownership", InfoKind, sender_role=UserThreadRole)
    execution = OwnedTurn(
        agent.turns, "beta", "beta", "publication ownership", origins=(origin,),
        acceptance=NoTurnAcceptance(),
    )
    async with AsyncExitStack() as resources:
        resources.push_async_callback(agent.shutdown)
        await start_headless_owner(agent, "beta", qualified_owner_launch)
        async with AsyncExitStack() as permits:
            assert await execution.acquire(resources, permits)
            progress = execution.progress
            # Only native events are supplied. Registry, original input,
            # wire notices, diagnostic and final checkpoint use real owners.
            await progress.chunk(events.Chunk("committed progress"))
            await progress.committed_progress(events.CommittedProgress("committed progress"))
            assert progress.reply_parts == []
            assert [(row.body, isinstance(row.role, ConversationRole)) for row in read_history(comms)] == [
                ("committed progress", True),
            ]
            await progress.done(events.Done("refused", False))
            # The committed bus writer holds SQL while the publication is cancelled.
            with comms.bus.bus.writing():
                task = asyncio.create_task(progress.publish_result())
                await asyncio.sleep(0.04)
                task.cancel()
                await asyncio.sleep(0.04)
                assert not task.done()
                assert comms.registry.require("beta").turn_lease == execution.turn_lease
            with pytest.raises(asyncio.CancelledError):
                await task
            rows = read_history(comms)
            assert len(rows) == 2 and isinstance(rows[-1].role, NoticeRole)
            assert rows[-1].type is AlertKind
            assert comms.registry.require("beta").turn_lease == execution.turn_lease
    assert not comms.registry.require("beta").executing


@pytest.mark.asyncio
async def test_original_turn_keeps_cleanup_lease_after_owner_fence(
    tmp_path: Path, qualified_owner_launch: RetainedOwnerLaunch,
) -> None:
    from functools import partial


    comms, agent, _root_id, session_id = _session(tmp_path)
    execution = OwnedTurn(
        agent.turns, session_id, "beta", "fenced cleanup",
        acceptance=NoTurnAcceptance(),
    )
    async with AsyncExitStack() as resources:
        resources.push_async_callback(agent.shutdown)
        await start_headless_owner(agent, "beta", qualified_owner_launch)
        async with AsyncExitStack() as permits:
            assert await execution.acquire(resources, permits)
            original = execution.turn_lease
            await Coordination.run_worker(partial(comms.owners.fence_stop, "beta"))
            assert execution.turn_lease == original
            with pytest.raises(StaleFence):
                execution.registry_owner.require_running_turn(comms.registry)
            await agent.turns.transition_turn(session_id, execution.turn_lease, CancellingPhase())
            assert not comms.registry.require("beta").executing
    assert not comms.registry.require("beta").executing


def _covered_session(tmp_path):
    comms, agent, root_id, _ = _session(tmp_path)
    other = NativeThread('alpha', frozenset(), Checkout(tmp_path), process_identity=ProcessIdentity.capture(os.getpid()))
    comms.registry.declare(other)
    with Coordination(comms.root / "coordination.sqlite3") as store:
        store.participants.register(
            other.incarnation.lookup, committed=True,
        )
    publish_initial(comms, "sender", other.name, "another recipient's original source")
    return comms, agent, root_id


def test_coordination_read_preserves_revision_and_repairs_exposed_mode(tmp_path):
    path = tmp_path / "coordination.sqlite3"
    with Coordination(path):
        pass
    revision = FileRevision.capture(path)
    with Coordination(path):
        pass
    assert FileRevision.capture(path) == revision
    path.chmod(0o644)
    with Coordination(path):
        assert path.stat().st_mode & 0o777 == 0o600


# --- test_private_path.py ---

@pytest.mark.skipif(os.name != "posix", reason="POSIX modes and no-follow directory opens")
def test_platform_privacy_and_durability_follow_actual_nodes(tmp_path):
    platform = Platform.current()
    file = tmp_path / "data"
    file.write_bytes(b"durable bytes")
    directory = tmp_path / "private"
    directory.mkdir()
    for path, private_mode, public_mode in (
        (file, 0o600, 0o644), (directory, 0o700, 0o755),
    ):
        path.chmod(public_mode)
        assert not platform.is_private(path.stat(), private_mode)
        platform.make_private(path, private_mode)
        assert platform.is_private(path.stat(), private_mode)
    platform.make_private(tmp_path / "retired", 0o600)
    platform.sync_file(file)
    platform.sync_directory(directory)
    assert file.read_bytes() == b"durable bytes"
    redirected = tmp_path / "redirected"
    redirected.symlink_to(directory, target_is_directory=True)
    with pytest.raises(OSError):
        platform.sync_directory(redirected)


def test_private_roles_and_revisions_follow_original_native_nodes(tmp_path: Path):
    file = tmp_path / "source.jsonl"
    file.write_bytes(b"header\n")
    file.chmod(0o600)
    directory = tmp_path / "private"
    directory.mkdir(mode=0o700)
    endpoint = directory / "gateway.sock"
    with socket.socket(socket.AF_UNIX) as peer:
        # The persistent worktree/test path exceeds Linux's sun_path limit.
        # Bind through its open directory; inspect the actual named node below.
        directory_fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
        try:
            peer.bind(f"/proc/self/fd/{directory_fd}/gateway.sock")
        finally:
            os.close(directory_fd)
        endpoint.chmod(0o600)
        for role, path in (
            (PrivateFileRole, file),
            (PrivateDirectoryRole, directory),
            (PrivateSocketRole, endpoint),
            (TrustedAncestorRole, directory),
        ):
            role.require(path.lstat(), ValueError("Private path role failed"))
            path.chmod(path.stat().st_mode | 0o022)
            with pytest.raises(ValueError):
                role.require(path.lstat(), ValueError("Private path role failed"))
            path.chmod(0o600 if path != directory else 0o700)
        with pytest.raises(ValueError):
            PrivateFileRole.require(endpoint.lstat(), ValueError("Expected a private file"))
        redirected = directory / "source"
        redirected.symlink_to(file)
        with pytest.raises(ValueError):
            PrivateFileRole.require(redirected.lstat(), ValueError("Expected a private file"))

    before = FileRevision.from_stat(file.stat())
    with file.open("ab") as stream:
        stream.write(b"message\n")
        stream.flush()
        os.fsync(stream.fileno())
    after = FileRevision.from_stat(file.stat())
    assert before.identity == after.identity == FileIdentity.from_stat(file.stat())
    assert after != before and after.size == before.size + len(b"message\n")
    replacement = tmp_path / "replacement.jsonl"
    replacement.write_bytes(file.read_bytes())
    replacement.chmod(0o600)
    replacement.replace(file)
    assert FileIdentity.from_stat(file.stat()) != before.identity


# --- test_registry_copy_retires_processes.py ---

def test_a_registry_copy_names_no_live_process(tmp_path):
    source = Registration(RegistryFile.path_in(tmp_path))
    running = NativeThread("running", frozenset(), Checkout(tmp_path),
                           process_identity=ProcessIdentity.capture(os.getpid()))
    source.register(running)
    source.register(NativeThread("stopped", frozenset(), Checkout(tmp_path)))
    before = source.snapshot()
    target = RegistryFile.path_in(tmp_path / "copy")
    RegistryFile.copy_group(source.store.path, target)
    copied = Registration(target)
    assert set(copied.all_threads()) == {"running", "stopped"}
    assert copied.require("running").process_identity == NoProcess()
    assert copied.require("stopped").process_identity == NoProcess()
    assert source.snapshot() == before
    assert source.require("running").process_identity == running.process_identity


