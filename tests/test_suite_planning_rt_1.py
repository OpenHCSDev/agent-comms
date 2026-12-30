"""Consolidated planning behavioral regression suite (15 modules, 55 tests)."""

import time
from functools import partial
from pathlib import Path
from agent_comms.errors import BirthChangedError
from agent_comms.messaging.channel_targets import ThreadTarget
from agent_comms.planning.goal_actions import (
    ChokeholdPausedGoalAction,
    CompletedGoalAction,
    OwnerInvocable,
    PausedGoalAction,
)
from agent_comms.planning.goal_states import ActiveGoal, CompletedGoal, OwnerPause
from agent_comms.projects.checkouts import Checkout
from agent_comms.registry.threads import NativeThread
from agent_comms.task_attachments.owner_notices import ChokeholdNotice, VibeCheckNotice
from agent_comms.team.team_hud import Chokehold
from agent_comms.transport.tool_caller import ThreadCaller
from agent_comms.transport.tool_invocation import invoke_tool
from dataclasses import replace
from python_introspect.nominal.field_codec import FieldCodec
from agent_comms.planning.orders import (
    CheckedCommitDelivery,
    CommitDelivery,
    DraftListedPullRequest,
    DraftPullRequest,
    ListedPullRequest,
    MergedListedPullRequest,
    MergedPullRequest,
    OrderDelivery,
    UnmergedListedPullRequest,
    UnmergedPullRequest,
)
from agent_comms.planning.pull_requests import (
    BranchDeliveryMerge,
    DeliveryMerge,
    MainDeliveryMerge,
    PullRequestCommit,
    UnmergedDeliveryMerge,
)
from agent_comms.projects.work_branches import WorkBranches
import pytest
from agent_comms.cli_bridges.claude_protocol import (
    ClaudeUserHeader,
    HumanPrompt,
    TaskNotification,
    TaskUserRecord,
)
from agent_comms.errors import UnreceivedAnswerError
from agent_comms.messaging.channel_targets import CommandTarget, TeammatesTag
from agent_comms.messaging.sending import TeamReceipts
from agent_comms.planning.order_words import VerdictReason
from agent_comms.planning.orders import (
    NoHeadOrder,
    ReviewedHeadVerdict,
    VerdictAudience,
)
from agent_comms.planning.owner_requests import RequestDirective
from agent_comms.projects.head_review import PullRequestHead
from agent_comms.registry.thread_model import DeclaredModel
from agent_comms.registry.threads import ExternalThread, SubagentThread
from agent_comms.team.order import TeamContext
from agent_comms.team.standing_rules import DirectiveUnacted
from agent_comms.transport.tool_caller import ForkCaller, PeerCaller
from test_forks import command, fork_bus  # noqa: F401  (fixture)
import sqlite3
from agent_comms.errors import UnresolvedAttemptError
from agent_comms.execution.turn_failure import BackendFailed, FailedTurnResolution
from agent_comms.nominal.field_codec import GoalId, NoAttemptId, RetryDecisionId
from agent_comms.planning.attempt_resolution import DecidedResolution, RetryDecision
from agent_comms.planning.goal_attempts import GoalAttemptStore
from agent_comms.planning.goal_generation import (
    BlockedGeneration,
    CancelledGeneration,
    ReadyGeneration,
)
from agent_comms.planning.goal_ledger import AttemptRecord, GoalWorkDecision
import os
from agent_comms.comms import wire
from agent_comms.execution.process_platform import ProcessIdentity
from agent_comms.planning.goal_actions import (
    ActiveGoalAction,
    BlockedGoalAction,
    GoalPrecondition,
    OwnerInvocable,
    PausedGoalAction,
    SetGoalAction,
)
from agent_comms.planning.goal_scope import OneGoal
from agent_comms.planning.goal_states import UnrecordedBlockGoal
from agent_comms.planning.goals import Goal
from agent_comms.storage.locked_store import RegistryFile
from agent_comms.transport.request import ToolRequest
from conftest import installed_comms
from agent_comms.transport.tools.goals import CommsGoalTool
from agent_comms.planning.goal_actions import ActiveGoalAction
from agent_comms.planning.goal_actions import ClearGoalAction
from agent_comms.planning.goal_actions import CompletedGoalAction
from agent_comms.planning.goal_actions import GoalAction
from agent_comms.planning.goal_actions import PausedGoalAction
from agent_comms.planning.goal_actions import RetryGoalAction
from agent_comms.planning.goal_actions import SetGoalAction
from agent_comms.planning.goal_control import GoalControlSource
from agent_comms.planning.goals import GoalDeclaration
from agent_comms.planning.goals import NoGoal
from agent_comms.nominal.field_codec import GoalId
import json
from agent_comms.errors import StaleAttemptError, UnresolvedAttemptError
from agent_comms.execution.turn_failure import BackendFailed, FailedTurnResolution, FinalStopMissing
from agent_comms.execution.turn_lease import FinishedTurn, StoredTurnRecord, TurnLeaseFence
from agent_comms.nominal.field_codec import GoalId, TurnId
from agent_comms.planning.goal_failure_observation import NoFailedTurnEvidence
from agent_comms.planning.goal_generation import BlockedGeneration
from agent_comms.planning.goal_ledger import AttemptRecord, FailedTurnObservation, Generation
from agent_comms.registry.registry_store import RegistryStore
from agent_comms.registry.thread_identity import RecordedThreadIncarnation, TurnIdentity
import subprocess
from agent_comms.cli import main
from agent_comms.execution.root_runtime import RootRuntime
from python_introspect.nominal.field_codec import FieldCodec
from agent_comms.nominal.field_codec import GoalId
from agent_comms.planning.goal_actions import (
    ActiveGoalAction,
    BlockedGoalAction,
    CompletedGoalAction,
    EditGoalAction,
    GoalAction,
    GoalPrecondition,
    OwnerInvocable,
    PausedGoalAction,
    SetGoalAction,
    StandbyGoalAction,
)
from agent_comms.planning.goal_events import GoalChanged, GoalUnchanged
from agent_comms.planning.goal_presentation import UnpublishedGoalSnapshot
from agent_comms.planning.goal_states import OwnerPause, PausedGoal
from agent_comms.registry.thread_identity import RecordedThreadIncarnation
from agent_comms.transport.owner_connection import CapturedOwner
from agent_comms.transport.runtime_request import RuntimeRequest
from agent_comms.transport.runtime_requests import UpdateGoalRuntimeRequest
from agent_comms.messaging.routing import ScheduledTurn
from agent_comms.nominal.field_codec import AcpSessionId
from agent_comms.planning.goal_generation import (
    ReadyGeneration,
    ReservedGeneration,
)
from agent_comms.planning.goal_states import ActiveGoal
from delivery_owner_fixture import canonical_agent
from agent_comms.planning.goal_actions import (
    ActiveGoalAction,
    GoalPrecondition,
    OwnerInvocable,
    PausedGoalAction,
    SetGoalAction,
)
from goal_owner_fixture import canonical_goal_wire
from agent_comms.execution.input_disposition import InputDispositions
from agent_comms.execution.input_key import BusInputKey
from agent_comms.messaging.messages import NoticeRole
from python_introspect.nominal.field_codec import FieldCodec
from agent_comms.nominal.field_codec import TurnId
from agent_comms.planning.goal_actions import GoalPrecondition, SetGoalAction, StandbyGoalAction
from agent_comms.planning.goal_waits import GoalWaitTarget
from agent_comms.planning.goal_waits import NoGoalWait
from agent_comms.planning.goal_waits import GoalWaits
from agent_comms.planning.goal_waits import GoalWaitTargetRow
from agent_comms.planning.goal_waits import RecordedGoalWait
from agent_comms.storage.typed_table import ReconciledFile
from agent_comms.storage.typed_table import WriterOwnedFile
from test_goal_standby_liveness import _finish
from test_goal_standby_liveness import _waiting
from agent_comms.context_segments.wake_values import NoWakeGoalContext, WakeGoalContext
from agent_comms.errors import RelationViolationError
from agent_comms.execution.reported_turn import NoReportedTurn, ReportedTurn, ReportedTurnState
from python_introspect.nominal.field_codec import FieldCodec
from agent_comms.nominal.field_codec import GoalId, TurnId
from agent_comms.planning.goal_actions import (
    ActiveGoalAction,
    BlockedGoalAction,
    ClearGoalAction,
    CompletedGoalAction,
    GoalAction,
    GoalPrecondition,
    PausedGoalAction,
    SetGoalAction,
)
from agent_comms.planning.goals import Goal, NoGoal
from agent_comms.planning.task_scope import GoalTaskScope, TurnTaskScope
from agent_comms.registry.threads import ChosenModel, NativeThread, NextTurnConfiguration, Thread
from agent_comms.transport.tools.goals import CommsGoalTool, CommsResumeGoalTool, CommsSetGoalTool
from contextlib import closing
from agent_comms.execution.input_key import AcpInputKey
from agent_comms.nominal.field_codec import GoalId, InputId
from agent_comms.planning.goal_actions import (
    ActiveGoalAction,
    GoalPrecondition,
    ModelInvocable,
    OwnerInvocable,
    RetryGoalAction,
    RuntimeInvocable,
)
from agent_comms.planning.goal_generation import ReadyGeneration
from agent_comms.planning.goal_ledger import MissingGoalGenerationError
from agent_comms.planning.goal_states import BlockedGoal
from agent_comms.planning.goal_states import CompletedGoal
from test_problem_goal_completion import AssignedProblems, assigned_problems


