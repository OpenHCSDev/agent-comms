"""Todo creation and assignment retain exact owners, revisions and request links."""

from __future__ import annotations
from conftest import team_on_root

import argparse
import asyncio
import json
import os
import shlex
import shutil
import subprocess
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from contextlib import chdir, nullcontext
from dataclasses import dataclass, replace
from multiprocessing import Manager
from pathlib import Path
from types import MappingProxyType

import pytest

from agent_comms.comms import wire
from agent_comms.errors import TodoError
from agent_comms.execution.process_identity import NoProcess
from agent_comms.execution.process_platform import ProcessIdentity
from agent_comms.execution.launch_root import LaunchRoot
from agent_comms.execution.turn_item import NativeItemId, NativeTurnId
from agent_comms.installer.practice import PracticeCopy
from agent_comms.installer.runtime_record import CorePackage, TextualPackage, ToadPackage
from agent_comms.messaging.bus import Bus
from python_introspect.nominal.field_codec import FieldCodec
from agent_comms.nominal.field_codec import GoalId, OrderId
from agent_comms.planning.goal_actions import ClearGoalAction, SetGoalAction
from agent_comms.planning.goals import GoalChangedError, NoGoal, ProblemGoalOrder
from agent_comms.planning.order_checks import OrderCheck
from agent_comms.planning.order_phase import UnplannedPhase
from agent_comms.planning.order_runs import ApplicationOrderRun, MechanicalOrderRun, OrderRun
from agent_comms.planning.order_words import StrikeReason
from agent_comms.planning.orders import (
    Assignment,
    BoardTodoHistory,
    ChangeTodoState,
    ClaimOrder,
    ClosedListedPullRequest,
    CommitDelivery,
    DeliverTodo,
    DoneTodoState,
    DraftListedPullRequest,
    FoldedProblemOrder,
    MergedListedPullRequest,
    MergedProgress,
    NotWorkMaintainer,
    OperationDelivery,
    OrderClaim,
    OrderMessage,
    PendingProblemOrder,
    ProgressRead,
    PullRequestOrders,
    PullRequests,
    PullRequestSource,
    RecordPullRequest,
    ReleaseTodo,
    StoredOrderStory,
    StoryFacts,
    Todo,
    TodoCommand,
    TodoConflict,
    TodoHistory,
    TodoState,
    TodoStore,
    UnmergedListedPullRequest,
    UnorderedProblemOrder,
    WithdrawTodo,
)
from agent_comms.planning.owner_requests import NewestOpenRequest
from agent_comms.planning.plan_phases import PlanPhase, RetainedStorePhase
from agent_comms.planning.problem_findings import ExpectedProblem
from agent_comms.planning.pull_requests import PullRequestCommit, PullRequestLink
from agent_comms.projects.checkout_allocations import StorageRule
from agent_comms.projects.checkouts import Checkout
from agent_comms.projects.repository_name import RepositoryName
from agent_comms.projects.work_branches import WorkBranchError, WorkBranches
from agent_comms.registry.registration import Registration
from agent_comms.registry.thread_identity import CoreWatcherIncarnation
from agent_comms.registry.threads import ExternalThread, NativeThread, Thread
from agent_comms.storage.locked_store import RegistryFile, RootFile
from agent_comms.storage.recorded_time import RecordedEventTime
from agent_comms.task_attachments.team_pings import RulePing
from agent_comms.team.order import PullRequestVerb, SayVerb, Team
from agent_comms.team.standing import (
    ReassignedWheelSpin,
    RetainedHolderWheelSpin,
    UnownedOrderWatch,
    UnownedWheelSpin,
)
from agent_comms.team.standing_rules import OwedAnswer, StandingRule
from agent_comms.team.team_heartbeat import TeamHeartbeat
from agent_comms.transcript.transcript_events import AssistantTranscript
from agent_comms.ui_model.teammate_state import AwaitingTeam
from conftest import team_as
from source_revision_fixture import SourceRepository

pytest_plugins = ("test_holder_standing_rules", "test_unowned_checkout_work", "test_proof_build", "github_fixture")


def thread(name: str, root: Path, created: float) -> Thread:
    """A registered thread: work is assigned only to a holder the registry knows."""
    registration = Registration(RegistryFile.path_in(Path(root)))
    registration.register(NativeThread(name, frozenset(), Checkout(root), created_at=created))
    return registration.require(name)


def other_birth(name: str, root: Path, created: float) -> Thread:
    """The same name born at another time: a distinct identity the registry never holds."""
    return NativeThread(name, frozenset(), Checkout(root), created_at=created)


def order(source: SourceRepository):
    scope = source.scope()
    return PendingProblemOrder(id=OrderId("a" * 12), owner=scope.shape.parents[0], scope=scope, run=MechanicalOrderRun(),
        check=OrderCheck(source.checkout, "true"), edits=("Fix the problem",),
        banned=("No extra store",), report="Report the delivered commit",
        at=RecordedEventTime(10.0), first_call_deadline=RecordedEventTime(130.0))


@pytest.mark.parametrize('folds', (0, 1, 2))
def test_phase_checks_keep_folded_declarations_and_exact_creator_birth(
    tmp_path, source_repository, folds,
):

    store = TodoStore(tmp_path)
    colleague = thread('colleague', tmp_path, 1.0)
    old_lead = other_birth('colleague', tmp_path, 2.0)
    checked = replace(order(source_repository), serves=RetainedStorePhase)
    declarations = (
        (colleague, checked),
        (colleague, replace(checked, at=RecordedEventTime(20))),
        (old_lead, replace(checked, at=RecordedEventTime(900))),
        (colleague, replace(checked, serves=UnplannedPhase, at=RecordedEventTime(30))),
        (colleague, UnorderedProblemOrder()),
    )
    for index, (creator, declaration) in enumerate(declarations, start=1):
        request = store.add_request(creator.incarnation, 'Check phase declarations').id
        todo = store.create(
            f'P{index}', RepositoryName.from_wire('example/source'), f'Problem {index}',
            creator=creator, assigner=creator.incarnation, request=request,
            owner=thread(f'holder{index}', tmp_path, 10.0 + index),
            generation=GoalId.mint(), review_at=RecordedEventTime(1000), order=checked,
        )
        for _ in range(folds):
            declaration = FoldedProblemOrder(original=declaration, into='elsewhere', why='duplicate')
        with store.writing() as db:
            Todo.update(db, where='id=?', parameters=(todo.id,), order=declaration)
    originals = tuple(store.get(f"P{index}") for index in range(1, len(declarations) + 1))
    expected = tuple(row.order.instructions(row) for row in originals if row.pending)
    assert tuple(text for row in originals for text in row.goal_instructions()) == expected
    assert ProblemGoalOrder().instructions(originals) == "\n\n".join(expected)
    assert store.phases_checked(frozenset()) == {}
    assert store.phases_checked(frozenset({colleague.incarnation})) == {
        RetainedStorePhase: 20, UnplannedPhase: 30,
    }


