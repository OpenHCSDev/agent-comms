"""Consolidated coordination behavioral regression suite (13 modules, 41 tests)."""

import pytest
from agent_comms.comms import wire
from agent_comms.coordination.cohort import sealed_cohort_assignments
from agent_comms.coordination.cohort import DrainRecipient
from agent_comms.coordination.cohort_schema import AcceptanceFrontier
from agent_comms.coordination.coordinator import Coordination
from agent_comms.coordination.tables.participants import Participants
from agent_comms.projects.checkouts import Checkout
from agent_comms.registry.thread_status import StoppedThreadStatus
from agent_comms.registry.threads import NativeThread
from bus_record_fixture import prepare_native_comms
import importlib
import io
import pickle
import pkgutil
import subprocess
import agent_comms
from agent_comms.coordination.errors import CommandFailure
from agent_comms.projects.git_errors import FailedGitCommand
from agent_comms.transport.request import RemoteReadUnavailable
from agent_comms.coordination.assignment_states import (
    AssignmentState,
    EngagedAssignment,
    FailedAssignment,
    FullPendingAssignment,
)
from agent_comms.coordination.attempt_states import SucceededAttempt
from agent_comms.coordination.errors import CoordinationError
from agent_comms.coordination.execution_states import (
    ActiveExecution,
    PendingExecution,
    QueuedExecution,
    UnstartedExecution,
)
from agent_comms.coordination.obligation_states import (
    PublishedResponse,
    ResponseState,
    SilentResponse,
)
from agent_comms.coordination.reason_codes import NoReasonCode
from agent_comms.coordination.tables.assignments import ExecutionAssignmentLink, WakeAssignment
from agent_comms.coordination.tables.executions import (
    ExecutionRecord,
    WireOrigin,
)
from agent_comms.coordination.tables.responses import ResponseObligation
from python_introspect.nominal.field_codec import FieldCodec
from agent_comms.nominal.field_codec import AssignmentId, MessageId
from python_introspect.nominal.lifecycle_capability import Failed
from agent_comms.waking.wake_policy import BoundedTriageWake, FullWake, MessageAudience
from bus_record_fixture import OWNER_LOOKUP
from dataclasses import replace
from agent_comms.coordination.database import CoordinationStore
from agent_comms.coordination.errors import CoordinationError, IdentityConflict
from agent_comms.coordination.participant_store import ParticipantStore
from agent_comms.coordination.session import CoordinationSession
from agent_comms.registry.thread_identity import (
    AgentThreadRole,
    UserThreadRole,
)
from agent_comms.registry.thread_text import GivenThreadText
from bus_record_fixture import UNRELATED_LOOKUP
from agent_comms.coordination.assignment_states import AssignmentState
from agent_comms.coordination.attempt_states import AttemptState
from agent_comms.coordination.errors import IdentityConflict
from agent_comms.coordination.execution_states import ExecutionState
from agent_comms.coordination.obligation_states import PendingResponse, ResponseState
from agent_comms.coordination.recovery_states import RecoveryCondition
from agent_comms.execution.pi_vocabulary import PiStopReason
from agent_comms.execution.turn_lease import TurnDeclaration
from python_introspect.nominal.lifecycle_capability import (
    Active,
    Complete,
    Deferred,
    Executing,
    Failed,
    LifecycleCapability,
    Pending,
    Successful,
    Terminal,
    Unresolved,
)
from agent_comms.planning.goal_generation import GenerationState
from agent_comms.planning.goal_states import GoalState
from test_coordination_store import ready, started
import sqlite3
from agent_comms.execution.process_identity import NoProcess
from agent_comms.execution.selected.claim import publish_selected_resource_claim
from agent_comms.messaging.bus import Bus
from agent_comms.messaging.envelope_claim_transitions import ExistingFileClaim
from test_claim_bus_read import selected_turn, settle_failed
from test_coordination_store import final_evidence, ready, started
import sys
from functools import partial
from xdist.remote import setproctitle
from agent_comms.errors import RelationViolationError
from agent_comms.execution.owner_lifecycle import OwnerRestartSelection
from agent_comms.transport.owner_requests import RetainedOwnerLaunch
from delivery_owner_fixture import canonical_agent, start_headless_owner
from agent_comms.coordination.errors import SchemaVersionError
from bus_history import read_history
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, closing
from dataclasses import dataclass, replace
from pathlib import Path
from uuid import uuid4
from agent_comms.cli_bridges.claude import ClaudeBridge
from agent_comms.cli_bridges.codex import CodexBridge
from agent_comms.cli_bridges.delivery_outcome import EmittedOutcome
from agent_comms.cli_bridges.harness_delivery_states import ReceivingMonitor
from agent_comms.coordination.assignment_states import (
    FullPendingAssignment,
    TriagePendingAssignment,
)
from agent_comms.coordination.attempt_start import AttemptStart
from agent_comms.coordination.owner_fence import prepare_fence_token
from agent_comms.coordination.participant_store import ParticipantRows, ParticipantStore
from agent_comms.coordination.reason_codes import GivenReasonCode, NoDetail
from agent_comms.coordination.recovery_states import ModelStalledRecovery
from agent_comms.coordination.tables.assignments import WakeAssignment
from agent_comms.coordination.tables.executions import (
    AcpOrigin,
    CurrentExecutions,
    ExecutionRecord,
)
from agent_comms.coordination.tables.harness_deliveries import HarnessDelivery, HarnessObservedPart
from agent_comms.coordination.tables.participants import OwnerGenerations, Participants
from agent_comms.coordination.tables.recovery import RecoveryAudit
from agent_comms.execution.native_input_record import FullNativeExecution, TriageNativeExecution
from agent_comms.execution.native_runtime_input import NativeRuntimeInput
from agent_comms.execution.triage_native_sources import TriageNativeSource
from agent_comms.messaging.message_reference import MessageReference
from agent_comms.nominal.field_codec import (
    AssignmentId,
    MessageId,
    ThreadLookup,
    TranscriptRecordIdText,
)
from agent_comms.storage.typed_table import (
    AttachedPracticeRebuild,
    NoDelete,
    TypedTable,
    UnallocatedRowId,
)
from agent_comms.waking.wake_policy import FullWake, MessageAudience
from bus_record_fixture import (
    FIRST_INPUT_ID,
    RECIPIENT_LOOKUP,
    SECOND_INPUT_ID,
    THIRD_INPUT_ID,
    prepare_native_comms,
)
import os
from agent_comms.coordination.cohort import pending_sealed_assignments
from agent_comms.execution.process_platform import ProcessIdentity
from agent_comms.execution.selected.participant import SelectedParticipant
from agent_comms.registry.thread_model import DeclaredModel
from conftest import accept_initial, publish_initial
from agent_comms.coordination.session import NativeCapture
from agent_comms.execution.cursor_owner import UnstartedCursor
from agent_comms.execution.proven_source_coverage import SourceCoverage, SourcePrefix
from agent_comms.messaging.bus import BusRecord, PrivateRecord, PublicRecord
from agent_comms.messaging.bus_source_page import CoveragePage
from agent_comms.messaging.messages import InfoKind, Message
from agent_comms.nominal.field_codec import ThreadLookup
from bus_record_fixture import prepare_native_comms, record_from
from agent_comms.execution.native_arguments import NativeArguments, ConfiguredProvider, NoSelectedModel
from agent_comms.coordination.database import ReadableStore
from agent_comms.coordination.working_memory_annotations import WorkingMemoryAnnotations
from agent_comms.execution.context_provenance import FileProvenance, UnattributedProvenance
from agent_comms.execution.turn_context import (
    ContextSpan,
    ContributionCoordinates,
    SystemLayerSegment,
)
from agent_comms.working_memory.working_memory_labels import JevClassifier
from working_memory_fixture import local_system


