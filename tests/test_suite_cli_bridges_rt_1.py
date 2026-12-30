"""Consolidated cli_bridges behavioral regression suite (14 modules, 51 tests)."""

from dataclasses import replace
from pathlib import Path
import pytest
from agent_comms.cli_bridges.shared import (
    Binding,
    BindingAddress,
    Options,
    Watch,
)
from agent_comms.cli_bridges.claude import ClaudeBridge, Connect
from agent_comms.cli_bridges.session_watch import LiveWatch, WatchClaim
from agent_comms.cli_bridges.shared import (
    ChannelsFrom,
    StoredBinding,
)
from agent_comms.errors import UnregisteredThreadError
from agent_comms.projects.checkouts import Checkout
from agent_comms.registry.threads import NativeThread
from agent_comms_hooks.watch import WatchRecord
import json
from pydantic import ValidationError
from agent_comms.cli_bridges.claude_protocol import CLAUDE_RECORD
from agent_comms.cli_bridges.claude_session_state import ClaudeSession
from agent_comms.cli_bridges.claude_protocol import ToolResult
from agent_comms.cli_bridges.claude_session_state import (
    ClaudeSession,
    KnownTurn,
    Live,
    TimedRecord,
    ToolUse,
)
from agent_comms.cli_bridges.runtime_updates import FinishedItem
from agent_comms.cli_bridges.tool_calls import ToolCall
from agent_comms.execution.tool_results import NoToolDiff, ToolDiff
from python_introspect.nominal.field_codec import FieldCodec
from agent_comms.transport.native_tools import BashTool
from transcript_record_fixture import transcript_record
from agent_comms.cli_bridges.history import HarnessHistory, History
from agent_comms.cli_bridges.shared import BridgeDeliveryStore, CliBridge
from agent_comms.execution.agent_backend import HarnessSession
import asyncio
from contextlib import nullcontext
from types import SimpleNamespace
import aiohttp
from agent_comms.cli_bridges.codex_connection import CodexConnection
from agent_comms.cli_bridges.codex_protocol import (
    Capabilities,
    ClientInfo,
    CodexDraining,
    CodexRefused,
    Initialize,
    MessageInput,
    TextInput,
)
from agent_comms.cli_bridges.codex import CodexBridge, CodexOptions
from agent_comms.cli_bridges.codex_protocol import BusClientId, ItemStream, RpcNotification
from agent_comms.cli_bridges.delivery_outcome import (
    AcceptedOutcome,
    DeliveredOutcome,
    UnconfirmedOutcome,
)
from agent_comms.cli_bridges.shared import IncomingFrame
from agent_comms.cli_bridges.harness_delivery_states import MismatchedMonitor, ObservedBridgeInput
from agent_comms.cli_bridges.runtime_updates import FailedTurn, FinishedTurn, ThreadOutput
from agent_comms.cli_bridges.shared import Binding, StoredBinding, Watch
from agent_comms.execution.turn_item import NativeItemId, NativeTurnId
from agent_comms.messaging.channel_targets import ThreadTarget
from agent_comms.messaging.message_files import FileUpload
from agent_comms.messaging.notification_evidence import AllOutcomes
from agent_comms.messaging.notification_progress import HarnessConsumedProgress
from agent_comms.registry.threads import ExternalThread
from agent_comms.transcript.transcript_events import NoticeTranscript
from conftest import installed_comms
from test_coordinated_runtime import _root
from contextlib import suppress
from aiohttp import web
from agent_comms.cli_bridges.cli_protocol import WatchLine
from agent_comms.cli_bridges.wire_models import WireModel
from agent_comms.cli_bridges.codex_protocol import BusClientId, BusInput, ItemsPage
from agent_comms.cli_bridges.delivery_outcome import AcceptedOutcome, UnconfirmedOutcome
from agent_comms.cli_bridges.runtime_updates import EarlierItems, ThreadOutput
from agent_comms.comms import wire
from agent_comms.coordination.errors import CoordinationReadUnavailable
from agent_comms.execution.transcript_sources import EarlierThan, Through
from agent_comms.nominal.field_codec import MessageId
from agent_comms.registry.threads import ExternalThread, NativeThread
from agent_comms.transcript.external_transcript_rows import EarlierPage, ExternalItemRow
from agent_comms.cli_bridges.tool_calls import CliToolArguments, ToolCall
from agent_comms.execution.turn_digests import UnjudgedEdits
from python_introspect.nominal.field_codec import FieldCodec, MalformedRecord
from agent_comms.storage.recorded_time import EventTime, RecordedEventTime
from agent_comms.team.judge import Edit
from agent_comms.cli_bridges.antigravity import AntigravityBridge
from agent_comms.cli_bridges.antigravity_rule_gate import AntigravityRuleGate
from agent_comms.cli_bridges.claude import ClaudeBridge
from agent_comms.cli_bridges.codex import CodexBridge
from agent_comms.cli_bridges.goal_semantics import (
    AntigravityGoalHarness,
    ClaudeGoalHarness,
    CodexGoalHarness,
    ExternalGoalHarness,
    InboxGoalHarness,
)
from agent_comms.comms import Comms
from agent_comms.errors import RelationViolationError
from agent_comms.execution.acp_extension import GoalSnapshotReply, UpdateMetadata
from agent_comms.execution.process_platform import ProcessIdentity
from agent_comms.planning.goal_actions import (
    ActiveGoalAction,
    BlockedGoalAction,
    ClearGoalAction,
    PausedGoalAction,
    SetGoalAction,
)
from agent_comms.planning.goal_history import RecordedGoalHistory
from agent_comms.planning.goal_presentation import RunnableExecution, RunningExecution
from agent_comms.planning.goal_scope import AllGoals
from agent_comms.planning.goals import GoalReply, NoGoal, ProblemGoalOrder
from agent_comms.registry.activity import ActivityState
from agent_comms.registry.thread_presentation import (
    BusHeldThreadOwnerBinding,
    UnavailableThreadOwnerBinding,
)
from agent_comms.registry.thread_status import ConnectedThreadStatus, StoppedThreadStatus
from agent_comms.registry.threads import ExternalThread, ForkThread, NativeThread
from agent_comms.transport.runtime_requests import (
    EditGoalRuntimeRequest,
    GoalHistoryRuntimeRequest,
    RetryGoalRuntimeRequest,
    SetGoalRuntimeRequest,
    UpdateGoalRuntimeRequest,
)
from agent_comms.transport.tool_caller import ToolCaller
from agent_comms.transport.served_tools.ui_reads import ServedOwnerGoalRead
from agent_comms.transport.tools.reads import OwnerGoalRead
from agent_comms.transport.served_tools.served import ServedCommsOwnerRequestTool
from agent_comms.ui_model.observation import ReadAnswered, ReadOwnerOperation
from collections.abc import Callable
from contextlib import closing
from agent_comms.cli_bridges.delivery_outcome import (
    AcceptedOutcome,
    DeliveredOutcome,
    EmittedOutcome,
    FilteredOutcome,
    PersistedOutcome,
    UnconfirmedOutcome,
)
from agent_comms.cli_bridges.harness_delivery_states import ObservedMonitor, UnrecordedMonitor
from agent_comms.coordination.coordinator import Coordination
from agent_comms.coordination.database import CoordinationStore
from agent_comms.coordination.tables.harness_deliveries import HarnessDelivery
from agent_comms.execution.input_attempt import ReservedInput
from agent_comms.execution.input_disposition import InputDispositions
from agent_comms.installer.practice import PracticeCopy
from agent_comms.messaging.bus import Bus
from agent_comms.messaging.notification_progress import HarnessConsumedProgress, UnansweredResponse
from agent_comms.nominal.field_codec import InputId, TurnId
import multiprocessing
import socket
from agent_comms.cli_bridges.session_watch import WatchClaim
from agent_comms_hooks import ClaudeHookProgram
from agent_comms_hooks.shell_commands import ConnectCommand
from agent_comms_hooks.watch import (
    NoSessionBridge,
    SessionEndpoint,
    SwappingSession,
    WatchRecord,
)
from datetime import datetime
from agent_comms.cli_bridges.monitor import AttachMonitor, InspectSession, SessionReady
from agent_comms.cli_bridges.session_watch import (
    SessionCommandError,
    SessionConnectionClosed,
    SessionRequestTimeout,
    WatchClaim,
)
from agent_comms.cli_bridges.shared import Binding, BridgeLog, GivenBinding
from agent_comms.cli_bridges.bridge_pause import SessionBridge
import os
import select
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from agent_comms.cli_bridges import claude, hook_session
from agent_comms.cli_bridges.hook_requests import SkillRequest
from agent_comms.cli_bridges.monitor import InspectSession, VerifySession
from agent_comms.cli_bridges.session_watch import LiveWatch, SessionRefusedError, WatchClaim
from agent_comms.cli_bridges.shared import Binding, Serve
from agent_comms.execution.process_platform import (
    IdentityMismatchError,
    ProcessIdentity,
)
from agent_comms.execution.launch_runtime import LaunchRuntime
from agent_comms.execution.root_runtime import RootRuntime
from agent_comms_hooks.queue_bypass import QueueBypassGuard
from agent_comms_hooks.read_gate import ReadGateProgram
from agent_comms_hooks.watch import HookAnswer, SessionHookProgram, SwappingSession, WatchRecord
from agent_comms.cli_bridges.claude_session_state import TimedRecord
from agent_comms.cli_bridges.codex_rollout import ROLLOUT_RECORD, RolloutState
from agent_comms.execution.native_entries import NativeEntry
from agent_comms.execution.transcript_routes import TranscriptProjection
from agent_comms.messaging.routing import TurnRouting
from python_introspect.nominal.field_codec import MalformedRecord, RecordedTimestamp
from agent_comms.projects.shell_effects import ShellInvocation
from agent_comms.storage.recorded_time import UnrecordedTimeError
from agent_comms.transcript.transcript_events import AssistantTranscript


