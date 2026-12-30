"""Consolidated coordination behavioral regression suite (4 modules, 14 tests)."""

from __future__ import annotations

import asyncio
import multiprocessing
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
import pytest
from agent_comms.comms import wire
from agent_comms.coordination.attempt_recovery import RecoveryMonitorCapability, VerifiedOwnerLoss
from agent_comms.coordination.attempt_states import ModelRunningAttempt, PromptAcceptedAttempt, UnknownOutcomeAttempt
from agent_comms.coordination.coordinator import Coordination
from agent_comms.coordination.errors import CoordinationError, RecoveryBlocked, ResponseNotDispatched
from agent_comms.coordination.obligation_states import FailedResponse
from agent_comms.coordination import response as response_module
from agent_comms.coordination.response import (
    LiveResponseOwner,
    prepare_fenced_response,
    publish_fenced_response,
    resolve_retained_response_dispatches,
    unattempted_response_dispatches,
)
from agent_comms.coordination.tables.attempts import ReplayFact
from agent_comms.coordination.tables.executions import CurrentExecutions
from agent_comms.coordination.tables.response_schema import PublicationAppendDispatches
from agent_comms.execution.input_disposition import InputDispositions
from agent_comms.execution.native_runtime_input import NativeRuntimeInput
from agent_comms.storage.file_observation import FileRevision
from test_coordination_response import _ready
from test_native_failure_recovery import ClaimedHistory, release_native_input
from test_native_unknown_recovery import input_evidence, leave
from contextlib import contextmanager as _cm
from functools import partial
from agent_comms.coordination.assignment_states import DeferredAssignment, FullPendingAssignment
from agent_comms.coordination.cohort import pending_sealed_assignments
from agent_comms.coordination.cohort import DrainRecipient
from agent_comms.coordination.database import CoordinationStore
from agent_comms.execution.input_attempt import NotSentInput
from agent_comms.execution.queued_input import DeliveredInput
from agent_comms.nominal.field_codec import InputId, TurnId
from conftest import publish_initial
from stored_inputs import stored_inputs
from test_acp_private_nk_delivery import _session
from test_coordinated_runtime import tmp_path as private_root_fixture
import sqlite3
from dataclasses import replace
from agent_comms.coordination.durable_turn import DurableTurn
from agent_comms.coordination.attempt_states import (
    AbortingAttempt,
    AttemptFailedAttempt,
    AttemptState,
    CompactionAttempt,
    ModelRunningAttempt,
    ModelStalledAttempt,
    PromptAcceptedAttempt,
    PromptStartingAttempt,
    ProviderUnavailableAttempt,
    RetryingAttempt,
    SettlingAttempt,
    ToolRunningAttempt,
    UnknownOutcomeAttempt,
    UnsuccessfulTerminal,
)
from agent_comms.coordination.execution_states import DeferredExecution, FailedExecution
from agent_comms.coordination.owner_fence import prepare_fence_token
from agent_comms.coordination.reason_codes import NoReasonCode
from agent_comms.coordination.tables.attempts import AttemptRecord, ReplayFact
from agent_comms.coordination.tables.executions import (
    AcpOrigin,
    CurrentExecutions,
    ExecutionRecord,
    NoPointedAttempt,
    NoPointedExecution,
    ReplayAssessments,
)
from agent_comms.execution.agent_events import PromptAccepted
from agent_comms.execution.pi_vocabulary import PendingStopReason
from agent_comms.nominal.field_codec import InputId
from test_coordination_store import final_evidence, ready, started
from collections.abc import AsyncIterator
from agent_comms.execution.acp import CommsAgent
from agent_comms.coordination.attempt_recovery import RecoveryMonitorCapability
from agent_comms.coordination.attempt_states import UnknownOutcomeAttempt
from agent_comms.coordination.errors import RecoveryBlocked, StaleFence
from agent_comms.execution.private_send_claim import PrivateSendClaim
from agent_comms.installer.native_package import VerifiedNativePackage
from agent_comms.nominal.field_codec import AcpSessionId
from test_native_failure_recovery import prepared_native_input


# --- test_frozen_response_recovery.py ---

