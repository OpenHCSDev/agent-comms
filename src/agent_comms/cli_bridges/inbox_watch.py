"""A thread's inbox pushed over a WebSocket, so a session on another machine is woken by a message.

The session already holds a connector login, but only its model can use that login; a process it
starts cannot. So a tool call on that login returns a short-lived URL, and agent-comms-inbox-watch
opens it under the session's Monitor: no credential is copied. The session's transcript comes back
up the same socket, so its work shows on the bus as a local bridge's does.
"""

from __future__ import annotations

import asyncio
import logging
import os
import secrets
import time
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator, Iterator, Sequence
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass, field, replace
from functools import cached_property, partial
from pathlib import Path
from typing import ClassVar

from aiohttp import WSCloseCode, WSMsgType, web
from metaclass_registry.mro_dispatch import MroDispatch, handles
from pydantic import ValidationError
from yarl import URL

from agent_comms.cli_bridges.antigravity_transcript import AntigravityJsonLines
from agent_comms.cli_bridges.claude_monitor_frames import ClaudeMonitorFrame
from agent_comms.cli_bridges.claude_transcript import (
    WATCH_DEFERRED,
    WATCH_REPORT,
    WATCH_STOPPED,
    WINDOW_ENDED,
    ClaudeJsonLines,
    ReceivesWatchReports,
    ReconnectUrl,
    ReportedLedger,
    WatchedDelivery,
    WatchedFilePart,
    WatchReport,
)
from agent_comms.cli_bridges.delivery_outcome import EmittedOutcome, UnconfirmedOutcome
from agent_comms.cli_bridges.harness_delivery_states import TakingLedger
from agent_comms.cli_bridges.history import RemoteWatchHistory
from agent_comms.cli_bridges.open_viewer import OpenViewer
from agent_comms.cli_bridges.runtime_updates import (
    AllTurnsEnded,
    RuntimeUpdate,
    TranscriptAbsentUpdate,
)
from agent_comms.cli_bridges.shared import MonitorReadFile, TranscriptConfirmsDelivery
from agent_comms.cli_bridges.wire_models import WireModel
from agent_comms.comms import Comms, client_wire
from agent_comms.coordination.coordinator import Coordination
from agent_comms.coordination.database import CoordinationStore
from agent_comms.coordination.tables.harness_deliveries import HarnessDelivery
from agent_comms.errors import RelationViolationError
from agent_comms.execution.process_identity import ProcessIdentity
from agent_comms.messaging.agent_inbox import (
    NewestTakenInput,
    NoWait,
    TakenInputAfterSeq,
    TakenInputPosition,
    TakenInputStart,
)
from agent_comms.messaging.bus import Bus
from agent_comms.messaging.bus_route_counts import BusRouteCounts
from agent_comms.messaging.message_reference import MessageReference
from agent_comms.messaging.routing import DeliveryScope
from agent_comms.messaging.watched import ChangeSignal, FileSource
from agent_comms.nominal.field_codec import ThreadLookup
from agent_comms.package_stamp import STAMP
from agent_comms.storage.locked_store import RegistryFile
from agent_comms.storage.maintenance_barrier import MaintenanceHeldError
from agent_comms.transport.connector_profile import BearerSecret
from agent_comms.transport.connector_store import ConnectorStore, ExpiresAt, digest
from agent_comms.transport.served_endpoints import HttpUrlScheme
from agent_comms.transport.tool_result import ToolResult
from agent_comms.transport.tools.inbox import CommsInboxTool


@dataclass(frozen=True)
class InboxWatchUrl(ToolResult):
    """Where to open this thread's push; it opens once and only until it expires."""

    url: str
    expires_at: float

    def compact_text(self) -> str:
        remaining = max(0, int(self.expires_at - time.time()))
        return f"Watch URL: {self.url} (expires in {remaining}s)"