@pytest.mark.parametrize('retire_goal', (
    ClearGoalAction(), SetGoalAction(text='A different task after the handoff'),
))
@pytest.mark.parametrize('merged', (False, True))
def test_retired_goal_does_not_keep_assignment_consent(comms, source_repository, retire_goal, merged):
    for name in ('holder', 'replacement'):
        comms.registry.declare(ExternalThread(name, frozenset(), Checkout(comms.root)))
    holder = comms.registry.require('holder')
    replacement = comms.registry.require('replacement')
    original_goal = comms.goals.update_goal('holder', SetGoalAction(text='Original work'))
    new_goal = comms.goals.update_goal('replacement', SetGoalAction(text='Take over the work'))
    store = comms.goals.todos
    request = store.add_request(holder.incarnation, 'Repair the held assignment').id
    handoff_request = store.add_request(replacement.incarnation, 'Take over the held work').id
    checked = order(source_repository)
    checked = checked.merged(source_repository.main_commit) if merged else checked
    todo = store.create(
        'P1', source_repository.github, 'Fix the held assignment',
        creator=holder, owner=holder, assigner=holder.incarnation,
        generation=original_goal.id, review_at=RecordedEventTime(1000),
        order=checked, request=request,
    )

    def take_over():
        return store.assign(
            (ExpectedProblem(todo.id, todo.revision),), owner=replacement,
            assigner=replacement.incarnation, generation=new_goal.id, request=handoff_request,
            review_at=RecordedEventTime(1000), order=checked,
        )[0]

    with pytest.raises(TodoError, match='cannot release or replace'):
        take_over()
    with pytest.raises(NotWorkMaintainer):
        store.assign(
            (ExpectedProblem(todo.id, todo.revision),), owner=holder,
            assigner=replacement.incarnation, generation=original_goal.id, request=handoff_request,
            review_at=RecordedEventTime(1000), order=checked,
        )
    comms.goals.update_goal('holder', retire_goal)
    assigned = take_over()
    assert assigned.held().owner_identity == replacement.incarnation
    assert assigned.held().generation == new_goal.id
    assert assigned.order == checked


def _assign_process(root: str, checkout: str, name: str, created: float, gate) -> tuple[str, str]:
    assignment_goal_id = GoalId.mint()
    store = TodoStore(Path(root))
    gate.wait(timeout=5)
    try:
        row, = store.assign(
            (ExpectedProblem("P1", 1),),
            owner=thread(name, Path(root), created), assigner=thread("colleague", Path(root), 1.0).incarnation,
            generation=assignment_goal_id, request=store.get("P1").request.require(),
            review_at=RecordedEventTime(1000.0), order=order(SourceRepository.of(Path(checkout))),
        )
        return "won", row.assignment.owner
    except TodoConflict as error:
        return "conflict", error.current.assignment.owner


def test_create_is_idempotent_and_request_link_is_historical(tmp_path: Path, source_repository) -> None:
    initial_goal_id = GoalId.mint()
    store = TodoStore(tmp_path)
    colleague = thread("colleague", tmp_path, 1.0)
    request = store.add_request(colleague.incarnation, "Repair the sidebar").id
    original = store.create(
        "P1", RepositoryName.from_wire("OpenHCSDev/agent-comms"), "Fix the sidebar", creator=colleague, assigner=colleague.incarnation, request=request,
        owner=colleague, generation=initial_goal_id, review_at=RecordedEventTime(1000.0),
            order=order(source_repository),
    )
    assert original.repo == RepositoryName.from_wire("OPENHCSDEV/agent-comms")
    assert original.revision == 1
    assert original.assignment == Assignment("colleague", 1.0, "colleague", 1.0, initial_goal_id)
    assert (
        store.create(
            "P1", RepositoryName.from_wire("openhcsdev/agent-comms"), "Fix the sidebar", creator=colleague, assigner=colleague.incarnation, request=request,
            owner=colleague, generation=initial_goal_id, review_at=RecordedEventTime(1000.0),
                order=order(source_repository),
        )
        == original
    )
    with pytest.raises(TodoConflict):
        store.create(
            "P1", RepositoryName.from_wire("openhcsdev/agent-comms"), "A different task", creator=colleague, assigner=colleague.incarnation, request=request,
            owner=colleague, generation=initial_goal_id, review_at=RecordedEventTime(1000.0),
                order=order(source_repository),
        )
    assert TodoStore(tmp_path).list(RepositoryName.from_wire("openhcsdev/agent-comms")) == (original,)
    newer = other_birth("colleague", tmp_path, 2.0)
    assert store.get(original.id).request == request
    with pytest.raises(NotWorkMaintainer):
        store.apply("P1", ChangeTodoState(1, DoneTodoState, newer.incarnation, None))
    assert store.get("P1") == original


def test_new_mutation_inherits_revision_admission(tmp_path, source_repository):
    first_goal_id = GoalId.mint()

    @dataclass(frozen=True)
    class RetitleTodo(TodoCommand, declared_name=None):
        def changed(self, current: Todo) -> Todo:
            return replace(current, text="Changed through the inherited admission",
                           revision=current.revision + 1)

    store = TodoStore(tmp_path)
    colleague = thread("colleague", tmp_path, 1.0)
    request = store.add_request(colleague.incarnation, "Repair the inherited revision admission")
    original = store.create(
        "P1", RepositoryName.from_wire("org/repo"), "Original title",
        creator=colleague, assigner=colleague.incarnation, owner=colleague, generation=first_goal_id,
        request=request.id, review_at=RecordedEventTime(1000),
        order=order(source_repository),
    )

    changed = store.apply(original.id, RetitleTodo(original.revision))
    assert changed.text == "Changed through the inherited admission"
    with pytest.raises(TodoConflict):
        store.apply(original.id, RetitleTodo(original.revision))
    assert store.get(original.id) == changed


def test_withdraw_retires_a_released_problem(tmp_path, source_repository):
    first_goal_id = GoalId.mint()
    store = TodoStore(tmp_path)
    colleague = thread("colleague", tmp_path, 1.0)
    worker = thread("worker", tmp_path, 2.0)
    request = store.add_request(colleague.incarnation, "Withdraw obsolete work").id
    todo = store.create("P1", RepositoryName.from_wire("org/repo"), "Obsolete problem",
        creator=colleague, assigner=colleague.incarnation, owner=worker, generation=first_goal_id,
            request=request,
        review_at=RecordedEventTime(1000), order=order(source_repository))
    released = store.apply(todo.id, ReleaseTodo(todo.revision, todo.held().owner_identity, todo.held(),
        StrikeReason("The previous worker stopped before completing this assigned repair on main.")))
    previous = released.holder_state.previous_assignment()
    assert previous == todo.held()
    why = "The requested repair already merged into main through another problem."
    withdrawn = store.apply(todo.id, WithdrawTodo(released.revision, colleague.incarnation, why))
    assert store.board() == ()
    assert withdrawn.state is DoneTodoState and not withdrawn.pending
    assert withdrawn.order.previous == todo.held()
    assert withdrawn.history.events(withdrawn.id, ReleaseTodo) == released.history.events(released.id, ReleaseTodo)
    assert withdrawn.strike_count == 0
    assert "withdrawn from worker, no strike" in withdrawn.order.withdrawals(withdrawn)[0]
    assert FieldCodec.decode(Todo, FieldCodec.encode(withdrawn)) == withdrawn