# --- test_chokehold_release.py ---

def _teammate(comms, monkeypatch, name):
    monkeypatch.setenv("AGENT_COMMS_THREAD", name)
    comms.registry.declare(NativeThread(name=name, tags=frozenset(), worktree=Checkout(Path("/wt"))))
    partial(invoke_tool, caller=ThreadCaller(name))(comms, "comms_set_goal", {"text": "work"})


def _chokehold(comms, name):
    birth = comms.registry.require(name).incarnation
    check = VibeCheckNotice(birth).publish(comms.messaging, ThreadTarget(name), "Check")
    return Chokehold(birth, check)


def _burst(comms, teammate):
    with comms.bus.bus.reading() as source:
        return ChokeholdNotice.lines(source, comms.registry.snapshot(), teammate, time.time())


def test_only_the_teammate_a_chokehold_paused_is_held(comms, monkeypatch):
    _teammate(comms, monkeypatch, "choked")
    _teammate(comms, monkeypatch, "owner-paused")
    comms.goals.update_goal("choked", ChokeholdPausedGoalAction())
    comms.goals.update_goal("owner-paused", PausedGoalAction())

    assert comms.registry.require("choked").goal.held_for_compliance
    assert not comms.registry.require("owner-paused").goal.held_for_compliance


def test_a_chokehold_pauses_only_the_teammate_who_ignored_the_check(comms, monkeypatch):
    """Teammates sharing the board keep working; the one who ignored the vibe check stops."""
    _teammate(comms, monkeypatch, "ignored")
    _teammate(comms, monkeypatch, "running")
    _chokehold(comms, "ignored").enforce(comms)

    assert comms.registry.require("ignored").goal.held_for_compliance
    assert not comms.registry.require("running").goal.held_for_compliance
    assert _burst(comms, "ignored")


def test_a_chokehold_never_pauses_a_thread_that_replaced_its_teammate(comms, monkeypatch):
    """Decided for A's first birth; A is replaced under the same name before enforcement. The
    replacement is neither paused nor told, and the refusal is a declared one the heartbeat
    records as not applied."""
    import pytest


    _teammate(comms, monkeypatch, "a")
    first = comms.registry.require("a")
    rule = _chokehold(comms, "a")
    comms.registry.unregister("a")
    comms.registry.remove("a")
    comms.registry.declare(NativeThread("a", first.tags, first.worktree, created_at=first.created_at + 1))
    partial(invoke_tool, caller=ThreadCaller("a"))(comms, "comms_set_goal", {"text": "work"})

    with pytest.raises(BirthChangedError):
        rule.enforce(comms)
    assert not comms.registry.require("a").goal.held_for_compliance
    assert not _burst(comms, "a")


def test_a_chokehold_leaves_an_owner_pause_alone(comms, monkeypatch):
    """A goal the owner paused must not kill the heartbeat before the burst goes out."""
    _teammate(comms, monkeypatch, "owner-paused")
    comms.goals.update_goal("owner-paused", PausedGoalAction(), actor=OwnerInvocable)
    _chokehold(comms, "owner-paused").enforce(comms)

    assert not comms.registry.require("owner-paused").goal.held_for_compliance
    assert _burst(comms, "owner-paused")


def test_a_chokehold_leaves_a_completed_goal_terminal(comms, monkeypatch):
    """An ignored check is still announced, but completed work is never pause-resumed."""
    _teammate(comms, monkeypatch, "completed")
    comms.goals.update_goal("completed", CompletedGoalAction())

    _chokehold(comms, "completed").enforce(comms)

    assert isinstance(comms.registry.require("completed").goal.require().state, CompletedGoal)
    assert not comms.registry.require("completed").goal.held_for_compliance
    assert _burst(comms, "completed")


def test_any_teammate_can_pull_the_emergency_release(comms, monkeypatch):
    """The andon cord: an ordinary teammate's pull resumes the goals a chokehold paused,
    leaves an owner pause alone, and posts the pull under its own name."""

    _teammate(comms, monkeypatch, "choked")
    _teammate(comms, monkeypatch, "owner-paused")
    _teammate(comms, monkeypatch, "puller")
    comms.goals.update_goal("choked", ChokeholdPausedGoalAction())
    comms.goals.update_goal("owner-paused", PausedGoalAction(), actor=OwnerInvocable)

    released = invoke_tool(comms, "comms_emergency_release", {}, caller=ThreadCaller("puller"))

    assert [identity["name"] for identity in released["release"]["released"]] == ["choked"]
    assert type(comms.registry.require("choked").goal.require().state) is ActiveGoal
    assert type(comms.registry.require("owner-paused").goal.require().state.pause_source) is OwnerPause


def test_a_chokehold_older_than_any_horizon_is_still_answerable(comms, monkeypatch):
    """The pause outlives every burst horizon; its question must too, or the quoting answer
    that releases it can never match a line."""
    _teammate(comms, monkeypatch, "ignored")
    _chokehold(comms, "ignored").enforce(comms)
    sent = time.time()
    monkeypatch.setattr(time, "time", lambda: sent + 30 * 24 * 60 * 60)

    assert comms.registry.require("ignored").goal.held_for_compliance
    assert _burst(comms, "ignored")


# --- test_delivery_merge.py ---

def test_delivery_integration_members_keep_their_data_through_the_only_codec():
    for state in (MainDeliveryMerge(), BranchDeliveryMerge('release', 'b' * 40),
                  UnmergedDeliveryMerge(('fix/order',))):
        delivery = CheckedCommitDelivery(commit='a' * 40, delivered_commit='a' * 40, merge=state)
        restored = FieldCodec.decode(OrderDelivery, FieldCodec.encode(delivery))
        assert restored == delivery
        assert FieldCodec.decode(DeliveryMerge, FieldCodec.encode(state)) == state
        assert state.line in restored.line
        assert restored.work == f'delivered commit {"a" * 40}'


def test_named_forge_row_preserves_the_actual_nonmain_merge_target():
    original = MergedListedPullRequest(42, 'fix/order', 'a' * 40,
        updated='2026-10-19T12:00:01Z', base='release',
        reviewable_times=('2026-10-19T12:00:00Z',),
        merge=PullRequestCommit('b' * 40), merged='2026-10-19T12:00:00Z')
    row = FieldCodec.decode(ListedPullRequest, FieldCodec.encode(original))
    request = row.parsed((), ('proof-order',))
    assert type(request) is MergedPullRequest
    assert request.base == 'release'
    assert request.merge == 'b' * 40
    assert request.merged_at < request.updated_at
    assert request.orders == ('proof-order',)
    assert FieldCodec.decode(ListedPullRequest, FieldCodec.encode(row)) == row


def test_pr_merge_record_requires_both_the_source_head_and_checked_merge():
    request = MergedPullRequest(42, 'fix/order', 'a' * 40, merge='b' * 40, merged_at=1.0)
    delivery = CommitDelivery(commit=request.merge, delivered_commit=request.head)
    assert request.delivery_merges(delivery) == MainDeliveryMerge()
    assert request.delivery_merges(replace(delivery, commit='c' * 40)) is None
    assert request.delivery_merges(replace(delivery, delivered_commit='c' * 40)) is None
    assert delivery.installation_commits == (request.merge,)
    assert replace(request, base='release').delivery_merges(delivery) == (
        BranchDeliveryMerge('release', request.merge))


