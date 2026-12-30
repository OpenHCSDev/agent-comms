"""Team forks use registered identity and the original Todo assignment."""
import asyncio
import contextlib
import io
import json
import os
import socket
import subprocess
import sys
import time
import uuid
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from dataclasses import replace
from datetime import UTC, datetime
from functools import partial
from html import escape
from pathlib import Path

import pytest

from agent_comms.cli_bridges.claude import ClaudeBridge
from agent_comms.cli_bridges.claude_subagents import FollowedSubagent, SubagentDirectory
from agent_comms.cli_bridges.hook_forks import SessionSubagents
from agent_comms.cli_bridges.hook_requests import (
    HookReply,
    ReadGateRequest,
    SubagentReuseRequest,
    SubagentStartRequest,
    SubagentStopRequest,
)
from agent_comms.cli_bridges.monitor import AttachForkMonitor, MonitorPeer
from agent_comms.cli_bridges.runtime_updates import EarlierItems, FinishedItem
from agent_comms.cli_bridges.session_watch import WatchClaim
from agent_comms.cli_bridges.shared import (
    MONITOR_FRAME,
    MonitorService,
    Send,
    Serve,
    SubagentMember,
)
from agent_comms.comms import Comms, wire
from agent_comms.coordination.errors import CoordinationReadUnavailable
from agent_comms.errors import RelationViolationError, TodoError
from agent_comms.execution.native_transcript import NativeTranscript
from agent_comms.execution.process_platform import ProcessIdentity
from agent_comms.execution.session_file import RegistrySessionLocation
from agent_comms.execution.transcript_sources import ExternalTranscript, StoreRead
from agent_comms.execution.turn_bound import LastTurns, TurnBound, TurnsSince
from agent_comms.execution.turn_digests import (
    OrderEditCountRead,
    OrderEditCountReadings,
    OrderEditsRead,
)
from agent_comms.execution.turn_item import (
    NativeItemId,
    NativeTurnId,
)
from agent_comms.execution.turn_phase import ModelWaitPhase
from agent_comms.installer.backup import StoreBackup
from agent_comms.messaging.channel_targets import PersonalChannelTarget, TeammatesTag
from agent_comms.messaging.notification_evidence import AllOutcomes
from python_introspect.nominal.field_codec import FieldCodec
from agent_comms.nominal.field_codec import GoalId, OrderId, ToolCallId
from agent_comms.planning.goal_actions import SetGoalAction
from agent_comms.planning.goals import GoalConsentRequired
from agent_comms.planning.held_orders import HeldOrders
from agent_comms.planning.order_checks import CountCheckResult, OrderCheck
from agent_comms.planning.order_goal_actions import (
    OrderGoalAction,
    ReissuedOrderGoalAction,
)
from agent_comms.planning.order_runs import MechanicalOrderRun
from agent_comms.planning.order_words import StrikeReason
from agent_comms.planning.orders import (
    Assignment,
    DraftListedPullRequest,
    EditWorkplaces,
    FixScope,
    IncomingWork,
    MergedProgress,
    NoCommitProgress,
    PendingProblemOrder,
    ProblemAllocation,
    ProgressRead,
    PullRequests,
    ReleaseTodo,
    SupersededVerdict,
    Todo,
    TodoConflict,
)
from agent_comms.planning.problem_findings import (
    ExpectedProblem,
    FixShape,
    LocatedProblemFinding,
    UnlocatedProblemFinding,
)
from agent_comms.planning.problem_number import ProblemNumber
from agent_comms.planning.pull_requests import PullRequestLink
from agent_comms.projects.change_report import FileLine, NamedRepository
from agent_comms.projects.checkout_allocations import StorageRule
from agent_comms.projects.checkouts import Checkout
from agent_comms.projects.repository_name import RepositoryName
from agent_comms.projects.slop import DeclarationDerivation, ExistingLine, Slop
from agent_comms.registry.activity import ActivityState
from agent_comms.registry.roster_visibility import DEFAULT_ROSTER
from agent_comms.registry.thread_identity import (
    CoreWatcherIncarnation,
    RecordedThreadIncarnation,
)
from agent_comms.registry.thread_model import DeclaredModel
from agent_comms.registry.thread_presentation import ThreadPresentation
from agent_comms.registry.thread_status import (
    ArchivedThreadStatus,
    HeartbeatThreadStatus,
    StoppedThreadStatus,
)
from agent_comms.registry.thread_text import ForkedParent, SubagentRole
from agent_comms.registry.thread_views import ThreadView
from agent_comms.registry.threads import ExternalThread, ForkThread, NativeThread
from agent_comms.storage.maintenance_barrier import (
    MaintenanceBarrier,
    MaintenanceOperator,
)
from agent_comms.storage.recorded_time import RecordedEventTime
from agent_comms.storage.typed_table import HeldBusFile
from agent_comms.team.order import MessageNotification, OrderFile, Team, TeamContext
from agent_comms.team.standing import Unjudged
from agent_comms.team.team_heartbeat import TeamObservation
from agent_comms.transcript.external_transcript_rows import EarlierPage, NoEarlierPage
from agent_comms.transcript.transcript_events import ToolStartTranscript, TurnDigest
from agent_comms.transport.tool_caller import ForkCaller, SubagentCaller
from agent_comms.transport.tool_declaration import ToolDeclaration
from agent_comms.transport.tools.order_commands import CommsTodoListTool
from agent_comms.transport.tools.orders import (
    CommsHudTool,
    CommsTeamLoadTool,
)
from agent_comms.ui_model.teammate_state import TeammateState
from agent_comms_hooks import forks
from agent_comms_hooks.watch import WatchRecord
from cli_command import team
from conftest import copy_committed_tree, latest_addressed
from hook_session_fixture import resident_hook, resident_session, resident_stdout
from source_revision_fixture import SourceRepository
from team_heartbeat_fixture import ObservedHeartbeat, capture_frame


@pytest.fixture
def fork_bus(tmp_path, configured_repository, monkeypatch):
    request_goal_id = GoalId.mint()
    retained_goal_id = GoalId.mint()
    source = SourceRepository.create(tmp_path / "source")
    (source.checkout / "declaration.py").write_text("class AssignmentOwner:\n    pass\n")
    source.git(source.checkout, "add", "declaration.py")
    source.git(source.checkout, "commit", "-qm", "Declare shared assignment owner")
    source.git(source.checkout, "push", "origin", "main")
    comms = wire(tmp_path / "saved-bus")
    comms.channels.create_tag("comms")
    # Two order holders never share one worktree, so each teammate has its own checkout.
    teammates = tuple((name, tmp_path / f"{name}-checkout") for name in ("worker", "other", "retained"))
    for name, worktree in teammates:
        source.git(source.checkout, "worktree", "add", "-q", "-b", f"{name}-work", str(worktree))
    for name, worktree in (("colleague", source.checkout), *teammates):
        comms.registry.declare(
            ExternalThread(
                name,
                frozenset({"comms"}),
                Checkout(worktree),
                model=DeclaredModel("anthropic/claude-opus-4-6"),
                process_identity=ProcessIdentity.capture(os.getpid()))
        )
    comms.goals.update_goal(
        "colleague", SetGoalAction(text="Repair the teammate workflow", goal_id=request_goal_id)
    )
    request = comms.goals.todos.add_request(
        comms.registry.require("colleague").incarnation, "Repair the teammate workflow"
    )
    configured_repository(comms, source)
    now = time.time()
    order = PendingProblemOrder(
        owner=source.scope().shape.parents[0],
        scope=source.scope(),
        run=MechanicalOrderRun(),
        check=OrderCheck(source.checkout, "printf 0", CountCheckResult(1)),
        edits=("Repair the existing declaration and remove the duplicate decision.",),
        banned=("No second assignment store.",),
        report="Report the working command.",
        at=RecordedEventTime(now),
        first_call_deadline=RecordedEventTime(now + 600),
    )
    colleague = comms.registry.require("colleague")
    comms.goals.todos.create(
        "P40",
        source.github,
        "Existing parent problem",
        creator=colleague,
        owner=comms.registry.require("retained"),
        assigner=colleague.incarnation,
        generation=retained_goal_id,
        review_at=RecordedEventTime(now + 600),
        order=replace(order, id=OrderId.mint()),
        request=request.id,
    )
    # A hold binds its holder through the goal it was made under (74982f5f): the
    # product creates both in one `update_goal`, so the fixture gives "retained" it too.
    comms.goals.update_goal(
        "retained", SetGoalAction(text="Hold the parent problem", goal_id=retained_goal_id)
    )
    copied = tmp_path / "copied-bus"
    copy_committed_tree(comms.root, copied)
    # The forks run in colleague's Claude session: one no hook registered takes colleague as parent.
    WatchClaim("colleague-session").enrol(WatchRecord("colleague", str(copied), (), tmp_path / "state"))
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "colleague-session")
    return wire(copied), source, order


def command(comms, *args):
    """Exercise the real parser and state without cold-importing Core for every verb."""
    return team("--root", str(comms.root), *args)


def process_command(comms, *args):
    """Independent processes must resolve identity and acquire the same Todo write lock."""
    return subprocess.run(
        [
            sys.executable,
            "-c",
            "from agent_comms.team.cli import main; main()",
            "--root",
            str(comms.root),
            *args,
        ],
        env={**os.environ, "PYTHONPATH": str(Path(__file__).parents[1] / "src")},
        capture_output=True,
        text=True,
        timeout=90,
    )


def document(path, order, problems=()):
    path.write_text(
        json.dumps(
            FieldCodec.encode(
                OrderFile(
                    order=order,
                    problems=problems,
                    defect="Two teammate forks can assign conflicting work to the same teammate.",
                    why_stupid="This is stupid because the original assignment is not checked.",
                    unplanned_reason=(
                        "This failure blocks the teammate from assigning independent work safely."
                    ),
                    slop=(
                        Slop(
                            "IDEN-5",
                            "which fork is assigning this teammate",
                            FileLine("owner.py", 2),
                            DeclarationDerivation,
                            ExistingLine(FileLine("declaration.py", 1)),
                        ),
                    ),
                )
            )
        )
    )
    return str(path)