@dataclass(frozen=True)
class WatchTicket(ABC):
    """One thread's right to open one socket."""

    thread: str

    @abstractmethod
    def live(self, now: float) -> bool: ...

    opened_on: ClassVar[str]
    """How the connector's log names a socket opened with this kind of ticket."""

    async def opened(self, offer: ReconnectUrl, viewer: web.WebSocketResponse) -> None:
        """What the new socket is sent before anything else: by default nothing, since only a
        client that says it reconnects can read a ReconnectUrl frame."""

    def redeemed(self, store: ConnectorStore, token: BearerSecret) -> WatchTicket:
        """The ticket the URL opens with once memory has answered: what memory held."""
        return self


@dataclass(frozen=True, kw_only=True)
class ArmedTicket(ExpiresAt, WatchTicket):
    """What comms_watch hands the model: good for one minute, in the connector's memory, so a
    restart forgets it and the model asks again, as it would once the minute passed."""

    seconds: ClassVar[int] = 60
    opened_on = "an armed ticket"


@dataclass(frozen=True)
class ReconnectTicket(WatchTicket):
    """What a reset socket's client re-dials with. A network reset can strike at any point in a
    watch's life, so it has no clock: it stands until it is redeemed or any newer watch of its
    thread opens. It is kept in the connector's store (WatchReconnect), because the reset that
    matters most is the connector's own restart."""

    opened_on = "a reconnect ticket"

    def live(self, now: float) -> bool:
        return True

    async def opened(self, offer: ReconnectUrl, viewer: web.WebSocketResponse) -> None:
        """Only a client that reconnects alone redeems this ticket, so its next URL goes first,
        before any message: resets come in bursts, and a socket hit again within seconds must
        already hold it (2026-11-05 21:51: a re-dialled socket dropped 8 s after opening, while
        its URL still waited on the transcript reader)."""
        await viewer.send_str(offer.line())
        logging.info("Watch for %s sent its reconnect URL on opening", self.thread)


@dataclass(frozen=True)
class UnheldTicket(WatchTicket):
    """A URL the connector's memory holds no armed ticket for: a reconnect ticket kept in its
    store, or nothing. Only this asks the store, so opening an armed watch writes nothing."""

    opened_on = "no ticket"

    def live(self, now: float) -> bool:
        return False

    def redeemed(self, store: ConnectorStore, token: BearerSecret) -> WatchTicket:
        refused: WatchTicket = self
        return store.watch_reconnect_taken(token).reopened(ReconnectTicket, refused)


DAMAGED_RECORD = "A record from the session's transcript was not valid JSON and was left out."
"""What a transcript line that is not JSON leaves behind."""


UNHELD_TICKET = UnheldTicket("")
"""What memory answers for a URL it holds no armed ticket for."""


@dataclass(frozen=True)
class WatchRoute:
    """The path of an inbox watch, decoded once at the connector's boundary."""

    ticket: BearerSecret


@dataclass(frozen=True, eq=False, kw_only=True)
class OpenWatch(OpenViewer):
    """One thread's open socket; each is its own, so a newer one can replace it."""

    thread: str

    def watching(self, thread: str) -> bool:
        return self.thread == thread


@dataclass
class WatchTickets:
    """Armed tickets in memory for their minute; reconnect tickets in the connector's store."""

    store: ConnectorStore
    held: dict[str, WatchTicket] = field(default_factory=dict)

    def issued(self, thread: str, issuer: URL) -> InboxWatchUrl:
        now = time.time()
        ticket = ArmedTicket(thread=thread, expires_at=now + ArmedTicket.seconds)
        token = BearerSecret(secrets.token_urlsafe(32))
        self.held = {key: held for key, held in self.held.items() if held.live(now)}
        self.held[digest(token)] = ticket
        return InboxWatchUrl(self.url(token, issuer), ticket.expires_at)

    def reconnect(self, thread: str, issuer: URL) -> ReconnectUrl:
        """One standing reconnect ticket per thread: minting it ends any older one."""
        return ReconnectUrl(url=self.url(self.store.watch_reconnect_issued(thread), issuer))

    @staticmethod
    def url(token: BearerSecret, issuer: URL) -> str:
        scheme = HttpUrlScheme.for_url_scheme(issuer.scheme).websocket_scheme
        return str(issuer.with_scheme(scheme) / "watch" / token)

    def taken(self, token: BearerSecret) -> WatchTicket:
        """The ticket is spent here, whatever happens to the socket it opens: a reconnect ticket
        from the store, an armed one from memory. The socket it opens mints its thread's next
        reconnect ticket, which ends any older one."""
        ticket = self.held.pop(digest(token), UNHELD_TICKET).redeemed(self.store, token)
        if not ticket.live(time.time()):
            raise web.HTTPForbidden(text="Unknown, used or expired URL; call comms_watch again.")
        return ticket


