from agent_comms.planning.goal_presentation import RunnableExecution, StandbyExecution
"""Reply reads leave the registry free, and publication keeps its observed state."""

import fcntl
import os
from contextlib import contextmanager
from dataclasses import replace
from functools import partial

import pytest

from agent_comms.coordination.errors import StaleFence
from agent_comms.execution.input_disposition import InputDispositions
from agent_comms.execution.input_key import BusInputKey
from agent_comms.execution.process_platform import ProcessIdentity
from agent_comms.execution.reported_turn import NoReportedTurn
from agent_comms.messaging.bus import Bus
from agent_comms.messaging.bus_publication import Delivered
from agent_comms.messaging.bus_tables import ReceivedSource
from agent_comms.nominal.field_codec import GoalWaitId, TurnId
from agent_comms.planning.goal_actions import (
    EditGoalAction,
    GoalPrecondition,
    GoalPublicationContext,
    RuntimeInvocable,
    SetGoalAction,
    StandbyGoalAction,
)
from agent_comms.planning.goal_scope import OneGoal
from agent_comms.planning.goal_wait_recovery import GoalWaitReview
from agent_comms.planning.goal_waits import NoGoalWait, RecordedGoalWait
from agent_comms.projects.checkouts import Checkout
from agent_comms.registry.thread_status import StoppedThreadStatus
from agent_comms.registry.thread_text import GivenThreadText
from agent_comms.registry.threads import NativeThread
from agent_comms.storage.store_files import store_lock_path
from agent_comms.transport.tool_caller import ThreadCaller
from agent_comms.transport.tools.goals import CommsGoalTool
from goal_owner_fixture import canonical_goal_wire


class RegistryProbeBus(Bus, declared_name=None):
    """A second open file description tries to take the real registry lock."""

    def __init__(self, path, registry_path):
        super().__init__(path)
        self.registry_lock = store_lock_path(registry_path)
        self.checks = []

    def probe(self, statement):
        tables = (*ReceivedSource.members_with(ReceivedSource), Delivered.table)
        if self.checks or not any(table.declared_name in statement for table in tables):
            return
        with self.registry_lock.open("rb") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                self.checks.append(11)
            else:
                self.checks.append(0)
                fcntl.flock(lock, fcntl.LOCK_UN)

    @contextmanager
    def observing(self, *args, **kwargs):
        # Bus.observing owns its parameters; the probe only traces the snapshot.
        with super().observing(*args, **kwargs) as db:
            db.set_trace_callback(self.probe)
            try:
                yield db
            finally:
                db.set_trace_callback(None)


class AfterReadBus(Bus, declared_name=None):
    """Change real state once the real query snapshot closes, before publication."""

    def __init__(self, path, change):
        super().__init__(path)
        self.change = change
        self.changed = False

    @contextmanager
    def reading(self):
        with super().reading() as source:
            yield source
        if not self.changed:
            self.changed = True
            self.change()


@pytest.fixture
def reviewing(tmp_path):
    comms = canonical_goal_wire(tmp_path / "wire")
    for name in ("owner", "child"):
        comms.registry.declare(NativeThread(
            name, frozenset(), Checkout(tmp_path),
            process_identity=ProcessIdentity.capture(os.getpid())))
    comms.agents.begin_turn("child", TurnId('83dcc89110e0b7e93d50dfc4d8f66d0f'))
    comms.goals.update_goal("owner", SetGoalAction(text="Review the child's work"))
    return comms


@pytest.fixture
def probed(reviewing):
    reviewing.bus.bus = RegistryProbeBus(reviewing.bus.bus.path, reviewing.registry.store.path)
    return reviewing


def standby(comms, reviewed_inputs=()):
    return StandbyGoalAction(
        expect=GoalPrecondition(goal_id=OneGoal(comms.registry.require("owner").goal.require().id)),
        wait_for=("child",), reviewed_inputs=reviewed_inputs,
    )


def test_standby_reads_replies_without_holding_registry(probed):
    CommsGoalTool.invoke(probed, {
        "goal_id": probed.registry.require("owner").goal.require().id,
        "status": "standby", "progress": "Waiting for the child", "wait_for": ["child"],
    }, caller=ThreadCaller("owner"))
    assert probed.bus.bus.checks == [0]


def test_terminal_release_reads_replies_without_holding_registry(probed):
    probed.goals.update_goal("owner", standby(probed))
    probed.bus.bus.checks.clear()
    fence = probed.agents.finish_turn(probed.registry.require("child").require_turn_lease())
    assert probed.goals.release_waits_after_terminal_turn(fence) is None
    assert probed.bus.bus.checks == [0]


def test_closed_wait_recovery_reads_replies_without_holding_registry(probed):
    probed.goals.update_goal("owner", standby(probed))
    probed.agents.finish_turn(probed.registry.require("child").require_turn_lease())
    probed.registry.unregister("child")
    probed.bus.bus.checks.clear()
    assert probed.goals.recover_closed_goal_wait("owner") is True
    assert probed.bus.bus.checks == [0]


