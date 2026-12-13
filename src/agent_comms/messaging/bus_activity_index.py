"""Activity maxima derived in the transaction that appends their original message."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Annotated

from agent_comms.messaging import activity_clocks
from agent_comms.messaging.activity_maximum import ActivityMaximum
from agent_comms.messaging.bus_display_index import BusDisplayIndex
from agent_comms.storage.locked_store import BusStoreFile, FileStore, SQLiteReader
from agent_comms.storage.typed_table import Column


@dataclass(frozen=True)
class BusActivityIndex(activity_clocks.ChannelActivity, ActivityMaximum):
    target: Annotated[str, Column(primary_key=True)] = field(kw_only=True)

    @classmethod
    def clocks(cls, db: sqlite3.Connection) -> activity_clocks.ActivityClocks:
        channel_cols = cls.qualified("target", "last_message", "last_user_input")
        channels = {
            target: activity_clocks.ChannelActivity(last_message, last_user_input)
            for target, last_message, last_user_input in db.execute(
                f'SELECT {channel_cols} FROM "{cls.declared_name}"'
            )
        }
        display_cols = BusDisplayIndex.qualified("participant", "last_message", "last_user_input")
        sent: dict[str, float] = {}
        participants: dict[str, activity_clocks.ChannelActivity] = {}
        for participant, last_message, last_user_input in db.execute(
            f'SELECT {display_cols} FROM "{BusDisplayIndex.declared_name}"'
        ):
            sent[participant] = last_user_input
            participants[participant] = activity_clocks.ChannelActivity(last_message, last_user_input)
        return activity_clocks.ActivityClocks(channels, sent, participants)

    @classmethod
    def clocks_of(cls, db: sqlite3.Connection, target: str) -> activity_clocks.ActivityClocks:
        """One channel's clocks, from its own row."""
        return activity_clocks.ActivityClocks(cls.channels(cls.select(db, target=target)))

    @staticmethod
    def channels(rows: Iterable[BusActivityIndex]) -> dict[str, activity_clocks.ChannelActivity]:
        return {row.target: activity_clocks.ChannelActivity(row.last_message, row.last_user_input)
                for row in rows}


class BusActivityStore(FileStore, SQLiteReader, BusStoreFile):
    """Read-only bus activity-clock access without importing Bus or Message."""

    def activity_clocks(self) -> activity_clocks.ActivityClocks:
        with self.reader_snapshot() as db:
            return BusActivityIndex.clocks(db)
