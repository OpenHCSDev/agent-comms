"""Standby liveness preserves goal authority and never replays an input."""


import os
from dataclasses import replace

import pytest

from agent_comms.execution.process_platform import ProcessIdentity
from agent_comms.execution.turn_lease import NoFinishedTurn
from agent_comms.nominal.field_codec import TurnId
from agent_comms.planning.goal_actions import (
    GoalPrecondition,
    SetGoalAction,
    StandbyGoalAction,
)
from agent_comms.planning.goal_scope import OneGoal
from agent_comms.planning.goal_waits import GoalWaits, NoGoalWait, RecordedGoalWait
from agent_comms.projects.checkouts import Checkout
from agent_comms.registry.thread_status import (
    StoppedThreadStatus,
)
from agent_comms.registry.threads import NativeThread
from agent_comms.storage.locked_store import RegistryFile
from goal_owner_fixture import canonical_goal_wire


def _thread(comms, name, worktree):
    comms.registry.declare(
        NativeThread(name, frozenset(), Checkout(worktree), process_identity=ProcessIdentity.capture(os.getpid()))
    )


def _begin(comms, name, turn_id):
    return comms.agents.begin_turn(name, turn_id).turn_lease


def _finish(comms, name):
    return comms.agents.finish_turn(comms.registry.require(name).require_turn_lease())


def _waiting(tmp_path, *, second=False):
    comms = canonical_goal_wire(tmp_path / "wire")
    _thread(comms, "owner", tmp_path)
    _thread(comms, "child", tmp_path)
    _begin(comms, "child", TurnId('9782df8c75cffb6a483d963ccaefc23b'))
    if second:
        _thread(comms, "other", tmp_path)
        _begin(comms, "other", TurnId('e2141dc9c71046570fc0e6a19ad6f5c1'))
    goal = comms.goals.update_goal("owner", SetGoalAction(text="Review the delegated work"))
    assert goal is not None
    targets = ["child", "other"] if second else ["child"]
    comms.goals.update_goal(
        "owner", StandbyGoalAction(expect=GoalPrecondition(goal_id=OneGoal(goal.id)), wait_for=targets)
    )
    return comms, goal


@pytest.mark.parametrize("had_turn", [False, True])
def test_stopped_target_refusal_is_side_effect_free(tmp_path, had_turn):
    comms = canonical_goal_wire(tmp_path / "wire")
    _thread(comms, "owner", tmp_path)
    _thread(comms, "child", tmp_path)
    if had_turn:
        _begin(comms, "child", TurnId.mint())
    comms.registry.register(comms.registry.require("child").without_turn(), StoppedThreadStatus())
    goal = comms.goals.update_goal("owner", SetGoalAction(text="Work"))
    assert goal is not None
    authoritative = (RegistryFile.filename, "goal_waits.sqlite3", "input_dispositions.sqlite3")
    before = {
        name: (comms.root / name).read_bytes() if (comms.root / name).exists() else None
        for name in authoritative
    }
    with pytest.raises(ValueError):
        comms.goals.update_goal(
            "owner",
            StandbyGoalAction(expect=GoalPrecondition(goal_id=OneGoal(goal.id)), wait_for=("child",)),
        )
    assert {
        name: (comms.root / name).read_bytes() if (comms.root / name).exists() else None
        for name in authoritative
    } == before
    assert comms.registry.require("owner").goal == goal
    assert isinstance(comms.goals.goal_wait("owner"), NoGoalWait)


def test_mixed_targets_project_idle_without_suppressing_active_alternative(tmp_path):
    comms, goal = _waiting(tmp_path, second=True)
    other_fence = _finish(comms, "other")
    execution = comms.goals.goal_execution("owner")
    assert [target.incarnation.name for target in execution.inactive_wait_for] == ["other"]
    assert "no active turn: @other" in execution.presentation("owner").summary
    assert comms.goals.release_waits_after_terminal_turn(other_fence) is None
    comms.registry.require('owner').goal.require_active()
    assert isinstance(comms.goals.goal_wait("owner"), RecordedGoalWait)
    assert goal.id == comms.registry.require("owner").goal.id


def test_idle_producer_turn_alone_does_not_release_live_wait(tmp_path):
    comms, goal = _waiting(tmp_path, second=True)
    other_fence = _finish(comms, "other")
    assert comms.goals.release_waits_after_terminal_turn(other_fence) is None
    child_fence = _finish(comms, "child")
    assert comms.goals.release_waits_after_terminal_turn(child_fence) is None
    assert isinstance(comms.goals.goal_wait("owner"), RecordedGoalWait)
    assert comms.registry.require("owner").goal.id == goal.id


def test_delayed_old_finish_cannot_release_new_active_same_id(tmp_path):
    comms, _goal = _waiting(tmp_path)
    old_claim = comms.registry.require("child").require_turn_lease()
    old_fence = _finish(comms, "child")
    new_claim = _begin(comms, "child", TurnId("9782df8c75cffb6a483d963ccaefc23b"))
    assert new_claim.identity.generation == old_claim.identity.generation + 1
    active = comms.registry.require("child").turn_record.read()
    assert comms.agents.finish_turn(old_claim) == NoFinishedTurn()
    assert comms.registry.require("child").turn_record.read() == active
    assert comms.goals.release_waits_after_terminal_turn(old_fence) is None
    comms.registry.require("owner").goal.require_active()
    assert isinstance(comms.goals.goal_wait("owner"), RecordedGoalWait)


def test_unbound_wait_is_rejected_without_replacing_current_wait(tmp_path):
    comms, _goal = _waiting(tmp_path)
    wait = comms.goals.goal_wait("owner")
    before = GoalWaits(comms.root).path.read_bytes()
    with pytest.raises(ValueError):
        GoalWaits(comms.root).record(replace(wait, target_turn_generations=()))
    assert GoalWaits(comms.root).path.read_bytes() == before


