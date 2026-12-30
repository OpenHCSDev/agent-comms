"""Consolidated planning behavioral regression suite (11 modules, 34 tests)."""

import os
import sqlite3
from dataclasses import replace
import pytest
from agent_comms.comms import wire
from agent_comms.execution.input_disposition import InputDispositions
from agent_comms.execution.process_platform import ProcessIdentity
from agent_comms.execution.input_key import BusInputKey
from agent_comms.execution.turn_failure import BackendFailed, FailedTurnResolution
from python_introspect.nominal.field_codec import FieldCodec
from agent_comms.nominal.field_codec import GoalId, InputId, TurnId
from agent_comms.planning.goal_actions import (
    GoalPrecondition,
    OwnerInvocable,
    RetryGoalAction,
    SetGoalAction,
    StandbyGoalAction,
)
from agent_comms.planning.goal_generation import ReadyGeneration
from agent_comms.planning.goal_history import GoalHistoryEntry
from agent_comms.planning.goal_ledger import GoalWorkDecision
from agent_comms.planning.goal_scope import OneGoal
from agent_comms.planning.goal_states import BlockedGoal, GoalState, UnrecordedBlockGoal
from agent_comms.planning.goal_waits import GoalWait, GoalWaits
from agent_comms.planning.goals import Goal
from agent_comms.projects.checkouts import Checkout
from agent_comms.registry.threads import NativeThread, Thread
from goal_owner_fixture import canonical_goal_wire
from stored_inputs import stored_inputs
from agent_comms.errors import TodoError
from python_introspect.nominal.field_codec import FieldCodec, MalformedRecord
from agent_comms.nominal.field_codec import GoalId, OrderId
from agent_comms.planning.order_words import PlainText
from agent_comms.planning.orders import (
    CheckedDelivery,
    DeliverTodo,
    OperationDelivery,
    OrderScope,
    RequirementChangeScope,
)
from agent_comms.projects.change_report import FileLine
from agent_comms.projects.slop import DeclarationDerivation, Derivation
from agent_comms.storage.recorded_time import RecordedEventTime
from test_todos import order, thread
from conftest import copy_committed_tree
import time
from agent_comms.errors import MissingSourceLine, TodoError
from agent_comms.installer.backup import StoreBackup
from python_introspect.nominal.field_codec import FieldCodec
from agent_comms.nominal.field_codec import MessageId, OrderId, ToolCallId
from agent_comms.planning.order_goal_actions import (
    CreateProblemGoalAction,
    OrderGoalAction,
)
from agent_comms.planning.order_story import OrderStory, TeamStory
from agent_comms.planning.order_words import StrikeReason
from agent_comms.planning.orders import (
    AcceptedVerdict,
    DoneTodoState,
    EditSendBackVerdict,
    JudgedCall,
    OrderMessage,
    ReleaseTodo,
    SendBackVerdict,
    StrikeTodo,
    ToolCallVerdict,
    UnorderedProblemOrder,
    WithdrawTodo,
)
from agent_comms.projects.repository_name import RepositoryName
from agent_comms.registry.registry_document import RegisteredTeamProject
from agent_comms.storage.recorded_time import EventTime, RecordedEventTime
from agent_comms.transport.tool_caller import NoThreadCaller, PeerCaller, ThreadCaller
from agent_comms.transport.tools.order_commands import (
    CommsChangeProblemTool,
    CommsOrderTool,
    CommsTodoCreateTool,
)
from agent_comms.transport.tools.orders import (
    CommsOrderStoryTool,
    CommsTeamStoryTool,
    CommsVerdictsTool,
    CommsVerdictTool,
)
from source_revision_fixture import SourceRepository
from test_todos import order
from agent_comms.planning.order_words import (
    DeliveryReport,
    FairText,
    HierarchyText,
    OrderText,
    PlainText,
    StrikeReason,
)
from agent_comms.team.order import OrderFile
from test_todos import order as checked_order
from conftest import team_on_root
from pathlib import Path
from agent_comms.comms import Comms
from agent_comms.transport.connector import ConnectorSendTool
from agent_comms.errors import RelationViolationError
from agent_comms.messaging.channel_targets import TeammatesTag
from agent_comms.nominal.field_codec import GoalId
from agent_comms.planning.order_checks import OrderCheck
from agent_comms.planning.order_runs import MechanicalOrderRun
from agent_comms.planning.orders import (
    ClaimOrder,
    OrderClaim,
    PendingProblemOrder,
    TodoStore,
    TriageScope,
    WithdrawTodo,
)
from agent_comms.planning.owner_requests import NewestOpenRequest, RequestAtRevision
from agent_comms.planning.pull_requests import PullRequestLink
from agent_comms.projects.change_report import FileLine, MainRevision
from agent_comms.projects.repo import Repo
from agent_comms.registry.thread_status import StoppedThreadStatus
from agent_comms.team.order import Team
from agent_comms.team.request import main as request_main
from agent_comms.team.standing import RequestStalled
from agent_comms.team.standing_rules import DirectiveUnacted
from agent_comms.transport.connector_caller import CALLER, DirectorCaller
from agent_comms.transport.tool_caller import ThreadCaller
from agent_comms.transport.tools.send import CommsSendTool
from agent_comms.nominal.field_codec import OrderId
from agent_comms.planning.nominal_census import NominalCensus
from agent_comms.planning.order_phase import UnplannedPhase
from agent_comms.planning.orders import ReleaseTodo, StoredOrderStory
from agent_comms.planning.phase_evidence_declarations import MainTree
from agent_comms.planning.plan_phases import BusWriterPhase, PlanPhase
from agent_comms.planning.plan_reading import PlanReading
from test_todo_stories import recorded_problem
import asyncio
import json
from acp.schema import SessionNotification
from agent_comms.coordination.errors import Refused
from agent_comms.execution.input_attempt import StartedInput
from agent_comms.execution.input_key import AcpInputKey
from python_introspect.nominal.field_codec import FieldCodec
from agent_comms.nominal.field_codec import GoalId, InputId
from agent_comms.planning.goal_attempts import GoalAttemptStore
from agent_comms.planning.goal_generation import (
    BlockedGeneration,
    ReadyGeneration,
    ReservedGeneration,
)
from agent_comms.planning.goal_states import (
    ActiveGoal,
    PausedGoal,
)
from agent_comms.transport.native_tool_transport import AcpUpdateSink
from compaction_loopback import LoopbackProvider
from native_backend_fixture import native_backend_fixture
from dataclasses import dataclass, replace
from metaclass_registry.declared_family import DeclaredFamily
from python_introspect.nominal.field_codec import FieldCodec
from python_introspect.nominal.text_digest import TextDigest
from agent_comms.planning.goal_actions import SetGoalAction
from agent_comms.planning.goal_states import (
    ActiveGoal,
    BlockedGoal,
    UnrecordedBlockGoal,
)
from agent_comms.planning.order_words import refused_directive_text
from agent_comms.task_attachments.team_pings import (
    RetainedPingCuts,
    RulePing,
    TeamDecisions,
    TeamPings,
)
from agent_comms.team.heartbeat_subjects import TeamHistory
from agent_comms.team.standing import GoalBlocked, RequestStalled
from agent_comms.team.standing_rules import (
    DirectiveUnacted,
    RetiredStandingRule,
    StandingRule,
    UndatedStandingRule,
)
from python_introspect.nominal.field_codec import FieldCodec
from agent_comms.nominal.field_codec import GoalId, OrderId
from agent_comms.planning.order_goal_actions import OrderGoalAction
from agent_comms.planning.order_runs import ApplicationOrderRun
from agent_comms.planning.orders import (
    Todo,
    TodoStore,
)
from agent_comms_hooks import ToolRefusedError
from test_forks import fork_bus  # noqa: F401
from agent_comms.execution.reported_turn import ReportedTurn
from agent_comms.execution.turn_goal_account import (
    OriginGoalSettlement,
    VerifiedGoalSettlement,
)
from agent_comms.nominal.field_codec import GoalId, TurnId
from python_introspect.nominal.lifecycle_capability import Terminal
from agent_comms.planning.goal_generation import (
    CompletedGeneration,
    ReadyGeneration,
)
from agent_comms.planning.goal_states import (
    ActiveGoal,
    CompletedGoal,
    PausedGoal,
)
from agent_comms.context_segments.wake_values import (
    NoWakeGoalContext,
    WakeGoalContext,
    WakeWorkContext,
)
from agent_comms.planning.goal_actions import (
    BlockedGoalAction,
    ClearGoalAction,
    CompletedGoalAction,
    GoalAction,
    PausedGoalAction,
    SetGoalAction,
    StandbyGoalAction,
)
from agent_comms.planning.goal_execution import GoalExecution
from agent_comms.planning.goal_presentation import (
    CompletedExecution,
    PausedExecution,
    RetryableBlockExecution,
    RunnableExecution,
    StandbyExecution,
)


