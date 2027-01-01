"""Same-ID, explicitly requested goal resume through the public tool boundary."""
import os
from functools import partial
from hashlib import sha256
from pathlib import Path

import pytest
from python_introspect.nominal.field_codec import FieldCodec
from python_introspect.nominal.lifecycle_capability import Active

from agent_comms.comms import wire
from agent_comms.execution.process_platform import ProcessIdentity
from agent_comms.execution.reported_turn import ReportedTurn
from agent_comms.execution.turn_failure import BackendFailed, FailedTurnResolution
from agent_comms.nominal.field_codec import GoalId, TurnId
from agent_comms.planning.goal_actions import (
    ActiveGoalAction,
    BlockedGoalAction,
    ClearGoalAction,
    CompletedGoalAction,
    GoalPrecondition,
    PausedGoalAction,
    RetryGoalAction,
    SetGoalAction,
)
from agent_comms.planning.goal_attempts import GoalAttemptStore
from agent_comms.planning.goal_generation import (
    BlockedGeneration,
    CancelledGeneration,
    CompletedGeneration,
)
from agent_comms.planning.goal_scope import OneGoal
from agent_comms.planning.goal_states import (
    ActiveGoal,
    BlockedGoal,
    CompletedGoal,
)
from agent_comms.planning.goals import (
    Goal,
    NoGoal,
)
from agent_comms.projects.checkouts import Checkout
from agent_comms.registry.threads import NativeThread
from agent_comms.storage.locked_store import RegistryFile
from agent_comms.transport.tool_caller import ThreadCaller
from agent_comms.transport.tool_invocation import invoke_tool

# Every case in this module exercises the explicitly declared owner.
invoke_tool = partial(invoke_tool, caller=ThreadCaller("owner"))


def _goal(comms, monkeypatch):
    monkeypatch.setenv("AGENT_COMMS_THREAD", "owner")
    comms.registry.declare(NativeThread(name='owner', tags=frozenset(), worktree=Checkout(Path('/wt'))))
    return invoke_tool(comms, "comms_set_goal", {"text": "keep working"})["goal"]


def test_same_id_resume_from_paused(comms, monkeypatch):
    started = _goal(comms, monkeypatch)
    started_goal_id = FieldCodec.decode(GoalId, started["id"])
    comms.goals.update_goal(
        "owner",
        PausedGoalAction(expect=GoalPrecondition(goal_id=OneGoal(started_goal_id)), progress="previous"),
    )

    result = invoke_tool(
        comms, "comms_resume_goal", {"goal_id": started["id"], "progress": "user resumed"}
    )["goal"]

    assert result["id"] == started["id"]
    assert result["text"] == started["text"]
    FieldCodec.decode(Goal, result).require_active()
    assert result["progress"] == "user resumed"
    assert comms.registry.require("owner").goal.id == started["id"]


@pytest.mark.parametrize("status,extra,expected", [
    ("active", {}, ActiveGoal()),
    ("standby", {"wait_for": ["dependency"]}, ActiveGoal()),
    ("blocked", {}, BlockedGoal("another step")),
    ("completed", {}, CompletedGoal()),
])
def test_later_progress_or_decision_keeps_the_original_turn(comms, tmp_path, status, extra, expected):
    for name in ("owner", "dependency"):
        comms.registry.declare(NativeThread(
            name, frozenset(), Checkout(tmp_path),
            process_identity=ProcessIdentity.capture(os.getpid())))
    goal = invoke_tool(comms, "comms_set_goal", {"text": "finish this"})["goal"]
    goal_id = FieldCodec.decode(GoalId, goal["id"])
    turn = TurnId('d7f9429f60abc2787fc3e9717054ea41')
    comms.agents.begin_turn("owner", turn)
    generation = comms.goals.open_goal_store().require_generation(goal_id)
    report = tmp_path / "report.md"
    report.write_text("Delivered report.\n")
    first = invoke_tool(comms, "comms_goal", {
        "goal_id": goal["id"], "status": "active", "progress": "one step",
    })["goal"]
    result = invoke_tool(comms, "comms_goal", {
        "goal_id": goal["id"], "status": status, "progress": "another step", **extra,
        "claims": [{"kind": "report", "source": {
            "kind": "file", "path": str(report), "sha256": sha256(report.read_bytes()).hexdigest(),
        }}],
    })["goal"]
    saved = wire(comms.root).registry.require("owner").goal
    assert result["state"] == FieldCodec.encode(expected)
    assert saved.progress == result["progress"] == "another step"
    assert saved.id == goal_id and saved.revision == first["revision"] + 1
    assert saved.reports_turn(ReportedTurn(turn))
    assert comms.registry.require("owner").turn_record.read().reported_turn == ReportedTurn(turn)
    assert tuple(target.incarnation.name for target in comms.goals.waits.resolve(saved).targets) == tuple(
        extra.get("wait_for", ()))
    assert comms.goals.open_goal_store().require_generation(goal_id) == generation