# --- test_channel_participant_registration.py ---

@pytest.mark.asyncio
async def test_channel_with_unstarted_and_stopped_subscribers_delivers_whole_cohort(tmp_path):
    comms = prepare_native_comms(wire(tmp_path / "wire"))
    root_id = comms.registry.store.prepare_native_root().namespace
    for name in ("sender", "receiver", "stopped-reviewer", "unstarted-reviewer"):
        comms.registry.declare(NativeThread(name, frozenset({'team'}), Checkout(tmp_path)))
    stopped = comms.registry.require("stopped-reviewer")
    comms.registry.register(stopped, StoppedThreadStatus())
    receiver = comms.registry.require("receiver")
    lookup = receiver.incarnation.lookup
    with Coordination(str(comms.root / "coordination.sqlite3")) as store:
        with store.session.read():
            assert {row.participant_lookup for row in Participants.select(store.session._connection)} == {
                thread.incarnation.lookup for thread in comms.registry.snapshot().threads.values()
            }
        message = comms.messaging.send("sender", "#team", "Hello @receiver").message
        initial = comms.bus.bus.delivery(message.seq)
        assert {r.canonical_thread for r in initial.recipients} == {
            "receiver", "stopped-reviewer", "unstarted-reviewer"
        }
        await DrainRecipient(
            bus=comms.bus, root_id=root_id, thread_name=receiver.name,
        ).accepted(store.session.path)
        assert (
            AcceptanceFrontier.require(
                store.session._connection,
                wire_root_id=root_id,
                recipient_lookup=lookup,
            ).through_seq
            == message.seq
        )
        assignments = sealed_cohort_assignments(store, lookup)
        assert len(assignments) == 1 and assignments[0].recipient == receiver.name
        assert assignments[0].wire_seq == message.seq
        before = tuple(store.participants.get(r.recipient_lookup)
                       for r in initial.recipients)
        again = comms.messaging.send("sender", "#team", "Second @receiver").message
        await DrainRecipient(
            bus=comms.bus, root_id=root_id, thread_name=receiver.name,
        ).accepted(store.session.path)
        assert (
            AcceptanceFrontier.require(
                store.session._connection,
                wire_root_id=root_id,
                recipient_lookup=lookup,
            ).through_seq
            == again.seq
        )
        assert tuple(store.participants.get(r.recipient_lookup)
                     for r in initial.recipients) == before
        assert len(sealed_cohort_assignments(store, lookup)) == 2
        assert comms.registry.snapshot().statuses[stopped.name].stopped_items(True)
        assert all(not thread.process_alive for thread in comms.registry.snapshot().threads.values())


# --- test_command_failure_pickles.py ---

def members(family: type) -> set[type]:
    return {member for child in family.__subclasses__() for member in {child, *members(child)}}


def declared() -> list[type[CommandFailure]]:
    """The family once every module declaring a member is imported."""
    for module in pkgutil.walk_packages(agent_comms.__path__, f"{agent_comms.__name__}."):
        if ".skills." not in module.name:
            importlib.import_module(module.name)
    # Native-layout members own reconstruction through their actual constructors;
    # test_store_lock_transport exercises those with real held-lock failures.
    return sorted((member for member in members(CommandFailure)
                   if member.__reduce__ is CommandFailure.__reduce__),
                  key=lambda member: member.__qualname__)


@pytest.mark.parametrize("member", declared(), ids=lambda member: member.__qualname__)
def test_each_member_unpickles_with_its_message_state_and_cause(member) -> None:
    failure = member.__new__(member, "git exited 128")
    failure.detail = "kept"
    failure.__cause__ = ValueError("root")
    copy = pickle.loads(pickle.dumps(failure))
    assert type(copy) is member
    assert copy.args == ("git exited 128",)
    assert copy.detail == "kept"
    assert copy.__cause__.args == ("root",)


def test_a_raised_git_failure_keeps_its_git_message() -> None:
    run = subprocess.CompletedProcess(("git",), 128, b"", b"fatal: bad object\n")
    copy = pickle.loads(pickle.dumps(FailedGitCommand("/repo", run)))
    assert str(copy) == "Git in /repo: fatal: bad object"
    assert (copy.returncode, copy.stderr) == (128, "fatal: bad object\n")


def test_unavailable_read_keeps_its_roles_and_cause_in_both_unpicklers() -> None:
    failure = RemoteReadUnavailable("offline")
    failure.__cause__ = ConnectionError("source closed")
    encoded = pickle.dumps(failure)
    for copy in (pickle.loads(encoded), pickle._Unpickler(io.BytesIO(encoded)).load()):
        assert type(copy) is RemoteReadUnavailable
        assert isinstance(copy, ConnectionError)
        assert str(copy) == "offline"
        assert str(copy.__cause__) == "source closed"


# --- test_coordination_nominal.py ---

def test_state_data_cannot_be_attached_to_wrong_variant():
    with pytest.raises(TypeError):
        PendingExecution(1)
    with pytest.raises(TypeError):
        ActiveExecution()
    with pytest.raises(TypeError):
        SilentResponse("message", 1)
    with pytest.raises(TypeError):
        PublishedResponse()
    with pytest.raises(TypeError):
        FullPendingAssignment(execution_id="other")
    with pytest.raises(TypeError):
        EngagedAssignment()
    with pytest.raises(TypeError):
        SucceededAttempt(lease_expires_at_ms=100)
    with pytest.raises(CoordinationError):
        SucceededAttempt.load(None, False, True)