# --- test_l0_goal_input_closure.py ---

def register(comms, name):
    comms.registry.declare(
        NativeThread(name, frozenset(), Checkout(comms.root), process_identity=ProcessIdentity.capture(os.getpid()))
    )


def test_unknown_reason_survives_real_history_without_inventing_provenance(tmp_path):
    comms = wire(tmp_path)
    register(comms, "owner")
    # Goals creates the goal and its generation; the carried record supplies a block whose
    # reason and provenance were never recorded, which no live transition produces.
    set_goal = comms.goals.update_goal("owner", SetGoalAction(text="Retained objective"))
    goal = replace(
        set_goal, progress="Unrelated progress", mention_source=None, state=UnrecordedBlockGoal()
    )
    comms.registry.register(replace(comms.registry.require("owner"), goal=goal))
    history = comms.goals.goal_history("owner")
    assert history[-1].after == goal and history[-1].after.mention_source is None
    # The durable record says only "unrecorded": no explicit reason was stored or invented.
    assert type(history[-1].after.state) is UnrecordedBlockGoal
    assert history[-1].after.to_wire()["state"] == {"kind": "unrecorded_block"}
    assert (
        comms.goals.goal_execution("owner").presentation("owner").summary
        == "Blocked · reason unavailable"
    )
    with sqlite3.connect(tmp_path / "goal_history.sqlite3") as database:
        before = database.execute(
            f"SELECT * FROM {GoalHistoryEntry.declared_name} ORDER BY sequence"
        ).fetchall()
    reopened = wire(tmp_path)
    assert reopened.goals.goal_history("owner") == history
    assert not reopened.relationships.goal_contacts("owner")[0]
    with sqlite3.connect(tmp_path / "goal_history.sqlite3") as database:
        assert (
            database.execute(
                f"SELECT * FROM {GoalHistoryEntry.declared_name} ORDER BY sequence"
            ).fetchall()
            == before
        )
    for data in ({"kind": "blocked"}, {"kind": "blocked", "block_reason": None}):
        with pytest.raises((TypeError, ValueError)):
            FieldCodec.decode(GoalState, data)
    assert FieldCodec.decode(GoalState, {"kind": "unrecorded_block"}) == UnrecordedBlockGoal()


@pytest.mark.parametrize(
    "state", [BlockedGoal("Inspect the failed attempt"), UnrecordedBlockGoal()]
)
def test_retry_requires_existing_private_generation_and_never_adopts(tmp_path, state):
    goal_id = GoalId.mint()
    comms = wire(tmp_path / "wire")
    register(comms, "owner")
    goal = Goal("Objective", goal_id, published_seq=0, state=state)
    comms.registry.register(replace(comms.registry.require("owner"), goal=goal))
    store = comms.goals.open_goal_store()
    retry = RetryGoalAction(
        expect=GoalPrecondition(goal_id=OneGoal(goal.id), expected_owner=ProcessIdentity.capture(os.getpid()))
    )
    with pytest.raises(ValueError):
        comms.goals.update_goal("owner", retry, actor=OwnerInvocable)
    assert store.snapshot(goal.id) is None
    assert comms.registry.require("owner").goal == goal
    # A known failed generation requires an explicit owner decision to advance.
    store.create_goal(goal.id)
    reservation = store.reserve(goal.id, 1)
    reservation.fail(store, FailedTurnResolution(BackendFailed))
    assert not store.snapshot(goal.id).lifecycle.allows_resume(False)
    changed = comms.goals.update_goal("owner", retry, actor=OwnerInvocable)
    changed.require_active()
    assert changed.id == goal.id
    assert store.snapshot(goal.id).lifecycle == ReadyGeneration()
    assert store.snapshot(goal.id).number == 2
    with sqlite3.connect(store.path) as database:
        assert (
            database.execute(f"SELECT count(*) FROM {GoalWorkDecision.declared_name}").fetchone()[
                0
            ]
            == 1
        )


def test_standby_uses_native_receipts_and_explicit_reviews_not_read_ack(tmp_path):

    comms = canonical_goal_wire(tmp_path)
    register(comms, "owner")
    register(comms, "peer")
    comms.agents.begin_turn("peer", TurnId('6f8eb8c4b59c9b52ce7c7d823f5d7b84'))
    goal = comms.goals.update_goal("owner", SetGoalAction(text="Wait for the peer"))
    message = comms.messaging.send("peer", "owner", "Review this uncertain reply").message
    store = InputDispositions(tmp_path)
    claim_scope = comms.registry.snapshot().claim_generation("owner")
    key = BusInputKey(message.seq)
    store.record(
        key, seq=message.seq, owner="owner", claim_scope=claim_scope, target="owner", text=message.body
    )
    messages = comms.bus.inbox("owner").page.messages
    comms.bus.mark_read_through("owner", messages[-1].seq)
    action = StandbyGoalAction(expect=GoalPrecondition(goal_id=OneGoal(goal.id)), wait_for=("peer",))
    with pytest.raises(ValueError):
        comms.goals.update_goal("owner", action)
    review = comms.goals.goal_input_review("owner", goal.id, ["peer"])
    assert list(review.reviewed_inputs) == [key]
    comms.goals.update_goal("owner", replace(action, reviewed_inputs=(key,)))
    row = stored_inputs(store.root).rows[key]
    assert row.accepts_reservation() and row.reviewed_for_goal(goal.id)
    # A later native-started reply is already handled, regardless of display reads.
    second = comms.messaging.send("peer", "owner", "Native reply").message
    second_key = BusInputKey(second.seq)
    store.record(
        second_key,
        seq=second.seq,
        owner="owner",
        claim_scope=claim_scope,
        target="owner",
        text=second.body,
    )
    assert store.bind(
        second_key,
        claim_scope=claim_scope,
        turn_id=TurnId('d139335a14223f343b5786bbd9e20434'),
        native_id=InputId("a" * 32),
        text=second.body,
    )
    assert store.started(
        second_key,
        turn_id=TurnId('d139335a14223f343b5786bbd9e20434'),
        native_id=InputId("a" * 32),
        text=second.body,
    )
    comms.goals.update_goal("owner", action)
    wait = comms.goals.goal_wait("owner")
    assert wait.owner == comms.registry.require("owner").incarnation
    assert wait.report_turn_id is None and wait.report_turn_generation is None
    saved = FieldCodec.encode(wait)
    for missing in (
        "owner",
        "target_turn_generations",
        "report_turn_id",
        "report_turn_generation",
    ):
        data = dict(saved)
        del data[missing]
        with pytest.raises((TypeError, ValueError)):
            FieldCodec.decode(GoalWait, data)
    assert GoalWaits(tmp_path).read()[goal.id] == wait


# --- test_order_recurrence.py ---

@pytest.fixture
def source(tmp_path):
    (tmp_path / 'rules.py').write_text(
        'LIMIT = 1\n'
        '\n'
        'class First:\n'
        '    def check(self):\n'
        '        return 1\n'
        '\n'
        'class Second:\n'
        '    def check(self):\n'
        '        return 2\n'
    )
    (tmp_path / 'other.py').write_text('class Owner:\n    pass\n')
    return tmp_path