@pytest.mark.parametrize("first_status", ["active", "completed"])
def test_each_new_goal_can_report_in_same_turn(comms, monkeypatch, tmp_path, first_status):
    monkeypatch.setenv("AGENT_COMMS_THREAD", "owner")
    comms.registry.declare(
        NativeThread('owner', frozenset(), Checkout(tmp_path), process_identity=ProcessIdentity.capture(os.getpid()))
    )
    first = invoke_tool(comms, "comms_set_goal", {"text": "first"})["goal"]
    turn = TurnId('d7f9429f60abc2787fc3e9717054ea41')
    comms.agents.begin_turn("owner", turn)
    report = tmp_path / "report.md"
    report.write_text("Delivered report.\n")
    invoke_tool(
        comms,
        "comms_goal",
        {
            "goal_id": first["id"], "status": first_status, "progress": "reported",
            "claims": [{"kind": "report", "source": {
                "kind": "file", "path": str(report),
                "sha256": sha256(report.read_bytes()).hexdigest(),
            }}],
        },
    )

    replacement = invoke_tool(comms, "comms_set_goal", {"text": "replacement"})["goal"]
    replacement_goal_id = FieldCodec.decode(GoalId, replacement["id"])
    invoke_tool(
        comms,
        "comms_goal",
        {"goal_id": replacement["id"], "status": "active", "progress": "second"},
    )
    reopened = wire(comms.root)
    invoke_tool(
        reopened,
        "comms_goal",
        {"goal_id": replacement["id"], "status": "active", "progress": "after reopen"},
    )
    assert reopened.registry.require("owner").goal.progress == "after reopen"
    assert reopened.registry.require("owner").goal.reports_turn(ReportedTurn(turn))

    comms.goals.update_goal(
        "owner", ClearGoalAction(expect=GoalPrecondition(goal_id=OneGoal(replacement_goal_id)))
    )
    after_clear = invoke_tool(comms, "comms_set_goal", {"text": "after clear"})["goal"]
    reopened = wire(comms.root)
    assert any(
        entry.after.reports_turn(ReportedTurn(turn))
        for entry in reopened.registry.goal_history("owner")
    )
    invoke_tool(
        reopened,
        "comms_goal",
        {"goal_id": after_clear["id"], "status": "active", "progress": "third"},
    )
    with pytest.raises(ValueError):
        invoke_tool(
            reopened,
            "comms_goal",
            {"goal_id": first["id"], "status": "active", "progress": "stale"},
        )
    assert comms.registry.require("owner").goal.progress == "third"


def test_clearing_goal_releases_its_reserved_attempt(comms, monkeypatch):
    goal = _goal(comms, monkeypatch)
    goal_goal_id = FieldCodec.decode(GoalId, goal["id"])
    private = comms.root / "goal-private"
    store = comms.goals.open_goal_store()
    reservation = store.reserve(goal_goal_id, 1)

    comms.goals.update_goal("owner", ClearGoalAction(expect=GoalPrecondition(goal_id=OneGoal(goal_goal_id))))

    assert comms.registry.require("owner").goal == NoGoal()
    assert GoalAttemptStore.at(private).snapshot(goal_goal_id).lifecycle == CancelledGeneration()
    assert store.snapshot(goal_goal_id).attempt_id == reservation.attempt_id