def test_execution_extension_is_stored_and_transitioned(tmp_path):

    class PausedExecution(UnstartedExecution):
        @classmethod
        def successors(cls):
            return (PendingExecution,)

    try:
        with Coordination(tmp_path / "coordination.sqlite3") as store:
            store.participants.register(OWNER_LOOKUP, committed=True)
            store.session._connection.execute(
                "INSERT INTO executions (execution_id,origin,lifecycle,owner_loo"
                "kup,revision,max_attempts,reason_code,created_at_ms,updated_at_ms) VALUES ('"
                "e','acp',json_object('kind','paused'),?,1,2,NULL,1,1)",
                (OWNER_LOOKUP,),
            )
            record = store.get("e").execution
            assert isinstance(record.lifecycle, PausedExecution)
            assert FieldCodec.decode(type(record), FieldCodec.encode(record)) == record
            store.session._connection.execute(
                "UPDATE executions SET lifecycle=json_set(lifecycle,'$.kind','pending'),revis"
                "ion=2 WHERE execution_id='e'"
            )
            assert isinstance(store.get("e").execution.lifecycle, PendingExecution)
    finally:
        PausedExecution.withdraw()


def test_new_response_state_roundtrips_real_store(tmp_path):

    class ReviewedResponse(ResponseState):
        @classmethod
        def successors(cls):
            return (SilentResponse,)

    try:
        assert ResponseState.member_named("reviewed") is ReviewedResponse
        assert FieldCodec.decode(ResponseState, {"kind": "reviewed"}).may_become(SilentResponse())
        with Coordination(tmp_path / "coordination.sqlite3") as store:
            store.participants.register(OWNER_LOOKUP, committed=True)
            with store.session.writing() as db:
                ExecutionRecord(
                    execution_id="e", origin=WireOrigin,
                    lifecycle=QueuedExecution(), owner_lookup=OWNER_LOOKUP,
                    revision=1, max_attempts=2, reason_code=NoReasonCode(),
                    created_at_ms=0, updated_at_ms=0,
                ).insert(db)
                WakeAssignment(
                    assignment_id=AssignmentId("c"), recipient="owner", recipient_lookup=OWNER_LOOKUP,
                    wire_seq=1, message_id=MessageId.mint("m"), audience=MessageAudience.DIRECT,
                    lifecycle=EngagedAssignment.build(FullWake(), "e", "requester"),
                    accepted_at_ms=0, updated_at_ms=0,
                ).insert(db)
                ResponseObligation(
                    execution_id="e", exact_target="requester", lifecycle=ReviewedResponse(),
                    reason_code=NoReasonCode(), created_at_ms=0, updated_at_ms=0, revision=1,
                ).insert(db)
                ExecutionAssignmentLink("e", AssignmentId("c"), 0).insert(db)
            obligation, = store.get("e").obligations
            assert isinstance(obligation.lifecycle, ReviewedResponse)
            assert FieldCodec.decode(type(obligation), FieldCodec.encode(obligation)) == obligation
            ResponseObligation.update(
                store.session._connection, where="execution_id=?", parameters=("e",),
                lifecycle=SilentResponse(), revision=2,
            )
            settled, = store.get("e").obligations
            assert isinstance(settled.lifecycle, SilentResponse)
    finally:
        ReviewedResponse.withdraw()


def test_assignment_extension_derives_sql_projection_and_transitions(tmp_path):

    class AwaitingAssignment(FullPendingAssignment):
        pass

    try:
        with Coordination(tmp_path / "coordination.sqlite3") as store:
            store.participants.register(OWNER_LOOKUP, committed=True)
            assignment = WakeAssignment(
                assignment_id=AssignmentId("assignment"),
                recipient="owner",
                recipient_lookup=OWNER_LOOKUP,
                wire_seq=1,
                message_id=MessageId.mint("message"),
                audience=MessageAudience.DIRECT,
                lifecycle=AwaitingAssignment(),
                accepted_at_ms=0,
                updated_at_ms=0,
            )
            with store.session.writing() as db:
                assignment.insert(db)
            assert store.assignments.get(AssignmentId("assignment")) == assignment
            with store.session.read():
                assert WakeAssignment.count(store.session._connection, wake_mode="full") == 1
            settled = store.assignments.transition_preengagement(
                AssignmentId("assignment"),
                FailedAssignment,
                expected_revision=1,
            ).value
            settled.lifecycle.require(Failed, ValueError("failure required"))
            assert settled.lifecycle.mode == assignment.lifecycle.mode
            assert store.assignments.get(AssignmentId("assignment")) == settled
    finally:
        AwaitingAssignment.withdraw()


def test_original_target_and_receipt_legality_is_owned_by_current_variants():
    """Each lifecycle variant refuses fields it cannot carry and requires the ones it must."""
    # Unstarted assignments cannot carry a frozen response target at all.
    unstarted = FieldCodec.encode(FullPendingAssignment())
    assert FieldCodec.decode(AssignmentState, unstarted) == FullPendingAssignment()
    with pytest.raises(ValueError):
        FieldCodec.decode(AssignmentState, dict(unstarted, exact_target="requester"))

    # An engagement cannot omit either member of its exact execution binding.
    engaged = FieldCodec.encode(EngagedAssignment.load(FullWake(), None, "e", "requester"))
    for field in ("exact_target", "execution_id"):
        damaged = {**engaged, "decision": dict(engaged["decision"])}
        del damaged["decision"][field]
        with pytest.raises((TypeError, ValueError)):
            FieldCodec.decode(AssignmentState, damaged)

    # A publication has a complete acknowledgement; non-publication variants have none.
    published = FieldCodec.encode(PublishedResponse(MessageId.mint("message"), 1))
    for field in ("message_id", "seq"):
        damaged = dict(published)
        del damaged[field]
        with pytest.raises((TypeError, ValueError)):
            FieldCodec.decode(ResponseState, damaged)
    with pytest.raises(ValueError):
        FieldCodec.decode(ResponseState, {**FieldCodec.encode(SilentResponse()), "seq": 1})


def test_bound_assignment_projects_decision_verdict_and_binding_over_unengaged_defaults():
    engaged = EngagedAssignment.build(BoundedTriageWake(), "execution-1", "requester")
    assert engaged.mode == BoundedTriageWake()
    assert engaged.verdict == "engage"
    assert engaged.execution_id == "execution-1"
    assert engaged.exact_target == "requester"
    assert EngagedAssignment.load(BoundedTriageWake(), "engage", "execution-1", "requester") == engaged


# --- test_incarnation_participants.py ---