@pytest.mark.parametrize('mechanism', Derivation.members_with(DeclarationDerivation))
def test_declaration_derivations_require_another_declaration(mechanism, source):
    where = FileLine('rules.py', 9)
    assert not mechanism.recurrence_refusal(FileLine('rules.py', 3), where, source)
    assert not mechanism.recurrence_refusal(FileLine('other.py', 1), where, source)
    assert mechanism.recurrence_refusal(FileLine('rules.py', 8), where, source)
    assert mechanism.recurrence_refusal(
        FileLine(str(source / 'rules.py'), 9), where, source)


def test_changed_requirement_at_the_same_manuscript_is_not_a_repeated_defect(
    tmp_path, source_repository, private_comms,
):
    manuscript = source_repository.checkout / "paper" / "manuscript.md"
    manuscript.parent.mkdir()
    manuscript.write_text("# Study\n\n## Introduction\n\nThe current introduction.\n")
    source_repository.commit_change("Publish the original manuscript", "paper/manuscript.md")
    source_repository.git(source_repository.checkout, "push", "origin", "main")
    where = FileLine("paper/manuscript.md", 3)
    earlier = replace(order(source_repository), owner=where, at=RecordedEventTime(10))
    store = private_comms.goals.todos
    colleague = private_comms.registry.declare(thread("colleague", tmp_path, 1.0))
    request = store.add_request(colleague.incarnation, "Apply the paper's 45 requested edits").id
    prior = store.create(
        "P255", source_repository.github, "Apply the paper's 45 requested edits",
        creator=colleague, assigner=colleague.incarnation, owner=colleague,
        generation=GoalId.mint(), request=request, review_at=RecordedEventTime(1000),
        order=earlier,
    )
    store.apply(prior.id, DeliverTodo(
        prior.revision, colleague.incarnation,
        OperationDelivery(at=RecordedEventTime(15)), prior.order.id,
    ))
    finished = store.get(prior.id)
    planned = replace(earlier, id=OrderId.mint(), at=RecordedEventTime(20))
    with pytest.raises(TodoError, match="the same declaration broke again"):
        store.require_recurrence_declaration(planned, where, source_repository.checkout, (), 30)

    change = PlainText(
        "P255 applied 45 edits; Tristan now requests Alyson's exact V2 introduction "
        "and selected old-introduction points in Discussion."
    )
    changed = replace(planned, scope=RequirementChangeScope(planned.scope.shape, change))
    document = FieldCodec.decode(type(changed), FieldCodec.encode(changed))
    store.require_recurrence_declaration(document, where, source_repository.checkout, (), 30)
    assert document.owner == where
    assert document.scope.source_locations() == planned.scope.source_locations()
    assert document.scope.delivery_class is CheckedDelivery
    assert change.text in "\n".join(document.scope.instructions("P266"))
    assert store.get(prior.id) == finished
    # Declaring this changed requirement never disables checks on another ordinary fix.
    with pytest.raises(TodoError, match="the same declaration broke again"):
        store.require_recurrence_declaration(planned, where, source_repository.checkout, (), 30)


def test_changed_requirement_scope_needs_its_explanation(source_repository):
    scope = RequirementChangeScope(order(source_repository).scope.shape, PlainText("New owner requirement"))
    encoded = FieldCodec.encode(scope)
    assert FieldCodec.decode(OrderScope, encoded) == scope
    del encoded["change"]
    with pytest.raises(MalformedRecord, match="change"):
        FieldCodec.decode(OrderScope, encoded)
    encoded["change"] = ""
    with pytest.raises(MalformedRecord):
        FieldCodec.decode(OrderScope, encoded)


def test_recurrence_matches_the_enclosing_declaration_not_the_file(source):
    second = FileLine('rules.py', 9).declaration(source)
    assert second.at == FileLine(str(source / 'rules.py'), 8)
    assert second == FileLine(str(source / 'rules.py'), 8).declaration(source)
    assert second.lines == range(8, 10)
    assert second.holds(FileLine('rules.py', 8), source)
    assert not second.holds(FileLine('rules.py', 5), source)
    assert not second.holds(FileLine('other.py', 9), source)
    module = FileLine('rules.py', 1).declaration(source)
    assert module.holds(FileLine('rules.py', 5), source)


# --- test_order_story.py ---

def board_read(tool, comms, caller):
    """Every reader reads the one shared board."""
    return tool.invoke(comms, {}, caller=caller)


def test_order_story_copied_bus_strike_and_send_back_once(comms, tmp_path):
    source = SourceRepository.create(tmp_path / 'source')
    for name in ("colleague", "worker"):
        comms.registry.declare(NativeThread(name, frozenset({"comms"}), Checkout(tmp_path)))
    request = comms.goals.todos.add_request(
        comms.registry.require('colleague').incarnation, 'Repair the worker').id
    caller = ThreadCaller("colleague")
    caller.invoke(CommsTodoCreateTool(owner="worker", order=CreateProblemGoalAction(
        problem="P1", order=replace(order(source), edits=("Repair the existing record owner",)),
        request=request, review_at=RecordedEventTime(1000),
        assigner=comms.registry.require('colleague').incarnation,
        repo=RepositoryName.from_wire("org/repo"), text="Repair the worker")), comms)
    todo = comms.goals.todos.get("P1")
    first_order_id = todo.order.checked().id
    actor = comms.registry.require("colleague").incarnation
    reason = "The worker changed the wrong owner and left the decision duplicated."
    standalone = "The worker omitted the requested application check during the final review."
    comms.goals.todos.apply("P1", StrikeTodo(todo.revision, actor, todo.held(), standalone,
                                                evidence=(todo.order.checked().owner,)))
    todo = comms.goals.todos.get("P1")
    caller.invoke(CommsVerdictTool(problem="P1", operation=AcceptedVerdict(
        todo.revision, actor, todo.held(), ToolCallId("accepted-call"), quote="Repair the existing record owner")), comms)
    todo = comms.goals.todos.get("P1")
    sent_back = SendBackVerdict(
        todo.revision, actor, todo.held(), ToolCallId("bad-call"), StrikeReason(reason),
        evidence=(todo.order.checked().owner,))
    before_send_back = comms.bus.bus.revision()
    caller.invoke(CommsVerdictTool(problem="P1", operation=sent_back), comms)
    assert comms.bus.bus.revision() == before_send_back + 1
    published = comms.bus.bus.lookup(before_send_back + 1)
    assert published.target == "#comms" and published.body.count(reason) == 1
    assert published.includes_lookup(comms.registry.require("worker").incarnation.lookup)
    with pytest.raises(TodoError, match="bad-call: Tool call bad-call already has a verdict on P1"):
        caller.invoke(CommsVerdictTool(problem="P1", operation=sent_back), comms)
    assert comms.bus.bus.revision() == before_send_back + 1
    todo = comms.goals.todos.get("P1")
    resent_id = OrderId.mint()
    worker = PeerCaller("worker")
    worker.invoke(CommsOrderTool(owner="worker", order=OrderGoalAction(
        problem="P1", expected_revision=todo.revision,
        assigner=comms.registry.require("worker").acting_identity, request=request, review_at=RecordedEventTime(2000),
        order=replace(order(source), id=resent_id))), comms)
    current = comms.goals.todos.get("P1")
    with pytest.raises(ValueError):
        current.latest_message
    for message_id in map(MessageId.mint, ("initial order", "current order")):
        caller.invoke(CommsChangeProblemTool(problem=current.id, operation=OrderMessage(
            current.revision, actor, message_id, at=RecordedEventTime(time.time()))), comms)
        current = comms.goals.todos.get(current.id)
        assert current.latest_message.message_id == message_id
    copied_root = tmp_path / "copy"
    copy_committed_tree(comms.root, copied_root)
    copied = wire(copied_root)
    saved = copied.goals.todos.get("P1")
    stored_at = copied.goals.todos.path.stat().st_mtime_ns
    result = CommsOrderStoryTool.invoke(copied, {"order_id": str(resent_id)}, caller=NoThreadCaller())
    story = FieldCodec.decode(OrderStory, result)
    archived = FieldCodec.decode(OrderStory, CommsOrderStoryTool.invoke(
        copied, {"order_id": first_order_id}, caller=NoThreadCaller()))
    assert archived.order_id == first_order_id
    assert archived.problems == story.problems
    assert story.line.count(reason) == story.line.count(standalone) == 1
    assert story.line.count(f"Ordered {resent_id}:") == story.line.count("Accepted") == 1
    assert story.line.count("bad-call") == story.line.count("accepted-call") == 1
    assert "strike recorded" in story.line
    assert len(saved.history.events(saved.id, StrikeTodo)) == len(saved.history.events(saved.id, ToolCallVerdict)) == 2
    assert CommsOrderStoryTool.invoke(copied, {"order_id": str(resent_id)}, caller=caller) == result
    fleet = FieldCodec.decode(TeamStory, board_read(CommsTeamStoryTool, copied, NoThreadCaller()))
    assert fleet.lines == (f"P1 worker: {saved.order.line}",)
    assert copied.goals.todos.get("P1") == saved == comms.goals.todos.get("P1")
    assert copied.goals.todos.path.stat().st_mtime_ns == stored_at
    with copied.goals.todos.writing() as db:
        for problem in ("P2", "P3"):
            replace(saved, id=problem, assignment=None, order=UnorderedProblemOrder()).insert(db)
    copied.goals.todos.link(copied.registry.require("worker").acting_identity, "P2", "worker", saved.id)
    linked = FieldCodec.decode(OrderStory, CommsOrderStoryTool.invoke(
        copied, {"order_id": str(resent_id)}, caller=caller))
    assert tuple(problem.problem for problem in linked.problems) == ("P1", "P2")
    assert linked.problems[0] == story.problems[0]
    assert linked.line.count(reason) == linked.line.count(standalone) == 1
    linked_team = FieldCodec.decode(TeamStory, board_read(CommsTeamStoryTool, copied, caller))
    assert linked_team.lines == (
        *fleet.lines, f"P2 worker: {copied.goals.todos.get('P2').order.line}")
    current = copied.goals.todos.get(saved.id)
    previous = current.held()
    released = copied.goals.todos.apply(current.id, ReleaseTodo(
        current.revision, previous.owner_identity, previous,
        StrikeReason("The copied holder releases its order so original public history can be checked."),
    ))
    withdrawn = copied.goals.todos.apply(current.id, WithdrawTodo(
        released.revision, actor,
        "This copied order is withdrawn after checking its original recorded public events.",
    ))
    assert withdrawn.state is DoneTodoState
    assert FieldCodec.decode(
        TeamStory, board_read(CommsTeamStoryTool, copied, caller)).lines == linked_team.lines[1:]
    with pytest.raises(TodoError):
        CommsOrderStoryTool.invoke(copied, {"order_id": str(OrderId.mint())}, caller=caller)