def test_draft_query_row_preserves_membership_without_review_or_git_reads(tmp_path):

    original = DraftListedPullRequest(44, 'fix/draft', 'c' * 40,
        updated='2026-10-19T12:00:01Z', base='main',
        reviewable_times=('2026-10-19T12:00:00Z',))
    row = FieldCodec.decode(ListedPullRequest, FieldCodec.encode(original))
    request = row.parsed(('P664',), ('draft-order',))
    assert request == DraftPullRequest(44, 'fix/draft', 'c' * 40, row.updated_at,
                                     ('draft-order',), problems=('P664',))
    assert row.as_unmerged() == (row,)
    assert row.review_due(float('inf'), 0) == ()
    assert request.head_review_due(float('inf'), 0) == ()
    assert request.as_ready() == ()
    assert request.as_draft() == (request,)
    # This is not a repository: even attempting the diff would fail.
    reader = WorkBranches(tmp_path / 'not-a-repository')
    request.prepare_comparison(reader)
    assert request.empty_changes(reader) == ()
    assert FieldCodec.decode(ListedPullRequest, FieldCodec.encode(row)) == row


def test_unmerged_query_row_has_no_merge_fields():
    original = UnmergedListedPullRequest(43, 'fix/order', 'a' * 40,
        updated='2026-10-19T12:00:01Z', base='main',
        reviewable_times=('2026-10-19T12:00:00Z',))
    row = FieldCodec.decode(ListedPullRequest, FieldCodec.encode(original))
    request = row.parsed((), ('proof-order',))
    assert type(request) is UnmergedPullRequest
    assert tuple(request.merged_commits(0)) == ()
    assert FieldCodec.decode(ListedPullRequest, FieldCodec.encode(row)) == row


# --- test_fork_record_authority.py ---

REASON = VerdictReason("The existing class owns this behavior without another copy")


def test_shared_record_maintenance_does_not_make_a_successor_the_private_recipient(fork_bus):
    comms, source, _ = fork_bus
    comms.registry.declare(ExternalThread(
        "successor", frozenset({"comms", TeammatesTag.declared_name}), Checkout(source.checkout),
        model=DeclaredModel("anthropic/claude-opus-4-6")))
    retired = comms.registry.require("retained").incarnation
    comms.goals.todos.add_request(retired, "The retired teammate's request")
    ask = comms.messaging.send_user_message(
        CommandTarget.named("retained"), "Ship the retired teammate's fix",
        worktree=Checkout(source.checkout))
    ctx = TeamContext.read_root(comms.root).model_copy(update={"actor": PeerCaller("successor")})
    with pytest.raises(UnreceivedAnswerError, match=f"successor never received {ask.message_id}"):
        comms.messaging.send("successor", "colleague", "Answered", answers=(ask.reference,),
                             answerer=TeamReceipts(ctx.actor_identity, (ctx.incarnation,)))
    with pytest.raises(UnreceivedAnswerError, match=f"successor never received {ask.message_id}"):
        comms.messaging.send("successor", "colleague", "Answered", answers=(ask.reference,),
                             answerer=ctx.receipts)
    reply = comms.messaging.send("retained", "colleague", "Answered", answers=(ask.reference,),
                                 answerer=TeamReceipts(retired, (retired,))).message
    assert comms.bus.bus.lookup(reply.seq).answers == (ask.reference,)


def test_retained_owners_private_directive_does_not_become_every_peers_debt(fork_bus):
    comms, source, _ = fork_bus
    for name in ("peer-one", "peer-two"):
        comms.registry.declare(ExternalThread(
            name, frozenset({"comms", TeammatesTag.declared_name}), Checkout(source.checkout),
            model=DeclaredModel("anthropic/claude-opus-4-6")))
    retired = comms.registry.require("retained").incarnation
    request = comms.goals.todos.add_request(retired, "The retired teammate's request")
    ask = comms.messaging.send_user_message(
        CommandTarget.named("retained"), "Ship the retired teammate's fix",
        worktree=Checkout(source.checkout))
    comms.goals.todos.record_directive(
        request.id, RequestDirective(ask.seq, ask.timestamp + RequestDirective.window))
    owed = lambda name: {rule.message.message_id for rule in DirectiveUnacted.read_scan(comms, (comms.registry.require(name).incarnation,), comms.goals.held_orders())}
    assert ask.message_id not in owed("peer-one") | owed("peer-two")
    assert ask.message_id in owed("retained")
    ctx = TeamContext.read_root(comms.root).model_copy(
        update={"actor": PeerCaller("peer-one")})
    with pytest.raises(UnreceivedAnswerError, match=f"peer-one never received {ask.message_id}"):
        comms.messaging.send("peer-one", "colleague", "Answered", answers=(ask.reference,),
                             answerer=ctx.receipts)
    assert ask.message_id in owed("retained")
    comms.messaging.send("retained", "colleague", "Answered", answers=(ask.reference,),
                         answerer=TeamReceipts(retired, (retired,)))
    assert ask.message_id not in owed("retained")


@pytest.mark.parametrize("fork_count", (1, 3))
def test_channel_delivery_excludes_forks_but_keeps_rosters_and_team_answers(fork_bus, fork_count):
    comms, _, _ = fork_bus
    parent = comms.registry.require("colleague")
    comms.registry.register(replace(
        parent, tags=parent.tags | {TeammatesTag.declared_name}))
    comms.registry.register_child("slot", "colleague", SubagentThread, comms.goals)
    forks = tuple(ForkCaller(f"review-{index}") for index in range(fork_count))
    for fork in forks:
        fork.join(comms, "colleague")

    snapshot = comms.registry.snapshot()
    for fork in forks:
        assert snapshot.require(fork.name).tags == snapshot.require("colleague").tags
        for channel in ("#comms", TeammatesTag.channel()):
            roster = CommandTarget.named(channel).resolve(snapshot, comms.bus.require_channel)
            assert fork.name in {member.thread.name for member in roster.members}

    ask = comms.messaging.send("worker", "#comms", "Review the owner change").message
    delivery = comms.bus.bus.delivery(ask.seq)
    assert {row.canonical_thread for row in delivery.recipients} == {
        "colleague", "other", "retained", "slot", *(fork.name for fork in forks)}
    dm = comms.messaging.send("worker", "colleague", "Review the private owner change").message
    for fork in forks:
        # A private post to the parent gives the fork no receipt of its own.
        with pytest.raises(UnreceivedAnswerError):
            comms.messaging.send(fork.name, "worker", "Without teammate authority",
                                 answers=(dm.reference,))
        context = TeamContext.read_root(comms.root).model_copy(update={"actor": fork})
        reply = context.published(VerdictAudience(("worker",)), "Reviewed the owner",
                                  answers=(dm.reference,))
        assert reply.sender == fork.name
        assert comms.bus.bus.lookup(reply.seq).answers == (dm.reference,)

    # Excluding channel copies must not remove the fork's direct address.
    direct = comms.messaging.send("worker", forks[0].name, "A direct fork request").message
    assert tuple(row.canonical_thread for row in comms.bus.bus.delivery(direct.seq).recipients) == (
        forks[0].name,)


def test_a_fork_whose_record_is_a_head_verdict_may_stop(fork_bus):
    comms, source, _ = fork_bus
    ForkCaller("fork-verdict").join(comms, "colleague")
    refused = command(comms, "order", "retire", "--fork", "fork-verdict")
    assert refused.returncode != 0 and "recorded nothing in Core" in refused.stderr
    fork = comms.registry.require("fork-verdict").incarnation
    NoHeadOrder().record_review(comms.goals, PullRequestHead(source.github, 1, "a" * 40),
                                ReviewedHeadVerdict(REASON), fork)
    retired = command(comms, "order", "retire", "--fork", "fork-verdict")
    assert retired.returncode == 0, retired.stderr


def test_a_task_notification_is_never_owner_words():
    header = ClaudeUserHeader.model_validate(
        {"type": "user", "promptId": "p", "origin": {"kind": TaskNotification.declared_name}})
    assert header.record_type() is TaskUserRecord
    text = "<task-notification><task-id>x</task-id></task-notification>"
    assert TaskNotification(kind=TaskNotification.declared_name).owner_words(text) == ()
    assert HumanPrompt().owner_words("ship it") == ("ship it",)


# --- test_goal_attempt_lifecycle.py ---

@pytest.fixture
def store(tmp_path):
    root = tmp_path / "owner"
    root.mkdir(mode=0o700)
    return GoalAttemptStore.initialize(root)