def test_incarnation_has_one_participant_before_registration_returns(tmp_path):
    comms = wire(tmp_path / "wire")
    first = comms.registry.declare(NativeThread("person", frozenset(), Checkout(tmp_path), role=UserThreadRole))
    lookup = first.incarnation.lookup
    with CoordinationSession(str(CoordinationStore.path_in(comms.root))) as session:
        original = ParticipantStore(session).get(lookup)
        assert original.committed
        assert len(Participants.select(session._connection, participant_lookup=lookup)) == 1
    updated = comms.registry.declare(replace(first, role=AgentThreadRole, title=GivenThreadText("changed")))
    assert updated.incarnation == first.incarnation
    with CoordinationSession(str(CoordinationStore.path_in(comms.root))) as session:
        assert ParticipantStore(session).get(lookup) == original
        assert len(Participants.select(session._connection, participant_lookup=lookup)) == 1
    comms.registry.rename("person", "renamed")
    assert comms.registry.require("renamed").incarnation.lookup == lookup


def test_participant_failure_cannot_publish_registry_incarnation(tmp_path, monkeypatch):
    comms = wire(tmp_path / "wire")

    def failed(self, lookup, *, committed=False):
        raise CoordinationError("participant creation failed")

    with monkeypatch.context() as changed:
        changed.setattr(ParticipantStore, "register", failed)
        with pytest.raises(CoordinationError, match="participant creation failed"):
            comms.registry.declare(NativeThread("missing", frozenset(), Checkout(tmp_path)))
    assert "missing" not in comms.registry.snapshot().threads


def test_existing_public_participant_survives_native_root_preparation(tmp_path):
    comms = wire(tmp_path / "wire")
    thread = comms.registry.declare(NativeThread("public-first", frozenset(), Checkout(tmp_path)))
    with CoordinationSession(str(CoordinationStore.path_in(comms.root))) as session:
        before = ParticipantStore(session).get(thread.incarnation.lookup)
    comms.registry.store.prepare_native_root()
    with CoordinationSession(str(CoordinationStore.path_in(comms.root))) as session:
        assert ParticipantStore(session).get(thread.incarnation.lookup) == before


def test_missing_participant_reader_names_lookup(tmp_path):
    with CoordinationSession(str(CoordinationStore.path_in(tmp_path))) as session:
        with pytest.raises(IdentityConflict, match=UNRELATED_LOOKUP):
            ParticipantStore(session).get(UNRELATED_LOOKUP)


# --- test_lifecycle_capabilities.py ---

@pytest.mark.parametrize("family", [
    AssignmentState, AttemptState, ExecutionState, ResponseState, GenerationState,
    GoalState, PiStopReason, RecoveryCondition, TurnDeclaration,
])
@pytest.mark.parametrize("capability", [
    Terminal, Failed, Pending, Active, Executing, Unresolved, Deferred, Complete, Successful,
])
def test_requirement_and_projection_follow_the_declared_hierarchy(family, capability):
    work = object()
    for member in family.members_with(LifecycleCapability):
        refusal = ValueError("membership required")
        if capability in member.__mro__:
            member.require(capability, refusal)
            assert member.items_with(capability, work) == (work,)
        else:
            with pytest.raises(ValueError) as caught:
                member.require(capability, refusal)
            assert caught.value is refusal
            assert member.items_with(capability, work) == ()


@pytest.mark.parametrize("family", [
    AssignmentState, AttemptState, ExecutionState, ResponseState, GenerationState, GoalState,
])
def test_terminal_successors_cannot_resume(family):
    for member in family.members_with(Terminal):
        # CompletedGoal alone declares its legitimate idempotent self-transition.
        assert all(successor is member for successor in member.successors())


def test_terminal_attempts_refuse_nonatomic_advance_at_the_store(tmp_path):
    with ready(tmp_path / "coordination.sqlite3") as store:
        _, fence = started(store)
        before = store.get("exec")
        for member in AttemptState.members_with(Terminal):
            with pytest.raises(IdentityConflict, match="atomic settlement"):
                store.advance(fence, member, expected_pointer_revision=1)
        assert store.get("exec") == before


def test_deferred_responses_resume_atomically_in_the_store(tmp_path):
    for member in ResponseState.members_with(Deferred):
        with ready(tmp_path / f"{member.declared_name}.sqlite3") as store:
            original, = store.get("exec").obligations
            with store.session.writing() as db:
                ResponseObligation.update(
                    db, where="execution_id=? AND exact_target=?",
                    parameters=(original.execution_id, original.exact_target),
                    lifecycle=member(), revision=original.revision + 1,
                )
                deferred = ResponseObligation.one(
                    db, execution_id=original.execution_id, exact_target=original.exact_target
                )
                deferred.lifecycle.resume_response(store.session, deferred, original.execution_id)
            resumed, = store.get("exec").obligations
            assert resumed.lifecycle == PendingResponse()
            assert resumed.revision == deferred.revision + 1


# --- test_native_settlement_scope.py ---

def test_recovery_does_not_release_a_claim_from_a_dead_owner(selected_turn):
    (comms, store, selected, resource) = selected_turn
    claim = publish_selected_resource_claim(
        comms, store, selected, "Alice", ExistingFileClaim(resource)
    )
    owner = comms.registry.require("Alice")
    comms.registry.register(replace(owner, process_identity=NoProcess()), StoppedThreadStatus())
    before = comms.bus.bus.revision()
    settle_failed(store)
    assert comms.bus.bus.revision() == before
    assert comms.bus.bus.claim_projection()[str(resource)] == claim
    assert not comms.bus.bus.claim_projection().live_in(comms.registry.snapshot())


def test_standalone_session_never_guesses_native_resources_from_bus_file(tmp_path):
    Bus.path_in(tmp_path).write_text("not a native bus\n")
    with Coordination(tmp_path / "coordination.sqlite3") as store:
        with store.session.settlement():
            pass
        assert Bus.path_in(tmp_path).read_text() == "not a native bus\n"


def test_wire_success_cannot_silently_complete_original_response(tmp_path):

    with ready(tmp_path / "coordination.sqlite3") as store:
        _, fence = started(store)
        fence = final_evidence(store, fence)
        before = store.get("exec")
        with pytest.raises(sqlite3.IntegrityError):
            store.settle_nonpublication(fence, expected_pointer_revision=1,
                                                outcome=SucceededAttempt())
        assert store.get("exec") == before
        assert not store.session._connection.in_transaction


# --- test_owner_interpreter_selection.py ---