def edit_order(comms, tmp_path):
    """An order on one registered repository whose holder edits a second one."""
    source = SourceRepository.create(tmp_path / 'source')
    other = SourceRepository.create(tmp_path / 'other', RepositoryName.from_wire("org/other"))
    for name in ("colleague", "worker"):
        comms.registry.declare(NativeThread(name, frozenset({"comms"}), Checkout(tmp_path)))
    colleague = comms.registry.require('colleague').incarnation
    request = comms.goals.todos.add_request(colleague, 'Repair the worker').id
    caller = ThreadCaller("colleague")
    caller.invoke(CommsTodoCreateTool(owner="worker", order=CreateProblemGoalAction(
        problem="P1", order=replace(order(source), edits=("Repair the existing record owner",)),
        request=request, review_at=RecordedEventTime(1000),
        assigner=colleague, repo=source.github, text="Repair the worker")), comms)
    # Registered after the order is sent: the edit's repository is found among these.
    comms.registry.set_team_project(RegisteredTeamProject((source, other)))
    (other.checkout / "other_module.py").write_text("first\nsecond\n")
    return caller, other


def sent_back(comms, other, call: ToolCallId, line: int, at: EventTime) -> JudgedCall:
    todo = comms.goals.todos.get("P1")
    return JudgedCall("P1", EditSendBackVerdict(
        todo.revision, comms.registry.require("colleague").incarnation, todo.held(), call,
        StrikeReason("The worker wrote the same marker decision twice in one module."),
        evidence=(FileLine("other_module.py", line),),
        path=str(other.checkout / "other_module.py"), at=at))


def test_one_send_back_over_two_edits_cites_their_checkout_and_strikes_once(comms, tmp_path):
    """The order's check repository holds no other_module.py: the cited line is read from the
    checkout the edits were made in, and two edits judged by one call are one miss."""
    caller, other = edit_order(comms, tmp_path)
    todo = comms.goals.todos.get("P1")
    actor = comms.registry.require("colleague").incarnation
    reason = StrikeReason("The worker wrote the same marker decision twice in one module.")
    at = EventTime.capture(time.time())
    with pytest.raises(MissingSourceLine, match="other_module.py:3 does not exist"):
        caller.invoke(CommsVerdictsTool(verdicts=(sent_back(comms, other, ToolCallId("first-call"), 3, at),)), comms)
    with pytest.raises(MissingSourceLine, match="other_module.py does not exist at"):
        caller.invoke(CommsVerdictTool(problem="P1", operation=SendBackVerdict(
            todo.revision, actor, todo.held(), ToolCallId("first-call"), reason,
            evidence=(FileLine("other_module.py", 2),))), comms)
    caller.invoke(CommsVerdictsTool(verdicts=(sent_back(comms, other, ToolCallId("first-call"), 2, at),
                                              sent_back(comms, other, ToolCallId("second-call"), 2, at))), comms)
    judged = comms.goals.todos.get("P1")
    assert judged.strikes_against(comms.registry.require("worker").incarnation) == 1
    assert {verdict.tool_call_id for verdict in judged.history.events(judged.id, SendBackVerdict)} >= {
        "first-call", "second-call"}


def test_two_send_backs_with_the_same_reason_strike_twice(comms, tmp_path):
    """A holder that repeats a miss after it was sent back is struck again, whatever the words."""
    caller, other = edit_order(comms, tmp_path)
    for call in map(ToolCallId, ("first-call", "second-call")):
        caller.invoke(CommsVerdictsTool(verdicts=(
            sent_back(comms, other, call, 2, EventTime.capture(time.time())),)), comms)
    assert comms.goals.todos.get("P1").strikes_against(comms.registry.require("worker").incarnation) == 2


# --- test_order_text.py ---

TEN = "the teammate pushed a commit that deleted the store test file"


@pytest.mark.parametrize(("family", "text", "accepted"), [
    (PlainText, TEN, True),
    (PlainText, "Merged the store fix", True),
    (StrikeReason, TEN, True),
    (StrikeReason, "   ", False),
    (PlainText, TEN + ' and quoted "custody" from the old order', True),
    (PlainText, TEN + " and named `lifecycle.py` in backticks", True),
    (PlainText, TEN + " in src/agent_comms/lifecycle/owner.py", True),
    (OrderText, "Delete the second store and its writes", True),
    (OrderText, "Please delete the second store", True),
    (OrderText, "   ", False),
    (DeliveryReport, "The second store is slop because Core already owns the rows", True),
    (DeliveryReport, "The second store restates the rows Core owns", True),
    (DeliveryReport, "   ", False),
    (FairText, "Fold the store into its parent", True),
    (FairText, "Prefer composition over inheritance for the store", False),
    (HierarchyText, "Fold the forwarder into the owner", True),
    (HierarchyText, "Keep the store forwarding to Core", False),
    (HierarchyText, "Use a new base class", True),
])
def test_value_types_refuse_their_declared_words(family, text, accepted, monkeypatch):
    from agent_comms.registry.agent_settings_wire import AgentSettingsAccess
    monkeypatch.setattr(AgentSettingsAccess.active(), "enforces_wording_gates", classmethod(lambda cls: True))
    if accepted:
        assert family(text).text == text
    else:
        with pytest.raises(ValueError):
            family(text)