def test_withdrawn_order_is_not_a_recurrence(tmp_path, source_repository):
    store = TodoStore(tmp_path)
    colleague = thread("colleague", tmp_path, 1.0)
    request = store.add_request(colleague.incarnation, "Replace an order sent in error").id
    original = store.create(
        "P1", source_repository.github, "Repair the declaration",
        creator=colleague, assigner=colleague.incarnation, owner=colleague, generation=GoalId.mint(),
        request=request, review_at=RecordedEventTime(1000), order=order(source_repository),
    )
    store.apply(original.id, WithdrawTodo(
        original.revision, colleague.incarnation,
        "The teammate sent this order in error before any repair.",
    ))
    replacement = replace(order(source_repository), id=OrderId.mint(), at=RecordedEventTime(30))
    store.require_recurrence_declaration(
        replacement, replacement.owner, source_repository.checkout, (), 40,
    )
    accepted = store.create(
        "P2", source_repository.github, "Repair the declaration",
        creator=colleague, assigner=colleague.incarnation, owner=colleague, generation=GoalId.mint(),
        request=request, review_at=RecordedEventTime(1000), order=replacement,
    )
    assert accepted.order == replacement
    store.apply(accepted.id, DeliverTodo(
        accepted.revision, colleague.incarnation,
        OperationDelivery(at=RecordedEventTime(50)), accepted.order.id,
    ))
    with pytest.raises(TodoError, match="the same declaration broke again"):
        store.require_recurrence_declaration(
            replace(replacement, id=OrderId.mint()), replacement.owner,
            source_repository.checkout, (), 60,
        )


@pytest.mark.parametrize("released", (False, True))
def test_withdraw_retires_a_delivered_problem(tmp_path, released, source_repository):
    """2026-11-02, Tristan: delivered orders are withdrawn like any open order; refusing them
    left delivered orders of departed holders on the board with no honest way off it."""
    first_goal_id = GoalId.mint()
    store = TodoStore(tmp_path)
    colleague = thread("colleague", tmp_path, 1.0)
    request = store.add_request(colleague.incarnation, "Retain delivered work").id
    todo = store.create("P1", RepositoryName.from_wire("org/repo"), "Delivered problem",
        creator=colleague, assigner=colleague.incarnation, owner=colleague, generation=first_goal_id,
            request=request,
        review_at=RecordedEventTime(1000), order=order(source_repository))
    delivered = store.apply(todo.id, DeliverTodo(todo.revision, colleague.incarnation,
        OperationDelivery(at=RecordedEventTime(20)), todo.order.id))
    if released:
        delivered = store.apply(todo.id, ReleaseTodo(delivered.revision, todo.held().owner_identity,
            todo.held(), StrikeReason("The worker finished its delivery and no longer needs this assignment.")))
    withdrawn = store.apply(todo.id, WithdrawTodo(delivered.revision, colleague.incarnation,
        "Its holder retired; no run will come."))
    assert withdrawn.state is DoneTodoState and withdrawn.strike_count == 0
    assert withdrawn.history.events(withdrawn.id, DeliverTodo) == delivered.history.events(
        delivered.id, DeliverTodo)  # the delivery stays on record
    assert store.board() == ()


def test_two_processes_assign_one_todo_before_any_worker_is_started(tmp_path: Path, source_repository) -> None:
    initial_goal_id = GoalId.mint()
    store = TodoStore(tmp_path)
    colleague = thread("colleague", tmp_path, 1.0)
    request = store.add_request(colleague.incarnation, "Assign one implementation").id
    store.create(
        "P1", RepositoryName.from_wire("OpenHCSDev/agent-comms"), "One implementation", creator=colleague, assigner=colleague.incarnation, request=request,
        owner=colleague, generation=initial_goal_id, review_at=RecordedEventTime(1000.0),
            order=order(source_repository),
    )
    with Manager() as manager, ProcessPoolExecutor(max_workers=2) as pool:
        gate = manager.Event()
        results = [
            pool.submit(_assign_process, str(tmp_path), str(source_repository.checkout), "worker-a", 2.0, gate),
            pool.submit(_assign_process, str(tmp_path), str(source_repository.checkout), "worker-b", 3.0, gate),
        ]
        gate.set()
        observed = [future.result(timeout=10) for future in results]
    assert sorted(result[0] for result in observed) == ["conflict", "won"]
    assert observed[0][1] == observed[1][1]
    persisted = TodoStore(tmp_path).get("P1")
    assert persisted.assignment.owner == observed[0][1]
    assert persisted.revision == 2
    assert len(store.list(RepositoryName.from_wire("OpenHCSDev/agent-comms"))) == 1


def test_validation_rejects_ambiguous_identity_and_bad_state(tmp_path: Path, source_repository) -> None:
    initial_goal_id = GoalId.mint()
    store = TodoStore(tmp_path)
    colleague = thread("colleague", tmp_path, 1.0)
    request = store.add_request(colleague.incarnation, "Validate the repository and state").id
    for index, repo in enumerate(("org/repo/branch", "../repo", "org/", "org/repo name")):
        with pytest.raises(ValueError):
            store.create(
                f"invalid-{index}", RepositoryName.from_wire(repo), "task", creator=colleague, assigner=colleague.incarnation, request=request,
                owner=colleague, generation=initial_goal_id, review_at=RecordedEventTime(1000.0),
                    order=order(source_repository),
            )
    store.create(
        "P1", RepositoryName.from_wire("org/repo"), "task", creator=colleague, assigner=colleague.incarnation, request=request,
        owner=colleague, generation=initial_goal_id, review_at=RecordedEventTime(1000.0),
            order=order(source_repository),
    )
    with pytest.raises(ValueError):
        FieldCodec.decode(type[TodoState], "unverified")


