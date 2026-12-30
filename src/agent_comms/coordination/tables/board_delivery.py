"""Which board rows have reached one reader: delivery evidence, not a copy of Core's board."""

from __future__ import annotations

import sqlite3
import time
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from typing import Annotated

from agent_comms.coordination.database import CoordinationStore
from agent_comms.coordination.errors import CoordinationBeginUnavailable
from agent_comms.coordination.schema import CoordinatorRow
from agent_comms.storage.typed_table import WithoutRowid
from agent_comms.coordination.session import CoordinationSession
from agent_comms.nominal.compact_text import ReportLines
from python_introspect.nominal.field_codec import MalformedRecord
from agent_comms.registry.thread_identity import RecordedThreadIncarnation, ThreadIncarnation
from agent_comms.storage.locked_store import RegistryFile
from agent_comms.storage.maintenance_barrier import MaintenanceBarrier
from agent_comms.storage.typed_table import Column
from agent_comms.task_attachments.team_pings import TeamUpdate
from agent_comms.transport.bus_context import BusContext
from agent_comms_hooks.board import BoardEntry, SessionBoard


class ObservedBoard(ReportLines):
    """The board a verb's reply will carry, read before the verb acts, so nothing the read
    raises reports a verb that landed as one that failed."""


class NoObservedBoard(ObservedBoard):
    def lines(self) -> tuple[str, ...]:
        return ()


@dataclass(frozen=True)
class UnreadableBoard(ObservedBoard):
    """A stored row this runtime cannot decode. A verb does not depend on the board, so it
    still acts, and its reply says what the board could not."""

    refusal: MalformedRecord

    def lines(self) -> tuple[str, ...]:
        return (f"BOARD UNREADABLE, your open rows are not shown: {self.refusal}",)


@dataclass(frozen=True)
class ReaderObservedBoard(ObservedBoard):
    """One reader's retained packets; which rows are still open is asked when they print, so a
    row the verb itself cleared is not printed on its own reply."""

    comms: BusContext
    reader: ThreadIncarnation
    packets: tuple[TeamUpdate, ...]

    @classmethod
    def read(cls, comms: BusContext, reader: ThreadIncarnation) -> ObservedBoard:
        try:
            return cls(comms, reader, TeamUpdate.latest(comms, reader))
        except MalformedRecord as refusal:
            return UnreadableBoard(refusal)

    def lines(self) -> tuple[str, ...]:
        entries = tuple(entry for packet in self.packets
                        for entry in packet.reader_board(self.comms, self.reader.name))
        return ReaderBoardDelivery.deliver(
            self.comms.root, self.reader, entries, time.time()).lines


@dataclass(frozen=True)
class ReaderBoardRead:
    """Delivery rows captured for one reader inside one coordinator transaction."""

    rows: tuple[ReaderBoardDelivery, ...]

    @cached_property
    def by_start(self) -> dict[tuple[str, float], ReaderBoardDelivery]:
        return {(row.content, row.since): row for row in self.rows}

    def due(self, entries: tuple[BoardEntry, ...], now: float) -> tuple[BoardEntry, ...]:
        return tuple(entry for entry in entries
                     if (entry.content, entry.since) not in self.by_start
                     or self.by_start[entry.content, entry.since].alarm_due(entry, now))

    def forgotten(self, entries: tuple[BoardEntry, ...]) -> tuple[ReaderBoardDelivery, ...]:
        current = {entry.content for entry in entries}
        return tuple(row for row in self.rows if row.content not in current)


@dataclass(frozen=True)
class ReaderBoardDelivery(CoordinatorRow, WithoutRowid):
    """One board row delivered to one reader birth. Every adapter that prints a reader's rows
    (the bridge's tool-call hook, a verb's reply) delivers through here, so a row reaches its
    reader once however many adapters that reader uses."""

    reader: Annotated[str, Column(primary_key=True)]
    content: Annotated[str, Column(primary_key=True)]
    since: float
    delivered_at: float

    def alarm_due(self, entry: BoardEntry, now: float) -> bool:
        return self.delivered_at < entry.alarm_at <= now

    @staticmethod
    def column(reader: RecordedThreadIncarnation) -> str:
        """The stored form of the reader's birth, the table's key; only SQL sees it."""
        return str(reader.lookup)

    @classmethod
    def read_for(cls, db: sqlite3.Connection, reader: RecordedThreadIncarnation) -> ReaderBoardRead:
        """One keyed source supplies both owed and obsolete rows in this transaction."""
        return ReaderBoardRead(tuple(cls.select(db, reader=cls.column(reader))))

    @classmethod
    def deliver(cls, root: Path, reader: ThreadIncarnation, entries: tuple[BoardEntry, ...],
                now: float) -> SessionBoard:
        """Read first, and take Core's writer only when a row is due or evidence went stale, so a
        quiet tool call never contends for coordination.sqlite3. The writer re-selects and stamps
        in one transaction, so two concurrent calls cannot both deliver one change. A busy writer
        delivers nothing on this call: its rows stay unstamped and print on the next call."""
        recorded = reader.require_recorded()
        with (
            MaintenanceBarrier(RegistryFile.path_in(root)).allow_input(),
            CoordinationSession(str(CoordinationStore.path_in(root))) as store,
        ):
            with store.read():
                db = store._connection
                cls.require_schema(db)
                observed = cls.read_for(db, recorded)
                if not (observed.due(entries, now) or observed.forgotten(entries)):
                    return SessionBoard.presented((), now)
            try:
                with store.writing() as db:
                    observed = cls.read_for(db, recorded)
                    for delivered in observed.forgotten(entries):
                        cls.delete(db, reader=delivered.reader, content=delivered.content)
                    due = observed.due(entries, now)
                    for entry in due:
                        cls(cls.column(recorded), entry.content, entry.since, now).upsert(db)
            except CoordinationBeginUnavailable:
                return SessionBoard.presented((), now)
        return SessionBoard.presented(due, now)

    @classmethod
    def lines(cls, comms: BusContext, reader: ThreadIncarnation, now: float) -> tuple[str, ...]:
        """The rows to print on this reader's tool call at ``now``, stamped in the same call
        that returns them: a row is never marked delivered to a reader that did not get it."""
        return cls.deliver(comms.root, reader, TeamUpdate.current_board(comms, reader), now).lines
