"""Read durable native evidence and order its informational ACP publication.

Delivery bookkeeping belongs to the connection, never to input permission or
the durable cursor. Every observation reads the cursor owner's original proof.
"""

from __future__ import annotations

import asyncio
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from functools import partial
from typing import TYPE_CHECKING

from acp.schema import SessionInfoUpdate
from python_introspect.nominal.async_types import UnitTask

from agent_comms.comms import Comms
from agent_comms.coordination.coordinator import Coordination
from agent_comms.coordination.database import CoordinationStore
from agent_comms.coordination.errors import DeferredRead, DeferredRetry
from agent_comms.execution.acp_extension import (
    CursorAdvancedUpdate,
    CursorEnvelope,
    UnavailableCursorObservation,
)
from agent_comms.execution.cursor_owner import CommittedCursorOwner, CursorOwner, CursorState
from agent_comms.execution.native_entries import NativeEvidenceScope
from agent_comms.execution.publication_measurements import PublicationMeasurements
from agent_comms.execution.session_updates import encode_updates
from agent_comms.messaging.message_bus import MessageBus
from agent_comms.messaging.publisher import ResponseWrites
from agent_comms.nominal.field_codec import AcpSessionId, InputId, RootId
from agent_comms.registry.presence_reads import CursorMetadataRead
from agent_comms.transport.attachment_scope import CursorScope
from agent_comms.transport.runtime_server import RuntimeServer

if TYPE_CHECKING:
    from agent_comms.execution.selected.participant import SelectedParticipant


class CursorRetry(ABC):
    """Whether a deferred cursor read has its own retry in flight."""

    @abstractmethod
    def armed(self, start: Callable[[], UnitTask]) -> CursorRetry: ...

    @abstractmethod
    def consumed(self) -> CursorRetry: ...


class NoCursorRetry(CursorRetry):
    def armed(self, start: Callable[[], UnitTask]) -> CursorRetry:
        return PendingCursorRetry(start())

    def consumed(self) -> CursorRetry:
        return self


@dataclass(frozen=True)
class PendingCursorRetry(CursorRetry):
    task: UnitTask

    def armed(self, start: Callable[[], UnitTask]) -> CursorRetry:
        # A live retry already covers this deferral; a finished one, or the retry
        # deferring again from inside itself, starts the next bounded read.
        if self.task.done() or self.task is asyncio.current_task():
            return PendingCursorRetry(start())
        return self

    def consumed(self) -> CursorRetry:
        if self.task is not asyncio.current_task():
            self.task.cancel()
        return NoCursorRetry()


@dataclass(frozen=True, slots=True)
class _CursorRetryRequest(DeferredRetry):
    publisher: CursorPublication
    delivery: CursorDelivery
    session_id: AcpSessionId
    thread_name: str
    advance: bool

    def arm_retry(self) -> None:
        self.delivery.retry = self.delivery.retry.armed(
            lambda: self.publisher.runtime.background(
                self.publisher.publish(
                    self.session_id, self.thread_name, advance=self.advance
                )
            )
        )


@dataclass
class CursorDelivery:
    """One session's transport ordering and last successful publication."""

    revision: int = 0
    published: CursorEnvelope | None = None
    # The last completed observation advanced the durable cursor from the
    # canonical source. Its answer is a function of the owner's drain
    # observation revision: repeating it while that revision is unchanged
    # cannot extend it, and a changed revision reruns the drain, whose own
    # observation replaces this one.
    advanced: bool = False
    # This ACP session publication is the one lifetime owner. The reader owns
    # verified prefix position/hash; repeated observations only decode appends.
    source_reads: NativeEvidenceScope = field(default_factory=NativeEvidenceScope, repr=False)
    observation_lock: asyncio.Lock = field(default_factory=asyncio.Lock, repr=False)
    measurements: PublicationMeasurements = field(default_factory=PublicationMeasurements, repr=False)
    # A contended read owns one retry: nothing else announces a writer that
    # changed no rows. ContendedRead already spent the store's whole wait, so
    # each retry is one bounded read; other deferrals keep their own path.
    retry: CursorRetry = field(default_factory=lambda: NoCursorRetry(), repr=False)

    @asynccontextmanager
    async def reading(self) -> AsyncIterator[NativeEvidenceScope]:
        """Serialize every borrower of this recipient's verified source."""
        async with self.observation_lock:
            with self.source_reads.borrow():
                yield self.source_reads

    async def advance(
        self, participant: SelectedParticipant, input_id: InputId,
    ) -> CursorState:
        """Selected settlement borrows this recipient's serialized reader lifetime."""
        async with self.reading() as source_reads:
            owner = CommittedCursorOwner(
                thread=participant.owner.thread,
                claimed_generation=participant.owner.claimed_generation,
                wire_root_id=participant.root_id,
                generation=participant.identity.generation,
                input_id=input_id,
            )
            return await owner.advance_async(participant.bus, source_reads=source_reads)

    def close(self) -> None:
        self.retry = self.retry.consumed()
        self.source_reads.close()

    def next_revision(self) -> int:
        self.revision += 1
        return self.revision

    def already_published(self, observed: CursorEnvelope) -> bool:
        return self.published is not None and observed.same_observation(self.published)

    def trusted_read(self, observed: CursorEnvelope) -> None:
        if self.published is not None and not self.already_published(observed):
            self.published = None

    @property
    def needs_refresh(self) -> bool:
        return self.published is None or (
            not self.advanced and self.published.observation.needs_refresh
        )


