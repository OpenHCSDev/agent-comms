"""Consolidated execution behavioral regression suite (18 modules, 55 tests)."""

import json
import signal
import sqlite3
import pytest
from agent_comms.cli_verbs.cli_commands import ThreadCreatedResult
from agent_comms.errors import RelationViolationError
from agent_comms.execution.process_identity import NoProcess
from agent_comms.execution.process_platform import (
    ProcessIdentity,
    ProcessState,
)
from python_introspect.nominal.field_codec import FieldCodec
from agent_comms.registry.owner_release import OwnerReleaseEvidence
import asyncio
import os
from agent_comms.comms import wire
from agent_comms.coordination.coordinator import Coordination
from agent_comms.coordination.tables.executions import NoPointedExecution
from agent_comms.execution.process_platform import ProcessIdentity
from agent_comms.execution.turn_phase import CancellingPhase, ShutdownPhase
from agent_comms.execution.turn_terminal import InstallStopped, OperatorStopped, OwnerStop
from agent_comms.messaging.message_reference import MessageReference
from agent_comms.messaging.messages import InfoKind, Message
from agent_comms.messaging.routing import (
    MessageRoute,
    NoInstallResume,
    PendingInstallResume,
    ScheduledTurn,
    TurnRouting,
)
from python_introspect.nominal.field_codec import FieldCodec
from agent_comms.nominal.field_codec import GoalId, MessageId, TurnId
from agent_comms.planning.goals import Goal
from agent_comms.projects.checkouts import Checkout
from agent_comms.registry.threads import NativeThread
from agent_comms.storage.maintenance_barrier import MaintenanceBarrier, MaintenanceOperator
from native_backend_fixture import native_backend_fixture
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Annotated
from agent_comms.coordination.errors import StaleFence
from agent_comms.coordination.response import LiveResponseOwner
from agent_comms.execution.pi_vocabulary import HighThinkingLevel
from agent_comms.execution.session_file import RegistrySessionLocation
from agent_comms.execution.turn_lease import NoTurnLease
from python_introspect.nominal import field_codec
from agent_comms.nominal.field_codec import TurnId
from python_introspect.nominal.registration_inheritance import PredicateInheritance
from agent_comms.registry.thread_model import DeclaredModel
from agent_comms.registry.thread_text import GivenThreadText
from agent_comms.registry.threads import NativeThread, Thread
from agent_comms.execution.input_disposition import InputDispositions
from agent_comms.execution.input_key import AcpInputKey
from agent_comms.execution.native_session_files import NativeSessionFiles
from agent_comms.execution.native_session_reopen import NativeSessionIdentity, PiSessionId
from agent_comms.execution.session_revision import (
    MissingInputProofRevision,
    PresentInputProofRevision,
    SessionRevision,
    SessionRevisionUnavailable,
)
from python_introspect.nominal.field_codec import FieldCodec
from agent_comms.nominal.field_codec import InputId, TurnId
from agent_comms.registry.thread_identity import RecordedThreadIncarnation
from stored_inputs import stored_inputs
from agent_comms.cli_verbs.queue_restart import QueueRestartCliCommand
from agent_comms.execution import restart_queue
from agent_comms.execution.launch_root import LaunchRoot
from agent_comms.execution.native_arguments import GivenBinary
from agent_comms.execution.pi_counts import PiCount
from agent_comms.execution.restart_queue import PendingRestart, RestartedRestart
from agent_comms.execution.restart_scope import OwnersNamed
from agent_comms.execution.runtime_observations import AgentInfo, ContextUsageObservation
from agent_comms.messaging.routing import NoTurnRouting
from python_introspect.nominal.field_codec import FieldCodec
from agent_comms.nominal.field_codec import TurnId
from python_introspect.nominal.lifecycle_capability import Active
from agent_comms.transport.owner_connection import socket_path
from collections.abc import Iterator
from cutover.carry_annotation_failure_kinds import AnnotationFailureKinds
from agent_comms.execution.context_prior import UNREAD_CONTEXT
from agent_comms.coordination.database import CoordinationStore, ReadableStore
from agent_comms.coordination.tables.annotations import AnnotationRequestsRow, SpanAnnotationsRow
from agent_comms.coordination.working_memory_annotations import (
    PreviouslyRequestedAnnotation,
    WorkingMemoryAnnotations,
)
from agent_comms.execution.context_store import (
    CapturedContext,
    ContextManifestReference,
    ContextStore,
)
from agent_comms.execution.launch_runtime import LaunchRuntime
from agent_comms.execution.context_provenance import UnattributedProvenance
from agent_comms.execution.turn_context import (
    ContextManifest,
    ContextSpan,
    ContributionCoordinates,
    ObservedDispatchRequest,
    RecordedContextTurn,
    SystemLayerSegment,
    ToolCatalogSegment,
)
from agent_comms.execution.turn_item import PiRequestKey
from agent_comms.execution.working_memory_disclosure import DisclosureState
from agent_comms.installer.commands import InstallCommands
from agent_comms.installer.practice import PracticeCopy, PracticeMeasurement
from agent_comms.installer.probes.carry import Carry
from agent_comms.installer.probes.inputs import SelectedInputsProbe
from agent_comms.installer.refusals import UpgradeRefused
from agent_comms.messaging.bus import Bus
from python_introspect.nominal.field_codec import FieldCodec
from agent_comms.nominal.field_codec import MessageId, TurnId
from agent_comms.planning.task_scope import ProjectTaskScope
from agent_comms.registry.thread_identity import RecordedThreadIncarnation, TurnIdentity
from agent_comms.storage.locked_store import LiveFilesRequest
from agent_comms.task_attachments.task_sources import AnnotationDisclosureGrant
from agent_comms.working_memory.working_memory_labels import (
    HumanLabel,
    JevChoice,
    JevClassifier,
    JevResponse,
    JevUsage,
    ModelLabel,
    QuestionVersion,
)
from agent_comms.working_memory.working_memory_questions import KindQuestion, OtherSpan, SpanAnswer
from agent_comms.working_memory.working_memory_requests import (
    AnnotationBudgetExhausted,
    ClassifierAnswerRejectedAnnotationOutcome,
    ClassifierUnreachableAnnotationOutcome,
    DisclosureRequest,
    SubmittedAnnotationOutcome,
)
from working_memory_fixture import local_system
from agent_comms.execution.build_observation import FileIdentity
from agent_comms.execution.root_host_store import RootHostStore
from agent_comms.execution.root_runtime import RootRuntime
from agent_comms.execution.root_runtime_read import NoRootHost, RecordedRootHost
from agent_comms.messaging.recorded_bus import RecordedBus
from agent_comms.registry.registry_store import RegistryStore
from agent_comms.registry.registry_document import InvalidRegistryDocument
from dataclasses import replace
from agent_comms.coordination.assignment_states import (
    FullPendingAssignment,
    TriagePendingAssignment,
)
from agent_comms.execution.turn_lease import NoTurnRecord
from agent_comms.messaging.channel_targets import CommandTarget
from agent_comms.messaging.display_order import LastActivityThreadSort
from agent_comms.registry.registry_document import ThreadRows
from agent_comms.registry.thread_status import (
    ArchivedThreadStatus,
    StoppedThreadStatus,
)
from bus_record_fixture import prepare_native_comms
from conftest import accept_initial, installed_comms
from agent_comms.coordination.errors import Refused
from agent_comms.execution.acp_extension import GoalChangedUpdate, decode_updates
from agent_comms.execution.native_arguments import GivenArguments, GivenBinary
from python_introspect.nominal.field_codec import FieldCodec
from agent_comms.nominal.field_codec import AcpSessionId
from agent_comms.planning.goal_actions import OwnerInvocable, PausedGoalAction, SetGoalAction
from agent_comms.planning.goal_execution import GoalExecution
from agent_comms.transport.native_tool_transport import AcpUpdateSink
from delivery_owner_fixture import canonical_agent
import subprocess
import sys
from contextlib import AsyncExitStack
from acp.schema import PromptRequest, TextContentBlock
from agent_comms.execution.acp import CommsAgent
from agent_comms.errors import RelationViolationError, UnregisteredThreadError
from agent_comms.execution.owner_protocol import OwnerFailure, OwnerLine
from agent_comms.storage.private_path import PrivateSocketRole
from agent_comms.transport.owner_connection import AnyOwner, CapturedOwner, socket_path
from agent_comms.transport.runtime_requests import GoalHistoryRuntimeRequest
from served_requests import served
from agent_comms.execution.selected.tool_broker import selected_extension
from acp import RequestError
from acp.agent.router import build_agent_router
from acp.schema import SessionInfoUpdate
from agent_comms.execution.acp import CommsAgent, CommsClient
from agent_comms.execution.questions import CancelledAnswer, PermissionQuestion
from agent_comms.nominal.field_codec import AcpSessionId
from agent_comms.transport.owner_connection import NoControllerToken
from asked_person_fixture import run_permission_question
from conftest import installed_comms
from functools import partial
from agent_comms.coordination.session import NativeCapture
from agent_comms.messaging.envelope_claim_transitions import NativeClaim, WakeClaims
from agent_comms.messaging.messages import ClaimNoticeKind
from agent_comms.nominal.field_codec import ClaimId, InputId, TurnId
from agent_comms.registry.thread_status import (
    RunningThreadStatus,
    StoppedThreadStatus,
)
import pwd
from agent_comms.execution.test_lease import (
    GithubActionsTestLease,
    HostTestLease,
    InheritedTestRun,
    TestLease,
)
from acp.schema import NewSessionResponse
from agent_comms.execution.acp_extension import CoordinationChangedUpdate, decode_updates
from agent_comms.execution.agent_event_updates import (
    AcpEventConsumer,
    Routed,
    RoutedTurnEventConsumer,
)
from agent_comms.execution.agent_events import Chunk
from agent_comms.execution.text_route_update import TextRouteUpdate
from agent_comms.messaging.routing import MessageRoute
from agent_comms.nominal.field_codec import AcpSessionId, TurnId
from agent_comms.execution.pi_payloads import (
    PiToolResult,
    PublishedMessageToolDetails,
    ToolResultMessage,
)
from agent_comms.execution.transcript_routes import TranscriptProjection
from agent_comms.execution.tool_results import (
    NoSentMessage,
    NoToolDiff,
    ToolDiff,
    tool_result_content,
)
from agent_comms.transcript.transcript_events import SentTranscript
from agent_comms.transport.tool_caller import ThreadCaller
from agent_comms.transport.tool_declaration import ToolDeclaration
from agent_comms.transport.tool_invocation import invoke_tool
from bus_history import read_history
from conftest import installed_comms, transcript_records
from agent_comms.execution.transcript_routes import DisplayText, SentInputText, TranscriptProjection
from agent_comms.execution.native_transcript import NativeTranscript
from agent_comms.execution.turn_item import (
    FreshNativeId,
    FreshNativeIdText,
)
from agent_comms.messaging.routing import ScheduledTurn, TurnRouting
from agent_comms.transcript.transcript_events import UserTranscript
from bus_record_fixture import FIRST_INPUT_ID, SECOND_INPUT_ID, THIRD_INPUT_ID
from agent_comms.execution.transcript_sources import LaterThan, Through


# --- test_process_state.py ---

