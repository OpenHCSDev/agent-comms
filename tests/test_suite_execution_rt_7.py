"""Consolidated execution behavioral regression suite (5 modules, 23 tests)."""

from dataclasses import replace
import pytest
from agent_comms.execution.channel_coding_tools import OrdinaryGoalRule
from agent_comms.execution.pi_payloads import ProvidedToolResult
from agent_comms.execution.turn_goal_permission import (
    OwnerGoalPermission,
    TurnGoalPermission,
)
from python_introspect.nominal.field_codec import FieldCodec
from agent_comms.nominal.field_codec import GoalId
from agent_comms.planning.goal_states import (
    BlockedGoal,
    CompletedGoal,
    PausedGoal,
)
from agent_comms.planning.goals import (
    Goal,
    NoGoal,
    ProblemGoalOrder,
)
from agent_comms.transport.native_tools import CoordinationCall, ReadTool
from agent_comms.transport.tool_declaration import SelectedToolDenied
from agent_comms.transport.tools.goals import GoalSet
from agent_comms.execution.pi_counts import UnreportedCount
from agent_comms.execution.pi_native_backend import NativeSessionPreparation
from agent_comms.execution.pi_vocabulary import OffThinkingLevel
from agent_comms.execution.turn_failure import QueuedInputMissing
from agent_comms.execution.turn_inbox import (
    ClearQueuedInputs,
    FollowUpInputPolicy,
    InputContent,
    InputRequest,
    SendNow,
    TurnInbox,
    TurnInboxItem,
    UseSessionName,
    UseSettings,
)
from agent_comms.execution.turn_inputs import InputForwarding
from agent_comms.nominal.field_codec import InputId
from agent_comms.registry.thread_model import UndeclaredModel
from native_response_fixture import native_response_session
import os
from agent_comms.comms import wire
from agent_comms.execution.process_platform import ProcessIdentity
from agent_comms.execution.turn_lease import (
    FinishedTurnFence,
    NoFinishedTurn,
    NoTurn,
    NoTurnLease,
)
from python_introspect.nominal.field_codec import FieldCodec
from agent_comms.nominal.field_codec import TurnId
from agent_comms.projects.checkouts import Checkout
from agent_comms.registry.threads import NativeThread, Thread
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from agent_comms.coordination.coordinator import Coordination
from agent_comms.coordination.database import CoordinationStore
from agent_comms.errors import RelationViolationError
from agent_comms.execution.input_disposition import InputDispositionRow, InputDispositions
from agent_comms.execution.input_key import BusInputKey
from agent_comms.execution.transcript_sources import ExternalTranscript
from agent_comms.registry.owner_release import OwnerReleaseStore
from agent_comms.registry.thread_identity import RecordedThreadIncarnation
from agent_comms.storage.maintenance_barrier import MaintenanceNotHeldError
from agent_comms.storage.typed_table import (
    FiledSchema,
    HeldBusFile,
    SchemaRevision,
    TableSchema,
    UnfiledSchema,
)
from conftest import maintenance_held
import asyncio
from types import SimpleNamespace
from agent_comms.coordination.assignment_states import DeferredAssignment, FullPendingAssignment
from agent_comms.coordination.errors import IdentityConflict
from agent_comms.execution.input_drain import (
    DrainedSession,
    DrainOwed,
    InboxSettled,
    InputDrain,
    NoPrivateObservation,
)
from agent_comms.execution.native_arguments import SelectedModel
from agent_comms.execution.selected.source_batch import SelectedSource, SelectedSourceBatch
from agent_comms.execution.turn_failure import (
    ModelRequestFailed,
    NativePiTerminalFailure,
    ProviderBurstLimited,
    RetryableModelRequestFailure,
)
from agent_comms.messaging.messages import InfoKind, Message
from agent_comms.nominal.field_codec import AcpSessionId, AssignmentId
from agent_comms.waking.wake_policy import FullWake


# --- test_turn_goal_permission.py ---