def test_registered_fork_sends_parent_problem_with_fork_actor(fork_bus, tmp_path, installed_runtime):
    comms, source, order = fork_bus
    store = comms.goals.todos
    parent = comms.registry.require("colleague")
    original = store.get("P40")
    store.apply(
        original.id,
        ReleaseTodo(
            original.revision,
            original.held().owner_identity,
            original.held(),
            StrikeReason(
                "The original holder explicitly releases its exact assignment before the new order."
            ),
        ),
    )
    body = document(tmp_path / "parent-problem.json", order, ("P40",))
    sent = command(comms, "order", "send", "worker", body, "--fork", "fork-one")
    assert sent.returncode == 0, sent.stderr
    fork = comms.registry.require("fork-one")
    saved = store.get("P40")
    assert saved.creator_identity == parent.incarnation
    assert store.owner_request(saved.request.require()).teammate == parent.incarnation
    assert saved.held().parent_identity == fork.incarnation
    assert saved.latest_message.actor == fork.incarnation
    assert fork.parent.named(parent.name)
    assert fork.goal.require().id != parent.goal.require().id
    # A reissue records Core itself, never reconstructs a departed assigner's authority.
    reissuer = ReissuedOrderGoalAction.for_todo(saved).assigner
    assert reissuer == CoreWatcherIncarnation.watcher()
    saved.require_maintainer(reissuer)
    with store.snapshot() as db:
        incoming_for(saved).require_free(
            db, saved.held().owner_identity, comms.registry.snapshot())
    ctx = TeamContext.read_root(comms.root).model_copy(
        update={"actor": ForkCaller(fork.name)}
    )
    frame = capture_frame(comms, ProgressRead())
    states = TeammateState.current(comms, frame)
    observed = TeamObservation(frame, (), states)
    asyncio.run(ObservedHeartbeat(observed).run(lambda: nullcontext(comms)))
    hud = ctx.call(CommsHudTool(thread=ctx.actor_name, full=True))
    assert hud.teammate == parent.incarnation
    assert [(unit.unit, tuple(order.problem for order in unit.orders)) for unit in hud.units if unit.orders] == [
        (saved.held().owner_identity, ("P40",))
    ]
    assert set(ctx.model_copy(deep=True).progress()) == {"P40"}
    assert ctx.held_orders() == (saved,)
    assert ctx.call(CommsTodoListTool(thread=ctx.actor_name)).todos == (saved,)
    load = ctx.call(CommsTeamLoadTool(thread=ctx.actor_name))
    assert load.load.owed == 1 and load.load.timers_up == 0 and load.load.unjudged == 0
    # Another fork of the same teammate corrects P40's order; worker keeps it under its goal.
    corrected = command(comms, "order", "send", "worker", body, "--fork", "fork-two")
    assert corrected.returncode == 0, corrected.stderr
    resent = store.get("P40")
    assert (resent.held().owner_identity, resent.held().generation) == (
        saved.held().owner_identity, saved.held().generation)
    saved = resent
    interim = tmp_path / "interim.txt"
    interim.write_text("The first review is complete; another check remains.")
    posted = command(comms, "order", "say", "#comms", str(interim), "--fork", "fork-one")
    assert posted.returncode == 0, posted.stderr
    assert comms.registry.status("fork-one").receiving_items(True)
    assert store.get("P40") == saved
    refused = command(comms, "order", "retire", "--as", "colleague")
    assert refused.returncode != 0 and "Only a teammate fork can retire" in refused.stderr
    retired = command(comms, "order", "retire", "--fork", "fork-one")
    assert retired.returncode == 0, retired.stderr
    assert not comms.registry.status("fork-one").receiving_items(True)
    assert store.get("P40") == saved
    # Ending an issuer changes neither holder occupancy nor holder consent.
    with store.snapshot() as db:
        incoming_for(saved).require_free(
            db, saved.held().owner_identity, comms.registry.snapshot())


def incoming_for(todo):
    """Occupancy depends on the incoming work group, not the previous issuer."""
    return IncomingWork(frozenset({todo.id}), frozenset({todo.order.checked().id}))


def edit_events(source, count, *, start=0):
    return tuple(
        ToolStartTranscript(
            position=position,
            tool_call_id=ToolCallId(f"parent-edit-{position}"),
            tool_name="edit",
            timestamp=time.time(),
            tool=ToolDeclaration.record(
                "edit",
                {
                    "path": str(source.checkout / "owner.py"),
                    "edits": [{"oldText": "", "newText": f"class ReviewedOwner{position}: pass"}],
                },
                call_id=ToolCallId(f"parent-edit-{position}"),
            ),
        )
        for position in range(start, start + count)
    )


def record_edits(comms, source, count, *, turn="parent-work", start=0):
    """One retained-holder transcript turn with ``count`` original edit calls."""
    actor = comms.registry.require("retained").incarnation
    ExternalTranscript(comms.root, actor).finish(
        turn_id=NativeTurnId(turn),
        item_id=NativeItemId(f"{turn}-edit"),
        events=edit_events(source, count, start=start),
    )


def test_fork_and_parent_judge_show_same_unjudged_edits(fork_bus):
    comms, source, order = fork_bus
    record_edits(comms, source, 1)
    own = command(comms, "judge", "show", "--as", "colleague")
    fork = command(comms, "judge", "show", "--fork", "review-fork")
    for result in (own, fork):
        assert result.returncode == 0, result.stderr
        assert result.stdout.splitlines()[-2:] == ["1 unjudged", "NO CHANGE show: thread_filter=all"]
        assert "parent-edit-0" in result.stdout


def test_unjudged_reminder_names_each_order_with_edits(fork_bus, monkeypatch: pytest.MonkeyPatch):
    comms, source, _ = fork_bus
    record_edits(comms, source, Unjudged.limit + 1)
    frame = capture_frame(comms, ProgressRead())

    def reject_full_turns(self: StoreRead, bound: TurnBound) -> tuple[TurnDigest, ...]:
        raise AssertionError("An external heartbeat count must use the original edit query, not full turns")

    monkeypatch.setattr(StoreRead, "turns", reject_full_turns)
    assert Unjudged.reason(comms, frame) == (
        f"{Unjudged.limit + 1} edits since each order's last head verdict: "
        f"retained P40 {Unjudged.limit + 1}")


def test_edits_under_a_merged_order_are_nobodys_review(
    fork_bus, monkeypatch: pytest.MonkeyPatch,
):
    """Overload, the HUD and the judge read one judgeable owner: a merged head gates nothing."""

    comms, source, _ = fork_bus
    record_edits(comms, source, 3)
    held = comms.goals.held_orders()
    holds = held.live
    open_order = {hold.todo.id: NoCommitProgress() for hold in holds}
    merged = {hold.todo.id: MergedProgress("a" * 40) for hold in holds}
    workplaces = EditWorkplaces.capture(
        comms.goals, comms.registry.snapshot(), held.holders, ProgressRead())
    reads = tuple(OrderEditCountRead.judgeable(
        comms.root, holds, open_order, workplaces))
    assert [read.read() for read in reads] == [3]
    retained = OrderEditCountReadings()
    retained.begin_pass()
    assert retained.read_all(reads) == {"P40": 3}
    retained.finish_pass()
    first, = retained.cuts.values()
    retained.begin_pass()
    assert retained.read_all(reads) == {"P40": 3}
    retained.finish_pass()
    second, = retained.cuts.values()
    assert second is first

    full_query = StoreRead.unjudged

    def reject_full_query(*_args, **_kwargs):
        raise AssertionError("An appended transcript must advance its retained source cut")

    monkeypatch.setattr(StoreRead, "unjudged", reject_full_query)
    reads = tuple(replace(
        read,
        thread=replace(read.thread, tags=read.thread.tags | {"changed-non-source-state"}),
    ) for read in reads)
    retained.begin_pass()
    assert retained.read_all(reads) == {"P40": 3}
    retained.finish_pass()
    reprojected, = retained.cuts.values()
    assert reprojected.source == second.source
    assert reprojected.reads == reads

    record_edits(comms, source, 1, turn="following-work", start=3)
    retained.begin_pass()
    assert retained.read_all(reads) == {"P40": 4}
    retained.finish_pass()
    refreshed, = retained.cuts.values()
    assert refreshed is not first

    monkeypatch.setattr(StoreRead, "unjudged", full_query)
    transcript = ExternalTranscript(comms.root, comms.registry.require("retained").incarnation)
    transcript.publish_page((
        FinishedItem(NativeTurnId("parent-work"), NativeItemId("parent-work-edit"), ()),
    ), EarlierPage("older"))
    with transcript.reading() as source_read:
        assert source_read.request_earlier(0)
    request, = transcript.requested_frames()
    transcript.prepend(
        EarlierItems.from_row(request),
        (FinishedItem(
            NativeTurnId("earlier-work"), NativeItemId("earlier-work-edit"),
            edit_events(source, 1, start=4),
        ),),
        NoEarlierPage(),
    )
    retained.begin_pass()
    assert retained.read_all(reads) == {"P40": 5}
    retained.finish_pass()
    assert tuple(OrderEditCountRead.judgeable(comms.root, holds, merged, workplaces)) == ()


@pytest.fixture
def edit_sources(fork_bus, tmp_path, configured_repository):
    """Two actual origins, a held Core-like source and its real allocated worktree."""
    comms, source, _ = fork_bus
    foreign = SourceRepository.create(tmp_path / "foreign", RepositoryName("example", "foreign"))
    configured_repository(comms, source, foreign)
    holder = comms.registry.require("retained")
    rule = StorageRule.load(comms.root)
    primary = rule.order_checkout(rule.roots_of(holder), "P40")
    primary.parent.mkdir(parents=True, exist_ok=True)
    source.git(source.checkout, "worktree", "add", "-q", "-b", "held-P40", str(primary))
    return comms, source, foreign, primary


def edit_workplaces(comms):
    snapshot = comms.registry.snapshot()
    held = HeldOrders.of(comms.goals.todos, snapshot)
    history = comms.goals.todos.board_history()
    return held.live, EditWorkplaces.capture(comms.goals, snapshot, held.holders, ProgressRead(history))


def save_edit_order(comms, todo):
    """Publish an actual retained order row, not a preselected workplace answer."""
    with comms.goals.todos.writing() as db:
        todo.upsert(db)


def another_edit_order(comms):
    """A saved multi-order state, supported for records predating one-unit/one-order."""
    original = comms.goals.todos.get("P40")
    colleague = comms.registry.require("colleague").incarnation
    return Todo.ordered(
        "P41", original.repo, "Independent second source change", colleague,
        Assignment.of(comms.registry.require("retained").incarnation, colleague, GoalId.mint()),
        RecordedEventTime(time.time() + 600),
        replace(original.order.checked(), id=OrderId.mint(),
                at=RecordedEventTime(time.time() + 10)), original.request.require(),
    )


def captured_edit_sources(comms, paths, session):
    """Original external tool starts and an actual Pi journal, with the same edit paths."""
    actor = comms.registry.require("retained").incarnation
    timestamp = time.time()
    stamp = datetime.fromtimestamp(timestamp, UTC).isoformat()
    calls = tuple((ToolCallId(f"source-edit-{i}"), {
        "path": str(path), "edits": [{"oldText": "", "newText": f"VALUE = {i}"}],
    }) for i, path in enumerate(paths))
    events = tuple(ToolStartTranscript(
        position=i, tool_call_id=identity, tool_name="edit", timestamp=timestamp,
        tool=ToolDeclaration.record("edit", arguments, call_id=identity),
    ) for i, (identity, arguments) in enumerate(calls))
    ExternalTranscript(comms.root, actor).finish(
        turn_id=NativeTurnId("source-work"), item_id=NativeItemId("source-work"), events=events)
    rows = (
        {"type": "session", "version": 3, "id": "source-work", "timestamp": stamp},
        {"type": "message", "id": "source-input", "timestamp": stamp,
         "message": {"role": "user", "content": [{"type": "text", "text": "Edit these sources"}]}},
        {"type": "message", "id": "source-tools", "parentId": "source-input", "timestamp": stamp,
         "message": {"role": "assistant", "content": [
             {"type": "toolCall", "id": identity, "name": "edit", "arguments": arguments}
             for identity, arguments in calls]}},
    )
    session.write_text("".join(json.dumps(row) + "\n" for row in rows))
    return calls