@dataclass(frozen=True)
class ObservedCursor(ABC):
    """What one cursor observation found on the coordinator, under the scope it read first."""

    scope: CursorScope

    @abstractmethod
    def envelope(self, revision: int, *, defer_busy: bool) -> CursorEnvelope: ...

    def unavailable(self, scope: CursorScope, revision: int) -> CursorEnvelope:
        return CursorEnvelope(scope, revision, UnavailableCursorObservation())


@dataclass(frozen=True)
class ForeignSessionCursor(ObservedCursor):
    """The registry scopes this thread's cursor to another session: nothing is read."""

    def envelope(self, revision: int, *, defer_busy: bool) -> CursorEnvelope:
        return self.unavailable(self.scope, revision)


@dataclass(frozen=True)
class RescopedCursor(ObservedCursor):
    """A read that took its scope again after it. A scope that moved meanwhile publishes as
    unavailable under the new scope, whatever the read found."""

    current: CursorScope

    def envelope(self, revision: int, *, defer_busy: bool) -> CursorEnvelope:
        if self.current != self.scope:
            return self.unavailable(self.current, revision)
        return self.unmoved(revision, defer_busy=defer_busy)

    @abstractmethod
    def unmoved(self, revision: int, *, defer_busy: bool) -> CursorEnvelope: ...


@dataclass(frozen=True)
class DeferredCursor(RescopedCursor):
    """The read was deferred. A busy publisher retries it; any other reader learns that the
    cursor is unavailable now."""

    deferred: DeferredRead

    def unmoved(self, revision: int, *, defer_busy: bool) -> CursorEnvelope:
        if defer_busy:
            raise self.deferred
        return self.unavailable(self.current, revision)


@dataclass(frozen=True)
class ReadCursor(RescopedCursor):
    state: CursorState

    def unmoved(self, revision: int, *, defer_busy: bool) -> CursorEnvelope:
        return CursorEnvelope(self.scope, revision, self.state.observation())