def test_goal_publication_is_exact_and_coding_output_cannot_author_it():
    own_goal_id = GoalId.mint()
    another_goal_id = GoalId.mint()
    original = Goal('the earlier assignment', GoalId.mint(), published_seq=0)
    goal = Goal('the actual publication', own_goal_id, published_seq=0)
    permission = TurnGoalPermission(OwnerGoalPermission(original.authority))
    result = ProvidedToolResult.from_wire({'content': [], 'details':
        FieldCodec.encode(GoalSet(goal, 'continue in this turn'))})
    # Neither decoding a saved result nor coding output grants authority.
    assert permission.allows(original) and not permission.allows(goal)
    ReadTool(call_id='coding', path='x').published_goal(result, permission)
    assert not permission.allows(goal)
    CoordinationCall(call_id='own', declared_name='comms_set_goal', arguments={}).published_goal(result, permission)
    assert permission.allows(goal)
    assert not permission.allows(replace(goal, revision=goal.revision + 1, state=PausedGoal()))
    assert not permission.allows(replace(goal, id=another_goal_id))


def test_first_assignment_keeps_accepted_owner_input_but_pause_stops_it():
    permission = TurnGoalPermission(OwnerGoalPermission(NoGoal().authority))
    assigned = Goal('the work already in progress', GoalId.mint(), published_seq=0)
    OrdinaryGoalRule.require(permission, assigned)
    with pytest.raises(SelectedToolDenied):
        OrdinaryGoalRule.require(permission, replace(assigned, state=PausedGoal()))
    with pytest.raises(SelectedToolDenied):
        OrdinaryGoalRule.require(permission, replace(assigned, state=BlockedGoal('stopped')))


def test_order_revision_keeps_the_granted_authority():
    """An assigned or replaced problem order revises the goal; the running turn keeps working."""
    order_goal_id = GoalId.mint()
    granted = Goal("P1: Repair the held workflow", order_goal_id, published_seq=0, order=ProblemGoalOrder())
    permission = TurnGoalPermission(OwnerGoalPermission(granted.authority))
    ordered = replace(granted, revision=granted.revision + 1, progress="")
    OrdinaryGoalRule.require(permission, ordered)
    assert FieldCodec.comparison_digest(OwnerGoalPermission(ordered.authority)) == (
        FieldCodec.comparison_digest(permission.captured)
    )
    assert FieldCodec.comparison_digest(OwnerGoalPermission(NoGoal().authority)) != (
        FieldCodec.comparison_digest(permission.captured)
    )
    assert not permission.allows(replace(ordered, state=BlockedGoal("stopped by its owner")))
    assert not permission.allows(replace(ordered, state=PausedGoal()))
    OrdinaryGoalRule.require(permission, NoGoal())


def test_problem_goal_progress_retains_the_owner_report():
    class DeliveredOrder:
        def progress_line(self) -> str:
            return "P379: Delivered"

    policy = ProblemGoalOrder()
    goal = Goal(
        "P379: Continue the paid training pod.", GoalId.mint(), published_seq=0,
        progress="Continue the paid training pod.", order=policy,
    )
    assert policy.progress(goal, (DeliveredOrder(),)) == (
        "Continue the paid training pod.\n\nP379: Delivered"
    )


def test_a_dead_permission_names_both_authorities_it_compared():
    """Replacing a goal still refuses tools captured under a different goal."""
    completed = Goal('the completed goal', GoalId.mint(), published_seq=0, state=CompletedGoal())
    current = Goal('the replacement goal', GoalId.mint(), published_seq=0)
    permission = TurnGoalPermission(OwnerGoalPermission(completed.authority))
    with pytest.raises(SelectedToolDenied) as denial:
        OrdinaryGoalRule.require(permission, current)
    said = str(denial.value)
    assert str(completed.id) in said
    assert f'in state {completed.state.display_label()}' in said
    assert f'the goal is now goal {current.id}' in said


# --- test_turn_inbox.py ---