@pytest.mark.parametrize("execution", (NativeThread, ExternalThread))
def test_edit_membership_preserves_native_and_external_foreign_records(edit_sources, tmp_path, execution):
    comms, source, foreign, primary = edit_sources
    scratch = StorageRule.load(comms.root).roots_of(comms.registry.require("retained")).scratch
    paths = (primary / "owner.py", foreign.checkout / "owner.py", scratch / "comment.md",
             scratch / "plugin" / "introspection_trace.py", scratch / "typemap" / "probe.py",
             primary / "new_source.py", primary / "deleted_source.py")
    deleted = paths[-1]
    deleted.write_text("BEFORE = True\n")
    deleted.unlink()
    session = tmp_path / "original-native.jsonl"
    calls = captured_edit_sources(comms, paths, session)
    original_bytes = session.read_bytes()
    before = comms.goals.todos.get("P40")
    holds, workplaces = edit_workplaces(comms)
    hold, = holds
    holder = hold.holder.as_member(execution,
                     session_file=RegistrySessionLocation.from_path(session, comms.root))
    read = OrderEditsRead(
        comms.root, holder, TurnsSince(before.order.checked().at.recorded_at("An order")),
        before, workplaces[holder.incarnation])
    expected = {calls[index][0] for index in (0, 5, 6)}
    assert {edit.id for edit in read.read()} == expected
    count = OrderEditCountRead(read.root, holder, read.bound, before, read.workplaces)
    assert count.read() == len(expected)
    assert comms.goals.todos.get("P40") == before
    assert before.judged_calls == ()
    assert session.read_bytes() == original_bytes
    native = NativeTranscript(session)
    native_events = tuple(event for turn in native.turns(TurnsSince(0)) for event in turn.events)
    native_ids = {edit.id for event in native_events
                  for edit in event.edit_calls(holder.name, "P40", 0)}
    with ExternalTranscript(comms.root, holder.incarnation).reading() as external:
        external_ids = {edit.id for turn in external.turns(TurnsSince(0)) for event in turn.events
                        for edit in event.edit_calls(holder.name, "P40", 0)}
    assert native_ids == external_ids == {identity for identity, _ in calls}


@pytest.mark.parametrize("declare_companion", (
    pytest.param(lambda order, location: replace(
        order, scope=FixScope(FixShape(order.scope.shape.parents, (location,))),
        finding=UnlocatedProblemFinding()), id="scope-unlocated-finding"),
    pytest.param(lambda order, location: replace(
        order, finding=LocatedProblemFinding(location)), id="located-finding"),
))
def test_canonical_primary_companion_and_released_roots_take_precedence(edit_sources, declare_companion):
    comms, source, foreign, primary = edit_sources
    store = comms.goals.todos
    todo = store.get("P40")
    owner = comms.registry.require("retained")
    rule = StorageRule.load(comms.root)
    roots = rule.roots_of(owner)
    companion = rule.repository_checkout(roots, todo.id, foreign.github)
    foreign.git(foreign.checkout, "worktree", "add", "-q", "-b", "companion-P40", str(companion))
    # A qualified source declaration, not origin equality alone, authorizes the companion.
    location = FileLine("owner.py", 2, NamedRepository(foreign.github))
    save_edit_order(comms, replace(todo, order=declare_companion(todo.order, location)))
    released = another_edit_order(comms)
    save_edit_order(comms, released)
    released_path = rule.order_checkout(roots, released.id)
    source.git(source.checkout, "worktree", "add", "-q", "-b", "released-P41", str(released_path))
    store.apply(released.id, ReleaseTodo(
        released.revision, released.held().owner_identity, released.held(),
        StrikeReason("The independent order is released; its checkout must not spill.")))
    current = store.get("P40")
    save_edit_order(comms, replace(current, order=replace(
        current.order, check=replace(current.order.check, directory=released_path))))
    _, workplaces = edit_workplaces(comms)
    selected = workplaces[owner.incarnation]
    assert selected.problems_for(str(primary / "new.py")) == frozenset(("P40",))
    assert selected.problems_for(str(companion / "new.py")) == frozenset(("P40",))
    assert selected.problems_for(str(released_path / "new.py")) == frozenset()
    # A registered foreign repository in an undeclared companion allocation stays unowned.
    current = store.get("P40")
    save_edit_order(comms, replace(current, order=replace(
        current.order, scope=source.scope(), finding=UnlocatedProblemFinding())))
    _, workplaces = edit_workplaces(comms)
    assert workplaces[owner.incarnation].problems_for(str(companion / "new.py")) == frozenset()


def test_misleading_primary_allocation_refuses_foreign_origin(edit_sources):
    comms, source, foreign, _ = edit_sources
    another = another_edit_order(comms)
    save_edit_order(comms, another)
    holder = comms.registry.require("retained")
    rule = StorageRule.load(comms.root)
    misleading = rule.order_checkout(rule.roots_of(holder), another.id)
    foreign.git(foreign.checkout, "worktree", "add", "-q", "-b", "wrong-origin", str(misleading))
    _, workplaces = edit_workplaces(comms)
    assert workplaces[holder.incarnation].problems_for(str(misleading / "owner.py")) == frozenset()
    # P41's later timestamp never wins the ambiguous shared pre-PR source either.
    assert workplaces[holder.incarnation].problems_for(str(source.checkout / "owner.py")) == frozenset(("P40", "P41"))


def test_noncanonical_worktree_needs_qualified_link_not_matching_origin(edit_sources, tmp_path, github_cli):
    comms, source, _, _ = edit_sources
    holder = comms.registry.require("retained")
    linked = StorageRule.load(comms.root).roots_of(holder).scratch / "legacy-source"
    linked.parent.mkdir(parents=True, exist_ok=True)
    unrelated = tmp_path / "same-origin-no-link"
    source.git(source.checkout, "worktree", "add", "-q", "-b", "linked-repair", str(linked))
    source.git(source.checkout, "worktree", "add", "-q", "-b", "unlinked-work", str(unrelated))
    _, workplaces = edit_workplaces(comms)
    assert workplaces[holder.incarnation].problems_for(str(source.checkout / "new.py")) == frozenset(("P40",))
    assert workplaces[holder.incarnation].problems_for(str(linked / "new.py")) == frozenset()
    todo = comms.goals.todos.get("P40")
    row = DraftListedPullRequest(number=132, branch="linked-repair", head=source.main_commit,
                                 updated="2026-10-28T12:00:00Z", base="main", reviewable_times=())
    github_cli.put(source.github, row, body="P40 source ownership")
    save_edit_order(comms, replace(todo, order=replace(
        todo.order, pull_requests=(PullRequestLink(source.github, row.number),))))
    _, workplaces = edit_workplaces(comms)
    selected = workplaces[holder.incarnation]
    assert selected.problems_for(str(linked / "new.py")) == frozenset(("P40",))
    assert selected.problems_for(str(unrelated / "new.py")) == frozenset()
    assert selected.problems_for(str(source.checkout / "new.py")) == frozenset()
    # The explicit retained source may be a different clone: it will not occur in the
    # registered checkout's worktree list, but its own branch still has to match the PR.
    separate = tmp_path / "explicit-source-clone"
    source.git(tmp_path, "clone", "-q", str(source.remote_path), str(separate))
    source.git(separate, "checkout", "-q", "-b", "linked-repair")
    independent = SourceRepository.of(separate)
    assert independent.github == source.github
    pulls = PullRequests()
    registered_trees = pulls.worktrees(source)
    independent_trees = pulls.worktrees(independent)
    assert str(linked) in registered_trees["linked-repair"]
    assert str(separate) not in registered_trees["linked-repair"]
    assert str(separate) in independent_trees["linked-repair"]
    assert str(linked) not in independent_trees["linked-repair"]
    assert pulls.worktrees(source) is registered_trees
    assert pulls.worktrees(independent) is independent_trees
    alias = SourceRepository.of(separate / ".." / separate.name)
    assert alias.checkout != independent.checkout
    assert pulls.worktrees(alias) is independent_trees
    current = comms.goals.todos.get("P40")
    save_edit_order(comms, replace(current, order=replace(
        current.order, check=replace(current.order.check, directory=separate))))
    _, workplaces = edit_workplaces(comms)
    assert workplaces[holder.incarnation].problems_for(str(separate / "new.py")) == frozenset(("P40",))
    source.git(separate, "checkout", "-q", "-b", "wrong-branch")
    _, workplaces = edit_workplaces(comms)
    assert workplaces[holder.incarnation].problems_for(str(separate / "new.py")) == frozenset()


def test_ambiguous_pre_pr_work_never_picks_latest(edit_sources, tmp_path):
    comms, source, _, primary = edit_sources
    comms.registry.register(replace(comms.registry.require("retained"), worktree=Checkout(source.checkout)))
    save_edit_order(comms, another_edit_order(comms))
    session = tmp_path / "ambiguous.jsonl"
    calls = captured_edit_sources(comms, (source.checkout / "owner.py", primary / "new.py"), session)
    # One owned tree per teammate and repository: P41 reuses P40's allocated checkout, so
    # edits in either tree belong to two held orders and neither is picked for review.
    shown = command(comms, "judge", "show", "--as", "colleague")
    assert shown.returncode == 0, shown.stderr
    assert calls[0][0] not in shown.stdout and calls[1][0] not in shown.stdout
    assert shown.stdout.splitlines()[-2:] == ["0 unjudged", "NO CHANGE show: thread_filter=all"]
    assert all(not todo.judged_calls for todo in comms.goals.todos.board_history())


def test_missing_unknown_allocation_still_overrides_an_enclosing_source(edit_sources):
    comms, source, _, _ = edit_sources
    # A genuine source encloses the allocation base; no physical P999 checkout exists.
    # The source cannot swallow a historical/deleted allocation by generic containment.
    rule = replace(StorageRule.load(comms.root), checkout_base=source.checkout)
    StorageRule.path_in(comms.root).write_text(json.dumps(FieldCodec.encode(rule)))
    holder = comms.registry.require("retained")
    missing = rule.order_checkout(rule.roots_of(holder), "P999")
    assert not missing.exists()
    _, workplaces = edit_workplaces(comms)
    selected = workplaces[holder.incarnation]
    assert selected.problems_for(str(source.checkout / "ordinary.py")) == frozenset(("P40",))
    assert selected.problems_for(str(missing / "old.py")) == frozenset()


def test_symlink_aliases_and_foreign_escapes_cannot_mint_membership(edit_sources, tmp_path):
    comms, source, foreign, primary = edit_sources
    alias = tmp_path / "alias"
    alias.symlink_to(primary, target_is_directory=True)
    escape = primary / "foreign.py"
    escape.symlink_to(foreign.checkout / "owner.py")
    holder = comms.registry.require("retained")
    _, workplaces = edit_workplaces(comms)
    selected = workplaces[holder.incarnation]
    assert selected.problems_for(str(alias / "owner.py")) == frozenset()
    assert selected.problems_for(str(escape)) == frozenset()


def test_open_holder_consumers_agree_on_one_assignment(fork_bus):
    comms, source, order = fork_bus
    store = comms.goals.todos
    todo = store.get("P40")
    owner = comms.registry.require("retained").incarnation
    assert store.holds_pending(owner)
    assert store.for_goal(owner, todo.held().generation) == (todo,)
    assert store.held_by(owner) == (todo,)
    other_birth = RecordedThreadIncarnation(owner.name, owner.wire_birth + 1)
    assert not store.holds_pending(other_birth)
    assert store.for_goal(other_birth, todo.held().generation) == ()
    snapshot = comms.registry.snapshot()
    incoming = incoming_for(todo)
    with store.snapshot() as db:
        incoming.require_free(db, other_birth, snapshot)
        incoming.require_free(db, owner, snapshot)


def test_a_sibling_fork_assigns_a_holder_whose_order_waits_on_install(fork_bus):
    """Merged work waits only on its run, so its holder is free for any assigner."""
    comms, source, order = fork_bus
    store = comms.goals.todos
    todo = store.get("P40")
    owner = todo.held().owner_identity
    from agent_comms.registry.agent_settings import AgentSettings
    from agent_comms.registry.agent_settings_wire import GlobalSettingsScope
    AgentSettings.at(comms.root).update_scope(GlobalSettingsScope(), {"team_board.allow_parallel_orders": False})
    incoming = IncomingWork(frozenset({"P41"}), frozenset({OrderId.mint()}))
    with store.snapshot() as db, pytest.raises(TodoError, match="already holds orders"):
        incoming.require_free(db, owner, comms.registry.snapshot())
    with store.writing() as db:
        replace(todo, order=todo.order.merged("0" * 40), revision=todo.revision + 1).upsert(db)
    assert not store.get("P40").order.occupies_holder()
    with store.snapshot() as db:
        incoming.require_free(db, owner, comms.registry.snapshot())


