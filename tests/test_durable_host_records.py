"""Typed durable JSONL ingress and real-host replies, without provider work."""
import asyncio
import json
import os

import pytest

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
from agent_comms.execution.native_session_files import NativeModelConfiguration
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
from agent_comms.execution.pi_wire import RequestId
from agent_comms.execution.provider_records import ReportedText
from agent_comms.execution.session_file import RegistrySessionLocation
from agent_comms.execution.turn_item import PiRequestKey
from agent_comms.nominal.field_codec import FieldCodec, MalformedRecord
from agent_comms.projects.checkouts import Checkout
from agent_comms.registry.threads import NativeThread
from agent_comms.registry.thread_model import DeclaredModel
from agent_comms.storage.recorded_time import UnrecordedTimeError
from agent_comms.transport.tool_declaration import ReadAction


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
    configuration = RestartEnvironment.inherit(os.environ).native_config
    selected = SelectedModel("openai-codex", "gpt-5.6-sol")
    NativeModelConfiguration.set_context_window(configuration, selected, 1_050_000)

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

            NativeModelConfiguration.set_context_window(configuration, selected, 900_000)
            await host.request(SetModel(provider=selected.provider, model_id=selected.model))
            after = (await host.request(GetSessionStats())).context_usage
            assert after.value.context_window.matches(900_000)
        finally:
            await backend.close_idle()

    asyncio.run(journey())