@pytest.mark.parametrize("process, wire", [(NoProcess(), None), (ProcessIdentity(123, 456), {"pid": 123, "start_time": 456})])
def test_process_field_keeps_null_or_exact_record(process, wire):
    assert FieldCodec.encode(process, ProcessState) == wire
    assert FieldCodec.decode(ProcessState, wire) == process
    assert json.dumps(FieldCodec.encode(process, ProcessState)) == json.dumps(wire)


@pytest.mark.parametrize("process", [NoProcess(), ProcessIdentity(123, 456)])
def test_thread_creation_result_carries_the_process_state(process):

    result = ThreadCreatedResult("worker", process)
    assert FieldCodec.decode(ThreadCreatedResult, FieldCodec.encode(result)) == result


@pytest.mark.parametrize("wire", [False, 0, {}, {"pid": 0, "start_time": 1}, {"pid": True, "start_time": 1}])
def test_process_field_rejects_non_identity_shapes(wire):
    with pytest.raises((ValueError, TypeError)):
        FieldCodec.decode(ProcessState, wire)


def test_unstarted_process_does_not_signal():
    process = NoProcess()
    assert not process.alive()
    assert not process.offline()
    assert process.allows_owner_start()
    assert not process.runs_here()
    process.signal(signal.SIGTERM)
    process.require_release_by(ProcessIdentity(123, 456))
    with pytest.raises(RelationViolationError):
        process.require("never started")


@pytest.mark.parametrize("process, expected", [(NoProcess(), (None, "null")),
    (ProcessIdentity(123, 456), ('{"pid":123,"start_time":456}', "text"))])
def test_release_rows_preserve_sql_null_and_record(process, expected):
    row = OwnerReleaseEvidence("owner", 1.0, process, 1, 2)
    with sqlite3.connect(":memory:") as db:
        OwnerReleaseEvidence.create(db)
        row.insert(db)
        encoded, kind = db.execute(
            f'SELECT process_identity, typeof(process_identity) FROM "{OwnerReleaseEvidence.declared_name}"'
        ).fetchone()
        assert (encoded, kind) == expected
        assert OwnerReleaseEvidence.one(db, name="owner") == row


# --- test_project_resume.py ---

def declared_owner(tmp_path):
    old, new = tmp_path / "old", tmp_path / "new"
    old.mkdir()
    new.mkdir()
    comms = wire(tmp_path / "wire")
    comms.registry.declare(NativeThread('owner', frozenset(), Checkout(old), process_identity=ProcessIdentity.capture(os.getpid())))
    return comms, old, new


def test_project_change_while_idle_owes_no_turn(tmp_path):
    comms, _old, new = declared_owner(tmp_path)
    assert comms.threads.set_project(comms.registry.require("owner").incarnation, str(new)).changed
    assert not comms.registry.require("owner").project_resume_due


def test_project_change_during_turn_is_recorded_until_the_next_turn_starts(tmp_path):
    comms, old, new = declared_owner(tmp_path)
    turn = comms.agents.begin_turn("owner", TurnId('1056fa0e005902e019b8d1d4fd75d3cb'))
    comms.threads.set_project(comms.registry.require("owner").incarnation, str(new))
    assert comms.registry.require("owner").project_resume_due
    assert comms.agents.finish_turn(turn.turn_lease)
    # The turn ended and nothing ran afterwards: the registry still says so,
    # also for an owner that registers this thread again later.
    comms.registry.declare(NativeThread('owner', frozenset(), Checkout(new), process_identity=ProcessIdentity.capture(os.getpid())))
    current = comms.registry.require("owner")
    assert current.project_resume_due and current.worktree == Checkout(new)
    following = comms.agents.begin_turn("owner", TurnId('bf5eb504b7221133c4f3cf2aa87008a3'))
    assert following.thread.worktree == Checkout(new)
    assert not comms.registry.require("owner").project_resume_due
    assert comms.agents.finish_turn(following.turn_lease)


def test_cancelled_turn_withdraws_the_recorded_resume(tmp_path):
    comms, _old, new = declared_owner(tmp_path)
    turn = comms.agents.begin_turn("owner", TurnId('1056fa0e005902e019b8d1d4fd75d3cb'))
    comms.threads.set_project(comms.registry.require("owner").incarnation, str(new))
    comms.agents.transition_turn(turn.turn_lease, CancellingPhase())
    assert comms.agents.finish_turn(turn.turn_lease)
    current = comms.registry.require("owner")
    assert not current.project_resume_due and current.install_resume == NoInstallResume() and current.worktree == Checkout(new)


def test_install_shutdown_records_resume_until_next_turn_starts(tmp_path):
    comms, old, _new = declared_owner(tmp_path)
    reply_routing = TurnRouting(
        (MessageReference(7, MessageId.mint("reply")),),
        MessageRoute("owner", ("#comms",)),
    )
    turn = comms.agents.begin_turn(
        "owner", TurnId('1056fa0e005902e019b8d1d4fd75d3cb'), routing=reply_routing,
    )
    comms.agents.transition_turn(turn.turn_lease, ShutdownPhase())
    assert comms.agents.finish_turn(turn.turn_lease)
    current = comms.registry.require("owner")
    assert current.install_resume == PendingInstallResume(reply_routing)
    assert current.owes_install_resume

    # Re-registering the owner on restart inherits the pending install resume and its routing.
    comms.registry.declare(NativeThread('owner', frozenset(), Checkout(old), process_identity=ProcessIdentity.capture(os.getpid())))
    restarted = comms.registry.require("owner")
    assert restarted.install_resume == PendingInstallResume(reply_routing)
    assert restarted.owes_install_resume

    # An autonomous install resume yields to an active goal, while a reply-routed one still resumes.
    with_goal = NativeThread(
        'owner', frozenset(), Checkout(old),
        goal=Goal("continue work", GoalId.mint(), 0),
        install_resume=PendingInstallResume(),
    )
    assert not with_goal.owes_install_resume
    with_goal_reply = NativeThread(
        'owner', frozenset(), Checkout(old),
        goal=Goal("continue work", GoalId.mint(), 0),
        install_resume=PendingInstallResume(reply_routing),
    )
    assert with_goal_reply.owes_install_resume

    following = comms.agents.begin_turn("owner", TurnId('bf5eb504b7221133c4f3cf2aa87008a3'))
    assert comms.registry.require("owner").install_resume == NoInstallResume()
    assert comms.agents.finish_turn(following.turn_lease)


async def test_owner_stop_distinguishes_install_maintenance_from_manual_stop(tmp_path):
    barrier = MaintenanceBarrier(tmp_path / "registry.json")
    manual = OwnerStop(barrier)
    manual.request()
    assert type(manual.terminal) is OperatorStopped
    assert manual.terminal.cancellation_phase() == CancellingPhase()

    held = barrier.begin(MaintenanceOperator.current())
    try:
        during_install = OwnerStop(barrier)
        during_install.request()
        assert type(during_install.terminal) is InstallStopped
        assert during_install.terminal.cancellation_phase() == ShutdownPhase()
        assert isinstance(ScheduledTurn.resuming_after_install(), ScheduledTurn)
    finally:
        barrier.clear(held)


async def test_message_after_project_change_starts_a_turn_in_the_new_project(tmp_path, native_runtime_package):
    """The live failure: a direct message's turn changed project, then no turn ever started."""
    async with native_backend_fixture(tmp_path, package=native_runtime_package) as native:
        await native.author_history()
        second = tmp_path / "second"
        second.mkdir()
        async with native.open_owner(auto_wake=True) as (agent, session):
            comms = agent._comms
            comms.threads.claim_thread("sender", tags=frozenset(), worktree=Checkout(native.project))
            sent = []

            def reply(message):
                return json.dumps(FieldCodec.encode((Message(
                    agent.sessions.require(session), message.exact_reply_target, f"Reply {len(sent)}",
                    InfoKind, timestamp=0,
                ),)))

            def change_project_and_send_again():
                changed = comms.threads.set_project(comms.registry.require(session).incarnation, str(second))
                sent.append(comms.messaging.send("sender", session, "Second message").message)
                return changed

            class ChangeProjectDuringFirstTurn:
                changed = None

                async def wait(self):
                    if self.changed is None:
                        assert comms.registry.require(session).executing
                        self.changed = await Coordination.run_worker(change_project_and_send_again)
                    else:
                        native.provider.text = reply(sent[1])
                    return True

            sent.append(comms.messaging.send("sender", session, "First message").message)
            native.provider.text = reply(sent[0])
            gate = native.provider.response_gate = ChangeProjectDuringFirstTurn()
            try:
                await agent.inputs.drain_inbox(session)
                async with asyncio.timeout(60):
                    while native.provider.posts < 2 or agent.turns.turn_state(session).active.phase.busy:
                        await asyncio.sleep(0.01)
            finally:
                native.provider.response_gate = None
            assert gate.changed.changed
            thread = comms.registry.require(session)
            assert thread.worktree == Checkout(second) and not thread.executing
            # The turn that changed project recorded its result: this owner's
            # coordination pointer is free, so later messages can start turns.
            with Coordination(str(comms.root / "coordination.sqlite3")) as store:
                participant = store.participants.get(thread.incarnation.lookup)
                assert participant.pointer.execution_id == NoPointedExecution()
            # The second message's turn started in the new project.
            assert str(second) in json.dumps(native.provider.requests[-1])
            assert not thread.project_resume_due


# --- test_registration_inheritance.py ---

def test_unchanged_registration_retains_creation_allocation():
    incoming = NativeThread('fresh', frozenset(), Checkout(Path('/wt')))
    assert incoming.for_registration("fresh", None) is incoming
    renamed = incoming.for_claim("allocated")
    assert renamed.created_at is incoming.created_at
    assert renamed.created_at.distinct_from({incoming.created_at}) > incoming.created_at


def test_declared_new_inheritance_case_needs_no_registration_consumer_edit(thread_registration):
    class InheritUnsetCount(PredicateInheritance):
        @staticmethod
        def inherits(incoming: object) -> bool:
            return incoming == -1

    @dataclass(frozen=True, slots=True)
    class CountedThread(Thread):
        count: Annotated[int, field_codec.RegistrationPolicy(InheritUnsetCount)] = -1

    previous = CountedThread('owner', frozenset(), '/wt', created_at=42.0, count=9,
                             storage_roots=thread_registration.storage_rule.initial_roots('owner'))
    omitted = replace(previous, count=-1)
    assert omitted.for_registration("owner", previous) == previous
    explicit = replace(previous, count=0)
    assert explicit.for_registration("owner", previous) is explicit


def test_registry_redeclaration_inherits_metadata_but_respects_explicit_values(tmp_path):
    comms = wire(tmp_path)
    initial = NativeThread(
        "owner",
        frozenset({"team"}),
        Checkout(Path('/old')),
        session_file=RegistrySessionLocation.from_path(str(tmp_path / "session.jsonl"), comms.root),
        model=DeclaredModel('provider/model'),
        thinking_level=HighThinkingLevel,
        auto_title_pending=True,
        title=GivenThreadText("retained"))
    initial = replace(initial, worktree=Checkout(tmp_path))
    initial = comms.registry.declare(initial)
    comms.registry.declare(NativeThread('owner', frozenset(), Checkout(tmp_path)))
    restored = comms.registry.require("owner")
    assert restored == initial
    assert restored.incarnation == initial.incarnation
    updated = replace(restored, tags=frozenset({"new"}), title=GivenThreadText(""), auto_title_pending=False)
    comms.registry.declare(updated)
    current = comms.registry.require("owner")
    assert current.tags == frozenset({"new"}) and current.title == GivenThreadText("")
    assert current.auto_title_pending  # Existing pending ownership is retained, not reset.
    assert current.incarnation == initial.incarnation
    assert current.channel_scope_generation == restored.channel_scope_generation + 1


