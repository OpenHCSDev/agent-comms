"""Teammate cards from real records, with unread failures isolated to their teammate."""

import asyncio
import json
import os
import time
from contextlib import nullcontext
from dataclasses import replace
from datetime import UTC, datetime

import pytest

from agent_comms.execution.launch_runtime import LaunchRoot
from agent_comms.execution.process_platform import ProcessIdentity
from agent_comms.execution.session_file import RegistrySessionLocation
from agent_comms.execution.transcript_sources import ExternalTranscript
from agent_comms.execution.turn_digests import OrderEditCountReadings
from agent_comms.execution.turn_item import (
    NativeItemId,
    NativeTurnId,
)
from agent_comms.installer.runtime_record import CorePackage
from agent_comms.nominal.field_codec import OrderId, ToolCallId
from agent_comms.planning.order_goal_actions import CreateProblemGoalAction
from agent_comms.planning.order_runs import ApplicationOrderRun
from agent_comms.planning.orders import (
    DeliverTodo,
    OperationDelivery,
    ProgressRead,
    UnreadProgress,
)
from agent_comms.projects.checkouts import Checkout
from agent_comms.projects.git_errors import GitCommandError
from agent_comms.projects.repo import Repo
from agent_comms.projects.work_branches import WorkBranchError
from agent_comms.registry.activity import ActivityState
from agent_comms.registry.thread_status import StoppedThreadStatus
from agent_comms.registry.thread_text import ForkedParent
from agent_comms.registry.threads import ExternalThread, ForkThread
from agent_comms.storage.recorded_time import RecordedEventTime
from agent_comms.task_attachments.team_pings import TeammatePing, TeamUpdate
from agent_comms.team.standing_rules import (
    ReviewTimerUp,
    TeamInputs,
)
from agent_comms.team.team_heartbeat import TeamObservation
from agent_comms.team.team_hud import TeamBoardPublicationStore
from agent_comms.transcript.external_transcript_rows import ExternalItemRow
from agent_comms.transcript.transcript_events import ToolStartTranscript
from agent_comms.ui_model.teammate_state import (
    AwaitingApplicationRun,
    AwaitingTeam,
    Blocked,
    DeliveredUnclosed,
    Detached,
    Idle,
    Moving,
    ReviewDue,
    Spinning,
    StalledOnNothing,
    Stuck,
    TeammateState,
    Unreadable,
)
from source_revision_fixture import SourceRepository
from team_heartbeat_fixture import (
    LIVE_PLAN_READINGS,
    ObservedHeartbeat,
    capture_frame,
    current_hud,
    observe_team,
)
from test_holder_standing_rules import blocked_holder, publish, state_cards

pytest_plugins = ("test_holder_standing_rules", "test_proof_build")


def recorded_turn(comms, errors: tuple[bool | None, ...], paths: tuple[str, ...] = ()):
    """One recorded turn calling ``read`` once per entry: its result's ``isError``, or None for a
    call still running, which has no result row yet."""
    stamp = datetime.fromtimestamp(time.time(), UTC).isoformat()
    rows = [
        dict(type="session", id="state-source", version=3, timestamp=stamp, cwd=str(comms.root)),
        dict(
            type="message",
            id="input",
            timestamp=stamp,
            message=dict(role="user", content="Repair the existing owner"),
        ),
    ]
    for index, error in enumerate(errors):
        rows.append(
            dict(
                type="message",
                id=f"call-{index}",
                timestamp=stamp,
                message=dict(
                    role="assistant",
                    content=[
                        dict(
                            type="toolCall",
                            id=f"read-{index}",
                            name="read",
                            arguments=dict(path=paths[index] if paths else "owner.py"),
                        )
                    ],
                    stopReason="toolUse",
                ),
            )
        )
        if error is None:
            continue
        rows.append(
            dict(
                type="message",
                id=f"result-{index}",
                timestamp=stamp,
                message=dict(
                    role="toolResult",
                    toolCallId=f"read-{index}",
                    toolName="read",
                    isError=error,
                    content=[dict(type="text", text="contents")],
                ),
            )
        )
    rows.append(
        dict(
            type="message",
            id="answer",
            timestamp=stamp,
            message=dict(
                role="assistant",
                content=[dict(type="text", text="Continue the repair")],
                stopReason="stop",
            ),
        )
    )
    path = comms.root / "state-source.jsonl"
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))
    path.chmod(0o600)
    thread = comms.registry.require("worker")
    comms.registry.register(replace(thread, session_file=RegistrySessionLocation.from_path(str(path), comms.root)))