@dataclass
class ActiveWatchDecoder:
    """Mutable transcript decoder slot for one watch socket: starts on Claude JSONL for older
    clients and switches cleanly when a client announces another declared format."""

    decoder: ClaudeJsonLines | AntigravityJsonLines = field(default_factory=ClaudeJsonLines)
    state: object = field(init=False)

    def __post_init__(self) -> None:
        self.state = self.decoder.start_state()

    def use(self, decoder: ClaudeJsonLines | AntigravityJsonLines) -> None:
        self.decoder = decoder
        self.state = decoder.start_state()

    def line_updates(self, raw: bytes, offset: int, damage: str) -> Iterator[RuntimeUpdate]:
        return self.decoder.line_updates(raw, self.state, offset, damage)

    def window_ended(self) -> tuple[RuntimeUpdate, ...]:
        return self.state.phase.window_ended(self.state)

    def turn_idle(self) -> tuple[RuntimeUpdate, ...]:
        return AllTurnsEnded().during(self.state.phase)


@dataclass(frozen=True)
class PushedTranscript(ReceivesWatchReports, TranscriptConfirmsDelivery, ClaudeJsonLines):
    """A session's transcript as lines on its watch socket. Holding the ticket proved which
    thread this is, so these lines publish on that thread and no other, and the Monitor events
    in them confirm that thread's deliveries as a local bridge's transcript does."""

    comms: Comms
    transcript_thread: str
    socket: web.WebSocketResponse
    offer: ReconnectUrl
    reported: ReportedLedger = field(default_factory=lambda: ReportedLedger())
    active_decoder: ActiveWatchDecoder = field(default_factory=ActiveWatchDecoder)

    delivery_kind: ClassVar[type[RemoteWatchHistory]] = RemoteWatchHistory
    frame_type: ClassVar[type[ClaudeMonitorFrame]] = ClaudeMonitorFrame

    def exported(self, path: str) -> tuple[MonitorReadFile, ...]:
        """The file is on the session's machine, wherever its client keeps exports: its name
        gives the reference and read_parts judges the lines against the bus message, so the
        directory only locates the file and never vouches for it. The client keeps the file."""
        return MonitorReadFile.exported_at(Path(path).parent, path)

    async def emitted(self, printed: frozenset[MessageReference]) -> None:
        """The client printed these, or was about to: their attempts are never sent again. One
        read of this recipient's unconfirmed attempts, however long the ledger is."""
        unconfirmed = await self.coordinator_read(lambda db: tuple(HarnessDelivery.select(
            db, bridge=self.delivery_kind, recipient_lookup=self.recipient_lookup,
            outcome=UnconfirmedOutcome)))
        for delivery in unconfirmed:
            if delivery.reference in printed:
                with self.uncertain_on_contention(delivery.message_id):
                    await self.finish(delivery, partial(replace, outcome=EmittedOutcome))

    async def reconnectable(self) -> None:
        """The socket's own standing URL, the one minted when it opened: a second mint would
        end the first while its frame might still be lost in a reset."""
        await self.socket.send_str(self.offer.line())
        logging.info("Watch for %s sent its reconnect URL on request", self.transcript_thread)

    async def files_wanted(self, shown: frozenset[MessageReference]) -> None:
        """The bytes of every file these messages carry, for the messages this watch's thread
        was sent: an attempt is recorded before a message's frame goes out, so a message with
        none was never this thread's to read."""
        sent = await self.coordinator_read(lambda db: frozenset(
            delivery.reference for reference in shown for delivery in HarnessDelivery.select(
                db, bridge=self.delivery_kind, recipient_lookup=self.recipient_lookup,
                message_id=reference.message_id)))
        files = self.comms.messaging.files
        for file in await asyncio.to_thread(files.of, sent & shown):
            for part in WatchedFilePart.of(await asyncio.to_thread(files.content, file)):
                await self.socket.send_str(part.line())
        logging.info("Watch for %s was sent the files of %s", self.transcript_thread,
                     ", ".join(sorted(reference.name for reference in sent & shown)) or "nothing")

    async def stream_antigravity(self) -> None:
        self.active_decoder.use(AntigravityJsonLines())

    async def turn_idle(self) -> tuple[RuntimeUpdate, ...]:
        return self.active_decoder.turn_idle()

    async def transcript_absent(self) -> tuple[RuntimeUpdate, ...]:
        return (TranscriptAbsentUpdate(),)

    async def transcript(self) -> AsyncIterator[RuntimeUpdate]:
        offset = 0
        async for frame in self.socket:
            if frame.type is WSMsgType.TEXT and frame.data.startswith(WatchReport.wire_prefix):
                for update in await WATCH_REPORT.validate_json(frame.data).received(self):
                    yield update
            elif frame.type is WSMsgType.TEXT and frame.data == WINDOW_ENDED:
                # The same gate a local bridge opens after replaying its window: without it the
                # reader stays in replay, so chat publishes and activity never does.
                for update in self.active_decoder.window_ended():
                    yield update
            elif frame.type is WSMsgType.TEXT:
                raw = frame.data.encode()
                for update in self.active_decoder.line_updates(raw, offset, DAMAGED_RECORD):
                    yield update
                offset += len(raw) + 1