# --- test_bridge_binding_identity.py ---

@pytest.mark.asyncio
@pytest.mark.parametrize('operation,tags', [
    (Watch(ChannelsFrom('colleague')), frozenset({'comms'})),
    (Watch(), frozenset()),
])
async def test_enrol_register_rename_and_rebind_preserve_reader(
    comms, tmp_path, durable_home, operation, tags, monkeypatch,
):
    import os as _os, json as _json
    from agent_comms.cli_bridges import claude as _claude_mod
    monkeypatch.setenv('CLAUDE_CODE_SESSION_ID', 'session')
    monkeypatch.setenv('CLAUDE_PID', str(_os.getpid()))
    _tr = durable_home / '.claude' / 'projects' / 'proj' / 'session.jsonl'
    _tr.parent.mkdir(parents=True, exist_ok=True)
    _tr.write_text(_json.dumps({'sessionId': 'session'}) + '\n')
    monkeypatch.setattr(_claude_mod.SessionHook, 'start', lambda self: None)
    comms.registry.declare(NativeThread('colleague', frozenset({'comms'}), Checkout(tmp_path)))
    state = tmp_path / 'journal'
    address = BindingAddress(root=str(comms.root), bus='new-reader', thread='session',
                             start=Binding.bus_head(str(comms.root)))
    with Binding.open(state) as db:
        bridge = ClaudeBridge(Options(Connect(), StoredBinding(), state, state.parent), address, db)
        await bridge.options.operation.prepare(bridge)
        await bridge.options.operation.execute(bridge)
        assert WatchClaim('session').bindings()[0].bus == 'new-reader'
        assert not comms.registry.snapshot().taken('new-reader')
        assert Binding.select(db) == []

        bridge = ClaudeBridge(Options(operation, StoredBinding(), state, state.parent), address, db)
        await operation.prepare(bridge)
        original, = Binding.select(db)
        reader = comms.registry.require('new-reader')
        assert original.owner == reader.incarnation
        assert reader.tags == tags
        assert tuple(reader.parent.names()) == ()
        assert reader.acting_identity == reader.incarnation
        assert reader.worktree == Checkout(Path.cwd())

        comms.registry.rename('new-reader', 'renamed-reader')
        bridge = ClaudeBridge(bridge.options, StoredBinding().bind(db), db)
        await operation.prepare(bridge)
        renamed, = Binding.select(db)
        assert renamed.bus == 'renamed-reader'
        assert renamed.owner == original.owner
        assert renamed.start == original.start
        with pytest.raises(ValueError, match='another Core/CLI conversation'):
            replace(renamed, root=str(tmp_path / 'different-root')).bind(db)
        assert Binding.select(db) == [renamed]

        # A reused address is not the old reader, even in the same bus root.
        comms.registry.unregister('renamed-reader')
        comms.registry.remove('renamed-reader')
        comms.registry.declare(NativeThread('renamed-reader', frozenset(), Checkout(tmp_path)))
        replacement = replace(address, bus='renamed-reader', thread='other-session')
        bridge = ClaudeBridge(bridge.options, replacement, db)
        with pytest.raises(ValueError, match='another Core/CLI conversation'):
            await operation.prepare(bridge)
        assert Binding.select(db) == [renamed]
        comms.messaging.send('colleague', 'renamed-reader', 'new incarnation only')
        with pytest.raises(UnregisteredThreadError, match='lookup .* is not registered'):
            renamed.recipient(comms)
        assert comms.bus.pending_count('renamed-reader') == 1


def test_a_record_naming_an_unregistered_thread_commands_nothing(comms, tmp_path):
    """2026-10-30: a connect that crashed before registering left this record, and every hook of
    that session raised UnregisteredThreadError at watch.py."""
    record = WatchRecord('never-registered', str(comms.root), ('watch',), tmp_path / 'inbox')
    assert not LiveWatch(WatchClaim('session'), record).commands()


# --- test_claude_frame_link.py ---

def test_frame_link_is_metadata_without_turn_or_delivery_effects():
    # Observed native shape; the original title, path and artifact URL are private.
    raw = json.dumps({
        "type": "frame-link", "sessionId": "frame-session",
        "path": "/workspace/scratchpad/brief.html",
        "frameUrl": "https://claude.ai/artifact/frame-fixture",
        "title": "Brief", "artifactCount": 1,
        "timestamp": "2026-11-11T21:54:39.489Z", "position": 33135,
    })
    record = CLAUDE_RECORD.validate_json(raw)
    assert type(record).declared_name == "frame-link"
    assert record.updates(ClaudeSession()) == ()
    assert record.delivered() == ()
    assert record.owner_words() == ()
    assert not record.ends_turn()
    assert not record.begins_history()


@pytest.mark.parametrize("extra", [{}, {"snapshot": True}])
def test_data_flow_records_are_metadata_without_turn_or_delivery_effects(extra):
    # Claude Code 2.1.330 writes these with and without the snapshot flag; ids are fixtures.
    record = CLAUDE_RECORD.validate_python({
        "type": "data-flow-records", "v": 1, "sessionId": "data-flow-session",
        "records": [{"tool_name": "RemoteControlLinked", "event_id": "event_fixture"}], **extra,
    })
    assert type(record).declared_name == "data-flow-records"
    assert record.updates(ClaudeSession()) == ()
    assert record.delivered() == ()
    assert record.owner_words() == ()
    assert not record.ends_turn()
    assert not record.begins_history()


def test_unknown_top_level_record_is_not_assumed_to_be_metadata():
    with pytest.raises(ValidationError, match="union_tag_invalid"):
        CLAUDE_RECORD.validate_python({"type": "unmodelled-input-fixture"})


# --- test_claude_tool_preview.py ---

@pytest.mark.parametrize('name,arguments,native,expected,title,patch', [
    ('Bash', {'command':'echo hello'}, 'bash', {'command':'echo hello'}, 'Run echo hello', NoToolDiff()),
    ('Read', {'file_path':'a.py'}, 'read', {'path':'a.py'}, 'Read a.py', NoToolDiff()),
    ('Grep', {'pattern':'needle'}, 'grep', {'pattern':'needle'}, 'Search needle', NoToolDiff()),
    ('Edit', {'file_path':'a.py','old_string':'old\n','new_string':'new\n','replace_all':True}, 'edit',
     {'path':'a.py','old_string':'old\n','new_string':'new\n','replace_all':True},
     'Edit a.py', '-old\n+new\n'),
    ('Write', {'file_path':'a.py','content':'new\n'}, 'write', {'path':'a.py','content':'new\n'}, 'Write a.py', '+new\n'),
    ('mcp__opaque', {'custom':['untouched']}, 'mcp__opaque', {'custom':['untouched']}, 'mcp__opaque', NoToolDiff()),
])
def test_claude_tool_names_arguments_and_diff_reach_shared_events(name, arguments, native, expected, title, patch):
    session=ClaudeSession(turn=KnownTurn('turn'), phase=Live())
    record=TimedRecord(position=0,uuid=transcript_record('record'),timestamp='2026-10-17T00:00:00+00:00')
    tool=ToolUse(id='call',name=name,input=arguments)
    active,=tool.updates(record,session)
    draft=session.tools['call']
    call=draft.call
    assert draft.events == (call.started(record.position, record.timestamp),)
    assert call.name==native and call.arguments==expected and call.title==title
    assert active.phase.summary == title
    result=ToolResult(tool_use_id='call',content=[{'type':'text','text':'done'}])
    # The result is a stream of typed updates (a Read adds its context-read evidence); select by type.
    completed,=(update for update in result.updates(record,session) if isinstance(update, FinishedItem))
    started,ended=completed.events
    assert started.raw_input==expected and started.title==title
    assert started.timestamp == ended.timestamp == record.timestamp
    if patch == NoToolDiff():
        assert ended.diff == NoToolDiff()
    else:
        assert patch in ended.diff.text
        if name=='Write':
            assert 'previous content not supplied' in ended.diff.text
    assert not session.tools


def test_diff_constructor_preserves_a_newline_only_change():
    patch = ToolDiff.from_versions('a.py', 'old', 'old\n')
    assert '-old\n\\ No newline at end of file\n+old\n' in patch.text


def test_known_claude_tool_with_input_that_does_not_fit_is_recorded_as_sent():
    # Claude records calls the model sent with invalid input (a real Glob call with {})
    # and answers them with an error result; the call is shown under the name Claude used.
    assert ToolUse(id='x', name='Glob', input={}).call() == ToolCall('x', 'Glob', {})
    assert ToolUse(id='y', name='Bash', input={'command': 'ls'}).call().name == FieldCodec.encode(BashTool)