def unread_checkout(comms, tmp_path):
    checkout = tmp_path / "unread-worker"
    checkout.mkdir()
    (checkout / ".git").write_text("gitdir: ./removed-git-directory\n")
    comms.registry.register(replace(comms.registry.require("worker"), worktree=Checkout(checkout)))


@pytest.mark.parametrize("member", TeammateState.worst_first(), ids=lambda member: member.__name__)
async def test_teammate_state_family_uses_real_records(
    held_bus, tmp_path, request, goal_turn_owners, member
):
    comms = held_bus
    teammate = "worker"
    with LaunchRoot.from_path(comms.root).selected():
        if member is Unreadable:
            unread_checkout(comms, tmp_path)
        elif member is Idle:
            teammate = "outsider"
        elif member is Blocked:
            await blocked_holder(comms, goal_turn_owners)
        elif member is Detached:
            comms.registry.register(comms.registry.require(teammate), StoppedThreadStatus())
        elif member is AwaitingTeam:
            publish(comms, teammate, "colleague", time.time() - AwaitingTeam.seconds - 1)
        elif member is Stuck:
            with comms.goals.todos.writing() as db:
                for todo in comms.goals.todos.held_orders():
                    replace(
                        todo,
                        order=replace(
                            todo.order.checked(),
                            first_call_deadline=RecordedEventTime(time.time() - 1),
                        ),
                    ).upsert(db)
        elif member is ReviewDue:
            todo = comms.goals.todos.get("P1")
            with comms.goals.todos.writing() as db:
                replace(todo, review_at=RecordedEventTime(time.time() - 1),
                        revision=todo.revision + 1).upsert(db)
        elif member is Spinning:
            recorded_turn(comms, (True, True))
        elif member is StalledOnNothing:
            recorded_turn(comms, (False,))
        elif member is DeliveredUnclosed:
            for todo in comms.goals.todos.held_orders():
                comms.goals.todos.apply(
                    todo.id,
                    DeliverTodo(
                        todo.revision,
                        comms.registry.require("colleague").incarnation,
                        OperationDelivery(at=RecordedEventTime(time.time())),
                        todo.order.id,
                    ),
                )
        elif member is AwaitingApplicationRun:
            graph = next(graph for graph in request.getfixturevalue("proof_build_checkouts")
                         if graph.repository.github == CorePackage.repository)
            with comms.goals.todos.writing() as db:
                for todo in comms.goals.todos.held_orders():
                    checked = todo.order.checked()
                    replace(
                        todo,
                        order=replace(
                            checked,
                            run=ApplicationOrderRun(
                                "The real application shows the merged fix after a restart."),
                            check=replace(checked.check, directory=graph.repository.checkout),
                        ).merged(graph.installed),
                        revision=todo.revision + 1,
                    ).upsert(db)
        elif member is Moving:
            pass  # Assigned work, before its first-call deadline.
        else:
            pytest.fail(f"New TeammateState needs its real-record scenario: {member}")
        frame = capture_frame(comms, ProgressRead())
        states = TeammateState.current(comms, frame)
        (state,) = (state for state in states if state.unit.name == teammate)
        assert isinstance(state, member)
        assert state.unit == comms.registry.require(teammate).incarnation
        assert state.action and state.unit.name in state.line()
        assert not any(
            isinstance(state, sibling)
            for sibling in TeammateState.worst_first()
            if sibling is not member
        )
        assert states == tuple(
            state
            for expected in TeammateState.worst_first()
            for state in states
            if isinstance(state, expected)
        )


def test_recent_heartbeat_reads_only_its_turn_window(held_bus, monkeypatch):
    worker = held_bus.registry.require("worker").as_member(ExternalThread)
    held_bus.registry.register(worker)
    frame = capture_frame(held_bus, ProgressRead())
    transcript = ExternalTranscript(held_bus.root, worker.incarnation)
    since = time.time()
    for index in range(6):
        transcript.finish(
            turn_id=NativeTurnId(f"turn-{index}"), item_id=NativeItemId(f"call-{index}"),
            events=(ToolStartTranscript(
                position=0, tool_call_id=ToolCallId(f"call-{index}"),
                tool_name="read", timestamp=since + index),),
        )
    read_turns = []
    records_in = ExternalItemRow.records_in.__func__

    def read_records(cls, connection, thread_lookup, rows):
        rows = tuple(rows)
        read_turns.extend(row.turn_id for row in rows)
        return records_in(cls, connection, thread_lookup, rows)

    monkeypatch.setattr(ExternalItemRow, "records_in", classmethod(read_records))
    turns = frame.recent_turns(held_bus, worker)
    assert tuple(turn.turn_id for turn in turns) == ("turn-5", "turn-4")
    assert read_turns == ["turn-5", "turn-4"]
    assert frame.recent_turns(held_bus, worker) == turns
    assert read_turns == ["turn-5", "turn-4"]
    with transcript.reading() as stored:
        assert stored.tool_call_count(since) == 6