def test_operational_alias_redeclaration_returns_preserved_current_owner(tmp_path):
    comms = wire(tmp_path)
    first = comms.registry.declare(NativeThread('before', frozenset({'team'}), Checkout(tmp_path)))
    comms.registry.rename("before", "after")
    returned = comms.registry.declare(NativeThread('before', frozenset(), Checkout(tmp_path), title=GivenThreadText('new')))
    assert returned == comms.registry.require("after")
    assert returned.incarnation.created_at == first.created_at
    assert returned.name == "after" and returned.tags == first.tags
    assert returned.title == GivenThreadText("new")


def test_project_round_trip_excludes_current_project_from_history(tmp_path):
    first, second = tmp_path / 'a', tmp_path / 'b'
    first.mkdir()
    second.mkdir()
    comms = wire(tmp_path / 'wire')
    original = comms.registry.declare(NativeThread('owner', frozenset(), Checkout(first)))
    comms.threads.set_project(original.incarnation, str(second))
    comms.threads.set_project(original.incarnation, str(first))
    current = comms.registry.require('owner')
    assert current.worktree == Checkout(first)
    assert current.earlier_projects == (Checkout(second),)


def test_project_change_retains_executing_source_but_refuses_another_input(tmp_path):
    old, new = tmp_path / 'old', tmp_path / 'new'
    old.mkdir()
    new.mkdir()
    comms = wire(tmp_path / 'wire')
    comms.registry.declare(NativeThread('owner', frozenset(), Checkout(old), process_identity=ProcessIdentity.capture(os.getpid())))
    original = comms.agents.begin_turn('owner', TurnId('ab87f599dc0a50a56b7c65de71c39426'))
    try:
        comms.threads.set_project(original.thread.incarnation, str(new))
        with pytest.raises(StaleFence):
            original.require_snapshot(comms.registry.snapshot(), 'New input refused')
        saved = str(old / 'native.jsonl')
        observed = comms.registry.attach_native_session(original, saved)
        current = comms.registry.require('owner')
        assert current.worktree == Checkout(new) and current.earlier_projects == (Checkout(old),)
        assert current.session_file == observed.thread.session_file == RegistrySessionLocation.from_path(saved, comms.root)
        assert observed.thread.worktree == Checkout(old)
        assert observed.turn_lease == original.turn_lease == current.turn_lease
        # Later native observations use the same source and preserve old -> new.
        observed = comms.registry.attach_native_session(observed, saved)
        assert observed.thread.worktree == Checkout(old)
        with pytest.raises(StaleFence):
            observed.require_snapshot(comms.registry.snapshot(), 'New input refused')
        LiveResponseOwner(thread=observed.thread,
            claimed_generation=original.claimed_generation).require_snapshot(
                comms.registry.snapshot(), 'Original reply publication')
    finally:
        assert comms.agents.finish_turn(original.turn_lease)
    assert comms.registry.require('owner').turn_lease == NoTurnLease()


def test_source_publication_refuses_unrecorded_project_replacement(tmp_path):
    comms = wire(tmp_path)
    comms.registry.declare(NativeThread('owner', frozenset(), Checkout(tmp_path / 'old'), process_identity=ProcessIdentity.capture(os.getpid())))
    original = comms.agents.begin_turn('owner', TurnId('ab87f599dc0a50a56b7c65de71c39426'))
    current = comms.registry.require('owner')
    comms.registry.register(replace(current, worktree=Checkout(tmp_path / 'other')))
    before = comms.registry.store.path.read_bytes()
    with pytest.raises(StaleFence):
        comms.registry.attach_native_session(original, str(tmp_path / 'native.jsonl'))
    assert comms.registry.store.path.read_bytes() == before
    assert comms.agents.finish_turn(original.turn_lease)


# --- test_reservation_rules.py ---

FIRST_KEY = AcpInputKey(InputId.mint())


SECOND_KEY = AcpInputKey(InputId.mint())


def test_session_observation_preserves_source_and_distinguishes_unreadable_proof(tmp_path):
    import sqlite3


    session = tmp_path / "session.jsonl"
    session.write_text("{}\n")
    files = NativeSessionFiles.for_identity(
        NativeSessionIdentity(PiSessionId("revision-test"), str(session)),
        root=tmp_path / "bus", owner=RecordedThreadIncarnation("owner", 1.0),
    )
    absent = SessionRevision.observe(files).require_available()
    assert isinstance(absent.input_proof, MissingInputProofRevision)
    assert absent.current(files)
    assert absent.native.size == session.stat().st_size
    proof = files.input_proof
    files.prepare_private_directory(proof.parent)
    with sqlite3.connect(proof) as db:
        db.execute("CREATE TABLE original_context (input_id TEXT)")
    present = SessionRevision.observe(files).require_available()
    assert isinstance(present.input_proof, PresentInputProofRevision)
    assert not absent.current(files)
    assert not present.matches(absent)
    assert FieldCodec.decode(SessionRevision, FieldCodec.encode(present)) == present
    session.write_text("{}\n{}\n")
    appended = SessionRevision.observe(files).require_available()
    assert appended.input_proof == present.input_proof
    assert not present.current(files)
    encoded = FieldCodec.encode(present)
    encoded["native"]["size"] = True
    with pytest.raises(ValueError):
        FieldCodec.decode(SessionRevision, encoded)
    with pytest.raises(ValueError):
        FieldCodec.decode(SessionRevision, [[1, 2, 3, 4, 5], None])
    # A real stat error must not be called absent or match a reserved source.
    proof.rename(tmp_path / "original-proof.sqlite3")
    proof.symlink_to(proof.name)
    unavailable = SessionRevision.observe(files)
    assert not unavailable.matches(present)
    with pytest.raises(SessionRevisionUnavailable) as error:
        unavailable.require_available()
    assert isinstance(error.value.__cause__, OSError)
    session.unlink()
    assert not present.current(files)


def test_plural_originals_preserve_order_and_bind_without_partial_transition(tmp_path):
    owner = "project"
    inputs = InputDispositions(tmp_path)
    keys = (FIRST_KEY, SECOND_KEY)
    for key, text in zip(keys, ("first", "second"), strict=True):
        inputs.record(key, seq=None, owner=owner, claim_scope=1, target=owner, text=text)
    assert tuple(row.source_text for row in stored_inputs(inputs.root).originals(keys)) == ("first", "second")
    assert inputs.bind(
        keys[1],
        claim_scope=1,
        turn_id=TurnId('d9298a10d1b0735837dc4bd85dac641b'),
        native_id=InputId("a" * 32),
        text="second",
    )
    before = stored_inputs(inputs.root)
    assert not inputs.bind_originals(
        keys,
        claim_scope=1,
        turn_id=TurnId('9b473845f684444f80a26586ae298d2b'),
        native_id=InputId("b" * 32),
        text="first\n\nsecond",
    )
    assert stored_inputs(inputs.root) == before
    assert stored_inputs(inputs.root).lookup(keys[0]).accepts_reservation()


# --- test_restart.py ---

async def test_real_idle_owner_is_replaced_without_losing_session(
        tmp_path, monkeypatch, native_runtime_package, source_programs):
    async with native_backend_fixture(tmp_path, package=native_runtime_package) as native:
        source_programs.bind(native.project)
        monkeypatch.setenv('AGENT_COMMS_AGENT_MODELS', 'response-local/fixture')
        comms = wire(native.root)
        with LaunchRoot.from_path(comms.root).selected():
            comms.registry.declare(NativeThread(
                'worker', frozenset(), Checkout(native.project), session_file=RegistrySessionLocation.from_path(str(native.session), comms.root)))
            comms.agents.observe_runtime_info('worker', ContextUsageObservation(
                context_used=PiCount.from_wire(23)))
            comms.agents.observe_runtime_info('worker', AgentInfo(
                model=DeclaredModel('response-local/fixture'), context_size=PiCount.from_wire(100)))
            comms.ledger.merge({'saved': {'worker': ['work remains', 23]}}, 'worker')
            metadata = comms.agents.runtime_info.path.read_bytes()
            collaboration = comms.ledger.path.read_bytes()
            owner = await asyncio.to_thread(comms.owners.ensure_owner, 'worker', agent_bin='pi')
            process = owner.require_process()

            async def ready(pid):
                async with asyncio.timeout(10):
                    while not socket_path(comms.root, pid).exists():
                        assert comms.registry.require('worker').process_alive
                        await asyncio.sleep(.05)

            try:
                await ready(process.pid)
                results = await asyncio.to_thread(
                    comms.owners.restart_owners, OwnersNamed(('worker',)), agent_bin=GivenBinary('pi'))
                assert results[0].previous_pid == process.pid
                assert results[0].pid != process.pid
                assert not owner.process_alive
                await ready(results[0].pid)
                assert comms.registry.require('worker').session_file == RegistrySessionLocation.from_path(str(native.session), comms.root)
                assert not comms.registry.require('worker').executing
                assert comms.agents.runtime_info.path.read_bytes() == metadata
                assert comms.ledger.path.read_bytes() == collaboration
                reopened = wire(comms.root)
                assert reopened.agents.agent_info_of('worker').context_used == PiCount.from_wire(23)
                assert FieldCodec.encode(reopened.ledger.read())['saved'] == {'worker': ['work remains', 23]}
                assert native.provider.posts == 0
            finally:
                await asyncio.to_thread(comms.owners.stop, 'worker')


async def test_busy_owner_restart_queues_and_runs_at_idle(
        tmp_path, monkeypatch, native_runtime_package, source_programs):
    async with native_backend_fixture(tmp_path, package=native_runtime_package) as native:
        source_programs.bind(native.project)
        monkeypatch.setenv('AGENT_COMMS_AGENT_MODELS', 'response-local/fixture')
        comms = wire(native.root)
        with LaunchRoot.from_path(comms.root).selected():
            session = RegistrySessionLocation.from_path(str(native.session), comms.root)
            comms.registry.declare(NativeThread('worker', frozenset(), Checkout(native.project),
                                          session_file=session))
            owner = await asyncio.to_thread(comms.owners.ensure_owner, 'worker', agent_bin='pi')
            process = owner.require_process()
            try:
                async with asyncio.timeout(10):
                    while not socket_path(comms.root, process.pid).exists():
                        await asyncio.sleep(.05)
                # The worker's own begin-turn transaction, so the live owner holds the turn.
                with comms.registry.store.editing() as edit:
                    leased, _ = edit.lease_turn(
                        edit.original.snapshot.require_active('worker'), TurnId.mint(), NoTurnRouting())
                    edit.commit()
                assert comms.registry.require('worker').executing

                queued = QueueRestartCliCommand(name='worker').apply(comms).restart
                assert queued.state == PendingRestart()
                queue_store = restart_queue.RestartQueue(comms.root)
                incarnation = comms.registry.require('worker').incarnation.require_recorded()
                await asyncio.to_thread(queue_store.step, comms)
                assert queue_store.history(incarnation) == [queued]
                assert comms.registry.require('worker').require_process() == process

                comms.registry.release_turn(leased.require_turn_lease())
                # Wait out the queue's own active states, then name where it settled: a
                # blocked or uncertain restart reports its reason instead of a bare timeout.
                async with asyncio.timeout(30):
                    while queue_store.history(incarnation)[-1].state.items_with(Active, queued):
                        await asyncio.to_thread(queue_store.step, comms)
                        await asyncio.sleep(.1)
                settled = queue_store.history(incarnation)[-1]
                assert settled.state.items_with(RestartedRestart, settled), settled
                assert comms.registry.require('worker').require_process() != process
            finally:
                await asyncio.to_thread(comms.owners.stop, 'worker')


