"""Composition and explicit bootstrap of the private coordination owners."""

from __future__ import annotations

import asyncio
import logging
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator, Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import AbstractContextManager, ExitStack, asynccontextmanager
from contextvars import ContextVar
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Final, Self, TypeVar

from agent_comms.coordination.assignment_store import AssignmentStore
from agent_comms.coordination.participant_store import ParticipantStore
from agent_comms.coordination.service_passes import ServicePassStore
from agent_comms.coordination.session import (
    CoordinationSession,
    CoordinationSessionOwner,
    NativeCoordinationSession,
    ReadNativeCoordinationSession,
    system_clock,
)
from agent_comms.coordination.work import CoordinationWork
from agent_comms.coordination.working_memory_annotations import WorkingMemoryAnnotations
from agent_comms.execution.async_retirement import join_retirement
from agent_comms.execution.publication_measurements import (
    CoordinatorRun,
    CoordinatorWait,
    WorkCpu,
)
from agent_comms.storage.store_files import DEFAULT_STORE_CONTENTION, StoreContention
from agent_comms.closable import ClosableResource
from agent_comms.coordination.results import AlreadyApplied
from agent_comms.coordination.results import Applied
from agent_comms.coordination.tables.attempts import AttemptRecord
from agent_comms.coordination.attempt_start import AttemptStart
from agent_comms.coordination.attempt_states import AttemptState
from agent_comms.coordination.session import CoordinationCapture
from agent_comms.coordination.errors import CoordinationError
from agent_comms.coordination.assignment_states import EngagedAssignment
from agent_comms.coordination.reason_codes import GivenReasonCode
from agent_comms.coordination.errors import IdentityConflict
from agent_comms.coordination.reason_codes import NoReasonCode
from agent_comms.coordination.owner_fence import OwnerFence
from agent_comms.coordination.reason_codes import ReasonCode
from agent_comms.coordination.snapshot import RecoverySnapshot
from agent_comms.coordination.tables.executions import ReplayAssessments
from agent_comms.coordination.errors import StaleFence
from agent_comms.coordination.errors import StaleRevision
from agent_comms.coordination.attempt_states import TerminalAttempt
from agent_comms.execution.turn_failure import TurnFailure
from agent_comms.coordination.attempt_states import UnknownOutcomeAttempt
from agent_comms.coordination.tables.assignments import WakeAssignment
from dataclasses import replace
from agent_comms.coordination.tables.assignments import ExecutionAssignmentLink
from agent_comms.coordination.tables.executions import ExecutionProvenance
from agent_comms.coordination.tables.executions import ExecutionRecord
from agent_comms.coordination.execution_states import FailedExecution
from agent_comms.coordination.obligation_states import FailedResponse
from agent_comms.coordination.execution_states import PendingExecution
from agent_comms.coordination.obligation_states import PendingResponse
from agent_comms.coordination.execution_states import QueuedExecution
from agent_comms.coordination.tables.responses import ResponseObligation
from agent_comms.execution.selected.source_batch import SelectedSource
from agent_comms.nominal.field_codec import ThreadLookup
import sqlite3
from agent_comms.coordination.tables.publications import PublicationEvidence
from agent_comms.coordination.tables.publications import PublicationIntents
from agent_comms.coordination.tables.recovery import RecoveryAudit
from dataclasses import dataclass

@dataclass(frozen=True, slots=True)
class StartResult:
    snapshot: RecoverySnapshot
    fence: OwnerFence


if TYPE_CHECKING:
    from agent_comms.comms import Comms
    from agent_comms.execution.watch_passes import Watch

Result = TypeVar("Result")


class CoordinationRoute(ABC):
    """The async store lifetime selected by the caller's context."""

    __slots__ = ()

    @abstractmethod
    async def run(
        self,
        store_type: type[Coordination],
        path: str | Path,
        operation: Callable[..., Result],
        clock_ms: Callable[[], int],
        contention: StoreContention,
    ) -> Result: ...

    @abstractmethod
    async def run_read(
        self,
        store_type: type[Coordination],
        path: str | Path,
        operation: Callable[..., Result],
        clock_ms: Callable[[], int],
        contention: StoreContention,
    ) -> Result: ...