def test_started_turn_on_delivered_order_is_moving_not_stalled(held_bus):
    turn_turn_id = NativeTurnId('turn')
    worker = held_bus.registry.require("worker").as_member(ExternalThread)
    held_bus.registry.register(worker)
    ExternalTranscript(held_bus.root, worker.incarnation).finish(
        turn_id=turn_turn_id,
        item_id=NativeItemId("call"),
        events=(
            ToolStartTranscript(
                position=0, tool_call_id=ToolCallId("call"), tool_name="bash", timestamp=time.time()
            ),
        ),
    )
    bridge = ProcessIdentity.capture(os.getpid())
    with (
        LaunchRoot.from_path(held_bus.root).selected(),
        held_bus.registry.external_process("worker", bridge),
    ):
        held_bus.agents.set_activity("worker", ActivityState.WORKING, "P1")
        (state,) = (
            state
            for state in TeammateState.current(
                held_bus, capture_frame(held_bus, ProgressRead())
            )
            if state.unit.name == "worker"
        )
        assert isinstance(state, Moving)


def test_claim_is_a_team_question_not_a_verified_delivery(held_bus, claim_order, monkeypatch):
    comms = held_bus
    claim = claim_order("P1")
    monkeypatch.setattr(time, "time", lambda: claim.message.timestamp + AwaitingTeam.seconds + 1)
    with LaunchRoot.from_path(comms.root).selected():
        (state,) = state_cards(comms, AwaitingTeam)
        (question,) = state.owed
        assert question.message_id == claim.message.message_id
        assert question.answers == claim.message.answers
        assert state_cards(comms, DeliveredUnclosed) == ()


def test_a_stopped_child_holding_no_order_gets_no_card(held_bus):
    """Being a teammate's child earns no card: an order or a receiving executor does
    (cl49, ready, drafts and fork-triage sat on the HUD as Idle cards for five days)."""
    child = replace(held_bus.registry.require("outsider"), parent=ForkedParent("colleague"))
    held_bus.registry.register(child, StoppedThreadStatus())
    with LaunchRoot.from_path(held_bus.root).selected():
        states = TeammateState.current(
            held_bus, capture_frame(held_bus, ProgressRead()))
    assert child.incarnation not in {state.unit for state in states}


def test_fork_gets_no_teammate_card(held_bus):
    fork = held_bus.registry.register_child("judge-fork", "colleague", ForkThread, held_bus.goals)
    with LaunchRoot.from_path(held_bus.root).selected():
        states = TeammateState.current(
            held_bus, capture_frame(held_bus, ProgressRead()))
    assert fork.incarnation not in {state.unit for state in states}


@pytest.mark.parametrize("errors,paths,spinning", (
    pytest.param((True, True), (), True, id="same-call-failed-twice"),
    pytest.param((False, False), (), False, id="same-call-succeeded-twice"),
    pytest.param((None, None), (), False, id="same-call-still-running"),
    pytest.param((False, True), (), False, id="mixed-outcomes"),
    pytest.param((True, True), ("owner.py", "other.py"), False, id="different-failed-inputs"),
))
def test_only_the_same_call_failing_twice_is_spinning(held_bus, errors, paths, spinning):
    """Repeating a call that worked, such as re-arming a watch, is not a failed approach."""
    with LaunchRoot.from_path(held_bus.root).selected():
        recorded_turn(held_bus, errors, paths)
        states = TeammateState.current(
            held_bus, capture_frame(held_bus, ProgressRead()))
        (state,) = (state for state in states if state.unit.name == "worker")
        assert isinstance(state, Spinning) is spinning


def test_malformed_native_source_is_unreadable_not_idle(held_bus):
    recorded_turn(held_bus, (False,))
    path = held_bus.root / "state-source.jsonl"
    rows = path.read_text().splitlines()
    header = json.loads(rows[0])
    del header["timestamp"]
    path.write_text("\n".join((json.dumps(header), *rows[1:])) + "\n")
    with LaunchRoot.from_path(held_bus.root).selected():
        (state,) = state_cards(held_bus, Unreadable)
        assert state.unit.name == "worker"
        assert "timestamp" in state.reason