def test_authorized_retry_does_not_consume_standby_report(comms, monkeypatch, tmp_path):
    monkeypatch.setenv("AGENT_COMMS_THREAD", "owner")
    for name in ("owner", "dependency"):
        comms.registry.declare(NativeThread(
            name, frozenset(), Checkout(tmp_path),
            process_identity=ProcessIdentity.capture(os.getpid())))
    started = invoke_tool(comms, "comms_set_goal", {"text": "finish after recovery"})["goal"]
    goal_id = FieldCodec.decode(GoalId, started["id"])
    store = comms.goals.open_goal_store()
    generation = store.require_generation(goal_id)
    store.reserve(goal_id, generation.number).fail(store, FailedTurnResolution(BackendFailed))
    turn = TurnId.mint()
    comms.agents.begin_turn("owner", turn)
    before = comms.registry.require("owner").goal.reported_turn

    invoke_tool(comms, "comms_goal", {
        "goal_id": started["id"], "status": "retry", "progress": "cause fixed",
    })
    assert comms.registry.require("owner").goal.reported_turn == before
    invoke_tool(comms, "comms_goal", {
        "goal_id": started["id"], "status": "active", "progress": "recovery inspected",
    })
    result = invoke_tool(comms, "comms_goal", {
        "goal_id": started["id"], "status": "standby", "wait_for": ["dependency"],
        "progress": "waiting for dependency",
    })
    assert result["goal"]["progress"] == "waiting for dependency"
    reopened = wire(comms.root)
    assert reopened.registry.require("owner").goal.reports_turn(ReportedTurn(turn))
    assert tuple(target.incarnation.name for target in reopened.goals.waits.resolve(
        reopened.registry.require("owner").goal).targets) == ("dependency",)
    invoke_tool(reopened, "comms_goal", {
        "goal_id": started["id"], "status": "active", "progress": "dependency resolved",
    })
    assert reopened.registry.require("owner").goal.progress == "dependency resolved"
    assert reopened.registry.require("owner").goal.reports_turn(ReportedTurn(turn))
    assert not reopened.goals.waits.resolve(reopened.registry.require("owner").goal).targets


def test_model_tool_cannot_resume_blocked_uncertain_goal(comms, monkeypatch):
    started = _goal(comms, monkeypatch)
    started_goal_id = FieldCodec.decode(GoalId, started["id"])
    blocked = comms.goals.update_goal(
        "owner",
        BlockedGoalAction(expect=GoalPrecondition(goal_id=OneGoal(started_goal_id)), progress="uncertain"),
    )
    with pytest.raises(ValueError):
        invoke_tool(comms, "comms_resume_goal", {"goal_id": started["id"], "progress": "retry"})
    assert comms.registry.require("owner").goal == blocked


def test_resume_refuses_completed_or_replaced_goal(comms, monkeypatch):
    started = _goal(comms, monkeypatch)
    started_goal_id = FieldCodec.decode(GoalId, started["id"])
    comms.goals.update_goal(
        "owner", CompletedGoalAction(expect=GoalPrecondition(goal_id=OneGoal(started_goal_id)))
    )
    with pytest.raises(ValueError):
        invoke_tool(comms, "comms_resume_goal", {"goal_id": started["id"], "progress": "no"})
    replacement = invoke_tool(comms, "comms_set_goal", {"text": "new goal"})["goal"]
    with pytest.raises(ValueError):
        invoke_tool(comms, "comms_resume_goal", {"goal_id": started["id"], "progress": "no"})
    assert comms.registry.require("owner").goal.id == replacement["id"]


def test_completed_goal_cannot_be_reactivated_by_ui_registry_action(comms, monkeypatch):
    started = _goal(comms, monkeypatch)
    started_goal_id = FieldCodec.decode(GoalId, started["id"])
    completed = comms.goals.update_goal(
        "owner", CompletedGoalAction(expect=GoalPrecondition(goal_id=OneGoal(started_goal_id)))
    )
    with pytest.raises(ValueError):
        comms.goals.update_goal(
            "owner", ActiveGoalAction(expect=GoalPrecondition(goal_id=OneGoal(started_goal_id)))
        )
    assert comms.registry.require("owner").goal == completed