def test_merged_order_keeps_its_checked_fields(tmp_path: Path, source_repository) -> None:
    initial_goal_id = GoalId.mint()
    store = TodoStore(tmp_path)
    colleague = thread("colleague", tmp_path, 1.0)
    request = store.add_request(colleague.incarnation, "Repair the sidebar").id
    todo = store.create(
        "P1", RepositoryName.from_wire("OpenHCSDev/agent-comms"), "Fix the sidebar", creator=colleague, assigner=colleague.incarnation, request=request,
        owner=colleague, generation=initial_goal_id, review_at=RecordedEventTime(1000.0),
            order=order(source_repository))
    merged = replace(todo, order=todo.order.checked().merged("2b9c1f1ab"))
    assert merged.order.checked().check == todo.order.checked().check
    assert merged.order.checked().copy_as(PendingProblemOrder) == todo.order
    assert merged.order.waiting_on_install(merged, {}) == (merged,)



def test_merged_order_refuses_a_new_pull_request(
        tmp_path: Path, source_repository, github_cli) -> None:
    """P605: #3085 linked after #3073 merged left a merged order with an open PR."""
    store = TodoStore(tmp_path)
    colleague = thread("colleague", tmp_path, 1.0)
    repo = RepositoryName.from_wire("OpenHCSDev/agent-comms")
    todo = store.create(
        "P1", repo, "Fix the sidebar", creator=colleague, assigner=colleague.incarnation,
        request=store.add_request(colleague.incarnation, "Repair the sidebar").id, owner=colleague,
        generation=GoalId.mint(), review_at=RecordedEventTime(1000.0),
        order=order(source_repository))
    merged = replace(todo, order=todo.order.checked().merged("2b9c1f1ab"))
    held = merged.held()
    link = RecordPullRequest(merged.revision, held.owner_identity,
                             PullRequestLink(repo, 3085), held.generation)
    with pytest.raises(TodoError, match="merged as 2b9c1f1ab"):
        link.changed(merged)
    with pytest.raises(TodoError, match="Ask the teammate for a send-back"):
        merged.order.open_pull_request(merged, source_repository, "Title", "Body", store,
                                       held.owner_identity)
    assert github_cli.calls() == ()
    assert link.changed(todo).order.checked().pull_requests == (PullRequestLink(repo, 3085),)

@pytest.fixture
def pr_team(tmp_path, monkeypatch, proof_build_checkouts, durable_home, github_cli):
    """One cited source, its real bare remote and installed history; only GitHub is synthetic."""
    graph = next(graph for graph in proof_build_checkouts
                 if graph.repository.github == CorePackage.repository)
    source = graph.repository
    # Borrow only the plan inputs; the proof fixture owns the commit graph.
    current = Path(__file__).resolve().parents[1]
    shutil.copytree(current / 'plans', source.checkout / 'plans')
    module = source.module_file(PlanPhase.__module__)
    (source.checkout / module).parent.mkdir(parents=True)
    shutil.copyfile(current / module, source.checkout / module)
    source.git(source.checkout, 'add', 'plans', 'src')
    source.git(source.checkout, 'commit', '-qm', 'Declare current teammate plans')
    source.git(source.checkout, 'push', '-q', 'origin', 'HEAD:main')
    merged = graph.installed
    for number in (1, 2):
        source.git(source.checkout, 'push', 'origin', f'{merged}:refs/pull/{number}/head')
    common = dict(branch="feature/orders", head=merged, updated="2026-10-20T12:00:00Z",
                  base=WorkBranches.main, reviewable_times=("2026-10-20T12:00:00Z",))
    requests = (
        (MergedListedPullRequest(number=1, merge=PullRequestCommit(merged),
                                 merged="2026-10-20T12:00:00Z", **common), "No order metadata."),
        (MergedListedPullRequest(number=2, merge=PullRequestCommit(merged),
                                 merged="2026-10-20T12:00:00Z", **common), "## P343\n\n## P344"),
        (ClosedListedPullRequest(number=3, closed_at="2026-10-20T12:00:00Z", **common), "Closed without merging."),
    )
    github_cli.configure(source.github)
    for row, body in requests:
        github_cli.put(source.github, row, body)
    Bus.install(Bus.path_in(tmp_path))
    colleague = NativeThread(
        'colleague', frozenset(), Checkout(source.checkout), created_at=1.0)
    # The volume is the tmp_path HOME; the machine's floor belongs to the live bus's rule.
    rule = StorageRule(checkout_base=source.checkout.parent, floor_gib=0)
    (tmp_path / "storage.json").write_text(json.dumps(FieldCodec.encode(rule)))
    Registration(RegistryFile.path_in(tmp_path)).register(colleague)
    # The source carries the copied plans; a second checkout of its repository would
    # be compared against the source's installed commit, which it never holds.
    # Verbs act as the teammate running them; no colleague stands in for an actor-less context.
    team = team_on_root('colleague', (source,), tmp_path)
    team.comms.goals.todos.add_request(colleague.incarnation, "Repair the copied order workflow")
    return team


def pr_order(
    ctx, pid, run: OrderRun = MechanicalOrderRun(), *, owner: Thread | None = None,
    goal_id: GoalId | None = None,
):
    pr_work_goal_id = goal_id if goal_id is not None else GoalId.mint()
    source = ctx.repos[0]
    colleague = ctx.comms.registry.require(ctx.actor_name)
    return ctx.comms.goals.todos.create(
        pid, source.github, "Fix the sidebar", creator=colleague, assigner=colleague.incarnation,
        owner=owner if owner is not None else colleague,
        generation=pr_work_goal_id, request=NewestOpenRequest().for_order(ctx.comms.goals.todos,
            colleague.incarnation),
        review_at=RecordedEventTime(1000),
        order=replace(order(source), id=OrderId.mint(), run=run))


def order_pr(ctx, checkout, *arguments):
    parser = argparse.ArgumentParser()
    PullRequestVerb.add_arguments(parser)
    command = PullRequestVerb.from_arguments(parser.parse_args(arguments))
    with chdir(checkout):
        command.apply(ctx)


def adopt_pr(ctx, pid, number):
    todo = ctx.comms.goals.todos.get(pid)
    order_pr(ctx, Path(ctx.comms.registry.require(todo.held().owner).project_path),
             pid, "--existing", str(number))
    return ctx.comms.goals.todos.get(pid)