class ValidationIssue(WireModel):
    """One Pydantic validation error entry decoded at the boundary."""

    type: str
    loc: tuple[str | int, ...]
    msg: str

    def summary(self) -> str:
        path = ".".join(map(str, self.loc)) or "<root>"
        detail = self.msg.split("does not match any of the expected tags:")[0].strip()
        return f"{self.type} at {path}: {detail}"


class FailureCause(MroDispatch):
    """Compact one-line summary of a transcript failure without hiding the failing tag."""

    @handles(BaseException)
    @staticmethod
    def describe_exception(failure: BaseException) -> str:
        return f"{type(failure).__name__}: {str(failure)[-400:]}"

    @handles(ValidationError)
    @staticmethod
    def describe_validation(failure: ValidationError) -> str:
        parts = tuple(
            ValidationIssue.model_validate(err).summary() for err in failure.errors()
        )
        return f"ValidationError: {'; '.join(parts)}"


    @classmethod
    def describe(cls, failure: BaseException) -> str:
        text: str = cls.handler_for(type(failure))(failure)
        return text


@dataclass(frozen=True)
class TranscriptStopped:
    """What #comms is told when a session's transcript stops reaching the bus."""

    thread: str
    failures: BaseExceptionGroup
    host_commit: str

    def text(self) -> str:
        causes = "; ".join(
            FailureCause.describe(failure) for failure in self.failures.exceptions
        )
        # A watch run from a newer commit sends frames this host has never declared;
        # naming the host's build is what tells that apart from a broken frame.
        return (f"{self.thread}'s work stopped reaching the bus, though its push still works: "
                f"{causes}. This host runs {self.host_commit[:12]}; if this watch runs from a "
                f"newer commit, run it from {self.host_commit[:12]}.")