@pytest.mark.parametrize("terminal", ["blocked", "completed"])
def test_terminal_goal_cannot_reactivate_through_pause(comms, monkeypatch, terminal):
    started = _goal(comms, monkeypatch)
    started_goal_id = FieldCodec.decode(GoalId, started["id"])
    store = comms.goals.open_goal_store()
    reservation = store.reserve(started_goal_id, 1)
    if terminal == "blocked":
        reservation.fail(store, FailedTurnResolution(BackendFailed))
    else:
        store.claim_launch(reservation).record_verified_completion(store, "finished")
    terminal_goal = comms.goals.update_goal(
        "owner",
        (
            BlockedGoalAction(
                expect=GoalPrecondition(goal_id=OneGoal(started_goal_id)),
                block_reason="Uncertain turn requires review",
            )
            if terminal == "blocked"
            else CompletedGoalAction(expect=GoalPrecondition(goal_id=OneGoal(started_goal_id)))
        ),
    )

    with pytest.raises(ValueError):
        comms.goals.update_goal(
            "owner", PausedGoalAction(expect=GoalPrecondition(goal_id=OneGoal(started_goal_id)))
        )

    assert comms.registry.require("owner").goal == terminal_goal
    assert store.snapshot(started_goal_id).lifecycle == (
        BlockedGeneration() if terminal == "blocked" else CompletedGeneration()
    )


def test_same_value_goal_transition_bumps_durable_revision(comms, monkeypatch):
    started = _goal(comms, monkeypatch)
    started_goal_id = FieldCodec.decode(GoalId, started["id"])
    original = comms.registry.require("owner").goal
    assert original is not None and started["revision"] == original.revision
    first = comms.goals.update_goal(
        "owner", BlockedGoalAction(
            expect=GoalPrecondition(goal_id=OneGoal(started_goal_id)), progress="same")
    )
    assert first is not None
    second = wire(comms.root).goals.update_goal(
        "owner", BlockedGoalAction(
            expect=GoalPrecondition(goal_id=OneGoal(started_goal_id)), progress="same")
    )
    assert second is not None and second.revision == first.revision + 1
    assert wire(comms.root).registry.require("owner").goal == second


def test_exhausted_goal_revision_refuses_transition_without_write(comms):
    goal_id = GoalId.mint()
    comms.registry.declare(
        NativeThread(name='owner', tags=frozenset(), worktree=Checkout(Path('/wt')), goal=Goal('work', goal_id,
            published_seq=0, revision=(1 << 63) - 1))
    )
    before = (RegistryFile.path_in(comms.root)).read_bytes()
    with pytest.raises(ValueError):
        comms.goals.update_goal(
            "owner",
            BlockedGoalAction(expect=GoalPrecondition(goal_id=OneGoal(goal_id)), progress="do not write"),
        )
    assert (RegistryFile.path_in(comms.root)).read_bytes() == before


def test_a_blocked_goal_is_retried_by_its_holder_or_team_and_authorize_retry_guards_each(comms, monkeypatch):
    """No owner session exists: the holder retries through comms_goal, a teammate retries and
    replaces through the runtime actor, and an unresolved attempt still refuses a retry."""
    goal_id = FieldCodec.decode(GoalId, _goal(comms, monkeypatch)["id"])
    store = comms.goals.open_goal_store()

    def failed_turn():
        generation = store.require_generation(goal_id)
        store.reserve(goal_id, generation.number).fail(store, FailedTurnResolution(BackendFailed))
        assert isinstance(comms.registry.require("owner").goal.state, Active)

    failed_turn()
    retried = invoke_tool(comms, "comms_goal",
                          {"goal_id": goal_id, "status": "retry", "progress": "cause fixed"})
    goal = comms.registry.require("owner").goal
    goal.require_active()
    assert retried['goal']['state'] == {'kind': 'active'} and goal.progress == 'cause fixed'

    failed_turn()
    team_retry = comms.goals.update_goal(
        "owner", RetryGoalAction(expect=GoalPrecondition(goal_id=OneGoal(goal_id))))
    team_retry.require_active()
    assert comms.registry.require('owner').goal == team_retry

    failed_turn()
    comms.goals.update_goal("owner", RetryGoalAction(expect=GoalPrecondition(goal_id=OneGoal(goal_id))))
    store.reserve(goal_id, store.require_generation(goal_id).number)
    with pytest.raises(ValueError):
        comms.goals.update_goal("owner", RetryGoalAction(expect=GoalPrecondition(goal_id=OneGoal(goal_id))))
    assert isinstance(comms.registry.require("owner").goal.state, Active)

    replaced = comms.goals.update_goal("owner", SetGoalAction(text="a fresh objective"))
    replaced.require_active()
    assert replaced.id != goal_id
    assert comms.registry.require("owner").goal == replaced