class FrozenReplyHistory(ClaimedHistory):
    mode = "frozen"

    @classmethod
    def record(cls, claim, session, participant):
        with Coordination(claim.store_path) as store:
            progress = claim.stage.progress
            with progress.using_attempts(store):
                progress.advance(PromptAcceptedAttempt)
                progress.advance(ModelRunningAttempt)
                fence = progress.finish()
            witness = LiveResponseOwner(thread=participant.owner.thread,
                                        claimed_generation=participant.owner.claimed_generation)
            target = store.get(fence.execution_id).require_wire_responses()[0].exact_target
            intent = prepare_fenced_response(store, participant.bus, fence, "Original frozen answer",
                                            exact_target=target, owner_witness=witness).value
            if cls.mode == "frozen":
                return
            if cls.mode == "mismatched":
                with store.session.writing() as db:
                    PublicationAppendDispatches(fence.execution_id, target, participant.root_id,
                                               fence.owner_generation + 1, fence.attempt_ordinal, 1000).insert(db)
                return
            target_method = (
                "_publish_keyed_response_unlocked"
                if cls.mode == "attempted"
                else "complete_response_dispatch"
            )
            owner = participant.bus.publisher if cls.mode == "attempted" else response_module
            with patch.object(owner, target_method, side_effect=OSError("original publication interrupted")):
                with pytest.raises(OSError, match="original publication interrupted"):
                    publish_fenced_response(store, participant.bus, fence,
                                            exact_target=target, owner_witness=witness)
            assert (intent.published_message(participant.bus.bus) is not None) == (cls.mode == "keyed")


def frozen_owner(directory, mode, output, exit_allowed):
    FrozenReplyHistory.mode = mode
    source = asyncio.run(release_native_input(Path(directory), FrozenReplyHistory))
    with closing(output):
        output.send((str(source.root), source.execution_id))
    if not exit_allowed.wait(20):
        raise TimeoutError("fixture owner must be released")


@pytest.fixture(params=("frozen", "attempted", "mismatched", "keyed"))
def released_frozen(tmp_path, request):
    context = multiprocessing.get_context("spawn")
    output, announcement = context.Pipe(duplex=False)
    exit_allowed = context.Event()
    process = context.Process(target=frozen_owner, args=(str(tmp_path), request.param, announcement, exit_allowed))
    process.start()
    announcement.close()
    try:
        with closing(output):
            root, execution_id = output.recv()
        leave(process, exit_allowed)
        yield Path(root), execution_id, request.param
    finally:
        leave(process, exit_allowed)


def test_original_owner_recovery_distinguishes_unattempted_and_uncertain_publication(released_frozen):
    root, execution_id, mode = released_frozen
    comms = wire(root)
    owner = comms.registry.require("beta")
    bus_revision = comms.bus.bus.revision()
    dispositions = FileRevision.capture(InputDispositions.path_in(root))
    with Coordination(root / "coordination.sqlite3") as store:
        before = store.get(execution_id)
        inputs = input_evidence(store)
        assert NativeRuntimeInput.count(store.session._connection) == 1
    if mode in ("attempted", "mismatched"):
        with pytest.raises(CoordinationError):
            RecoveryMonitorCapability.recover_owners(comms.owners, (owner,))
        with Coordination(root / "coordination.sqlite3") as store:
            assert store.get(execution_id) == before
            assert input_evidence(store) == inputs
    else:
        RecoveryMonitorCapability.recover_owners(comms.owners, (owner,))
        with Coordination(root / "coordination.sqlite3") as store:
            after = store.get(execution_id)
            assert not after.is_current
            assert after.publication_intents == before.publication_intents
            assert input_evidence(store) == inputs
            if mode == "frozen":
                assert isinstance(after.attempt.lifecycle, UnknownOutcomeAttempt)
                assert all(isinstance(row.lifecycle, FailedResponse) for row in after.obligations)
                assert after.replay.require_assessment().facts & ReplayFact.UNKNOWN_EFFECTS
                assert not after.replay.require_assessment().replay_safe
                assert not after.publication_evidence
                assert PublicationAppendDispatches.count(store.session._connection) == 0
                # Re-enter the ordinary preparation resolver after recovery: a retained
                # failed reply must not become a permanent restart trap.
                with store.session.capture(comms.bus) as boundary:
                    assert resolve_retained_response_dispatches(
                        store, comms.bus, boundary, owner_lookup=owner.incarnation.lookup) == ()
            else:
                assert after.completed_response()
                assert len(after.publication_evidence) == 1
            pointer = CurrentExecutions.require(store.session._connection, owner_lookup=owner.incarnation.lookup)
            assert not pointer.unresolved
        RecoveryMonitorCapability.recover_owners(comms.owners, (owner,))
    assert comms.bus.bus.revision() == bus_revision
    assert FileRevision.capture(InputDispositions.path_in(root)) == dispositions