def test_completed_reply_is_decoded_without_holding_registry(probed):
    probed.goals.update_goal("owner", standby(probed))
    reply = probed.messaging.send("child", "owner", "Finished").message
    probed.bus.bus.checks.clear()
    witness = probed.agents.begin_turn("owner", TurnId('8443600f04e8b6b0a977082a8a88321d'))
    assert probed.goals.consume_reply_wait(witness, reply.reference)
    assert probed.bus.bus.checks == [0]


def test_reply_appended_between_review_and_publication_is_still_eligible(reviewing):
    cut = reviewing.bus.bus.revision()
    prepared = standby(reviewing).prepare(reviewing.goals, "owner", RuntimeInvocable)
    reply = reviewing.messaging.send("child", "owner", "Arrived during review").message
    with reviewing.registry.store.editing() as edit:
        prepared.apply(GoalPublicationContext(
            reviewing.goals, edit.document.require("owner"), RuntimeInvocable, edit=edit,
        ))
    wait = reviewing.goals.goal_wait("owner")
    assert wait.after_seq == cut < reply.seq
    assert wait.has_reply(reviewing.bus.bus, reviewing.registry.require("owner").incarnation)
    review = reviewing.goals.goal_input_review("owner", wait.goal_id, ("child",))
    assert review.reviewed_inputs == (BusInputKey(reply.seq),)


def change_goal(comms, prepared):
    comms.goals.update_goal("owner", EditGoalAction(text="A different objective"))


def replace_wait(comms, prepared):
    owner = comms.registry.require("owner")
    goal = owner.goal.require()
    target = comms.registry.require("child")
    comms.goals.waits.record(RecordedGoalWait(
        goal.id, GoalWaitId.mint(), goal.revision, prepared.review.through_seq,
        prepared.review.targets, owner=owner.incarnation.require_recorded(),
        target_turn_generations=(target.require_turn_lease().identity.generation,),
        report_turn_id=None, report_turn_generation=None,
    ))


def begin_owner_turn(comms, prepared):
    comms.agents.begin_turn("owner", TurnId('85a98504553ba87ec3fe28eb889fab23'))


def begin_dependency_turn(comms, prepared):
    comms.agents.finish_turn(comms.registry.require("child").require_turn_lease())
    comms.agents.begin_turn("child", TurnId('25b63a30f24cf9d67463f931d800c73a'))


def review_inputs(comms, prepared):
    goal = comms.registry.require("owner").goal.require()
    InputDispositions(comms.root).review_for_goal(
        prepared.reviewed_inputs, observed=prepared.review.unknown,
        owners=prepared.review.owners, goal_id=goal.id,
        goal_revision=goal.revision + 1, turn_id=NoReportedTurn(),
    )


def replace_registration(comms, prepared, *, name):
    original = comms.registry.require(name)
    comms.registry.unregister(name)
    comms.registry.remove(name)
    comms.registry.declare(NativeThread(
        name, frozenset(), original.worktree,
        process_identity=ProcessIdentity.capture(os.getpid())))


@pytest.mark.parametrize("change", (
    change_goal, replace_wait, begin_owner_turn, begin_dependency_turn, review_inputs,
    partial(replace_registration, name="child"),
    partial(replace_registration, name="owner"),
))
def test_stale_review_never_writes_inputs_or_replaces_newer_wait(reviewing, change):
    reply = reviewing.messaging.send("child", "owner", "Review this reply").message
    prepared = standby(reviewing, (BusInputKey(reply.seq),)).prepare(
        reviewing.goals, "owner", RuntimeInvocable,
    )
    change(reviewing, prepared)
    inputs = InputDispositions(reviewing.root)
    before = inputs.read(prepared.reviewed_inputs)
    wait_before = reviewing.goals.goal_wait("owner")
    goal_before = reviewing.registry.require("owner").goal
    with reviewing.registry.store.editing() as edit, pytest.raises(ValueError):
        prepared.apply(GoalPublicationContext(
            reviewing.goals, edit.document.require("owner"), RuntimeInvocable, edit=edit,
        ))
    assert inputs.read(prepared.reviewed_inputs) == before
    assert reviewing.goals.goal_wait("owner") == wait_before
    assert reviewing.registry.require("owner").goal == goal_before


def completed_reply(comms):
    comms.goals.update_goal("owner", standby(comms))
    reply = comms.messaging.send("child", "owner", "The actual completed reply").message
    witness = comms.agents.begin_turn("owner", TurnId('14ef4c75692efd61f1b3f105c8af23d2'))
    return witness, reply, comms.goals.goal_wait("owner")


def test_completed_reply_rechecks_its_exact_wait(reviewing):
    witness, reply, wait = completed_reply(reviewing)
    newer = replace(wait, wait_id=GoalWaitId.mint())
    reviewing.bus.bus = AfterReadBus(
        reviewing.bus.bus.path, lambda: reviewing.goals.waits.record(newer),
    )
    assert not reviewing.goals.consume_reply_wait(witness, reply.reference)
    assert reviewing.goals.goal_wait("owner") == newer


