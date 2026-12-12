from __future__ import annotations

import sqlite3

from metaclass_registry.class_fact import ClassFact

from agent_comms.messaging import activity_clocks
from agent_comms.messaging.bus_projection_tables import BusDerivedTables
from agent_comms.messaging.projection_source import ProducedRow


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


    @classmethod
    def aggregate(cls, db: sqlite3.Connection, predicate: str,
                  parameters: tuple[object, ...]) -> activity_clocks.ChannelActivity:
        result, = activity_clocks.ChannelActivity.read(db.execute(
            f'SELECT coalesce(max(last_message),0.0) AS last_message, '
            f'coalesce(max(last_user_input),0.0) AS last_user_input '
            f'FROM "{cls.declared_name}" WHERE {predicate}', parameters))
        return result