async def test_original_session_launches_share_host_and_refuse_changed_selection(comms, tmp_path, native_runtime_package):
    agent = canonical_agent(comms, auto_wake=False)
    try:
        expected = {}
        for name in ("older", "current"):
            comms.registry.declare(NativeThread(name, frozenset(), Checkout(tmp_path)))
            launch = agent.inputs.configuration.launch
            original = replace(launch, environment={
                **launch.environment, "AUTHORED_CREDENTIAL": name,
            })
            await start_headless_owner(agent, name, original)
            expected[name] = agent.inputs.state(name).owned().configuration.launch
        snapshot = comms.registry.snapshot()
        # This owner is the test process, and pytest-xdist retitles its workers per test, which
        # overwrites argv[0]. A launched owner's argv[0] is its interpreter (owner_lifecycle.py).
        # xdist's own writer does nothing exactly where xdist could not have retitled it either.
        setproctitle(sys.executable)
        selections = tuple(OwnerRestartSelection.capture(snapshot, name) for name in expected)
        assert len({selected.process for selected in selections}) == 1
        for selected in selections:
            launch = await Coordination.run_worker(partial(
                RetainedOwnerLaunch.capture, selected, snapshot, comms.root))
            assert launch == expected[selected.name]
            assert launch.environment["AUTHORED_CREDENTIAL"] == selected.name
            with pytest.raises(RelationViolationError):
                await Coordination.run_worker(partial(
                    RetainedOwnerLaunch.capture, replace(selected, interpreter="/wrong/python"),
                    snapshot, comms.root))
    finally:
        await agent.shutdown()


# --- test_private_runtime_bootstrap.py ---

def test_drifted_private_owner_refused_and_readers_leave_missing_schema_alone(tmp_path):
    comms = wire(tmp_path / "wire")
    comms.registry.store.prepare_native_root()
    comms.registry.declare(NativeThread('owner', frozenset(), Checkout(tmp_path)))
    database = comms.root / "coordination.sqlite3"
    with sqlite3.connect(database) as db:
        db.execute("DROP TABLE claim_batch_members")
        before = db.execute("SELECT name, sql FROM sqlite_master ORDER BY name").fetchall()
    assert read_history(wire(comms.root)) == []
    with pytest.raises(SchemaVersionError):
        Coordination(str(database))
    with pytest.raises(SchemaVersionError):
        comms.owners.start_many(("owner",))
    assert not comms.registry.require("owner").process_alive
    with sqlite3.connect(database) as db:
        assert db.execute("SELECT name, sql FROM sqlite_master ORDER BY name").fetchall() == before


# --- test_retained_coordinator_groups.py ---

def retaining_coordinator(
    source: Path, destination: Path,
) -> AbstractContextManager[AttachedPracticeRebuild]:
    """Use the real coordinator expansion with one shared test-copy allowance."""
    return CoordinationStore.retaining_rows(
        source, destination, maximum_bytes=8 * 2**20, original_type=ParticipantRows,
    )


@dataclass(frozen=True, kw_only=True)
class RetainedSource:
    """A retained source: the standalone store a rebuild copies, the claims it holds and its path."""

    store: Coordination
    claims: tuple[WakeAssignment, ...]

    @property
    def path(self) -> Path:
        return self.store.session.path


@dataclass(frozen=True, kw_only=True)
class HarnessSource(RetainedSource):
    deliveries: tuple[HarnessDelivery, ...]
    parts: tuple[HarnessObservedPart, ...]


@pytest.fixture
def harness_source(tmp_path: Path) -> Iterator[HarnessSource]:
    path = tmp_path / 'source' / 'coordination.sqlite3'
    with Coordination(str(path), clock_ms=lambda: 1000) as store:
        store.participants.register(RECIPIENT_LOOKUP, committed=True)
        claim = WakeAssignment(
            assignment_id=AssignmentId.cohort(b'original-retained-claim'),
            recipient='Alice', recipient_lookup=RECIPIENT_LOOKUP,
            wire_seq=1, message_id=MessageId.mint('original-first-message'),
            audience=MessageAudience.DIRECT,
            lifecycle=FullPendingAssignment.load(FullWake(), None, None, None),
            accepted_at_ms=1000, updated_at_ms=1000,
        )
        store.assignments.accept(claim)
        monitors = (ReceivingMonitor(2), ReceivingMonitor(1))
        deliveries = (
            HarnessDelivery(ClaudeBridge, RECIPIENT_LOOKUP, claim.message_id, 1,
                            EmittedOutcome, monitors[0]),
            HarnessDelivery(ClaudeBridge, RECIPIENT_LOOKUP,
                            MessageId.mint('original-second-message'), 2,
                            EmittedOutcome, monitors[1]),
        )
        parts = tuple(
            HarnessObservedPart(delivery.bridge, delivery.recipient_lookup, delivery.message_id,
                                number, 'Sender', f'original body {delivery.seq}/{number}',
                                TranscriptRecordIdText.decode(str(uuid4())),
                                10.0 + delivery.seq + number / 10)
            for delivery, monitor in zip(deliveries, monitors, strict=True)
            for number in range(1, monitor.total + 1)
        )
        with store.session.writing() as db:
            for delivery in deliveries:
                delivery.begin(store.assignments, db)
            for part in parts:
                part.insert(db)
        # Keep the original post-handoff state and revision, not a reconstructed
        # initial claim or a transition performed while materializing the copy.
        yield HarnessSource(store=store, deliveries=deliveries, parts=parts,
                            claims=(store.assignments.get(claim.assignment_id),))


@pytest.mark.parametrize('selected_index', (0, 1), ids=('existing-claim', 'no-claim'))
def test_retained_harness_group_keeps_exact_parts_and_existing_claims(
    harness_source: HarnessSource, tmp_path: Path, selected_index: int,
) -> None:
    selected = harness_source.deliveries[selected_index]
    destination = tmp_path / 'retained' / 'coordination.sqlite3'
    before = CoordinationStore.digest(harness_source.path)
    with retaining_coordinator(harness_source.path, destination) as original:
        original.retain_keys(HarnessDelivery, ({
            'bridge': selected.bridge, 'recipient_lookup': selected.recipient_lookup,
            'message_id': selected.message_id,
        },))
    with Coordination(str(destination)) as retained:
        with retained.session.read():
            db = retained.session._connection
            assert tuple(HarnessDelivery.select(db)) == (selected,)
            assert tuple(HarnessObservedPart.select(db, order_by=('number',))) == tuple(
                part for part in harness_source.parts if part.message_id == selected.message_id
            )
            assert tuple(WakeAssignment.select(db)) == tuple(
                claim for claim in harness_source.claims if claim.source == selected.reference
            )
    assert CoordinationStore.digest(harness_source.path) == before


