"""Regression tests for usage-limit non-retryability and deferred wake storm."""

import asyncio
from types import SimpleNamespace

import pytest

from agent_comms.coordination.assignment_states import DeferredAssignment, FullPendingAssignment
from agent_comms.coordination.errors import IdentityConflict
from agent_comms.execution.input_drain import (
    DrainedSession,
    DrainOwed,
    InboxSettled,
    InputDrain,
    NoPrivateObservation,
)
from agent_comms.execution.native_arguments import SelectedModel
from agent_comms.execution.selected.source_batch import SelectedSource, SelectedSourceBatch
from agent_comms.execution.turn_failure import (
    ModelRequestFailed,
    NativePiTerminalFailure,
    ProviderBurstLimited,
    RetryableModelRequestFailure,
)
from agent_comms.messaging.messages import InfoKind, Message
from agent_comms.nominal.field_codec import AcpSessionId, AssignmentId
from agent_comms.waking.wake_policy import FullWake


def test_usage_limit_is_not_classified_as_retryable_burst_limit():
    for text in (
        "The usage limit has been reached",
        "Codex error: The usage limit has been reached",
        "OpenAI error: The usage limit has been reached.",
    ):
        failure = ModelRequestFailed.from_diagnostics(text, ())
        assert type(failure) is ModelRequestFailed
        assert not isinstance(failure, RetryableModelRequestFailure)
        terminal = NativePiTerminalFailure(
            text, None, SelectedModel("openai-codex", "gpt-6.1-sol"), failure,
        )
        assert "The usage limit has been reached" in terminal.public_message

    burst = ModelRequestFailed.from_diagnostics("Codex error: 429 rate limit exceeded", ())
    assert isinstance(burst, ProviderBurstLimited)
    assert isinstance(burst, RetryableModelRequestFailure)


def test_first_route_isolates_deferred_execution_cohort_from_new_arrivals():
    class _ReadCtx:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    class _FakeStore:
        def __init__(self, rows):
            self._rows = rows
            self.session = SimpleNamespace(read=lambda: _ReadCtx())

        def get(self, assignment_id):
            return self._rows[assignment_id]

    def _row(assignment_id, wire_seq, lifecycle):
        return SimpleNamespace(
            assignment_id=assignment_id,
            wire_seq=wire_seq,
            recipient_lookup="recipient-lookup",
            lifecycle=lifecycle,
            require_committed_source=lambda delivery: None,
        )

    id1 = AssignmentId("a" * 32)
    id2 = AssignmentId("b" * 32)
    id3 = AssignmentId("c" * 32)
    deferred = DeferredAssignment.build(FullWake(), "wirev1deferred", "#nra")
    unengaged = FullPendingAssignment.build(FullWake(), None, None)
    store = _FakeStore({
        id1: _row(id1, 10, deferred),
        id2: _row(id2, 11, unengaged),
        id3: _row(id3, 12, deferred),
    })

    def _delivery(seq):
        return SimpleNamespace(message=Message("sender", "#nra", f"msg {seq}", InfoKind))

    sources = (
        SelectedSource(id1, store, _delivery(10)),
        SelectedSource(id2, store, _delivery(11)),
        SelectedSource(id3, store, _delivery(12)),
    )
    batch = SelectedSourceBatch.first_route(sources)
    assert batch.assignment_ids == (id1, id3)

    with pytest.raises(IdentityConflict):
        SelectedSourceBatch.first_route(())


@pytest.mark.asyncio
async def test_failed_wake_keeps_settled_inbox_note_while_cancelled_voids_it():
    inputs = object.__new__(InputDrain)
    sid = AcpSessionId("session-1")
    settled = InboxSettled(NoPrivateObservation())
    state = DrainedSession(identifier=sid, inbox=settled)
    inputs.drained = {sid: state}

    async def boom():
        raise RuntimeError("boom")

    task = asyncio.create_task(boom())
    inputs.register_wake(sid, task)
    with pytest.raises(RuntimeError):
        await task
    await asyncio.sleep(0)
    assert state.wake_task is None
    assert state.inbox == settled

    async def hang():
        await asyncio.sleep(10)

    cancel_task = asyncio.create_task(hang())
    inputs.register_wake(sid, cancel_task)
    cancel_task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await cancel_task
    await asyncio.sleep(0)
    assert state.wake_task is None
    assert isinstance(state.inbox, DrainOwed)
