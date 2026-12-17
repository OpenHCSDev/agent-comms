"""Coordinator DDL assembled from the canonical TypedTable family."""

from __future__ import annotations

import sqlite3
from typing import Final

from agent_comms.coordination import tables
from agent_comms.coordination.errors import SchemaVersionError
from agent_comms.coordination.vocabulary import CoordinatorVocabulary
from agent_comms.messaging.message_reference import MessageReference
from agent_comms.storage.typed_table import RowMutation
from agent_comms.storage.typed_table import SQLiteSchemaObject
from agent_comms.storage.typed_table import sql_literal
from agent_comms.storage.typed_table import DurableTables, GuardedInserts, ImmutableRows, IncrementingColumn, MonotoneColumns, NoDelete, SharedFileTables, TypedTable

class PrivateCoordinatorTable(SharedFileTables, DurableTables):
    """The mandatory private capabilities that share the coordinator file."""

    schema_error = SchemaVersionError

    @classmethod
    def declarations(cls) -> tuple[type[TypedTable], ...]:
        from agent_comms.coordination import (
            cohort_schema,  # noqa: F401 - declarations register in the existing TypedTable family
        )
        from agent_comms.coordination.tables import (
            response_schema,  # noqa: F401
        )
        from agent_comms.execution import (
            native_runtime_input,  # noqa: F401
            triage_native_sources,  # noqa: F401
        )

        return TypedTable.members_with(cls)

    @classmethod
    def schema_rows(cls) -> tuple[type[TypedTable], ...]:
        return cls.declarations()


COORDINATION_SNAPSHOT_VERSION: Final = 3


class CoordinationFileTable(SharedFileTables, DurableTables):
    """A durable table in the shared coordination file; a version it cannot read raises
    SchemaVersionError."""

    schema_error = SchemaVersionError


class CoordinatorTable(CoordinationFileTable):
    """The coordinator schema; cases and transitions come from their owners.

    The live objects are compared to these declarations; nothing seals a copy of them.
    """

    @classmethod
    def schema_rows(cls) -> tuple[type[TypedTable], ...]:
        return tuple(cls.declarations())

    @classmethod
    def declarations(cls) -> tuple[type[TypedTable], ...]:
        return TypedTable.discover_members(tables, cls)

    @classmethod
    def configure_connection(cls, connection: sqlite3.Connection) -> None:
        """A row may install connection behavior required by its own SQL."""


class CoordinatorRow(CoordinatorTable, TypedTable, declared_name=None):
    """Coordinator rows apply their state families to the SQL they declare."""

    @classmethod
    def _sql(cls, expression: str) -> str:
        """Render state vocabulary wherever the row renders a SQL expression."""
        return super()._sql(expression).format(**CoordinatorVocabulary.schema_context())


class NoDeleteCoordinatorRow(NoDelete, CoordinatorRow, declared_name=None):
    """A coordinator table whose rows are never deleted."""


class LifecycleCoordinatorRow(
    IncrementingColumn,
    MonotoneColumns,
    NoDeleteCoordinatorRow,
    declared_name=None,
):
    """A monotone coordinator table governed by declared lifecycle transitions."""

    @classmethod
    def mutation_guards(cls, row: type[TypedTable]) -> tuple[SQLiteSchemaObject, ...]:
        (field,) = row._fields_named(("lifecycle",))
        previous, following = field.discriminator("OLD"), field.discriminator("NEW")
        edges = " OR ".join(
            f"({previous} = {sql_literal(name)} AND {following} IN "
            f"({','.join(sql_literal(target) for target in sorted(targets))}))"
            for name, targets in field.lifecycle_family.transition_table().items()
            if targets
        ) or "0"
        return (RowMutation.UPDATE.abort_trigger(
            row, columns=("lifecycle",), when=f"{previous} != {following} AND NOT ({edges})",
            suffix="_edges", message="Lifecycle transition is not declared"),)


class ImmutableCoordinatorRow(
    GuardedInserts, ImmutableRows, CoordinatorRow, declared_name=None,
):
    """A coordinator table with guarded inserts and immutable rows."""


class SequencedMessageReference:
    """A coordinator row whose sequence and message id identify one delivered bus message."""

    __slots__ = ()

    @property
    def reference(self) -> MessageReference:
        return MessageReference(self.seq, self.message_id)
