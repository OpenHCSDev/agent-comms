"""Goal absence is dispatched before work; a clear never revives a turn's goal."""

import asyncio
import os
import pickle
from contextlib import ExitStack, contextmanager
from dataclasses import replace
from functools import partial

import pytest
from python_introspect.nominal.field_codec import FieldCodec

from agent_comms.coordination.errors import Refused
from agent_comms.errors import UnresolvedAttemptError
from agent_comms.execution import agent_events as events
from agent_comms.execution.goal_turn_permit import NoLaunchPermit
from agent_comms.execution.launch_runtime import LaunchRuntime
from agent_comms.execution.owned_turn import TurnGoalAccount
from agent_comms.execution.owner_protocol import OwnerFailure
from agent_comms.execution.pi_wire import PiUsage
from agent_comms.execution.process_platform import ProcessIdentity
from agent_comms.execution.turn_item import ProviderResponseId
from agent_comms.execution.turn_terminal import (
    EndedWithoutResult,
    OperatorStopped,
)
from agent_comms.nominal.field_codec import GoalId, TurnId
from agent_comms.planning.goal_actions import (
    ClearGoalAction,
    SetGoalAction,
)
from agent_comms.planning.goal_attempt_phase import FailedAttempt
from agent_comms.planning.goal_attempts import ProviderUsageTotal
from agent_comms.planning.goal_generation import ReadyGeneration
from agent_comms.planning.goals import NoGoal
from agent_comms.projects.checkouts import Checkout
from agent_comms.registry.threads import NativeThread
from agent_comms.storage.maintenance_barrier import MaintenanceBarrier, MaintenanceOperator


@contextmanager
def goal_turn(comms, original_goal):
    comms.registry.declare(NativeThread(
        "worker", frozenset(), Checkout(comms.root.parent),
        process_identity=ProcessIdentity.capture(os.getpid())))
    if original_goal:
        goal = comms.goals.update_goal("worker", SetGoalAction(text="Original work"))
    turn = TurnId.mint()
    owner = comms.agents.begin_turn("worker", turn)
    lease = owner.thread.require_turn_lease()
    try:
        with ExitStack() as claims:
            permit = (
                TurnGoalAccount.reserve(owner=owner.thread, goal=goal, comms=comms, autonomous=False)
                if original_goal else NoLaunchPermit()
            )
            account = TurnGoalAccount(
                comms=comms, owner=owner.thread, turn=turn, lease=lease,
                permit=permit, pending_origins={}, claims=claims,
            )
            if not original_goal:
                comms.goals.update_goal("worker", SetGoalAction(text="Work created in turn"))
                account.tool_ended(events.ToolEnd("set", "comms_set_goal", True, "created"))
            yield account
    finally:
        comms.agents.finish_turn(lease)


@pytest.mark.parametrize("original_goal", [False, True])
@pytest.mark.parametrize("terminal", [
    events.Done("finished", False), events.Done("finished", True),
    EndedWithoutResult(), OperatorStopped(),
])
def test_clear_during_original_or_origin_turn_does_not_block_missing_goal(
    copied_goal_bus, original_goal, terminal,
):
    comms = copied_goal_bus
    with goal_turn(comms, original_goal) as account:
        goal = comms.registry.require("worker").goal.require()
        comms.goals.update_goal("worker", ClearGoalAction())
        account.finish(terminal)
        assert comms.registry.require("worker").goal == NoGoal()
        assert comms.goals.open_goal_store().snapshot(goal.id).lifecycle.successors() == ()
        assert not account.pending_origins


@pytest.mark.parametrize("original_goal", [False, True])
@pytest.mark.parametrize("clear_goal", [False, True])
def test_provider_usage_follows_the_declared_goal(copied_goal_bus, original_goal, clear_goal):
    comms = copied_goal_bus

    response_id = ProviderResponseId("resp-a")
    usage = PiUsage.from_wire({"input": 3, "output": 2, "totalTokens": 5})
    with goal_turn(comms, original_goal) as account:
        goal = comms.registry.require("worker").goal.require()
        if clear_goal:
            comms.goals.update_goal("worker", ClearGoalAction())
        account.provider_usage(events.ProviderUsage(response_id, usage))
        total = ProviderUsageTotal.for_goal(comms.goals.open_goal_store(), goal.id)
        assert total.responses == (0 if clear_goal else 1)
        assert account.unattributed_usage == ([(response_id, usage)] if clear_goal else [])