# --- test_retained_annotations.py ---

@dataclass(frozen=True)
class AnnotationSource:
    store: Coordination
    context: CapturedContext
    grant: AnnotationDisclosureGrant
    selected_requests: tuple[DisclosureRequest, ...]

    @property
    def path(self) -> Path:
        return self.store.session.path

    @property
    def reference(self) -> ContextManifestReference:
        return ContextManifestReference(self.context.source, self.context.record_id)


def completed_label(
    store: Coordination, request: DisclosureRequest,
    grant: AnnotationDisclosureGrant, identifier: str,
) -> ModelLabel:
    original = store.annotations.reserve(request, grant)
    answers = request.question.question.answer_family.members_with(SpanAnswer)
    choice = JevChoice('choice', OtherSpan.declared_name, 0.5,
                       {answer.declared_name: 1 / len(answers) for answer in answers})
    response = JevResponse(identifier, request.classifier.pin, 'fixture',
                           {request.question.question.declared_name: choice}, JevUsage(0, 3, 1))
    label = choice.label(request.span, request.question, request.classifier, response)
    store.annotations.complete(original, response, label)
    return label


def disclosed_request(
    segment: SystemLayerSegment, span: ContextSpan, grant: MessageReference,
) -> DisclosureRequest:
    return DisclosureRequest.capture(
        span, JevClassifier.version(), KindQuestion,
        DisclosureState.capture(segment, span, KindQuestion), grant,
    )


@pytest.fixture
def annotation_source(tmp_path: Path) -> Iterator[AnnotationSource]:
    root = tmp_path / 'annotation-source'
    comms = wire(root)
    # The ordinary bus owner supplies the original empty bus, not a reminted
    # destination source. Nothing here sends a message or contacts a provider.
    with comms.bus.bus.reading(), InputDispositions(root).snapshot():
        pass
    owner = RecordedThreadIncarnation('Fixture', 17001.0)
    author = RecordedThreadIncarnation('FixtureHuman', 17002.0)
    reference = MessageReference(1, MessageId.mint('stored-annotation-grant'))
    grant = AnnotationDisclosureGrant(
        scope=ProjectTaskScope(project=Checkout(tmp_path)), subject=reference,
        source_user=author, recipient=owner, per_hour=8, segments=(SystemLayerSegment,),
    )
    texts = ('Still submitted.\n', 'Recorded failure.\n', 'Original answer.')
    positions = []
    offset = 0
    for text in texts:
        positions.append(ContributionCoordinates.capture(
            SystemLayerSegment, (UnattributedProvenance(),), offset, text,
        ))
        offset += len(text.encode())
    segment = local_system(''.join(texts), tuple(positions))
    spans = segment.public_spans()
    manifest = ContextManifest(
        thread=owner, turn=RecordedContextTurn(TurnId('1' * 32), TurnIdentity(owner, 1)),
        segments=(segment.measured_manifest(),), counter='fixture-counter',
        request_id=ObservedDispatchRequest(PiRequestKey('fixture-annotation-context')),
    )
    captured = ContextStore(root).record_after(UNREAD_CONTEXT, manifest)
    with Coordination(str(CoordinationStore.path_in(root)), clock_ms=lambda: 1000) as store:
        requests = tuple(disclosed_request(segment, span, reference) for span in spans)
        store.annotations.reserve(requests[0], grant)
        failed = store.annotations.reserve(requests[1], grant)
        store.annotations.fail(failed, ClassifierUnreachableAnnotationOutcome())
        model = completed_label(store, requests[2], grant, 'fixture-answer')
        # Stored correction data tests precedence, not human/publication authority.
        correction = HumanLabel.correct(model, OtherSpan, author)
        old_request = replace(requests[2], question=QuestionVersion(question=KindQuestion, sha256='b' * 64))
        completed_label(store, old_request, grant, 'fixture-old-question')
        other_version = replace(model.classifier, pin=model.classifier.pin + '-fixture-other')
        other_reference = MessageReference(2, MessageId.mint('stored-other-classifier-grant'))
        other_grant = replace(grant, subject=other_reference, classifier=other_version)
        other_request = replace(requests[2], classifier=other_version, grant=other_reference)
        completed_label(store, other_request, other_grant, 'fixture-other-classifier')
        other_segment = local_system('Not in the selected context.')
        other_span, = other_segment.public_spans()
        other_usage = disclosed_request(other_segment, other_span, reference)
        completed_label(store, other_usage, grant, 'fixture-same-grant-other-context')
        unused_reference = MessageReference(3, MessageId.mint('stored-unused-grant'))
        unused_grant = replace(grant, subject=unused_reference)
        store.annotations.reserve(replace(other_usage,
            question=QuestionVersion(question=KindQuestion, sha256='c' * 64), grant=unused_reference), unused_grant)
        foreign_span = ContextSpan(segment.sha256, ContributionCoordinates.capture(
            ToolCatalogSegment, (UnattributedProvenance(),), 1, 't',
        ))
        assert not segment.measured_manifest().contains_span(foreign_span)
        with store.session.writing() as db:
            SpanAnnotationsRow(label=correction, created_at_ms=1000).insert(db)
            SpanAnnotationsRow(label=replace(model, span=foreign_span), created_at_ms=1000).insert(db)
        yield AnnotationSource(store, captured, grant, (*requests, old_request, other_request))


def test_selected_context_copy_preserves_answers_versions_outcomes_and_grant_usage(
    annotation_source: AnnotationSource, tmp_path: Path,
) -> None:
    source = annotation_source
    before = CoordinationStore.digest(source.path)
    contexts_before = ContextStore(source.path.parent).path.read_bytes()
    expected = WorkingMemoryAnnotations.for_context(
        ReadableStore(source.path), (source.context.value,), JevClassifier.version(),
    )
    assert len(expected) == 2
    copy = PracticeCopy(source.path.parent, tmp_path / 'selected-annotations')
    copy.include((Bus.path_in(source.path.parent), InputDispositions.path_in(source.path.parent)))
    copy.include_contexts((), requests=(source.reference,), maximum_bytes=8 * 2**20)
    copy.include_inputs((), maximum_bytes=8 * 2**20)
    retained_path = CoordinationStore.path_in(copy.path)
    assert WorkingMemoryAnnotations.for_context(
        ReadableStore(retained_path), (source.context.value,), JevClassifier.version(),
    ) == expected
    with source.store.session.read():
        db = source.store.session._connection
        originals = tuple(AnnotationRequestsRow.select(db, order_by=('id',)))
        labels = tuple(SpanAnnotationsRow.select(db, order_by=('id',)))
        usage = AnnotationRequestsRow.requests_since(db, source.grant.subject, 0)
    with Coordination(str(retained_path)) as retained:
        with retained.session.read():
            db = retained.session._connection
            rows = tuple(AnnotationRequestsRow.select(db, order_by=('id',)))
            assert rows == tuple(row for row in originals
                if row.request.grant in {request.grant for request in source.selected_requests})
            assert tuple(SpanAnnotationsRow.select(db, order_by=('id',))) == tuple(
                row for row in labels if row.label.span.coordinates.kind is SystemLayerSegment)
            assert AnnotationRequestsRow.requests_since(db, source.grant.subject, 0) == usage == 5
        for request in source.selected_requests[:3]:
            with pytest.raises(PreviouslyRequestedAnnotation):
                retained.annotations.reserve(request, source.grant)
        # The exact grant-wide count, including the unselected context, decides
        # the same budget refusal on source and retained data; no request is sent.
        exhausted = replace(source.grant, per_hour=usage)
        with pytest.raises(AnnotationBudgetExhausted):
            exhausted.require_budget(usage)
    assert CoordinationStore.digest(source.path) == before
    assert ContextStore(source.path.parent).path.read_bytes() == contexts_before


def test_effective_annotations_require_an_original_allocated_row_id(
    annotation_source: AnnotationSource,
) -> None:
    source = annotation_source
    with source.store.session.read():
        stored = SpanAnnotationsRow.select(
            source.store.session._connection, order_by=('id',),
        )[0]
    assert SpanAnnotationsRow.effective((stored,)) == stored.label
    unstored = SpanAnnotationsRow(label=stored.label, created_at_ms=stored.created_at_ms)
    with pytest.raises(TypeError):
        SpanAnnotationsRow.effective((unstored,))


def test_context_selection_cannot_follow_finalized_coordinator_evidence(
    annotation_source: AnnotationSource, tmp_path: Path,
) -> None:
    source = annotation_source
    before = CoordinationStore.digest(source.path)
    copy = PracticeCopy(source.path.parent, tmp_path / 'wrong-selection-order')
    copy.include((Bus.path_in(source.path.parent), InputDispositions.path_in(source.path.parent)))
    copy.include_inputs((), maximum_bytes=8 * 2**20)
    with pytest.raises(UpgradeRefused):
        copy.include_contexts((), requests=(source.reference,), maximum_bytes=8 * 2**20)
    assert not ContextStore(copy.path).path.exists()
    assert CoordinationStore.digest(source.path) == before


def test_selected_annotation_materialization_writes_only_the_private_target(
    annotation_source: AnnotationSource, tmp_path: Path,
) -> None:
    source = annotation_source
    root = source.path.parent
    before = CoordinationStore.digest(source.path)
    contexts_before = ContextStore.digest(ContextStore.path_in(root))
    expected = WorkingMemoryAnnotations.for_context(
        ReadableStore(source.path), (source.context.value,), JevClassifier.version(),
    )
    comms = wire(root)
    gate = MaintenanceBarrier(comms.registry.store.path)
    held = gate.retarget(gate.begin(MaintenanceOperator.current()), LaunchRuntime.running())
    copy = PracticeCopy(root, tmp_path / 'captured-annotations')
    try:
        probe = SelectedInputsProbe(
            root, copy.path, 8 * 2**20, requests=(source.reference,),
        )
        with held.holding(), InstallCommands() as commands:
            measured = commands.probe(
                probe, LaunchRuntime.running().interpreter, cwd=tmp_path,
            )
        assert measured == PracticeMeasurement.capture(copy.path)
        contexts = ContextStore(copy.path).original_segments()
        retained = WorkingMemoryAnnotations.for_segments(
            ReadableStore(CoordinationStore.path_in(copy.path)), contexts, JevClassifier.version(),
        )
        assert retained == expected
        assert CoordinationStore.digest(source.path) == before
        assert ContextStore.digest(ContextStore.path_in(root)) == contexts_before
    finally:
        gate.clear(held)