def test_inbox_owns_ready_work_and_retains_parked_input():
    inbox = TurnInbox()
    inputs = InputForwarding(inbox)
    item = InputRequest(input_id=InputId.mint(), content=InputContent(text="later"),
                        when_busy=FollowUpInputPolicy)
    assert not inbox.has_ready_work and inputs.settled
    inbox.put_nowait(item)
    assert inbox.has_ready_work and inputs.unresolved
    assert inbox.get_nowait() is item
    inbox.hold(item)
    assert inbox.qsize() == 1 and not inbox.has_ready_work and inputs.settled
    inbox.ready.set()
    assert inbox.has_ready_work and inputs.unresolved
    assert inbox.get_nowait() is item
    assert not inbox.has_ready_work and inputs.settled


@pytest.mark.parametrize("control", (
    ClearQueuedInputs((InputId.mint(),)),
    SendNow((InputId.mint(),)),
    UseSettings(model=UndeclaredModel(), thinking_level=OffThinkingLevel,
                context_window=UnreportedCount(), session_name=UseSessionName("Inbox controls")),
))
def test_returned_controls_are_not_undelivered_user_inputs(
    control: TurnInboxItem, native_response_session: NativeSessionPreparation,
):
    session = native_response_session
    session.inputs.queue.begin(control)
    assert session.inputs.queue.has_ready_work
    assert not session.inputs.unwritten_inputs and session.inputs.settled
    assert not QueuedInputMissing.detected(session, transport_ok=True)
    session.inputs.current = session.inputs.queue.get_nowait()
    assert not session.inputs.unwritten_inputs and session.inputs.settled


def test_certainly_unwritten_input_does_not_claim_uncertain_delivery(
    native_response_session: NativeSessionPreparation,
):
    session = native_response_session
    item = InputRequest(input_id=InputId.mint(), content=InputContent(text="not sent"),
                        when_busy=FollowUpInputPolicy)
    session.inputs.queue.begin(item)
    assert session.inputs.unwritten_inputs == (item.input_id,)
    assert session.inputs.settled
    assert not QueuedInputMissing.detected(session, transport_ok=True)


# --- test_turn_lease_release.py ---

def test_old_lease_cannot_clear_same_id_after_delete_rebind(tmp_path):
    comms = wire(tmp_path)
    comms.registry.declare(NativeThread('owner', frozenset(), Checkout(tmp_path), process_identity=ProcessIdentity.capture(os.getpid())))
    original = comms.agents.begin_turn(
        "owner", TurnId('058be655fae2a4c37a21d2c091ba7661')
    ).turn_lease
    comms.registry.unregister("owner")
    comms.registry.remove("owner")
    comms.registry.declare(NativeThread('owner', frozenset(), Checkout(tmp_path), process_identity=ProcessIdentity.capture(os.getpid())))
    successor = comms.agents.begin_turn(
        "owner", TurnId('058be655fae2a4c37a21d2c091ba7661')
    ).turn_lease
    assert original.identity.generation == successor.identity.generation
    saved = comms.registry.store.path.read_bytes()
    assert comms.registry.release_turn(original) == (False, NoFinishedTurn())
    assert comms.registry.store.path.read_bytes() == saved
    assert comms.registry.require("owner").turn_lease == successor
    assert isinstance(comms.agents.finish_turn(successor), FinishedTurnFence)


def test_revoked_claim_cleanup_cannot_attest_goal_completion(tmp_path):
    comms = wire(tmp_path)
    comms.registry.declare(NativeThread('owner', frozenset(), Checkout(tmp_path), process_identity=ProcessIdentity.capture(os.getpid())))
    lease = comms.agents.begin_turn("owner", TurnId('9b473845f684444f80a26586ae298d2b')).turn_lease
    comms.registry.archive("owner")
    assert comms.registry.release_turn(lease) == (True, NoFinishedTurn())
    assert not comms.registry.require('owner').executing