def test_live_owner_cannot_retire_frozen_reply_and_partial_publication_is_not_unattempted(tmp_path):
    case = _ready(tmp_path, extra_targets=("owner",))
    try:
        routes = tuple(row.exact_target for row in case.store.get("exec").require_wire_responses())
        for target in routes:
            prepare_fenced_response(case.store, case.bus, case.fence, "Frozen route answer",
                                    exact_target=target, owner_witness=case.witness)
        with pytest.raises(ResponseNotDispatched), case.store.session.capture(case.bus) as boundary:
            resolve_retained_response_dispatches(case.store, case.bus, boundary,
                                                owner_lookup=case.owner_lookup)
        with pytest.raises(RecoveryBlocked):
            with _observe_native_release(case.store, "exec"):
                pytest.fail("a live owner is not a released owner")
        publish_fenced_response(case.store, case.bus, case.fence,
                                exact_target=routes[0], owner_witness=case.witness)
        with case.store.session.writing():
            assert not unattempted_response_dispatches(case.store, case.bus, case.store.get("exec"))
        assert case.store.get("exec").is_current
    finally:
        case.close()


@_cm
def _observe_native_release(store, execution_id: str):
    from agent_comms.comms import wire as _wire
    comms = _wire(store.session.path.parent)
    with (store.session.capture(comms.bus) as boundary,
          comms.owners.releases.reading() as releases):
        with VerifiedOwnerLoss.observe_acquired_release(store, execution_id, boundary, releases) as proof:
            yield proof


# --- test_interrupted_delivery_recovery.py ---

tmp_path = private_root_fixture


async def reserve_one(comms, agent, root_id, owner, body):
    """Publish one message to the owner and reserve it, as an owner that died after the
    reservation and before the queue handoff left it: the storage operation runs without
    its live result being placed."""
    message = publish_initial(comms, "sender", owner.name, body)
    store_path = comms.root / "coordination.sqlite3"
    lookup = owner.incarnation.lookup
    await DrainRecipient(
        bus=comms.bus, root_id=root_id, thread_name=owner.name,
    ).accepted(store_path)
    with Coordination(str(store_path)) as store:
        assignments = pending_sealed_assignments(store, lookup)
        deliveries = comms.bus.bus.deliveries_for_references(
            tuple(row.source for row in assignments))
    reserved = []
    await Coordination.run_worker(partial(
        DeliveredInput.reserve_pending, agent.inputs, owner.name, root_id,
        tuple(zip(deliveries, assignments, strict=True)), (), reserved,
    ))
    (item, _content), = reserved
    return message, item, assignments[0], store_path, lookup


@pytest.mark.parametrize("native_bound", [False, True])
async def test_interrupted_following_delivery_recovers_only_before_native_send(
    tmp_path, native_bound,
):
    comms, agent, root_id, session_id = _session(tmp_path)
    owner = comms.registry.require("beta")
    message, item, assignment, store_path, lookup = await reserve_one(
        comms, agent, root_id, owner, "must survive selection")
    with Coordination(str(store_path)) as store:
        paused = store.assignments.get(assignment.assignment_id)
    assert isinstance(paused.lifecycle, DeferredAssignment)
    assert paused.lifecycle.execution_id is None

    row = stored_inputs(agent.inputs.dispositions.root).lookup(item.key)
    assert not row.is_natively_bound()
    if native_bound:
        leased = comms.agents.begin_turn(owner.name, TurnId('9c4c7984ba66b4cb4fc11ce230b963d3'))
        assert agent.inputs.dispositions.bind(
            item.key,
            claim_scope=row.claim_generation,
            turn_id=leased.thread.require_turn_lease().turn_id,
            native_id=InputId("a" * 32),
            text=row.source_text,
        )
        assert comms.agents.finish_turn(leased.turn_lease)

    if not native_bound:
        agent.inputs.state(session_id).queued = {item.input_id: item}
        assert await DeliveredInput.recover_interrupted(
            agent.inputs, agent.inputs.state(session_id), comms.registry.entry(owner.name).entry, root_id,
        ) == 0
        agent.inputs.state(session_id).queued = {}

    recovered = await DeliveredInput.recover_interrupted(
        agent.inputs, agent.inputs.state(session_id), comms.registry.entry(owner.name).entry, root_id,
    )
    with Coordination(str(store_path)) as store:
        current = store.assignments.get(paused.assignment_id)
        pending = pending_sealed_assignments(store, lookup)
    if native_bound:
        assert recovered == 0
        assert isinstance(current.lifecycle, DeferredAssignment)
        assert not pending
    else:
        assert recovered == 1
        assert isinstance(current.lifecycle, FullPendingAssignment)
        assert tuple(row.assignment_id for row in pending) == (current.assignment_id,)
        assert isinstance(stored_inputs(agent.inputs.dispositions.root).lookup(item.key), NotSentInput)

    assert message.seq == current.wire_seq
    await agent.shutdown()


