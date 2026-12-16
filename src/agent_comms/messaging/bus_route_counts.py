from __future__ import annotations

import json
import sqlite3
from abc import ABC, abstractmethod
from collections.abc import Iterable, Mapping
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from typing import Annotated, ClassVar, Self

from metaclass_registry.class_fact import ClassFact

from agent_comms.messaging.audience_manifest import AudiencedMessage
from agent_comms.messaging.bus_tables import BusRecipientRouteCounts, ReceivedSource
from agent_comms.messaging.bus_projection_tables import BusRouteIdentity
from agent_comms.messaging.messages import BusRow, MessageInput, PublicRecord
from agent_comms.messaging.page_traversal import PageTraversal
from agent_comms.messaging.projection_source import ProducedRow
from agent_comms.messaging.read_basis import ActorRoute, ReadCursor
from agent_comms.messaging.routing import DeliveryScope
from agent_comms.storage.typed_table import Column, ExpressionIndex, Index, TypedRow


@dataclass(frozen=True)
class BusRouteCounts(BusRouteIdentity):

    @ClassFact
    def writes(cls) -> tuple[type[ProducedRow], ...]:
        return (BusRouteCounts,)

    seq: Annotated[int, Column(primary_key=True)]
    timestamp: float
    indexes: ClassVar = (
        Index(("target", "sender", "sender_lookup", "seq")),
        Index(("target", "sender", "sender_lookup", "timestamp", "seq")),
    )

    @classmethod
    def from_message(cls, message: PublicRecord | AudiencedMessage):
        return cls(message.target, message.sender, message.sender_lookup,
                   message.seq, message.timestamp)

    @classmethod
    def has_target_since(
        cls, db: sqlite3.Connection, after_seq: int, through: int, targets: Iterable[str],
    ) -> bool:
        """Whether any delivered row in (after_seq, through] addressed one of ``targets``."""
        target_list = tuple(targets)
        if through <= after_seq or not target_list:
            return False
        placeholders = ",".join("?" for _ in target_list)
        return db.execute(
            f'SELECT 1 FROM "{cls.declared_name}" '
            f'WHERE seq > ? AND seq <= ? AND target IN ({placeholders}) LIMIT 1',
            (after_seq, through, *target_list),
        ).fetchone() is not None


@dataclass(frozen=True)
class BusRouteKeys(BusRouteIdentity):
    """Each route a message took, once, with the first message that took it.

    A read asks which routes reach its targets. Deriving that per read crossed every registered
    sender with every target (41,000 index probes for 762 routes on the live bus, 11 of a watch
    read's 20 ms); the route is a fact of the write, so it is kept there."""

    @ClassFact
    def writes(cls: type[BusRouteKeys]) -> tuple[type[ProducedRow], ...]:
        return (BusRouteKeys,)

    first_seq: int
    indexes: ClassVar = (
        ExpressionIndex(("{target}", "{sender}", "coalesce({sender_lookup}, '')"), unique=True),
        Index(("sender", "sender_lookup", "first_seq", "target")),
    )
    """A public sender has no lookup and stores NULL, which no primary key holds and every
    NULL-distinct UNIQUE admits twice; the expression makes it one route like any other."""

    @classmethod
    def from_message(cls, message: PublicRecord | AudiencedMessage) -> Self:
        return cls(message.target, message.sender, message.sender_lookup, message.seq)

    def insertion(self) -> tuple[str, tuple]:
        """Messages are projected in sequence order, so the first insert of a route keeps its
        first message and every later one leaves it as it is."""
        statement, values = super().insertion()
        return statement + " ON CONFLICT DO NOTHING", values

    @classmethod
    def senders_reaching(
        cls, db: sqlite3.Connection, targets: list[str], through: int, *,
        senders: Mapping[str, str],
    ) -> list[str]:
        """Probe only captured sender identities, never retired route names or births."""
        return [row[0] for row in db.execute(
            f'''WITH target AS MATERIALIZED (
                SELECT value AS target FROM json_each(?)
            ), sender AS MATERIALIZED (
                SELECT s.key AS sender,l.value AS sender_lookup
                FROM json_each(?) AS s,json_each(s.value) AS l
            )
            SELECT DISTINCT route.sender
            FROM sender
            CROSS JOIN "{cls.declared_name}" AS route
                ON route.sender=sender.sender AND route.sender_lookup IS sender.sender_lookup
                    AND route.first_seq<=?
            CROSS JOIN target ON target.target=route.target''',
            (json.dumps(targets), json.dumps(dict(senders)), through))]


@dataclass(frozen=True)
class RouteUnread(ActorRoute, TypedRow):
    count: int


@dataclass(frozen=True)
class UnseenDelivery(TypedRow):
    seq: int
    target: str


@dataclass(frozen=True)
class RouteInputs:
    """Every value a route count binds besides its sequence interval, around the interval's
    place in the query's arguments. Two counts with equal inputs count the same rows the same
    way."""

    leading: tuple = ()
    trailing: tuple = ()

    def bindings(self, through: int, after: int) -> tuple:
        return (*self.leading, through, after, *self.trailing)


@dataclass(frozen=True)
class HeldUnseenCounts:
    """Unseen counts per actor and conversation through one bus revision."""

    inputs: RouteInputs = RouteInputs()
    through: int = 0
    counts: Mapping[str, Mapping[str, int]] = field(default_factory=dict)