def test_a_failure_stored_as_an_error_name_carries_to_the_member_that_caught_it(
    annotation_source: AnnotationSource, tmp_path: Path,
):
    """Before the failure family a failed request stored the caught error's class name. The
    carry places each name under the clause that caught it, also when several rows share one
    name, and refuses a name it cannot place."""
    table = AnnotationRequestsRow.declared_name
    outcome = FieldCodec.field_plan(AnnotationRequestsRow, 'outcome')
    step = AnnotationFailureKinds(LiveFilesRequest(annotation_source.path.parent), tmp_path / 'spill')
    with annotation_source.store.session.writing() as db:
        row_id, other_id = (db.execute(
            f"SELECT id FROM \"{table}\" WHERE json_extract(outcome, '$.kind') = ? ORDER BY id LIMIT 1",
            (kind.declared_name,)).fetchone()[0]
            for kind in (ClassifierUnreachableAnnotationOutcome, SubmittedAnnotationOutcome))
        Carry.rewrite_stored(db, AnnotationRequestsRow, outcome, [
            ('{"kind": "failed", "error": "JSONDecodeError"}', stored) for stored in (row_id, other_id)])

    assert step.carry(apply=False).changed == 2
    step.carry(apply=True)

    with annotation_source.store.session.read():
        db = annotation_source.store.session._connection
        carried = tuple(AnnotationRequestsRow.one(db, id=stored).outcome for stored in (row_id, other_id))
    assert carried == (ClassifierAnswerRejectedAnnotationOutcome(),) * 2
    assert step.carry(apply=False).changed == 0
    with annotation_source.store.session.writing() as db:
        Carry.rewrite_stored(db, AnnotationRequestsRow, outcome,
                             [('{"kind": "failed", "error": "NoSuchError"}', row_id)])
    with pytest.raises(RelationViolationError, match="NoSuchError"):
        step.carry(apply=False)


# --- test_root_host_retirement.py ---

def unreadable_registry(root: Path) -> None:
    """Corrupt the current document: a retired host must not try to decode it."""
    RegistryStore.at(root).rewrite_stored(lambda raw: {**raw, "version": None})


def store_with(root: Path, process: ProcessIdentity) -> RootHostStore:
    bus = Bus.path_in(root)
    bus.parent.mkdir(parents=True, exist_ok=True)
    bus.touch()
    store = RootHostStore.at(root)
    store.replace(RootRuntime(root / "prefix", RecordedRootHost(
        process, RecordedBus(FileIdentity.from_stat(bus.stat())))))
    return store


def test_a_retired_host_needs_no_registry(tmp_path):
    unreadable_registry(tmp_path)
    store = RootHostStore.at(tmp_path)
    store.replace(RootRuntime(tmp_path / "prefix"))
    store.retire_host().require_retired(tmp_path)
    assert store.read().host == NoRootHost()


def test_a_dead_recorded_host_needs_no_registry(tmp_path):
    unreadable_registry(tmp_path)
    store_with(tmp_path, ProcessIdentity(os.getpid(), 1)).retire_host().require_retired(tmp_path)


def test_a_running_host_still_answers_to_its_owners(tmp_path):
    """Refused loudly and left running: an unreadable registry never stops a live host."""
    unreadable_registry(tmp_path)
    running = ProcessIdentity.capture(os.getpid())
    store = store_with(tmp_path, running)
    with pytest.raises(InvalidRegistryDocument):
        store.retire_host()
    assert store.read().host.observed(tmp_path).alive()


# --- test_roster_restoration.py ---

def test_restore_keeps_live_owner_and_bus_while_importing_saved_stopped_identity(tmp_path):
    old = installed_comms(tmp_path / "old")
    current = installed_comms(tmp_path / "current")
    live = NativeThread('live', frozenset({'comms'}), Checkout(tmp_path), process_identity=ProcessIdentity.capture(os.getpid()))
    missing = NativeThread('missing', frozenset({'nra', 'openhcs'}), Checkout(tmp_path), process_identity=ProcessIdentity.capture(os.getpid()), session_file=RegistrySessionLocation.from_path(str(tmp_path / 'saved.jsonl'), old.root), title=GivenThreadText('Preserved title'), task=GivenThreadText('Original task'))
    old.registry.declare(live)
    old.registry.declare(missing)
    missing = old.agents.begin_turn("missing", TurnId('310c74d7ac243239a928d4021c709acb')).thread
    old.messaging.send("live", "missing", "Old pending work must not be replayed").message.message_id
    current.registry.declare(replace(live, title=GivenThreadText("Current live title")))
    current.messaging.send_user_message(CommandTarget.named('#comms'), "Current message", worktree=Checkout(tmp_path))
    before = current.registry.snapshot()
    bus = current.bus.bus.revision()
    old_bus = old.bus.bus.revision()
    source = replace(old.registry.snapshot(), aliases={"former-name": "missing"})

    assert current.registry.restore_stopped(source, ("live", "missing")) == ("missing",)
    after = current.registry.snapshot()
    assert after.threads["live"] == before.threads["live"]
    assert after.owner_generations["live"] == before.owner_generations["live"]
    assert after.claim_generation("live") == before.claim_generation("live")
    assert after.threads["missing"] == replace(missing, process_identity=NoProcess(), turn_record=NoTurnRecord())
    assert after.statuses["missing"] == StoppedThreadStatus()
    assert after.aliases["former-name"] == "missing"
    assert current.bus.bus.revision() == bus
    assert old.bus.bus.revision() == old_bus
    assert not current.bus.inbox("missing").page.messages
    first = current.registry.store.path.read_bytes()
    assert current.registry.restore_stopped(source, ("live", "missing")) == ()
    assert current.registry.store.path.read_bytes() == first


@pytest.mark.parametrize("collision", ["name", "incarnation", "alias"])
def test_restore_conflict_has_no_partial_registry_write(tmp_path, collision):
    old = wire(tmp_path / "old")
    current = wire(tmp_path / "current")
    original = NativeThread('owner', frozenset(), Checkout(tmp_path))
    current.registry.declare(original)
    good = NativeThread('good', frozenset(), Checkout(tmp_path))
    conflicting = NativeThread('owner' if collision == 'name' else 'other', frozenset(), Checkout(tmp_path))
    if collision == "incarnation":
        conflicting = replace(conflicting, created_at=original.created_at)
    old.registry.declare(good)
    old.registry.declare(conflicting)
    if collision == "alias":
        current.registry.rename("owner", "renamed")
        conflicting = replace(conflicting, name="owner")
    source = old.registry.snapshot()
    source = replace(source, threads=ThreadRows.from_threads({"good": good, conflicting.name: conflicting}))
    before = current.registry.store.path.read_bytes()
    with pytest.raises(RelationViolationError):
        current.registry.restore_stopped(source, ("good", conflicting.name))
    assert current.registry.store.path.read_bytes() == before


def test_restore_keeps_archived_status(tmp_path):
    old = wire(tmp_path / "old")
    new = wire(tmp_path / "new")
    thread = NativeThread('archived', frozenset(), Checkout(tmp_path))
    old.registry.register(thread, ArchivedThreadStatus())
    new.registry.restore_stopped(old.registry.snapshot(), (thread.name,))
    assert new.registry.status(thread.name) == ArchivedThreadStatus()
    assert new.registry.require(thread.name).process_identity == NoProcess()


def test_catalog_restore_preserves_current_preferences_and_historical_channels(tmp_path):
    old = installed_comms(tmp_path / "old")
    new = installed_comms(tmp_path / "new")
    for c in (old, new):
        c.channels.create_tag("comms")
    old.channels.create_tag("nra")
    old.channels.create_tag("openhcs")
    old.channels.set_channel_metadata("#openhcs", parent="#nra", archived=False)
    old.channels.set_channel_any_mode("#nra", True)
    old.channels.set_channel_pinned("#nra", True)
    old.channels.set_channel_pinned("#all", True)
    new.channels.set_channel_sort("#comms", LastActivityThreadSort)
    before = new.bus.require_channel("#comms")
    old_files = {p: p.read_bytes() for p in old.root.glob("*.json")}

    with new.bus.opened_activity() as activity:
        new.channels.catalog.restore_missing(old.channels.catalog.read(), activity)
    assert new.bus.require_channel("#comms") == before
    assert not new.bus.require_channel("#all").pinned
    for name in ("#nra", "#openhcs"):
        assert new.bus.require_channel(name) == old.bus.require_channel(
            name
        )
    assert old_files == {p: p.read_bytes() for p in old.root.glob("*.json")}
    with new.bus.opened_activity() as activity:
        new.channels.catalog.restore_missing(old.channels.catalog.read(), activity)
    assert new.bus.require_channel("#comms") == before
    assert new.bus.require_channel("#nra").any_mode


@pytest.mark.parametrize("repair_existing", [False, True])
def test_private_restoration_allows_new_cohort_without_starting_old_subscribers(
    tmp_path, repair_existing
):

    old, current = wire(tmp_path / "old"), prepare_native_comms(wire(tmp_path / "current"))
    live = NativeThread('live', frozenset({'comms'}), Checkout(tmp_path), process_identity=ProcessIdentity.capture(os.getpid()))
    missing = NativeThread('missing', frozenset({'comms'}), Checkout(tmp_path), process_identity=ProcessIdentity.capture(os.getpid()))
    old.registry.declare(missing)
    # The registry assigns storage roots at declaration; restoration must leave that thread alone.
    live = current.registry.declare(live)
    root_id = current.registry.store.prepare_native_root().namespace
    source = old.registry.snapshot()
    with Coordination(str(current.root / "coordination.sqlite3")) as store:
        live_before = store.participants.register(
            live.incarnation.lookup, committed=True
        ).value
        if repair_existing:
            current.registry.restore_stopped(source, (missing.name,))
        message = (
            current.messaging.send_user_message(
                CommandTarget.named('#comms'), "@live Reply once", worktree=Checkout(tmp_path)
            )
            if repair_existing
            else None
        )
        bus_before = current.bus.bus.revision() if message else None
        current.registry.restore_stopped(source, (missing.name,))
        snapshot = current.registry.snapshot()
        assert snapshot.statuses[missing.name] == StoppedThreadStatus()
        assert snapshot.threads[missing.name].process_identity == NoProcess()
        assert snapshot.threads[live.name] == live
        assert store.participants.get(live.incarnation.lookup) == live_before
        assert (
            store.participants.get(missing.incarnation.lookup).pointer.execution_id == NoPointedExecution()
        )
        if bus_before is not None:
            assert current.bus.bus.revision() == bus_before
        else:
            message = current.messaging.send_user_message(
                CommandTarget.named('#comms'), "@live Reply once", worktree=Checkout(tmp_path)
            )
        assignments = accept_initial(current.bus, root_id, message.seq, store)
        assert {row.recipient: type(row.lifecycle) for row in assignments} == {
            live.name: FullPendingAssignment,
            missing.name: TriagePendingAssignment,
        }
        # A saved notification is not permission to revive a stopped owner.
        with pytest.raises(RelationViolationError):
            current.registry.snapshot().require_active(missing.name)
        assert (
            store.participants.get(missing.incarnation.lookup).pointer.execution_id == NoPointedExecution()
        )
        snapshot = current.registry.snapshot()
        assert current.registry.restore_stopped(source, (missing.name,)) == ()
        assert current.registry.snapshot() == snapshot