async def test_empty_delivery_recovery_does_not_wait_for_sql_writer(tmp_path):
    comms, agent, root_id, session_id = _session(tmp_path)
    entry = comms.registry.entry("beta").entry
    try:
        with Coordination(str(comms.root / "coordination.sqlite3")) as store, store.session.writing():
            assert await asyncio.wait_for(DeliveredInput.recover_interrupted(
                agent.inputs, agent.inputs.state(session_id), entry, root_id,
            ), 1) == 0
    finally:
        await agent.shutdown()


async def test_recovery_without_paused_assignments_is_read_only(tmp_path):

    comms, agent, root_id, session_id = _session(tmp_path)
    owner = comms.registry.require("beta")
    _message, item, _assignment, store_path, _lookup = await reserve_one(
        comms, agent, root_id, owner, "unbound recovery source")
    with Coordination(str(store_path)) as store:
        store.assignments.restore_unbound_delivery(item.assignment)
    path = CoordinationStore.path_in(comms.root)
    path.chmod(0o400)
    before = FileRevision.capture(path)
    try:
        assert await DeliveredInput.recover_interrupted(
            agent.inputs, agent.inputs.state(session_id), comms.registry.entry("beta").entry, root_id,
        ) == 0
        assert FileRevision.capture(path) == before
        assert path.stat().st_mode & 0o777 == 0o400
    finally:
        path.chmod(0o600)
        await agent.shutdown()


# --- test_lifecycle_subclasses.py ---

FAILED_SUCCESSOR_SOURCES = (
    PromptStartingAttempt,
    PromptAcceptedAttempt,
    ModelRunningAttempt,
    ToolRunningAttempt,
    CompactionAttempt,
    SettlingAttempt,
    ModelStalledAttempt,
    AbortingAttempt,
    RetryingAttempt,
    ProviderUnavailableAttempt,
)


@pytest.mark.parametrize("source", FAILED_SUCCESSOR_SOURCES)
def test_attempt_failure_successor_accepts_declared_unknown_subclass(source):
    assert source(1).may_become(UnknownOutcomeAttempt())
    assert source.successors().count(UnsuccessfulTerminal) == 1


def test_native_prompt_acceptance_and_tool_permission_follow_the_stored_attempt(tmp_path):
    with ready(tmp_path / "coordination.sqlite3", origin=AcpOrigin) as store:
        _, fence = started(store)
        turn = DurableTurn(store, fence, 1, InputId("accepted-input"))
        assert not turn.model_started
        assert store.get("exec").require_attempt().lifecycle.tool_claim_open
        turn.accepted(PromptAccepted())
        assert turn.current is PromptAcceptedAttempt
        assert store.get("exec").require_attempt().lifecycle.tool_claim_open
        turn.advance(ModelRunningAttempt)
        assert turn.model_started
        assert store.get("exec").require_attempt().lifecycle.tool_claim_open
        turn.advance(ToolRunningAttempt)
        assert store.get("exec").require_attempt().lifecycle.tool_claim_open


def test_attempt_transition_table_expands_declared_failure_subclasses():
    transitions = AttemptState.transition_table()

    for source in FAILED_SUCCESSOR_SOURCES:
        assert {AttemptFailedAttempt.declared_name, UnknownOutcomeAttempt.declared_name} <= transitions[
            source.declared_name
        ]