def test_harness_claim_query_refuses_conflicting_full_reference(harness_source: HarnessSource) -> None:
    selected = harness_source.deliveries[0]
    wrong = MessageReference(selected.seq, MessageId.mint('foreign-message-at-same-sequence'))
    with harness_source.store.session.read():
        db = harness_source.store.session._connection
        assert tuple(WakeAssignment.for_harness_sources(
            db, selected.recipient_lookup, (selected.reference, selected.reference),
        )) == harness_source.claims
        assert tuple(WakeAssignment.for_harness_sources(db, selected.recipient_lookup, ())) == ()
        with pytest.raises(IdentityConflict):
            tuple(WakeAssignment.for_harness_sources(db, selected.recipient_lookup, (wrong,)))


def test_retained_harness_conflict_refuses_without_publication(
    harness_source: HarnessSource, tmp_path: Path,
) -> None:
    # A foreign producer can leave a SQL-valid attempt whose natural-key claim
    # names another message. Retention must refuse it, not filter the claim away.
    conflicting = replace(harness_source.deliveries[0], bridge=CodexBridge,
                          message_id=MessageId.mint('foreign-source-message'))
    with harness_source.store.session.writing() as db:
        conflicting.insert(db)
    before = CoordinationStore.digest(harness_source.path)
    destination = tmp_path / 'retained' / 'coordination.sqlite3'
    with pytest.raises(IdentityConflict):
        with retaining_coordinator(harness_source.path, destination) as original:
            original.retain_keys(HarnessDelivery, ({
                'bridge': conflicting.bridge, 'recipient_lookup': conflicting.recipient_lookup,
                'message_id': conflicting.message_id,
            },))
    assert not destination.exists()
    assert not tuple(destination.parent.iterdir())
    assert CoordinationStore.digest(harness_source.path) == before


@dataclass(frozen=True, kw_only=True)
class NativeGroupSource(RetainedSource):
    native: tuple[NativeRuntimeInput, ...]


@pytest.fixture
def native_group_source(tmp_path: Path) -> Iterator[NativeGroupSource]:
    comms = prepare_native_comms(wire(tmp_path / 'native-source'))
    with Coordination(str(comms.root / 'coordination.sqlite3'),
                                clock_ms=lambda: 1000) as store:
        store.participants.register(RECIPIENT_LOOKUP, committed=True)
        claims = tuple(WakeAssignment(
            assignment_id=AssignmentId.cohort(f'original-triage-{number}'.encode()),
            recipient='Alice', recipient_lookup=RECIPIENT_LOOKUP, wire_seq=number,
            message_id=MessageId.mint(f'original-native-message-{number}'),
            audience=MessageAudience.DIRECT, lifecycle=TriagePendingAssignment(),
            accepted_at_ms=1000, updated_at_ms=1000,
        ) for number in (1, 2))
        for claim in claims:
            store.assignments.accept(claim)
        store.create('original-claimless-full', AcpOrigin, RECIPIENT_LOOKUP, 1)
        stages = (TriageNativeExecution(), TriageNativeExecution(),
                  FullNativeExecution('original-claimless-full', 1))
        native = tuple(NativeRuntimeInput(
            input_id=input_id, stage=type(stage), **stage.binding_fields(),
            owner_lookup=RECIPIENT_LOOKUP, owner_generation=1,
            owner_token_digest='e' * 64, expected_prompt_digest='d' * 64,
        ) for input_id, stage in zip(
            (FIRST_INPUT_ID, SECOND_INPUT_ID, THIRD_INPUT_ID), stages, strict=True,
        ))
        with store.session.writing() as db:
            for row, members in zip(native, ((claims[0],), (claims[1],), ()), strict=True):
                row.insert(db)
                row.execution.record_sources(db, row.input_id, members)
        # These are original reserved SQL groups, not actual native admission or
        # a running practice root. No provider or native process is started.
        yield NativeGroupSource(store=store, native=native, claims=claims)


@pytest.mark.parametrize('seed,keys,selected_index,claim_count,execution_ids', (
    (NativeRuntimeInput, {'input_id': FIRST_INPUT_ID}, 0, 1, ()),
    (ExecutionRecord, {'execution_id': 'original-claimless-full'}, 2, 0, ('original-claimless-full',)),
), ids=('triage-input', 'full-execution'))
def test_retained_native_group_uses_original_membership_and_children(
    native_group_source: NativeGroupSource, tmp_path: Path, seed: type[TypedTable],
    keys: dict[str, object], selected_index: int, claim_count: int, execution_ids: tuple[str, ...],
) -> None:
    source = native_group_source
    selected = source.native[selected_index]
    expected_claims = source.claims[:claim_count]
    before = CoordinationStore.digest(source.path)
    destination = tmp_path / 'native-retained' / 'coordination.sqlite3'
    with retaining_coordinator(source.path, destination) as original:
        original.retain_keys(seed, (keys,))
    with closing(CoordinationStore.read_snapshot(destination)) as db:
        assert tuple(NativeRuntimeInput.select(db)) == (selected,)
        assert tuple(WakeAssignment.select(db)) == expected_claims
        assert tuple(TriageNativeSource.select(db)) == tuple(
            TriageNativeSource(selected.input_id, ordinal, claim.assignment_id, 0)
            for ordinal, claim in enumerate(expected_claims)
        )
        assert tuple(row.execution_id for row in ExecutionRecord.select(db)) == execution_ids
        assert ParticipantStore.read_at(db, RECIPIENT_LOOKUP) == source.store.participants.get(RECIPIENT_LOOKUP)
    assert CoordinationStore.digest(source.path) == before


def test_selected_participant_keeps_its_generation_and_current_pointer(
    native_group_source: NativeGroupSource, tmp_path: Path,
) -> None:
    source = native_group_source
    source.store.participants.advance_generation(RECIPIENT_LOOKUP, expected_generation=1)
    unrelated = ThreadLookup('9' * 32)
    absent = ThreadLookup('8' * 32)
    source.store.participants.register(unrelated, committed=True)
    source.store.create('selected-current', AcpOrigin, RECIPIENT_LOOKUP, 1)
    source.store.mark_pending('selected-current', expected_revision=1)
    source.store.start(AttemptStart(
        execution_id='selected-current', attempt_ordinal=1, owner_lookup=RECIPIENT_LOOKUP, owner_generation=2, token=prepare_fence_token(),
        expected_execution_revision=2, expected_pointer_revision=0,
    ))
    expected = source.store.participants.get(RECIPIENT_LOOKUP)
    before = CoordinationStore.digest(source.path)
    destination = tmp_path / 'participant-retained' / 'coordination.sqlite3'
    with retaining_coordinator(source.path, destination) as original:
        with pytest.raises(IdentityConflict):
            ParticipantStore.read_at(original.destination, RECIPIENT_LOOKUP)
        assert ParticipantStore.read_at(
            original.destination, RECIPIENT_LOOKUP, table_source=original.source,
        ) == expected
        ParticipantStore.retain_owners(original, (RECIPIENT_LOOKUP, absent))
    with closing(CoordinationStore.read_snapshot(destination)) as db:
        assert ParticipantStore.read_at(db, RECIPIENT_LOOKUP) == expected
        assert tuple(Participants.select(db)) == (Participants(
            participant_lookup=RECIPIENT_LOOKUP, committed=True,
        ),)
        assert tuple(row.execution_id for row in ExecutionRecord.select(db)) == ('selected-current',)
        assert not NativeRuntimeInput.select(db)
        assert not WakeAssignment.select(db)
    assert expected.owner_identity.generation == 2
    assert expected.pointer.pointer_revision == 1
    assert CoordinationStore.digest(source.path) == before