def test_current_saved_failure_and_history_survive_retry_and_retirement(store):
    decision = RetryDecision(RetryDecisionId.mint())
    goal_id = GoalId.mint()
    store.create_goal(goal_id)
    attempt = store.reserve(goal_id, 1)
    with sqlite3.connect(store.path) as conn:
        # Declaring absence must not change the retained SQL NULL representation.
        assert conn.execute("SELECT resolution FROM attempt_record").fetchone() == (None,)
    store.claim_launch(attempt)
    attempt.fail(store, FailedTurnResolution(BackendFailed))
    reopened = GoalAttemptStore.at(store.root)
    assert reopened.snapshot(goal_id).lifecycle == BlockedGeneration()
    with pytest.raises(UnresolvedAttemptError):
        reopened.resume(goal_id, 1)
    successor = reopened.authorize_retry(
        goal_id,
        expected_generation=1,
        attempt_id=attempt.attempt_id,
        decision=decision,
    )
    assert successor.lifecycle == ReadyGeneration()
    reopened.retire_goal(goal_id, expected_generation=2, attempt_id=NoAttemptId())
    final = GoalAttemptStore.at(store.root)
    assert final.snapshot(goal_id).lifecycle == CancelledGeneration()
    with sqlite3.connect(store.path) as conn:
        attempts = AttemptRecord.select(conn)
        assert [(row.reservation, row.phase.declared_name, row.resolution) for row in attempts] == [
            (attempt, "resolved", DecidedResolution(decision))
        ]
        decisions = GoalWorkDecision.select(conn)
        assert [(row.decision, row.generation) for row in decisions] == [(decision, 1)]
    with pytest.raises(UnresolvedAttemptError):
        reopened.ready_grant(goal_id, 2)


# --- test_goal_block_reason.py ---

def _owner(tmp_path):
    comms = installed_comms(tmp_path)
    comms.registry.declare(NativeThread(name='worker', tags=frozenset(), worktree=Checkout(tmp_path)))
    goal = comms.goals.update_goal("worker", SetGoalAction(text="Finish selected work"))
    assert goal is not None
    return comms, goal


def test_missing_or_blank_block_reason_rejects_without_side_effects(tmp_path, monkeypatch):
    comms, original = _owner(tmp_path)
    progressed = comms.goals.update_goal(
        "worker", ActiveGoalAction(progress="Verified 2 of 3 items")
    )
    assert progressed is not None
    before_history = comms.goals.goal_history("worker", OneGoal(original.id))
    before_registry = (RegistryFile.path_in(tmp_path)).read_bytes()
    monkeypatch.setenv("AGENT_COMMS_THREAD", "worker")

    for kwargs in (
        {},
        {"progress": " \n "},
        {"block_reason": "  ", "progress": "old progress must not become a reason"},
        {"block_reason": "x" * 1025},
    ):
        with pytest.raises(ValueError):
            comms.goals.update_goal(
                "worker", BlockedGoalAction(expect=GoalPrecondition(goal_id=OneGoal(original.id)), **kwargs)
            )
        assert comms.registry.require("worker").goal == progressed
        assert (RegistryFile.path_in(tmp_path)).read_bytes() == before_registry
        assert comms.goals.goal_history("worker", OneGoal(original.id)) == before_history

    with pytest.raises(ValueError):
        CommsGoalTool.invoke(
            comms,
            {"goal_id": original.id, "status": "blocked", "progress": " \t "}, caller=ThreadCaller("worker"),
        )
    assert (RegistryFile.path_in(tmp_path)).read_bytes() == before_registry


def test_unrecorded_block_is_labeled_unavailable_not_inferred_from_progress(tmp_path):
    comms, goal = _owner(tmp_path)
    thread = comms.registry.require("worker")
    recorded = Goal(
        goal.text, goal.id, published_seq=goal.published_seq, state=UnrecordedBlockGoal(), progress="Unrelated old progress"
    )
    comms.registry.register(replace(thread, goal=recorded), comms.registry.status("worker"))
    observed = wire(tmp_path).goals.goal_execution("worker")
    assert "reason unavailable" in observed.presentation("worker").summary
    assert "Unrelated old progress" not in observed.presentation("worker").summary


def test_owner_resume_refusal_preserves_pause_and_prior_progress(tmp_path):

    comms, original = _owner(tmp_path)
    comms.registry.declare(
        replace(
            comms.registry.require("worker"), process_identity=ProcessIdentity.capture(os.getpid())
        )
    )
    progressed = comms.goals.update_goal(
        "worker", PausedGoalAction(progress="Half verified by the owner")
    )
    assert progressed is not None
    store = comms.goals.open_goal_store()
    reservation = store.reserve(original.id, 1)
    reservation.fail(store, FailedTurnResolution(BackendFailed))

    with pytest.raises(ValueError):
        comms.goals.update_goal(
            "worker",
            ActiveGoalAction(
                expect=GoalPrecondition(expected_owner=ProcessIdentity.capture(os.getpid()), goal_id=OneGoal(original.id))
            ),
            actor=OwnerInvocable,
        )
    reloaded = wire(tmp_path).registry.require("worker").goal
    assert reloaded == progressed
    assert reloaded.progress == "Half verified by the owner"
    execution = comms.goals.goal_execution("worker")
    assert execution.source == progressed.state.source
    assert comms.goals.goal_history("worker", OneGoal(original.id))[-1].after == reloaded


# --- test_goal_control_source.py ---

class ControlProbe(GoalControlSource[object, GoalAction[GoalDeclaration], Goal, GoalDeclaration]):
    def __init__(self, observed: GoalDeclaration, reply: GoalDeclaration) -> None:
        self.observed = observed
        self.reply = reply
        self.calls: list[tuple[object, ...]] = []

    async def observed_goal(self, authority: object) -> GoalDeclaration:
        self.calls.append((GoalControlSource.observed_goal, authority))
        return self.observed

    async def change_goal_control(
        self, authority: object, action: type[GoalAction[GoalDeclaration]], goal: Goal,
    ) -> GoalDeclaration:
        self.calls.append((GoalControlSource.change_goal_control, authority, action, goal))
        return self.reply

    async def set_goal_control(self, authority: object, text: str) -> GoalDeclaration:
        self.calls.append((GoalControlSource.set_goal_control, authority, text))
        return self.reply

    async def retry_goal_control(self, authority: object, goal: Goal) -> GoalDeclaration:
        self.calls.append((GoalControlSource.retry_goal_control, authority, goal))
        return self.reply


@pytest.mark.asyncio
@pytest.mark.parametrize("action", (ActiveGoalAction, PausedGoalAction, CompletedGoalAction, ClearGoalAction))
async def test_control_keeps_the_original_authority_and_checkpoint(
    action: type[GoalAction[GoalDeclaration]],
) -> None:
    original = Goal("Original objective", GoalId.mint(), 1, revision=7)
    reply = NoGoal()
    source = ControlProbe(original, reply)
    authority = object()
    assert await action.submit_control(source, authority) is reply
    assert source.calls == [
        (GoalControlSource.observed_goal, authority),
        (GoalControlSource.change_goal_control, authority, action, original),
    ]


@pytest.mark.asyncio
async def test_set_does_not_require_an_existing_goal() -> None:
    goal = Goal("New objective", GoalId.mint(), 1)
    source = ControlProbe(NoGoal(), goal)
    authority = object()
    assert await SetGoalAction.submit_control(source, authority, goal.text) is goal
    assert source.calls == [(GoalControlSource.set_goal_control, authority, goal.text)]


@pytest.mark.asyncio
async def test_retry_uses_the_original_goal_without_becoming_a_status_change() -> None:
    goal = Goal("Original objective", GoalId.mint(), 1, revision=7)
    source = ControlProbe(goal, goal)
    authority = object()
    assert await RetryGoalAction.submit_control(source, authority) is goal
    assert source.calls == [
        (GoalControlSource.observed_goal, authority),
        (GoalControlSource.retry_goal_control, authority, goal),
    ]


# --- test_goal_failure_observation.py ---

@pytest.fixture
def bound(tmp_path, *, thread_registration):
    root = tmp_path / "private"
    root.mkdir(mode=0o700)
    store = GoalAttemptStore.initialize(root)
    goal_id = GoalId.mint()
    goal = Goal("private goal prose", goal_id, published_seq=0, revision=2)
    owner = NativeThread(
        'owner', frozenset(), Checkout(Path('/private-worktree')),
        process_identity=ProcessIdentity.capture(os.getpid()), created_at=10.0,
        goal=goal, turn_generation=7, turn_record=FinishedTurn(TurnId('a' * 32)))
    store.create_goal(goal.id)
    permit = store.claim_launch(store.reserve(goal.id, 1))
    identity = TurnIdentity(owner.incarnation, 7)
    lease = TurnLeaseFence(
        identity, TurnId('aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa'), 3,
        record=StoredTurnRecord.for_identity(thread_registration.store.path, identity, registry_type=RegistryStore),
    )
    observation = FailedTurnObservation.from_terminal(
        permit.reservation, owner=owner, goal=goal, lease=lease,
        turn_id=lease.turn_id, claim_scope=3, current_owner=owner, current_claim=3,
        failure=FinalStopMissing("Pi ended without its final stop"),
    )
    assert observation is not None
    return store, owner, lease, observation