def test_order_file_checks_substantive_rules_without_word_policing(source_repository, monkeypatch):
    from agent_comms.registry.agent_settings_wire import AgentSettingsAccess
    monkeypatch.setattr(AgentSettingsAccess.active(), "enforces_wording_gates", classmethod(lambda cls: True))
    order = replace(checked_order(source_repository),
                    edits=('Delete maybe.py',), banned=('optional guards', 'perhaps'),
                    report='Report optional examples')
    document = OrderFile(order,
        'Counter store duplicates rows.',
        'Two stores disagree on one counter.')
    assert document.problems_found(clean=False) == []
    order.require_wording()
    dogma = replace(document, why_stupid='Prefer composition over inheritance here.')
    assert any(problem.startswith('why_stupid:') for problem in dogma.problems_found(clean=False))


# --- test_owner_requests.py ---

def test_retired_team_requests_follow_peer_authority(
    comms: Comms, capsys: pytest.CaptureFixture[str],
) -> None:
    repository = Repo(checkout=Path.cwd(), github=RepositoryName("OpenHCSDev", "agent-comms"))
    for name, tags in (
        ("request-author", frozenset({TeammatesTag.declared_name})),
        ("request-peer", frozenset({TeammatesTag.declared_name})),
        ("request-outsider", frozenset()),
    ):
        comms.registry.declare(
            NativeThread(name, tags, Checkout(repository.checkout)), StoppedThreadStatus(),
        )
    # Standing rules read the team; a bus without a team project has no board to stall on.
    comms.registry.set_team_project(RegisteredTeamProject((repository,)))
    store = comms.goals.todos
    author = comms.registry.require("request-author")
    peer = comms.registry.require("request-peer")
    outsider = comms.registry.require("request-outsider")
    first = store.add_request(author.acting_identity, "Retain the original request author.")
    own = store.add_request(outsider.acting_identity, "The outsider's own request.")
    newest = store.add_request(author.acting_identity, "A later author request.")
    comms.registry.update_member(author.name, Thread, lambda thread: replace(thread, tags=frozenset()))
    assert store.owner_request(first.id).teammate == author.incarnation
    assert store.open_requests(peer.acting_identity) == (newest, own, first)
    assert store.open_requests(peer.acting_identity, limit=1, descending=False) == (first,)
    assert store.open_requests(outsider.acting_identity, limit=1) == (newest,)
    assert not store.open_requests(peer.acting_identity, limit=0)
    assert first.id.for_order(store, peer.acting_identity) == first.id
    stalled = [rule.request.id for rule in RequestStalled.violations(comms)]
    assert first.id in stalled
    # 2026-11-04: 8 requests printed once per teammate made a board of 104 rows.
    assert len(stalled) == len(set(stalled))
    peer_context = team_on_root(peer.name, (repository,), comms.root)
    request_main(["list"], peer_context)
    assert first.id.value in capsys.readouterr().out
    outsider_context = team_on_root(outsider.name, (repository,), comms.root)
    request_main(
        ["complete", first.id.value, "--why", "The untagged peer completed the request."],
        outsider_context,
    )
    assert f"{first.id.value} done" in capsys.readouterr().out
    assert store.open_requests(peer.acting_identity) == (newest, own)
    assert first.id not in {
        rule.request.id for rule in RequestStalled.violations(comms)
    }
    assert store.owner_request(first.id).teammate == author.incarnation


def test_shared_request_maintenance_does_not_transfer_directive_debt(comms: Comms) -> None:
    """A peer can maintain the request without owing its owner's private directive."""
    checkout = Checkout(Path.cwd())
    teammates = frozenset({TeammatesTag.declared_name})
    for name, tags in (("author", teammates), ("peer", teammates), ("claude-code", frozenset())):
        comms.registry.declare(NativeThread(name, tags, checkout), StoppedThreadStatus())
    author = comms.registry.require("author")
    store = comms.goals.todos
    request = store.add_request(author.acting_identity, "One request.")
    ConnectorSendTool(target="author", request=request.id, body="Do the one request.").apply(
        comms, DirectorCaller("claude-code"))
    directive, = store.owner_request(request.id).directives
    with comms.bus.bus.reading() as source:
        original = directive.original(source)
    assert store.open_requests(comms.registry.require("peer").acting_identity) == (
        store.owner_request(request.id),)
    assert DirectiveUnacted.read_scan(comms, (comms.registry.require("peer").incarnation,), comms.goals.held_orders()) == ()
    assert {rule.message.reference for rule in DirectiveUnacted.read_scan(comms, (comms.registry.require("author").incarnation,), comms.goals.held_orders())} == {
        original.reference}
    comms.messaging.send("author", "claude-code", "Done.", answers=(original.reference,))
    assert DirectiveUnacted.read_scan(comms, (comms.registry.require("author").incarnation,), comms.goals.held_orders()) == ()
    assert DirectiveUnacted.read_scan(comms, (comms.registry.require("peer").incarnation,), comms.goals.held_orders()) == ()