def test_failed_object_preparation_is_canonical_unread_progress_not_a_normal_card(
    held_bus, tmp_path, installed_runtime,
):
    todo = held_bus.goals.todos.get("P1")
    directory = todo.order.checked().check.directory
    rule = held_bus.registry.storage_rule
    holder = held_bus.registry.require(todo.held().owner)
    branch = "holder-branch"
    head = Repo.git(directory, "rev-parse", "HEAD").strip()
    Repo.git(directory, "worktree", "add", "-q", "-b", branch,
             str(rule.order_checkout(rule.roots_of(holder), todo.id)))
    missing = tmp_path / "unavailable-remote"
    Repo.git(directory, "remote", "add", "publication", str(missing))
    Repo.git(directory, "update-ref", "refs/remotes/publication/main", head)
    Repo.git(directory, "config", f"branch.{branch}.remote", "publication")
    Repo.git(directory, "config", f"branch.{branch}.merge", "refs/heads/main")
    plans = LIVE_PLAN_READINGS
    with LaunchRoot.from_path(held_bus.root).selected():
        prepared = TeamInputs.prepare(
            held_bus, held_bus.registry.snapshot().team_project.require(), ProgressRead(), plans,
            OrderEditCountReadings(),
        )
        progress = prepared.pulls.progress((todo,), held_bus.registry)[todo.id]
        assert isinstance(progress, UnreadProgress)
        assert str(directory) in progress.reason and str(missing) in progress.reason
        observed = TeamObservation.read(
            held_bus, prepared, plans=plans)
    (unread,) = (state for state in observed.states if state.unit.name == todo.held().owner)
    assert isinstance(unread, Unreadable)
    assert progress.reason == unread.reason
    assert unread.readable_units() == ()
    assert any(state.unit.name == "outsider" for state in observed.states)


@pytest.mark.parametrize(
    "primary,broken_metadata",
    ((False, True), (True, True), (False, False)),
    ids=("home", "order", "nongit-home"),
)
def test_heartbeat_keeps_every_teammate_when_one_checkout_is_unreadable(
    held_bus, tmp_path, primary, broken_metadata, installed_runtime
):
    colleague = replace(held_bus.registry.require("colleague"),
                   process_identity=ProcessIdentity.capture(os.getpid()))
    held_bus.registry.register(colleague)
    primary_order = held_bus.goals.todos.get("P1")
    healthy_source = SourceRepository.create(tmp_path / "healthy-source", primary_order.repo)
    outsider = replace(held_bus.registry.require("outsider"), worktree=Checkout(healthy_source.checkout))
    held_bus.registry.register(outsider)
    checked = primary_order.order.checked()
    held_bus.goals.update_goal("outsider", CreateProblemGoalAction(
        problem="P3", request=primary_order.request.require(),
        assigner=colleague.incarnation, repo=primary_order.repo, text="Independent healthy work",
        review_at=RecordedEventTime(time.time() + 3600),
        order=replace(checked, id=OrderId.mint(),
                      check=replace(checked.check, directory=outsider.project_path)),
    ))
    with LaunchRoot.from_path(held_bus.root).selected():
        baseline = observe_team(held_bus, ProgressRead())
        healthy, = (card for card in baseline.states if card.unit == outsider.incarnation)
        if primary:
            checkout = checked.check.directory
            (checkout / ".git").rename(checkout / "saved-git")
            (checkout / ".git").write_text("gitdir: ./removed-git-directory\n")
        else:
            unread_checkout(held_bus, tmp_path)
        if not broken_metadata:
            (held_bus.registry.require("worker").project_path / ".git").unlink()
        observed = observe_team(held_bus, ProgressRead())
        cards = observed.states
        worker, = (card for card in cards if card.unit.name == "worker")
        assert {card.unit.name for card in cards} >= {"worker", "outsider"}
        assert next(card for card in cards if card.unit == outsider.incarnation) == healthy
        assert healthy.orders == ("P3",)
        if broken_metadata:
            assert isinstance(worker, Unreadable)
            with pytest.raises((GitCommandError, WorkBranchError)) as source_failure:
                worker.source.require_read()
            assert worker.reason == str(source_failure.value)
        else:
            assert not isinstance(worker, Unreadable)
        asyncio.run(ObservedHeartbeat(observed).run(lambda: nullcontext(held_bus)))
        published, = TeamBoardPublicationStore.read_all(held_bus.root)
        assert published == current_hud(held_bus, colleague.name, observed.frame, cards,
                                        published.usage)
        assert tuple(unit.unit for unit in published.units) == tuple(card.unit for card in cards)
        packets = TeamUpdate.latest(held_bus, colleague.incarnation)
        assert tuple(ping for packet in packets for ping in packet.handled
                     if isinstance(ping, TeammatePing)) == tuple(
            TeammatePing.capture(card) for card in cards if card.attention_items())