@pytest.mark.parametrize("retargeted", [False, True])
async def test_entered_attempt_settles_during_drain_but_retains_retarget_refusal(
    copied_goal_bus, tmp_path, retargeted,
):
    """A real claimed turn settles its ledger, not a new bus publication."""
    comms = copied_goal_bus
    with goal_turn(comms, True) as account:
        ledger = comms.goals.open_goal_store()
        permit, = account.permit.claims
        assert permit.is_claimed(ledger)
        gate = MaintenanceBarrier(comms.registry.store.path)
        held = gate.begin(MaintenanceOperator.current())
        try:
            if retargeted:
                held = gate.retarget(held, LaunchRuntime(tmp_path / "target/bin/python"))
                before = ledger.path.read_bytes()
                pending = asyncio.create_task(comms.bus.when_open(
                    partial(account.finish, OperatorStopped())))
                try:
                    with pytest.raises(TimeoutError):
                        await asyncio.wait_for(asyncio.shield(pending), .1)
                    assert ledger.path.read_bytes() == before
                    assert permit.is_claimed(ledger)
                    assert gate.read() == held
                finally:
                    pending.cancel()
                    with pytest.raises(asyncio.CancelledError):
                        await pending
                assert ledger.path.read_bytes() == before
                assert permit.is_claimed(ledger)
                with held.holding():
                    await asyncio.wait_for(comms.bus.when_open(
                        partial(account.finish, OperatorStopped())), 3)
            else:
                await asyncio.wait_for(comms.bus.when_open(
                    partial(account.finish, OperatorStopped())), 3)
            reader = await asyncio.wait_for(comms.bus.when_open(
                partial(comms.registry.require, "worker")), 3)
            assert reader.incarnation == account.owner.incarnation
            assert ledger.read_attempt(permit.reservation.attempt_id).holds(
                permit.reservation, FailedAttempt())
            generation = ledger.require_generation(permit.reservation.goal_id)
            assert generation.number == 2
            assert generation.lifecycle == ReadyGeneration()
            assert gate.read() == held
        finally:
            gate.clear(held)


def test_teammate_goal_assignment_keeps_the_callers_existing_launch(copied_goal_bus):
    with goal_turn(copied_goal_bus, True) as account:
        copied_goal_bus.registry.declare(NativeThread(
            'teammate', frozenset(), Checkout(copied_goal_bus.root.parent),
            process_identity=ProcessIdentity.capture(os.getpid())))
        store = copied_goal_bus.goals.open_goal_store()
        goal = copied_goal_bus.registry.require('worker').goal.require()
        before = store.require_generation(goal.id)
        assigned = copied_goal_bus.goals.update_goal(
            'teammate', SetGoalAction(text='Independent teammate work'))
        account.tool_ended(events.ToolEnd('set', 'comms_set_goal', True, 'assigned teammate'))
        assert copied_goal_bus.registry.require('teammate').goal == assigned
        assert not account.originated
        assert store.require_generation(goal.id) == before
        assert account.permit.claims[0].is_claimed(store)


def test_failed_origin_reservation_does_not_record_or_cancel_an_unowned_attempt(copied_goal_bus):
    with goal_turn(copied_goal_bus, True) as account:
        unclaimed = replace(account, permit=NoLaunchPermit())
        store = copied_goal_bus.goals.open_goal_store()
        goal = copied_goal_bus.registry.require('worker').goal.require()
        before = store.require_generation(goal.id)
        with pytest.raises(UnresolvedAttemptError):
            unclaimed._reserve_origin(account.owner, goal)
        assert not unclaimed.originated
        unclaimed.finish(EndedWithoutResult())
        assert store.require_generation(goal.id) == before
        assert account.permit.claims[0].is_claimed(store)


def test_no_launch_permit_cannot_retire_ready_work(copied_goal_bus):
    store = copied_goal_bus.goals.open_goal_store()
    goal_id = GoalId.mint()
    store.create_goal(goal_id)
    before = store.require_generation(goal_id)
    NoLaunchPermit().fail_origin(store, goal_id)
    assert store.require_generation(goal_id) == before
    assert before.lifecycle == ReadyGeneration()


def test_absent_goal_contains_no_actual_goals():
    assert tuple(NoGoal()) == ()


def test_unlaunchable_goal_refuses_without_an_acp_exception(copied_goal_bus):
    with goal_turn(copied_goal_bus, True) as account:
        goal = copied_goal_bus.registry.require("worker").goal.require()
        historical = replace(goal, id=GoalId.mint())
        with pytest.raises(Refused) as caught:
            TurnGoalAccount.reserve(
                owner=account.owner, goal=historical, comms=copied_goal_bus, autonomous=False,
            )
        assert caught.value.code == Refused.INVALID_PARAMS
        assert FieldCodec.decode(dict[str, object], caught.value.data)["reason"] == (
            "goal_attempt_unavailable"
        )


@pytest.mark.parametrize("refusal", [
    Refused.invalid_params({"reason": "Unavailable", "details": "Use Retry."}),
    Refused.method_not_found("session/close"),
    Refused(Refused.INTERNAL_ERROR, "Nothing to compact.", {"reason": "nothing_to_compact"}),
])
def test_core_refusal_survives_observer_pipe_and_owner_reply(refusal):
    restored = pickle.loads(pickle.dumps(refusal))
    reply = OwnerFailure.refused(restored)
    decoded = FieldCodec.decode(OwnerFailure, FieldCodec.encode(reply))
    with pytest.raises(Refused) as caught:
        raise decoded.raised()
    assert (caught.value.code, caught.value.message, caught.value.data) == (
        refusal.code, refusal.message, refusal.data,
    )