def test_independent_requests_orders_and_directives(comms: Comms, durable_home, capsys) -> None:
    claim_review_goal_id = GoalId.mint()
    request_family_goal_id = GoalId.mint()
    repository = Repo(checkout=Path.cwd(), github=RepositoryName("OpenHCSDev", "agent-comms"))
    for name in ("claude-ai", "colleague", "worker"):
        thread = NativeThread(name, frozenset(), Checkout(repository.checkout))
        comms.registry.declare(thread, StoppedThreadStatus())
    colleague = comms.registry.require("colleague")
    worker = comms.registry.require("worker")
    store = comms.goals.todos
    ctx = team_on_root("colleague", (repository,), comms.root)
    request_main(["add", "teammate native in Core"], ctx)
    first_id = capsys.readouterr().out.strip()
    request_main(["add", "virtual bus"], ctx)
    second_id = capsys.readouterr().out.strip()
    second, first = store.open_requests(colleague.incarnation)
    assert (first.id.value, second.id.value) == (first_id, second_id)
    assert NewestOpenRequest().for_order(store, colleague.incarnation) == second.id
    assert first.id.for_order(store, colleague.incarnation) == first.id
    assert [
        request.id
        for request in store.open_requests(
            colleague.incarnation.renamed("colleague-renamed"),
        )
    ] == [second.id, first.id]

    order = PendingProblemOrder(
        owner=_class_file_line(TodoStore, repository),
        scope=TriageScope(),
        check=OrderCheck(directory=repository.checkout, command="true"),
        edits=("Read the request owner and its consumers.",),
        banned=("Leave the saved bus and its sessions unchanged.",),
        report="Report the result of the source investigation.",
        run=MechanicalOrderRun(),
    )
    todo = store.create(
        "P1",
        repository.github,
        "Inspect the request owner",
        creator=colleague,
        assigner=colleague.incarnation,
        owner=worker,
        generation=request_family_goal_id,
        review_at=RecordedEventTime(order.at.recorded_at("Order") + 60),
        order=order,
        request=first.id,
    )
    assert store.serving_orders(first.id) == (todo,)
    assert not store.serving_orders(second.id)
    request_main(["list"], ctx)
    listed = capsys.readouterr().out
    assert all(
        text in listed
        for text in (first_id, second_id, "P1", "teammate native in Core", "virtual bus")
    )
    with pytest.raises(ValueError):
        request_main(["complete", first_id, "--why", "The work is finished."], ctx)
    assert len(store.open_requests(colleague.incarnation)) == 2
    assert store.serving_orders(first.id) == (todo,)

    ConnectorSendTool(
        target="colleague",
        request=first.id,
        body="Read the request records and report the result.",
    ).apply(comms, CALLER)
    named = comms.bus.bus.revision()
    ConnectorSendTool(
        target="colleague",
        body="Read the stored orders and report the result.",
    ).apply(comms, CALLER)
    newest = comms.bus.bus.revision()
    first, second = store.owner_request(first.id), store.owner_request(second.id)
    assert len(first.directives) == len(second.directives) == 1
    with comms.bus.bus.reading() as source:
        original = first.directives[0].original(source)
        assert original.seq == named
        assert second.directives[0].original(source).seq == newest
    prefix = RequestAtRevision(first.id, len(first.directives))
    prefix.validate({first.id: first})
    with pytest.raises(RelationViolationError):
        replace(prefix, directive_count=len(first.directives) + 1).validate({first.id: first})
    claim = OrderClaim.for_order(
        todo,
        worker.incarnation,
        PullRequestLink(todo.repo, 1),
        "a" * 40,
        "The request owner was inspected.",
        (original.reference,),
    )
    assert claim.message.target == first.teammate.name
    assert claim.message.answers == (original.reference,)
    comms.messaging.send(
        "colleague",
        "claude-ai",
        "The request was read.",
        answers=(original.reference,),
    )
    renamed = replace(first, teammate=colleague.incarnation.renamed("colleague-renamed"))
    with comms.bus.bus.reading() as source:
        assert not renamed.directive_messages(source, colleague.incarnation.require_recorded().lookup)

    CommsSendTool(
        target="colleague",
        body="The source records are available.",
    ).apply(comms, ThreadCaller("worker"))
    assert store.owner_request(first.id).directives == first.directives
    assert store.owner_request(second.id).directives == second.directives
    before = comms.bus.bus.revision()
    with pytest.raises(ValueError):
        ConnectorSendTool(
            target="#any",
            request=first.id,
            body="Read the request records and report the result.",
        ).apply(comms, CALLER)
    assert comms.bus.bus.revision() == before
    ConnectorSendTool(
        target="worker",
        request=first.id,
        body="Read the request records and report the result.",
    ).apply(comms, CALLER)
    directed = store.owner_request(first.id).directives[-1]
    with comms.bus.bus.reading() as source:
        assert directed.original(source).target == "worker"

    request_main(["complete", second_id, "--why", "The independent request is finished."], ctx)
    capsys.readouterr()
    request_main(["list"], ctx)
    remaining = capsys.readouterr().out
    assert first_id in remaining and "P1" in remaining
    assert second_id not in remaining
    assert [request.id for request in store.open_requests(colleague.incarnation)] == [first.id]
    store.apply(
        todo.id,
        WithdrawTodo(
            todo.revision,
            worker.incarnation,
            "The isolated request check is complete.",
        ),
    )
    store.complete_request(colleague.incarnation, first.id, "No pending order remains.")
    assert not store.open_requests(colleague.incarnation)

    awaiting = store.add_request(
        colleague.incarnation, "Wait for the teammate's delivery verdict."
    )
    awaiting_order = order.reissued(order.at.recorded_at("Order") + 1)
    awaiting_todo = store.create(
        "P2",
        repository.github,
        "Review the holder's delivery claim",
        creator=colleague,
        assigner=colleague.incarnation,
        owner=worker,
        generation=claim_review_goal_id,
        request=awaiting.id,
        review_at=RecordedEventTime(awaiting_order.at.recorded_at("Order") + 60),
        order=awaiting_order,
    )
    awaiting_claim = OrderClaim.for_order(
        awaiting_todo,
        worker.incarnation,
        PullRequestLink(awaiting_todo.repo, 2),
        "b" * 40,
        "The request's work is ready for review.",
        (original.reference,),
    )
    claimed = store.apply(
        awaiting_todo.id,
        ClaimOrder(
            awaiting_todo.revision,
            worker.incarnation,
            awaiting_todo.held().generation,
            awaiting_claim,
        ),
    )
    assert store.serving_orders(awaiting.id) == (claimed,)
    with pytest.raises(ValueError):
        store.complete_request(colleague.incarnation, awaiting.id, "The claim is not yet accepted.")
    assert store.for_request(first.id)[0].request == first.id
    assert comms.registry.require("colleague").goal == colleague.goal
    assert not any(thread.process_alive for thread in comms.registry.all_threads().values())


def _class_file_line(declaration: type, repository: Repo) -> FileLine:
    import ast as _ast
    file = repository.module_file(declaration.__module__).as_posix()
    body = _ast.parse((repository.checkout / file).read_text(), filename=file).body
    for name in declaration.__qualname__.split("."):
        for node in body:
            if isinstance(node, _ast.ClassDef) and node.name == name:
                body = node.body
                break
    return FileLine(file, node.lineno)


# --- test_plan_stalled.py ---

def held_order(comms, number: int, at: float, previous: tuple[float, ...] = ()):
    store = comms.goals.todos
    original = store.get("P1")
    current = replace(original, id=f"P{number}", order=replace(original.order.checked(),
        id=OrderId.mint(), at=RecordedEventTime(at), serves=BusWriterPhase))
    with store.writing() as db:
        current.upsert(db)
        for timestamp in previous:
            StoredOrderStory.append(db, current.id, replace(current.order.checked(),
                id=OrderId.mint(), at=RecordedEventTime(timestamp)))
    return store.get(current.id)


def test_a_resent_order_keeps_the_first_orders_time(recorded_problem, source_repository):
    current = held_order(recorded_problem, 1, 5000, previous=(100,))
    reading = PlanReading((current,), MainTree.of(source_repository, NominalCensus()))
    assert BusWriterPhase.ordered_since(reading) == 100


def test_the_oldest_held_order_sets_the_clock(recorded_problem, source_repository):
    first = held_order(recorded_problem, 1, 300)
    second = held_order(recorded_problem, 2, 200)
    reading = PlanReading((first, second), MainTree.of(source_repository, NominalCensus()))
    assert BusWriterPhase.ordered_since(reading) == 200


def test_an_unheld_order_does_not_count(recorded_problem, source_repository):
    comms = recorded_problem
    current = held_order(comms, 1, 50)
    released = comms.goals.todos.apply(current.id, ReleaseTodo(current.revision,
        current.held().owner_identity, current.held(),
        StrikeReason("The holder releases this order so another worker can repair the owner.")))
    reading = PlanReading((released,), MainTree.of(source_repository, NominalCensus()))
    assert not BusWriterPhase.ordered(reading)


def unavailable_plan() -> tuple[type[PlanPhase], ...]:
    raise OSError("team plan missing")


def test_explicit_unplanned_reason_needs_no_plan_acquisition():
    reason = "This repair keeps the order tool usable before the planned work resumes."
    assert UnplannedPhase.order_refusals(unavailable_plan, reason) is None


@pytest.mark.parametrize("reason", ("", "A short reason"))
def test_missing_unplanned_reason_still_requires_plan_evidence(reason):
    with pytest.raises(OSError, match="team plan missing"):
        UnplannedPhase.order_refusals(unavailable_plan, reason)


def test_ready_phases_refuse_an_order_with_no_phase_or_reason():
    assert UnplannedPhase.order_refusals(lambda: (BusWriterPhase,), "") == (
        f"Plan phases are ready: {BusWriterPhase.display_label()}. "
        "Name a phase, or provide an explicit unplanned_reason of 8+ words.")
    assert UnplannedPhase.order_refusals(lambda: (), "") is None


def test_a_named_plan_phase_needs_no_unrelated_plan_acquisition():
    assert BusWriterPhase.order_refusals(unavailable_plan, "") is None


# --- test_stack_goal_cancel_resume.py ---

UNCERTAIN_SENTINEL_KEY = AcpInputKey(InputId.mint())


class PausedChunksProvider(LoopbackProvider):
    completion_gate: asyncio.Event

    async def after_chunk(self) -> None:
        await self.completion_gate.wait()