def test_completed_reply_rechecks_its_original_turn(reviewing):
    witness, reply, wait = completed_reply(reviewing)

    def advance_turn():
        reviewing.agents.finish_turn(witness.thread.require_turn_lease())
        reviewing.agents.begin_turn("owner", TurnId('13e021d6bd76f1eca99b0268508e0542'))

    reviewing.bus.bus = AfterReadBus(reviewing.bus.bus.path, advance_turn)
    with pytest.raises(StaleFence):
        reviewing.goals.consume_reply_wait(witness, reply.reference)
    assert reviewing.goals.goal_wait("owner") == wait


def test_capture_keeps_incarnation_across_rename(reviewing):
    original = reviewing.registry.require("owner")
    reviewing.registry.rename("owner", "renamed-owner")
    captured = GoalWaitReview.capture(reviewing.goals, original.incarnation.require_recorded())
    assert captured.owner.name == "renamed-owner"
    assert captured.owner.incarnation == original.incarnation


def test_probe_observes_actual_exclusive_lock(probed):
    with probed.registry.store.guarded_write():
        probed.bus.bus.probe(ReceivedSource.declared_name)
    assert probed.bus.bus.checks == [11]


@pytest.mark.parametrize("rename", (False, True))
def test_display_edit_during_standby_review_is_preserved(reviewing, rename):
    prepared = standby(reviewing).prepare(reviewing.goals, "owner", RuntimeInvocable)
    title = GivenThreadText("A title changed while replies were read")
    reviewing.registry.register(replace(reviewing.registry.require("owner"), title=title))
    if rename:
        reviewing.registry.rename("owner", "renamed-owner")
    with reviewing.registry.store.editing() as edit:
        prepared.apply(GoalPublicationContext(
            reviewing.goals, edit.document.require("owner"), RuntimeInvocable, edit=edit,
        ))
    assert reviewing.registry.require("owner").title == title
    assert reviewing.goals.goal_wait("owner").goal_id == prepared.review.goal_id


def edit_waiting_goal(comms):
    comms.goals.update_goal("owner", EditGoalAction(text="Keep this newer objective"))


def edit_waiting_progress(comms):
    owner = comms.registry.require("owner")
    goal = owner.goal.require()
    comms.registry.register(replace(
        owner, goal=replace(goal, progress="Keep this newer progress", revision=goal.revision + 1),
    ))


def edit_waiting_title(comms):
    owner = comms.registry.require("owner")
    comms.registry.register(replace(owner, title=GivenThreadText("Keep this newer title")))


def stop_unrelated_thread(comms):
    comms.registry.register(comms.registry.require("other"), StoppedThreadStatus())


def recover_closed_wait(comms):
    comms.agents.finish_turn(comms.registry.require("child").require_turn_lease())
    comms.registry.unregister("child")
    return partial(comms.goals.recover_closed_goal_wait, "owner")


@pytest.mark.parametrize("release", (recover_closed_wait,))
@pytest.mark.parametrize("change", (
    edit_waiting_goal, edit_waiting_progress, edit_waiting_title, stop_unrelated_thread,
))
def test_retained_wait_releases_in_same_call_after_concurrent_edit(reviewing, release, change):
    reviewing.registry.declare(NativeThread("other", frozenset(), Checkout(reviewing.root)))
    reviewing.goals.update_goal("owner", standby(reviewing))
    wait = reviewing.goals.goal_wait("owner")
    current_goal = reviewing.registry.require("owner").goal.require()
    release_once = release(reviewing)

    def change_after_snapshot():
        nonlocal current_goal
        change(reviewing)
        assert reviewing.goals.goal_wait("owner") == wait
        current_goal = reviewing.registry.require("owner").goal.require()

    reviewing.bus.bus = AfterReadBus(reviewing.bus.bus.path, change_after_snapshot)
    assert release_once() is True
    assert reviewing.bus.bus.changed
    assert reviewing.goals.goal_wait("owner") != wait
    assert isinstance(reviewing.goals.goal_execution("owner"), RunnableExecution)
    published = reviewing.registry.require("owner").goal.require()
    assert published.revision == current_goal.revision + 1
    assert published.progress.startswith(current_goal.progress)
    assert len(published.progress) > len(current_goal.progress)  # The release appended its note.
    assert replace(published, progress=current_goal.progress, revision=current_goal.revision) == current_goal


@pytest.mark.parametrize("change", (edit_waiting_goal, edit_waiting_progress))
def test_completed_reply_consumes_retained_wait_after_concurrent_goal_edit(reviewing, change):
    witness, reply, wait = completed_reply(reviewing)
    reviewing.bus.bus = AfterReadBus(reviewing.bus.bus.path, partial(change, reviewing))
    assert reviewing.goals.consume_reply_wait(witness, reply.reference)
    assert reviewing.bus.bus.changed
    assert reviewing.goals.goal_wait("owner") != wait
    assert isinstance(reviewing.goals.goal_execution("owner"), RunnableExecution)
    assert reviewing.registry.require("owner").goal.require().revision == wait.revision + 2