def rows(store, table):
    with sqlite3.connect(store.path) as conn:
        return conn.execute(f"SELECT * FROM {table}").fetchall()


def test_duplicate_callback_and_restart_preserve_failure_bytes(bound):
    store, owner, _, observation = bound
    observation.reservation.fail(
        store, FailedTurnResolution(BackendFailed), observation=observation
    )
    before = store.path.read_bytes()
    for current in (store, GoalAttemptStore.at(store.root)):
        with pytest.raises(StaleAttemptError):
            observation.reservation.fail(
                current, FailedTurnResolution(BackendFailed), observation=observation
            )
        with pytest.raises(UnresolvedAttemptError):
            current.resume(owner.goal.id, 1)
        with current.reader_snapshot() as connection:
            assert Generation.require(connection, goal_id=owner.goal.id).failure_evidence(connection) == observation.evidence
    assert store.path.read_bytes() == before
    assert len(rows(store, "failed_turn_evidence")) == 1
    assert observation.reservation.token not in json.dumps(rows(store, "failed_turn_evidence"))


@pytest.mark.parametrize("mutation", [
    {"identity": TurnIdentity(RecordedThreadIncarnation("owner", 11.0), 7)},
    {"turn_id": TurnId.mint()}, {"claimed_generation": 4},
    {"identity": TurnIdentity(RecordedThreadIncarnation("owner", 10.0), 8)},
])
def test_mismatched_turn_lease_is_not_bound(bound, mutation):
    store, owner, lease, observation = bound
    rejected = FailedTurnObservation.from_terminal(
        observation.reservation, owner=owner, goal=owner.goal,
        lease=replace(lease, **mutation), turn_id=lease.turn_id, claim_scope=3,
        current_owner=owner, current_claim=3, failure=BackendFailed("the provider refused the request"),
    )
    assert rejected is None
    observation.reservation.fail(store, FailedTurnResolution(BackendFailed), observation=rejected)
    assert store.snapshot(owner.goal.id).lifecycle == BlockedGeneration()
    with store.reader_snapshot() as connection:
        assert Generation.require(connection, goal_id=owner.goal.id).failure_evidence(connection) == NoFailedTurnEvidence()


@pytest.mark.parametrize("binding", ["token", "evidence_identity"])
def test_mismatched_permit_cannot_attach_observation_or_weaken_failure(bound, binding):
    store, owner, _, observation = bound
    another_goal_id = GoalId.mint()
    forged = (
        replace(observation, reservation=replace(observation.reservation, token="wrong"))
        if binding == "token"
        else replace(observation, evidence=replace(observation.evidence, goal_id=another_goal_id))
    )
    observation.reservation.fail(store, FailedTurnResolution(BackendFailed), observation=forged)
    assert rows(store, "failed_turn_evidence") == []
    assert store.snapshot(owner.goal.id).lifecycle == BlockedGeneration()
    with store.reader_snapshot() as connection:
        assert Generation.require(connection, goal_id=owner.goal.id).failure_evidence(connection) == NoFailedTurnEvidence()


def test_unclaimed_attempt_failure_has_no_backend_incident(bound):
    unclaimed_goal_id = GoalId.mint()
    store, owner, _, observation = bound
    store.create_goal(unclaimed_goal_id)
    reservation = store.reserve(unclaimed_goal_id, 1)
    reservation.fail(
        store,
        FailedTurnResolution(BackendFailed),
        observation=replace(observation, reservation=reservation),
    )
    assert store.snapshot(unclaimed_goal_id).lifecycle == BlockedGeneration()
    assert rows(store, "failed_turn_evidence") == []


def test_stale_attempt_cannot_record_an_incident(bound):
    store, owner, _, observation = bound
    store.retire_goal(owner.goal.id, expected_generation=1,
        attempt_id=observation.reservation.attempt_id)
    before = store.path.read_bytes()
    with pytest.raises(StaleAttemptError):
        observation.reservation.fail(
            store, FailedTurnResolution(BackendFailed), observation=observation
        )
    assert store.path.read_bytes() == before
    assert rows(store, "failed_turn_evidence") == []


def test_observation_insert_error_does_not_rollback_failure_fence(bound):
    store, owner, _, observation = bound
    with sqlite3.connect(store.path) as conn:
        conn.execute(
            "CREATE TRIGGER reject_observation BEFORE INSERT ON failed_turn_evidence "
            "BEGIN SELECT RAISE(ABORT,'injected observation failure'); END"
        )
    observation.reservation.fail(
        store, FailedTurnResolution(BackendFailed), observation=observation
    )
    assert store.snapshot(owner.goal.id).lifecycle == BlockedGeneration()
    with sqlite3.connect(store.path) as conn:
        assert AttemptRecord.one(conn, attempt_id=observation.reservation.attempt_id).phase.declared_name == "failed"
    assert rows(store, "failed_turn_evidence") == []
    with pytest.raises(UnresolvedAttemptError):
        store.resume(owner.goal.id, 1)


# --- test_goal_nominal.py ---

@pytest.fixture
def owner(tmp_path):
    comms = installed_comms(tmp_path)
    comms.registry.declare(NativeThread(name='worker', tags=frozenset(), worktree=Checkout(tmp_path)))
    goal = comms.goals.update_goal("worker", SetGoalAction(text="Keep the durable objective"))
    return comms, goal


@pytest.mark.parametrize(
    "action",
    [
        EditGoalAction(text="A revised objective"),
        PausedGoalAction(progress="Updated pause note"),
    ],
)
def test_every_pause_preserving_action_keeps_owner(owner, action):
    comms, goal = owner
    paused = comms.goals.update_goal("worker", PausedGoalAction(), actor=OwnerInvocable)
    changed = comms.goals.update_goal("worker", action, actor=OwnerInvocable)
    assert changed.id == paused.id and changed.revision == paused.revision + 1
    assert isinstance(changed.state, PausedGoal) and isinstance(changed.state.source, OwnerPause)
    # Immutable rewrites and cold reopen retain the original source in Goal.
    rewritten = replace(changed, progress="new report", revision=changed.revision + 1)
    comms.registry.register(replace(comms.registry.require("worker"), goal=rewritten))
    assert wire(comms.root).registry.require("worker").goal.state == paused.state
    assert comms.goals.goal_history("worker")[-1].after.state == paused.state


@pytest.mark.parametrize(
    "action",
    [ActiveGoalAction, StandbyGoalAction, CompletedGoalAction, BlockedGoalAction, PausedGoalAction],
)
def test_automated_transition_cannot_remove_owner_pause(owner, action):
    comms, _ = owner
    paused = comms.goals.update_goal("worker", PausedGoalAction(), actor=OwnerInvocable)
    with pytest.raises(ValueError):
        comms.goals.update_goal("worker", action(progress="reason"))
    assert comms.registry.require("worker").goal == paused


def test_cas_rejects_aba_and_unknown_payload_without_effects(owner):
    comms, goal = owner
    previous = comms.goals.goal_snapshot("worker")
    current = comms.goals.update_goal("worker", ActiveGoalAction(progress="same"))
    current = comms.goals.update_goal("worker", ActiveGoalAction(progress=""))
    assert current != goal
    action = GoalAction.from_payload({"kind": "completed", "progress": "done"})
    with pytest.raises(ValueError):
        comms.goals.update_goal(
            "worker", replace(action, expect=GoalPrecondition(expected_checkpoint=goal.captured))
        )
    with pytest.raises(ValueError):
        GoalAction.from_payload({"kind": "active", "text": "wrong action fields"})
    assert comms.registry.require("worker").goal == current
    assert comms.goals.goal_changed("worker", previous).snapshot.goal == current