def test_order_pr_adopts_a_registered_companion_once(pr_team, proof_build_checkouts,
                                                     github_cli):
    """An agent-comms order records a registered Toad PR from its companion checkout; an
    unregistered repository's PR is refused before its forge is read; repeating changes
    nothing."""
    core = pr_team.repos[0]
    toad, textual = (next(graph.repository for graph in proof_build_checkouts
                          if graph.repository.github == package.repository)
                     for package in (ToadPackage, TextualPackage))
    ctx = team_on_root('colleague', (core, toad), pr_team.root)
    # Core already has PR 1: the companion link must name Toad's 1, never the order's repo.
    for repository in (toad, textual):
        github_cli.configure(repository.github)
        github_cli.put(repository.github, UnmergedListedPullRequest(
            number=1, branch="companion", head=repository.git(
                repository.checkout, 'rev-parse', 'HEAD').strip(),
            updated="2026-10-20T12:00:00Z", base=WorkBranches.main,
            reviewable_times=("2026-10-20T12:00:00Z",)))
    original = pr_order(ctx, "P1")
    rule = StorageRule.load(ctx.root)
    roots = rule.roots_of(ctx.comms.registry.require(original.held().owner))
    toad_checkout, textual_checkout = (
        rule.repository_checkout(roots, original.id, repository.github)
        for repository in (toad, textual))
    for repository, checkout in ((toad, toad_checkout), (textual, textual_checkout)):
        repository.git(repository.checkout, 'worktree', 'add', '-q', '-b', 'companion',
                       str(checkout))

    with pytest.raises(TodoError):
        order_pr(ctx, textual_checkout, original.id, "--existing", "1")
    assert TodoStore(ctx.root).get(original.id) == original

    order_pr(ctx, toad_checkout, original.id, "--existing", "1")
    linked = TodoStore(ctx.root).get(original.id)
    assert linked == replace(original, revision=original.revision + 1,
                             order=original.order.checked().linked_to(
                                 PullRequestLink(toad.github, 1)))
    order_pr(ctx, toad_checkout, original.id, "--existing", "1")
    assert TodoStore(ctx.root).get(original.id) == linked
    assert [call[:5] for call in github_cli.calls() if call[:2] == ("pr", "view")] == [
        ("pr", "view", "1", "-R", toad.github.to_wire()),
        ("pr", "view", "1", "-R", toad.github.to_wire()),
    ]


def github_body(ctx, number):
    return subprocess.run(
        ("gh", "pr", "view", str(number), "-R", ctx.repos[0].github.to_wire(),
         "--json", "body", "--jq", ".body"),
        capture_output=True, text=True, timeout=60, check=True).stdout


@pytest.fixture
def released_published_orders(pr_team, github_cli):
    """Real clean pushed trees and released rows; only the external forge is synthetic."""
    ctx = pr_team
    c, source = ctx.comms, ctx.repos[0]
    declared = {}
    for name in ('pi-mi', 'unit-installer', 'unit-backend', 'aaa-idle'):
        checkout = ctx.root / name
        source.git(source.checkout, 'worktree', 'add', '-q', '-b', name, str(checkout))
        source.git(checkout, 'commit', '-q', '--allow-empty', '-m', 'Published work')
        source.git(checkout, 'push', '-q', '-u', 'origin', name)
        declared[name] = c.registry.declare(ExternalThread(
            name, frozenset(), Checkout(checkout),
            process_identity=ProcessIdentity.capture(os.getpid())))
        wire(c.root).transcripts.external(name).finish(
            turn_id=NativeTurnId(name), item_id=NativeItemId('idle'), events=(AssistantTranscript(
                'Ready for work', position=NativeItemId('idle'), timestamp=time.time()),))
        assert source.git(checkout, 'status', '--porcelain') == ''
        assert source.git(checkout, 'rev-parse', 'HEAD') == source.git(checkout, 'rev-parse', '@{upstream}')
    originals = {}
    for problem, name, request_type in (
        ('P615', 'pi-mi', UnmergedListedPullRequest),
        ('P637', 'unit-installer', UnmergedListedPullRequest),
        ('P667', 'unit-backend', DraftListedPullRequest),
    ):
        owner = declared[name]
        row = pr_order(ctx, problem, owner=owner)
        number = int(problem[1:])
        now = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())
        github_cli.put(source.github, request_type(
            number=number, branch=name, head=source.git(Path(owner.worktree), 'rev-parse', 'HEAD').strip(),
            updated=now, base='main', reviewable_times=(now,)))
        row = c.goals.todos.apply(row.id, RecordPullRequest(
            row.revision, owner.incarnation, PullRequestLink(source.github, number), row.held().generation))
        originals[problem] = row
        # Holder consent leaves Core no live path to release a running holder's work; a bus
        # saved before that rule can hold the watcher's release, so it is written as that row.
        release = ReleaseTodo(
            row.revision, CoreWatcherIncarnation.watcher(), row.held(),
            StrikeReason('The watcher released this active teammate while its published work remains open.'))
        released = release.apply(row)
        with c.goals.todos.writing() as db:
            StoredOrderStory.archive(db, row, released.order)
            StoredOrderStory.append(db, row.id, release)
            released.upsert(db)
    return ctx, originals


def test_released_open_work_restores_its_own_holder_never_swaps(released_published_orders):
    ctx, originals = released_published_orders
    c = ctx.comms
    goals = {row.holder: c.registry.require(row.holder).goal for row in originals.values()}
    with LaunchRoot.from_path(ctx.root).selected():
        rules = UnownedWheelSpin.paired(
            c, c.goals.todos.reassignable(), c.goals.held_orders(),
            ProgressRead(tuple(c.goals.todos.get(pid) for pid in originals)))
        assert {rule.todo.id for rule in rules} == set(originals)
        assert all(isinstance(rule, RetainedHolderWheelSpin) for rule in rules)
        # 2026-10-25: Core restores the holder itself; KEEP lines locked the verbs for 169 min.
        assert all(not RulePing.capture(rule).team_disposes for rule in rules)
        assert StandingRule.enforce_all(c, rules) == {}
        for problem, before in originals.items():
            after = c.goals.todos.get(problem)
            assert after.held() == before.held()
            assert (after.order, after.review_at) == (before.order, before.review_at)
            assert c.registry.require(before.holder).goal == goals[before.holder]
        assert UnownedWheelSpin.violations(c) == ()


@pytest.mark.parametrize('disposition', ('retired', 'closed'))
def test_only_retired_holder_or_closed_pr_allows_cross_holder_dispatch(
        released_published_orders, github_cli, disposition):
    ctx, originals = released_published_orders
    c, source = ctx.comms, ctx.repos[0]
    if disposition == 'retired':
        c.registry.register(replace(c.registry.require('pi-mi'), process_identity=NoProcess()))
    else:
        now = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())
        github_cli.put(source.github, ClosedListedPullRequest(
            number=615, branch='pi-mi', head=source.git(Path(c.registry.require('pi-mi').worktree),
                                                      'rev-parse', 'HEAD').strip(),
            updated=now, base='main', reviewable_times=(now,), closed_at=now))
    with LaunchRoot.from_path(ctx.root).selected():
        rules = UnownedWheelSpin.violations(c)
        by_problem = {rule.todo.id: rule for rule in rules}
        assert by_problem['P615'].unit == 'aaa-idle'
        assert all(isinstance(by_problem[pid], RetainedHolderWheelSpin) for pid in ('P637', 'P667'))
        assert all(c.goals.todos.get(pid).holder is None for pid in originals)


@pytest.fixture
def associations_source(pr_team):
    """Stored public order input; matrix rows are immutable snapshots, not cache writes."""
    base = pr_order(pr_team, 'P1')
    facts = StoryFacts.by_problem((f'P{number}' for number in range(1, 129)), ())
    return replace(base, history=BoardTodoHistory(pr_team.root, MappingProxyType(facts)))