def test_a_value_error_refusal_prints_instead_of_a_traceback(fork_bus):
    """The team CLI fails on the comms CLI's one failure set."""
    comms, _, _ = fork_bus
    refused = command(comms, "order", "done", "retained", "P40", "--as", "colleague")
    assert refused.returncode == 1
    assert refused.stderr.startswith("Refused: P40 has no merged pull request"), refused.stderr


def test_two_teammates_allocate_distinct_global_problem_ids(fork_bus, tmp_path):
    comms, source, order = fork_bus

    def assign(pair):
        name, holder = pair
        body = document(tmp_path / f"{name}.json", replace(order, id=OrderId.mint()))
        return process_command(
            comms, "order", "problem", body, "--to", holder, "--where", "owner.py:2", "--fork", name
        )

    with ThreadPoolExecutor(max_workers=2) as commands:
        results = tuple(commands.map(assign, (("fork-a", "worker"), ("fork-b", "other"))))
    assert all(result.returncode == 0 for result in results), [result.stderr for result in results]
    todos = tuple(
        todo
        for todo in comms.goals.todos.held_orders()
        if todo.id != "P40"
    )
    assert {todo.id for todo in todos} == {"P41", "P42"}
    assert {todo.creator for todo in todos} == {"colleague"}
    assert {todo.held().parent for todo in todos} == {"fork-a", "fork-b"}


def test_two_teammates_cannot_assign_the_same_holder_concurrently(fork_bus, tmp_path):
    comms, source, order = fork_bus

    def assign(name):
        body = document(tmp_path / f"{name}.json", replace(order, id=OrderId.mint()))
        return process_command(
            comms,
            "order",
            "problem",
            body,
            "--to",
            "worker",
            "--where",
            "owner.py:2",
            "--fork",
            name,
        )

    with ThreadPoolExecutor(max_workers=2) as commands:
        results = tuple(commands.map(assign, ("fork-a", "fork-b")))
    assert sum(result.returncode == 0 for result in results) == 1, [r.stderr for r in results]
    held = tuple(
        todo
        for todo in comms.goals.todos.held_orders()
        if todo.id != "P40"
    )
    assert len(held) == 1 and held[0].holder == "worker"
    loser = next(name for name, result in zip(("fork-a", "fork-b"), results) if result.returncode)
    refused = next(result for result in results if result.returncode)
    # The winner's order gave worker its goal; the loser is not that goal's owner (#3824).
    assert consent_refused(comms, loser) in refused.stderr
    assert "Traceback" not in refused.stderr, refused.stderr


def consent_refused(comms, actor):
    """The refusal an actor meets assigning work to worker while another's order owns its goal."""
    return str(GoalConsentRequired(comms.registry.require("worker"),
                                   comms.registry.require(actor).incarnation))


def occupied(holder, todo):
    """The busy-holder refusal for other work, up to its idle-teammate hint."""
    return (f"{holder} already holds orders {todo.id} (assigned by {todo.held().parent}); "
            "running teammates holding no order:")


def open_problem(comms, source, order, pid, owner):
    """A problem the colleague ordered to ``owner`` under its own order."""
    colleague = comms.registry.require("colleague")
    return comms.goals.todos.create(
        pid, source.github, f"Repair {pid}", creator=colleague, assigner=colleague.incarnation,
        owner=comms.registry.require(owner), generation=GoalId.mint(),
        review_at=RecordedEventTime(time.time() + 600), order=replace(order, id=OrderId.mint()),
        request=comms.goals.todos.get("P40").request.require(),
    )


def released(comms, todo):
    """The problem with no holder, as Core's release leaves it."""
    return comms.goals.todos.apply(todo.id, ReleaseTodo(
        todo.revision, todo.held().owner_identity, todo.held(),
        StrikeReason("The holder releases this problem so another order can name it.")))


def test_a_second_fork_assignment_is_refused_without_the_goal_owners_consent(fork_bus, tmp_path):
    comms, source, order = fork_bus
    first, second = (command(comms, "order", "problem",
                             document(tmp_path / f"{name}.json", replace(order, id=OrderId.mint())),
                             "--to", "worker", "--where", "owner.py:2", "--fork", name)
                     for name in ("fork-a", "fork-b"))
    assert first.returncode == 0, first.stderr
    held, = (todo for todo in comms.goals.todos.held_orders() if todo.holder == "worker")
    assert second.returncode != 0 and consent_refused(comms, "fork-b") in second.stderr


@pytest.mark.parametrize("held_first", (True, False))
def test_one_order_takes_a_new_problem_and_one_the_holder_holds_in_either_order(
    fork_bus, tmp_path, held_first,
):
    """A group member the holder still holds under an older order is part of this order,
    not other work, and every member is written by the one send."""
    comms, source, order = fork_bus
    store = comms.goals.todos
    fresh = released(comms, store.get("P40"))
    held = open_problem(comms, source, order, "P41", "worker")
    group = (held.id, fresh.id) if held_first else (fresh.id, held.id)
    sent = replace(order, id=OrderId.mint())
    worker = comms.registry.require("worker")
    revisions = {todo.id: todo.revision for todo in (held, fresh)}
    comms.goals.update_goal(worker.name, OrderGoalAction(
        problem=group[0], expected_revision=revisions[group[0]],
        together=(ExpectedProblem(group[1], revisions[group[1]]),),
        assigner=worker.acting_identity, request=held.request.require(), review_at=RecordedEventTime(time.time() + 600),
        order=sent))
    for pid in group:
        todo = store.get(pid)
        assert todo.holder == "worker" and todo.order.checked().id == sent.id
    goal = comms.registry.require("worker").goal.require()
    assert {todo.id for todo in store.for_goal(
        comms.registry.require("worker").incarnation, goal.id)} == set(group)


def test_unrelated_held_work_refuses_the_same_assigner(fork_bus, tmp_path):
    comms, source, order = fork_bus
    store = comms.goals.todos
    released(comms, store.get("P40"))
    open_problem(comms, source, order, "P41", "worker")
    from agent_comms.registry.agent_settings import AgentSettings
    from agent_comms.registry.agent_settings_wire import GlobalSettingsScope
    AgentSettings.at(comms.root).update_scope(GlobalSettingsScope(), {"team_board.allow_parallel_orders": False})
    fresh, held = store.get("P40"), store.get("P41")
    goal = comms.registry.require("worker").goal
    refused = command(comms, "order", "send", "worker",
                      document(tmp_path / "other.json", replace(order, id=OrderId.mint()),
                               (fresh.id,)), "--as", "colleague")
    assert refused.returncode != 0 and occupied("worker", held) in refused.stderr
    assert (store.get(fresh.id), store.get(held.id)) == (fresh, held)
    assert comms.registry.require("worker").goal == goal


def test_an_unapproved_holder_change_refuses_the_whole_group(fork_bus, tmp_path):
    """A maintainer is not the holder: its refusal writes none of the group."""
    comms, source, order = fork_bus
    store = comms.goals.todos
    first = released(comms, store.get("P40"))
    sent = command(comms, "order", "send", "worker",
                   document(tmp_path / "first.json", replace(order, id=OrderId.mint()),
                            (first.id,)), "--fork", "fork-one")
    assert sent.returncode == 0, sent.stderr
    released(comms, open_problem(comms, source, order, "P41", "other"))
    held, other = store.get(first.id), store.get("P41")
    refused = command(comms, "order", "send", "worker",
                      document(tmp_path / "group.json", replace(order, id=OrderId.mint()),
                               (other.id, held.id)), "--fork", "fork-two")
    assert refused.returncode != 0
    assert "cannot assign new work without that goal owner's approval" in refused.stderr
    assert (store.get(held.id), store.get(other.id)) == (held, other)


def test_a_stale_later_member_rolls_back_the_written_first_member(fork_bus, tmp_path):
    """The first member passes and is written before a later member's stale revision refuses:
    the one Todo transaction and the goal update roll back together, so nothing changes."""
    comms, source, order = fork_bus
    store = comms.goals.todos
    first = released(comms, store.get("P40"))
    stale = released(comms, open_problem(comms, source, order, "P41", "other"))
    colleague = comms.registry.require("colleague")
    goal = comms.registry.require("worker").goal
    with pytest.raises(TodoConflict):
        comms.goals.update_goal("worker", OrderGoalAction(
            problem=first.id, expected_revision=first.revision,
            together=(ExpectedProblem(stale.id, stale.revision - 1),),
            assigner=colleague.incarnation, request=first.request.require(), review_at=RecordedEventTime(time.time() + 600),
            order=replace(order, id=OrderId.mint())))
    assert (store.get(first.id), store.get(stale.id)) == (first, stale)
    assert comms.registry.require("worker").goal == goal


def test_retained_schema_is_carried_under_maintenance_before_runtime_writes(fork_bus):
    """Only the installer carries missing objects and declared earlier names;
    runtime writes refuse a changed schema and resume after that carry."""
    comms, source, order = fork_bus
    store = comms.goals.todos
    retained = store.get("P40")
    with store.writing() as db:
        db.execute(f'DROP TABLE "{ProblemAllocation.declared_name}"')
        db.execute(f'DROP INDEX "{Todo.unit_index.name(Todo)}"')
        db.execute(f'DROP INDEX "{Todo.problem_index.name(Todo)}"')
    with pytest.raises(RelationViolationError, match=HeldBusFile.carry_verb):
        store.allocate_problem()
    barrier = MaintenanceBarrier(comms.registry.store.path)
    hold = barrier.begin(MaintenanceOperator.current())
    with hold.holding():
        assert store.reconcile_at(store.path)
    barrier.clear(hold)
    assert store.allocate_problem() == "P41"
    assert store.get("P40") == retained
    with store.writing() as db:
        db.execute(f'ALTER TABLE "{ProblemAllocation.declared_name}" RENAME TO problem_number')
        db.execute(f'DROP INDEX "{Todo.problem_index.name(Todo)}"')
    with pytest.raises(RelationViolationError, match=HeldBusFile.carry_verb):
        store.allocate_problem()
    hold = barrier.begin(MaintenanceOperator.current())
    with hold.holding():
        assert store.reconcile_at(store.path)
    barrier.clear(hold)
    assert store.allocate_problem() == "P42"
    with store.snapshot() as db:
        assert [row.number for row in ProblemAllocation.select(db)] == [41, 42]
    assert store.get("P40") == retained


def test_created_ids_live_only_on_todos_and_allocation_uses_numeric_index(fork_bus):
    created_goal_id = GoalId.mint()
    direct_goal_id = GoalId.mint()
    comms, source, order = fork_bus
    store = comms.goals.todos
    colleague = comms.registry.require("colleague")
    retained = store.get("P40")
    issued = store.allocate_problem()
    assert issued == "P41"
    created = store.create(
        issued,
        source.github,
        "Create a real problem",
        creator=colleague,
        assigner=colleague.incarnation,
        owner=comms.registry.require("other"),
        generation=created_goal_id,
        request=retained.request.require(),
        review_at=retained.review_at,
        order=order,
    )
    with store.snapshot() as db:
        assert ProblemAllocation.select(db) == []
    # Direct creation must affect allocation without copying its key into the allocator.
    store.create(
        "P120",
        source.github,
        "Exercise numeric ordering",
        creator=colleague,
        assigner=colleague.incarnation,
        owner=comms.registry.require("worker"),
        generation=direct_goal_id,
        request=retained.request.require(),
        review_at=retained.review_at,
        order=replace(order, id=OrderId.mint()),
    )
    assert store.allocate_problem() == "P121"
    with store.snapshot() as db:
        assert [row.number for row in ProblemAllocation.select(db)] == [121]
    assert store.get(issued) == created