def test_goal_changed_compares_goal_snapshots(owner):
    comms, _ = owner
    before = comms.goals.goal_snapshot("worker")
    assert isinstance(comms.goals.goal_changed("worker", before), GoalUnchanged)
    changed = comms.goals.update_goal("worker", ActiveGoalAction(progress="moved"))
    event = comms.goals.goal_changed("worker", before)
    assert event.snapshot == comms.goals.goal_snapshot("worker")
    assert event.snapshot.goal == changed
    assert isinstance(comms.goals.goal_changed("worker", event.snapshot), GoalUnchanged)


def test_owner_declaration_routes_without_claiming_complete_projection_equality(owner):
    comms, goal = owner
    assert UnpublishedGoalSnapshot().goal_changed(goal)
    published = comms.goals.goal_snapshot("worker")
    assert not published.goal_changed(goal)
    changed = wire(comms.root).goals.update_goal("worker", ActiveGoalAction(progress="external"))
    assert published.goal_changed(changed)
    assert comms.goals.goal_changed("worker", published) == GoalChanged(
        comms.goals.goal_snapshot("worker"))


def test_unrelated_attempt_commit_requests_a_real_comparison_not_a_second_revision(owner):
    comms, _ = owner
    published = comms.goals.goal_snapshot("worker")
    before = comms.registry.store.path.read_bytes()
    comms.goals.open_goal_store().create_goal(GoalId.mint())
    assert comms.registry.store.path.read_bytes() == before
    assert isinstance(comms.goals.goal_changed("worker", published), GoalUnchanged)


def test_original_proxy_decodes_typed_goal_control_at_json_boundary():
    original_goal_id = GoalId.mint()
    worker = RecordedThreadIncarnation("worker", 12.5)
    payload = UpdateGoalRuntimeRequest.proxy_payload(worker, None, {
        "status": PausedGoalAction, "goal_id": original_goal_id, "expected_revision": 7,
    })
    assert payload == {"action": "update_goal", "thread": "worker",
                       "captured": {"name": "worker", "created_at": 12.5}, "status": "paused",
                       "goal_id": original_goal_id, "expected_revision": 7}
    request = FieldCodec.decode(RuntimeRequest, json.loads(json.dumps(payload)))
    assert request == UpdateGoalRuntimeRequest(thread="worker", captured=CapturedOwner(worker),
        status=PausedGoalAction, goal_id=original_goal_id, expected_revision=7)
    with pytest.raises(ValueError):
        FieldCodec.decode(RuntimeRequest, {**payload, "status": "unrecorded"})


def test_fresh_cli_tool_process_preserves_owner_pause(owner, source_programs):
    comms, goal = owner
    paused = comms.goals.update_goal("worker", PausedGoalAction(), actor=OwnerInvocable)
    RootRuntime.publish(comms.root, source_programs.runtime)
    result = subprocess.run(
        [
            source_programs.script(main),
            "--root",
            str(comms.root),
            "tool",
            "--from",
            "worker",
            "--tool",
            "comms_goal",
            "--arguments",
            json.dumps(
                {
                    "goal_id": goal.id,
                    "status": "active",
                    "progress": "stale worker report",
                }
            ),
        ],
        text=True,
        capture_output=True,
        timeout=10,
    )
    assert result.returncode == 1, result.stderr
    assert comms.registry.require("worker").goal == paused


# --- test_goal_scheduler.py ---

async def test_reserved_goal_is_unchanged_and_schedules_after_operator_stop(comms, tmp_path):
    owner = canonical_agent(comms, auto_wake=False)
    thread = owner.sessions.declare_thread(str(tmp_path))
    session = AcpSessionId(thread.name)
    await owner.sessions.bind_owned(thread, session)
    try:
        goal = comms.goals.update_goal(thread.name, SetGoalAction(text="Finish the private work"))
        store = comms.goals.open_goal_store()
        generation = store.require_generation(goal.id)
        initial = owner.turns.goals.prepare_goal(session)
        assert isinstance(initial, ScheduledTurn)
        assert initial.goal_id == OneGoal(goal.id)
        permit = store.claim_launch(store.reserve(
            goal.id, generation.number, ready_grant=store.ready_grant(goal.id, generation.number),
        ))
        history = comms.registry.goal_history(thread.name)
        assert isinstance(store.require_generation(goal.id).lifecycle, ReservedGeneration)

        assert owner.turns.goals.prepare_goal(session) is None
        assert comms.registry.require(thread.name).goal == goal
        assert isinstance(comms.registry.require(thread.name).goal.state, ActiveGoal)
        assert comms.registry.goal_history(thread.name) == history

        # The same permit the operator retires; no Retry or goal-state repair.
        store.stopped_permit(goal.id).stop(store)
        assert isinstance(store.require_generation(goal.id).lifecycle, ReadyGeneration)
        scheduled = owner.turns.goals.prepare_goal(session)
        assert isinstance(scheduled, ScheduledTurn)
        assert scheduled.goal_id == OneGoal(goal.id)
        assert comms.registry.require(thread.name).goal == goal
        assert comms.registry.goal_history(thread.name) == history
        assert permit.reservation.generation + 1 == store.require_generation(goal.id).number
    finally:
        await owner.shutdown()


# --- test_goal_selection_owner.py ---

def test_owner_pause_refuses_review_and_active_precondition(tmp_path):
    comms = canonical_goal_wire(tmp_path / "wire")
    for name in ("worker", "peer"):
        comms.registry.declare(NativeThread(name, frozenset(), Checkout(tmp_path), process_identity=ProcessIdentity.capture(os.getpid())))
    original = comms.goals.update_goal("worker", SetGoalAction(text="Original objective"))
    paused = comms.goals.update_goal(
        "worker", PausedGoalAction(expect=GoalPrecondition(goal_id=OneGoal(original.id))),
        actor=OwnerInvocable,
    )
    for operation in (
        lambda: comms.goals.goal_input_review("worker", original.id, ["peer"]),
        lambda: comms.goals.update_goal("worker", ActiveGoalAction(
            expect=GoalPrecondition(goal_id=OneGoal(original.id), expected_state=ActiveGoal()),
        )),
    ):
        with pytest.raises(ValueError):
            operation()
        assert comms.registry.require("worker").goal == paused


# --- test_goal_wait_certified_reply.py ---

def register(comms, name):
    comms.registry.declare(
        NativeThread(name, frozenset(), Checkout(comms.root), process_identity=ProcessIdentity.capture(os.getpid()))
    )
    return comms.registry.require(name)


def test_first_wait_ignores_unreserved_reply_before_goal_publication(tmp_path):
    comms = canonical_goal_wire(tmp_path / "wire")
    register(comms, "owner")
    register(comms, "peer")
    old = comms.messaging.send("peer", "owner", "Before this goal").message
    goal = comms.goals.update_goal("owner", SetGoalAction(text="Wait for later work"))
    assert goal.published_seq == old.seq
    assert FieldCodec.decode(Goal, goal.to_wire()) == goal
    assert list(comms.goals.goal_input_review("owner", goal.id, ["peer"]).reviewed_inputs) == []
    # A recorded UNKNOWN remains reviewable even before the goal boundary.
    inputs = InputDispositions(comms.root)
    inputs.record(
        BusInputKey(old.seq), seq=old.seq, owner="owner", target="owner", text=old.body,
        claim_scope=comms.registry.snapshot().claim_generation("owner"),
    )
    assert list(comms.goals.goal_input_review("owner", goal.id, ["peer"]).reviewed_inputs) == [
        BusInputKey(old.seq)
    ]


def test_first_wait_reviews_reply_after_goal_publication(tmp_path):
    comms = canonical_goal_wire(tmp_path / "wire")
    register(comms, "owner")
    register(comms, "peer")
    goal = comms.goals.update_goal("owner", SetGoalAction(text="Wait for later work"))
    reply = comms.messaging.send("peer", "owner", "After this goal").message
    assert reply.seq > goal.published_seq
    assert list(comms.goals.goal_input_review("owner", goal.id, ["peer"]).reviewed_inputs) == [
        BusInputKey(reply.seq)
    ]


def test_thread_without_goal_has_no_wait(tmp_path):
    comms = canonical_goal_wire(tmp_path / "wire")
    register(comms, "owner")
    assert isinstance(comms.goals.goal_wait("owner"), NoGoalWait)