@pytest.fixture
def registered_forge_rows(associations_source, monkeypatch):
    base = associations_source
    todos = tuple(replace(base, id=f'P{number}', order=replace(base.order,
        id=OrderId(f'{number:012x}'), pull_requests=(PullRequestLink(base.repo, number),)))
        for number in range(1, 54))
    calls = []
    def query(self, repo, numbers):
        calls.append((repo, numbers))
        return tuple(ClosedListedPullRequest(number=number, branch='captured', head='a' * 40,
            updated='2026-11-19T00:00:00Z', closed_at='2026-11-19T00:00:00Z', base='main',
            reviewable_times=('2026-11-19T00:00:00Z',)) for number in numbers)
    monkeypatch.setattr(PullRequests, 'query', query)
    monkeypatch.setattr(RepositoryName, 'rest', lambda *args: subprocess.CompletedProcess(
        ('gh',), 0, '', ''))
    return todos, calls


def test_registered_closed_requests_are_queried_in_batches(registered_forge_rows):
    todos, calls = registered_forge_rows
    reader = PullRequests(todos)
    reader.read_open((todos[0].repo, todos[0].repo))
    for todo in reversed(todos):
        row, = reader.listed(todo.repo, ClosedListedPullRequest, todo)
        assert row.number == todo.order.pull_requests[0].number
        assert row.problems == (todo.id,) and row.orders == (todo.order.id,)
    assert len(calls) == 3
    assert tuple(number for repo, numbers in calls for number in numbers) == tuple(range(1, 54))
    assert all(repo == todos[0].repo and len(numbers) <= reader.query_batch for repo, numbers in calls)
    assert reader.rows(todos[0].repo, (2, 1, 2)) == (
        reader.rows(todos[0].repo, (2,))[0], reader.rows(todos[0].repo, (1,))[0],
        reader.rows(todos[0].repo, (2,))[0])
    assert len(calls) == 3


def test_failed_registered_batch_is_retained_only_for_its_readers(
        registered_forge_rows, monkeypatch):
    todos, calls = registered_forge_rows
    original = PullRequests.query
    failure = WorkBranchError('The captured forge batch could not be read.')
    failed = True
    def query(self, repo, numbers):
        if failed and 1 in numbers:
            calls.append((repo, numbers))
            raise failure
        return original(self, repo, numbers)
    monkeypatch.setattr(PullRequests, 'query', query)
    reader = PullRequests(todos)
    reader.read_open((todos[0].repo,))
    for todo in todos[:2]:
        with pytest.raises(WorkBranchError) as captured:
            reader.listed(todo.repo, ClosedListedPullRequest, todo)
        assert captured.value is failure
    row, = reader.listed(todos[25].repo, ClosedListedPullRequest, todos[25])
    assert row.number == 26 and len(calls) == 3
    failed = False
    fresh = PullRequests(todos)
    fresh.read_open((todos[0].repo,))
    row, = fresh.listed(todos[0].repo, ClosedListedPullRequest, todos[0])
    assert row.number == 1 and len(calls) == 6


@pytest.mark.parametrize('failure', (ValueError('Malformed query result'), KeyboardInterrupt()))
def test_unexpected_query_failure_finishes_its_capture_before_propagating(
        registered_forge_rows, monkeypatch, failure):
    todos, calls = registered_forge_rows
    def query(self, repo, numbers):
        calls.append((repo, numbers))
        raise failure
    monkeypatch.setattr(PullRequests, 'query', query)
    reader = PullRequests(todos)
    with pytest.raises(type(failure)) as captured:
        reader.read_open((todos[0].repo,))
    assert captured.value is failure
    with pytest.raises(type(failure)) as captured:
        reader.rows(todos[0].repo, (1,))
    assert captured.value is failure and len(calls) == 1


def test_missing_registered_row_keeps_its_missing_result(registered_forge_rows, monkeypatch):
    todos, calls = registered_forge_rows
    original = PullRequests.query
    def query(self, repo, numbers):
        return tuple(row for row in original(self, repo, numbers) if row.number != 17)
    monkeypatch.setattr(PullRequests, 'query', query)
    reader = PullRequests(todos)
    reader.read_open((todos[0].repo,))
    for _ in range(2):
        with pytest.raises(KeyError) as captured:
            reader.rows(todos[0].repo, (17,))
        assert captured.value.args == ((todos[0].repo, 17),)
    assert reader.rows(todos[0].repo, (18,))[0].number == 18
    assert len(calls) == 3


def test_associations_preserve_shared_sources_order_identity_and_replacement(associations_source):
    base = associations_source
    repo = base.repo
    foreign = RepositoryName.from_wire('example/other')
    first = replace(base, order=replace(base.order, pull_requests=(PullRequestLink(repo, 3),)))
    second = replace(base, id='P2', order=replace(base.order, id=OrderId('b' * 12),
        pull_requests=(PullRequestLink(repo, 3), PullRequestLink(repo, 99),
                       PullRequestLink(foreign, 3))))
    # Same declared order identity in a captured problem with no direct PR link.
    historical = replace(base, id='P3')
    fourth = replace(first, id='P4')
    rows = {todo.id: todo for todo in (first, second, historical, fourth)}
    pulls = PullRequests(tuple(rows.values()))

    def check():
        for repository in (repo, foreign):
            expected = PullRequests.linked_among(rows.values(), repository)
            actual = pulls.linked(repository)
            assert tuple(actual.items()) == tuple(expected.items())
            for todo in rows.values():
                associations = tuple(PullRequestOrders(
                    number, tuple(candidate.id for candidate in candidates),
                    tuple(dict.fromkeys(order.id for candidate in candidates
                        for order in candidate.order.declarations
                        if PullRequestLink(repository, number) in order.pull_requests)))
                    for number, candidates in expected.items())
                assert pulls.associations(repository, todo) == tuple(
                    row for row in associations if row.belongs_to(todo))

    check()
    # Replacing the earliest contributor keeps its registration position, removes
    # obsolete edges, and cannot remove another problem's shared order contribution.
    for changed in (replace(first, order=replace(first.order, pull_requests=())),
                    replace(second, order=replace(second.order,
                        pull_requests=(PullRequestLink(repo, 7),))), first,
                    replace(first, order=FoldedProblemOrder(original=first.order,
                        into='P2', why='Keep the original declaration readable.'))):
        rows[changed.id] = changed
        pulls.register((changed,))
        check()
    exposed = pulls.linked(repo)
    exposed.clear()
    check()


