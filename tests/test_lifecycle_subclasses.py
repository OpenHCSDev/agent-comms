"""Lifecycle successors include declared subclasses of an accepted state."""

from __future__ import annotations

import sqlite3
from dataclasses import replace

import pytest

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