def test_public_restoration_declares_participant_without_native_authority(tmp_path):
    old, current = wire(tmp_path / "old"), wire(tmp_path / "current")
    old.registry.declare(NativeThread('missing', frozenset({'comms'}), Checkout(tmp_path)))
    assert current.registry.restore_stopped(old.registry.snapshot(), ("missing",)) == ("missing",)
    with Coordination(str(current.root / "coordination.sqlite3")) as store:
        assert store.participants.get(current.registry.require("missing").incarnation.lookup).committed
    assert not current.registry.store.rows.namespace()


# --- test_runtime_goal_edit.py ---

def goal_updates(metadata) -> tuple[GoalChangedUpdate, ...]:
    """The goal snapshots one Comms update batch carries."""
    return tuple(update for update in decode_updates(metadata) if isinstance(update, GoalChangedUpdate))


@pytest.mark.skipif(os.name == "nt", reason="POSIX owner socket")
async def test_goal_edit_and_history_over_owner_socket(tmp_path, monkeypatch, native_runtime_package, caplog):
    monkeypatch.setenv("AGENT_COMMS_AGENT_MODELS", "test/model")
    comms = wire(tmp_path / "wire")
    owner = canonical_agent(comms, agent_bin=GivenBinary("pi"), agent_args=GivenArguments(()), auto_wake=True)
    # Keep this non-provider test's goal paused. Edits must preserve that state.
    project = tmp_path / "project"
    project.mkdir()
    response = await owner.new_session(str(project))
    session = FieldCodec.decode(AcpSessionId, response.session_id)
    goal = comms.goals.update_goal(session, SetGoalAction(text="Review @child's implementation"))
    paused = comms.goals.update_goal(session, PausedGoalAction(), actor=OwnerInvocable)
    updates = []

    class Client(AcpUpdateSink):
        async def publish_update(self, session_id, update):
            updates.append(update.model_dump(mode="json", by_alias=True, exclude_none=True))
            return True

    observer = canonical_agent(comms, auto_wake=False)
    observer.on_connect(Client())
    proxy = observer._create_runtime_proxy(comms.registry.require(session), session)
    try:
        (presented,) = goal_updates(await proxy.subscribe())
        assert presented.goal == paused
        assert presented.execution.declared_name == "paused"
        result = await proxy.request(
            "edit_goal",
            goal_id=goal.id,
            expected_revision=paused.revision,
            text="Review @child's implementation and record the evidence",
        )
        changed = wire(comms.root).registry.require(session).goal
        assert result["goal"]["id"] == goal.id == changed.id
        assert changed.state.declared_name == "paused"
        assert changed.text == result["goal"]["text"]
        assert changed.revision == paused.revision + 1
        assert changed.progress == paused.progress
        assert comms.registry.require(session).goal.state.pause_source.declared_name == "owner"
        assert FieldCodec.decode(GoalExecution, result["goalExecution"]).declared_name == "paused"
        async with asyncio.timeout(2):
            while changed not in (
                published.goal for update in updates for published in goal_updates(update.get("_meta"))
            ):
                await asyncio.sleep(0.01)
        history = (await proxy.request("goal_history", goal_id=goal.id))["history"]
        assert history[-1]["before"]["text"] == paused.text
        assert history[-1]["after"] == result["goal"]
        with pytest.raises(Refused):
            await proxy.request(
                "edit_goal", goal_id=goal.id, expected_revision=paused.revision, text="stale edit"
            )
        assert wire(comms.root).registry.require(session).goal == changed
        # The refused requester was told; the owner has no fault to report.
        assert not [record for record in caplog.records if record.exc_info]
        assert (await proxy.request("goal_history", goal_id=goal.id))["history"] == history
    finally:
        await proxy.close()
        await owner.shutdown()


# --- test_runtime_owned_session_admission.py ---

@pytest.mark.skipif(os.name == "nt", reason="original Unix owner socket")
@pytest.mark.parametrize("line", (b"{invalid json\n", b"[]\n"))
async def test_malformed_runtime_request_receives_failure_before_socket_closes(tmp_path, line):
    async with AsyncExitStack() as resources:
        owner = CommsAgent(wire(tmp_path / "wire"), auto_wake=False)
        resources.push_async_callback(owner.shutdown)
        await owner._runtime.start()
        with PrivateSocketRole.address(owner._runtime.path) as address:
            reader, writer = await asyncio.open_unix_connection(address)
        resources.push_async_callback(writer.wait_closed)
        resources.callback(writer.close)
        writer.write(line)
        await writer.drain()
        response = await asyncio.wait_for(reader.readline(), timeout=5)
        failure = FieldCodec.decode(OwnerLine, json.loads(response))
        assert isinstance(failure, OwnerFailure)
        assert failure.error
        assert await asyncio.wait_for(reader.read(), timeout=5) == b""


@pytest.mark.skipif(os.name == "nt", reason="original Unix owner socket")
async def test_cli_registration_refuses_unbound_then_uses_original_owned_session(tmp_path):
    root = tmp_path / "wire"
    project = tmp_path / "project"
    project.mkdir()
    comms = wire(root)
    owner = CommsAgent(comms, auto_wake=False)
    client = CommsAgent(comms, auto_wake=False)
    registered = await asyncio.to_thread(
        subprocess.run,
        [sys.executable, "-m", "agent_comms.cli", '--json', "--root", str(root),
         "register", "--name", "registered", "--worktree", str(project),
         "--pid", str(os.getpid())],
        capture_output=True, text=True, check=True,
    )
    assert json.loads(registered.stdout) == {"registered": "registered"}
    thread = comms.registry.require("registered")
    await owner._runtime.start()
    proxy = client._create_runtime_proxy(thread, AcpSessionId("registered"))
    try:
        for action, parameters in (
            (
                "prompt",
                {
                    "request": PromptRequest(
                        session_id="registered",
                        prompt=[
                            TextContentBlock(
                                type="text", text="Unbound input must never execute"
                            )
                        ],
                    )
                },
            ),
            ("goal_history", {}),
        ):
            with pytest.raises(Refused) as caught:
                await proxy.request(action, **parameters)
            assert caught.value.code == Refused.INVALID_PARAMS
            assert caught.value.data["owner"] == "registered"
        assert not owner.sessions.published
        assert not owner._runtime.clients
        assert comms.registry.require("registered") == thread
        assert not (root / "native-sessions").exists()
        assert not (root / "input_dispositions.sqlite3").exists()

        retired = NativeThread('retired-owner', frozenset(), Checkout(project), process_identity=ProcessIdentity.capture(os.getpid()))
        comms.registry.declare(retired)
        await owner.sessions.bind_owned(retired, AcpSessionId("retired-acp-session"))
        await asyncio.to_thread(comms.owners.stop, retired.name)
        comms.registry.remove(retired.name)
        snapshot = comms.registry.snapshot()
        assert snapshot.canonical_name(retired.name) == retired.name
        assert comms.registry.canonical_name(retired.name) == retired.name
        with pytest.raises(UnregisteredThreadError):
            served(GoalHistoryRuntimeRequest(thread=retired.name)).require_owner(comms.registry.entry(retired.name).entry)

        # Use the original production publisher before another independent read.
        # The failed prompt is never resent or turned into a binding.
        await owner.sessions.bind_owned(thread, AcpSessionId("original-acp-session"))
        assert await proxy.request("goal_history") == {"history": [], "failures": []}
        comms.registry.rename("registered", "renamed-owner")
        assert await proxy.request("goal_history") == {"history": [], "failures": []}
        assert (
            owner.sessions.require_owned_session(comms.registry.entry("renamed-owner").entry)
            == "original-acp-session"
        )
        assert {session: published.name for session, published in owner.sessions.published.items()} == {
            "original-acp-session": "registered",
        }
        # A same-name replacement in this process owns none of the original's loaded sessions.
        shadowed = NativeThread("shadowed-owner", frozenset(), Checkout(project),
                          process_identity=ProcessIdentity.capture(os.getpid()))
        comms.registry.declare(shadowed)
        loaded = comms.registry.require("shadowed-owner")
        await owner.sessions.bind_owned(loaded, AcpSessionId("shadowed-acp-session"))
        comms.registry.remove("shadowed-owner")
        comms.registry.declare(NativeThread("shadowed-owner", frozenset(), Checkout(project),
                                      process_identity=ProcessIdentity.capture(os.getpid())))
        replacement = comms.registry.entry("shadowed-owner").entry
        assert replacement.thread.incarnation != loaded.incarnation
        with pytest.raises(Refused):
            owner.sessions.require_owned_session(replacement)
        # Restoring the same birth allocates a new owner lease; the retained session keeps
        # the old allocation, so the restored row does not own it either.
        comms.registry.remove("shadowed-owner")
        comms.registry.declare(loaded)
        restored = comms.registry.entry("shadowed-owner").entry
        assert restored.thread.incarnation == loaded.incarnation
        with pytest.raises(Refused):
            owner.sessions.require_owned_session(restored)
        await asyncio.to_thread(comms.owners.stop, "shadowed-owner")
        assert not (root / "native-sessions").exists()
        assert not (root / "input_dispositions.sqlite3").exists()
    finally:
        await proxy.close()
        await client.shutdown()
        await owner.shutdown()
    assert not socket_path(root, os.getpid()).exists()


def test_a_captured_owner_binds_only_its_birth_after_its_name_is_reused_in_process(tmp_path):
    """The owner a caller checked is the owner the request binds: a same-process replacement
    under the same name is refused at bind, and a rename of the captured owner still binds."""

    comms = wire(tmp_path / "wire")
    project = tmp_path / "project"
    project.mkdir()
    here = ProcessIdentity.capture(os.getpid())
    original = NativeThread("bound-owner", frozenset(), Checkout(project), process_identity=here)
    comms.registry.declare(original)
    captured = comms.registry.require("bound-owner").incarnation

    comms.registry.rename("bound-owner", "renamed-owner")
    renamed = comms.registry.entry("renamed-owner").entry
    served(GoalHistoryRuntimeRequest(thread="renamed-owner", captured=CapturedOwner(captured))).require_owner(renamed)

    comms.registry.remove("renamed-owner")
    comms.registry.declare(NativeThread("renamed-owner", frozenset(), Checkout(project), process_identity=here))
    replacement = comms.registry.entry("renamed-owner").entry
    assert replacement.thread.incarnation != captured
    with pytest.raises(RelationViolationError, match="incarnation changed"):
        served(GoalHistoryRuntimeRequest(thread="renamed-owner", captured=CapturedOwner(captured))).require_owner(replacement)
    assert served(GoalHistoryRuntimeRequest(thread="renamed-owner", captured=AnyOwner())).require_owner(replacement) \
        == replacement.thread


# --- test_selected_tool_native_package.py ---