def test_associations_require_history_only_for_indirect_candidates(associations_source):
    base = replace(associations_source, history=TodoHistory())
    repo = base.repo
    foreign = RepositoryName.from_wire('example/other')
    pulls = PullRequests()
    assert pulls.associations(repo, base) == ()
    other = replace(base, id='P2', order=replace(base.order, id=OrderId('b' * 12),
        pull_requests=(PullRequestLink(foreign, 7),)))
    pulls.register((other,))
    assert pulls.associations(repo, base) == ()
    linked = replace(base, order=replace(base.order, pull_requests=(PullRequestLink(repo, 3),)))
    own, = pulls.associations(repo, linked)
    assert own.problems == (linked.id,) and own.orders == (linked.order.id,)
    # An indirect same-repository candidate genuinely needs the unavailable history.
    pulls.register((replace(other, order=replace(other.order,
        pull_requests=(PullRequestLink(repo, 7),))),))
    with pytest.raises(TodoError, match='history requires'):
        pulls.associations(repo, linked)


def test_associations_register_and_selected_reads_are_linear_in_independent_sources(
        associations_source, monkeypatch):
    base = associations_source
    rows = tuple(replace(base, id=f'P{number}', order=replace(base.order,
        id=OrderId(f'{number:012x}'), pull_requests=(PullRequestLink(base.repo, number),)))
        for number in range(1, 129))
    calls = []
    declarations = PendingProblemOrder.declarations.fget

    def counted(order):
        calls.append(order.id)
        return declarations(order)

    monkeypatch.setattr(PendingProblemOrder, 'declarations', property(counted))
    pulls = PullRequests(rows)
    for todo in rows:
        result, = pulls.associations(todo.repo, todo)
        assert result.problems == (todo.id,)
        assert result.orders == (todo.order.id,)
    assert len(calls) <= 3 * len(rows)
    assert len(pulls.linked(base.repo)) == len(rows)


def test_empty_dispatch_associations_do_not_acquire_held_orders(pr_team, monkeypatch):
    assert pr_team.comms.goals.todos.reassignable() == ()

    def unexpected_read(goals):
        raise AssertionError('An empty dispatch set has no held-order dependency.')

    monkeypatch.setattr(type(pr_team.comms.goals), 'held_orders', unexpected_read)
    assert UnownedOrderWatch().observe(pr_team.comms, None) == ()


@pytest.fixture
def unrelated_historical_request(pr_team):
    """Keep all local associations; only the unrelated foreign PR is unavailable."""
    ctx = pr_team
    original = adopt_pr(ctx, pr_order(ctx, 'P1').id, 3)
    ctx.comms.goals.todos.apply(original.id, ReleaseTodo(
        original.revision, original.held().owner_identity, original.held(),
        StrikeReason('The holder releases this order while its historical PR associations remain readable.')))
    unrelated = pr_order(ctx, 'P2')
    unrelated = ctx.comms.goals.todos.apply(unrelated.id, RecordPullRequest(
        unrelated.revision, unrelated.held().owner_identity,
        PullRequestLink(unrelated.repo, 999), unrelated.held().generation))
    return original, PullRequests((original, unrelated))


def test_order_listing_does_not_fetch_an_unrelated_historical_pr(unrelated_historical_request):
    original, pulls = unrelated_historical_request
    requests = pulls.listed(original.repo, ClosedListedPullRequest, original)
    assert len(requests) == 1
    assert requests[0].number == 3
    assert requests[0].problems == (original.id,)
    assert requests[0].orders == original.held_order_ids


def test_open_discovery_does_not_fetch_closed_historical_links(unrelated_historical_request):
    original, pulls = unrelated_historical_request
    assert pulls.open(original.repo) == ()


def test_recorded_closed_request_is_not_open_or_merged(pr_team):
    ctx = pr_team
    original = pr_order(ctx, "P1")
    linked = adopt_pr(ctx, original.id, 3)
    pulls = ProgressRead((linked,))
    assert pulls.listed(linked.repo, UnmergedListedPullRequest, linked) == ()
    assert pulls.listed(linked.repo, MergedListedPullRequest, linked) == ()
    assert len(pulls.listed(linked.repo, ClosedListedPullRequest, linked)) == 1


def test_order_is_merged_only_when_every_linked_request_merged(pr_team, github_cli):
    ctx = pr_team
    source = ctx.repos[0]
    merged = subprocess.run(("git", "-C", str(source.checkout), "rev-parse", "HEAD"),
                            capture_output=True, text=True, check=True).stdout.strip()
    common = dict(branch="feature/orders", head=merged, updated="2099-01-01T00:00:00Z",
                  base=WorkBranches.main, reviewable_times=("2099-01-01T00:00:00Z",))
    for number in (5, 6):
        github_cli.put(source.github, MergedListedPullRequest(
            number=number, merge=PullRequestCommit(merged), merged="2099-01-01T00:00:00Z",
            **common))
    github_cli.put(source.github, UnmergedListedPullRequest(number=7, **common))

    def linked(pid, numbers):
        todo = pr_order(ctx, pid, run=ApplicationOrderRun(
            'The installed application shows the linked repair working correctly'))
        for number in numbers:
            todo = adopt_pr(ctx, todo.id, number)
        # The checks read this snapshot; the colleague holds one order at a time, so its hold goes
        # before the next linked problem is ordered to it.
        ctx.comms.goals.todos.apply(todo.id, ReleaseTodo(
            todo.revision, todo.held().owner_identity, todo.held(),
            StrikeReason('The fixture moves the lead to the next linked problem it checks.')))
        return todo

    def observed(todo):
        return tuple(MergedProgress.found(PullRequestSource(todo, ProgressRead((todo,)))))

    def deliveries(todo):
        return (todo, replace(todo, order=todo.order.checked().delivered(CommitDelivery(
            commit=merged, delivered_commit=merged, at=RecordedEventTime(time.time()),
        ))))

    def transitioned(todo):
        return todo.order.closed_by_merge(
            todo, ProgressRead((todo,)), ctx.comms.registry.storage_rule.checkout_base,
        )

    blocked = linked('P1', (5, 7))
    assert observed(blocked) == ()
    for todo in deliveries(blocked):
        assert transitioned(todo) == ()

    github_cli.put(source.github, MergedListedPullRequest(
        number=7, merge=PullRequestCommit(merged), merged='2099-01-01T00:00:00Z', **common,
    ))
    for todo in deliveries(blocked):
        closed = transitioned(todo)
        assert closed
        assert all(item.order.sha == merged for item in closed)

    assert observed(linked('P2', (5, 6))) == (MergedProgress(merged), MergedProgress(merged))
    for todo in deliveries(linked('P3', ())):
        closed = transitioned(todo)
        assert closed
        assert all(item.order.sha == merged for item in closed)