# --- test_cli_bridges.py ---

def test_bridges_list_their_own_state_directories(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    bridges = HarnessSession.members_with(CliBridge)
    assert bridges
    assert BridgeDeliveryStore.path() == tmp_path
    for bridge in bridges:
        assert bridge.state_path().is_relative_to(tmp_path)
    for parent in HarnessHistory.__subclasses__():
        assert not set(History.readers(parent.harness)).intersection(bridges)


# --- test_codex_connection.py ---

class Socket:
    def __init__(self, frames):
        self.frames = iter(frames)
        self.sent = []

    async def send_str(self, data):
        self.sent.append(json.loads(data))

    async def receive(self):
        return SimpleNamespace(type=aiohttp.WSMsgType.TEXT, data=json.dumps(next(self.frames)))


@pytest.mark.parametrize(('frames', 'outcome'), [
    ([{'method': 'notice', 'params': {}}, {'id': 1, 'result': {'ok': True}}], nullcontext({'ok': True})),
    ([{'id': 1, 'error': {'code': -1, 'message': 'bad'}}], pytest.raises(CodexRefused)),
    ([{'id': 1, 'error': {'code': -1, 'message': 'Server is draining; retry after reconnecting'}}],
     pytest.raises(CodexDraining)),
    ([{'id': None, 'error': {'code': -1, 'message': 'bad'}}], pytest.raises(ConnectionError)),
    ([{'id': 7, 'result': {}}], pytest.raises(ValueError)),
])
async def test_codex_call_routes_the_parsed_reply(frames, outcome):
    connection = CodexConnection(Socket(frames))
    with outcome as expected:
        assert await connection.call(Initialize(clientInfo=ClientInfo(), capabilities=Capabilities())) == expected
        assert (await anext(connection.incoming())).method == 'notice'
    assert not connection.answers


async def test_codex_incoming_rejects_an_unrequested_answer():
    connection = CodexConnection(Socket([{'id': 1, 'result': {}}]))
    with pytest.raises(ValueError):
        await anext(connection.incoming())


@pytest.mark.parametrize('params,method,payload', [
    (Initialize(clientInfo=ClientInfo(name='wire-client'), capabilities=Capabilities()),
     'initialize', {'clientInfo': {'name': 'wire-client', 'version': '2'},
                    'capabilities': {'experimentalApi': True, 'optOutNotificationMethods': []}}),
    (MessageInput(threadId='session', clientUserMessageId='input-id',
                  input=(TextInput(text='keep going'),)),
     'turn/start', {'threadId': 'session', 'clientUserMessageId': 'input-id',
                    'input': [{'type': 'text', 'text': 'keep going'}]}),
])
async def test_generic_call_preserves_concrete_request_payload(params, method, payload):
    socket = Socket([{'id': 1, 'result': {}}])
    await CodexConnection(socket).call(params)
    assert socket.sent == [{'id': 1, 'method': method, 'params': payload}]


async def test_codex_cancelled_call_releases_its_answer():
    entered = asyncio.Event()

    class WaitingSocket(Socket):
        async def receive(self):
            entered.set()
            await asyncio.Future()

    connection = CodexConnection(WaitingSocket([]))
    task = asyncio.create_task(connection.call(Initialize(clientInfo=ClientInfo(), capabilities=Capabilities())))
    await entered.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert not connection.answers


# --- test_codex_delivery_reporting.py ---

@pytest.mark.parametrize('echo_first', [False, True])
async def test_original_input_proof_survives_either_acceptance_order(tmp_path, echo_first):
    root, _, comms, initial, people = _root(tmp_path, direct=True)
    message = initial.message
    binding = Binding(root=str(root), owner=people[2].incarnation, thread='codex-thread', start=Binding.bus_head(str(root)))
    with Binding.open(tmp_path / 'bridge') as db:
        options = CodexOptions(Watch(), StoredBinding(), tmp_path / 'bridge', tmp_path, str(tmp_path / 'unused.sock'))
        bridge = CodexBridge(options, binding.address(), db)
        await options.operation.prepare(bridge)
        original = bridge.attempt(message, UnconfirmedOutcome)
        assert await bridge.coordinator_write(original.begin)
        sent = await bridge.recorded_input(message)
        stream = ItemStream('codex-thread')
        observed = stream.receive(RpcNotification(method='item/completed', params={
            'threadId': 'codex-thread', 'turnId': 'actual-turn', 'completedAtMs': 2000,
            'item': {'type': 'userMessage', 'id': 'actual-input',
                     'clientId': BusClientId(message.message_id).external,
                     'content': [{'type': 'text', 'text': sent}]},
        }))
        if echo_first:
            await observed.observed(bridge)
        await bridge.finish(original, lambda row: replace(row, outcome=AcceptedOutcome))
        if not echo_first:
            await observed.observed(bridge)
        retained, = await bridge.attempts(message.message_id)
        assert retained.outcome is DeliveredOutcome
        assert retained.monitor == ObservedBridgeInput(NativeTurnId('actual-turn'), NativeItemId('actual-input'), 2.0)
        assert not await bridge.coordinator_write(original.begin)
        current, = comms.views.message_notifications_for_references(AllOutcomes(), (message.reference,)).outcomes[message.seq, message.message_id]
        assert current.state.is_consumed()
        assert current.label == current.timed_state(HarnessConsumedProgress.label, 2000)


async def test_a_bridge_frames_a_message_with_its_files_and_an_echo_without_them_confirms_nothing(tmp_path):
    root, _, comms, initial, people = _root(tmp_path, direct=True)
    message = initial.message
    upload = FileUpload('shot.png', 'image/png', 'iVBORw==')
    comms.messaging.files.keep((upload,))
    comms.messaging.files.attach(message.reference, (upload,))
    binding = Binding(root=str(root), owner=people[2].incarnation, thread='codex-thread', start=Binding.bus_head(str(root)))
    with Binding.open(tmp_path / 'bridge') as db:
        options = CodexOptions(Watch(), StoredBinding(), tmp_path / 'bridge', tmp_path, str(tmp_path / 'unused.sock'))
        bridge = CodexBridge(options, binding.address(), db)
        await options.operation.prepare(bridge)
        frame = bridge.incoming_frame(message, await bridge.files_of(message))
        (file,) = comms.messaging.files.of((message.reference,))
        assert frame.text == IncomingFrame(message, (file,)).text
        assert frame.text.endswith('\n\n' + file.mention_in(message.exact_reply_target))
        original = bridge.attempt(message, UnconfirmedOutcome)
        assert await bridge.coordinator_write(original.begin)
        await bridge.recorded_input(message)
        stream = ItemStream('codex-thread')
        body_only = stream.receive(RpcNotification(method='item/completed', params={
            'threadId': 'codex-thread', 'turnId': 'actual-turn', 'completedAtMs': 2000,
            'item': {'type': 'userMessage', 'id': 'actual-input',
                     'clientId': BusClientId(message.message_id).external,
                     'content': [{'type': 'text', 'text': IncomingFrame(message, ()).text}]},
        }))
        await body_only.observed(bridge)
        refused, = await bridge.attempts(message.message_id)
        assert refused.outcome is UnconfirmedOutcome
        assert refused.monitor == MismatchedMonitor('Echoed input does not equal what was sent')


async def test_an_echo_confirms_against_what_was_sent_after_the_bridge_changes(
        tmp_path, monkeypatch):
    """After an install the bridge may render a message differently (its wording changed), yet
    Codex echoes what it was sent: the echo confirms against that, raising nothing. An attempt
    sent before its bridge recorded what it sent settles once, with that reason."""
    root, _, comms, initial, people = _root(tmp_path, direct=True)
    person = comms.messaging.send_user_message(
        ThreadTarget(people[2].name), 'are you reading me', worktree=Checkout(root))
    older = comms.messaging.send('sender', people[2].name, 'sent before the record').message
    binding = Binding(root=str(root), owner=people[2].incarnation, thread='codex-thread',
                      start=Binding.bus_head(str(root)))
    with Binding.open(tmp_path / 'bridge') as db:
        options = CodexOptions(Watch(), StoredBinding(), tmp_path / 'bridge', tmp_path,
                               str(tmp_path / 'unused.sock'))
        bridge = CodexBridge(options, binding.address(), db)
        await options.operation.prepare(bridge)
        for message in (person, older):
            assert await bridge.coordinator_write(bridge.attempt(message, UnconfirmedOutcome).begin)
        sent = await bridge.recorded_input(person)
        monkeypatch.setattr(IncomingFrame, 'HEADER_PREFIX', 'Comms in, reworded · ')
        assert bridge.incoming_frame(person, ()).text != sent
        for message, text in ((person, sent), (older, bridge.incoming_frame(older, ()).text)):
            echo = ItemStream('codex-thread').receive(RpcNotification(
                method='item/completed', params={
                    'threadId': 'codex-thread', 'turnId': 'actual-turn', 'completedAtMs': 2000,
                    'item': {'type': 'userMessage', 'id': f'input-{message.message_id}',
                             'clientId': BusClientId(message.message_id).external,
                             'content': [{'type': 'text', 'text': text}]},
                }))
            await echo.observed(bridge)
        confirmed, = await bridge.attempts(person.message_id)
        assert confirmed.outcome is DeliveredOutcome
        settled, = await bridge.attempts(older.message_id)
        assert settled.monitor == MismatchedMonitor('Sent before its bridge recorded what it sent')


def test_failed_turn_retains_the_original_error_without_an_answer(tmp_path):
    comms = installed_comms(tmp_path / 'root')
    comms.registry.declare(ExternalThread('cli', frozenset(), Checkout(tmp_path)))
    output = ThreadOutput(comms.transcripts.external('cli'), comms.agents)
    stream = ItemStream('codex-thread')
    message = 'Error running remote compact task: This request was blocked by our safety systems. Reason: Potentially unintended activity.'
    notification = RpcNotification(method='turn/completed', params={
        'threadId': 'codex-thread', 'turn': {'id': 'actual-turn', 'status': 'failed',
        'error': {'message': message, 'codexErrorInfo': 'misalignmentPolicyViolation'}},
    })
    assert ItemStream('another-thread').receive(notification) is None
    failure = stream.receive(notification)
    assert isinstance(failure, FailedTurn)
    output.publish_batch([failure])
    page = comms.transcripts.capture_page_read('cli').read()
    notice, = page.events
    assert isinstance(notice, NoticeTranscript)
    assert notice.text == message
    assert not notice.answers_turn
    output.publish_batch([failure])
    assert len(comms.transcripts.capture_page_read('cli').read().events) == 1
    assert stream.receive(RpcNotification(method='turn/completed', params={
        'threadId': 'codex-thread', 'turn': {'id': 'normal', 'status': 'completed', 'error': None},
    })) == FinishedTurn(NativeTurnId('normal'))


# --- test_codex_earlier_pages.py ---

WATCH_LINE = WireModel.adapter(WatchLine.declared_union())


def entry(name, timestamp):
    return {'turnId': 'turn', 'completedAtMs': timestamp,
            'item': {'type': 'agentMessage', 'id': name, 'text': name}}


async def test_pager_requests_two_older_pages_through_the_bridges_real_socket(tmp_path):
    seen = []
    historical_id = MessageId.mint('old-delivery-with-no-retained-attempt')
    historical_input = dict(turnId='old-turn', completedAtMs=4500, item=dict(
        type='userMessage', id='old-bus-input', clientId=BusClientId(historical_id).external,
        content=[dict(type='text', text='An old rendering, not the current IncomingFrame')]))
    pages = {
        None: {'data': [entry('recent2', 5000), historical_input, entry('recent1', 4000)], 'nextCursor': 'p1'},
        'p1': {'data': [entry('older2', 3000), entry('older1', 2000)], 'nextCursor': 'p2'},
        'p2': {'data': [entry('oldest', 1000)], 'nextCursor': None},
    }

    async def serve(request):
        socket = web.WebSocketResponse()
        await socket.prepare(request)
        async for message in socket:
            frame = json.loads(message.data)
            method = frame['method']
            if method == 'initialized':
                continue
            if method == 'initialize':
                result = {'userAgent': 'codex/0.0.0'}
            elif method == 'thread/resume':
                result = {'thread': {'id': 'thread', 'status': {'type': 'idle'}}}
            else:
                assert method == 'thread/items/list'
                cursor = frame['params']['cursor']
                seen.append(cursor)
                result = pages[cursor]
            await socket.send_json({'id': frame['id'], 'result': result})
        return socket

    app = web.Application()
    app.router.add_get('/', serve)
    runner = web.AppRunner(app)
    await runner.setup()
    socket_path = tmp_path.parent / 'codex.sock'
    await web.UnixSite(runner, str(socket_path)).start()
    comms = installed_comms(tmp_path / 'root')
    comms.registry.declare(ExternalThread('cli', frozenset(), Checkout(tmp_path)))
    transcript = comms.transcripts.external('cli')
    frames = asyncio.Queue()
    watching = asyncio.create_task(transcript.watch_requests(
        lambda row: frames.put_nowait(EarlierItems.from_row(row))))
    try:
        binding = Binding(root=str(comms.root), owner=comms.registry.require('cli').incarnation,
                          thread='thread', start=Binding.bus_head(str(comms.root)))
        with Binding.open(tmp_path / 'bridge') as db:
            options = CodexOptions(
                Watch(), StoredBinding(), tmp_path / 'bridge', tmp_path, str(socket_path))
            bridge = CodexBridge(options, binding.address(), db)
            await options.operation.prepare(bridge)
            output = ThreadOutput(transcript, comms.agents)
            output.publish_batch([await update.observed(bridge) async for update in bridge.history()])
            assert await bridge.attempts(historical_id) == ()
            assert seen == [None]
            newest = comms.transcripts.capture_page_read('cli').read()
            assert [event.text for event in newest.events] == ['recent1', 'recent2']
            assert newest.has_older
            with pytest.raises(CoordinationReadUnavailable):
                comms.transcripts.capture_page_read('cli', position=EarlierThan(newest.before)).read()
            request = await asyncio.wait_for(frames.get(), 3)
            # The exact JSON line parser used by the running bridge owns decoding.
            request = WATCH_LINE.validate_json(request.model_dump_json())
            await request.handle(bridge)
            assert seen == [None, 'p1']
            # An already handled frame neither fetches nor republishes the page.
            await request.handle(bridge)
            assert seen == [None, 'p1']
            # Zero is a real external item coordinate, including a pinned read.
            older = comms.transcripts.capture_page_read('cli', position=EarlierThan(newest.before),
                                                        limit=Through(newest.before)).read()
            assert [event.text for event in older.events] == ['older1', 'older2']
            with pytest.raises(CoordinationReadUnavailable):
                comms.transcripts.capture_page_read('cli', position=EarlierThan(older.before)).read()
            request = await asyncio.wait_for(frames.get(), 3)
            await WATCH_LINE.validate_json(request.model_dump_json()).handle(bridge)
            oldest = comms.transcripts.capture_page_read('cli', position=EarlierThan(older.before)).read()
            assert [event.text for event in oldest.events] == ['oldest']
            assert not oldest.has_older
            assert seen == [None, 'p1', 'p2']
            # Existing source coordinates survived both prepends.
            assert [event.text for event in comms.transcripts.capture_page_read(
                'cli', position=EarlierThan(newest.before)).read().events] == ['oldest', 'older1', 'older2']
            assert [event.text for event in comms.transcripts.capture_page_read('cli').read().events] == [
                'oldest', 'older1', 'older2', 'recent1', 'recent2']
            with transcript.snapshot() as connection:
                positions = ExternalItemRow.select(connection, thread=transcript.lookup, order_by=('seq',))
            assert [row.seq for row in positions] == [-2, -1, 0, 1, 2, 3]
            # Resume passes historical inputs through PublishedPage, never live confirmation.
            output.publish_batch([await update.observed(bridge) async for update in bridge.history()])
            assert await bridge.attempts(historical_id) == ()
    finally:
        watching.cancel()
        with suppress(asyncio.CancelledError):
            await watching
        await runner.cleanup()


async def test_rearmed_same_cursor_is_a_new_watch_request(tmp_path):
    comms = wire(tmp_path / 'root')
    comms.registry.declare(NativeThread('cli', frozenset(), Checkout(tmp_path)))
    transcript = comms.transcripts.external('cli')
    output = ThreadOutput(transcript, comms.agents)
    page = ItemsPage.model_validate({'data': [entry('new', 2000)], 'nextCursor': 'p1'}).publication()
    page.publish(output)
    frames = asyncio.Queue()
    watching = asyncio.create_task(transcript.watch_requests(
        lambda row: frames.put_nowait(EarlierItems.from_row(row))))
    try:
        with transcript.reading() as records:
            assert not records.request_earlier(1)  # The local item has not been consumed.
            assert records.request_earlier(0)
        first = await asyncio.wait_for(frames.get(), 3)
        # A reconnect republishes the newest snapshot while the old frame is queued.
        page.publish(output)
        with transcript.reading() as records:
            assert records.request_earlier(0)
        second = await asyncio.wait_for(frames.get(), 3)
        assert first.request.request_id != second.request.request_id
        with transcript.reading() as records:
            assert not records.pending(first) and records.pending(second)
    finally:
        watching.cancel()
        with suppress(asyncio.CancelledError):
            await watching


def test_hidden_page_items_keep_import_events_but_own_no_visible_events(tmp_path):
    page = ItemsPage.model_validate({'data': [{
        'turnId': 't', 'completedAtMs': 1000,
        'item': {'type': 'userMessage', 'id': 'bus',
                 'clientId': BusInput.for_message('thread', MessageId.mint('hidden-page-input'), 'input').clientUserMessageId,
                 'content': [{'type': 'text', 'text': 'Already on the bus'}]},
    }], 'nextCursor': ''}).publication()
    item, = page.items
    assert item.update.page_record(item.turn_id, item.item_id).events == ()
    assert item.update.events[0].text == 'Already on the bus'
    assert page.earlier == EarlierPage('')  # An opaque empty cursor is still a string.


async def test_draining_server_gets_the_same_turn_after_reconnecting(tmp_path):
    """Codex refuses a turn while draining and asks for it again; the input is delivered, not lost."""

    turns = []

    async def serve(request):
        socket = web.WebSocketResponse()
        await socket.prepare(request)
        async for message in socket:
            frame = json.loads(message.data)
            if frame['method'] == 'initialized':
                continue
            if frame['method'] == 'initialize':
                await socket.send_json({'id': frame['id'], 'result': {'userAgent': 'codex/0.0.0'}})
                continue
            assert frame['method'] == 'turn/start'
            turns.append(frame['params'])
            reply = ({'error': {'code': -32000, 'message': 'Server is draining; retry after reconnecting'}}
                     if len(turns) == 1 else {'result': {}})
            await socket.send_json({'id': frame['id'], **reply})
        return socket

    app = web.Application()
    app.router.add_get('/', serve)
    runner = web.AppRunner(app)
    await runner.setup()
    socket_path = tmp_path.parent / 'draining-codex.sock'
    await web.UnixSite(runner, str(socket_path)).start()
    comms = installed_comms(tmp_path / 'root')
    comms.registry.declare(ExternalThread('cli', frozenset(), Checkout(tmp_path)))
    try:
        binding = Binding(root=str(comms.root), owner=comms.registry.require('cli').incarnation,
                          thread='thread', start=Binding.bus_head(str(comms.root)))
        with Binding.open(tmp_path / 'bridge') as db:
            options = CodexOptions(Watch(), StoredBinding(), tmp_path / 'bridge', tmp_path, str(socket_path))
            bridge = CodexBridge(options, binding.address(), db)
            await options.operation.prepare(bridge)
            comms.registry.declare(NativeThread('sender', frozenset(), Checkout(tmp_path)))
            message = comms.messaging.send('sender', 'cli', 'keep going').message
            assert await bridge.coordinator_write(bridge.attempt(message, UnconfirmedOutcome).begin)
            assert await bridge.deliver(message) is AcceptedOutcome
        assert len(turns) == 2 and turns[0] == turns[1]
        assert turns[0]['clientUserMessageId'] == f'comms:{message.message_id}'
    finally:
        await runner.cleanup()


# --- test_edit_evidence.py ---

def original_call():
    arguments = {'file_path': 'owner.py', 'old_string': 'before', 'new_string': 'after'}
    return CliToolArguments.decode(ToolCall('source-call', 'Edit', arguments), arguments)


def assert_edit(edit, clock):
    assert edit.id == 'source-call'
    assert edit.problem == 'P215'
    assert edit.hunks[0].old_text == 'before'
    assert edit.hunks[0].new_text == 'after'
    assert edit.at == clock
    assert '- before' in edit.rendered()
    assert '+ after' in edit.rendered()
    assert clock.clock() in edit.rendered()


def test_native_edit_keeps_its_recorded_time_through_reply_and_presentation():
    timestamp = 1792430000.0
    start, _ = original_call().finished('done', True, 12, timestamp)
    evidence = start.edit_calls('worker', 'P215', 1.0)
    wire = FieldCodec.encode(UnjudgedEdits(evidence))
    presented, = FieldCodec.decode(tuple[Edit, ...], wire['edits'])
    assert_edit(presented, RecordedEventTime(timestamp))
    assert presented.thread == 'worker'
    assert wire['edits'][0]['at'] == FieldCodec.encode(presented.at, EventTime)


def test_recorded_clock_requires_its_original_float():
    with pytest.raises(MalformedRecord):
        FieldCodec.decode(EventTime, {'kind': 'recorded', 'at': None})
    with pytest.raises(ValueError):
        RecordedEventTime(None)


# --- test_external_goal_owner.py ---

@pytest.fixture
def cli(team_bus: Comms) -> ExternalThread:
    thread = team_bus.registry.declare(ExternalThread(
        "cli", frozenset(), Checkout(team_bus.root.parent), process_identity=ProcessIdentity.current()))
    team_bus.registry.register(thread, ConnectedThreadStatus())
    return team_bus.registry.require("cli")


def ask(comms: Comms, thread, request) -> object:
    """What the owner's UI receives for one owner request (CommsOwnerRequestTool)."""
    return ServedCommsOwnerRequestTool(owner=thread.incarnation, request=request).answered(comms).payload


def bus_snapshot(comms: Comms) -> GoalSnapshotReply:
    return GoalSnapshotReply.from_snapshot(comms.goals.goal_snapshot("cli"), UpdateMetadata.of())


def test_the_bus_answers_for_an_external_owner_and_nobody_for_a_stopped_native_one(team_bus, cli):
    snapshot = team_bus.registry.snapshot()
    assert cli.answering_binding(snapshot.owner_binding("cli")) == BusHeldThreadOwnerBinding()
    native = team_bus.registry.declare(NativeThread("stopped", frozenset(), Checkout(team_bus.root.parent)))
    team_bus.registry.register(native, StoppedThreadStatus())
    native = team_bus.registry.require("stopped")
    lease = team_bus.registry.snapshot().owner_binding("stopped")
    assert native.answering_binding(lease) == lease == UnavailableThreadOwnerBinding()


def test_a_viewer_that_predates_the_bus_held_answer_still_decodes_an_external_presentation(team_bus, cli):
    """The phone APK and an installed TUI decode presentations with the codec they shipped
    with, which refuses an unknown binding member ("Unknown ThreadOwnerBinding name"). So the
    wire keeps the registry lease such a viewer has always read for a CLI ("unavailable"), and
    a current viewer derives the bus-held answer from the read thread's kind."""
    published = team_bus.views.thread_presentations(("cli",)).read("cli").published()
    wire = FieldCodec.encode(published)
    assert wire["binding"] == {"kind": "unavailable"}
    assert "bus_held" not in repr(wire)
    received = FieldCodec.decode(type(published), wire)
    assert received.binding == UnavailableThreadOwnerBinding()
    assert received.answering_binding() == BusHeldThreadOwnerBinding()


async def test_mcp_and_the_ui_read_an_external_owner_goal_from_the_bus(team_bus, cli):
    for change in (lambda: None,
                   lambda: team_bus.goals.update_goal("cli", SetGoalAction(text="Ship the CLI goal"))):
        change()
        async with asyncio.timeout(30):
            mcp = await asyncio.to_thread(
                ServedOwnerGoalRead.invoke, team_bus, {"thread": "cli"},
                caller=ToolCaller.from_actor("claude-code"))
            ui = await ReadOwnerOperation(str(team_bus.root), cli.incarnation, OwnerGoalRead()).answer(team_bus)
        assert mcp == FieldCodec.encode(bus_snapshot(team_bus))
        assert isinstance(ui, ReadAnswered)
        assert ui.value == bus_snapshot(team_bus)
        assert ui.value.meta.batch.updates == ()
    assert ui.value.goal.require().text == "Ship the CLI goal"


def test_the_owner_ui_sets_pauses_resumes_edits_and_clears_an_external_goal_and_wakes_the_cli(team_bus, cli):
    pending = lambda: team_bus.bus.pending_count("cli")
    set_reply = FieldCodec.decode(GoalReply, ask(team_bus, cli, SetGoalRuntimeRequest(thread="cli", text="Land it")))
    goal = set_reply.goal
    assert team_bus.registry.require("cli").goal.require() == goal
    woken = pending()
    assert woken >= 1, "an active goal set from the UI wakes the CLI through its inbox"

    def update(status) -> GoalSnapshotReply:
        current = team_bus.registry.require("cli").goal.require()
        return FieldCodec.decode(GoalSnapshotReply, ask(team_bus, cli, UpdateGoalRuntimeRequest(
            thread="cli", goal_id=current.id, expected_revision=current.revision, status=status)))

    paused = update(PausedGoalAction)
    assert paused == bus_snapshot(team_bus)
    assert pending() == woken, "a paused goal holds no turn, so it wakes nobody"
    resumed = update(ActiveGoalAction)
    assert resumed == bus_snapshot(team_bus)
    assert pending() > woken, "resuming wakes the CLI as a nudge does"
    current = team_bus.registry.require("cli").goal.require()
    edited = FieldCodec.decode(GoalSnapshotReply, ask(team_bus, cli, EditGoalRuntimeRequest(
        thread="cli", goal_id=current.id, expected_revision=current.revision, text="Land it today")))
    assert edited.goal.require().text == "Land it today"
    assert (edited.goal.require().id, edited == bus_snapshot(team_bus)) == (goal.id, True)
    history = FieldCodec.decode(RecordedGoalHistory, ask(
        team_bus, cli, GoalHistoryRuntimeRequest(thread="cli", goal_id=AllGoals())))
    assert history == team_bus.goals.recorded_history("cli", AllGoals())
    assert len(history.history) >= 4, "set, pause, resume and edit are recorded revisions"
    cleared = update(ClearGoalAction)
    assert cleared.goal == NoGoal()


def test_a_stale_revision_is_refused_and_retry_wakes_a_blocked_external_goal(team_bus, cli):
    goal = FieldCodec.decode(GoalReply, ask(team_bus, cli, SetGoalRuntimeRequest(thread="cli", text="Land it"))).goal
    with pytest.raises(Exception, match="changed|revision"):
        ask(team_bus, cli, UpdateGoalRuntimeRequest(
            thread="cli", goal_id=goal.id, expected_revision=goal.revision + 1, status=PausedGoalAction))
    blocked = team_bus.goals.update_goal(
        "cli", BlockedGoalAction(progress="waiting on credentials"),
    )
    woken = team_bus.bus.pending_count("cli")
    retried = FieldCodec.decode(GoalReply, ask(team_bus, cli, RetryGoalRuntimeRequest(
        thread="cli", goal_id=blocked.id, expected_revision=blocked.revision))).goal
    assert retried.id == goal.id
    assert retried.revision == blocked.revision + 1
    assert team_bus.bus.pending_count("cli") > woken, "retrying a blocked external goal wakes the CLI"


def test_external_goal_execution_reflects_live_activity_and_fork_inherits_only_real_goals(team_bus, cli):
    team_bus.goals.update_goal("cli", SetGoalAction(text="Fix real goal projection"))
    assert isinstance(team_bus.goals.goal_snapshot("cli").execution, RunnableExecution)
    team_bus.agents.set_activity("cli", ActivityState.WORKING, "running tests")
    assert isinstance(team_bus.goals.goal_snapshot("cli").execution, RunningExecution)
    team_bus.agents.set_activity("cli", ActivityState.IDLE)
    assert isinstance(team_bus.goals.goal_snapshot("cli").execution, RunnableExecution)

    # Forking a parent with NoGoal never manufactures generic "Coordinate assigned work for ..." text.
    idle_parent = team_bus.registry.declare(ExternalThread(
        "idle-parent", frozenset(), Checkout(team_bus.root.parent), process_identity=ProcessIdentity.current()))
    team_bus.registry.register(idle_parent, ConnectedThreadStatus())
    forked_empty = team_bus.registry.register_child("idle-fork", "idle-parent", ForkThread, team_bus.goals)
    assert forked_empty.goal == NoGoal()

    # Forking a parent with a real active goal inherits that real goal text.
    forked_active = team_bus.registry.register_child("active-fork", "cli", ForkThread, team_bus.goals)
    assert forked_active.goal.require().text == "Fix real goal projection"


def test_external_goal_harness_family_and_antigravity_goal_context_injection(team_bus, cli, tmp_path, monkeypatch):
    assert ClaudeBridge.goal_harness is ClaudeGoalHarness
    assert AntigravityBridge.goal_harness is AntigravityGoalHarness
    assert CodexBridge.goal_harness is CodexGoalHarness
    assert ExternalGoalHarness.member_named("inbox") is InboxGoalHarness
    assert ClaudeGoalHarness.supports_stop_continuation() and ClaudeGoalHarness.supports_context_injection()
    assert AntigravityGoalHarness.supports_stop_continuation() and AntigravityGoalHarness.supports_context_injection()
    assert not CodexGoalHarness.supports_stop_continuation() and not CodexGoalHarness.supports_context_injection()

    goal = team_bus.goals.update_goal("cli", SetGoalAction(text="Ship nominal external goal support"))
    cursor, rendered = AntigravityGoalHarness.render_goal_context(team_bus, team_bus.registry.require("cli"))
    assert cursor.goal_id == str(goal.id)
    assert "Ship nominal external goal support" in rendered
    assert "`/goal`" in rendered

    artifact = tmp_path / "artifact"
    artifact.mkdir()
    (artifact / ".agy-thread.json").write_text('{"thread": "cli"}', encoding="utf-8")
    gate = AntigravityRuleGate(
        transcript_path=tmp_path / "transcript.jsonl",
        artifact_dir=artifact,
        cwd=team_bus.root.parent,
        workspace_paths=(team_bus.root.parent,),
    )
    from contextlib import contextmanager
    @contextmanager
    def fake_wire():
        yield team_bus
    monkeypatch.setattr("agent_comms.cli_bridges.antigravity_rule_gate.client_wire", fake_wire)

    first = gate.inject_goal_context(force=False)
    assert len(first) == 1 and "Ship nominal external goal support" in first[0]
    assert gate.inject_goal_context(force=False) == ()
    team_bus.goals.update_goal("cli", PausedGoalAction())
    paused_delta = gate.inject_goal_context(force=False)
    assert len(paused_delta) == 1 and "Paused" in paused_delta[0]


def test_problem_goal_order_derives_text_from_assigned_todos():
    class FakeTodo:
        def __init__(self, pid: str, defect: str) -> None:
            self._pid = pid
            self._defect = defect

        def goal_summary(self) -> str:
            return f"{self._pid}: {self._defect}"

    derived = ProblemGoalOrder.derived_text((FakeTodo("P10", "Fix scroll jank"), FakeTodo("P11", "Fix tab close")))
    assert derived == "P10: Fix scroll jank\nP11: Fix tab close"


# --- test_harness_receipt_context.py ---

@pytest.mark.parametrize(('outcome', 'monitor', 'consumed'), (
    (UnconfirmedOutcome, UnrecordedMonitor(), False),
    (EmittedOutcome, UnrecordedMonitor(), False),
    (FilteredOutcome, UnrecordedMonitor(), False),
    (DeliveredOutcome, UnrecordedMonitor(), False),
    (AcceptedOutcome, UnrecordedMonitor(), False),
    (PersistedOutcome, UnrecordedMonitor(), False),
    (DeliveredOutcome, ObservedMonitor(transcript_record('complete-original'), 1791964800.125), True),
))
def test_only_retained_complete_body_proof_promotes_consumption(
    tmp_path, outcome, monitor, consumed,
):
    """This exercises projection of recorded evidence, not transcript acquisition.

    Complete body/sender/part acquisition is protected by test_monitor_delivery;
    an unproved old Delivered row deliberately stays unproved here.
    """
    _path, _root_id, comms, initial, _people = _root(tmp_path, direct=True)
    source = initial.message
    recipient, = comms.bus.bus.delivery(source.seq).recipients
    attempt = HarnessDelivery(ClaudeBridge, recipient.recipient_lookup,
                              source.message_id, source.seq, UnconfirmedOutcome)
    with Coordination(comms.root / 'coordination.sqlite3') as store:
        with store.session.writing() as db:
            assert attempt.begin(store.assignments, db)
            recorded = attempt.apply(
                lambda row: replace(row, outcome=outcome, monitor=monitor),
                store.assignments, db,
            )
        with store.session.writing() as db:
            assert not attempt.begin(store.assignments, db)
            retained, = recorded.stored(db)
            assert retained == recorded
    current, = comms.views.message_notifications_for_references(
        AllOutcomes(), (source.reference,),
    ).outcomes[source.seq, source.message_id]
    assert current.state.is_consumed() is consumed
    assert current.answer == UnansweredResponse()
    assert not current.displayed_to
    assert recorded.monitor == monitor
    if consumed:
        assert current.label == current.timed_state(HarnessConsumedProgress.label, 1791964800125)


def _record_attempt(ledger: InputDispositions, attempt: ReservedInput) -> None:
    ledger.record_originals(attempt)


def _start_attempt(ledger: InputDispositions, attempt: ReservedInput) -> None:
    _record_attempt(ledger, attempt)
    turn, native = TurnId.mint(), InputId.mint()
    assert ledger.bind(attempt.key, claim_scope=attempt.claim_generation,
                       turn_id=turn, native_id=native, text=attempt.source_text)
    assert ledger.started(attempt.key, turn_id=turn, native_id=native, text=attempt.source_text)


@pytest.mark.parametrize(("record", "retained_attempts"), (
    (lambda ledger, attempt: None, 1),
    (_record_attempt, 1),
    (_start_attempt, 0),
))
def test_selected_coordinator_materializer_uses_the_original_unresolved_projection(
    tmp_path, record: Callable[[InputDispositions, ReservedInput], None], retained_attempts: int,
):
    """Original absence stays visible; a stored completed input cannot resurrect."""
    path, _root_id, comms, initial, people = _root(tmp_path, direct=True)
    recipient, = initial.recipients
    original = HarnessDelivery(ClaudeBridge, recipient.recipient_lookup,
                               initial.message.message_id, initial.message.seq, EmittedOutcome)
    with Coordination(CoordinationStore.path_in(path)) as store:
        with store.session.writing() as db:
            assert original.begin(store.assignments, db)
    entry = comms.registry.store.snapshot_with_authority().snapshot.entry(people[2].name)
    ledger = InputDispositions(path)
    attempt, = ledger.harness_attempts((entry,))
    record(ledger, attempt)
    expected = ledger.unresolved((entry,))
    coordinator_before = CoordinationStore.path_in(path).read_bytes()
    bus_before = comms.bus.bus.revision
    copy = PracticeCopy(path, tmp_path / "selected-inputs")
    copy.include((Bus.path_in(path), ledger.path))
    selected = copy.include_inputs((entry,), maximum_bytes=3 * 2**30)
    assert selected == expected
    assert InputDispositions(copy.path).unresolved((entry,)) == expected
    with closing(CoordinationStore.read_snapshot(CoordinationStore.path_in(copy.path))) as db:
        retained = tuple(HarnessDelivery.select(db))
    assert len(retained) == retained_attempts
    assert all(row == original for row in retained)
    assert CoordinationStore.path_in(path).read_bytes() == coordinator_before
    assert comms.bus.bus.revision == bus_before


# --- test_hook_bridge_swap.py ---

RECORD = WatchRecord("colleague", "/bus", ("agent-comms-claude-bridge", "watch"), Path("/bus"))


class RecordingProgram:
    """The hook program's three answers, recorded instead of printed."""

    absent_calls = []

    @classmethod
    def wire_name(cls) -> str:
        return "read_gate"

    @classmethod
    def absent(cls, record, error) -> None:
        cls.absent_calls.append(error)


def hold_claim(claim, ready, release) -> None:
    with claim.held(RECORD):
        ready.set()
        release.wait()


def test_a_swapping_socket_that_never_answers_lets_the_program_answer_alone(
    bridge_home: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    endpoint = SessionEndpoint("session", bridge_home)
    endpoint.path.parent.mkdir(parents=True, exist_ok=True)
    endpoint.record_path.write_text(RECORD.to_json())

    # The claim is held by another process, as an installer holds it across its restart.

    claim = WatchClaim("session", bridge_home)
    context = multiprocessing.get_context("fork")
    ready, release = context.Event(), context.Event()
    holder = context.Process(target=hold_claim, args=(claim, ready, release))
    holder.start()
    try:
        assert ready.wait(5), "claim holder did not start"
        # A listening socket that accepts and never answers: exactly a bridge mid-swap.
        listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        listener.bind(str(endpoint.socket_path))
        listener.listen(1)
        try:
            monkeypatch.setattr(SwappingSession, "wait", 0.6)
            RecordingProgram.absent_calls.clear()
            SwappingSession(endpoint).invoke(RecordingProgram, {})
        finally:
            listener.close()
    finally:
        release.set()
        holder.join(5)
        holder.close()

    assert len(RecordingProgram.absent_calls) == 1, "the hook must end in the program's own answer"


class ReportingProgram(ClaudeHookProgram):
    """A real hook program: its answers are the ones a session failure reaches."""

    events = ("Stop",)

    @classmethod
    def run(cls, record) -> None:
        """Nothing to do: these tests exercise how its failures are reported."""


def test_a_written_failure_prints_its_own_report_without_a_traceback(capsys):
    """A failure that names its recovery is read for those words; stack frames around them
    teach the reader to skim the whole line, which is how a dead bridge went unnoticed."""
    with pytest.raises(SystemExit) as refused:
        ReportingProgram.refused(NoSessionBridge("session-under-test"))
    reported = capsys.readouterr().err
    assert refused.value.code == ReportingProgram.failure_status()
    assert "Traceback" not in reported
    assert reported.startswith("No session bridge is running for session session-under-test")
    assert ConnectCommand.program.name in reported, "the report keeps the recovery it names"


def test_an_unreported_error_still_shows_its_traceback(capsys):
    """Nobody wrote this one a report, so the frames it was raised from are its only account."""
    try:
        raise ValueError("no report was written for this")
    except ValueError as error:
        with pytest.raises(SystemExit):
            ReportingProgram.failed(error)
    reported = capsys.readouterr().err
    assert "Traceback" in reported
    assert "no report was written for this" in reported


# --- test_session_bridge.py ---

def test_bridge_log_timestamps_each_line_including_fragmented_writes_and_tracebacks():
    import io
    import traceback
    output = io.StringIO()
    log = BridgeLog(output)
    log.write('partial ')
    print('line\nnext line', file=log, flush=True)
    traceback.print_exception(ValueError('terminal failure'), file=log)
    bodies = []
    for line in output.getvalue().splitlines():
        stamp, body = line.split(' ', 1)
        assert datetime.fromisoformat(stamp).tzinfo is not None
        bodies.append(body)
    assert bodies == ['partial line', 'next line', 'ValueError: terminal failure']


@pytest.mark.asyncio
@pytest.mark.parametrize('wire_reply', (
    b'',
    (FieldCodec.compact(FieldCodec.encode(SessionReady())) + '\n').encode(),
))
async def test_monitor_startup_eof_is_loud_before_reply_or_probe(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, wire_reply: bytes) -> None:
    # A real endpoint is short (WatchClaim.socket_path); a pytest temp directory need not be.
    monkeypatch.chdir(tmp_path)
    endpoint = Path('startup.sock')

    async def close_at_startup(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            await reader.readline()
            writer.write(wire_reply)
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    server = await asyncio.start_unix_server(close_at_startup, path=endpoint)
    async with server:
        with pytest.raises(SessionConnectionClosed):
            await anext(AttachMonitor().lines(endpoint))


def test_reply_read_translates_timeout_before_the_borrowed_connection_exits():
    reader, writer = socket.socketpair()
    with reader, writer, reader.makefile('rb') as stream:
        reader.settimeout(.025)
        with pytest.raises(SessionRequestTimeout):
            InspectSession().read_reply(stream)


def test_enrol_is_idempotent_and_refuses_another_command(tmp_path, monkeypatch):
    monkeypatch.setenv('HOME', str(tmp_path))
    claim = WatchClaim('session')
    record = WatchRecord('viewer', str(tmp_path), ('bridge', 'watch'), tmp_path)
    claim.enrol(record)
    assert claim.state().record == record
    with claim.held(record):
        claim.enrol(record)
        with pytest.raises(SessionCommandError, match='bridge watch.*Stop that'):
            claim.enrol(WatchRecord('viewer', str(tmp_path), ('other', 'watch'), tmp_path))
        assert not claim.has_reader()
        with claim.reader_held():
            assert claim.has_reader()


def test_a_first_binding_without_a_root_is_refused_by_name(tmp_path):
    with Binding.open(tmp_path) as db:
        with pytest.raises(Exception, match="root") as refused:
            GivenBinding({"bus": "unit-a"}).bind(db)
    assert not isinstance(refused.value, KeyError)


# --- test_session_bridge_owner.py ---

def test_session_start_hook_exit_preserves_the_recorded_owner_for_install_pause(
        tmp_path, bridge_home, source_programs):
    home = bridge_home
    session = 'copied-session'
    comms = installed_comms(tmp_path / 'bus')
    # The source programs run the hook's bridge, so their runtime owns the root it attaches to.
    RootRuntime.publish(comms.root, source_programs.runtime)
    comms.registry.declare(ExternalThread(
        'bridge-copy', frozenset(), Checkout(tmp_path)))
    transcript = tmp_path / f'{session}.jsonl'
    transcript.write_text('')
    base_state = WatchClaim.directory(home).parent / 'claude-bridge-owner'
    state = base_state / 'bridge-copy'
    binding = Binding(root=str(comms.root), owner=comms.registry.require('bridge-copy').incarnation,
                      thread=session, start=Binding.bus_head(str(comms.root)))
    with Binding.open(state) as db:
        binding.bind(db)
    claim = WatchClaim(session, home)
    claim.enrol(WatchRecord(binding.bus, binding.root, (
        str(source_programs.script(claude.main)), 'watch', '--state', str(state)), base_state))
    current = home / LaunchRuntime.current_pointer().relative_to(Path.home())
    current.parent.mkdir(parents=True)
    current.symlink_to(source_programs.prefix, target_is_directory=True)
    packet = tmp_path / 'session-start.json'
    packet.write_text(json.dumps(dict(
        session_id=session, hook_event_name='SessionStart', transcript_path=str(transcript))))
    env = {**os.environ, 'HOME': str(home), 'CLAUDE_CODE_SESSION_ID': session}
    env.pop('CLAUDE_PID', None)
    # An unenrolled hook must not even request owner authority.
    def unexpected_serve():
        raise AssertionError('Unclaimed serve was constructed')

    unclaimed = WatchClaim('not-enrolled', home)
    unclaimed.state().connect(
        unexpected_serve, lambda operation: VerifySession(owner=operation.owner))
    owner_log = tmp_path / 'owner.log'
    dealt_output = tmp_path / 'session-deal.json'
    # This ordinary shell remains alive but is not a child subreaper. The hook
    # really exits, so its serve cannot retain the shell owner's ancestry.
    shell = (
        'export CLAUDE_PID=$$; "$1" < "$2" > "$3" & hook=$!; '
        'wait "$hook" || exit "$?"; printf "%s\\n" "$hook"; read -r finish || :'
    )
    with owner_log.open('wb') as errors, subprocess.Popen(
            ('/bin/sh', '-c', shell, 'session-owner',
             str(source_programs.script(hook_session.SessionHook.main)), str(packet), str(dealt_output)),
            env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=errors) as owner:
        try:
            assert select.select((owner.stdout,), (), (), 40)[0], owner_log.read_text()
            line = owner.stdout.readline()
            assert line, owner_log.read_text()
            hook_pid = int(line)
            assert json.loads(dealt_output.read_text())["hookSpecificOutput"]["additionalContext"]
            assert transcript.with_suffix(".deal.json").exists()
            expected = ProcessIdentity.capture(owner.pid)
            observed = InspectSession().information(claim.socket_path)
            assert observed.owner == expected
            assert owner.poll() is None
            assert observed.process.alive()
            # An unexpected exception in one real request must not cancel the resident group.
            with pytest.raises(SessionRefusedError, match='FileNotFoundError'):
                SkillRequest(payload=dict(
                    session_id=session, hook_event_name='SessionStart', source='compact',
                    transcript_path=str(tmp_path / 'missing-transcript.jsonl'),
                )).exchange(claim.socket_path)
            assert InspectSession().information(claim.socket_path).process == observed.process
            assert observed.process.alive()
            with pytest.raises(ProcessLookupError):
                ProcessIdentity.capture(hook_pid)
            # This is exactly the relationship the old implementation rejected.
            with pytest.raises(IdentityMismatchError):
                expected.require_ancestor_of(observed.process.pid)
            with pytest.raises(ValueError, match='different'):
                VerifySession(owner=replace(expected, start_time=expected.start_time + 1)).exchange(
                    claim.socket_path)
            with pytest.raises(RuntimeError, match='older watch'):
                Serve.launch(claim, lambda: ProcessIdentity.capture(os.getpid()), transcript)
            assert observed.process.alive()
            (bridge,) = SessionBridge.running(home)
            with ExitStack() as resources:
                paused = bridge.pause(resources)
                assert paused.bridge.observed.owner == expected
                assert isinstance(claim.state(), LiveWatch)
                assert owner.poll() is None
            # Installer EOF stops the retired process; it grants no replay or
            # fallback launch. Waiting on its identity does not require parenthood.
            asyncio.run(asyncio.wait_for(observed.process.wait_exited(), 15))
        finally:
            owner.stdin.close()


@pytest.mark.parametrize("program", tuple(
    program for declaration in SessionHookProgram.descendants()
    for program in declaration.installation_members() if program.failure_status() == 2
))
@pytest.mark.parametrize(("suffix", "tool"), (
    ("", "Bash"),
    ("; echo unrelated", "Bash"),
    ("", "Read"),
))
def test_a_lapsed_bridge_stops_no_tool(
        tmp_path, bridge_home, source_programs, program, suffix, tool):
    """A down bridge stops bus delivery, not the session, including the call that repairs it."""
    session = 'lapsed-permission'
    claim = WatchClaim(session, bridge_home)
    claim.enrol(WatchRecord('copy', str(tmp_path / 'bus'), (), tmp_path / 'state'))
    command = f'{ConnectCommand.program.name} {ConnectCommand.command_name()}{suffix}'
    packet = dict(session_id=session, hook_event_name='PreToolUse',
                  transcript_path=str(tmp_path / 'session.jsonl'), tool_name=tool,
                  tool_input={'command': command})
    result = subprocess.run((str(source_programs.script(program.main)),),
                            input=json.dumps(packet), capture_output=True, text=True,
                            env={**os.environ, 'HOME': str(bridge_home)}, timeout=10)
    assert result.returncode == 0, result.stderr


def down_packet(session, claim, tmp_path, tool, command):
    claim.enrol(WatchRecord('copy', str(tmp_path / 'bus'), (), tmp_path / 'state'))
    return dict(session_id=session, hook_event_name='PreToolUse',
                transcript_path=str(tmp_path / 'session.jsonl'), tool_name=tool,
                tool_input={'command': command})


def test_a_lapsed_bridge_still_refuses_a_merge_bypass(tmp_path, bridge_home, source_programs):
    """The merge guard needs no bridge to judge a command, so an outage does not open it."""
    session = 'lapsed-merge'
    packet = down_packet(session, WatchClaim(session, bridge_home), tmp_path, 'Bash',
                         'gh pr merge 1 --admin --merge')
    result = subprocess.run((str(source_programs.script(QueueBypassGuard.main)),),
                            input=json.dumps(packet), capture_output=True, text=True,
                            env={**os.environ, 'HOME': str(bridge_home)}, timeout=30)
    assert 'Merge bypass refused' in result.stdout + result.stderr


def test_a_stuck_bridge_holding_its_claim_stops_no_tool(tmp_path, bridge_home, source_programs):
    """2026-11-04: an install left the old bridge alive with no socket, and every tool call waited
    30 seconds and then failed, the command that would repair it included."""
    session = 'stuck-permission'
    claim = WatchClaim(session, bridge_home)
    packet = down_packet(session, claim, tmp_path, 'Read', ':')
    with claim.claim.claimed():
        started = time.monotonic()
        result = subprocess.run((str(source_programs.script(ReadGateProgram.main)),),
                                input=json.dumps(packet), capture_output=True, text=True,
                                env={**os.environ, 'HOME': str(bridge_home)}, timeout=20)
    assert result.returncode == 0, result.stderr
    assert time.monotonic() - started < SwappingSession.wait + 5
    assert ConnectCommand.command_name() in json.loads(
        result.stdout)['hookSpecificOutput']['additionalContext']


def test_held_hook_waits_for_the_socket_successor(tmp_path, bridge_home, source_programs):
    """An exec-held claim's short socket gap is not an unbound session or a denied tool."""
    session = 'swapping-permission'
    claim = WatchClaim(session, bridge_home)
    claim.enrol(WatchRecord('copy', str(tmp_path / 'bus'), (), tmp_path / 'state'))
    packet = dict(session_id=session, hook_event_name='PreToolUse',
                  transcript_path=str(tmp_path / 'session.jsonl'), tool_name='Bash',
                  tool_input={'command': ':'})

    def successor():
        time.sleep(.2)
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server:
            server.settimeout(10)
            server.bind(str(claim.socket_path))
            server.listen()
            with server.accept()[0] as peer, peer.makefile('rb') as stream:
                request = json.loads(stream.readline())
                assert request['type'] == ReadGateProgram.wire_name()
                peer.sendall(json.dumps({'type': HookAnswer.request,
                                         'stdout': 'successor answered\n'}).encode() + b'\n')

    try:
        with claim.claim.claimed(), ThreadPoolExecutor(1) as pool:
            served = pool.submit(successor)
            result = subprocess.run((str(source_programs.script(ReadGateProgram.main)),),
                                    input=json.dumps(packet), capture_output=True, text=True,
                                    env={**os.environ, 'HOME': str(bridge_home)}, timeout=15)
            served.result(timeout=10)
            assert result.returncode == 0, result.stderr
            assert result.stdout == 'successor answered\n'
    finally:
        claim.socket_path.unlink(missing_ok=True)


# --- test_transcript_event_time.py ---

@pytest.mark.parametrize("stamp", ["2026-09-28T23:12:33.123Z", "2026-09-28T19:12:33.123-04:00"])
def test_original_record_clock_survives_split_and_routed_projection(tmp_path, stamp):
    comms = installed_comms(tmp_path / "wire")
    for name in ("peer", "owner"):
        comms.registry.declare(NativeThread(name, frozenset(), Checkout(tmp_path)))
    requests = tuple(
        comms.messaging.send("peer", "owner", text).message for text in ("first", "second")
    )
    entry = NativeEntry.from_wire(
        {
            "type": "message",
            "timestamp": stamp,
            "message": {
                "role": "user",
                "content": [
                    {"type": "text", "text": "native prompt"},
                    {"type": "image", "data": "aGVsbG8=", "mimeType": "image/png"},
                ],
            },
        }
    )
    expected = datetime.fromisoformat(stamp).timestamp()
    for context in (TranscriptProjection(position=0), TranscriptProjection(position=0, routing=TurnRouting(requests))):
        events = entry.events(context)
        assert len(events) == 2
        assert all(event.timestamp == expected for event in events)
        assert entry.timestamp == RecordedTimestamp(stamp)  # Native external field stays exact.
    compacted = NativeEntry.from_wire(
        {"type": "compaction", "timestamp": stamp, "summary": "kept context"}
    )
    assert compacted.events(TranscriptProjection(position=0))[0].timestamp == expected

    first = AssistantTranscript("start", timestamp=expected, position=0)
    assert first.merge(replace(first, text="continued")).timestamp == expected
    assert first.merge(replace(first, timestamp=expected + 1)) is None


@pytest.mark.parametrize("stamp", [None, "not-a-time", "2026-09-28T23:12:33"])
def test_an_entry_without_an_absolute_recorded_clock_is_refused(stamp):
    with pytest.raises(MalformedRecord):
        NativeEntry.from_wire(
            {"type": "message", "timestamp": stamp, "message": {"role": "user", "content": "preserved"}}
        )


@pytest.mark.parametrize('source', ('claude', 'codex'))
@pytest.mark.parametrize('stamp', (None, 'missing'))
def test_external_source_without_a_time_refuses_before_event_construction(source, stamp):
    from pydantic import ValidationError


    record = ({'uuid': transcript_record('record'), 'position': 0} if source == 'claude' else
              {'type': 'response_item', 'payload': {'type': 'message', 'role': 'assistant', 'content': []}})
    if stamp is None:
        record['timestamp'] = None
    decode = TimedRecord.model_validate if source == 'claude' else ROLLOUT_RECORD.validate_python
    with pytest.raises(ValidationError) as refused:
        decode(record)
    assert any(isinstance(error.get('ctx', {}).get('error'), UnrecordedTimeError)
               for error in refused.value.errors())


def test_codex_rollout_projects_the_enclosing_record_clock():

    record = ROLLOUT_RECORD.validate_python({
        'type': 'response_item', 'timestamp': '2026-10-19T18:00:00Z',
        'payload': {'type': 'message', 'role': 'assistant', 'id': 'item',
                    'content': [{'text': 'saved source text'}]},
    })
    update, = record.updates(RolloutState(), 17)
    assert update.events[0].timestamp == datetime.fromisoformat('2026-10-19T18:00:00Z').timestamp()


def test_malformed_shell_words_refuse_instead_of_reaching_any_rule(tmp_path):

    with pytest.raises(ValueError):
        tuple(ShellInvocation.parse('uv pip install package "unterminated', tmp_path))


