"""Message-derived activity clocks, independent of bus storage and routing."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field, fields
from typing import Self

from metaclass_registry.class_fact import ClassFact
from python_introspect.nominal.field_codec import FieldCodec

from agent_comms.messaging.bus_projection_tables import BusDerivedTables
from agent_comms.messaging.display_sources import SentClocks
from agent_comms.messaging.projection_source import (
    ActivityDisplayOutputs,
    ProducedRow,
    ProjectionSource,
)
from agent_comms.registry.thread_identity import ThreadRole
from agent_comms.storage.recorded_time import Timestamped
from agent_comms.storage.typed_table import TypedRow


class ActivityMaximum(BusDerivedTables, declared_name=None):
    """The declared non-key values are maxima, not independently writable clocks."""

    @ClassFact
    def writes(cls: type[ActivityMaximum]) -> tuple[type[ProducedRow], ...]:
        return tuple(ActivityMaximum.members_with(ActivityMaximum))

    def insertion(self) -> tuple[str, tuple]:
        statement, values = self._insertion()
        keys = tuple(item.name for item in self._fields if item.column.primary_key)
        updates = tuple(item.wire_name for item in self._writable_fields()
                        if not item.column.primary_key)
        statement += f" ON CONFLICT ({self._column_list(keys)}) DO UPDATE SET "
        statement += ", ".join(f'"{name}"=max("{name}",excluded."{name}")' for name in updates)
        return statement, values


class MessageClockSource(Timestamped):
    __slots__ = ()

    sender_role: type[ThreadRole]


@dataclass(frozen=True, slots=True)
class ChannelActivity(TypedRow, ActivityDisplayOutputs, ProjectionSource):
    last_message: float = 0
    last_user_input: float = 0

    def observe(self, message: MessageClockSource) -> ChannelActivity:
        return ChannelActivity(
            max(self.last_message, message.timestamp),
            message.sender_role.last_user_input(self.last_user_input, message.timestamp),
        )

    @classmethod
    def from_message(cls, message: MessageClockSource, **key: str) -> Self:
        clocks = ChannelActivity(
            message.timestamp,
            message.sender_role.last_user_input(0.0, message.timestamp),
        )
        return FieldCodec.construct(cls, {
            **{item.name: getattr(clocks, item.name) for item in fields(clocks)},
            **key,
        })

    @classmethod
    def combine(cls, clocks: Iterable[ChannelActivity]) -> ChannelActivity:
        clocks = tuple(clocks)
        return cls(max((item.last_message for item in clocks), default=0),
                   max((item.last_user_input for item in clocks), default=0))



@dataclass(frozen=True)
class ActivityClocks(SentClocks):
    """Target activity, participant display activity, and each recipient's last human input."""

    channels: dict[str, ChannelActivity] = field(default_factory=dict)
    sent: dict[str, float] = field(default_factory=dict)
    participants: dict[str, ChannelActivity] = field(default_factory=dict)