def test_malformed_problem_ids_are_refused_without_writes(fork_bus):
    comms, source, order = fork_bus
    store = comms.goals.todos
    retained = store.get("P40")
    for text in ("P0", "X1", "broken", "1", "P01", "P-1", "P+1", "P١", "P1.0"):
        assert not ProblemNumber.accepts(text)
        with store.writing() as db, pytest.raises(TodoError) as refused:
            ProblemAllocation.reserve(db, text)
        assert text in str(refused.value)
    with store.snapshot() as db:
        assert ProblemAllocation.select(db) == []
    assert store.list(source.github) == (retained,)


def test_fork_superseded_verdict_reads_its_teammates_orders(fork_bus):
    worker_goal_id = GoalId.mint()
    comms, source, order = fork_bus
    store = comms.goals.todos
    colleague = comms.registry.require("colleague")
    store.create(
        "P41",
        source.github,
        "Replacing parent problem",
        creator=colleague,
        owner=comms.registry.require("worker"),
        assigner=colleague.incarnation,
        generation=worker_goal_id,
        review_at=RecordedEventTime(time.time() + 600),
        order=replace(order, id=OrderId.mint()),
        request=store.get("P40").request.require(),
    )
    comms.registry.register_child("fork-one", "colleague", ForkThread, comms.goals)
    actor = ForkCaller("fork-one").identity(comms)
    current = store.get("P40")
    verdict = SupersededVerdict(
        expected_revision=current.revision,
        actor=actor,
        previous=current.held(),
        tool_call_id=ToolCallId("retained-edit"),
        replacement="P41",
        reason="The replacing order moved this edit to another teammate.",
    )
    assert verdict.prepare(comms.goals, current) == verdict
    unknown = replace(verdict, replacement="P99")
    with pytest.raises(ValueError, match="not held for this teammate"):
        unknown.prepare(comms.goals, current)


@pytest.fixture
def subagent_bridge(durable_home: Path, fork_bus: tuple[Comms, SourceRepository, PendingProblemOrder],
                    tmp_path: Path) -> Iterator[ClaudeBridge]:
    """Own a real binding; a shell wrapper must not hide a resident callback's wrong bus."""
    with resident_session(fork_bus[0], tmp_path / "state", "colleague", "colleague-session") as bridge:
        yield bridge


@pytest.fixture
def subagent_hook(subagent_bridge: ClaudeBridge, tmp_path: Path) -> tuple[Comms, partial[str]]:
    return subagent_bridge.comms, partial(
        resident_stdout, subagent_bridge, transcript=tmp_path / "colleague-session.jsonl",
        agent_id="a1", agent_type="general-purpose")


def test_a_subagent_start_registers_its_fork_and_a_resume_reuses_the_archived_thread(
        subagent_hook, tmp_path):
    comms, run = subagent_hook
    told = json.loads(run(SubagentStartRequest))["hookSpecificOutput"]
    assert "Arm your inbox now: run `agent-comms-claude-bridge watch --fork claude-a1`" in told["additionalContext"]
    fork = comms.registry.require("claude-a1")
    assert fork.parent.named("colleague") and comms.registry.status("claude-a1").receiving_items(True)
    assert comms.agents.activity.current(fork.name).state is ActivityState.THINKING
    assert run(ReadGateRequest, tool_name="Bash", tool_input={"command": "pwd"}) == ""
    activity = comms.agents.activity.current(fork.name)
    assert (activity.state, activity.detail) == (ActivityState.WORKING, "Bash")
    found = tmp_path / "found.txt"
    found.write_text("The fork recorded its finding.")
    assert command(comms, "order", "say", "#comms", str(found), "--fork", "claude-a1").returncode == 0
    assert run(SubagentStopRequest, stop_hook_active=False) == ""
    assert comms.agents.activity.current(fork.name).state is ActivityState.IDLE
    run(SubagentStartRequest)
    assert comms.registry.require("claude-a1").incarnation == fork.incarnation
    assert comms.registry.status("claude-a1").receiving_items(True)


def test_a_hook_registered_fork_stays_its_sessions_child_under_another_recorded_team(
        subagent_hook, tmp_path):
    """The bus records colleague as the team colleague; a fork the hook registered under a peer colleague's
    session acts through a team verb and stays that peer's child."""
    comms, _ = subagent_hook
    comms.registry.declare(ExternalThread("peer", frozenset({"comms", TeammatesTag.declared_name}),
                                  comms.registry.require("colleague").worktree,
                                  model=DeclaredModel("anthropic/claude-opus-4-6")))
    # A bound session answers its hooks only through its own resident bridge.
    with resident_session(comms, tmp_path / "peer-state", "peer", "peer-session") as peer:
        resident_stdout(peer, SubagentStartRequest, tmp_path / "peer.jsonl",
                        agent_id="a2", agent_type="general-purpose")
    found = tmp_path / "found.txt"
    found.write_text("The fork recorded its finding.")
    said = command(comms, "order", "say", "#comms", str(found), "--fork", "claude-a2")
    assert said.returncode == 0, said.stderr
    assert comms.registry.require("claude-a2").parent.named("peer")


def test_a_subagent_stop_is_refused_until_its_fork_records_then_archives_it(
        subagent_hook, tmp_path):
    comms, run = subagent_hook
    run(SubagentStartRequest)
    assert json.loads(run(SubagentStopRequest, stop_hook_active=False))["decision"] == "block"
    assert comms.registry.status("claude-a1").receiving_items(True)
    found = tmp_path / "found.txt"
    found.write_text("The fork recorded its finding.")
    assert command(comms, "order", "say", "#comms", str(found), "--fork", "claude-a1").returncode == 0
    assert run(SubagentStopRequest, stop_hook_active=False) == ""
    assert isinstance(comms.registry.status("claude-a1"), ArchivedThreadStatus)


def test_a_sent_back_stop_ends_a_fork_that_recorded_nothing_and_reports_it_missing(subagent_hook):
    """Claude Code ends the fork on the stop after a send-back; it must not stay subscribed."""
    comms, run = subagent_hook
    run(SubagentStartRequest)
    assert json.loads(run(SubagentStopRequest, stop_hook_active=False))["decision"] == "block"
    assert run(SubagentStopRequest, stop_hook_active=True) == ""
    assert isinstance(comms.registry.status("claude-a1"), ArchivedThreadStatus)
    report, = latest_addressed(comms.bus.bus, frozenset({"claude-a1"}), frozenset({"colleague"}))
    assert "stopped without recording what it found" in report.body


def test_a_team_session_end_ends_each_subagent_core_still_has(subagent_hook, subagent_bridge, tmp_path):
    """A subagent killed without a SubagentStop ends with its session, once."""
    comms, run = subagent_hook
    run(SubagentStartRequest)
    subagents = tmp_path / "colleague-session" / "subagents"
    subagents.mkdir(parents=True)
    for agent in ("a1", "never-joined"):
        (subagents / f"agent-{agent}.jsonl").write_text("")
    session = SessionSubagents.decode({
        "session_id": "colleague-session", "hook_event_name": "SessionEnd",
        "transcript_path": str(tmp_path / "colleague-session.jsonl")})
    for _ in range(2):
        assert session.end_subagents(comms, subagent_bridge.binding) is None
        assert isinstance(comms.registry.status("claude-a1"), ArchivedThreadStatus)
    assert "claude-never-joined" not in comms.registry
    report, = latest_addressed(comms.bus.bus, frozenset({"claude-a1"}), frozenset({"colleague"}))
    assert "its work is missing" in report.body


def test_an_unbound_subagent_has_no_bus_to_join(
        durable_home: Path, fork_bus: tuple[Comms, SourceRepository, PendingProblemOrder],
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]):
    record = {"session_id": "unit", "hook_event_name": "SubagentStart",
              "transcript_path": str(tmp_path / "unit.jsonl"),
              "agent_id": "a2", "agent_type": "Explore"}
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(record)))
    forks.SubagentStartProgram.main()
    assert capsys.readouterr().out == ""
    assert not fork_bus[0].registry.snapshot().children("worker")


def test_an_untagged_peers_sdk_children_keep_real_ids_and_parent_delegation(
        durable_home: Path, fork_bus: tuple[Comms, SourceRepository, PendingProblemOrder], tmp_path: Path):
    """The resident SDK child contract is identical for an untagged independent parent."""
    comms = fork_bus[0]
    transcript = tmp_path / "unit.jsonl"
    with resident_session(comms, tmp_path / "state", "worker", "unit") as bridge:
        run = partial(resident_stdout, bridge, transcript=transcript,
                      agent_type="Explore", stop_hook_active=False)
        for agent in ("a2", "a3"):
            told = json.loads(run(SubagentStartRequest, agent_id=agent))["hookSpecificOutput"]
            assert f"--fork claude-{agent}" in told["additionalContext"]
            child = comms.registry.require_member(f"claude-{agent}", ForkThread)
            assert child.parent.named("worker")
            assert comms.registry.status(child.name).receiving_items(True)
        assert run(ReadGateRequest, agent_id="a2", tool_name="Read",
                   tool_input={"file_path": str(transcript)}) == ""
        activity = comms.agents.activity.current("claude-a2")
        assert (activity.state, activity.detail) == (ActivityState.WORKING, "Read")
        comms.agents.activity.emit(replace(activity, timestamp=1.))
        snapshot = comms.registry.snapshot()
        assert comms.agents.activity_of("claude-a2", snapshot=snapshot).state is ActivityState.WORKING
        assert json.loads(run(SubagentStopRequest, agent_id="a2"))["decision"] == "block"
        assert run(SubagentStopRequest, agent_id="a2", stop_hook_active=True) == ""
        assert isinstance(comms.registry.status("claude-a2"), ArchivedThreadStatus)
        assert comms.registry.status("claude-a3").receiving_items(True)
        subagents = transcript.with_suffix("") / "subagents"
        subagents.mkdir(parents=True)
        for agent in ("a2", "a3"):
            (subagents / f"agent-{agent}.jsonl").write_text("")
        session = SessionSubagents.decode({
            "session_id": "unit", "hook_event_name": "SessionEnd", "transcript_path": str(transcript)})
        assert session.end_subagents(comms, bridge.binding) is None
        assert isinstance(comms.registry.status("claude-a3"), ArchivedThreadStatus)


def test_a_bound_subagent_stop_without_a_start_is_an_intentional_failure(
        durable_home: Path, fork_bus: tuple[Comms, SourceRepository, PendingProblemOrder], tmp_path: Path):
    comms = fork_bus[0]
    with resident_session(comms, tmp_path / "state", "worker", "unit") as bridge:
        result = resident_hook(
            bridge, SubagentStopRequest, tmp_path / "unit.jsonl",
            agent_id="never-started", agent_type="Explore", stop_hook_active=False)
        assert result.status == 1
        assert result.stdout == ""
        assert "never-started" in result.stderr
        assert not comms.registry.snapshot().children("worker")