def test_watcher_git_and_github_reads_leave_wire_free(pr_team, monkeypatch):
    """Both real watcher entrypoints, a copied bus, real Git and the external forge stub."""
    pr_work_goal_id = GoalId.mint()
    ctx = pr_team
    source = ctx.repos[0]
    with LaunchRoot.from_path(ctx.root).selected():
        c = ctx.comms
        c.goals.update_goal(ctx.actor_name, SetGoalAction(
            text="Keep the teammate request active for both watcher passes",
            goal_id=pr_work_goal_id))
        colleague = c.registry.require(ctx.actor_name)
        c.registry.register(replace(colleague, process_identity=ProcessIdentity.capture(os.getpid())))
        worker_checkout = ctx.root.parent / "worker-checkout"
        source.git(source.checkout, "worktree", "add", "-q", "--detach", str(worker_checkout))
        worker = NativeThread("worker", frozenset(), Checkout(worker_checkout), created_at=2.0)
        c.registry.register(worker)
        original = adopt_pr(ctx, pr_order(ctx, "P1", ApplicationOrderRun(
            'Read the copied board and confirm the application order remains assigned',
        ), owner=worker, goal_id=pr_work_goal_id).id, 1)
        merged = PullRequests((original,)).listed(
            source.github, MergedListedPullRequest, original,
        )[0].merge
        sent = c.messaging.send(ctx.actor_name, worker.name, original.order.instructions(original)).message
        original = c.goals.todos.apply(original.id, OrderMessage(
            original.revision, colleague.incarnation, sent.message_id, at=RecordedEventTime(time.time())))
        claim = OrderClaim.for_order(
            original, worker.incarnation, PullRequestLink(original.repo, 1), merged, "The repair is ready for review",
            (sent.reference,),
        )
        claim = replace(claim, message=replace(
            claim.message, timestamp=time.time() - AwaitingTeam.seconds - 1))
        original = ClaimOrder(
            original.revision, worker.incarnation, original.held().generation, claim,
        ).record(c.goals, original.id)
        assert any(rule.message.message_id == claim.message.message_id
                   for rule in OwedAnswer.read_scan(c, (ctx.incarnation,), c.goals.held_orders()))
        released = pr_order(ctx, "P3", goal_id=pr_work_goal_id)
        released = c.goals.todos.apply(released.id, ReleaseTodo(
            released.revision, released.held().owner_identity, released.held(),
            StrikeReason("The worker stopped before this order was completed and published.")))
        rule = c.registry.storage_rule
        checkout = rule.order_checkout(rule.initial_roots(colleague.name), released.id)
        source.git(source.checkout, "worktree", "add", "-q", "-b", "released-work", str(checkout), merged)
        copied_path = ctx.root.parent / f"{ctx.root.name}-watchers"
        practice = PracticeCopy(ctx.root, copied_path)
        practice.include(tuple(RootFile.existing_in(practice.root)))
        (root, _measurement) = practice.path, practice.measurement
        (root / 'storage.json').write_text(json.dumps(FieldCodec.encode(c.registry.storage_rule)))
        copied = wire(root)
        with LaunchRoot.from_path(root).selected():
            # A practice copy retires every process; this test's process holds the copied colleague.
            copied.registry.register(replace(
                copied.registry.require(ctx.actor_name),
                process_identity=ProcessIdentity.capture(os.getpid())))
            probe = shlex.join((sys.executable, "-c",
                "import sqlite3,sys\n"
                "db=sqlite3.connect(sys.argv[1], uri=True, timeout=0)\n"
                "db.execute('BEGIN IMMEDIATE')\n"
                "db.rollback()\n"
                "db.close()\n",
                copied.bus.bus.path.as_uri() + "?mode=rw"))
            calls = ctx.root / "watcher-children.txt"
            calls.write_text("")
            binaries = ctx.root / "watcher-bin"
            binaries.mkdir()
            for name in ("gh", "git"):
                executable = shutil.which(name)
                assert executable
                shim = binaries / name
                shim.write_text(
                    "#!/bin/sh\n"
                    f"if {probe} 2>/dev/null; then state=free; else state=held; fi\n"
                    f"printf '{name} %s %s\\n' \"$state\" \"$*\" >> {shlex.quote(str(calls))}\n"
                    f"exec {shlex.quote(executable)} \"$@\"\n")
                shim.chmod(0o755)
            monkeypatch.setenv("PATH", os.pathsep.join((str(binaries), os.environ["PATH"])))
            observed = []
            # Run the standalone watcher while the released checkout is still pending.
            for watch in (UnownedOrderWatch(), TeamHeartbeat()):
                start = calls.stat().st_size
                asyncio.run(watch.run(lambda: nullcontext(copied)))
                readings = calls.read_text()[start:].splitlines()
                observed.extend(readings)
            application = copied.goals.todos.get(original.id)
            assert application.order.sha == merged and not application.order.accepted
            assert application.order.team_claims() == ()
            assert not any(rule.message.message_id == claim.message.message_id
                           for rule in OwedAnswer.read_scan(copied, (ctx.incarnation,), copied.goals.held_orders()))
            report = root / "after-merge.txt"
            report.write_text("Merged; installation evidence is still pending")
            SayVerb(units="#comms", body_file=str(report)).apply(team_as(root, ctx.actor_name))
            assert copied.goals.todos.get(released.id).holder_state == released.holder_state.previous_assignment()
            assert any(line.startswith("gh ") for line in observed)
            assert any(line.startswith("git ") for line in observed)
            held = [line for line in observed if line.split()[1] != "free"]
            assert not held, "Watcher children ran under the wire lock:\n" + "\n".join(held)
        assert c.goals.todos.get(original.id) == original


def test_reused_enforcement_rejects_a_new_idle_goal(checkout_bus):

    with LaunchRoot.from_path(checkout_bus.root).selected():
        rule, = UnownedWheelSpin.violations(checkout_bus)
        assert isinstance(rule, ReassignedWheelSpin)
        selected = rule.dispatch.unit
        assert selected.goal == NoGoal()
        assert FieldCodec.decode(
            type(rule.dispatch.action), FieldCodec.encode(rule.dispatch.action)
        ) == rule.dispatch.action
        changed = checkout_bus.goals.update_goal(selected.name, SetGoalAction(
            text="New independent work after the idle observation"))
        before = checkout_bus.goals.todos.get(rule.todo.id)
        rejected = StandingRule.enforce_all(checkout_bus, (rule,))
        assert checkout_bus.registry.require(selected.name).goal == changed
        assert checkout_bus.goals.todos.get(before.id) == before
        assert isinstance(rejected[rule], GoalChangedError)
        assert str(rejected[rule]).startswith(f"{selected.name}: observed {selected.goal.captured}")


@pytest.mark.parametrize("number", (0, -1))
def test_existing_selection_leaves_number_validation_to_the_link(pr_team, number):
    ctx = pr_team
    original = pr_order(ctx, "P1")
    with pytest.raises(ValueError, match="pull request number must be positive"):
        adopt_pr(ctx, original.id, number)
    assert TodoStore(ctx.root).get(original.id) == original