class StandaloneRoute(CoordinationRoute):
    """Callers outside a worker own their stores for one joined operation."""

    __slots__ = ()

    async def run(
        self,
        store_type: type[Coordination],
        path: str | Path,
        operation: Callable[..., Result],
        clock_ms: Callable[[], int],
        contention: StoreContention,
    ) -> Result:
        return await store_type.run_worker(
            partial(store_type._run_owned, path, operation, clock_ms, contention)
        )

    async def run_read(
        self,
        store_type: type[Coordination],
        path: str | Path,
        operation: Callable[..., Result],
        clock_ms: Callable[[], int],
        contention: StoreContention,
    ) -> Result:
        return await store_type.run_worker(
            partial(store_type._run_read_owned, path, operation, clock_ms, contention)
        )


STANDALONE_ROUTE: Final = StandaloneRoute()


class Coordination(ClosableResource, CoordinationWork, CoordinationSessionOwner):
    session: CoordinationSession
    assignments: AssignmentStore
    participants: ParticipantStore
    session_type = NativeCoordinationSession
    _worker: ContextVar[CoordinationRoute] = ContextVar(
        "coordination_worker",
        default=STANDALONE_ROUTE,
    )

    @classmethod
    @asynccontextmanager
    async def worker(cls, path: str | Path) -> AsyncIterator[CoordinationWorker]:
        """Own this process's async stores until every native producer has retired."""
        async with CoordinationWorker(cls, path) as worker:
            token = cls._worker.set(worker)
            try:
                yield worker
            finally:
                cls._worker.reset(token)

    @classmethod
    async def watch_worker(
        cls, watch: Watch, opened_wire: Callable[[], AbstractContextManager[Comms]],
        passes: ServicePassStore,
    ) -> None:
        """Join each entered pass before idling; cancellation also joins borrowed work.

        Each outcome is recorded where the teammate's standing rules read it, because the
        connector's log reaches nobody.
        """
        name = type(watch).__name__
        while True:
            (outcome,) = await asyncio.gather(
                watch.run(opened_wire), return_exceptions=True,
            )
            if isinstance(outcome, asyncio.CancelledError):
                raise outcome
            if isinstance(outcome, Exception):
                logging.error("Service worker pass failed: %s", name, exc_info=outcome)
                await cls.run_worker(partial(passes.failed, name, outcome))
                await cls.run_worker(partial(watch.failed, opened_wire, outcome))
            else:
                await cls.run_worker(partial(passes.passed, name))
            await watch.wait_next(cls.watch_period)

    @classmethod
    async def run_async(
        cls, path: str | Path, operation: Callable[[Self], Result], *,
        clock_ms: Callable[[], int] = system_clock,
        contention: StoreContention = DEFAULT_STORE_CONTENTION,
    ) -> Result:
        """Join an operation before releasing its caller's resources.

        A resident worker owns the connection; other callers own it for this
        operation. Neither may export the connection or its borrowed resources.
        """
        return await cls._worker.get().run(cls, path, operation, clock_ms, contention)

    @classmethod
    def _run_owned(
        cls, path: str | Path, operation: Callable[[Self], Result],
        clock_ms: Callable[[], int], contention: StoreContention,
    ) -> Result:
        with cls(str(path), clock_ms=clock_ms, contention=contention) as store:
            return operation(store)

    @classmethod
    async def run_read_async(
        cls, path: str | Path, operation: Callable[[Self], Result], *,
        clock_ms: Callable[[], int] = system_clock,
        contention: StoreContention = DEFAULT_STORE_CONTENTION,
    ) -> Result:
        """Run a typed coordination read; the callback bounds its snapshot."""
        return await cls._worker.get().run_read(cls, path, operation, clock_ms, contention)

    @classmethod
    def _run_read_owned(
        cls, path: str | Path, operation: Callable[[Self], Result],
        clock_ms: Callable[[], int], contention: StoreContention,
    ) -> Result:
        with cls(
            str(path),
            clock_ms=clock_ms,
            contention=contention,
            session_type=ReadNativeCoordinationSession,
        ) as store:
            return operation(store)

    def __init__(
        self, path: str, *, clock_ms: Callable[[], int] = system_clock,
        contention: StoreContention = DEFAULT_STORE_CONTENTION,
        session_type: type[CoordinationSession] | None = None,
    ):
        owner = self.session_type if session_type is None else session_type
        self.session = owner(path, clock_ms=clock_ms, contention=contention)
        self._bind_tables()

    def _bind_tables(self) -> None:
        self.participants = ParticipantStore(self.session)
        self.assignments = AssignmentStore(self.session)
        self.annotations = WorkingMemoryAnnotations(self.session)

    def close(self) -> None:
        self.session.close()

    def require_fence(self, fence: OwnerFence) -> tuple[RecoverySnapshot, AttemptRecord]:
        snapshot = self.get(fence.execution_id)
        attempt = snapshot.require_current_attempt()
        if (
            attempt.authority != fence.authority
            or self.participants.get(attempt.owner_lookup).owner_identity.generation
            != attempt.owner_generation
        ):
            raise StaleFence("attempt fence is not current")
        if attempt.revision != fence.revision:
            raise StaleRevision("attempt fence revision changed")
        return snapshot, attempt

    def start(self, request: AttemptStart) -> Applied[StartResult] | AlreadyApplied[StartResult]:
        digest = request.digest
        with self.session.writing() as db:
            snapshot = self.get(request.execution_id)
            old = AttemptRecord.one(
                db, execution_id=request.execution_id, owner_token_digest=digest
            )
            if old is not None:
                return AlreadyApplied(StartResult(snapshot, request.replayed_fence(snapshot, old)))
            if AttemptRecord.one(db, owner_token_digest=digest) is not None:
                raise IdentityConflict("prepared fence token has already been issued")
            request.validate(snapshot, self.participants.get(snapshot.execution.owner_lookup))
            request.activate(self.session, snapshot)
            self._resume_retry(snapshot, request)
            return Applied(StartResult(self.get(request.execution_id), request.fence(1)))

    def reengage_assignments(self, snapshot: RecoverySnapshot) -> None:
        db = self.session._connection
        for assignment in snapshot.assignments:
            WakeAssignment.update(
                db,
                where="assignment_id=?",
                parameters=(assignment.assignment_id,),
                lifecycle=EngagedAssignment.build(
                    assignment.lifecycle.mode,
                    assignment.lifecycle.execution_id,
                    assignment.lifecycle.exact_target,
                ),
                revision=assignment.revision + 1,
                updated_at_ms=self.session.now(assignment.updated_at_ms),
            )

    def _resume_retry(self, snapshot: RecoverySnapshot, request: AttemptStart) -> None:
        """Revoke prior replay proof and reengage coupled response/claim state atomically."""
        for obligation in snapshot.obligations:
            obligation.lifecycle.resume_response(self.session, obligation, request.execution_id)
        snapshot.execution.lifecycle.resume_assignments(self, snapshot)

    def advance(
        self,
        fence: OwnerFence,
        phase: type[AttemptState],
        *,
        expected_pointer_revision: int,
        backend_done: bool = False,
        process_dead: bool = False,
        progress: bool = False,
        reason_code: ReasonCode = NoReasonCode(),
    ) -> Applied[StartResult]:
        if any(type(value) is not bool for value in (backend_done, process_dead, progress)):
            raise ValueError("attempt finality and progress must be booleans")
        if phase.items_with(TerminalAttempt, phase):
            raise IdentityConflict("terminal phases require atomic settlement")
        with self.session.writing():
            snapshot, attempt = self.require_fence(fence)
            if snapshot.pointer_revision != expected_pointer_revision:
                raise StaleRevision("pointer revision changed")
            attempt.advance(
                self.session,
                phase,
                backend_done=backend_done,
                process_dead=process_dead,
                progress=progress,
                reason_code=reason_code,
            )
            after = self.get(fence.execution_id)
            return Applied(
                StartResult(after, replace(fence, revision=after.require_attempt().revision))
            )

    def fail_unknown(
        self,
        fence: OwnerFence,
        *,
        expected_pointer_revision: int,
        boundary: CoordinationCapture = CoordinationCapture(),
    ) -> Applied[RecoverySnapshot]:
        """Atomically fail a fenced, reaped backend; UNKNOWN is never replayable.

        The live runner holds registry owner exclusion and has completed native
        child/tool cleanup. Finality here is local, not provider acceptance.
        """
        with self.session.settlement(boundary) as acquired:
            snapshot, attempt = self.require_fence(fence)
            if snapshot.pointer_revision != expected_pointer_revision:
                raise StaleRevision("pointer revision changed")
            if bool(snapshot.publication_intents):
                raise CoordinationError("UNKNOWN failure cannot resolve frozen publication")
            if not (attempt.lifecycle.backend_done and attempt.lifecycle.process_dead):
                attempt.advance(
                    self.session,
                    type(attempt.lifecycle),
                    backend_done=True,
                    process_dead=True,
                    progress=False,
                    reason_code=GivenReasonCode("native_unknown"),
                )
            self.get(fence.execution_id).settle(
                self.session, UnknownOutcomeAttempt(), GivenReasonCode("native_unknown"), acquired
            )
            return Applied(self.get(fence.execution_id))

    def settle_nonpublication(
        self,
        fence: OwnerFence,
        *,
        expected_pointer_revision: int,
        outcome: TerminalAttempt,
        reason_code: ReasonCode = NoReasonCode(),
        failure: TurnFailure | None = None,
    ) -> Applied[RecoverySnapshot]:
        with self.session.settlement() as acquired:
            snapshot, _ = self.require_fence(fence)
            if snapshot.pointer_revision != expected_pointer_revision:
                raise StaleRevision("pointer revision changed")
            if failure is not None:
                failure.prepare_execution_retry(
                    self.session._connection, fence.execution_id, ReplayAssessments,
                )
                snapshot, _ = self.require_fence(fence)
            snapshot.settle(self.session, outcome, reason_code, acquired)
            return Applied(self.get(fence.execution_id))

    def create(
        self,
        execution_id: str,
        origin: type[ExecutionProvenance],
        owner_lookup: ThreadLookup,
        max_attempts: int,
        *,
        sources: tuple[SelectedSource, ...] = (),
    ) -> Applied[RecoverySnapshot] | AlreadyApplied[RecoverySnapshot]:
        with self.session.writing() as db:
            assignments = tuple(source.assignment for source in sources)
            return self._create(db, execution_id, origin, owner_lookup, max_attempts, sources, assignments)

    def create_after_triage(
        self,
        execution_id: str,
        origin: type[ExecutionProvenance],
        owner_lookup: ThreadLookup,
        max_attempts: int,
        *,
        sources: tuple[SelectedSource, ...],
        settled: tuple[WakeAssignment, ...],
    ) -> Applied[RecoverySnapshot] | AlreadyApplied[RecoverySnapshot]:
        """Engage exactly the rows witnessed by the original triage proof commit."""
        with self.session.writing() as db:
            assignments = tuple(source.assignment for source in sources)
            if assignments != settled:
                raise StaleRevision("original claims changed after proved native settlement")
            return self._create(db, execution_id, origin, owner_lookup, max_attempts, sources, assignments)

    def _create(
        self,
        db: sqlite3.Connection,
        execution_id: str,
        origin: type[ExecutionProvenance],
        owner_lookup: ThreadLookup,
        max_attempts: int,
        sources: tuple[SelectedSource, ...],
        assignments: tuple[WakeAssignment, ...],
    ) -> Applied[RecoverySnapshot] | AlreadyApplied[RecoverySnapshot]:
        """The single creation algorithm, under its caller's owning transaction."""
        for source in sources:
            if source.store is not self.assignments:
                raise IdentityConflict("execution source belongs to another assignment store")
        assignment_ids = tuple(source.assignment_id for source in sources)
        origin.require_sources(sources)
        row = ExecutionRecord.one(self.session._connection, execution_id=execution_id)
        if row is not None:
            snapshot = self.get(execution_id)
            e = snapshot.execution
            if (
                e.origin,
                e.owner_lookup,
                e.max_attempts,
                tuple(sorted(row.exact_target for row in snapshot.obligations)),
                tuple(link.assignment_id for link in snapshot.links),
            ) != (
                origin,
                owner_lookup,
                max_attempts,
                tuple(sorted({source.delivery.message.exact_reply_target for source in sources})),
                assignment_ids,
            ):
                raise IdentityConflict("execution identity conflicts")
            return AlreadyApplied(snapshot)
        participant = self.participants.get(owner_lookup)
        if not participant.committed:
            raise IdentityConflict("execution requires committed current owner")
        if not isinstance(max_attempts, int) or max_attempts <= 0:
            raise ValueError("max_attempts must be positive")
        if len(set(assignment_ids)) != len(assignment_ids):
            raise IdentityConflict("duplicate claim membership")
        now = self.session.now()
        ExecutionRecord(
            execution_id=execution_id,
            origin=origin,
            lifecycle=QueuedExecution(),
            owner_lookup=owner_lookup,
            revision=1,
            max_attempts=max_attempts,
            reason_code=NoReasonCode(),
            created_at_ms=now,
            updated_at_ms=now,
        ).insert(db)
        routes = {}
        for ordinal, (source, assignment) in enumerate(zip(sources, assignments, strict=True)):
            assignment_id = source.assignment_id
            exact_target = source.delivery.message.exact_reply_target
            routes.setdefault(exact_target, None)
            assignment.lifecycle.require_engageable()
            if assignment.recipient_lookup != owner_lookup:
                raise IdentityConflict('claim cannot engage this execution')
            assignment.lifecycle.require_unengaged_for()
            decision = EngagedAssignment.build(
                assignment.lifecycle.mode, execution_id, exact_target
            )
            updated = WakeAssignment.update(
                db,
                where="assignment_id=? AND revision=?",
                parameters=(assignment_id, assignment.revision),
                lifecycle=decision,
                revision=assignment.revision + 1,
                updated_at_ms=self.session.now(assignment.updated_at_ms),
            )
            if updated.rowcount != 1:
                raise StaleRevision("original claim changed during engagement")
            ExecutionAssignmentLink(execution_id, assignment_id, ordinal).insert(db)
        for exact_target in routes:
            ResponseObligation(
                execution_id,
                exact_target,
                PendingResponse(),
                None,
                now,
                now,
                1,
            ).insert(db)
        return Applied(self.get(execution_id))

    def mark_pending(
        self, execution_id: str, *, expected_revision: int
    ) -> Applied[RecoverySnapshot]:
        with self.session.writing() as db:
            snapshot = self.get(execution_id)
            if snapshot.execution.revision != expected_revision:
                raise StaleRevision("execution revision changed")
            snapshot.execution.lifecycle.require_queued()
            ExecutionRecord.update(
                db,
                where="execution_id=? AND revision=?",
                parameters=(execution_id, expected_revision),
                lifecycle=PendingExecution(),
                revision=expected_revision + 1,
                updated_at_ms=self.session.now(snapshot.execution.updated_at_ms),
            )
            return Applied(self.get(execution_id))

    def fail_unstarted(
        self,
        execution_id: str,
        *,
        expected_revision: int,
        reason_code: GivenReasonCode,
    ) -> Applied[RecoverySnapshot]:
        """Fail queued/pending work; v2 cannot resume a pre-attempt deferral."""
        with self.session.writing() as db:
            before = self.get(execution_id)
            execution = before.execution
            if execution.revision != expected_revision:
                raise StaleRevision("execution revision changed")
            execution.lifecycle.require_unstarted()
            now = self.session.now(execution.updated_at_ms)
            ExecutionRecord.update(
                db,
                where="execution_id=?",
                parameters=(execution_id,),
                lifecycle=FailedExecution(),
                revision=execution.revision + 1,
                reason_code=reason_code,
                updated_at_ms=now,
            )
            for obligation in before.obligations:
                ResponseObligation.update(
                    db,
                    where="execution_id=? AND exact_target=?",
                    parameters=(execution_id, obligation.exact_target),
                    lifecycle=FailedResponse(),
                    revision=obligation.revision + 1,
                    reason_code=reason_code,
                    updated_at_ms=self.session.now(obligation.updated_at_ms),
                )
            for assignment in before.assignments:
                WakeAssignment.update(
                    db,
                    where="assignment_id=?",
                    parameters=(assignment.assignment_id,),
                    lifecycle=FailedExecution.assignment_state().build(
                        assignment.lifecycle.mode,
                        assignment.lifecycle.execution_id,
                        assignment.lifecycle.exact_target,
                    ),
                    revision=assignment.revision + 1,
                    updated_at_ms=self.session.now(assignment.updated_at_ms),
                )
            return Applied(self.get(execution_id))

    def get(self, execution_id: str) -> RecoverySnapshot:
        with self.session.read():
            db = self.session._connection
            row = ExecutionRecord.one(self.session._connection, execution_id=execution_id)
            if row is None:
                raise IdentityConflict("unknown execution")
            execution = row
            ordinal = execution.lifecycle.current_attempt_ordinal
            attempt = (
                AttemptRecord.one(db, execution_id=execution_id, attempt_ordinal=ordinal)
                if ordinal is not None
                else None
            )
            links = tuple(
                ExecutionAssignmentLink.select(
                    db, where="execution_id=?", parameters=(execution_id,), order_by=("ordinal",)
                )
            )
            assignments = tuple(self.assignments.get(link.assignment_id) for link in links)
            replay = ReplayAssessments.for_execution(db, execution_id)
            obligations = tuple(ResponseObligation.select(db, where="execution_id=?",
                parameters=(execution_id,), order_by=("exact_target",)))
            intents = tuple(PublicationIntents.select(db, where="execution_id=?",
                parameters=(execution_id,), order_by=("exact_target",)))
            evidence = tuple(PublicationEvidence.select(db, where="execution_id=?",
                parameters=(execution_id,), order_by=("exact_target",)))
            audit = next(
                iter(
                    RecoveryAudit.read(
                        db.execute(
                            f"SELECT * FROM {RecoveryAudit.declared_name} WHERE execution_id=? "
                            "ORDER BY audit_id DESC LIMIT 1",
                            (execution_id,),
                        )
                    )
                ),
                None,
            )
            pointer = self.participants.get(execution.owner_lookup).pointer
            return RecoverySnapshot(
                execution,
                attempt,
                assignments,
                links,
                replay,
                obligations,
                intents,
                evidence,
                audit,
                pointer.execution_id,
                pointer.attempt_ordinal,
                pointer.pointer_revision,
                pointer.execution_id.otherwise(None) == execution_id,
            )