@pytest.mark.parametrize("authorized", [False, True])
def test_unknown_settles_failed_in_current_store(tmp_path, authorized):
    with ready(tmp_path / "coordination.sqlite3", origin=AcpOrigin) as store:
        _, fence = started(store)
        if authorized:
            with store.session.writing() as db:
                ReplayAssessments.authorize_if_unobserved(db, "exec")
            final = store.advance(
                fence, PromptStartingAttempt, expected_pointer_revision=1,
                backend_done=True, process_dead=True,
            ).value
            outcome = store.settle_nonpublication(
                final.fence, expected_pointer_revision=1, outcome=UnknownOutcomeAttempt(),
            ).value
        else:
            outcome = store.fail_unknown(fence, expected_pointer_revision=1).value
        assert type(outcome.attempt.lifecycle) is UnknownOutcomeAttempt
        assert type(outcome.execution.lifecycle) is FailedExecution
        assert outcome.replay.require_assessment().facts & ReplayFact.UNKNOWN_EFFECTS
        assert not outcome.can_retry


@pytest.mark.parametrize("terminal, outcome, contribution, prior, retryable", [
    (PendingStopReason, UnknownOutcomeAttempt, ReplayFact.UNKNOWN_EFFECTS, ReplayFact.NONE, False),
])
def test_stop_reason_records_its_owned_recovery(
    tmp_path, terminal, outcome, contribution, prior, retryable,
):
    with ready(tmp_path / "coordination.sqlite3", origin=AcpOrigin) as store:
        with store.session.writing() as db:
            ReplayAssessments.accumulate(db, "exec", prior)
            observed = terminal.record_recovery(db, store.get("exec").execution)
            assessment = ReplayAssessments.for_execution(db, "exec")
            assert type(observed) is outcome
            assert observed.replay_contribution == contribution
            assert assessment.require_assessment().facts == (contribution | prior)
            assert assessment.allows_retry is retryable


@pytest.mark.parametrize("predecessor", [AttemptFailedAttempt, UnknownOutcomeAttempt])
def test_sql_retry_predecessor_is_not_every_unsuccessful_outcome(tmp_path, predecessor):
    with ready(tmp_path / "coordination.sqlite3", origin=AcpOrigin) as store:
        _, fence = started(store)
        with store.session.writing() as db:
            ReplayAssessments.authorize_if_unobserved(db, "exec")
        final_evidence(store, fence)
        snapshot = store.get("exec")
        attempt = snapshot.require_attempt()
        with store.session.writing() as db:
            # Deliberately preserve otherwise-valid retry authority to verify
            # SQL rejects UNKNOWN independently of Python settlement policy.
            AttemptRecord.update(
                db, where="execution_id=? AND attempt_ordinal=?", parameters=("exec", 1),
                lifecycle=predecessor(), revision=attempt.revision + 1,
            )
            ExecutionRecord.update(
                db, where="execution_id=?", parameters=("exec",),
                lifecycle=DeferredExecution(1), revision=snapshot.execution.revision + 1,
            )
            CurrentExecutions.update(
                db, where="owner_lookup=?", parameters=(snapshot.execution.owner_lookup,),
                execution_id=NoPointedExecution(), attempt_ordinal=NoPointedAttempt(), pointer_revision=snapshot.pointer_revision + 1,
            )
        store.participants.advance_generation(
            snapshot.execution.owner_lookup, expected_generation=1)
        next_attempt = replace(
            attempt, attempt_ordinal=2, owner_generation=2,
            owner_token_digest=prepare_fence_token(), lifecycle=PromptStartingAttempt(1000),
            revision=1, last_progress_at_ms=None, reason_code=NoReasonCode(),
        )
        if predecessor is UnknownOutcomeAttempt:
            with pytest.raises(sqlite3.IntegrityError):
                with store.session.writing() as db:
                    next_attempt.insert(db)
        else:
            # The ordinary failed predecessor still reaches the insert. Roll
            # back because this check intentionally does not activate attempt 2.
            db = store.session._connection
            db.execute("BEGIN IMMEDIATE")
            try:
                next_attempt.insert(db)
            finally:
                db.execute("ROLLBACK")


@pytest.mark.parametrize("outcome, allowed", [
    (AttemptFailedAttempt(), True),
    (UnknownOutcomeAttempt(), False),
])
def test_python_retry_permission_matches_the_outcome(outcome, allowed):
    assert outcome.permits_retry() is allowed
    assert DeferredExecution(1).can_retry(
        authorized=True, attempt=outcome, is_current=False,
    ) is allowed


# --- test_stop_grant.py ---