def test_original_reply_is_not_reassigned_to_same_name_replacement(tmp_path):
    comms = canonical_goal_wire(tmp_path / "wire")
    owner = register(comms, "owner")
    peer = register(comms, "peer")
    lease = comms.agents.begin_turn("peer", TurnId('6f42e257badc3c5ab4a67e743d8ab487')).turn_lease
    goal = comms.goals.update_goal("owner", SetGoalAction(text="Wait for original peer"))
    comms.goals.update_goal(
        "owner", StandbyGoalAction(expect=GoalPrecondition(goal_id=OneGoal(goal.id)), wait_for=("peer",))
    )
    wait = comms.goals.goal_wait("owner")
    reply = comms.messaging.send("peer", "owner", "Original dependency reply").message
    with comms.bus.bus.reading() as source:
        original = source.lookup(reply.seq)
        assert wait.matches(original, owner.incarnation.require_recorded())
        assert original.sender_lookup == peer.incarnation.lookup

    comms.agents.finish_turn(lease)
    comms.registry.unregister("peer")
    comms.registry.remove("peer")
    replacement = register(comms, "peer")
    assert peer.created_at != replacement.created_at
    with comms.bus.bus.reading() as source:
        original = source.lookup(reply.seq)
        assert wait.matches(original, owner.incarnation.require_recorded())
        replacement_wait = replace(
            wait, targets=(GoalWaitTarget(replacement.incarnation.require_recorded()),)
        )
        assert not replacement_wait.matches(original, owner.incarnation.require_recorded())
    assert wait.has_reply(comms.bus.bus, owner.incarnation.require_recorded())
    assert not replacement_wait.has_reply(comms.bus.bus, owner.incarnation.require_recorded())
    review = comms.goals.goal_input_review("owner", goal.id, ["peer"])
    assert list(review.reviewed_inputs) == []


def test_original_recipient_and_direct_reply_semantics_cannot_be_replaced(tmp_path):
    comms = canonical_goal_wire(tmp_path / "wire")
    owner = register(comms, "owner")
    register(comms, "other")
    register(comms, "peer")
    comms.agents.begin_turn("peer", TurnId('6f42e257badc3c5ab4a67e743d8ab487'))
    goal = comms.goals.update_goal("owner", SetGoalAction(text="Wait for original owner reply"))
    comms.goals.update_goal(
        "owner", StandbyGoalAction(expect=GoalPrecondition(goal_id=OneGoal(goal.id)), wait_for=("peer",))
    )
    wait = comms.goals.goal_wait("owner")
    wrong = comms.messaging.send("peer", "other", "Different addressed recipient").message
    notice = comms.messaging.send("peer", "owner", "Diagnostic only", role=NoticeRole()).message
    reply = comms.messaging.send("peer", "owner", "Original addressed reply").message
    with comms.bus.bus.reading() as source:
        assert not wait.matches(source.lookup(wrong.seq), owner.incarnation.require_recorded())
        assert not wait.matches(source.lookup(notice.seq), owner.incarnation.require_recorded())
        original = source.lookup(reply.seq)
        assert wait.matches(original, owner.incarnation.require_recorded())
        assert not replace(wait, after_seq=reply.seq).matches(original, owner.incarnation.require_recorded())

    comms.registry.rename("owner", "renamed-owner")
    comms.registry.rename("peer", "renamed-peer")
    assert wait.has_reply(comms.bus.bus, owner.incarnation.require_recorded())
    assert comms.goals.goal_input_review("renamed-owner", goal.id, ["renamed-peer"]).reviewed_inputs == (
        BusInputKey(reply.seq),)
    comms.registry.unregister("renamed-owner")
    comms.registry.remove("renamed-owner")
    replacement = register(comms, "owner")
    assert owner.created_at != replacement.created_at
    with comms.bus.bus.reading() as source:
        assert not replace(wait, owner=replacement.incarnation.require_recorded()).matches(
            source.lookup(reply.seq), replacement.incarnation.require_recorded()
        )
    assert not replace(wait, owner=replacement.incarnation.require_recorded()).has_reply(
        comms.bus.bus, replacement.incarnation.require_recorded()
    )


# --- test_goal_waits.py ---

def test_schema_carry_rederives_target_index_without_changing_saved_waits(tmp_path):
    comms, goal = _waiting(tmp_path)
    waits = comms.goals.waits
    original = waits.read()[goal.id]
    target = original.targets[0].incarnation
    orphan = GoalId.mint()
    with sqlite3.connect(waits.path) as db:
        before = db.execute("SELECT goal_id, wait FROM stored_goal_wait ORDER BY goal_id").fetchall()
        db.execute("INSERT INTO goal_wait_target VALUES (?, ?, ?)", (orphan, 0, target.lookup))
        db.execute("UPDATE goal_wait_target SET target_lookup=? WHERE goal_id=?",
                   (RecordedThreadIncarnation("other", 42.0).lookup, goal.id))
        index = GoalWaitTargetRow.indexes[0].name(GoalWaitTargetRow)
        db.execute(f'DROP INDEX "{index}"')
        db.commit()
        assert db.execute("PRAGMA foreign_key_check").fetchall()
        selected = ReconciledFile.existing_in(waits.root)[waits.path]
        assert selected is GoalWaits
        assert selected.reconcile_schema(db, WriterOwnedFile())
        assert not db.execute("PRAGMA foreign_key_check").fetchall()
        assert db.execute("SELECT goal_id, wait FROM stored_goal_wait ORDER BY goal_id").fetchall() == before
    assert waits.targeting(target) == (original,)
    assert waits.clear(goal.id)
    with waits.snapshot() as db:
        assert GoalWaitTargetRow.count(db) == 0


# --- test_goals.py ---

@pytest.fixture
def comms(tmp_path):
    """An installed root with one declared worker, the goal owner every test acts on."""
    comms = installed_comms(tmp_path)
    comms.registry.declare(NativeThread(name='worker', tags=frozenset(), worktree=Checkout(tmp_path)))
    return comms


def test_reported_turn_states_preserve_existing_wire_values():
    goal_id = GoalId.mint()
    turn_id = TurnId.mint()
    other_turn = TurnId.mint()
    turn_schema = FieldCodec.value_schema(TurnId)
    schema = {"anyOf": [{"type": "null"}, turn_schema]}
    assert FieldCodec.value_schema(ReportedTurnState) == schema
    assert FieldCodec.record_schema(Goal)["properties"]["reported_turn"] == schema
    assert FieldCodec.value_schema(NoReportedTurn) == {"anyOf": [{"type": "null"}]}
    assert FieldCodec.value_schema(ReportedTurn) == {"anyOf": [turn_schema]}
    absent = Goal('work', goal_id, published_seq=0)
    assert absent.reported_turn == NoReportedTurn()
    assert not absent.reports_turn(ReportedTurn(turn_id))
    assert not absent.reports_turn(NoReportedTurn())
    assert FieldCodec.encode(absent)['reported_turn'] is None
    assert FieldCodec.decode(Goal, FieldCodec.encode(absent)) == absent
    reported = Goal('work', goal_id, published_seq=0, reported_turn=ReportedTurn(turn_id))
    assert reported.reports_turn(ReportedTurn(turn_id))
    assert not reported.reports_turn(ReportedTurn(other_turn))
    assert FieldCodec.encode(reported)['reported_turn'] == turn_id
    assert FieldCodec.decode(Goal, FieldCodec.encode(reported)) == reported


def test_goal_survives_rename_and_reregistration(comms, tmp_path):
    goal = comms.goals.update_goal("worker", SetGoalAction(text="Verify the release"))
    comms.threads.set_thread_configuration(
            comms.registry.require('worker'), NextTurnConfiguration(model=ChosenModel('test/model')))
    comms.registry.declare(NativeThread(name='worker', tags=frozenset(), worktree=Checkout(tmp_path)))
    comms.threads.rename_self("renamed", caller=ThreadCaller("worker"))
    restored = wire(tmp_path).registry.require("worker")
    assert restored.goal == goal
    assert restored.model == DeclaredModel("test/model")
    assert restored.name == "renamed"
    comms.goals.update_goal("worker", PausedGoalAction())
    tool = CommsGoalTool
    with pytest.raises(ValueError):
        tool.invoke(comms, {"goal_id": goal.id, "status": "active", "progress": "late update"}, caller=ThreadCaller("worker"))
    replacement = comms.goals.update_goal("worker", SetGoalAction(text="New objective"))
    with pytest.raises(ValueError):
        comms.goals.update_goal(
            "worker", CompletedGoalAction(expect=GoalPrecondition(goal_id=OneGoal(goal.id)))
        )
    assert comms.registry.require("worker").goal == replacement
    comms.goals.update_goal("worker", ClearGoalAction())
    assert wire(tmp_path).registry.require("worker").goal == NoGoal()
    with pytest.raises(ValueError):
        comms.goals.update_goal("worker", ActiveGoalAction())
    with pytest.raises(ValueError):
        comms.goals.update_goal("worker", SetGoalAction(text=" "))
    with pytest.raises(ValueError):
        GoalAction.member_named("nonsense")