def test_unattested_saved_turn_remains_data_without_a_lease(tmp_path, *, thread_registration):
    owner = NativeThread('owner', frozenset(), Checkout(tmp_path), process_identity=ProcessIdentity.capture(os.getpid()))
    thread_registration.register(owner)
    retained, _ = thread_registration.lease_local_turn(
        'owner', TurnId('ca67bd59cc4116ac80db5f64cbf4747f')
    )
    expected = retained.turn_record.read().without_claim()
    thread_registration.register(retained, new_owner=True)
    # P482 stores the turn separately; the registry binds a decoded reference.
    restored = thread_registration.store.binding(
        FieldCodec.decode(Thread, FieldCodec.encode(retained))
    )
    assert restored.turn_record.read() == expected
    assert restored.turn_lease == NoTurnLease()


def test_idle_publication_settles_only_the_turn_it_finished(tmp_path):
    comms = wire(tmp_path)
    comms.registry.declare(NativeThread(
        'owner', frozenset(), Checkout(tmp_path), process_identity=ProcessIdentity.capture(os.getpid())))
    first = comms.agents.begin_turn("owner", TurnId('3f1c2b0a9d8e7f6a5b4c3d2e1f0a9b8c')).turn_lease
    held = comms.registry.require("owner").turn_state.active
    comms.agents.finish_turn(first)
    finished = comms.registry.require("owner").turn_state
    comms.agents.begin_turn("owner", TurnId('c8b9a0f1e2d3c4b5a6f7e8d9c0b1a2f3'))
    replacement = comms.registry.require("owner").turn_state
    assert finished.settles(held)
    assert finished.settles(NoTurn())
    assert not finished.settles(replacement.active)
    assert replacement.settles(held)


# --- test_typed_store_snapshot.py ---

@pytest.mark.parametrize("make_store", (
    InputDispositions,
    OwnerReleaseStore,
    lambda root: ExternalTranscript(root, RecordedThreadIncarnation("cli", 1.0)),
), ids=("inputs", "releases", "transcript"))
def test_missing_snapshot_has_declared_read_only_schema_without_creating_root(tmp_path, make_store):
    root = tmp_path / "never-written"
    store = make_store(root)
    assert not root.exists()
    with store.snapshot() as connection:
        assert connection.in_transaction
        assert connection.execute("PRAGMA query_only").fetchone()[0] == 1
        assert connection.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert connection.execute("PRAGMA database_list").fetchone()[2] == ""
        store.require_schema(connection)
        for row in store.schema_rows():
            assert row.select(connection) == []
        with pytest.raises(sqlite3.OperationalError):
            store.schema_rows()[0].delete(connection, where="1")
    assert not root.exists()
    with pytest.raises(sqlite3.ProgrammingError):
        connection.execute("SELECT 1")


def test_first_write_does_not_change_the_opened_empty_snapshot(tmp_path):
    store = InputDispositions(tmp_path / "new")
    with ThreadPoolExecutor(max_workers=1) as writer:
        with store.snapshot() as connection:
            recorded = writer.submit(store.record, BusInputKey(1), seq=1, owner="kid",
                                     claim_scope=1, target="kid", text="first")
            assert recorded.result(timeout=2)
            assert InputDispositionRow.select(connection) == []
    assert store.lookup(BusInputKey(1)).source_text == "first"


def test_change_marker_publishes_only_committed_row_changes(tmp_path):
    store = InputDispositions(tmp_path)
    marker, = store.source_paths(tmp_path)
    with store.writing() as connection:
        assert connection.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert connection.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    assert not marker.exists()
    store.record(BusInputKey(1), seq=1, owner="kid", claim_scope=1, target="kid", text="first")
    changed = marker.stat().st_mtime_ns
    with store.snapshot() as connection:
        assert InputDispositionRow.select(connection)
    with store.writing() as connection:
        InputDispositionRow.delete(connection, where="0")
    assert marker.stat().st_mtime_ns == changed
    with pytest.raises(ValueError):
        with store.writing() as connection:
            InputDispositionRow.delete(connection)
            raise ValueError("rollback")
    assert marker.stat().st_mtime_ns == changed
    assert store.lookup(BusInputKey(1)).source_text == "first"
    store.record(BusInputKey(2), seq=2, owner="kid", claim_scope=1, target="kid", text="second")
    assert marker.stat().st_mtime_ns != changed