@pytest.mark.parametrize("packaged", [True, False])
def test_actual_pi_loader_admits_channel_tool_from_package_only(tmp_path, packaged, pinned_native):
    package = pinned_native
    extension = selected_extension(package)
    if not packaged:
        copied = tmp_path / "selected_claimed_write.mjs"
        copied.write_bytes(extension.read_bytes())
        extension = copied
    environment = dict(os.environ, PI_OFFLINE="1", NODE_DISABLE_COMPILE_CACHE="1")
    for key in ("NODE_OPTIONS", "NODE_PATH", "NODE_COMPILE_CACHE"):
        environment.pop(key, None)
    code = r"""
import {join} from 'node:path';
import {pathToFileURL} from 'node:url';
const [pkg, root, extension] = process.argv.slice(1);
const {DefaultResourceLoader} = await import(
    pathToFileURL(join(pkg,'dist/core/resource-loader.js')));
const {SettingsManager} = await import(pathToFileURL(join(pkg,'dist/core/settings-manager.js')));
const loader = new DefaultResourceLoader({cwd:root, agentDir:root,
    settingsManager:SettingsManager.inMemory(), noExtensions:true, noSkills:true,
    noPromptTemplates:true, noThemes:true, additionalExtensionPaths:[extension]});
await loader.reload();
const result = loader.getExtensions();
console.log(JSON.stringify({tools:result.extensions.flatMap(item=>[...item.tools.keys()]),
    errors:result.errors}));
"""
    result = subprocess.run(
        [
            "node",
            "--no-global-search-paths",
            "--import",
            str(package / "dist/agent-comms-import-fence.mjs"),
            "--input-type=module",
            "--eval",
            code,
            str(package),
            str(tmp_path),
            str(extension),
        ],
        env=environment,
        capture_output=True,
        text=True,
        timeout=15,
    )
    if packaged:
        assert result.returncode == 0, result.stderr
        assert json.loads(result.stdout) == {"tools": ["selected_claimed_write"], "errors": []}
    else:
        assert result.returncode != 0 and "ERR_NATIVE_IMPORT_BOUNDARY" in result.stderr


# --- test_session_close.py ---

class AttachmentClient(AcpUpdateSink):
    def __init__(self):
        self.updates = []
        self.entered = {name: asyncio.Event() for name in ("alpha", "beta")}
        self.release = asyncio.Event()
        self.retired = set()

    async def publish_update(self, *, session_id, update, **kwargs):
        self.updates.append((session_id, update))
        return True

    async def request_permission(self, *, session_id, **kwargs):
        self.entered[session_id].set()
        try:
            await self.release.wait()
            return {"outcome": {"outcome": "cancelled"}}
        finally:
            self.retired.add(session_id)


@pytest.mark.asyncio
async def test_close_retires_one_real_subscription_and_permission(tmp_path, monkeypatch):
    # This declared model catalogue avoids SDK/model discovery; no model runs.
    monkeypatch.setenv("AGENT_COMMS_AGENT_MODELS", "test/one")
    comms = installed_comms(tmp_path / "w")
    owner = CommsAgent(comms, auto_wake=False)
    client = CommsClient.with_unstable_protocol(comms, auto_wake=False)
    other = CommsClient.with_unstable_protocol(comms, auto_wake=False)
    callbacks = AttachmentClient()
    client.on_connect(callbacks)
    permissions = []
    try:
        for name in ("alpha", "beta"):
            project = tmp_path / name
            project.mkdir()
            thread = owner.sessions.declare_thread(str(project))
            await owner.sessions.bind_owned(thread, AcpSessionId(name))
            await client.sessions.attach_owner(thread, AcpSessionId(name))
        await other.sessions.attach_owner(comms.registry.require("alpha"), AcpSessionId("alpha"))
        alpha = client.sessions.proxies["alpha"]
        beta = client.sessions.proxies["beta"]
        retained_owner = comms.registry.require("alpha").require_process()
        selected = {}
        for name, proxy in (("alpha", alpha), ("beta", beta)):
            selected[name] = next(socket for socket in owner._runtime.clients[name]
                                  if socket.token == proxy.controller_token)
            permissions.append(asyncio.create_task(owner._runtime.ask(
                name, selected[name], run_permission_question())))
        async with asyncio.timeout(5):
            await asyncio.gather(*(event.wait() for event in callbacks.entered.values()))
        router = build_agent_router(client, use_unstable_protocol=client.use_unstable_protocol)
        assert (await client.initialize(1)).agent_capabilities.session_capabilities.close is not None
        result = await router("session/close", {"sessionId": "alpha"}, False)
        assert result == {}  # SDK normalize_result serializes the official response.
        assert "alpha" not in client.sessions.proxies
        assert client.sessions.proxies["beta"] is beta
        assert alpha.task.done() and not alpha._question_tasks and not alpha._requests
        assert callbacks.retired == {"alpha"}
        async with asyncio.timeout(5):
            # A permission whose controller closed is answered cancelled, as the server declares.
            assert await permissions[0] == CancelledAnswer()
        assert not permissions[1].done()
        assert comms.registry.require("alpha").require_process() == retained_owner
        assert retained_owner.alive() and comms.registry.status("alpha").running_items(True)
        assert {session: published.name for session, published in owner.sessions.published.items()} == {"alpha": "alpha", "beta": "beta"}
        assert other.sessions.proxies["alpha"].controller_token != NoControllerToken()
        assert owner._runtime.is_controller("beta", selected["beta"])
        await owner._runtime.publish_update(session_id="beta", update=SessionInfoUpdate(
            session_update="session_info_update", title="Still attached"))
        async with asyncio.timeout(5):
            while not any(name == "beta" and isinstance(update, SessionInfoUpdate)
                          and update.title == "Still attached"
                          for name, update in callbacks.updates):
                await asyncio.sleep(0)
        # Reloading the closed ID creates a new original subscription.
        await client.sessions.attach_owner(comms.registry.require("alpha"), AcpSessionId("alpha"))
        assert client.sessions.proxies["alpha"] is not alpha
    finally:
        callbacks.release.set()
        await client.shutdown()
        await other.shutdown()
        await asyncio.gather(*permissions, return_exceptions=True)
        await owner.shutdown()


@pytest.mark.asyncio
async def test_close_joins_unsent_request_and_capability_requires_claim(tmp_path):
    comms = wire(tmp_path / "w")
    comms.registry.declare(NativeThread('cold', frozenset(), Checkout(tmp_path), process_identity=ProcessIdentity.capture(os.getpid())))
    client = CommsClient.with_unstable_protocol(comms, auto_wake=False)
    identifier = AcpSessionId("cold")
    proxy = client._create_runtime_proxy(comms.registry.require("cold"), identifier)
    client.sessions.proxies[identifier] = proxy
    request = asyncio.create_task(proxy.request("clear_queue"))
    try:
        async with asyncio.timeout(5):
            while not proxy._requests:
                await asyncio.sleep(0)
        await client.close_session("cold")
        assert request.cancelled() and not proxy._requests
        assert comms.registry.status("cold").running_items(True)
        with pytest.raises(ConnectionError):
            await proxy.request("clear_queue")
        with pytest.raises(RequestError):
            await client.close_session("cold")
        for agent_type, unstable in ((CommsClient, False), (CommsAgent, True)):
            agent = agent_type(comms, auto_wake=False, use_unstable_protocol=unstable)
            try:
                assert (await agent.initialize(1)).agent_capabilities.session_capabilities.close is None
                with pytest.raises(RequestError):
                    await agent.close_session("cold")
            finally:
                await agent.shutdown()
    finally:
        await client.shutdown()


# --- test_stopped_claim_expiry.py ---

def test_stopped_incarnation_claims_expire_on_next_transition(comms, tmp_path):
    turns = {}
    for name in ("old", "next"):
        turns[name] = TurnId.mint()
        thread = NativeThread(name, frozenset(), Checkout(tmp_path))
        comms.registry.declare(
            replace(thread, process_identity=ProcessIdentity.capture(os.getpid())),
            RunningThreadStatus(),
        )

    def acquire(name, resources, operation: ClaimId):
        with NativeCapture(comms.bus) as boundary:
            owner = boundary.registry.require(name)
            scope = NativeClaim(
                owner_claimed_generation=boundary.registry.claim_generation(name),
                operation_id=operation, turn_id=turns[name], input_id=InputId.mint(),
            )
            return comms.bus.publisher._publish_claim_transition_unlocked(
                boundary.registry, ClaimNoticeKind.claimed(owner),
                partial(WakeClaims, incarnation=str(owner.created_at), claims=resources,
                        generation=operation, resource_scope=scope), activity=boundary.activity,
            )

    old_paths = tuple(str(tmp_path / name) for name in ("untouched.py", "other.py"))
    new_path = str(tmp_path / "next.py")
    acquire("old", old_paths, ClaimId("a" * 32))
    assert set(comms.bus.bus.claim_projection()) == set(old_paths)
    old = comms.registry.require("old")
    comms.registry.register(replace(old, process_identity=NoProcess()), StoppedThreadStatus())
    # The next transition touches neither old resource; both still have to disappear.
    committed = acquire("next", (new_path,), ClaimId("b" * 32))
    assert set(committed.expired) == set(old_paths)
    assert set(wire(comms.root).bus.bus.claim_projection()) == {new_path}


# --- test_test_lease.py ---

_HOLD = """
from pathlib import Path
import sys
from agent_comms.execution.test_lease import HostTestLease
with HostTestLease(Path(sys.argv[1])).held():
    print('held', flush=True)
    sys.stdin.read(1)
"""


_ADOPT = """
from pathlib import Path
import sys
from agent_comms.execution.test_lease import HostTestLease, InheritedTestRun
with HostTestLease(Path(sys.argv[1])).held(InheritedTestRun(int(sys.argv[2]))):
    print('adopted')
"""


def test_second_process_waits_for_the_holder_then_runs(tmp_path: Path) -> None:
    lease = HostTestLease.in_home(tmp_path)
    command = (sys.executable, "-c", _HOLD, str(lease.path))
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          text=True) as holder:
        assert holder.stdout.readline().strip() == "held"
        with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              text=True) as queued:
            with pytest.raises(subprocess.TimeoutExpired):
                queued.wait(timeout=1)
            holder.communicate(input="x", timeout=5)
            assert queued.stdout.readline().strip() == "held"
            queued.communicate(input="x", timeout=5)
    assert queued.returncode == 0


def test_child_adopts_the_same_claim_and_parent_keeps_it(tmp_path: Path) -> None:
    lease = HostTestLease.in_home(tmp_path)
    with lease.held() as start:
        adopted = subprocess.run(
            (sys.executable, "-c", _ADOPT, str(lease.path),
             *(str(descriptor) for descriptor in start.descriptors())),
            pass_fds=start.descriptors(), capture_output=True, text=True, timeout=5,
        )
        assert adopted.returncode == 0, adopted.stderr
        assert adopted.stdout.strip() == "adopted"


def test_foreign_descriptor_cannot_exempt_a_controller(tmp_path: Path) -> None:
    lease = HostTestLease.in_home(tmp_path)
    lease.path.parent.mkdir(parents=True)
    lease.path.touch()
    with (tmp_path / "foreign").open("w") as foreign:
        with pytest.raises(ValueError, match="is not the claim"):
            with lease.held(InheritedTestRun(foreign.fileno())):
                pass


def test_only_declared_ci_runner_avoids_the_host_claim(tmp_path: Path) -> None:
    ci = TestLease.for_runner_programs(
        (Path(GithubActionsTestLease.runner_program),), tmp_path,
    )
    with ci.held(), ci.held():
        pass
    local = TestLease.for_runner_programs((Path(sys.executable),), tmp_path)
    assert local.path == HostTestLease.in_home(tmp_path).path