@pytest.mark.parametrize('missing', (OwnerGenerations, CurrentExecutions),
                         ids=('missing-generation', 'missing-pointer'))
@pytest.mark.parametrize('retain_seed', (
    lambda original, delivery: ParticipantStore.retain_owners(
        original, (delivery.recipient_lookup,),
    ),
    lambda original, delivery: delivery.retain_original(original),
), ids=('direct-owner', 'fk-discovered-owner'))
def test_incomplete_original_participant_refuses_selected_publication(
    native_group_source: NativeGroupSource, tmp_path: Path, missing: type[TypedTable],
    retain_seed: Callable[[AttachedPracticeRebuild, HarnessDelivery], int],
) -> None:
    source = native_group_source
    lookup = ThreadLookup('7' * 32)
    delivery = HarnessDelivery(
        ClaudeBridge, lookup, MessageId.mint('incomplete-owner-message'), 7, EmittedOutcome,
    )
    source.store.participants.register(lookup, committed=True)
    source.store.participants.get(lookup)  # The original aggregate starts valid.
    with source.store.session.writing() as db:
        delivery.insert(db)
        # Explicit foreign corruption, not an admitted coordinator transition:
        # remove only this type's delete guard, leaving insertion membership intact,
        # then restore the exact declared schema before the retained reader sees it.
        delete_guards = NoDelete.mutation_guards(missing)
        for guard in delete_guards:
            db.execute(f'DROP TRIGGER "{guard.name}"')
        missing.delete(db, owner_lookup=lookup)
        for guard in delete_guards:
            db.execute(guard.sql)
        CoordinationStore.schema_at(source.path).require_schema(db)
    with pytest.raises(IdentityConflict):
        source.store.participants.get(lookup)
    before = CoordinationStore.digest(source.path)
    destination = tmp_path / 'incomplete-participant' / 'coordination.sqlite3'
    with pytest.raises(IdentityConflict):
        with retaining_coordinator(source.path, destination) as original:
            retain_seed(original, delivery)
    assert not destination.exists()
    assert not tuple(destination.parent.iterdir())
    assert CoordinationStore.digest(source.path) == before


@pytest.mark.parametrize('keys,selected_count', (
    (({'execution_id': 'sequence-selected'},), 1),
    ((), 0),
), ids=('lower-audit', 'empty-selection'))
def test_selected_store_keeps_sqlite_high_water_without_rowid_mixin(
    harness_source: HarnessSource, tmp_path: Path,
    keys: tuple[dict[str, object], ...], selected_count: int,
) -> None:
    source = harness_source
    other = ThreadLookup('6' * 32)
    source.store.participants.register(other, committed=True)
    for execution, owner in (('sequence-selected', RECIPIENT_LOOKUP), ('sequence-omitted', other)):
        source.store.create(execution, AcpOrigin, owner, 1)
        source.store.mark_pending(execution, expected_revision=1)
        source.store.start(AttemptStart(
            execution_id=execution, attempt_ordinal=1, owner_lookup=owner, owner_generation=1, token=prepare_fence_token(),
            expected_execution_revision=2, expected_pointer_revision=0,
        ))
        # Actual stored audit rows exercise allocation, not model-stall or native proof.
        with source.store.session.writing() as db:
            cursor = RecoveryAudit(
                execution_id=execution, kind=ModelStalledRecovery,
                reason_code=GivenReasonCode('sequence_control'), sanitized_detail=NoDetail(),
                attempt=1, elapsed_ms=0, observed_at_ms=1000,
            ).insert(db)
            source_high_water = cursor.lastrowid
    assert source_high_water is not None
    with source.store.session.read():
        audits = tuple(RecoveryAudit.select(source.store.session._connection, order_by=('audit_id',)))
    before = CoordinationStore.digest(source.path)
    destination = tmp_path / 'sequence-retained' / 'coordination.sqlite3'
    with retaining_coordinator(source.path, destination) as original:
        original.retain_keys(ExecutionRecord, keys)
    with Coordination(str(destination), clock_ms=lambda: 1000) as retained:
        with retained.session.read():
            assert tuple(RecoveryAudit.select(retained.session._connection, order_by=('audit_id',))) == audits[:selected_count]
        fresh_owner = ThreadLookup('5' * 32)
        retained.participants.register(fresh_owner, committed=True)
        retained.create('sequence-new', AcpOrigin, fresh_owner, 1)
        retained.mark_pending('sequence-new', expected_revision=1)
        retained.start(AttemptStart(
            execution_id='sequence-new', attempt_ordinal=1, owner_lookup=fresh_owner, owner_generation=1, token=prepare_fence_token(),
            expected_execution_revision=2, expected_pointer_revision=0,
        ))
        with retained.session.writing() as db:
            fresh = replace(audits[0], execution_id='sequence-new', audit_id=UnallocatedRowId())
            assert fresh.insert(db).lastrowid == source_high_water + 1
    assert CoordinationStore.digest(source.path) == before


def test_native_membership_query_uses_the_supplied_attachment(
    native_group_source: NativeGroupSource, tmp_path: Path,
) -> None:
    source = native_group_source
    selected = source.native[0]
    before = CoordinationStore.digest(source.path)
    destination = tmp_path / 'membership-query' / 'coordination.sqlite3'
    with retaining_coordinator(source.path, destination) as original:
        # Both table sets exist. Ordinary lookup sees the empty destination;
        # qualification must keep every join on the original attachment.
        assert selected.execution.source_assignments(original.destination, selected.input_id) == ()
        assert selected.execution.source_assignments(
            original.destination, selected.input_id, table_source=original.source,
        ) == (source.claims[0],)
        assert selected.execution.source_assignment_ids(original.destination, selected.input_id) == ()
        assert selected.execution.source_assignment_ids(
            original.destination, selected.input_id, table_source=original.source,
        ) == (source.claims[0].assignment_id,)
    assert CoordinationStore.digest(source.path) == before


# --- test_selected_source_batch.py ---