def test_existing_undeclared_schema_is_not_treated_as_missing(tmp_path):
    store = InputDispositions(tmp_path)
    store.path.touch(mode=0o600)
    with pytest.raises(RelationViolationError):
        with store.snapshot():
            pytest.fail("An existing invalid file must not become an empty store")
    assert store.path.stat().st_size == 0


def test_the_carry_derives_declared_objects_and_refuses_an_undeclared_column(tmp_path):
    """A writer refuses a store missing a declared index, even under maintenance; the
    carry restores it while preserving rows, and an undeclared column remains a refusal
    because its meaning is unknown."""
    store = InputDispositions(tmp_path)
    assert store.record(
        BusInputKey(1), seq=1, owner="kid", claim_scope=1, target="kid", text="first")
    declared = store.declared_schema()
    with store.writing() as connection:
        for name, sql in declared.items():
            if not sql.lstrip().upper().startswith("CREATE TABLE"):
                connection.execute(f'DROP INDEX IF EXISTS "{name}"')
    with maintenance_held(tmp_path), pytest.raises(RelationViolationError,
                                                   match=HeldBusFile.carry_verb):
        with store.writing():
            pytest.fail("Opening a store never restores its index")
    with pytest.raises(MaintenanceNotHeldError):
        InputDispositions.reconcile_at(store.path)
    with maintenance_held(tmp_path):
        assert InputDispositions.reconcile_at(store.path)
    assert store.lookup(BusInputKey(1)).source_text == "first"
    with store.writing() as connection:
        connection.execute(
            f'ALTER TABLE "{InputDispositionRow.declared_name}" ADD COLUMN extra TEXT DEFAULT "kept"')
    with maintenance_held(tmp_path), pytest.raises(RelationViolationError):
        InputDispositions.reconcile_at(store.path)


def test_a_schema_changed_after_its_check_is_refused_on_the_next_read(tmp_path):
    """Readers compare the stored SQL once per schema version; a change in place raises the
    version, so a verified file that loses a declared index is refused again."""
    store = InputDispositions(tmp_path)
    store.record(BusInputKey(1), seq=1, owner="kid", claim_scope=1, target="kid", text="first")
    with store.snapshot() as connection:
        store.require_schema(connection)
    index = next(name for name, sql in store.declared_schema().items()
                 if not sql.lstrip().upper().startswith("CREATE TABLE"))
    with store.writing() as connection:
        connection.execute(f'DROP INDEX "{index}"')
    with pytest.raises(RelationViolationError), store.snapshot():
        pytest.fail("A schema changed in place must be compared again")


def test_in_memory_schema_checks_remember_nothing():
    """An in-memory database has no file identity, so its checks compare again and keep no
    record: one remembered entry per read was an unbounded set on the reader path."""
    import sqlite3


    connection = sqlite3.connect(":memory:")
    before = len(FiledSchema.verified_schemas)
    for _ in range(50):
        revision = SchemaRevision.read(connection)
        assert isinstance(revision, UnfiledSchema)
        revision.remember(TableSchema, ())
    assert len(FiledSchema.verified_schemas) == before


def test_an_opening_that_found_its_schema_declared_does_not_read_the_catalog_again(
    tmp_path, monkeypatch,
):
    """Every coordinator operation opens the store. An opening asked the catalog for every
    stored object to learn whether the file has a schema at all, after the same file and
    schema version had already been found equal to the declaration. A schema changed in
    place is another version, and that opening reads the catalog again."""

    root = tmp_path / "bus"
    root.mkdir()
    wire(root)
    path = CoordinationStore.path_in(root)
    with Coordination(str(path)):
        pass
    statements: list[str] = []
    open_connection = CoordinationStore._open_connection

    def traced(store, contention):
        connection = open_connection(store, contention)
        connection.set_trace_callback(statements.append)
        return connection

    monkeypatch.setattr(CoordinationStore, "_open_connection", traced)
    with Coordination(str(path)):
        pass
    assert not [statement for statement in statements if "sqlite_master" in statement]

    with sqlite3.connect(path) as other:
        other.execute("CREATE TABLE stray_from_another_writer (value)")
    other.close()
    statements.clear()
    with Coordination(str(path)):
        pass
    assert [statement for statement in statements if "sqlite_master" in statement]