def subagent_records(agent: str, answer: str) -> str:
    """A subagent's transcript as Claude Code writes it: its task, then its answer."""
    return "".join(json.dumps(record) + "\n" for record in (
        {"type": "user", "uuid": str(uuid.uuid4()), "timestamp": "2026-12-02T01:00:00Z",
         "sessionId": "colleague-session", "isSidechain": True, "agentId": agent,
         "message": {"role": "user", "content": "Find the owner of subagent forks."}},
        {"type": "assistant", "uuid": str(uuid.uuid4()), "timestamp": "2026-12-02T01:00:01Z",
         "sessionId": "colleague-session", "isSidechain": True, "agentId": agent,
         "message": {"role": "assistant", "stop_reason": "end_turn",
                     "content": [{"type": "text", "text": answer}]}}))


def subagent_meta(*, finished: bool) -> str:
    return json.dumps({"agentType": "Explore", "description": "Find the fork owner",
                       "toolUseId": "toolu_launch", "requestShape": "background", "spawnDepth": 1,
                       **({"finished": True} if finished else {})})


def subagent_calling(agent: str) -> str:
    """A subagent transcript whose newest record is a tool call it is still waiting on."""
    return json.dumps(
        {"type": "assistant", "uuid": str(uuid.uuid4()), "timestamp": "2026-12-02T01:00:01Z",
         "sessionId": "colleague-session", "isSidechain": True, "agentId": agent,
         "message": {"role": "assistant", "content": [
             {"type": "tool_use", "id": f"toolu_{agent}_call", "name": "Bash",
              "input": {"command": "sleep 600"}}]}}) + "\n"


def subagent_interrupted(agent: str) -> str:
    """A subagent transcript Claude Code ended with an interruption."""
    return json.dumps(
        {"type": "user", "uuid": str(uuid.uuid4()), "timestamp": "2026-12-02T01:00:02Z",
         "sessionId": "colleague-session", "isSidechain": True, "agentId": agent,
         "promptId": f"{agent}-prompt",
         "message": {"role": "user", "content": [
             {"type": "text", "text": "[Request interrupted by user for tool use]"}]}}) + "\n"


STOPPED_NOTE = ("A task-notification fires each time this agent stops with no live background"
                " children of its own. The user can send it another message and resume it, so the"
                " same task-id may notify more than once.")
WAITING_NOTE = ("This agent stopped with background work of its own still running. It may resume"
                " on its own when that work completes or reports, and the same task-id notifies"
                " again if it does; the result below may be interim.")


def session_stop_notice(agent: str, status: str, note: str = STOPPED_NOTE, *, after: float = 1,
                        tool_use: str = "toolu_resumed") -> str:
    """The task notification Claude Code writes into the session each time a background agent
    ends a turn, just after the agent's last transcript record, as the prompt it opens: its
    task is the agent's id, and its tool call is whichever call last started or resumed the
    agent (here a SendMessage resume, not the Agent call in the meta)."""
    stamp = datetime.fromtimestamp(time.time() + after, UTC).isoformat().replace("+00:00", "Z")
    text = (f"<task-notification>\n<task-id>{agent}</task-id>\n<tool-use-id>{tool_use}</tool-use-id>\n"
            f"<output-file>/tmp/tasks/{agent}.output</output-file>\n<status>{status}</status>\n"
            f"<summary>Agent \"Find the fork owner\" stopped</summary>\n<note>{note}</note>\n"
            "<result>Interim result.</result>\n</task-notification>")
    return json.dumps(
        {"parentUuid": str(uuid.uuid4()), "isSidechain": False, "promptId": str(uuid.uuid4()),
         "type": "user", "uuid": str(uuid.uuid4()), "timestamp": stamp,
         "sessionId": "colleague-session", "message": {"role": "user", "content": text},
         "origin": {"kind": "task-notification", "producer": "session-task"}}) + "\n"


def recently() -> str:
    """A record's time a moment ago, as a subagent writing now would stamp it."""
    return datetime.fromtimestamp(time.time() - 0.5, UTC).isoformat().replace("+00:00", "Z")


async def until(condition) -> None:
    async with asyncio.timeout(20):
        while not await asyncio.to_thread(condition):
            await asyncio.sleep(0.05)


def test_a_background_subagents_transcript_starts_publishes_and_retires_its_fork(
        subagent_hook, subagent_bridge, tmp_path, monkeypatch):
    """Claude Code raises no hook for a background subagent: its transcript beside the session's
    starts its fork, its records are the fork's transcript, and its finished meta archives it.
    A hook event for the same subagent joins the same fork, never a second one."""
    comms, run = subagent_hook
    session = tmp_path / "colleague-session.jsonl"
    session.write_text("")
    subagents = session.with_suffix("") / "subagents"
    subagents.mkdir(parents=True)
    subagent_bridge.options = replace(subagent_bridge.options, operation=Serve(
        owner=ProcessIdentity.current(), transcript=session))
    joined: list[str] = []
    join = ForkCaller.join
    monkeypatch.setattr(ForkCaller, "join", lambda self, comms, parent: (
        joined.append(parent), join(self, comms, parent)))

    def working() -> bool:
        return "claude-b1" in comms.registry and comms.registry.status("claude-b1").receiving_items(True)

    def published() -> bool:
        return "The owner is ForkCaller." in repr(
            comms.transcripts.external("claude-b1").turns(LastTurns(10)))

    async def scenario() -> None:
        bridge = asyncio.create_task(subagent_bridge.publish_transcript())
        try:
            (subagents / "agent-b1.jsonl").write_text(subagent_calling("b1"))
            (subagents / "agent-b1.meta.json").write_text(subagent_meta(finished=False))
            await until(working)
            fork = comms.registry.require_member("claude-b1", ForkThread)
            assert fork.parent.named("colleague")
            await asyncio.to_thread(run, SubagentStartRequest, agent_id="b1")
            await asyncio.to_thread(run, ReadGateRequest, agent_id="b1", tool_name="Bash",
                                    tool_input={"command": "pwd"})
            assert joined == ["colleague"]
            with (subagents / "agent-b1.jsonl").open("a") as transcript:
                transcript.write(subagent_records("b1", "The owner is ForkCaller."))
            (subagents / "agent-b1.meta.json").write_text(subagent_meta(finished=True))
            await until(lambda: isinstance(comms.registry.status("claude-b1"), ArchivedThreadStatus))
            assert published()
        finally:
            bridge.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await bridge

    asyncio.run(scenario())
    # Its answer is recorded, as Claude Code handed it over; no report says its work is missing.
    assert [message.body for message in latest_addressed(comms.bus.bus, 
        frozenset({"claude-b1"}), frozenset({"colleague"}))] == ["The owner is ForkCaller."]


def test_a_fork_whose_subagent_finished_unfollowed_is_archived_when_the_bridge_starts(
        subagent_hook, subagent_bridge, tmp_path):
    """A fork a hook joined, whose meta reported it finished while no bridge followed it, is
    archived once the bridge reads the directory; a finished subagent with no fork stays off."""
    comms, run = subagent_hook
    session = tmp_path / "colleague-session.jsonl"
    session.write_text("")
    subagents = session.with_suffix("") / "subagents"
    subagents.mkdir(parents=True)
    run(SubagentStartRequest, agent_id="b5")
    for agent in ("b5", "b6"):
        (subagents / f"agent-{agent}.jsonl").write_text(subagent_records(agent, "Done."))
        (subagents / f"agent-{agent}.meta.json").write_text(subagent_meta(finished=True))

    async def scenario() -> None:
        follow = asyncio.create_task(
            SubagentDirectory.of_session(subagent_bridge, session).follow())
        try:
            await until(lambda: isinstance(comms.registry.status("claude-b5"), ArchivedThreadStatus))
        finally:
            follow.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await follow

    asyncio.run(scenario())
    assert "claude-b6" not in comms.registry


def test_a_subagent_the_session_or_its_own_transcript_reports_stopped_never_becomes_a_fork(
        subagent_bridge, tmp_path):
    """An unfinished meta is not enough: a subagent killed while it waited on a call has its stop
    in the session's transcript, and one interrupted with the session ends its own transcript.
    Neither is registered; a subagent still waiting on its call is, until the session reports it
    stopped."""
    comms = subagent_bridge.comms
    session = tmp_path / "colleague-session.jsonl"
    subagents = session.with_suffix("") / "subagents"
    subagents.mkdir(parents=True)
    for agent, transcript in (("b7", subagent_calling("b7")), ("b8", subagent_interrupted("b8")),
                              ("b9", subagent_calling("b9"))):
        (subagents / f"agent-{agent}.jsonl").write_text(transcript)
        (subagents / f"agent-{agent}.meta.json").write_text(
            subagent_meta(finished=False))
    session.write_text(session_stop_notice("b7", "killed"))

    async def scenario() -> None:
        follow = asyncio.create_task(
            SubagentDirectory.of_session(subagent_bridge, session).follow())
        try:
            await until(lambda: "claude-b9" in comms.registry)
            with session.open("a") as written:
                written.write(session_stop_notice("b9", "stopped"))
            await until(lambda: isinstance(comms.registry.status("claude-b9"), ArchivedThreadStatus))
        finally:
            follow.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await follow

    asyncio.run(scenario())
    assert "claude-b7" not in comms.registry and "claude-b8" not in comms.registry


def subagent_line(agent: str, stamp: str, **record) -> str:
    return json.dumps({"uuid": str(uuid.uuid4()), "timestamp": stamp, "sessionId": "colleague-session",
                       "isSidechain": True, "agentId": agent, **record}) + "\n"


def subagent_task(agent: str, task: str) -> str:
    """The prompt Claude Code opens a subagent's transcript with: the task its session gave."""
    return subagent_line(agent, "2026-12-02T01:00:00Z", type="user", promptId=f"{agent}-task",
                         message={"role": "user", "content": task})


def session_message(agent: str, stamp: str, text: str) -> str:
    """What the session sent the running subagent with SendMessage, queued into its turn."""
    return subagent_line(agent, stamp, type="attachment", attachment={
        "type": "queued_command", "prompt": text, "origin": {"kind": "coordinator"}})


def subagent_answer(agent: str, stamp: str, answer: str) -> str:
    return subagent_line(agent, stamp, type="assistant", message={
        "role": "assistant", "stop_reason": "end_turn", "content": [{"type": "text", "text": answer}]})


def conversation(comms: Comms, *names: str) -> list[tuple[str, str, str]]:
    return [(record.sender, record.target, record.body) for record in comms.bus.bus.since(0, 500)
            if {record.sender, record.target} <= set(names)]


def test_what_a_session_and_its_subagent_passed_each_other_is_recorded_once(subagent_bridge, tmp_path):
    """Claude Code passes a subagent its task and later messages and hands its answer back;
    Core records each once, where the fork and its session talk, with no inbox holding it, and
    a follower reading the same transcript again records nothing new."""
    comms = subagent_bridge.comms
    session = tmp_path / "colleague-session.jsonl"
    session.write_text("")
    subagents = session.with_suffix("") / "subagents"
    subagents.mkdir(parents=True)
    transcript = subagents / "agent-b2.jsonl"
    transcript.write_text(subagent_task("b2", "Find the fork owner.") + subagent_calling("b2"))
    (subagents / "agent-b2.meta.json").write_text(subagent_meta(finished=False))
    task = ("colleague", "claude-b2", "Find the fork owner.")

    async def scenario() -> None:
        for restarted in range(2):
            followed = asyncio.create_task(
                SubagentDirectory.of_session(subagent_bridge, session).follow())
            try:
                await until(lambda: task in conversation(comms, "colleague", "claude-b2"))
                if restarted:
                    with transcript.open("a") as written:
                        written.write(session_message("b2", "2026-12-02T01:00:05Z", "Also read registry.py."))
                        written.write(subagent_answer("b2", "2026-12-02T01:00:09Z", "ForkCaller owns it."))
                    (subagents / "agent-b2.meta.json").write_text(subagent_meta(finished=True))
                    await until(lambda: isinstance(comms.registry.status("claude-b2"), ArchivedThreadStatus))
            finally:
                followed.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await followed

    asyncio.run(scenario())
    assert conversation(comms, "colleague", "claude-b2") == [
        task,
        ("colleague", "claude-b2", "Also read registry.py."),
        ("claude-b2", "colleague", "ForkCaller owns it."),
    ]
    assert not comms.bus.inbox_at("colleague", comms.registry.snapshot()).page.messages