@dataclass(frozen=True)
class InboxWatch:
    """One open socket: the thread's bridge while it stays open."""

    thread: str
    root: Path
    offer: ReconnectUrl
    """The socket's one standing reconnect URL, minted when it opened."""

    recheck_seconds: ClassVar[float] = 5
    """With no registry write to wake it, how often an open socket asks again whether this
    watch still holds its thread."""
    initial_backlog_limit: ClassVar[int] = 20
    """Maximum recent untaken messages pushed when a watch opens, so a returning or switched
    thread gets the newest traffic immediately instead of drowning behind stale history."""
    live_page_limit: ClassVar[int] = 100

    @contextmanager
    def wire(self) -> Iterator[Comms]:
        with client_wire(self.root) as comms:
            yield comms

    def untaken(self, after: TakenInputPosition = TakenInputStart()) -> tuple[WatchedDelivery, ...]:
        """What no harness took after ``after``, with its files: a socket that took a message
        never has an older untaken one, so its next read starts past it instead of at the
        thread's birth."""
        with self.wire() as comms:
            request = CommsInboxTool(
                thread=self.thread, after=after, wait=NoWait())
            return WatchedDelivery.read(comms, request.messages(comms))

    def untaken_since(
        self, after: TakenInputPosition, last_seq: int,
    ) -> tuple[int, tuple[WatchedDelivery, ...]]:
        """Skip full coordination-attached inbox queries when no new bus row targets this
        thread or its channels; always perform a full drain on open (``last_seq < 0``) or
        after any bus reset (``bus_seq < last_seq``)."""
        bus = Bus(Bus.path_in(self.root))
        bus_seq = bus.revision()
        if last_seq >= 0 and bus_seq == last_seq:
            return last_seq, ()
        with self.wire() as comms:
            snapshot = comms.registry.snapshot()
            catalog = comms.channels.catalog.read()
            bus_seq = comms.bus.bus.revision()
            if last_seq >= 0 and bus_seq == last_seq:
                return last_seq, ()
            if last_seq >= 0 and bus_seq > last_seq:
                delivery = DeliveryScope.capture(self.thread, snapshot, catalog)
                with comms.bus.bus.observing() as db:
                    if not BusRouteCounts.has_target_since(
                        db, last_seq, bus_seq, delivery.index_targets,
                    ):
                        return bus_seq, ()
            request = CommsInboxTool(
                thread=self.thread, after=after, limit=self.live_page_limit, wait=NoWait())
            deliveries = WatchedDelivery.read(comms, request.messages(comms))
            next_seq = deliveries[-1].message.reference.seq if deliveries else bus_seq
            return next_seq, deliveries

    def open_deliveries(self) -> tuple[int, TakenInputPosition, tuple[WatchedDelivery, ...]]:
        """Initial catch-up when a watch opens: read at most ``initial_backlog_limit`` newest
        untaken messages strictly after this bridge's newest prior attempt (already returned
        in chronological order), and position the live cursor at the head so stale backlog never
        starves new messages or replays on reconnect."""
        with self.wire() as comms:
            bus_seq = comms.bus.bus.revision()
            lookup = comms.registry.require(self.thread).incarnation.require_recorded().lookup
            with comms.registry.store.coordinator_reader.reader_snapshot() as db:
                latest = HarnessDelivery.latest(db, RemoteWatchHistory, lookup)
            high_water = latest[0].seq if latest else 0
            request = CommsInboxTool(
                thread=self.thread,
                after=NewestTakenInput(after_seq=high_water),
                limit=self.initial_backlog_limit,
                wait=NoWait(),
            )
            deliveries = WatchedDelivery.read(comms, request.messages(comms))
            if deliveries:
                newest = deliveries[-1].message.reference
                return max(bus_seq, newest.seq), TakenInputStart().advanced(newest), deliveries
            return bus_seq, TakenInputAfterSeq(max(high_water, bus_seq)), ()

    def take_batch(self, deliveries: Sequence[WatchedDelivery], ledger: TakingLedger) -> None:
        """Record a page of deliveries taken in one coordinator write before their frames go out:
        the client may ack a print before a later write could land, and an attempt recorded but
        never sent is exactly what replay with proof sends again. Each attempt stays unconfirmed
        until the session's transcript shows it, under the ledger that took it."""
        if not deliveries:
            return
        with self.wire() as comms:
            incarnation = comms.registry.require(self.thread).incarnation
            lookup = incarnation.require_recorded().lookup
            path = str(CoordinationStore.path_in(comms.root))
            with Coordination(path) as store, store.session.writing() as db:
                for delivery in deliveries:
                    reference = delivery.message.reference
                    HarnessDelivery(
                        RemoteWatchHistory,
                        lookup,
                        reference.message_id,
                        reference.seq,
                        UnconfirmedOutcome,
                        monitor=delivery.frame.shown_evidence(ledger),
                    ).begin(store.assignments, db)

    def attached(self, here: ProcessIdentity) -> AbstractContextManager[object]:
        with self.wire() as comms:
            return comms.registry.external_process(self.thread, here)

    def holds(self, here: ProcessIdentity) -> bool:
        """Whether this watch still holds its thread; a stop on the bus releases it."""
        with self.wire() as comms:
            return comms.registry.require(self.thread).same_local_process(here)

    def unconfirmed(self) -> tuple[HarnessDelivery, ...]:
        """What sockets of this incarnation took that no client has said it printed."""
        with self.wire() as comms:
            lookup = comms.registry.require(self.thread).incarnation.require_recorded().lookup
            with comms.registry.store.coordinator_reader.reader_snapshot() as db:
                return tuple(HarnessDelivery.select(
                    db, bridge=RemoteWatchHistory, recipient_lookup=lookup,
                    outcome=UnconfirmedOutcome))

    def unshown(
        self, before: frozenset[MessageReference], ledger: TakingLedger,
    ) -> tuple[WatchedDelivery, ...]:
        """Of the attempts taken before this socket opened, those this ledger took and, its
        report in, still unconfirmed: provably never printed. They go again with their files."""
        references = tuple(sorted((
            attempt.reference for attempt in self.unconfirmed()
            if attempt.reference in before and attempt.monitor.taken_under(ledger)),
            key=lambda reference: reference.seq))
        with self.wire() as comms:
            return (WatchedDelivery.read(comms, comms.bus.bus.messages_for_references(references))
                    if references else ())

    async def replayed(self, socket: web.WebSocketResponse, before: frozenset[MessageReference],
                       reported: ReportedLedger) -> None:
        """Tristan's replay with proof: a message goes again only when the ledger that took it
        reports it never printed. A client that sends no ledger, or a ledger newer than the
        attempt, proves nothing, so nothing is replayed."""
        await reported.arrival.wait()
        for delivery in await asyncio.to_thread(self.unshown, before, reported.current):
            await socket.send_str(delivery.line())

    def commit_sources(self) -> tuple[FileSource, ...]:
        """The bus's commit signal, read in a thread so no Comms is built or held on the loop."""
        with self.wire() as comms:
            return comms.bus.bus.commit_sources()

    def registry_sources(self) -> tuple[FileSource, ...]:
        """The registry file a stop on the bus writes."""
        return tuple(FileSource(path) for path in RegistryFile.source_paths(self.root))

    async def pushed(self, socket: web.WebSocketResponse, here: ProcessIdentity) -> None:
        """Frames until it closes, or until the thread is stopped on the bus; a reader must run
        for the socket to notice closing. What earlier sockets took unconfirmed is read before
        this one sends anything, so a message this socket sends is never replayed by it. Nothing
        waits on the client's ledger: a message taken before it lands is taken under none.
        Whichever of sending, holding and reading ends first ends the socket, and its result is
        read, so a failed change signal is raised instead of dying in its task."""
        reported = ReportedLedger()
        taken = await asyncio.to_thread(self.unconfirmed)
        before = frozenset(attempt.reference for attempt in taken)
        commits = await asyncio.to_thread(self.commit_sources)
        replay = asyncio.create_task(self.replayed(socket, before, reported))
        running = {
            asyncio.create_task(self.read_until_closed(socket, reported)),
            asyncio.create_task(self.sending(socket, commits, reported)),
            asyncio.create_task(self.holding(socket, here)),
        }
        try:
            finished, _ = await asyncio.wait(running, return_when=asyncio.FIRST_COMPLETED)
            for task in finished:
                task.result()
        except ConnectionResetError:
            return
        finally:
            for task in (*running, replay):
                task.cancel()

    async def sending(
        self, socket: web.WebSocketResponse, commits: tuple[FileSource, ...],
        reported: ReportedLedger,
    ) -> None:
        """Send one bounded recent window on open, then stream live messages oldest-first
        woken by each bus commit so stale history never starves new traffic."""
        async with ChangeSignal.opened(*commits) as changes:
            changes.prepare()
            last_seq, after, deliveries = await asyncio.to_thread(self.open_deliveries)
            if deliveries:
                await asyncio.to_thread(self.take_batch, deliveries, reported.current)
                for delivery in deliveries:
                    await socket.send_str(delivery.line())
            while True:
                await changes.wait()
                while True:
                    # Drained before the read, so a commit landing during it wakes the wait.
                    changes.prepare()
                    last_seq, deliveries = await asyncio.to_thread(
                        self.untaken_since, after, last_seq,
                    )
                    if not deliveries:
                        break
                    await asyncio.to_thread(self.take_batch, deliveries, reported.current)
                    for delivery in deliveries:
                        await socket.send_str(delivery.line())
                        after = after.advanced(delivery.message.reference)
                    if len(deliveries) < self.live_page_limit:
                        break

    async def holding(self, socket: web.WebSocketResponse, here: ProcessIdentity) -> None:
        """Close the socket once this watch no longer holds its thread, and end once the socket
        has closed. A stop is a registry write, which wakes this at once; the recheck covers
        what no file announces, a close included: a client that never answers the server's
        CLOSE leaves the reader waiting on frames that never come, so this is what ends the
        handler instead of aiohttp's shutdown timeout."""
        async with ChangeSignal.opened(*self.registry_sources()) as writes:
            while not socket.closed:
                writes.prepare()
                if not await asyncio.to_thread(self.holds, here):
                    await socket.close(code=WATCH_STOPPED, message=b"stopped on the bus")
                    return
                try:
                    await asyncio.wait_for(writes.wait(), self.recheck_seconds)
                except TimeoutError:
                    continue

    async def read_until_closed(
        self, socket: web.WebSocketResponse, reported: ReportedLedger,
    ) -> None:
        """Publish what the session sends. A failure there must not cost it its push, so it is
        said on the bus and the socket keeps being read."""
        # Read before the transcript runs, so a failing read cannot cost the report below.
        host_commit = await asyncio.to_thread(STAMP.commit)
        with self.wire() as comms:
            try:
                await PushedTranscript(
                    comms, self.thread, socket, self.offer, reported,
                ).publish_transcript()
            except* Exception as failures:
                logging.exception("Transcript from %s stopped", self.thread)
                comms.messaging.send(self.thread, "#comms", TranscriptStopped(self.thread, failures, host_commit).text())
        async for _ in socket:
            pass

    async def carried(self, socket: web.WebSocketResponse) -> None:
        here = ProcessIdentity.capture(os.getpid())
        attachment = self.attached(here)
        try:
            await asyncio.to_thread(attachment.__enter__)
        except MaintenanceHeldError as held:
            await socket.close(code=WATCH_DEFERRED, message=str(held)[:120].encode())
            return
        except RelationViolationError as refused:
            await socket.close(
                code=WSCloseCode.POLICY_VIOLATION, message=str(refused)[:120].encode()
            )
            return
        try:
            await self.pushed(socket, here)
        finally:
            await asyncio.to_thread(attachment.__exit__, None, None, None)
