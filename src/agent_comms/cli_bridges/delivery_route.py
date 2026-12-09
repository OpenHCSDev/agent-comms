"""Incoming bridge frame decoding and durable delivery routing."""

from __future__ import annotations

import asyncio
import sqlite3
from abc import ABC, abstractmethod
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, replace
from functools import cached_property, partial
from typing import ClassVar, Self

from agent_comms.cli_bridges.delivery_outcome import FilteredOutcome, Outcome, UnconfirmedOutcome
from agent_comms.cli_bridges.harness_delivery_states import MismatchedMonitor
from agent_comms.comms import Comms
from agent_comms.coordination.assignment_store import AssignmentStore
from agent_comms.coordination.coordinator import Coordination
from agent_comms.coordination.database import CoordinationStore
from agent_comms.coordination.errors import (
    CoordinationBeginUnavailable,
    CoordinationReadUnavailable,
    DeferredRead,
)
from agent_comms.coordination.tables.harness_deliveries import HarnessDelivery
from agent_comms.execution.delivers_input import DeliversInput
from agent_comms.execution.harness_session import HarnessSession
from agent_comms.messaging.message_files import MessageFile
from agent_comms.messaging.message_reference import BridgeStart, InboxStart, MessageReference
from agent_comms.messaging.messages import Message
from agent_comms.nominal.field_codec import MessageId, ThreadLookup
from agent_comms.transcript.transcript_publication import WaitsOnBusyStore


@dataclass(frozen=True)
class IncomingFrame(ABC):
    message: Message
    files: tuple[MessageFile, ...]
    """The message's files, each named after its body with the read that returns its bytes."""

    HEADER = 'Comms in'
    HEADER_PREFIX = HEADER + ' · '
    """How a shown message's first line starts; no body line shown inline may start so."""
    reply_route: ClassVar[str] = ''
    """How a session of this harness answers a person while it is still working, as one line
    naming `{target}`; a frame with none shows no such line. A session's turn can run for
    hours, and what reaches a person during it differs by harness (Claude Code replaces text
    written before a tool call with its own summary, which is never sent), so the message
    itself says how to answer it: no session has to be told, or to remember."""

    @classmethod
    def routed(cls, reply_route: str) -> type[Self]:
        """This frame for a bridge whose session answers through `reply_route`."""
        return type(cls.__name__, (cls,), {'reply_route': reply_route})

    @property
    def route(self) -> str:
        """The reply line, under a message whose sender hears each reply (a person)."""
        if not self.reply_route:
            return ''
        return self.message.task.format_reply_route(self)

    OWED_PREFIX: ClassVar[str] = 'Comms owed · '
    """How a reminder starts: no header (`HEADER_PREFIX`), so a transcript reads it as text
    of no message and it confirms nothing."""

    def owed(self, seconds: float) -> str:
        """The reminder a session is shown when the person who wrote this has had nothing
        back from it for `seconds`: one line, with the way to answer."""
        return (f'{self.OWED_PREFIX}{self.message.sender} has had no answer to '
                f'{self.message.reference.name} for {round(seconds / 60)} min.'
                + self.route.replace('\n', ' '))
    @property
    def header(self) -> str:
        """Where it was posted (a channel, or the thread a direct message went to), who sent
        it as the reader sees them, then the reference a reply cites and decode_header reads
        back. Tristan, 2026-11-06: "theres chcannel messags and dm messages"."""
        return (f'{self.HEADER_PREFIX}{self.message.target} · {self.message.sender_label} · '
                f'reply to {self.message.exact_reply_target} · {self.message.reference.name}\n')

    @property
    def tail(self) -> str:
        """What a shown message carries under its body: the files it names, then how to
        answer it. One statement, for a message shown inline and for one read from a file."""
        files = "".join(
            f"\n{file.mention_in(self.message.exact_reply_target)}" for file in self.files
        )
        return (f"\n{files}" if files else "") + self.route

    @property
    def text(self) -> str:
        return self.header + self.message.body + self.tail