def test_a_subagent_waiting_on_its_own_background_work_works_until_a_notice_says_it_stopped(
        subagent_bridge, tmp_path):
    """Claude Code ends a background agent's turn when it waits on work of its own, writes its
    meta finished and notifies the session "completed", with a note that it waits. Its fork works
    until a later notice reports a real stop."""
    comms = subagent_bridge.comms
    session = tmp_path / "colleague-session.jsonl"
    subagents = session.with_suffix("") / "subagents"
    subagents.mkdir(parents=True)
    (subagents / "agent-c2.jsonl").write_text(
        subagent_task("c2", "Run the suites.") + subagent_answer("c2", recently(),
                                                             "The suites run; I'll read them."))
    # As Claude Code does it: the notice, then the meta written finished just after it.
    session.write_text(session_stop_notice("c2", "completed", WAITING_NOTE, after=0))
    time.sleep(0.05)
    (subagents / "agent-c2.meta.json").write_text(subagent_meta(finished=True))

    async def scenario() -> None:
        follow = asyncio.create_task(
            SubagentDirectory.of_session(subagent_bridge, session).follow())
        try:
            await until(lambda: "claude-c2" in comms.registry
                        and comms.registry.status("claude-c2").receiving_items(True))
            with session.open("a") as written:
                written.write(session_stop_notice("c2", "completed"))
            await until(lambda: isinstance(comms.registry.status("claude-c2"), ArchivedThreadStatus))
        finally:
            follow.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await follow

    asyncio.run(scenario())


def test_a_subagent_stopped_at_start_and_then_resumed_becomes_its_fork_again(subagent_bridge, tmp_path):
    """A resume rewrites the meta first and appends the prompt after it, so at the meta's write
    the subagent still reads as stopped; the transcript's write is when it reads as working."""
    comms = subagent_bridge.comms
    session = tmp_path / "colleague-session.jsonl"
    subagents = session.with_suffix("") / "subagents"
    subagents.mkdir(parents=True)
    transcript = subagents / "agent-c3.jsonl"
    transcript.write_text(subagent_task("c3", "Find it.") + subagent_answer(
        "c3", "2026-12-02T01:00:03Z", "Found it."))
    (subagents / "agent-c3.meta.json").write_text(subagent_meta(finished=True))
    session.write_text(session_stop_notice("c3", "completed"))

    async def scenario() -> None:
        follow = asyncio.create_task(
            SubagentDirectory.of_session(subagent_bridge, session).follow())
        try:
            await asyncio.sleep(1)
            assert "claude-c3" not in comms.registry
            (subagents / "agent-c3.meta.json").write_text(
                subagent_meta(finished=False))
            await asyncio.sleep(1)
            stamp = datetime.fromtimestamp(time.time() + 5, UTC).isoformat().replace("+00:00", "Z")
            with transcript.open("a") as written:
                written.write(subagent_line("c3", stamp, type="user", promptId="c3-resume",
                                            origin={"kind": "coordinator"},
                                            message={"role": "user", "content": "Look again."}))
            await until(lambda: "claude-c3" in comms.registry
                        and comms.registry.status("claude-c3").receiving_items(True))
        finally:
            follow.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await follow

    asyncio.run(scenario())


def presented(comms: Comms, name: str) -> ThreadPresentation:
    view, = ThreadView.roster(comms.registry.snapshot(), comms.agents, comms.goals,
                              DEFAULT_ROSTER, names=(name,))
    return view.presentation


def test_a_waiting_subagent_whose_presence_lapses_leaves_its_parent_ready_and_is_archived(
        subagent_bridge, tmp_path, monkeypatch):
    """A subagent waiting on background work of its own may never get a later notice. Its fork
    works while its presence is current; once the presence lapses, as any heartbeat's does, the
    parent reads ready, as its channel lists it, and the fork is archived."""
    monkeypatch.setattr(HeartbeatThreadStatus, "max_age", 1.0)
    monkeypatch.setattr(FollowedSubagent, "RENEWAL", 0.5)
    comms = subagent_bridge.comms
    session = tmp_path / "colleague-session.jsonl"
    subagents = session.with_suffix("") / "subagents"
    subagents.mkdir(parents=True)
    (subagents / "agent-c4.jsonl").write_text(subagent_task("c4", "Run the suites.") + subagent_answer(
        "c4", recently(), "The suites run; here is my report."))
    session.write_text(session_stop_notice("c4", "completed", WAITING_NOTE, after=0))
    (subagents / "agent-c4.meta.json").write_text(subagent_meta(finished=True))
    with comms.registry.external_process("colleague", ProcessIdentity.current()):
        ForkCaller("claude-c4").started(comms, "colleague", ModelWaitPhase())
        assert presented(comms, "colleague").status.is_working()
        time.sleep(1.2)
        assert presented(comms, "colleague").summary == "Ready"
        assert not comms.registry.status("claude-c4").is_archived()

        async def scenario() -> None:
            follow = asyncio.create_task(
                SubagentDirectory.of_session(subagent_bridge, session).follow())
            try:
                await until(lambda: isinstance(comms.registry.status("claude-c4"), ArchivedThreadStatus))
            finally:
                follow.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await follow

        asyncio.run(scenario())
        assert presented(comms, "colleague").summary == "Ready"


def test_a_waiting_subagent_works_while_its_background_task_runs_and_retires_after_it_ends(
        subagent_bridge, tmp_path, monkeypatch):
    """A background task runs exactly while a process holds its output file open. A subagent
    waiting on one keeps its fork working past any heartbeat's lifetime; once the task's process
    ends, the fork's presence lapses and the fork is archived."""
    monkeypatch.setattr(HeartbeatThreadStatus, "max_age", 1.0)
    monkeypatch.setattr(FollowedSubagent, "RENEWAL", 0.5)
    comms = subagent_bridge.comms
    session = tmp_path / "colleague-session.jsonl"
    subagents = session.with_suffix("") / "subagents"
    subagents.mkdir(parents=True)
    output = tmp_path / "claude-1000" / "project" / "colleague-session" / "tasks" / "bsuite1.output"
    output.parent.mkdir(parents=True)
    with output.open("w") as held:
        suite = subprocess.Popen(["sleep", "60"], stdout=held)
    started = subagent_line("c5", recently(), type="user", promptId="c5-task",
                            toolUseResult={"stdout": "", "stderr": "", "interrupted": False,
                                           "backgroundTaskId": "bsuite1"},
                            message={"role": "user", "content": [
                                {"type": "tool_result", "tool_use_id": "toolu_c5_suite",
                                 "content": "Command running in background with ID: bsuite1."}]})
    (subagents / "agent-c5.jsonl").write_text(subagent_task("c5", "Run the suites.") + started
                                              + subagent_answer("c5", recently(), "The suites run."))
    session.write_text(session_stop_notice("c5", "completed", WAITING_NOTE, after=0))
    (subagents / "agent-c5.meta.json").write_text(subagent_meta(finished=True))

    def working() -> bool:
        return "claude-c5" in comms.registry and comms.registry.status("claude-c5").running_items(True)

    async def scenario() -> None:
        follow = asyncio.create_task(
            SubagentDirectory.of_session(subagent_bridge, session).follow())
        try:
            await until(working)
            await asyncio.sleep(2.5)
            assert working() and presented(comms, "colleague").status.is_working()
            suite.kill()
            suite.wait()
            await until(lambda: isinstance(comms.registry.status("claude-c5"), ArchivedThreadStatus))
        finally:
            follow.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await follow

    try:
        with comms.registry.external_process("colleague", ProcessIdentity.current()):
            asyncio.run(scenario())
            assert presented(comms, "colleague").summary == "Ready"
    finally:
        suite.kill()
        suite.wait()


def test_a_subagent_whose_meta_is_written_before_its_transcript_is_followed_until_it_answers(
        subagent_bridge, tmp_path):
    """Claude Code writes a new subagent's meta before it creates its transcript. Until the
    transcript exists the subagent has written nothing: it is starting, so its fork starts,
    and the follower keeps following it (it once stat()ed the missing transcript and took the
    whole bridge down). Once it writes and answers, its fork is archived."""
    comms = subagent_bridge.comms
    session = tmp_path / "colleague-session.jsonl"
    session.write_text("")
    subagents = session.with_suffix("") / "subagents"
    subagents.mkdir(parents=True)

    def working() -> bool:
        return "claude-c6" in comms.registry and comms.registry.status("claude-c6").running_items(True)

    async def scenario() -> None:
        follow = asyncio.create_task(
            SubagentDirectory.of_session(subagent_bridge, session).follow())
        try:
            (subagents / "agent-c6.meta.json").write_text(subagent_meta(finished=False))
            await until(working)
            await asyncio.sleep(0.3)
            assert not follow.done(), follow.exception()
            (subagents / "agent-c6.jsonl").write_text(subagent_task("c6", "Read the owner.")
                                                      + subagent_answer("c6", recently(), "Read."))
            (subagents / "agent-c6.meta.json").write_text(subagent_meta(finished=True))
            await until(lambda: isinstance(comms.registry.status("claude-c6"), ArchivedThreadStatus))
        finally:
            follow.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await follow

    with comms.registry.external_process("colleague", ProcessIdentity.current()):
        asyncio.run(scenario())


def test_a_parent_works_while_its_fork_works_and_is_ready_once_it_answers(fork_bus):
    comms = fork_bus[0]
    with comms.registry.external_process("colleague", ProcessIdentity.current()):
        assert presented(comms, "colleague").summary == "Ready"
        fork = ForkCaller("claude-b2")
        fork.started(comms, "colleague", ModelWaitPhase())
        shown = presented(comms, "colleague")
        assert shown.status.is_working() and "claude-b2" in shown.summary
        fork.answered(comms)
        assert presented(comms, "colleague").summary == "Ready"


def test_a_subagent_fork_is_terminal_in_its_parents_channel(fork_bus):
    """It is listed in its parent's own channel, has none of its own, and starts no children."""
    comms = fork_bus[0]
    ForkCaller("claude-b3").started(comms, "colleague", ModelWaitPhase())
    fork = comms.registry.require("claude-b3")
    assert "##colleague" in fork.channel_tags() and "##claude-b3" not in fork.channel_tags()
    with pytest.raises(RelationViolationError, match="talks in ##colleague"):
        comms.messaging.send("worker", "##claude-b3", "Where are you?")
    with pytest.raises(RelationViolationError, match="starts no subagents"):
        ForkCaller("claude-b4").join(comms, "claude-b3")
    assert "claude-b4" not in comms.registry


def test_a_post_in_its_parents_channel_naming_a_subagent_reaches_the_subagents_own_inbox(fork_bus):
    """A subagent is in its parent's conversations: a post in its parent's own channel that
    names it is accepted and lands in its own inbox, and its receipt waits for the subagent."""
    comms = fork_bus[0]
    ForkCaller("claude-b5").started(comms, "colleague", ModelWaitPhase())
    sent = comms.messaging.send("worker", "##colleague", "@claude-b5 check line 4 too.").message
    assert sent.reference in {message.reference for message in comms.bus.inbox("claude-b5").page.messages}
    assert receipts(comms, sent)["claude-b5"] == "Sent"