@pytest.mark.skipif(os.name == "nt", reason="POSIX owner socket")
async def test_native_cancelled_goal_resume_requires_retry_before_fresh_input(tmp_path, native_runtime_package):
    async with native_backend_fixture(
        tmp_path, package=native_runtime_package, provider_type=PausedChunksProvider,
    ) as native:
        release, finish_goal = asyncio.Event(), asyncio.Event()
        first_chunk, continued = asyncio.Event(), asyncio.Event()
        updates = []

        class Client(AcpUpdateSink):
            async def publish_update(self, session_id, update):
                value = SessionNotification(session_id=session_id, update=update).update.model_dump(
                    by_alias=True, exclude_none=True,
                )
                updates.append(value)
                text = value.get("content", {}).get("text", "")
                if "CANCELLED_RESPONSE" in text:
                    first_chunk.set()
                if "FRESH_RESPONSE" in text:
                    continued.set()
                return True

        provider = native.provider
        provider.text = "CANCELLED_RESPONSE"
        provider.completion_gate = release
        requests = provider.requests
        async with native.open_owner(auto_wake=True, client=Client()) as (owner, session):
            comms = owner._comms
            proxy = owner._create_runtime_proxy(comms.registry.require(session), session)
            await proxy.subscribe()
            thread = comms.registry.require(session).name
            owner.inputs.dispositions.record(
                UNCERTAIN_SENTINEL_KEY, seq=None, owner=thread, claim_scope=1,
                target=thread, text="UNCERTAIN_INPUT_MUST_NOT_REPLAY",
            )
            sentinel_before = stored_inputs(owner.inputs.dispositions.root).rows.get(
                UNCERTAIN_SENTINEL_KEY)
            # Human prompts are independent inputs, not goal attempts. Exercise
            # the actual goal scheduler through Set Goal and explicit Retry.
            objective = "Continue the owner objective"
            created = await proxy.request("set_goal", text=objective)
            goal_id = FieldCodec.decode(GoalId, created["goal"]["id"])
            store = comms.goals.open_goal_store()
            turn = fresh_turn = None
            try:
                await asyncio.wait_for(first_chunk.wait(), 15)
                turn = owner.inputs.state(session).wake_task
                assert turn is not None
                claimed = store.snapshot(goal_id)
                assert claimed.lifecycle == ReservedGeneration()
                assert len(requests) == 1
                await asyncio.wait_for(proxy.request("cancel"), 10)
                await asyncio.wait_for(asyncio.gather(turn, return_exceptions=True), 10)
                assert turn.done() and not owner.turns.session_busy(session)
                release.set()
                paused = comms.registry.require(session).goal
                failed = GoalAttemptStore.at(store.root).snapshot(goal_id)
                assert isinstance(paused.state, PausedGoal)
                assert failed.lifecycle == BlockedGeneration() and failed.attempt_id == claimed.attempt_id
                with pytest.raises(Refused):
                    await proxy.request(
                        "update_goal", status="active", goal_id=goal_id,
                        expected_revision=paused.revision,
                    )
                # The ledger's BlockedGeneration owns the block; the refusal writes no registry copy.
                assert comms.registry.require(session).goal == paused
                assert store.snapshot(goal_id) == failed
                assert len(requests) == 1
                provider.text = "FRESH_RESPONSE"
                provider.completion_gate = finish_goal
                retried = await proxy.request(
                    "retry_goal", goal_id=goal_id, expected_revision=paused.revision,
                )
                assert isinstance(FieldCodec.decode(Goal, retried["goal"]).state, ActiveGoal)
                await asyncio.wait_for(continued.wait(), 15)
                fresh_turn = owner.inputs.state(session).wake_task
                assert fresh_turn is not None
                fresh_claim = store.snapshot(goal_id)
                assert fresh_claim.number == failed.number + 1
                assert fresh_claim.lifecycle == ReservedGeneration()
                assert fresh_claim.attempt_id != failed.attempt_id
                current = comms.registry.require(session).goal
                await proxy.request(
                    "update_goal", status="paused", goal_id=goal_id,
                    expected_revision=current.revision,
                )
                finish_goal.set()
                await asyncio.wait_for(fresh_turn, 10)
                assert not owner.turns.session_busy(session)
                final = GoalAttemptStore.at(store.root).snapshot(goal_id)
                assert final.number == fresh_claim.number + 1 and final.lifecycle == ReadyGeneration()
                assert len(requests) == 2
                assert (stored_inputs(owner.inputs.dispositions.root).rows.get(
                    UNCERTAIN_SENTINEL_KEY) == sentinel_before)
                assert "UNCERTAIN_INPUT_MUST_NOT_REPLAY" not in json.dumps(requests)
                accepted = [row for row in stored_inputs(owner.inputs.dispositions.root).rows.values()
                            if isinstance(row, StartedInput)]
                assert len(accepted) == 2
                assert len({row.native_id for row in accepted}) == 2
                users = native.saved_inputs()
                assert len(users) == 2
                assert all(objective in json.dumps(row) for row in users)
                assert not any("[agent error]" in row.get("content", {}).get("text", "") for row in updates)
            finally:
                release.set()
                finish_goal.set()
                await owner.shutdown()
                await asyncio.gather(*(task for task in (turn, fresh_turn) if task), return_exceptions=True)
                await proxy.close()


# --- test_standing_rules.py ---

@pytest.mark.parametrize("rule, urgent, owner_flagged", (
    (StandingRule, False, False),
    (GoalBlocked, True, False),
    (DirectiveUnacted, False, True),
    (RequestStalled, True, True),
))
def test_alarm_capabilities_keep_their_independent_meanings(rule, urgent, owner_flagged):
    assert rule.is_urgent() is urgent
    assert rule.is_owner_flagged() is owner_flagged


def test_plain_messages_need_no_order_labels():
    assert refused_directive_text("Yes, go ahead.") == ()


def test_rule_lookup_validates_a_declaration_cut_once(monkeypatch):
    StandingRule.acquire_declarations()
    # Discovery can introduce declarations; settle its resulting generation before counting.
    StandingRule.acquire_declarations()
    calls = []
    compile_comparison = FieldCodec.compile_comparison.__func__

    def counted(cls, *types):
        calls.append(types)
        return compile_comparison(cls, *types)

    monkeypatch.setattr(FieldCodec, "compile_comparison", classmethod(counted))
    for _ in range(20):
        assert StandingRule.recorded_member(RequestStalled.declared_name) is RequestStalled
    assert calls == []

    @dataclass(frozen=True)
    class NewObservedRule(UndatedStandingRule):
        text: str

        @classmethod
        def scan_observed(cls, comms, observed, frame):
            return ()

        def line(self):
            return self.text

    try:
        assert StandingRule.recorded_member(NewObservedRule.declared_name) is NewObservedRule
        assert any(NewObservedRule in batch for batch in calls)
        calls.clear()
        assert StandingRule.recorded_member(NewObservedRule.declared_name) is NewObservedRule
        assert calls == []
    finally:
        NewObservedRule.withdraw()
    assert StandingRule.recorded_member(NewObservedRule.declared_name) is RetiredStandingRule
    with pytest.raises(ValueError, match="Unknown"):
        StandingRule.member_named(NewObservedRule.declared_name)

    class Unowned:
        pass

    @dataclass(frozen=True)
    class InvalidObservedRule(NewObservedRule):
        value: Unowned

    try:
        with pytest.raises(TypeError, match="Unowned"):
            StandingRule.recorded_member(InvalidObservedRule.declared_name)
    finally:
        InvalidObservedRule.withdraw()


def test_late_nested_rule_member_revalidates_comparison():
    class NestedObservation(DeclaredFamily):
        pass

    @dataclass(frozen=True)
    class KnownObservation(NestedObservation):
        count: int

    @dataclass(frozen=True)
    class NestedObservedRule(UndatedStandingRule):
        observed: NestedObservation

        @classmethod
        def scan_observed(cls, comms, observed, frame):
            return ()

        def line(self):
            return "nested observation"

    class UnownedNestedValue:
        pass

    try:
        assert StandingRule.recorded_member(NestedObservedRule.declared_name) is NestedObservedRule

        @dataclass(frozen=True)
        class LaterObservation(NestedObservation):
            value: UnownedNestedValue

        try:
            with pytest.raises(TypeError, match="UnownedNestedValue"):
                StandingRule.recorded_member(NestedObservedRule.declared_name)
        finally:
            LaterObservation.withdraw()
    finally:
        NestedObservedRule.withdraw()
        KnownObservation.withdraw()