@pytest.mark.asyncio
async def test_a_mixed_route_wave_turns_one_route_at_a_time(tmp_path, *, cursor_delivery):
    """One selected turn answers originals of one reply route; the rest stay

    pending for their own turns, oldest first. Found when the batch answer
    became one plain text: a wave mixing a direct request and a channel
    request must never share that answer across audiences.
    """
    root = tmp_path / "wire"
    root.mkdir(mode=0o700)
    comms = prepare_native_comms(wire(root))
    for name in ("sender", "receiver"):
        comms.registry.declare(NativeThread(name, frozenset({'team'}), Checkout(tmp_path), process_identity=ProcessIdentity.capture(os.getpid()), model=DeclaredModel('openai-codex/gpt-6-sol')))
    root_id = comms.registry.store.prepare_native_root().namespace
    lookup = comms.registry.require("receiver").incarnation.lookup
    with Coordination(str(root / "coordination.sqlite3")) as store:
        store.participants.register(lookup, committed=True)

        def send(target, body):
            message = publish_initial(comms, "sender", target, body)
            accept_initial(comms.bus, root_id, message.seq, store)
            return message

        direct = send("receiver", "A private question")          # reply route: sender
        channel = send("#team", "A team question")               # reply route: #team
        pending_wires = (direct.seq, channel.seq)
        pending = pending_sealed_assignments(store, lookup)
        assert tuple(row.wire_seq for row in pending) == pending_wires
        async with SelectedParticipant.select(
            comms, store, root_id, "receiver", 0, cursor_delivery=cursor_delivery
        ) as selected:
            assert selected.batch.target == "sender"
            assert tuple(row.wire_seq for row in selected.batch.assignments) == (direct.seq,)
        # The channel original was never claimed by this turn: selection alone
        # settles nothing, so it stays pending for its own turn.
        assert tuple(row.wire_seq for row in
                     pending_sealed_assignments(store, lookup)) == pending_wires


# --- test_sqlite_source_coverage.py ---

@pytest.fixture
def coverage(tmp_path):
    comms = prepare_native_comms(wire(tmp_path))
    with NativeCapture(comms.bus) as boundary:
        root_id = boundary.privacy.namespace
    with Coordination(str(CoordinationStore.path_in(tmp_path))) as store:
        yield SourceCoverage(comms.bus, store, wire_root_id=root_id,
                             recipient_lookup=ThreadLookup("b" * 32))


@pytest.mark.parametrize("declaration", BusRecord.members_with(BusRecord))
def test_native_coverage_uses_delivery_membership_and_keeps_unproven_barrier(
    coverage, declaration, source_reads,
):
    record = coverage.bus.bus.append(lambda seq, db: record_from(
        declaration, Message("author", "worker", "source", InfoKind, seq=seq)))
    result = coverage.read(source_reads=source_reads)
    assert result.blocked_seq == next((row.seq for row in record.deliveries()), None)
    assert result.covered_seq == (0 if record.deliveries() else record.seq)
    assert result.source_prefix.through_seq == record.seq
    assert result.inputs == ()


def test_unstarted_coverage_needs_neither_sender_claim_nor_activation(coverage, source_reads):
    result = coverage.since(UnstartedCursor(), source_reads=source_reads)
    assert result.covered_seq == 0
    assert result.blocked_seq is None
    assert result.inputs == ()
    result.source_prefix.require_start(0)
    with pytest.raises(IdentityConflict):
        result.source_prefix.require_start(1)


def test_captured_prefix_excludes_new_input_without_rejecting_append(coverage, source_reads):
    bus = coverage.bus.bus
    public = bus.append(lambda seq, db: PublicRecord.from_message(
        Message("author", "worker", "history", InfoKind, seq=seq)))
    prefix = SourcePrefix.capture(bus, 0)
    pending = bus.append(lambda seq, db: record_from(
        PrivateRecord, Message("author", "worker", "new input", InfoKind, seq=seq)))
    prefix.require_current(bus)
    result = coverage._read(
        CoveragePage.capture(lookup=coverage.recipient_lookup), prefix, source_reads)
    assert result.covered_seq == public.seq
    assert result.blocked_seq is None
    assert result.inputs == ()
    assert coverage.read(source_reads=source_reads).blocked_seq == pending.seq


def test_prefix_rejects_replaced_database_with_the_same_sequence(coverage, tmp_path):
    bus = coverage.bus.bus
    bus.append(lambda seq, db: PublicRecord.from_message(
        Message("author", "worker", "history", InfoKind, seq=seq)))
    prefix = SourcePrefix.capture(bus, 0)
    replacement = tmp_path / "replacement.sqlite3"
    bus.backup(replacement)
    replacement.replace(bus.path)
    with pytest.raises(IdentityConflict):
        prefix.require_current(bus)


# --- test_team_provider_policy.py ---

def test_no_selected_model_is_an_explicit_provider_case():
    assert NativeArguments(()).provider_type is NoSelectedModel


def test_unknown_provider_is_refused():
    assert NativeArguments(()).with_model("openai-codxe/typo").provider_type is ConfiguredProvider


def test_incomplete_model_cannot_become_the_no_model_case():
    with pytest.raises(IdentityConflict):
        NativeArguments(()).with_model("malformed-model")


# --- test_working_memory_read.py ---

def test_readers_do_not_create_a_missing_store(tmp_path):
    path = tmp_path / "missing" / "coordination.sqlite3"
    segment = local_system("Keep the original instructions.")
    with pytest.raises(FileNotFoundError):
        WorkingMemoryAnnotations.for_segment(
            ReadableStore(path), segment.measured_manifest(), JevClassifier.version())
    assert not path.exists()


def test_file_attribution_is_bounded_by_original_assembly_range():
    first = FileProvenance(path="first-source", sha256="1" * 64)
    second = FileProvenance(path="second-source", sha256="2" * 64)
    a = "Keep source A.\n"
    b = "Keep source B."
    ranges = (ContributionCoordinates.capture(SystemLayerSegment, (first,), 0, a),
              ContributionCoordinates.capture(SystemLayerSegment, (second,), len(a.encode()), b))
    segment = local_system(a + b, ranges)
    manifest = segment.measured_manifest()
    span = ContextSpan(manifest.sha256, ContributionCoordinates.capture(
        SystemLayerSegment, (second,), len(a.encode()), b))
    assert manifest.contains_span(span)
    assert not manifest.contains_span(replace(span,
        coordinates=replace(span.coordinates, provenance=(first,))))
    assert not manifest.contains_span(replace(span,
        coordinates=replace(span.coordinates, offset=0)))
    historical = replace(local_system(a + b), provenance=(first, second))
    assert all(span.coordinates.provenance == (UnattributedProvenance(),)
               for span in historical.public_spans())