def receipts(comms: Comms, message) -> dict[str, str]:
    """Each recipient's receipt on ``message``, as its sender sees it."""
    window = MessageNotification.references(
        comms.root, comms.registry, comms.bus.bus, (message.reference,), viewer=AllOutcomes())
    return {notification.recipient: notification.label
            for notification in window.outcomes.get((message.seq, message.message_id), ())}


def monitor_event(agent: str, stamp: str, line: str) -> str:
    """One Monitor event in a subagent's own transcript, queued into its turn."""
    text = (f"<task-notification>\n<task-id>bwatch{agent}</task-id>\n"
            f"<summary>Monitor event: \"comms\"</summary>\n<event>{escape(line)}</event>\n"
            "</task-notification>")
    return subagent_line(agent, stamp, type="attachment", attachment={
        "type": "queued_command", "prompt": text, "commandMode": "task-notification",
        "origin": {"kind": "task-notification", "producer": "session-task"}})


async def monitor_lines(watch: asyncio.StreamReader) -> str:
    """The lines of one Monitor event: what arrives before the stream falls quiet."""
    lines = [(await watch.readline()).decode().rstrip("\n")]
    with contextlib.suppress(TimeoutError):
        while True:
            async with asyncio.timeout(.3):
                lines.append((await watch.readline()).decode().rstrip("\n"))
    return "\n".join(lines)


def test_a_subagents_own_watch_receives_its_channel_mention_and_it_answers_as_itself(
        subagent_bridge, tmp_path):
    """A subagent's own Monitor attaches to its session's bridge: a post in its parent's channel
    that names it waits until that watch's probe shows in the subagent's transcript, arrives
    there as an event, and reads as received only once the subagent's transcript shows it. It
    answers through the same bridge as itself, and its watch ends when it finishes."""
    comms = subagent_bridge.comms
    session = tmp_path / "colleague-session.jsonl"
    session.write_text("")
    subagents = session.with_suffix("") / "subagents"
    subagents.mkdir(parents=True)
    transcript = subagents / "agent-b6.jsonl"
    transcript.write_text(subagent_task("b6", "Find the fork owner.") + subagent_calling("b6"))
    (subagents / "agent-b6.meta.json").write_text(subagent_meta(finished=False))
    subagent_bridge.options = replace(subagent_bridge.options, operation=Serve(
        owner=ProcessIdentity.current(), transcript=session))

    def shown(line: str) -> None:
        with transcript.open("a") as written:
            written.write(monitor_event("b6", recently(), line))

    async def scenario() -> None:
        following = asyncio.create_task(subagent_bridge.subagents.follow())
        bridge_end, watch_end = socket.socketpair()
        peer = MonitorPeer(*await asyncio.open_connection(sock=bridge_end))
        watch, watch_writer = await asyncio.open_connection(sock=watch_end)
        service = MonitorService(subagent_bridge, ProcessIdentity.current(), lambda: None)
        try:
            await until(lambda: "claude-b6" in comms.registry.snapshot().working_forks().get("colleague", ()))
            attached = asyncio.create_task(AttachForkMonitor(fork="claude-b6").handle(service, peer))
            async with asyncio.timeout(20):
                assert json.loads(await watch.readline()) == {"type": "ready"}
                probe = (await watch.readline()).decode().rstrip("\n")
                assert MONITOR_FRAME.validate_json(probe).session == "claude-b6"
                shown(probe)
                sent = comms.messaging.send("worker", "##colleague", "@claude-b6 check line 4 too.").message
                event = await monitor_lines(watch)
            assert event.split("\n")[1:] == ["@claude-b6 check line 4 too."]
            assert receipts(comms, sent)["claude-b6"] == "Sent"
            shown(event)
            await until(lambda: receipts(comms, sent)["claude-b6"].startswith("Read "))
            await Send(target="##colleague", body="Line 4 is fine.",
                       member=SubagentMember("claude-b6")).execute(subagent_bridge)
            with transcript.open("a") as written:
                written.write(subagent_answer("b6", recently(), "Done."))
            (subagents / "agent-b6.meta.json").write_text(subagent_meta(finished=True))
            async with asyncio.timeout(20):
                assert await watch.read() == b""
                await attached
        finally:
            following.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await following
            watch_writer.close()
            await peer.close()
    asyncio.run(scenario())
    said, = [record for record in comms.bus.bus.since(0, 500) if record.body == "Line 4 is fine."]
    assert (said.sender, said.target) == ("claude-b6", "##colleague")


def test_only_a_post_spoken_to_a_subagent_asks_it_to_answer_the_person(subagent_bridge, tmp_path):
    """A person's post in the parent's channel reaches the subagent as context: no line that
    answers them and no reminder they are owed one, since the parent answers the channel. A post
    that @mentions the subagent carries both."""
    comms = subagent_bridge.comms
    session = tmp_path / "colleague-session.jsonl"
    session.write_text("")
    subagents = session.with_suffix("") / "subagents"
    subagents.mkdir(parents=True)
    transcript = subagents / "agent-b7.jsonl"
    transcript.write_text(subagent_task("b7", "Find the fork owner.") + subagent_calling("b7"))
    (subagents / "agent-b7.meta.json").write_text(subagent_meta(finished=False))
    subagent_bridge.options = replace(subagent_bridge.options, operation=Serve(
        owner=ProcessIdentity.current(), transcript=session))
    channel = PersonalChannelTarget("##colleague")

    async def scenario() -> None:
        following = asyncio.create_task(subagent_bridge.subagents.follow())
        bridge_end, watch_end = socket.socketpair()
        peer = MonitorPeer(*await asyncio.open_connection(sock=bridge_end))
        watch, _ = await asyncio.open_connection(sock=watch_end)
        service = MonitorService(subagent_bridge, ProcessIdentity.current(), lambda: None)
        try:
            await until(lambda: "claude-b7" in subagent_bridge.subagents.following)
            route = subagent_bridge.fork_route("claude-b7")
            route.OWED_AFTER = (.3,)
            attached = asyncio.create_task(AttachForkMonitor(fork="claude-b7").handle(service, peer))
            async with asyncio.timeout(20):
                await watch.readline()
                probe = (await watch.readline()).decode().rstrip("\n")
                with transcript.open("a") as written:
                    written.write(monitor_event("b7", recently(), probe))
                lunch = comms.messaging.send_user_message(
                    channel, "Everyone: lunch.", worktree=Checkout(comms.root))
                context = await monitor_lines(watch)
                question = comms.messaging.send_user_message(
                    channel, "@claude-b7 what did you find?", worktree=Checkout(comms.root))
                asked = await monitor_lines(watch)
                owed = await monitor_lines(watch)
            assert context.split("\n")[1:] == ["Everyone: lunch."]
            reply_line = asked.split("\n")[-1]
            assert reply_line.startswith("To answer ##colleague before this turn ends, run: ")
            assert "--fork claude-b7" in reply_line
            assert owed.split("\n") == [owed.split("\n")[0]]
            assert owed.startswith(f"Comms owed · user has had no answer to {question.reference.name} ")
            assert lunch.reference.name not in asked + owed
            attached.cancel()
        finally:
            following.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await following
            await peer.close()
    asyncio.run(scenario())


def test_an_agent_call_resumes_an_idle_subagent_of_its_type_before_starting_another(
        subagent_bridge, tmp_path):
    """A new subagent waits while one of the same type sits idle and Claude Code can resume it:
    the call is refused naming it, how to resume it and what it was doing. One of another type
    does not fit the call, and once the idle one works again a new one may start."""
    session = tmp_path / "colleague-session.jsonl"
    session.write_text("")
    subagents = session.with_suffix("") / "subagents"
    subagents.mkdir(parents=True)
    transcript = subagents / "agent-c1.jsonl"
    transcript.write_text(subagent_records("c1", "ForkCaller owns it."))
    (subagents / "agent-c1.meta.json").write_text(subagent_meta(finished=True))
    subagent_bridge.options = replace(subagent_bridge.options, operation=Serve(
        owner=ProcessIdentity.current(), transcript=session))

    def spawn(**tool_input) -> HookReply:
        return resident_hook(subagent_bridge, SubagentReuseRequest, session, tool_name="Agent",
                             tool_input={"description": "Find more", "prompt": "Go.", **tool_input})

    refused = spawn(subagent_type="Explore")
    assert refused.status
    assert ('claude-c1 ("Find the fork owner", last worked ' in refused.stderr
            and "SendMessage to: c1" in refused.stderr)
    assert spawn().status == 0  # a general-purpose agent: the idle Explore one does not fit
    with transcript.open("a") as written:
        written.write(subagent_calling("c1").replace("2026-12-02T01:00:01Z", recently()))
    (subagents / "agent-c1.meta.json").write_text(subagent_meta(finished=False))
    ForkCaller("claude-c1").started(subagent_bridge.comms, "colleague", ModelWaitPhase())
    assert spawn(subagent_type="Explore").status == 0


def test_a_message_to_a_finished_subagent_fork_is_refused_naming_its_parent(fork_bus):
    comms = fork_bus[0]
    fork = ForkCaller("claude-c1")
    fork.started(comms, "colleague", ModelWaitPhase())
    fork.answered(comms)
    with pytest.raises(ValueError, match="has finished, so it takes no more input. Message colleague"):
        comms.messaging.send("worker", "claude-c1", "Are you done?")


def test_a_post_to_a_threads_own_channel_reaches_that_threads_inbox(fork_bus):
    comms = fork_bus[0]
    sent = comms.messaging.send("worker", "##colleague", "Balls").message
    page = comms.bus.inbox("colleague")
    assert sent.reference in {message.reference for message in page.page.messages}


def test_a_subagent_role_names_its_slots_in_thread_name_characters():
    assert SubagentRole("Explore").slug == "explore"
    assert SubagentRole("plugin:Code Review").slug == "plugin-code-review"
    names = SubagentRole("Explore").slot_names("worker")
    assert [next(names) for _ in range(3)] == ["worker-explore", "worker-explore-2", "worker-explore-3"]
    with pytest.raises(ValueError, match="no letters or digits"):
        SubagentRole("::")


def test_only_a_subagent_slot_is_retired_and_a_stopped_stranger_is_no_slot(fork_bus):
    """Retiring archives only a declared child; a stopped thread that happens to carry a
    role slot's name is refused, not adopted."""
    comms = fork_bus[0]
    with pytest.raises(RelationViolationError, match="not a declared subagent"):
        SubagentCaller("worker").retire(comms)
    comms.registry.declare(NativeThread("other-explore", frozenset(), Checkout(Path("/tmp")),
                                  parent=ForkedParent("other")), status=StoppedThreadStatus())
    with pytest.raises(RelationViolationError, match="not a declared subagent"):
        comms.registry.claim_slot("other", SubagentRole("Explore"), comms.goals)


def test_a_sent_message_is_not_refused_when_its_delivery_read_is_busy(fork_bus, monkeypatch):
    def busy(*_args, **_kwargs):
        raise CoordinationReadUnavailable(CoordinationReadUnavailable.busy_message)

    comms = fork_bus[0]
    sent = comms.messaging.send("colleague", "worker", "Published before its delivery read").message
    monkeypatch.setattr(MessageNotification, "references", busy)
    reported = Team.read_root(comms.root).delivery(sent.reference)
    assert reported == f"delivery unread: {CoordinationReadUnavailable.busy_message}"