class CursorPublication(CursorMetadataRead[CursorAdvancedUpdate]):
    """Connection-owned observer; durable proof and execution stay elsewhere."""

    def __init__(self, comms: Comms, runtime: RuntimeServer):
        self.comms, self.runtime = comms, runtime
        self.deliveries: dict[AcpSessionId, CursorDelivery] = {}

    def delivery(self, session_id: AcpSessionId) -> CursorDelivery:
        return self.deliveries.setdefault(session_id, CursorDelivery())

    @staticmethod
    def scope(
        bus: MessageBus, thread_name: str, session_id: AcpSessionId, store: Coordination,
    ) -> CursorScope:
        """The cursor scope in the registry now, read by the coordinator operation that reads
        the cursor, so the scope and its cursor come from one operation."""
        with store.session.capture(bus) as boundary:
            return boundary.privacy.cursor_scope(boundary.registry, thread_name, session_id)

    def _observed(
        self, thread_name: str, session_id: AcpSessionId, source_reads: NativeEvidenceScope,
        read: Callable[[MessageBus, RootId, str, NativeEvidenceScope, Coordination], CursorState],
        store: Coordination,
    ) -> ObservedCursor:
        bus = MessageBus(self.comms.root, self.comms.registry, ResponseWrites)
        scope = self.scope(bus, thread_name, session_id, store)
        if not scope.matches_session(session_id):
            return ForeignSessionCursor(scope)
        try:
            state = read(bus, scope.require_live().wire_root_id, thread_name, source_reads, store)
        except DeferredRead as deferred:
            return DeferredCursor(scope, self.scope(bus, thread_name, session_id, store), deferred)
        return ReadCursor(scope, self.scope(bus, thread_name, session_id, store), state)

    async def observe(
        self, thread_name: str, session_id: AcpSessionId, *, defer_busy: bool = False,
        advance: bool = False,
    ) -> CursorEnvelope:
        delivery = self.delivery(session_id)
        measured = delivery.measurements.named("cursor_observation")
        with measured.measuring():
            async with delivery.reading() as source_reads:
                with measured.operation("source_reads_held"):
                    return await self._observe(
                        delivery, thread_name, session_id, source_reads=source_reads,
                        defer_busy=defer_busy, advance=advance,
                        measured=measured.named("source_reads_held"),
                    )

    async def _observe(
        self, delivery: CursorDelivery, thread_name: str, session_id: AcpSessionId, *,
        source_reads: NativeEvidenceScope, defer_busy: bool, advance: bool,
        measured: PublicationMeasurements,
    ) -> CursorEnvelope:
        """``measured`` is this observation's own counter: the time it held the session's
        source reads, each part naming itself under it. What the observation spent waiting
        for those reads is its total less this.

        One coordinator operation reads the scope, the cursor and the scope again. Each scope
        used to be its own thread-pool hop around the read: 9 of every 42 ms on 2026-11-14."""
        revision = delivery.next_revision()
        run, read = (
            (Coordination.run_async, CursorOwner._refresh_owned) if advance
            else (Coordination.run_read_async, CursorOwner._read_owned)
        )
        with measured.operation("read"):
            observed = await run(
                CoordinationStore.path_in(self.comms.root),
                partial(self._observed, thread_name, session_id, source_reads, read),
            )
        return observed.envelope(revision, defer_busy=defer_busy)

    async def trusted_metadata(
        self, thread_name: str, session_id: AcpSessionId,
    ) -> tuple[CursorAdvancedUpdate, ...]:
        privacy = await Coordination.run_worker(self.comms.registry.store.privacy)
        return await privacy.cursor_metadata(self, thread_name, session_id)

    async def observed_metadata(
        self, thread_name: str, session_id: AcpSessionId,
    ) -> tuple[CursorAdvancedUpdate, ...]:
        """A private root's trusted cursor read, published as session metadata."""
        observed = await self.observe(thread_name, session_id)
        self.delivery(session_id).trusted_read(observed)
        return (CursorAdvancedUpdate(observed),)

    async def publish(
        self, session_id: AcpSessionId, thread_name: str, *, selected_status: str | None = None,
        advance: bool = False,
    ) -> None:
        delivery = self.delivery(session_id)
        try:
            observed = await self.observe(
                thread_name, session_id, defer_busy=True, advance=advance
            )
        except DeferredRead as deferred:
            # Busy observation is not a new fact. A settled native operation
            # requires another read when the lock clears, without input replay.
            if selected_status is not None:
                delivery.published = None
            deferred.on_deferred(_CursorRetryRequest(self, delivery, session_id, thread_name, advance))
            return
        delivery.retry = delivery.retry.consumed()
        delivery.advanced = advance
        if selected_status is None and delivery.already_published(observed):
            return
        try:
            await self.runtime.publish_update(
                session_id=session_id,
                update=SessionInfoUpdate(
                    session_update="session_info_update",
                    field_meta=encode_updates(CursorAdvancedUpdate(observed, selected_status)),
                ),
            )
        except (OSError, RuntimeError):
            delivery.published = None
            raise
        delivery.published = observed

    async def refresh(self, session_id: AcpSessionId, thread_name: str) -> None:
        if self.delivery(session_id).needs_refresh:
            # Resume only the cursor projection. The immutable native acknowledgement
            # supplies its recorded input grant; no claim or input is resumed.
            await self.publish(session_id, thread_name, advance=True)

    def close(self) -> None:
        """Retire every session-owned verified-prefix reader exactly once."""
        for delivery in self.deliveries.values():
            delivery.close()
        self.deliveries.clear()

    def close_session(self, session_id: AcpSessionId) -> None:
        """Retire one stopped session's verified source without touching its siblings."""
        delivery = self.deliveries.pop(session_id, None)
        if delivery is not None:
            delivery.close()