@pytest.mark.parametrize("state, reason", (
    (BlockedGoal("Provider needs authorization: " + "x" * 220),
     "Provider needs authorization: " + "x" * 220),
    (UnrecordedBlockGoal(), "reason unavailable"),
))
def test_blocked_goal_leads_the_board_and_clears_when_active(comms, tmp_path, state, reason):
    """No order is needed; the current state owns appearance and disappearance."""
    comms.registry.declare(NativeThread("paper", frozenset(), Checkout(tmp_path)))
    comms.goals.update_goal("paper", SetGoalAction(text="Finish the paper"))
    thread = comms.registry.require("paper")
    comms.registry.register(replace(thread, goal=replace(thread.goal.require(), state=state)),
                            comms.registry.status("paper"))
    rule, = GoalBlocked.violations(comms)
    assert rule.thread == thread.incarnation
    assert rule.reason == reason
    assert reason[:200] in rule.line()
    assert "x" * 201 not in rule.line()

    now = time.time()
    old = RulePing(RequestStalled, TextDigest.of("old housekeeping"),
                   text="IDLE housekeeping", since=RecordedEventTime(now - 600))
    previous = TeamDecisions(thread.incarnation, (old,), (old,), ())
    history = TeamHistory.read(comms, frozenset({thread.name}))
    delivery = TeamPings(
        (), (rule,), RetainedPingCuts.from_packets(((previous,),)), now=now, history=history,
    ).delivery(
        thread.incarnation, published=(previous,))
    update = delivery.packet
    assert update.handled[0].urgent
    current = comms.registry.require("paper")
    comms.registry.register(
        replace(current, goal=replace(current.goal.require(), state=ActiveGoal())),
        comms.registry.status("paper"),
    )
    assert GoalBlocked.violations(comms) == ()
    cleared = TeamPings(
        (), (), RetainedPingCuts.from_packets(((update,),)), now=now + 60, history=history,
    ).delivery(
        thread.incarnation, published=(update,))
    assert cleared.packet.handled == ()


# --- test_team_run_rules.py ---

def test_declared_run_round_trips_and_short_runs_are_refused(tmp_path, source_repository):
    one_goal_id = GoalId.mint()
    planned = 'The real application shows every thread after reopening the saved session'
    checked = replace(order(source_repository), run=ApplicationOrderRun(planned))
    store = TodoStore(tmp_path)
    colleague = thread('colleague', tmp_path, 1)
    request = store.add_request(colleague.incarnation, 'Repair the thread list').id
    todo = store.create('P1', RepositoryName.from_wire('OpenHCSDev/agent-comms'),
        'Repair the thread list',
        creator=colleague, assigner=colleague.incarnation, owner=colleague, generation=one_goal_id,
        request=request, review_at=RecordedEventTime(1000), order=checked)
    assert FieldCodec.decode(Todo, FieldCodec.encode(todo)) == todo
    assert planned in todo.order.instructions(todo)
    with pytest.raises(ToolRefusedError):
        ApplicationOrderRun('a grep passed')
    with pytest.raises(ToolRefusedError):
        checked.run.require_artifact(str(tmp_path / 'missing.png'))
    with pytest.raises(ToolRefusedError):
        checked.run.require_closing('The unrelated result does not describe the requested application run.')
    checked.run.require_closing(planned)


def test_clean_transfers_keep_history_and_third_owner_requires_a_trace(fork_bus):
    """Each transfer is its holder handing the work on (holder consent, thread_status.py:91);
    the third distinct owner must name the failing path it read."""
    comms, _, _ = fork_bus

    def hand_on(receiver: str, holder: str, **traced):
        current = comms.goals.todos.get("P40")
        comms.goals.update_goal(receiver, OrderGoalAction(
            problem=current.id, expected_revision=current.revision,
            assigner=comms.registry.require(holder).acting_identity,
            request=current.request.require(), review_at=RecordedEventTime(time.time() + 600),
            order=replace(current.order, id=OrderId.mint()), **traced))
        return comms.goals.todos.get("P40")

    second = hand_on("worker", "retained")
    assert [old.name for old in second.held().previous_owners] == ["retained"]
    with pytest.raises(ValueError):
        hand_on("other", "worker")
    assert comms.goals.todos.get("P40") == second
    # Source existence belongs to the order author's boundary, not a Core record.
    third = hand_on("other", "worker", traced=FileLine("source-not-local-to-core.py", 999999))
    assert third.held().owner_identity == comms.registry.require("other").incarnation
    assert [old.name for old in third.held().previous_owners] == ["retained", "worker"]


# --- test_turn_goal_account.py ---

def test_goal_settlement_and_new_state_subclass_use_same_durable_owner(tmp_path):
    class SpecializedPausedGoal(PausedGoal):
        pass

    (tmp_path / "attempts").mkdir(mode=0o700)
    store = GoalAttemptStore.initialize(tmp_path / "attempts")
    turn = TurnId('9b473845f684444f80a26586ae298d2b')
    for settlement in (VerifiedGoalSettlement, OriginGoalSettlement):
        for state in (ActiveGoal(), PausedGoal(), CompletedGoal(), SpecializedPausedGoal()):
            goal_id = GoalId.mint()
            goal = Goal(
                "work",
                goal_id,
                published_seq=0,
                reported_turn=ReportedTurn(turn),
                state=state,
            )
            store.create_goal(goal.id)
            grant = store.ready_grant(goal.id, 1)
            permit = store.claim_launch(store.reserve(goal.id, 1, ready_grant=grant))
            result = settlement(store, permit, goal, turn)
            result.dispatch_sync(state)
            assert permit.has_verified_progress(store)
            assert store.snapshot(goal.id).lifecycle == (
                CompletedGeneration() if bool(state.items_with(Terminal, True)) else ReadyGeneration()
            )
            assert goal.state is state  # Recording never resumes an owner-paused goal.


# --- test_wake_goal_execution.py ---

@pytest.fixture
def owner(tmp_path: Path) -> Comms:
    comms = canonical_goal_wire(tmp_path)
    for name in ("worker", "dependency"):
        comms.registry.declare(NativeThread(
            name, frozenset(), Checkout(tmp_path),
            process_identity=ProcessIdentity.current(),
        ))
    comms.goals.update_goal("worker", SetGoalAction(text="Finish the release"))
    return comms


def assert_owned_status[Execution: GoalExecution](comms: Comms, expected: type[Execution]) -> Execution:
    thread = comms.registry.require("worker")
    snapshot = comms.goals.goal_snapshot(thread.name)
    context = comms.goals.wake_context(thread)
    encoded = FieldCodec.encode(context)
    assert encoded["current_goal"]["status"] == FieldCodec.encode(snapshot.execution)
    assert FieldCodec.decode(WakeWorkContext, encoded) == context
    assert isinstance(context.current_goal, WakeGoalContext)
    assert isinstance(context.current_goal.execution, expected)
    assert context.current_goal.execution == snapshot.execution
    return context.current_goal.execution


def test_standby_wake_carries_the_wait_and_dependency_identity(owner: Comms) -> None:
    owner.goals.update_goal("worker", StandbyGoalAction(wait_for=("dependency",)))
    status = assert_owned_status(owner, StandbyExecution)
    dependency = owner.registry.require("dependency").incarnation.require_recorded()
    assert tuple(target.incarnation for target in status.wait_for) == (dependency,)
    assert "@dependency" in status.summary
    assert owner.registry.require("worker").goal.state.declared_name == "active"


@pytest.mark.parametrize(("action", "execution"), (
    (SetGoalAction(text="Finish the patch"), RunnableExecution),
    (PausedGoalAction(), PausedExecution),
    (BlockedGoalAction(block_reason="Need a decision"), RetryableBlockExecution),
    (CompletedGoalAction(), CompletedExecution),
))
def test_native_wake_uses_the_effective_execution_family(
    owner: Comms, action: GoalAction[Goal], execution: type[GoalExecution],
) -> None:
    owner.goals.update_goal("worker", action)
    assert_owned_status(owner, execution)


def test_absent_goal_keeps_its_declared_null_context(owner: Comms) -> None:
    owner.goals.update_goal("worker", ClearGoalAction())
    context = owner.goals.wake_context(owner.registry.require("worker"))
    assert isinstance(context.current_goal, NoWakeGoalContext)
    assert FieldCodec.encode(context)["current_goal"] is None