def test_environment_does_not_choose_ci_or_move_the_host_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    original = TestLease.current().path
    monkeypatch.setenv("CI", "true")
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("HOME", str(tmp_path))
    current = TestLease.current()
    assert current.path == original
    assert current.path == HostTestLease.in_home(
        Path(pwd.getpwuid(os.getuid()).pw_dir),
    ).path


# --- test_toad_contract.py ---

@pytest.mark.asyncio
@pytest.mark.parametrize("consumer", (
    lambda turn_id: Routed,
    lambda turn_id: partial(RoutedTurnEventConsumer, turn_id=turn_id),
))
async def test_toad_public_types_and_acp_agent_comms_metadata(tmp_path, consumer) -> None:
    turn_id = TurnId.mint()
    comms = wire(tmp_path / "wire")
    comms.registry.declare(NativeThread('worker', frozenset(), Checkout(tmp_path)))
    agent = CommsAgent(comms, agent_bin=GivenBinary("nonexistent-pi"), auto_wake=False)

    session_id = AcpSessionId("worker")
    session = NewSessionResponse(
        session_id=str(session_id), field_meta=(await agent.sessions.metadata("worker", session_id=session_id))
    ).model_dump(by_alias=True, exclude_none=True)
    configuration = next(update for update in decode_updates(session["_meta"])
                         if isinstance(update, CoordinationChangedUpdate))
    assert configuration.thread == comms.registry.require("worker").incarnation
    assert configuration.thread.name == "worker"
    assert configuration.wire_root == str(comms.root.resolve())

    updates = []

    class Client(AcpUpdateSink):
        async def publish_update(self, session_id, update):
            assert session_id == "worker"
            updates.append(update.model_dump(by_alias=True, exclude_none=True))
            return True

    route = MessageRoute("worker", ("#team",))
    client = Client()
    await consumer(turn_id)(
        agent=agent, session_id="worker", client=client, route=route
    ).dispatch(Chunk(text="routed reply"))
    assert len(updates) == 1
    update = updates[0]
    assert update["content"]["text"] == "routed reply"
    assert decode_updates(update["_meta"]) == (TextRouteUpdate(route),)
    await AcpEventConsumer(agent, "worker", client).dispatch(Chunk(text="unrouted reply"))
    assert len(updates) == 2
    assert updates[1]["content"]["text"] == "unrouted reply"
    # An unrouted reply carries no agent-comms fact. An empty batch decodes to the same () as none.
    assert decode_updates(updates[1].get("_meta")) == ()
    await agent.shutdown()


# --- test_tool_diffs.py ---

PATCH = "--- src/example.py\n+++ src/example.py\n@@ -40,2 +40,2 @@\n context\n-old = 1\n+new = 2\n"


def result(patch=PATCH):
    return {
        "content": [
            {"type": "text", "text": "Successfully replaced 1 block(s) in src/example.py."}
        ],
        "details": {"patch": patch, "diff": "-41 old = 1\n+41 new = 2", "firstChangedLine": 41},
    }


@pytest.mark.parametrize(
    "name, native, ok, expected",
    [
        ("edit", result(), True, ToolDiff(PATCH)),
        (
            "edit",
            {"details": {"diff": "-1 old\n+1 new"}},
            True,
            ToolDiff("-1 old\n+1 new", "numbered"),
        ),
        ("edit", result(), False, NoToolDiff()),
        ("bash", result(), True, NoToolDiff()),
        ("edit", {"details": {"patch": 123}}, True, NoToolDiff()),
        ("edit", None, True, NoToolDiff()),
        ("edit", {"details": ["extension-defined", 3]}, True, NoToolDiff()),
    ],
)
def test_native_edit_evidence(name, native, ok, expected):
    assert (
        ToolDeclaration.for_name(name).result_diff(
            PiToolResult.from_wire(native), ok)
        == expected
    )


def test_successful_send_preserves_original_publication_in_live_and_saved_content(tmp_path):

    comms = installed_comms(tmp_path / "wire")
    comms.registry.declare(NativeThread('sender', frozenset(), Checkout(tmp_path)))
    comms.registry.declare(NativeThread('recipient', frozenset(), Checkout(tmp_path)))
    published = invoke_tool(comms, "comms_send", {
        "to": "recipient", "body": "Original private publication"}, caller=ThreadCaller("sender"))
    raw = {"content": [{"type": "text", "text": json.dumps(published)}], "details": published}
    result = PiToolResult.from_wire(raw)
    message, = read_history(comms)
    assert result.sent_message(True) == SentTranscript.from_message(message)
    assert result.sent_message(False) == NoSentMessage()
    saved = ToolResultMessage.from_wire({
        "role": "toolResult", "toolCallId": "original-send", "toolName": "comms_send",
        **raw, "isError": False,
    }).transcript_events(TranscriptProjection(position=0),
                         transcript_records.timestamp.at.timestamp())[0]
    assert saved.sent_message == result.sent_message(True)
    assert tool_result_content("original-send", saved.text, saved.diff, saved.sent_message) == (
        tool_result_content("original-send", result.text(), sent_message=result.sent_message(True)))
    invalid = {**published, "id": "another-message"}
    with pytest.raises(ValueError):
        PublishedMessageToolDetails.from_wire(invalid)
    # Older and unrelated untagged output has no original publication witness.
    assert PiToolResult.from_wire({**raw, "details": {"id": published["id"]}}).sent_message(True) == NoSentMessage()


# --- test_transcript_input_routing.py ---

def append_input(path, native_id, text, *, role="user"):
    with path.open("a") as output:
        output.write(
            json.dumps(
                transcript_records.message({
                        "role": role,
                        "inputId": str(native_id),
                        "content": [{"type": "text", "text": text}],
                    }, id=FreshNativeIdText.decode(native_id[:8]))
            )
            + "\n"
        )


def test_bound_input_overrides_turn_wide_annotation_without_attributing_quotes(tmp_path):
    comms = installed_comms(tmp_path / "wire")
    comms.registry.declare(NativeThread('worker', frozenset(), Checkout(tmp_path)))
    comms.registry.declare(NativeThread('peer', frozenset(), Checkout(tmp_path)))
    first = comms.messaging.send("peer", "worker", "Original input").message
    second = comms.messaging.send("peer", "worker", "Distinct follow-up").message
    raw_second = ScheduledTurn.incoming(second).prompt
    quote = "[agent-comms from peer to worker]\nA genuine user's quoted example"
    # Bind before the session file exists, as on first-turn/fork startup.
    comms.transcripts.routes.record_input_display(
        SECOND_INPUT_ID, DisplayText(second.body), sent_text=SentInputText(raw_second),
        routing=TurnRouting((second.reference,)),
    )
    comms.transcripts.routes.record_input_display(THIRD_INPUT_ID, DisplayText(quote), sent_text=SentInputText(quote))
    path = tmp_path / "new-session.jsonl"
    append_input(path, SECOND_INPUT_ID, raw_second)
    append_input(path, THIRD_INPUT_ID, quote)
    comms.threads.attach_session((attachment_owner := comms.registry.require("worker")), str(path), process=attachment_owner.process_identity)
    # Older settlement code labels all records with the initial origin.
    comms.transcripts.routes.record(
        str(path), (FreshNativeId("bbbbbbbb"), FreshNativeId("cccccccc")), TurnRouting((first.reference,))
    )
    reopened = wire(comms.root)
    with reopened.transcripts.routes.for_session(str(path)) as annotations:
        events = [
            event
            for record in NativeTranscript(path).forward(0, path.stat().st_size)
            for event in record.entry.events(TranscriptProjection(
                position=record.entry.id,
                routing=record.entry.routing_in(annotations),
                input_display=annotations.input_display(record.entry.input_id),
            ))
        ]
    inputs = [event for event in events if isinstance(event, UserTranscript)]
    assert inputs[0].text == second.body and inputs[0].routing.requests == (second.reference,)
    assert inputs[1].text == quote and inputs[1].routing.present() == ()
    # The conversation source shows its original wire row, not a second native input.
    assert [event.text for event in reopened.transcripts.capture_page_read("worker").read().events] == [
        raw_second, quote, first.body, second.body
    ]


def test_bound_route_rejects_changed_text_and_conflicting_rebind(tmp_path):
    comms = installed_comms(tmp_path / "wire")
    comms.registry.declare(NativeThread('worker', frozenset(), Checkout(tmp_path)))
    comms.registry.declare(NativeThread('peer', frozenset(), Checkout(tmp_path)))
    incoming = comms.messaging.send("peer", "worker", "Verified input").message
    route = TurnRouting((incoming.reference,))
    text = ScheduledTurn.incoming(incoming).prompt
    comms.transcripts.routes.record_input_display(
        FIRST_INPUT_ID, DisplayText(text), sent_text=SentInputText(text), routing=route)
    comms.transcripts.routes.record_input_display(
        FIRST_INPUT_ID, DisplayText(text), sent_text=SentInputText(text), routing=route)
    with pytest.raises(ValueError):
        comms.transcripts.routes.record_input_display(
            FIRST_INPUT_ID, DisplayText(text), sent_text=SentInputText("different"), routing=route
        )
    path = tmp_path / "changed.jsonl"
    append_input(path, FIRST_INPUT_ID, "unrelated input")
    comms.threads.attach_session((attachment_owner := comms.registry.require("worker")), str(path), process=attachment_owner.process_identity)
    comms.transcripts.routes.record(str(path), (FreshNativeId("aaaaaaaa"),), route)
    event = comms.transcripts.capture_page_read("worker").read().events[0]
    assert event.text == "unrelated input" and event.routing.present() == ()


# --- test_transcript_partial_tail.py ---

def line(record):
    return json.dumps(record) + "\n"


def answer(identity, text):
    return {"type": "message", "id": identity, "parentId": None, "timestamp": "2026-10-20T00:00:00.000Z",
            "message": {"role": "assistant", "content": [{"type": "text", "text": text}]}}


def test_newer_read_moves_past_a_line_still_being_appended(tmp_path, private_comms):
    comms = private_comms
    session = tmp_path / "saved.jsonl"
    session.write_text(line({"type": "session", "version": 3, "id": "saved-session",
                             "timestamp": "2026-10-20T00:00:00.000Z"}) + line(answer("first", "First answer")))
    comms.registry.declare(NativeThread("saved", frozenset(), Checkout(tmp_path), session_file=RegistrySessionLocation.from_path(str(session), comms.root)))
    complete = session.stat().st_size
    pending = line(answer("second", "Second answer " + "x" * 200_000))
    with session.open("a") as stream:
        stream.write(pending[: len(pending) // 2])

    newest = comms.transcripts.capture_page_read("saved").read()
    assert newest.after.offset == complete
    through = newest.after
    stalled = comms.transcripts.capture_page_read("saved", position=LaterThan(through), limit=Through(through)).read()
    assert (stalled.after, stalled.has_newer) == (through, False)

    with session.open("a") as stream:
        stream.write(pending[len(pending) // 2:])
    grown = comms.transcripts.capture_page_read("saved").read().after
    newer = comms.transcripts.capture_page_read("saved", position=LaterThan(through), limit=Through(grown)).read()
    assert newer.after == grown
    assert [event.text.startswith("Second answer") for event in newer.events] == [True]