class StandaloneCoordination(Coordination):
    """SQL-only consumers explicitly select the standalone session capability."""

    session_type = CoordinationSession


class CoordinationWorker(CoordinationRoute):
    """One executor thread owns the worker's writer, reader and their retirement.

    The context binding is not keyed by path. Registry-only work still runs
    independently through Coordination.run_worker. The executor carries callback
    errors and owns scheduling/shutdown; join_retirement preserves cancellation.
    """

    def __init__(self, store_type: type[Coordination], path: str | Path):
        self.store_type, self.path = store_type, Path(path).absolute()
        self._executor = ThreadPoolExecutor(
            max_workers=1,
            initializer=self._open,
            thread_name_prefix="coordination-store",
        )

    def require(
        self,
        store_type: type[Coordination],
        path: str | Path,
        clock_ms: Callable[[], int],
        contention: StoreContention,
    ) -> None:
        # Match the resident factory, including its default clock/busy policy.
        # Another store identity or policy must never silently borrow it.
        if (store_type, Path(path).absolute(), clock_ms, contention) != (
            self.store_type,
            self.path,
            system_clock,
            DEFAULT_STORE_CONTENTION,
        ):
            raise ValueError("operation differs from the resident coordination owner")

    def _open(self) -> None:
        # A failed initializer closes partial construction on this same thread.
        with ExitStack() as resources:
            self._writer = resources.enter_context(self.store_type(str(self.path)))
            self._reader = resources.enter_context(
                self.store_type(
                    str(self.path),
                    session_type=ReadNativeCoordinationSession,
                )
            )
            self._resources = resources.pop_all()

    @staticmethod
    def _apply(operation: Callable[..., Result], store: Coordination, submitted: int) -> Result:
        name = WorkCpu.name_of(operation)
        started = CoordinatorRun.ledger.clock()
        CoordinatorWait.observed(name, submitted, started)
        try:
            return WorkCpu.measured(operation)(store)
        finally:
            # Closing the old per-operation connection rolled back unfinished
            # transactions even on normal return. Retain that callback boundary.
            db = store.session._connection
            if db.in_transaction:
                db.execute("ROLLBACK")
            CoordinatorRun.observed(name, started, CoordinatorRun.ledger.clock())

    def _write(self, operation: Callable[..., Result], submitted: int) -> Result:
        return self._apply(operation, self._writer, submitted)

    def _read(self, operation: Callable[..., Result], submitted: int) -> Result:
        return self._apply(operation, self._reader, submitted)

    async def _submit(self, operation: Callable[[], Result]) -> Result:
        pending = self._executor.submit(self.store_type.worker_context().run, operation)
        await join_retirement(asyncio.wrap_future(pending))
        return pending.result()

    async def run(
        self,
        store_type: type[Coordination],
        path: str | Path,
        operation: Callable[..., Result],
        clock_ms: Callable[[], int],
        contention: StoreContention,
    ) -> Result:
        self.require(store_type, path, clock_ms, contention)
        return await self._submit(partial(self._write, operation, CoordinatorWait.ledger.clock()))

    async def run_read(
        self,
        store_type: type[Coordination],
        path: str | Path,
        operation: Callable[..., Result],
        clock_ms: Callable[[], int],
        contention: StoreContention,
    ) -> Result:
        self.require(store_type, path, clock_ms, contention)
        return await self._submit(partial(self._read, operation, CoordinatorWait.ledger.clock()))

    def _close(self) -> None:
        self._resources.close()

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *_exc: object) -> None:
        try:
            await self._submit(self._close)
        finally:
            self._executor.shutdown(wait=True)
