"""A following message interrupted before native send returns to selected work."""

from __future__ import annotations

import asyncio
from functools import partial

import pytest

from agent_comms.coordination.assignment_states import DeferredAssignment, FullPendingAssignment
from agent_comms.coordination.cohort import pending_sealed_assignments
from agent_comms.coordination.cohort_foreground import AcceptsDeliveries
from agent_comms.coordination.coordinator import Coordination
from agent_comms.coordination.database import CoordinationStore
from agent_comms.execution.input_attempt import NotSentInput
from agent_comms.execution.queued_input import DeliveredInput
from agent_comms.nominal.field_codec import InputId, TurnId
from agent_comms.storage.file_observation import FileRevision
from conftest import publish_initial
from stored_inputs import stored_inputs
from test_acp_private_nk_delivery import _session
from test_coordinated_runtime import tmp_path as private_root_fixture

tmp_path = private_root_fixture


async def reserve_one(comms, agent, root_id, owner, body):
    """Publish one message to the owner and reserve it, as an owner that died after the
    reservation and before the queue handoff left it: the storage operation runs without
    its live result being placed."""
    message = publish_initial(comms, "sender", owner.name, body)
    store_path = comms.root / "coordination.sqlite3"
    lookup = owner.incarnation.lookup
    await AcceptsDeliveries(
        bus=comms.bus, root_id=root_id, thread_name=owner.name,
    ).accepted(store_path)
    with Coordination(str(store_path)) as store:
        assignments = pending_sealed_assignments(store, lookup)
        deliveries = comms.bus.bus.deliveries_for_references(
            tuple(row.source for row in assignments))
    reserved = []
    await Coordination.run_worker(partial(
        DeliveredInput.reserve_pending, agent.inputs, owner.name, root_id,
        tuple(zip(deliveries, assignments, strict=True)), (), reserved,
    ))
    (item, _content), = reserved
    return message, item, assignments[0], store_path, lookup


@pytest.mark.parametrize("native_bound", [False, True])
async def test_interrupted_following_delivery_recovers_only_before_native_send(
    tmp_path, native_bound,
):
    comms, agent, root_id, session_id = _session(tmp_path)
    owner = comms.registry.require("beta")
    message, item, assignment, store_path, lookup = await reserve_one(
        comms, agent, root_id, owner, "must survive selection")
    with Coordination(str(store_path)) as store:
        paused = store.assignments.get(assignment.assignment_id)
    assert isinstance(paused.lifecycle, DeferredAssignment)
    assert paused.lifecycle.execution_id is None

    row = stored_inputs(agent.inputs.dispositions.root).lookup(item.key)
    assert not row.is_natively_bound()
    if native_bound:
        leased = comms.agents.begin_turn(owner.name, TurnId('9c4c7984ba66b4cb4fc11ce230b963d3'))
        assert agent.inputs.dispositions.bind(
            item.key,
            claim_scope=row.claim_generation,
            turn_id=leased.thread.require_turn_lease().turn_id,
            native_id=InputId("a" * 32),
            text=row.source_text,
        )
        assert comms.agents.finish_turn(leased.turn_lease)

    if not native_bound:
        agent.inputs.state(session_id).queued = {item.input_id: item}
        assert await DeliveredInput.recover_interrupted(
            agent.inputs, agent.inputs.state(session_id), comms.registry.entry(owner.name).entry, root_id,
        ) == 0
        agent.inputs.state(session_id).queued = {}

    recovered = await DeliveredInput.recover_interrupted(
        agent.inputs, agent.inputs.state(session_id), comms.registry.entry(owner.name).entry, root_id,
    )
    with Coordination(str(store_path)) as store:
        current = store.assignments.get(paused.assignment_id)
        pending = pending_sealed_assignments(store, lookup)
    if native_bound:
        assert recovered == 0
        assert isinstance(current.lifecycle, DeferredAssignment)
        assert not pending
    else:
        assert recovered == 1
        assert isinstance(current.lifecycle, FullPendingAssignment)
        assert tuple(row.assignment_id for row in pending) == (current.assignment_id,)
        assert isinstance(stored_inputs(agent.inputs.dispositions.root).lookup(item.key), NotSentInput)

    assert message.seq == current.wire_seq
    await agent.shutdown()


async def test_empty_delivery_recovery_does_not_wait_for_sql_writer(tmp_path):
    comms, agent, root_id, session_id = _session(tmp_path)
    entry = comms.registry.entry("beta").entry
    try:
        with Coordination(str(comms.root / "coordination.sqlite3")) as store, store.session.writing():
            assert await asyncio.wait_for(DeliveredInput.recover_interrupted(
                agent.inputs, agent.inputs.state(session_id), entry, root_id,
            ), 1) == 0
    finally:
        await agent.shutdown()


async def test_recovery_without_paused_assignments_is_read_only(tmp_path):

    comms, agent, root_id, session_id = _session(tmp_path)
    owner = comms.registry.require("beta")
    _message, item, _assignment, store_path, _lookup = await reserve_one(
        comms, agent, root_id, owner, "unbound recovery source")
    with Coordination(str(store_path)) as store:
        store.assignments.restore_unbound_delivery(item.assignment)
    path = CoordinationStore.path_in(comms.root)
    path.chmod(0o400)
    before = FileRevision.capture(path)
    try:
        assert await DeliveredInput.recover_interrupted(
            agent.inputs, agent.inputs.state(session_id), comms.registry.entry("beta").entry, root_id,
        ) == 0
        assert FileRevision.capture(path) == before
        assert path.stat().st_mode & 0o777 == 0o400
    finally:
        path.chmod(0o600)
        await agent.shutdown()