def test_no_goal_set_goal_and_cleared_goal_each_answer_from_the_member(comms, tmp_path):

    def stored() -> Thread:
        return wire(tmp_path).registry.require("worker")

    def absent(thread: Thread) -> None:
        assert thread.goal == NoGoal()
        context = comms.goals.wake_context(thread)
        assert isinstance(context.current_goal, NoWakeGoalContext)
        assert FieldCodec.encode(context)["current_goal"] is None
        assert thread.task_scope == TurnTaskScope(project=Checkout(tmp_path))
        with pytest.raises(RelationViolationError):
            thread.goal.require()

    absent(stored())
    goal = comms.goals.update_goal("worker", SetGoalAction(text="Ship the release"))
    thread = stored()
    assert thread.goal.require() == thread.goal.require().require_id(goal.id) == goal
    context = comms.goals.wake_context(thread)
    assert context.current_goal == WakeGoalContext(
        text="Ship the release", execution=comms.goals.goal_execution(thread.name), progress=goal.progress,
    )
    assert FieldCodec.encode(context)["current_goal"] == {
        "text": "Ship the release", "status": FieldCodec.encode(comms.goals.goal_execution(thread.name)),
        "progress": goal.progress,
    }
    scope = thread.task_scope
    assert scope == GoalTaskScope(project=Checkout(tmp_path), goal=goal.revision_key)
    scope.require_context(thread)
    comms.goals.update_goal("worker", ClearGoalAction())
    absent(stored())
    with pytest.raises(RelationViolationError):
        scope.require_context(stored())
    replacement = comms.goals.update_goal("worker", SetGoalAction(text="Ship the patch"))
    assert stored().task_scope == GoalTaskScope(project=Checkout(tmp_path), goal=replacement.revision_key)
    with pytest.raises(RelationViolationError):
        scope.require_context(stored())


@pytest.mark.parametrize("matched", (True, False))
def test_turn_scope_checks_project_before_its_original_predicate(comms, tmp_path, matched: bool):
    owner = comms.registry.require("worker")
    scope = owner.task_scope
    calls: list[str] = []

    def turn_scope_matches() -> bool:
        calls.append(owner.name)
        return matched

    assert scope.applies(owner, turn_scope_matches) is matched
    assert calls == [owner.name]
    foreign = comms.registry.declare(NativeThread(
        name="another-project", tags=frozenset(), worktree=Checkout(tmp_path / "another-project"),
    ))
    assert not scope.applies(foreign, turn_scope_matches)
    assert calls == [owner.name]


def test_turn_scope_checks_original_scope_before_its_turn_correction(comms):
    scope = comms.registry.require("worker").task_scope
    calls: list[str] = []

    def require_same_turn() -> None:
        calls.append("original turn checked")

    scope.require_correction(scope, require_same_turn)
    assert calls == ["original turn checked"]
    with pytest.raises(RelationViolationError, match="preserve its original scope"):
        scope.require_correction(scope.for_human(), require_same_turn)
    assert calls == ["original turn checked"]


def test_explicit_resume_tool_keeps_goal_id_and_rejects_stale_calls(comms):
    goal = comms.goals.update_goal("worker", SetGoalAction(text="Finish the release"))
    comms.goals.update_goal("worker", PausedGoalAction(progress="Paused after an uncertain turn"))
    resume = CommsResumeGoalTool

    result = resume.invoke(
        comms, {"goal_id": goal.id, "progress": "Explicitly resumed by the user"}, caller=ThreadCaller("worker")
    )
    assert result["goal"]["id"] == goal.id
    assert FieldCodec.decode(Goal, result["goal"]).state.declared_name == "active"
    assert comms.registry.require("worker").goal.progress == "Explicitly resumed by the user"

    with pytest.raises(ValueError):
        resume.invoke(comms, {"goal_id": goal.id, "progress": "stale duplicate"}, caller=ThreadCaller("worker"))
    comms.goals.update_goal(
        "worker", BlockedGoalAction(block_reason="Need owner input before retry.")
    )
    with pytest.raises(ValueError):
        resume.invoke(comms, {"goal_id": goal.id, "progress": "stale blocked update"}, caller=ThreadCaller("worker"))
    comms.goals.update_goal("worker", SetGoalAction(text="Replacement goal"))
    with pytest.raises(ValueError):
        resume.invoke(comms, {"goal_id": goal.id, "progress": "stale replaced goal"}, caller=ThreadCaller("worker"))


def test_agent_can_set_its_own_persistent_goal(comms):
    tool = CommsSetGoalTool

    result = tool.invoke(comms, {"text": "Verify the autonomous workflow"}, caller=ThreadCaller("worker"))

    goal = comms.registry.require("worker").goal
    assert goal.state.declared_name == "active"
    assert goal.text == "Verify the autonomous workflow"
    assert result["goal"]["id"] == goal.id


# --- test_historical_goal_generation.py ---

UNKNOWN_ORIGINAL_KEY = AcpInputKey(InputId.mint())


def test_carried_blocked_goal_requires_explicit_retry_preserving_unknown(tmp_path):
    comms = wire(tmp_path / 'wire')
    store = comms.goals.open_goal_store()
    goal_id = GoalId.mint()
    goal = Goal(published_seq=0, text='Historical objective; past execution is uncertain',
        id=goal_id,
                state=BlockedGoal('Inspect uncertain original work before explicit Retry'))
    thread = comms.registry.declare(NativeThread('legacy', frozenset({'test'}), Checkout(tmp_path), goal=goal, process_identity=ProcessIdentity.capture(os.getpid())))
    inputs = InputDispositions(comms.root)
    inputs.record(UNKNOWN_ORIGINAL_KEY, seq=None, owner=thread.name,
                  claim_scope=comms.registry.snapshot().claim_generation(thread.name),
                  target=thread.name, text='This uncertain original must not replay')
    original_inputs = inputs.path.read_bytes()
    original_registry = comms.registry.store.rows.mark()
    with pytest.raises(MissingGoalGenerationError):
        store.require_generation(goal.id)

    # The one-time tool calls this existing writer after backup and absence
    # checks. This is a new unreserved generation, not evidence of no past run.
    store.create_goal(goal.id)
    assert comms.registry.store.rows.mark() == original_registry
    reopened = GoalAttemptStore.at(comms.root / 'goal-private')
    assert reopened.require_generation(goal.id).lifecycle == ReadyGeneration()
    expect = GoalPrecondition(goal_id=OneGoal(goal.id), expected_checkpoint=goal.captured,
                              expected_owner=thread.process_identity)
    for actor in (ModelInvocable, RuntimeInvocable, OwnerInvocable):
        with pytest.raises(ValueError):
            comms.goals.update_goal(thread.name, ActiveGoalAction(expect=expect), actor=actor)
        assert comms.registry.require(thread.name).goal == goal
        assert store.require_generation(goal.id).number == 1

    with pytest.raises(ValueError):
        stale = replace(expect, expected_owner=replace(
            thread.process_identity, start_time=thread.process_identity.start_time + 1))
        comms.goals.update_goal(thread.name, RetryGoalAction(expect=stale), actor=OwnerInvocable)
    assert store.require_generation(goal.id).number == 1
    retried = comms.goals.update_goal(thread.name, RetryGoalAction(expect=expect), actor=OwnerInvocable)
    retried.require_active()
    assert retried.id == goal.id
    generation = store.require_generation(goal.id)
    assert generation.number == 2 and generation.attempt_id.present() == ()
    assert inputs.path.read_bytes() == original_inputs
    with closing(sqlite3.connect(store.path)) as conn:
        assert conn.execute('SELECT COUNT(*) FROM attempt_record').fetchone()[0] == 0


# --- test_review_p60_merge_history.py ---

def test_mechanical_merge_retains_finished_goal(assigned_problems: AssignedProblems) -> None:
    scene = assigned_problems
    current = scene.store.get("P1")
    merged = current.order.merged(scene.source.main_commit)
    closed = current.order.run.after_merge(current, merged)
    assert closed.assignment is None
    scene.store.record_merges((closed,))
    assert scene.store.get(current.id).assignment is None
    completed = scene.complete()
    assert isinstance(completed.state, CompletedGoal)
    assert tuple(todo.id for todo in scene.store.closed_for_goal(
        scene.owner.incarnation, scene.goal.id,
    )) == (current.id,)