@pytest.fixture
async def live_input(
    private_directory: Path, native_runtime_package: VerifiedNativePackage,
) -> AsyncIterator[PrivateSendClaim]:
    async with prepared_native_input(private_directory, max_attempts=2) as claim:
        comms = claim.selected.comms
        agent = CommsAgent(comms, auto_wake=True)
        try:
            # Bind the actual session/socket, but do not start its input drain:
            # the control owns the unsent/GRANT boundary, never a model prompt.
            await agent.sessions.bind_owned(
                comms.registry.require("beta"), AcpSessionId("beta"),
            )
            yield claim
        finally:
            await agent.shutdown()


@pytest.mark.parametrize("stop_first", (True, False), ids=("stop-first", "grant-first"))
async def test_registry_stop_orders_real_native_grant_and_preserves_input(
    live_input: PrivateSendClaim, stop_first: bool,
) -> None:
    claim = live_input
    participant = claim.selected
    comms = participant.comms
    owner = comms.registry.require("beta")
    before = comms.registry.snapshot().claim_generation(owner.name)
    with Coordination(comms.root / "coordination.sqlite3") as store:
        coordinator_before = store.participants.get(owner.incarnation.lookup).owner_identity
        attempt_before = store.get(participant.batch.execution_id).attempt

    def record_grant() -> None:
        with claim(claim.session.identity):
            pass

    if not stop_first:
        await Coordination.run_worker(record_grant)
    owners = await Coordination.run_worker(partial(comms.owners.fence_stop, owner.name))
    ((_, fenced),) = owners
    assert fenced > before
    if stop_first:
        with pytest.raises(StaleFence):
            await Coordination.run_worker(record_grant)

    with Coordination(comms.root / "coordination.sqlite3") as store:
        original = NativeRuntimeInput.require(store.session._connection, input_id=claim.input_id)
        assert original.sent_owner_claimed_generation.matches(before) is (not stop_first)
        assert store.get(participant.batch.execution_id).attempt == attempt_before
        assert store.participants.get(owner.incarnation.lookup).owner_identity == coordinator_before

    # The real receiver requires a fenced owner before it can retire the session.
    await Coordination.run_worker(partial(comms.owners._stop_processes, owners))
    snapshot = comms.registry.snapshot()
    after = snapshot.claim_generation(owner.name)
    assert after > fenced
    release = comms.owners.releases.read_many((owner.name,))[owner.name]
    assert release.current(snapshot, owner, fenced)
    original.sent_owner_claimed_generation.require_release(release, snapshot, owner)
    assert owner.require_process().alive()  # Logical retirement must not kill its shared host.
    comms.owners._finish_stopped_owners(owners)
    assert comms.registry.snapshot().claim_generation(owner.name) == after

    RecoveryMonitorCapability.settle_stopped_owners(comms.owners, (owner,))
    with Coordination(comms.root / "coordination.sqlite3") as store:
        settled = store.get(participant.batch.execution_id)
        assert not settled.is_current
        # A missing context proof cannot establish unsent input in either order.
        assert type(settled.attempt.lifecycle) is UnknownOutcomeAttempt
        assert NativeRuntimeInput.require(store.session._connection, input_id=claim.input_id) == original
        assert settled.attempt.attempt_ordinal < settled.execution.max_attempts
        with pytest.raises(RecoveryBlocked):
            settled.attempt.require_retry(settled)


async def test_public_stop_fences_grant_before_session_retirement(
    live_input: PrivateSendClaim,
) -> None:
    claim = live_input
    comms = claim.selected.comms
    owner = comms.registry.require("beta")
    before = comms.registry.snapshot().claim_generation(owner.name)
    with Coordination(comms.root / "coordination.sqlite3") as store:
        original = NativeRuntimeInput.require(store.session._connection, input_id=claim.input_id)

    # Keep the original input at its pre-GRANT boundary; Stop owns every phase.
    await Coordination.run_worker(partial(comms.owners.stop, owner.name))
    snapshot = comms.registry.snapshot()
    release = comms.owners.releases.read_many((owner.name,))[owner.name]
    assert release.before > before
    assert release.current(snapshot, owner, release.before)
    assert owner.require_process().alive()
    with Coordination(comms.root / "coordination.sqlite3") as store:
        settled = store.get(claim.selected.batch.execution_id)
        assert not settled.is_current
        assert type(settled.attempt.lifecycle) is UnknownOutcomeAttempt
        assert NativeRuntimeInput.require(store.session._connection, input_id=claim.input_id) == original
        with pytest.raises(RecoveryBlocked):
            settled.attempt.require_retry(settled)