# --- test_usage_limit_wake_storm.py ---

def test_usage_limit_is_not_classified_as_retryable_burst_limit():
    for text in (
        "The usage limit has been reached",
        "Codex error: The usage limit has been reached",
        "OpenAI error: The usage limit has been reached.",
    ):
        failure = ModelRequestFailed.from_diagnostics(text, ())
        assert type(failure) is ModelRequestFailed
        assert not isinstance(failure, RetryableModelRequestFailure)
        terminal = NativePiTerminalFailure(
            text, None, SelectedModel("openai-codex", "gpt-6.1-sol"), failure,
        )
        assert "The usage limit has been reached" in terminal.public_message

    burst = ModelRequestFailed.from_diagnostics("Codex error: 429 rate limit exceeded", ())
    assert isinstance(burst, ProviderBurstLimited)
    assert isinstance(burst, RetryableModelRequestFailure)


def test_first_route_isolates_deferred_execution_cohort_from_new_arrivals():
    class _ReadCtx:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    class _FakeStore:
        def __init__(self, rows):
            self._rows = rows
            self.session = SimpleNamespace(read=lambda: _ReadCtx())

        def get(self, assignment_id):
            return self._rows[assignment_id]

    def _row(assignment_id, wire_seq, lifecycle):
        return SimpleNamespace(
            assignment_id=assignment_id,
            wire_seq=wire_seq,
            recipient_lookup="recipient-lookup",
            lifecycle=lifecycle,
            require_committed_source=lambda delivery: None,
        )

    id1 = AssignmentId("a" * 32)
    id2 = AssignmentId("b" * 32)
    id3 = AssignmentId("c" * 32)
    deferred = DeferredAssignment.build(FullWake(), "wirev1deferred", "#nra")
    unengaged = FullPendingAssignment.build(FullWake(), None, None)
    store = _FakeStore({
        id1: _row(id1, 10, deferred),
        id2: _row(id2, 11, unengaged),
        id3: _row(id3, 12, deferred),
    })

    def _delivery(seq):
        return SimpleNamespace(message=Message("sender", "#nra", f"msg {seq}", InfoKind))

    sources = (
        SelectedSource(id1, store, _delivery(10)),
        SelectedSource(id2, store, _delivery(11)),
        SelectedSource(id3, store, _delivery(12)),
    )
    batch = SelectedSourceBatch.first_route(sources)
    assert batch.assignment_ids == (id1, id3)

    with pytest.raises(IdentityConflict):
        SelectedSourceBatch.first_route(())


@pytest.mark.asyncio
async def test_failed_wake_keeps_settled_inbox_note_while_cancelled_voids_it():
    inputs = object.__new__(InputDrain)
    sid = AcpSessionId("session-1")
    settled = InboxSettled(NoPrivateObservation())
    state = DrainedSession(identifier=sid, inbox=settled)
    inputs.drained = {sid: state}

    async def boom():
        raise RuntimeError("boom")

    task = asyncio.create_task(boom())
    inputs.register_wake(sid, task)
    with pytest.raises(RuntimeError):
        await task
    await asyncio.sleep(0)
    assert state.wake_task is None
    assert state.inbox == settled

    async def hang():
        await asyncio.sleep(10)

    cancel_task = asyncio.create_task(hang())
    inputs.register_wake(sid, cancel_task)
    cancel_task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await cancel_task
    await asyncio.sleep(0)
    assert state.wake_task is None
    assert isinstance(state.inbox, DrainOwed)