class HarnessDeliveryRecords(WaitsOnBusyStore, ABC):
    """The attempts one harness route records for its recipient, and every step that settles them.

    A bridge beside the session and a watch socket for a session on another machine both record
    through this parent: neither can store an outcome the other would have had to prove."""

    comms: Comms
    frame_type: ClassVar[type[IncomingFrame]] = IncomingFrame

    @cached_property
    def recipient_lookup(self) -> ThreadLookup:
        """The one thread this route delivers to; transcript routes read it from the registry."""
        return self.comms.registry.require(self.transcript_thread).incarnation.require_recorded().lookup

    def incoming_frame(self, message: Message, files: tuple[MessageFile, ...]) -> IncomingFrame:
        """How this route shows ``message``, rebuilt identically whenever its showing is judged."""
        return self.frame_type(message, files)

    async def files_of(self, message: Message) -> tuple[MessageFile, ...]:
        """The files this route names under a message, each with the read that returns it."""
        return await asyncio.to_thread(self.comms.messaging.files.of, (message.reference,))

    @property
    @abstractmethod
    def delivery_kind(self) -> type[HarnessSession]:
        """The harness route an attempt is keyed by."""

    def attempt(self, message: Message, outcome: type[Outcome]) -> HarnessDelivery:
        reference = message.reference
        return HarnessDelivery(self.delivery_kind, self.recipient_lookup, reference.message_id,
                               reference.seq, outcome)

    async def coordinator_write[Result](
        self, operation: Callable[[AssignmentStore, sqlite3.Connection], Result],
    ) -> Result:
        """Attempts and their claim steps share the coordinator's one write, under the bus hold.

        A busy store while the coordinator and its transaction are still being acquired is
        CoordinationBeginUnavailable: the operation and its commit never ran. Once acquired,
        the operation, its commit and close keep their own errors; none is relabelled."""
        def write() -> Result:
            with ExitStack() as held:
                try:
                    store = held.enter_context(
                        Coordination(str(CoordinationStore.path_in(self.comms.root))))
                    db = held.enter_context(store.session.writing())
                except CoordinationBeginUnavailable:
                    raise
                except CoordinationReadUnavailable as error:
                    raise CoordinationBeginUnavailable(
                        CoordinationBeginUnavailable.busy_message) from error
                return operation(store.assignments, db)
        return await self.comms.bus.when_open(write)

    async def coordinator_read[Result](self, operation: Callable[[sqlite3.Connection], Result]) -> Result:
        def read() -> Result:
            with self.comms.registry.store.coordinator_reader.reader_snapshot() as db:
                return operation(db)
        return await self.comms.bus.when_open(read)

    async def attempts(self, message_id: MessageId) -> tuple[HarnessDelivery, ...]:
        """This route's attempts at the message, for its own thread."""
        return await self.coordinator_read(lambda db: tuple(HarnessDelivery.select(
            db, bridge=self.delivery_kind, recipient_lookup=self.recipient_lookup,
            message_id=message_id)))

    async def messages(self, references: tuple[MessageReference, ...]) -> tuple[Message, ...]:
        """The messages the bus still holds at these references; a gone one is simply absent."""
        return await self.comms.bus.when_open(
            partial(self.comms.bus.bus.messages_for_references, references))

    async def message(self, reference: MessageReference) -> Message | None:
        messages = await self.messages((reference,))
        return messages[0] if messages else None

    @contextmanager
    def uncertain_on_contention(self, message_id: MessageId) -> Iterator[None]:
        """An exhausted store wait inside a confirmation leaves its attempt as stored: uncertain,
        never replayed, and the transport keeps serving. Every other error propagates."""
        try:
            yield
        except DeferredRead as error:
            self.log(f'Message {message_id} remains uncertain; not replayed: {error}')

    async def record_mismatch(self, delivery: HarnessDelivery, reason: str) -> None:
        """Settle an attempt its harness's own record cannot confirm, once, with why."""
        await self.coordinator_write(
            partial(delivery.apply, partial(replace, monitor=MismatchedMonitor(reason))))
        self.log(f'{reason}; not confirmable, never judged again: {delivery.message_id}')

    async def finish(self, delivery: HarnessDelivery,
                     change: Callable[[HarnessDelivery], HarnessDelivery]) -> None:
        """One write inside its caller's contention boundary, which owns what a busy store ends."""
        stored = await self.coordinator_write(partial(delivery.apply, change))
        self.log(f'{stored.outcome.declared_name}: {delivery.message_id}')


class DeliveryRoute(HarnessDeliveryRecords, DeliversInput[Message]):
    """One thread's bus messages, each begun as an attempt, put in front of its model and
    settled: a session's bridge and each subagent working in its turns are routes alike."""

    async def resumed_from(self, start: InboxStart, recipient: ThreadLookup) -> InboxStart:
        """Where delivery to ``recipient`` resumes: after its newest attempt, or at ``start``."""
        latest = await self.coordinator_read(
            lambda db: HarnessDelivery.latest(db, self.delivery_kind, recipient))
        return max((start, *(BridgeStart(reference) for reference in latest)),
                   key=lambda point: point.cursor())

    async def prepare_delivery(self) -> None:
        """A transport may prepare its harness after the operation bound its reader."""

    async def report_failure(self, text: str) -> None:
        self.log(text)

    async def _begin_attempt(self, message: Message, outcome: type[Outcome]) -> bool:
        async def begin() -> bool:
            # A detached reader creates no attempt for a message it has not reached.
            await self.prepare_delivery()
            return await self.coordinator_write(self.attempt(message, outcome).begin)

        return await self.once_available(f'Message {message.message_id}', begin)

    async def accept_conversation(self, message: Message) -> None:
        if not await self._begin_attempt(message, UnconfirmedOutcome):
            return
        with self.uncertain_on_contention(message.message_id):
            result = await message.task.delivered_by(self, message)
            await self.finish(self.attempt(message, result), partial(replace, outcome=result))

    async def accept_filtered(self, message: Message) -> None:
        if not await self._begin_attempt(message, FilteredOutcome):
            return
        with self.uncertain_on_contention(message.message_id):
            await self.finish(self.attempt(message, FilteredOutcome), partial(replace, outcome=FilteredOutcome))

    async def accept(self, message: Message) -> None:
        """Before its durable begin the message is held, never skipped: a store busy while the
        begin is still being acquired waits and reacquires for the same message. After the
        begin, the attempt is exactly as stored; contention leaves it uncertain, never re-sent."""
        await message.type.accept_in_route(self, message)
