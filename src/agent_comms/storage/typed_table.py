"""SQLite representation and access derived from frozen row declarations.

StoreWriter owns transaction completion and committed-change publication.
TypedStore installs the declared schema on a fresh store; readers accept exactly
the declared columns and field types without upgrading existing storage.
"""

from __future__ import annotations

import annotationlib
import ast
import builtins
import hashlib
import json
import os
import re
import sqlite3
import types
from abc import ABC, abstractmethod
from collections.abc import Callable, Generator, Iterable, Iterator, Mapping, Sequence
from contextlib import AbstractContextManager, ExitStack, closing, contextmanager
from copy import deepcopy
from dataclasses import dataclass, field, is_dataclass
from enum import Enum, IntEnum, IntFlag
from functools import cache
from importlib.metadata import entry_points
from inspect import getsource
from itertools import batched
from pathlib import Path
from symtable import symtable
from tempfile import TemporaryDirectory
from textwrap import dedent
from typing import (
    Annotated,
    ClassVar,
    Literal,
    NoReturn,
    Self,
    TypeVar,
    Union,
    cast,
    get_args,
    get_origin,
    overload,
)

from metaclass_registry.class_fact import ClassFact
from metaclass_registry.declared_family import DeclaredFamily, FamilyMember, declared_words

from agent_comms.errors import RelationViolationError
from agent_comms.messaging.projection_source import ProducedRow, ProjectionOutputs, ProjectionSource
from agent_comms.nominal.field_codec import (
    FieldCodec,
    FieldDirective,
    FieldPlan,
    FieldRepresentation,
    MalformedRecord,
    NominalText,
    NullMember,
    PathText,
    SingleFieldValue,
    SubclassUnion,
    ValueDecoder,
    WireName,
    WireValue,
    compile_decoder,
)
from agent_comms.nominal.lifecycle import LifecycleState
from agent_comms.package_stamp import STAMP
from agent_comms.storage.locked_store import (
    DeclaredFile,
    ExternalFile,
    FilesRequest,
    PublishedProperty,
    PublishedSQLiteFile,
    RegistryFile,
    RootFile,
    RuntimeFile,
    SelfDeclaringRootFile,
    SQLiteFile,
    SQLiteReader,
    SQLiteStorage,
    StoreCommittedError,
    WrittenFile,
)
from agent_comms.storage.maintenance_barrier import (
    HolderWrittenFile,
    MaintenanceBarrier,
    MaintenanceHolder,
)
from agent_comms.storage.private_path import PrivateDirectoryRole
from agent_comms.storage.store_files import (
    BorrowedStoreLock,
    ExclusiveAtomicFile,
    StoreGuard,
    StoreLockFile,
)

RelatedRow = TypeVar("RelatedRow", bound="TypedRow")


class RowNotFoundError(MalformedRecord):
    """A required lookup found no row; malformed or duplicate rows remain corrupt."""


def _identifier(name: str) -> str:
    if not name or not name.isascii() or not name.replace("_", "a").isalnum():
        raise ValueError(f"Invalid SQL identifier: {name!r}")
    return f'"{name}"'


def _base_type(annotation: object) -> tuple[object, bool]:
    if get_origin(annotation) is Annotated:
        annotation = get_args(annotation)[0]
    if get_origin(annotation) in (Union, types.UnionType):
        members = get_args(annotation)
        present = tuple(member for member in members if not compile_decoder(member).accepts_null)
        if len(members) == 2 and len(present) == 1:
            return present[0], True
    return annotation, compile_decoder(annotation).accepts_null


class SqlStorage(DeclaredFamily, affix="Storage"):
    """Each SQLite representation owns its conversion at the storage boundary."""

    sql_type: ClassVar[str]

    @classmethod
    @abstractmethod
    def accepts(cls, annotation: object) -> bool: ...

    @classmethod
    def constraints(cls, column: str, annotation: object = None) -> tuple[str, ...]:
        return compile_decoder(annotation).sql_checks(cls.decoded_column(column), SQLiteLiteral.of)

    @classmethod
    def decoded_column(cls, column: str) -> str:
        return _identifier(column)

    @classmethod
    def to_sql(cls, value: object) -> object:
        return value

    @classmethod
    def from_sql(cls, value: object) -> object:
        return value

    @classmethod
    def json_text(cls, db: sqlite3.Connection, expression: str) -> str:
        """The stored value as JSON text, without a domain-object round trip."""
        return f"json_quote({expression})"

    @classmethod
    def for_type(cls, annotation: object) -> type[SqlStorage]:
        annotation, _ = _base_type(annotation)
        if get_origin(annotation) is Literal:
            literal_types = {type(value) for value in get_args(annotation)}
            if len(literal_types) == 1:
                annotation = next(iter(literal_types))
        for storage in cls.members_with(cls):
            if storage.accepts(annotation):
                return storage
        raise TypeError(f"Unsupported SQLite field type: {annotation!r}")


class ExplicitSqlStorage(SqlStorage, declared_name=None):
    """A SQL storage codec selected explicitly rather than by annotation matching."""

    @classmethod
    def accepts(cls, annotation: object) -> bool:
        return False  # Declared on the column; a NativeColumn names no family itself.


class TextStorage(SqlStorage):
    sql_type = "TEXT"

    @classmethod
    def accepts(cls, annotation: object) -> bool:
        if annotation is str:
            return True
        _, representation = FieldCodec.representation(annotation)
        return representation.stored_as_text()


class IntegerStorage(SqlStorage):
    sql_type = "INTEGER"

    @classmethod
    def accepts(cls, annotation: object) -> bool:
        return annotation is int


class RealStorage(SqlStorage):
    sql_type = "REAL"

    @classmethod
    def accepts(cls, annotation: object) -> bool:
        return annotation is float

    @classmethod
    def json_text(cls, db: sqlite3.Connection, expression: str) -> str:
        """The codec owns exact float spelling; SQLite's formatters differ."""
        db.create_function(cls.declared_name, 1, FieldCodec.compact, deterministic=True)
        return f'"{cls.declared_name}"({expression})'


class BooleanStorage(SqlStorage):
    sql_type = "INTEGER"

    @classmethod
    def accepts(cls, annotation: object) -> bool:
        return annotation is bool

    @classmethod
    def constraints(cls, column: str, annotation: object = None) -> tuple[str, ...]:
        return (*super().constraints(column, annotation), f"{_identifier(column)} IN (0, 1)")

    @classmethod
    def to_sql(cls, value: object) -> int | None:
        return None if value is None else int(value)

    @classmethod
    def json_text(cls, db: sqlite3.Connection, expression: str) -> str:
        return f"CASE {expression} WHEN 1 THEN 'true' WHEN 0 THEN 'false' ELSE 'null' END"

    @classmethod
    def from_sql(cls, value: object) -> bool:
        if type(value) is not int or value not in (0, 1):
            raise MalformedRecord("SQLite boolean must be 0 or 1")
        return bool(value)


class StringEnumStorage(SqlStorage):
    sql_type = "TEXT"

    @classmethod
    def accepts(cls, annotation: object) -> bool:
        return (
            isinstance(annotation, type)
            and issubclass(annotation, Enum)
            and all(isinstance(member.value, str) for member in annotation)
        )


class IntegerEnumStorage(SqlStorage):
    sql_type = "INTEGER"

    @classmethod
    def accepts(cls, annotation: object) -> bool:
        return isinstance(annotation, type) and issubclass(annotation, (IntEnum, IntFlag))


class FamilyClassStorage(SqlStorage):
    """Names in SQLite decode to the existing declared family exactly once."""

    sql_type = "TEXT"

    @classmethod
    def accepts(cls, annotation: object) -> bool:
        args = get_args(annotation)
        return get_origin(annotation) is type and bool(args) and issubclass(args[0], DeclaredFamily)


class ExactStorage(ExplicitSqlStorage):
    """SQLite ANY retains the input storage class without affinity coercion."""

    sql_type = "ANY"


class JsonStorage(SqlStorage):
    sql_type = "TEXT"

    @classmethod
    def decoded_column(cls, column: str) -> str:
        return f"json_extract({super().decoded_column(column)}, '$')"

    @classmethod
    def accepts(cls, annotation: object) -> bool:
        from dataclasses import is_dataclass

        return (
            is_dataclass(annotation)
            or get_origin(annotation) in (list, tuple, dict, frozenset, Union, types.UnionType)
            or isinstance(annotation, type)
            and issubclass(annotation, (DeclaredFamily, WireValue))
        )

    @classmethod
    def to_sql(cls, value: object) -> str | None:
        return None if value is None else FieldCodec.compact(value, allow_nan=False)

    @classmethod
    def json_text(cls, db: sqlite3.Connection, expression: str) -> str:
        return f"COALESCE({expression}, 'null')"

    @classmethod
    def from_sql(cls, value: object) -> object:
        if type(value) is not str:
            raise MalformedRecord("SQLite JSON must be text")
        return FieldCodec.parse(value)


class Reference(ABC):
    """The reference clause carried by a column or a composite foreign key."""

    @abstractmethod
    def reference_sql(self) -> str: ...

    @abstractmethod
    def foreign_keys(self, columns: tuple[str, ...]) -> tuple[ForeignKey, ...]:
        """References made by these source columns; every reference declares its answer."""
        ...


@dataclass(frozen=True)
class NoReference(Reference):
    def foreign_keys(self, columns: tuple[str, ...]) -> tuple[ForeignKey, ...]:
        return ()

    def reference_sql(self) -> str:
        return ""


@dataclass(frozen=True)
class TableReference(Reference):
    target: type[TypedTable]
    target_columns: tuple[str, ...]

    def foreign_keys(self, columns: tuple[str, ...]) -> tuple[ForeignKey, ...]:
        return (ForeignKey(target=self.target, target_columns=self.target_columns, columns=columns),)

    def reference_sql(self) -> str:
        return (
            f" REFERENCES {_identifier(self.target.declared_name)} "
            f"({self.target._column_list(self.target_columns)})"
        )


@dataclass(frozen=True, slots=True)
class RequestedKeys:
    """One batch of distinct declared keys: the ``requested`` VALUES table they bind, and
    the null-safe join that drives the table's index from it."""

    values: str
    join: str
    bindings: tuple[object, ...]


@dataclass(frozen=True)
class Column(FieldDirective):
    """Constraints on a field; its name and type remain on the dataclass field."""

    primary_key: bool = False
    record_key: bool = False
    auto_increment: bool = False
    unique: bool = False
    references: Reference = field(default_factory=NoReference)
    check: str | None = None
    index: bool = False
    generated: str | None = None
    storage: type[SqlStorage] | None = None
    nullable: bool = False  # SQLite NULL may decode to a mandatory nominal value.

    @classmethod
    def declared(cls, annotation: object) -> Column:
        for column in cls.single(annotation):
            return column
        return cls()

    def derived_expressions(
        self, row: type[TypedTable], field: _Field, db: sqlite3.Connection,
        lifetime: ExitStack,
    ) -> Mapping[str, str]:
        return {}

    def immutable_fields(self, field: _Field) -> tuple[_Field, ...]:
        return ()

    @property
    def writable(self) -> bool:
        return self.generated is None

    @property
    def generated_sql(self) -> str:
        return "" if self.generated is None else f" GENERATED ALWAYS AS ({self.generated}) STORED"

    def require_generated(self) -> None:
        if self.generated is None:
            raise TypeError("A generated column declares its SQL expression")

    def select_sql(self, table: type[TypedTable], field_name: str) -> str:
        if self.generated is not None:
            return table._sql(self.generated)
        return table._column_list((field_name,))


class FrozenColumn(Column):
    """Immutability is declared with the field's other SQL constraints."""

    def immutable_fields(self, field: _Field) -> tuple[_Field, ...]:
        return (field,)


_NAME_SEPARATORS = re.compile(r"\W+")


@dataclass(frozen=True)
class Generated:
    """A stored column SQLite computes from its row, declared ``name: ClassVar[Generated]``.

    Keys, indexes, constraints and predicates name it like any column, in its declared
    place. No record carries it, so no record holds a value SQLite has not computed.
    """

    annotation: object
    column: Column

    def __post_init__(self) -> None:
        self.column.require_generated()

    def __get__(self, instance: object, owner: type) -> NoReturn:
        raise AttributeError("SQLite computes this column for queries; no record carries it")

    def table_column(self, name: str) -> _Field:
        return _Field(
            name=name,
            wire_name=WireName.read(self.annotation, name) if self.column.record_key else name,
            init=False,
            annotation=self.annotation,
            nullable=self.column.nullable,
            storage=self.column.storage or SqlStorage.for_type(self.annotation),
            column=self.column,
            value=compile_decoder(self.annotation),
        )


@dataclass(frozen=True, slots=True)
class UnallocatedRowId(NullMember):
    """SQLite allocates this row's AUTOINCREMENT id when the row is inserted."""

    def __int__(self) -> NoReturn:
        raise TypeError("SQLite has not allocated this row id")


RowId = int | UnallocatedRowId


@dataclass(frozen=True)
class Index:
    """An index over the row's columns, named by field."""

    terms: tuple[str, ...]
    unique: bool = field(default=False, kw_only=True)
    where: str | None = None

    def term_sql(self, owner: type[DeclaredSchemaFacts]) -> str:
        return owner._column_list(self.terms)

    def name(self, owner: type[DeclaredSchemaFacts]) -> str:
        """Derived from what the index covers, so adding another never renames this one."""
        parts = [owner.declared_name, self.term_sql(owner)]
        if self.where:
            parts += ["where", owner._sql(self.where)]
        if self.unique:
            parts.append("unique")
        return "_".join(_NAME_SEPARATORS.sub("_", part).strip("_").lower() for part in (*parts, "idx"))

    def serving(self, owner: type[DeclaredSchemaFacts], alias: str) -> str:
        """The owner's table, named ``alias``, read through this index: a partial index over a
        predicate the planner cannot rank without statistics is named by the read it was
        declared for."""
        return (f"{_identifier(owner.declared_name)} AS {_identifier(alias)} "
                f"INDEXED BY {_identifier(self.name(owner))}")

    def sql(self, owner: type[DeclaredSchemaFacts], *, if_not_exists: bool = False) -> str:
        existence = "IF NOT EXISTS " if if_not_exists else ""
        return (
            f"CREATE {'UNIQUE ' if self.unique else ''}INDEX "
            f"{existence}{_identifier(self.name(owner))} ON {_identifier(owner.declared_name)} "
            f"({self.term_sql(owner)})"
            + (f" WHERE {owner._sql(self.where)}" if self.where else "")
        )


@dataclass(frozen=True)
class ExpressionIndex(Index):
    """An index over SQL expressions of the row's {field} names."""

    def term_sql(self, owner: type[DeclaredSchemaFacts]) -> str:
        return ", ".join(owner._sql(term) for term in self.terms)


@dataclass(frozen=True)
class ForeignKey(TableReference):
    """Composite references declared beside their row, including cyclic owners."""

    columns: tuple[str, ...]
    deferred: bool = False
    on_delete: str | None = None

    @classmethod
    def same(
        cls,
        target: type[TypedTable],
        *columns: str,
        deferred: bool = False,
        on_delete: str | None = None,
    ) -> ForeignKey:
        """Reference ``target`` on identically named column(s)."""
        return cls(
            columns=columns,
            target=target,
            target_columns=columns,
            deferred=deferred,
            on_delete=on_delete,
        )

    @classmethod
    def mapping(
        cls,
        target: type[TypedTable],
        *pairs: tuple[str, str],
        deferred: bool = False,
        on_delete: str | None = None,
    ) -> ForeignKey:
        """Reference ``target`` via ``(child_column, parent_column)`` pairs."""
        columns = tuple(child for child, _ in pairs)
        target_columns = tuple(parent for _, parent in pairs)
        return cls(
            columns=columns,
            target=target,
            target_columns=target_columns,
            deferred=deferred,
            on_delete=on_delete,
        )

    def sql(self, owner: type[TypedTable]) -> str:
        if len(self.columns) != len(self.target_columns):
            raise ValueError("Foreign key column counts differ")
        return (
            f"FOREIGN KEY ({owner._column_list(self.columns)})"
            + self.reference_sql()
            + (f" ON DELETE {self.on_delete}" if self.on_delete else "")
            + (" DEFERRABLE INITIALLY DEFERRED" if self.deferred else "")
        )

    def retain_parents(
        self, owner: type[TypedTable], original: AttachedPracticeRebuild,
    ) -> int:
        """Original parents of selected rows, using SQLite's FK value comparison.

        The parent column is on the left so its affinity/collation governs the
        comparison, as it does for the actual constraint. A NULL source key
        therefore contributes no parent; encoded SQL values are not decoded as
        one domain type and re-encoded as a different target type.
        """
        referencing = _identifier(self.target.declared_name + "_referencing")
        related = self._related_columns(owner, referencing, _identifier(self.target.declared_name))
        return original.retain_rows(
            self.target,
            where=f"EXISTS (SELECT 1 FROM main.{_identifier(owner.declared_name)} "
                  f"AS {referencing} WHERE {related})",
        )

    def _related_columns(self, owner: type[TypedTable], referencing: str, referenced: str) -> str:
        """The parent side always supplies the declared FK comparison semantics."""
        return " AND ".join(
            f"{referenced}.{self.target._column_list((parent,))} = "
            f"{referencing}.{owner._column_list((child,))}"
            for child, parent in zip(self.columns, self.target_columns, strict=True)
        )

    def retain_children(self, owner: type[TypedTable], original: AttachedPracticeRebuild) -> int:
        """Original children of selected parents, only when a parent requires that group."""
        referenced = _identifier(owner.declared_name + "_referenced")
        related = self._related_columns(owner, _identifier(owner.declared_name), referenced)
        return original.retain_rows(
            owner,
            where=f"EXISTS (SELECT 1 FROM main.{_identifier(self.target.declared_name)} "
                  f"AS {referenced} WHERE {related})",
        )


class SqlProjection:
    """Scalar and record projections read SQLite's result columns at one boundary."""

    @staticmethod
    def result_columns(cursor: sqlite3.Cursor) -> tuple[str, ...]:
        return tuple(column[0] for column in (cursor.description or ()))


@dataclass(frozen=True)
class SqlValue(SqlProjection):
    """A compiled SQLite value; named record fields add their column declaration."""

    annotation: object
    storage: type[SqlStorage]
    value: ValueDecoder[object]

    @classmethod
    def for_annotation(cls, annotation: object) -> SqlValue:
        return cls(annotation, SqlStorage.for_type(annotation), compile_decoder(annotation))

    def read(self, cursor: sqlite3.Cursor) -> list:
        """Read a single-column projection without losing empty or nullable results."""
        try:
            if len(self.result_columns(cursor)) != 1:
                raise MalformedRecord("Scalar projection requires exactly one SQLite column")
            return [self.decode(row[0]) for row in cursor]
        finally:
            cursor.close()

    def encode(self, value: object) -> object:
        return self.storage.to_sql(self.value.encode(value))

    def decode(self, value: object) -> object:
        return self.value.decode(None if value is None else self.storage.from_sql(value))


@dataclass(frozen=True)
class _Field(SqlValue):
    name: str
    wire_name: str
    init: bool
    nullable: bool
    column: Column
    required: bool = True
    absent: str = "NULL"

    def reference(self, alias: str) -> str:
        return f"{alias}.{_identifier(self.wire_name)}"

    def wire_record(self, db: sqlite3.Connection, plan: FieldPlan, alias: str) -> str:
        expression = self.reference(alias)
        projected = plan.project_encoded(self.storage.json_text(db, expression), self.json_record)
        if not plan.constructor_required and plan.omitted(plan.default()):
            default = SQLiteLiteral.of(self.encode(plan.default()))
            return f"CASE WHEN {expression} IS {default} THEN '{{}}' ELSE {projected} END"
        return projected

    @staticmethod
    def json_record(values: Mapping[str, str]) -> str:
        pieces = [sql_literal(json.dumps(key) + ':') + ' || ' + expression
                  for key, expression in values.items()]
        return "'{' || " + " || ',' || ".join(pieces) + " || '}'" if pieces else "'{}'"

    @property
    def lifecycle_family(self) -> type[LifecycleState]:
        return cast(type[LifecycleState], _base_type(self.annotation)[0])

    def discriminator(self, alias: str) -> str:
        family = cast(type[DeclaredFamily], _base_type(self.annotation)[0])
        return f"json_extract({self.reference(alias)}, '$.{family.family_discriminator}')"

    @classmethod
    def for_field(cls, plan: FieldPlan) -> _Field:
        column = Column.declared(plan.annotation)
        storage = column.storage or SqlStorage.for_type(plan.annotation)
        return cls(
            name=plan.name,
            wire_name=plan.key if column.record_key else plan.name,
            init=plan.declared.init,
            annotation=plan.annotation,
            nullable=_base_type(plan.annotation)[1] or column.nullable,
            storage=storage,
            column=column,
            value=plan.value,
            required=plan.constructor_required,
            absent="NULL" if plan.constructor_required else SQLiteLiteral.of(
                storage.to_sql(plan.value.encode(plan.default()))),
        )

    @property
    def fillable(self) -> bool:
        """A row stored before this column existed gets a valid value: NULL or the declared default."""
        return self.nullable or not self.required

    def rebuild_expression(self, stored: tuple[str, ...]) -> str:
        """A carried value remains stored; a column the row predates takes its declared
        default, else NULL, and the table constraints own whether NULL is valid."""
        if self.wire_name in stored:
            return _identifier(self.wire_name)
        return self.absent


def sql_literal(value: str | None | type[DeclaredFamily]) -> str:
    """Quote a declaration-owned SQL constant, never a query parameter."""
    text = FieldCodec.decode(str | None, FieldCodec.encode(value))
    return "NULL" if text is None else "'" + text.replace("'", "''") + "'"


class TypedRow(SqlProjection):
    """Typed query projection; also the shared decoder for stored row types."""

    @ClassFact
    @staticmethod
    def _fields(cls: type[TypedRow]) -> tuple[_Field, ...]:
        if not cls.__dataclass_params__.frozen:
            raise TypeError("SQLite row declarations must be frozen dataclasses")
        return tuple(_Field.for_field(plan) for plan in FieldCodec.recorded_field_plans(cls))

    @classmethod
    def column_projection(cls) -> dict[str, str]:
        return {item.name: item.wire_name for item in cls._fields}

    @classmethod
    def columns(cls) -> tuple[str, ...]:
        return tuple(cls.column_projection().values())

    @classmethod
    def _select_list(cls, table: type[TypedTable]) -> str:
        return ", ".join(
            f"{item.column.select_sql(table, item.name)} AS {_identifier(item.wire_name)}"
            for item in cls._fields)

    @classmethod
    def _fields_named(cls, names: tuple[str, ...]) -> tuple[_Field, ...]:
        """Resolve a declared field subset, including an unfiltered query."""
        declared = {item.name: item for item in cls._fields}
        if unknown := set(names).difference(declared):
            raise ValueError(f"Unknown fields for {cls.__name__}: {sorted(unknown)}")
        return tuple(declared[name] for name in names)

    @classmethod
    def _computed_columns(cls) -> frozenset[str]:
        """Columns a query may return that no record of this declaration carries."""
        return frozenset()

    shapes_remembered: ClassVar[int] = 256
    """How many distinct query shapes one declaration keeps text and positions for. A shape
    is fixed by its call site; only an IN list's length varies, and past this many the rest
    are built each time as before."""

    @ClassFact
    @staticmethod
    def _result_positions(cls: type[TypedRow]) -> dict[tuple[str, ...], dict[str, int]]:
        """Where each field sits in a result with these columns: a function of the declaration
        and the column names alone, kept per declaration and dropped with it."""
        return {}

    @classmethod
    def _positions(cls, names: tuple[str, ...],
                   extra: Mapping[str, str] = types.MappingProxyType({})) -> Mapping[str, int]:
        known = cls._result_positions
        if not extra and names in known:
            return known[names]
        if not names:
            raise ValueError("Typed read requires a result set")
        projection = {**cls.column_projection(), **extra}
        carried = set(names).difference(cls._computed_columns())
        if len(set(names)) != len(names) or carried != set(projection.values()):
            raise MalformedRecord(f"Query columns do not match {cls.__name__}: {names!r}")
        positions = {key: names.index(column) for key, column in projection.items()}
        if not extra and len(known) < cls.shapes_remembered:
            known[names] = positions
        return positions

    @classmethod
    def _decode_row(
        cls, row: sqlite3.Row | tuple[object, ...], positions: Mapping[str, int]
    ) -> Self:
        values = {item.name: item.decode(row[positions[item.name]]) for item in cls._fields}
        instance = FieldCodec.construct(
            cls, {item.name: values[item.name] for item in cls._fields if item.init}
        )
        for item in cls._fields:
            if not item.init:
                object.__setattr__(instance, item.name, values[item.name])
        return instance

    @classmethod
    def iterate(cls, cursor: sqlite3.Cursor) -> Generator[Self]:
        """Stream strictly decoded rows; close this iterator to release its query."""
        try:
            positions = cls._positions(cls.result_columns(cursor))
            plan = tuple((item, positions[item.name]) for item in cls._fields)
            all_init = all(item.init for item in cls._fields)
            if all_init:
                for row in cursor:
                    yield FieldCodec.construct(
                        cls, {item.name: item.decode(row[pos]) for item, pos in plan}
                    )
            else:
                for row in cursor:
                    yield cls._decode_row(row, positions)
        finally:
            cursor.close()

    @classmethod
    def joined(
        cls, cursor: sqlite3.Cursor, related: type[RelatedRow]
    ) -> list[tuple[Self, RelatedRow]]:
        """Decode disjoint joined declarations once without another partial row schema.

        All actual columns must belong to exactly these declarations; duplicate,
        missing and extra columns are rejected by the same strict query boundary.
        This reads one SQLite snapshot and never re-encodes a stored row as JSON.
        """
        try:
            positions = cls._positions(cls.result_columns(cursor), related.column_projection())
            return [(cls._decode_row(row, positions), related._decode_row(row, positions))
                    for row in cursor]
        finally:
            cursor.close()

    @classmethod
    def read(cls, cursor: sqlite3.Cursor) -> list[Self]:
        """Decode a complete bounded query through the same streaming boundary."""
        return list(cls.iterate(cursor))

    @classmethod
    def capture(cls, cursor: sqlite3.Cursor) -> CapturedRows[Self]:
        """Copy a bounded result and close its cursor; decode after releasing the snapshot."""
        with closing(cursor) as cursor:
            return CapturedRows(cls, cls.result_columns(cursor), tuple(cursor))


@dataclass(frozen=True)
class CapturedRows[Row: TypedRow]:
    """One immutable SQLite result, still encoded until its reader consumes it."""

    row_type: type[Row]
    columns: tuple[str, ...]
    values: tuple[sqlite3.Row | tuple[object, ...], ...]

    def __iter__(self) -> Iterator[Row]:
        positions = self.row_type._positions(self.columns)
        return (self.row_type._decode_row(row, positions) for row in self.values)

    def column[Value](self, name: str, value: type[Value]) -> tuple[Value, ...]:
        """Decode one declared key for related SQL in the same snapshot."""
        field, = self.row_type._fields_named((name,))
        if _base_type(field.annotation)[0] is not value:
            raise TypeError(f"{self.row_type.__name__}.{name} is {field.annotation!r}, not {value!r}")
        position = self.columns.index(field.wire_name)
        return tuple(cast(Value, field.decode(row[position])) for row in self.values)


class StoredRowDerivation(TypedRow, ABC):
    """A typed projection of the stored row that derives one declared column."""

    @abstractmethod
    def derived_value(self) -> object: ...


@dataclass(frozen=True, kw_only=True)
class DerivedColumn(Column):
    """A column whose earlier rows supply its value through their typed projection."""

    source: type[StoredRowDerivation]

    def derived_expressions(
        self, row: type[TypedTable], field: _Field, db: sqlite3.Connection,
        lifetime: ExitStack,
    ) -> Mapping[str, str]:
        names = self.source.columns()
        stored = row.stored_columns(db)
        if not set(names).issubset(stored):
            return {}
        if field.wire_name in stored:
            raise RelationViolationError(
                f"{row.declared_name} stores both {names} and derived {field.wire_name}")
        columns = ", ".join(_identifier(name) for name in names)
        table = _identifier(row.declared_name)
        temporary = _identifier(f"carry_{row.declared_name}_{field.wire_name}")
        target = _identifier(field.wire_name)
        db.execute(f"CREATE TEMP TABLE {temporary} AS SELECT {columns} FROM {table} WHERE 0")
        lifetime.callback(db.execute, f"DROP TABLE {temporary}")
        db.execute(f"ALTER TABLE {temporary} ADD COLUMN {target} {field.storage.sql_type}")
        cursor = db.execute(f"SELECT {columns} FROM {table}")
        try:
            positions = self.source._positions(self.source.result_columns(cursor))
            placeholders = ", ".join("?" for _ in (*names, field.wire_name))
            db.executemany(
                f"INSERT INTO {temporary} ({columns}, {target}) VALUES ({placeholders})",
                ((*record, field.encode(
                    self.source._decode_row(record, positions).derived_value()))
                 for record in cursor),
            )
        finally:
            cursor.close()
        index = _identifier(f"carry_{row.declared_name}_{field.wire_name}_inputs")
        db.execute(f"CREATE INDEX {index} ON {temporary} ({columns})")
        matches = " AND ".join(
            f"{temporary}.{_identifier(name)} IS {table}.{_identifier(name)}" for name in names)
        return {field.name: f"(SELECT {target} FROM {temporary} WHERE {matches})"}


@dataclass(frozen=True)
class SQLiteSchemaDifference:
    name: str
    stored: str | None
    declared: str | None

    def __str__(self) -> str:
        return f"{self.name}: stored {self.stored or 'nothing'}; declared {self.declared or 'nothing'}"


class TableSource:
    """A query's table location; the default retains SQLite's normal name search."""

    __slots__ = ()

    def qualified(self, name: str) -> str:
        return _identifier(name)


LOCAL_TABLE_SOURCE = TableSource()


@dataclass(frozen=True)
class SQLiteDatabase(TypedRow, TableSource):
    """An actual attached database owns qualification through its recorded name."""

    seq: int
    name: str
    file: str

    @classmethod
    def named(cls, db: sqlite3.Connection, name: str) -> Self:
        database, = cls.read(db.execute(
            "SELECT seq,name,file FROM pragma_database_list WHERE name=?", (name,),
        ))
        return database

    def qualified(self, name: str) -> str:
        return f"{_identifier(self.name)}.{_identifier(name)}"

    def limit_bytes(self, db: sqlite3.Connection, maximum_bytes: int) -> None:
        """Let SQLite refuse page growth before a selected database exceeds its allowance."""
        size, = SQLitePageSize.read(db.execute(f"PRAGMA {_identifier(self.name)}.page_size"))
        pages = maximum_bytes // size.page_size
        if pages < 1:
            raise RelationViolationError("Selected store has no room for a SQLite page")
        limit, = SQLiteMaximumPageCount.read(db.execute(
            f"PRAGMA {_identifier(self.name)}.max_page_count={pages}",
        ))
        if limit.max_page_count > pages:
            raise RelationViolationError("Selected database already exceeds its byte allowance")


@dataclass(frozen=True)
class SQLitePageSize(TypedRow):
    """The page size returned by SQLite, not a copied platform default."""

    page_size: int


@dataclass(frozen=True)
class SQLiteMaximumPageCount(TypedRow):
    """SQLite's actual accepted allocation limit; an existing file can force it higher."""

    max_page_count: int


@dataclass(frozen=True)
class SQLiteSchemaObject(TypedRow):
    name: str
    sql: str

    @classmethod
    def differences(
        cls, actual: list[SQLiteSchemaObject], expected: Mapping[str, str],
    ) -> tuple[SQLiteSchemaDifference, ...]:
        stored = {row.name: row.sql for row in actual}
        if stored == expected:
            return ()
        return tuple(SQLiteSchemaDifference(name, stored.get(name), expected.get(name))
                     for name in sorted(stored.keys() | expected.keys())
                     if stored.get(name) != expected.get(name))


@dataclass(frozen=True)
class SQLiteColumnNullability(TypedRow):
    """SQLite's column names and NOT NULL declarations, read without parsing DDL."""

    name: str
    notnull: bool


@dataclass(frozen=True)
class SQLiteColumnShape(TypedRow):
    """Every stored column as SQLite reads it back, generated ones included, without parsing
    DDL: two tables with equal shapes hold the same rows."""

    name: str
    sql_type: str
    notnull: bool
    pk: int
    hidden: int

    @classmethod
    def of(cls, db: sqlite3.Connection, row: type[TypedTable]) -> list[SQLiteColumnShape]:
        return cls.read(db.execute(
            'SELECT name, type AS sql_type, "notnull", pk, hidden FROM pragma_table_xinfo(?)',
            (row.declared_name,)))

    @classmethod
    def key_differs(cls, db: sqlite3.Connection, row: type[TypedTable]) -> bool:
        """Whether the stored table keys its rows by other columns than the row declares."""
        stored = tuple(item.name for item in sorted(cls.of(db, row), key=lambda item: item.pk)
                       if item.pk)
        return stored != tuple(item.wire_name for item in row._columns if item.column.primary_key)

    @classmethod
    def only_constraints_differ(cls, db: sqlite3.Connection, row: type[TypedTable]) -> bool:
        """Whether the stored table holds the declared columns under other constraints, such
        as a family CHECK that gained a member: rebuilding it carries every row, and SQLite
        checks each against the declared constraints, so a row the declaration refuses fails
        the carry."""
        stored = {item.name: item.sql for item in row.stored_objects(db)}.get(row.declared_name)
        declared = row.schema_objects()[row.declared_name]
        if stored in (None, declared):
            return False
        with closing(SQLiteFile.writer(":memory:")) as scratch:
            scratch.execute(declared)
            return cls.of(db, row) == cls.of(scratch, row)


@dataclass(frozen=True)
class SQLiteLiteral(TypedRow):
    """SQLite's own literal for a stored value, from its quote() function."""

    literal: str

    @classmethod
    def of(cls, value: object) -> str:
        with closing(SQLiteFile.writer(":memory:")) as db:
            [quoted] = cls.read(db.execute("SELECT quote(?) AS literal", (value,)))
            return quoted.literal


@dataclass(frozen=True)
class SQLiteTableName(TypedRow):
    """One table SQLite's catalog holds, whether or not a row declaration names it."""

    name: str

    @classmethod
    def stored(cls, db: sqlite3.Connection) -> list[SQLiteTableName]:
        """The file's own tables, newest first, so dependents drop before their parents."""
        return cls.read(db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' "
            "ORDER BY rowid DESC"
        ))

    def drop(self, db: sqlite3.Connection) -> None:
        db.execute(f"DROP TABLE {_identifier(self.name)}")


class CatalogKind(DeclaredFamily, affix="Kind"):
    """What SQLite's catalog calls an entry; each kind owns how a schema carry treats it."""

    @classmethod
    def drop(cls, db: sqlite3.Connection, name: str) -> None:
        db.execute(f"DROP {cls.declared_name.upper()} IF EXISTS {_identifier(name)}")

    @classmethod
    def derive(cls, db: sqlite3.Connection, item: SQLiteCatalogObject,
               declared: Mapping[str, str]) -> None:
        """An object that holds no rows is rebuilt from its declaration: one that differs from
        it, or that nothing declares, is dropped, and the carry creates what is declared."""
        if declared.get(item.name) != item.sql:
            cls.drop(db, item.name)

    @classmethod
    def release(cls, db: sqlite3.Connection, item: SQLiteCatalogObject) -> None:
        """An object that guards no row changes stays while a carry rewrites rows."""


class TableKind(CatalogKind):
    @classmethod
    def derive(cls, db: sqlite3.Connection, item: SQLiteCatalogObject,
               declared: Mapping[str, str]) -> None:
        """Rows are never rebuilt from a declaration: a table that differs stays, and the
        caller's schema check refuses it."""


class IndexKind(CatalogKind):
    pass


class TriggerKind(CatalogKind):
    @classmethod
    def release(cls, db: sqlite3.Connection, item: SQLiteCatalogObject) -> None:
        """A stored trigger may refuse the rows a carry deletes; the carry's rebuild
        recreates the declared ones."""
        cls.drop(db, item.name)


class ViewKind(CatalogKind):
    pass


@dataclass(frozen=True)
class SQLiteCatalogObject(TypedRow):
    """One catalog entry: SQLite's own type, name and table."""

    type: type[CatalogKind]
    name: str
    tbl_name: str
    sql: str

    def drop(self, db: sqlite3.Connection) -> None:
        self.type.drop(db, self.name)

    @classmethod
    def stored(cls, db: sqlite3.Connection) -> tuple[SQLiteCatalogObject, ...]:
        return tuple(cls.read(db.execute(
            "SELECT type,name,tbl_name,sql FROM sqlite_master "
            "WHERE sql IS NOT NULL AND name NOT LIKE 'sqlite_%' ORDER BY type,name")))

    @classmethod
    def release_guards(cls, db: sqlite3.Connection, row: builtins.type[TypedTable]) -> None:
        """Lift guards on this table and related-table guards owned by its declaration."""
        declared = row.schema_objects()
        for item in cls.stored(db):
            if item.tbl_name == row.declared_name or item.name in declared:
                item.type.release(db, item)

    @classmethod
    def carry(cls, db: sqlite3.Connection, declared: Mapping[str, str],
              compared: frozenset[str]) -> None:
        """Inside the caller's write transaction, the compared objects onto the declaration:
        each kind derives its stored objects (rebuilt, or left for the caller's check), then
        every declared object the file lacks is created from its declared SQL."""
        for item in cls.stored(db):
            if item.name in compared:
                item.type.derive(db, item, declared)
        present = {item.name for item in cls.stored(db)}
        for name, sql in declared.items():
            if name not in present:
                db.execute(sql)


@dataclass(frozen=True)
class StoreRewrite(DeclaredFamily, affix="StoreRewrite"):
    """One planned rewrite, with the original rows its rollback must retain."""

    path: Annotated[Path, PathText]

    def backup_files(self) -> tuple[Path, ...]:
        return (self.path,)


class DurableStoreRewrite(StoreRewrite):
    """At least one changing family owns original rows."""


class DerivedStoreRewrite(StoreRewrite):
    """Every changing family can regenerate its rows from retained originals."""

    def backup_files(self) -> tuple[Path, ...]:
        return ()


class SchemaRebuild:
    """A full rebuild creates derived rows through their schema's normal history pass."""

    @contextmanager
    def attached(self, db: sqlite3.Connection) -> Iterator[SchemaRebuild]:
        yield self

    def rebuild(
        self, schema: type[DerivedTables], db: sqlite3.Connection,
        rows: tuple[type[TypedTable], ...],
    ) -> None:
        schema.drop_rows(db, rows)
        schema.create_tables(db, rows)
        schema.rebuild_rows(db, rows)


FULL_SCHEMA_REBUILD = SchemaRebuild()


@dataclass(frozen=True)
class PracticeRebuild(SchemaRebuild):
    """The practice file stays read-only through the live reconcile's transaction."""

    path: Path
    database: ClassVar[str] = __qualname__

    @contextmanager
    def attached(self, db: sqlite3.Connection) -> Iterator[AttachedPracticeRebuild]:
        db.execute(f'ATTACH DATABASE ? AS "{self.database}"',
                   (self.path.resolve().as_uri() + "?mode=ro",))
        try:
            yield AttachedPracticeRebuild(SQLiteDatabase.named(db, self.database), db)
        finally:
            db.execute(f'DETACH DATABASE "{self.database}"')


@dataclass(frozen=True)
class AttachedPracticeRebuild(SchemaRebuild):
    source: SQLiteDatabase
    destination: sqlite3.Connection

    def retain_referenced_rows(self, schema: type[TableSchema]) -> int:
        """Expand this attachment through its file's declared dependency groups."""
        return schema.retain_referenced_rows(self)

    def retain_rows(
        self, row: type[TypedTable], *,
        where: str = "1", parameters: tuple[object, ...] = (),
    ) -> int:
        """Copy original writable SQL values through this active source attachment.

        This is a row primitive, not a complete-store preservation certificate.
        The caller owns destination freshness, guard/loading lifetime, semantic
        dependencies and producer metadata. No stored JSON is reconstructed.
        """
        return self._retain_selection(
            row, f"FROM {self.source.qualified(row.declared_name)} AS {_identifier(row.declared_name)}",
            where=where, parameters=parameters,
        )

    def retain_keys(
        self, row: type[TypedTable], keys: Sequence[Mapping[str, object]],
    ) -> int:
        """The declared indexed-key query supplies raw selected rows, not re-encoded records."""
        return sum(self._retain_selection(
            row, requested.join, prefix=f"WITH {requested.values}",
            parameters=requested.bindings,
        ) for requested in row.requested_keys(
            self.destination, keys, table_source=self.source,
        ))

    def retain_sequences(self) -> None:
        """Copy SQLite's original high-water marks once, including empty selections.

        Allocation belongs to SQLite metadata, not membership in a row-insertion
        capability. Only tables present in the selected file's schema participate.
        """
        if not SQLiteSchemaObject.read(self.destination.execute(
            f"SELECT original.name,original.sql FROM {self.source.qualified('sqlite_master')} original "
            "JOIN main.sqlite_master retained ON retained.name=original.name "
            "WHERE original.name='sqlite_sequence' "
            "AND original.type='table' AND retained.type='table'",
        )):
            return
        source = self.source.qualified("sqlite_sequence")
        self.destination.execute(
            "INSERT INTO main.sqlite_sequence(name,seq) "
            f"SELECT original_sequence.name,original_sequence.seq FROM {source} original_sequence "
            "JOIN main.sqlite_master retained_table ON retained_table.name=original_sequence.name "
            "AND retained_table.type='table' "
            "WHERE NOT EXISTS(SELECT 1 FROM main.sqlite_sequence retained_sequence "
            "WHERE retained_sequence.name=original_sequence.name)",
        )
        self.destination.execute(
            "UPDATE main.sqlite_sequence AS retained_sequence "
            f"SET seq=(SELECT seq FROM {source} original_sequence "
            "WHERE original_sequence.name=retained_sequence.name) "
            f"WHERE EXISTS(SELECT 1 FROM {source} original_sequence "
            "WHERE original_sequence.name=retained_sequence.name "
            "AND retained_sequence.seq<original_sequence.seq)",
        )

    def require_schema(self, schema: type[TableSchema]) -> None:
        """An unknown source column or trigger is not permission to silently discard it."""
        stored = SQLiteSchemaObject.read(self.destination.execute(
            f"SELECT name,sql FROM {self.source.qualified('sqlite_master')} "
            "WHERE sql IS NOT NULL AND name NOT LIKE 'sqlite_%'",
        ))
        differences = SQLiteSchemaObject.differences(stored, schema.declared_schema())
        if differences:
            raise schema.schema_error("Retained source schema differs: " + " | ".join(
                str(difference) for difference in differences))

    def _retain_selection(
        self, row: type[TypedTable], source: str, *, where: str = "1",
        parameters: tuple[object, ...] = (), prefix: str = "",
    ) -> int:
        keys = tuple(item.name for item in row.retention_key_fields)
        fields = tuple(item.name for item in row._writable_fields())
        retained_alias = _identifier(row.declared_name + "_retained")
        retained = " AND ".join(
            f"{retained_alias}.{row._column_list((key,))} IS {row.qualified(key)}" for key in keys
        )
        table = _identifier(row.declared_name)
        before = self.destination.total_changes
        self.destination.execute(
            f"{prefix} INSERT INTO main.{table} ({row._column_list(fields)}) "
            f"SELECT {row.qualified(*fields)} {source} "
            f"WHERE ({row._sql(where)}) AND NOT EXISTS "
            f"(SELECT 1 FROM main.{table} AS {retained_alias} WHERE {retained})",
            parameters,
        )
        # Cursor.rowcount is -1 for WITH-prefixed INSERTs. The connection owns
        # completed changes regardless of which selection grammar supplied them.
        return self.destination.total_changes - before

    def rebuild(
        self, schema: type[DerivedTables], db: sqlite3.Connection,
        rows: tuple[type[TypedTable], ...],
    ) -> None:
        projections = tuple(row for row in schema.projection_rows() if row in rows)
        if not ProjectionProducer.matches(db, projections, table_source=self.source):
            raise RelationViolationError("Practice projection producers differ from this runtime")
        through = max((row.practice_sequence(db, self.source)
                       for row in schema.projection_rows()), default=0)
        schema.drop_rows(db, rows)
        schema.create_tables(db, rows)
        for row in projections:
            db.execute(f'INSERT INTO "{row.declared_name}" '
                       f'SELECT * FROM {self.source.qualified(row.declared_name)}')
        schema.replay(db, rows, after=through)


class Practice(SubclassUnion, affix=""):
    """The CLI's decoded choice of a practice root for this reconciliation."""

    def rebuild_for(self, owner: type[ReconciledFile], path: Path) -> SchemaRebuild:
        return FULL_SCHEMA_REBUILD


@dataclass(frozen=True)
class NoPractice(NullMember, Practice):
    """Rebuild from this file's own history."""


@dataclass(frozen=True)
class PracticeRoot(SingleFieldValue, Practice):
    root: Annotated[Path, PathText]

    def rebuild_for(self, owner: type[ReconciledFile], path: Path) -> SchemaRebuild:
        return owner.practice_rebuild(path, self.root)


class SchemaChange(ABC):
    """Who may change a stored schema: the reconcile asks before it writes, and an opening
    asks what to do with a stored schema that differs."""

    @abstractmethod
    def require(self) -> None: ...

    @abstractmethod
    def opened(self, schema: type[TableSchema], db: sqlite3.Connection) -> None:
        """An opening of a file that has a stored schema."""


@dataclass(frozen=True)
class HeldBusFile(SchemaChange):
    """A bus file every runtime on the root opens: only the installer's carry changes its
    schema, in the process holding the root's maintenance, so a newer runtime opening the
    live bus refuses instead of moving it under the running owners (install 53, 2026-10-22),
    and no opening rewrites a file outside the carry's backup."""

    carry_verb: ClassVar[str] = "reconcile-stores"

    owner: type[RootFile]
    path: Path

    def opened(self, schema: type[TableSchema], db: sqlite3.Connection) -> None:
        schema.require_declared(
            db, f"{self.path} differs from {schema.__name__}; "
                f"agent-comms {self.carry_verb} carries it")

    def require(self) -> None:
        barrier = MaintenanceBarrier(RegistryFile.path_in(self.owner.bus_root(self.path)))
        # Only the holder clears a hold, so a nonce this process holds cannot go stale while
        # it reads; the witness alone answers without the wire lock.
        barrier.current_unlocked().require_held_by(
            MaintenanceHolder.current(), f"Changing the schema of {self.path}")


class WriterOwnedFile(SchemaChange):
    """A writer-owned file follows its writer's schema without an installation carry.

    Private bridge journals have one writer; derived stores use schema-specific
    filenames and rebuild their rows from another authority.
    """

    def require(self) -> None:
        """The owning writer may rebuild this schema."""

    def opened(self, schema: type[TableSchema], db: sqlite3.Connection) -> None:
        """The writer is this file's carry."""
        schema.reconcile_schema(db, self)


class SchemaRevision(ABC):
    """One schema state of one database, which decides whether a verified schema is remembered."""

    @classmethod
    def read(cls, db: sqlite3.Connection) -> SchemaRevision:
        # The main database is always database_list's first row; an in-memory one has no path.
        path = db.execute("PRAGMA database_list").fetchone()[2]
        if not path:
            return UnfiledSchema()
        info = os.stat(path)
        return FiledSchema(info.st_dev, info.st_ino, db.execute("PRAGMA schema_version").fetchone()[0])

    @abstractmethod
    def verified(self, schema: type[TableSchema], sharing: tuple[type[TypedTable], ...]) -> bool: ...

    @abstractmethod
    def remember(self, schema: type[TableSchema], sharing: tuple[type[TypedTable], ...]) -> None: ...


@dataclass(frozen=True, slots=True)
class FiledSchema(SchemaRevision):
    """A file's schema state: SQLite raises schema_version on every schema change, and a
    replaced file is another inode, so an equal file and version stays verified."""

    device: int
    inode: int
    version: int

    verified_schemas: ClassVar[set[tuple[type[TableSchema], tuple[type[TypedTable], ...], FiledSchema]]] = set()

    def verified(self, schema: type[TableSchema], sharing: tuple[type[TypedTable], ...]) -> bool:
        return (schema, sharing, self) in self.verified_schemas

    def remember(self, schema: type[TableSchema], sharing: tuple[type[TypedTable], ...]) -> None:
        self.verified_schemas.add((schema, sharing, self))


class UnfiledSchema(SchemaRevision):
    """An in-memory database has no file identity to remember, so every read compares again."""

    def verified(self, schema: type[TableSchema], sharing: tuple[type[TypedTable], ...]) -> bool:
        return False

    def remember(self, schema: type[TableSchema], sharing: tuple[type[TypedTable], ...]) -> None:
        """Nothing outlives an in-memory database's connection."""


class TableSchema(ABC):
    """The tables of one SQLite file, and the one reader of the SQL SQLite stored for them.

    The file's schema is derived from its member rows' declarations. Whether a stored
    schema that differs is rebuilt or refused is the file's parent: DerivedTables or
    DurableTables. A marker class every table of a file inherits names its members;
    a store names its rows' marker.
    """

    __slots__ = ()
    schema_error: ClassVar[type[Exception]] = RelationViolationError

    @classmethod
    def schema_rows(cls) -> tuple[type[TypedTable], ...]:
        return tuple(TypedTable.members_with(cls))

    @classmethod
    def retain_referenced_rows(
        cls, original: AttachedPracticeRebuild,
    ) -> int:
        """One declared dependency expansion, including owners' required groups.

        Undeclared natural-key, serialized and cross-store dependencies remain
        open; a zero contribution is not a certificate that they do not exist.
        """
        rows = cls.schema_rows()
        return sum(reference.retain_parents(row, original)
                   for row in rows for reference in row.foreign_keys()) + sum(
            row.retain_required_rows(original, cls) for row in rows
        )

    @classmethod
    def retain_referencing_rows(
        cls, original: AttachedPracticeRebuild, parent: type[TypedTable],
    ) -> int:
        """Inverse declared edges for an owner that requires its complete child group."""
        return sum(reference.retain_children(row, original)
                   for row in cls.schema_rows() for reference in row.foreign_keys()
                   if reference.target is parent)

    @classmethod
    def declares_schema(cls) -> bool:
        """Whether this class names a file's tables, not only a parent of such classes."""
        return True

    @classmethod
    def schema_members(cls) -> tuple[type[TableSchema], ...]:
        """Every descendant that declares a schema, parents of stores passed through."""
        descendants = (kind for child in cls.__subclasses__()
                       for kind in (child, *child.schema_members()))
        return tuple(dict.fromkeys(kind for kind in descendants if kind.declares_schema()))

    @classmethod
    def declared_schema(cls) -> dict[str, str]:
        return {name: sql for row in cls.schema_rows() for name, sql in row.schema_objects().items()}

    @classmethod
    def stored_schema(
        cls, db: sqlite3.Connection, sharing: tuple[type[TypedTable], ...] = (),
    ) -> list[SQLiteSchemaObject]:
        """The objects this file's kind compares: by default every object the file owns.

        SQLite's own sqlite_sequence for AUTOINCREMENT is not one. A file kind with a
        different scope overrides this read and nothing else. ``sharing`` names the rows
        of the other families composed into the same file: what they declare on this
        schema's tables is theirs, not a stray.
        """
        return SQLiteSchemaObject.read(db.execute(
            "SELECT name,sql FROM sqlite_master "
            "WHERE sql IS NOT NULL AND name NOT LIKE 'sqlite_%'"))

    @classmethod
    def stored_tables(cls, db: sqlite3.Connection) -> list[SQLiteTableName]:
        """The physical tables this schema owns, dependents before their sources."""
        return SQLiteTableName.stored(db)

    @classmethod
    def schema_differences(
        cls, db: sqlite3.Connection, sharing: tuple[type[TypedTable], ...] = (),
    ) -> tuple[SQLiteSchemaDifference, ...]:
        return SQLiteSchemaObject.differences(cls.stored_schema(db, sharing), cls.declared_schema())

    @classmethod
    def schema_differs(
        cls, db: sqlite3.Connection, sharing: tuple[type[TypedTable], ...] = (),
    ) -> bool:
        return bool(cls.schema_differences(db, sharing))

    @classmethod
    def require_declared(
        cls, db: sqlite3.Connection, subject: str,
        sharing: tuple[type[TypedTable], ...] = (),
    ) -> None:
        """Refuse a stored schema that differs, naming every object whose stored SQL differs.

        A file and schema version already found equal stay equal, so readers compare the stored
        SQL once per schema change instead of on every read (0.44 ms a coordinator read, 4% of
        the resident worker's pool samples, 2026-10-30)."""
        revision = SchemaRevision.read(db)
        if revision.verified(cls, sharing):
            return
        if cls.schema_differs(db, sharing):
            raise cls.schema_error(
                f"{subject}: " + " | ".join(map(str, cls.schema_differences(db, sharing))))
        revision.remember(cls, sharing)

    @classmethod
    def changed_families(
        cls, db: sqlite3.Connection, sharing: tuple[type[TypedTable], ...] = (),
    ) -> Iterator[type[TableSchema]]:
        if cls.schema_differs(db, sharing):
            yield cls

    @classmethod
    def backup_rewrite(cls, rewrite: StoreRewrite) -> StoreRewrite:
        return DurableStoreRewrite(rewrite.path)

    @classmethod
    def reconcile_plan(cls, db: sqlite3.Connection, path: Path) -> tuple[StoreRewrite, ...]:
        families = tuple(cls.changed_families(db))
        if not families:
            return ()
        rewrite: StoreRewrite = DerivedStoreRewrite(path)
        for family in families:
            rewrite = family.backup_rewrite(rewrite)
        return (rewrite,)

    @classmethod
    def require_schema(
        cls, db: sqlite3.Connection, sharing: tuple[type[TypedTable], ...] = (),
    ) -> None:
        """Readers use only the declared schema, whichever kind of file this is."""
        cls.require_declared(db, f"{cls.__name__} differs from its declaration", sharing)

    @classmethod
    def require_installed(cls, db: sqlite3.Connection) -> None:
        """Installed durable families require their declaration and enforced relations."""
        cls.require_schema(db)
        if SQLiteForeignKeys.read(db.execute("PRAGMA foreign_keys")) != [SQLiteForeignKeys(True)]:
            raise cls.schema_error(f"{cls.__name__} foreign-key enforcement is disabled")

    @classmethod
    def require_readable(cls, db: sqlite3.Connection) -> None:
        """Every stored row must decode through its target declaration before cutover."""
        for row in cls.schema_rows():
            row.require_decodable_rows(db)

    @classmethod
    def require_related_rows(cls, db: sqlite3.Connection) -> None:
        """Reject stored references without changing their original rows."""
        with closing(SQLiteForeignKeyViolation.iterate(
            db.execute('SELECT "table", parent, fkid FROM pragma_foreign_key_check()'),
        )) as violations:
            for violation in violations:
                raise cls.schema_error(
                    f"{cls.__name__} foreign-key violation: table={violation.table}, "
                            f"parent={violation.parent}, fkid={violation.fkid}"
                )

    @classmethod
    @contextmanager
    def loading_rows(cls, db: sqlite3.Connection) -> Iterator[None]:
        """Load a fresh declared schema in one transaction, preserving sealed values.

        Every table exists before loading starts; guards are installed only after
        all selected rows have loaded. Required children and producer metadata
        remain the selector's obligation, not something FK validity proves.
        """
        with SQLiteForeignKeys.relations_suspended(db), SQLiteFile.write_transaction(db):
            with ExitStack() as loading:
                for row in cls.schema_rows():
                    loading.enter_context(row.loading(db))
                yield
            cls.require_related_rows(db)

    @classmethod
    def create_schema(cls, db: sqlite3.Connection) -> None:
        cls.create_tables(db, cls.schema_rows())

    @classmethod
    def create_tables(cls, db: sqlite3.Connection, rows: tuple[type[TypedTable], ...]) -> None:
        for row in rows:
            row.create(db)

    @classmethod
    def derive_schema(
        cls, db: sqlite3.Connection, sharing: tuple[type[TypedTable], ...] = (),
    ) -> None:
        """Inside the caller's write transaction, the stored schema onto the declaration
        wherever the declaration says how: declared earlier table names, dropped
        fields, missing nullable or defaulted fields, an index, trigger or view rebuilt from its SQL, or a missing object.
        Other table differences are refused with the rows untouched."""
        for row in cls.schema_rows():
            row.take_previous_name(db)
            StoredColumnCarry.carry_columns(row, db)
            if SQLiteColumnShape.only_constraints_differ(db, row):
                try:
                    row.rebuild(db)
                except (sqlite3.Error, ValueError, TypeError, OSError) as carry_error:
                    raise type(carry_error)(
                        f"carry rebuild failed on {row.declared_name}: {carry_error}"
                    ) from carry_error
        SQLiteCatalogObject.carry(db, cls.declared_schema(),
                                  frozenset(item.name for item in cls.stored_schema(db, sharing)))
        cls.require_schema(db, sharing)

    @classmethod
    def reconcile_schema(
        cls, db: sqlite3.Connection, change: SchemaChange,
        *, rebuild: SchemaRebuild = FULL_SCHEMA_REBUILD,
    ) -> tuple[SQLiteSchemaDifference, ...]:
        """The carry of a stored schema that differs from the declaration, in a write
        transaction of its own and only where ``change`` allows; the differences it carried,
        none when the file already matched."""
        if not cls.schema_differs(db):
            return ()
        differences = cls.schema_differences(db)
        change.require()
        with SQLiteForeignKeys.relations_suspended(db):
            with rebuild.attached(db) as attached, SQLiteFile.write_transaction(db):
                cls.carry_schema(db, rebuild=attached)
                cls.require_related_rows(db)
        return differences

    @classmethod
    def install_schema(cls, db: sqlite3.Connection, change: SchemaChange) -> None:
        """Every writer's opening: a file with no stored schema gets its declaration, and
        ``change`` answers one that has a schema. The first read also attaches an existing
        WAL, and an opening that finds its schema takes no write lock.

        A file and schema version already found equal to the declaration has its schema, so
        only an opening that has not found that reads the catalog to ask whether one is there:
        that read decoded every stored object of every coordinator opening to answer yes
        (0.6 of the 2.1 ms an opening costs, 2026-11-14)."""
        if not SchemaRevision.read(db).verified(cls, ()) and not cls.stored_schema(db):
            with SQLiteFile.write_transaction(db):
                if not cls.stored_schema(db):
                    cls.create_schema(db)
        change.opened(cls, db)

    @classmethod
    @abstractmethod
    def carry_schema(
        cls, db: sqlite3.Connection, sharing: tuple[type[TypedTable], ...] = (),
        *, rebuild: SchemaRebuild = FULL_SCHEMA_REBUILD,
    ) -> None:
        """Inside the reconcile's transaction: this kind of file's way onto its declaration."""


class ComposedSchemas:
    """One file derives its rows and carry policy from its nominal schema parents.

    Each family keeps its own carry policy, and judges strays on its tables against
    every row the file composes: an object a sibling family declares is not a stray."""

    @classmethod
    def schema_families(cls) -> tuple[type[TableSchema], ...]:
        return tuple(family for family in cls.__bases__ if issubclass(family, TableSchema))

    @classmethod
    def schema_rows(cls) -> tuple[type[TypedTable], ...]:
        return tuple(dict.fromkeys(
            row for family in cls.schema_families() for row in family.schema_rows()
        ))

    @classmethod
    def schema_differs(
        cls, db: sqlite3.Connection, sharing: tuple[type[TypedTable], ...] = (),
    ) -> bool:
        return any(cls.changed_families(db, sharing))

    @classmethod
    def schema_differences(
        cls, db: sqlite3.Connection, sharing: tuple[type[TypedTable], ...] = (),
    ) -> tuple[SQLiteSchemaDifference, ...]:
        rows = (*cls.schema_rows(), *sharing)
        return tuple(difference for family in cls.changed_families(db, sharing)
                     for difference in family.schema_differences(db, rows))

    @classmethod
    def changed_families(
        cls, db: sqlite3.Connection, sharing: tuple[type[TypedTable], ...] = (),
    ) -> Iterator[type[TableSchema]]:
        rows = (*cls.schema_rows(), *sharing)
        for family in cls.schema_families():
            yield from family.changed_families(db, rows)

    @classmethod
    def create_tables(cls, db: sqlite3.Connection, rows: tuple[type[TypedTable], ...]) -> None:
        for family in cls.schema_families():
            family.create_tables(db, tuple(row for row in family.schema_rows() if row in rows))

    @classmethod
    def carry_schema(
        cls, db: sqlite3.Connection, sharing: tuple[type[TypedTable], ...] = (),
        *, rebuild: SchemaRebuild = FULL_SCHEMA_REBUILD,
    ) -> None:
        rows = (*cls.schema_rows(), *sharing)
        for family in cls.changed_families(db, sharing):
            family.carry_schema(db, rows, rebuild=rebuild)


class RowMutation(Enum):
    """SQLite's destructive row events own their immutable-history guards."""

    INSERT = "INSERT"
    UPDATE = "UPDATE"
    DELETE = "DELETE"

    def abort_trigger(
        self, row: type[TypedTable], *, columns: tuple[str, ...] = (), when: str = "",
        message: str = "Rows are immutable", after: bool = False, suffix: str = "",
    ) -> SQLiteSchemaObject:
        suffix = ("_" + "_".join(columns) if columns else "") + suffix
        timing = "AFTER" if after else "BEFORE"
        name = f"{row.declared_name}_{self.value.lower()}{suffix}_{timing.lower()}_abort"
        selected = " OF " + row._column_list(columns) if columns else ""
        condition = " WHEN " + row._sql(when) if when else ""
        return SQLiteSchemaObject(
            name,
            f'CREATE TRIGGER "{name}" {timing} {self.value}{selected} ON "{row.declared_name}"'
            f"{condition} BEGIN SELECT RAISE(ABORT, '{message}'); END",
        )


class MutationCapability(ABC):
    """Each MRO declaration contributes guards; siblings never override one another."""

    @classmethod
    @abstractmethod
    def mutation_guards(cls, row: type[TypedTable]) -> tuple[SQLiteSchemaObject, ...]: ...


class NoUpdate(MutationCapability):
    @classmethod
    def mutation_guards(cls, row: type[TypedTable]) -> tuple[SQLiteSchemaObject, ...]:
        return (RowMutation.UPDATE.abort_trigger(row, message="Rows cannot be updated"),)


class NoDelete(MutationCapability):
    @classmethod
    def mutation_guards(cls, row: type[TypedTable]) -> tuple[SQLiteSchemaObject, ...]:
        return (RowMutation.DELETE.abort_trigger(row, message="Rows cannot be deleted"),)


@dataclass(frozen=True)
class ColumnGuard:
    """A predicate on an UPDATE's selected columns, not another SQL trigger template."""

    columns: tuple[str, ...]
    condition: str = "1"

    def trigger(self, row: type[TypedTable]) -> SQLiteSchemaObject:
        return RowMutation.UPDATE.abort_trigger(
            row, columns=self.columns, when=self.condition, message="Column change is refused")


class GuardedColumns(MutationCapability):
    column_guards: ClassVar[tuple[ColumnGuard, ...]] = ()

    @classmethod
    def mutation_guards(cls, row: type[TypedTable]) -> tuple[SQLiteSchemaObject, ...]:
        return tuple(guard.trigger(row) for guard in row.column_guards)


class FrozenColumns(MutationCapability):
    @classmethod
    def immutable_columns(cls, row: type[TypedTable]) -> tuple[_Field, ...]:
        return tuple(
            immutable for field in row._columns
            for immutable in field.column.immutable_fields(field)
        )

    @classmethod
    def mutation_guards(cls, row: type[TypedTable]) -> tuple[SQLiteSchemaObject, ...]:
        columns = cls.immutable_columns(row)
        if not columns:
            return ()
        condition = " OR ".join(
            f'NEW."{column.wire_name}" IS NOT OLD."{column.wire_name}"' for column in columns)
        return (RowMutation.UPDATE.abort_trigger(
            row, when=condition, suffix="_frozen", message="Column values are immutable"),)


class OneWayColumn(MutationCapability):
    """Every update consumes one declared old-to-new column transition."""

    transition_column: ClassVar[str]
    transition_from: ClassVar[int]
    transition_to: ClassVar[int]

    @classmethod
    def mutation_guards(cls, row: type[TypedTable]) -> tuple[SQLiteSchemaObject, ...]:
        column = row._column_list((row.transition_column,))
        condition = (f"OLD.{column} IS NOT {row.transition_from} "
                     f"OR NEW.{column} IS NOT {row.transition_to}")
        return (RowMutation.UPDATE.abort_trigger(
            row, when=condition, suffix="_one_way", message="Column transition is one-way"),)


class InitialOneWayColumn(OneWayColumn):
    @classmethod
    def mutation_guards(cls, row: type[TypedTable]) -> tuple[SQLiteSchemaObject, ...]:
        column = row._column_list((row.transition_column,))
        return (RowMutation.INSERT.abort_trigger(
            row, when=f"NEW.{column} IS NOT {row.transition_from}", suffix="_initial_value",
            message="Initial value must precede its transition"),)


class IncrementingColumn(MutationCapability):
    revision_column: ClassVar[str] = "revision"

    @classmethod
    def mutation_guards(cls, row: type[TypedTable]) -> tuple[SQLiteSchemaObject, ...]:
        column = row._column_list((row.revision_column,))
        return (RowMutation.UPDATE.abort_trigger(
            row, when=f"NEW.{column} != OLD.{column} + 1", suffix="_revision",
            message="Revision must advance once"),)


@dataclass(frozen=True)
class ColumnOrder(ABC):
    columns: tuple[str, ...]

    @property
    @abstractmethod
    def comparison(self) -> str: ...

    @property
    @abstractmethod
    def suffix(self) -> str: ...

    def violation(self, previous: str, following: str) -> str:
        return f"{following} IS NULL OR {following} {self.comparison} {previous}"

    def trigger(self, row: type[TypedTable]) -> SQLiteSchemaObject:
        conditions = (
            f"({field.reference('OLD')} IS NOT NULL AND "
            f"({self.violation(field.reference('OLD'), field.reference('NEW'))}))"
            for field in row._fields_named(self.columns))
        return RowMutation.UPDATE.abort_trigger(
            row, when=" OR ".join(conditions), suffix=self.suffix,
            message="Column ordering is monotone")


class NonDecreasing(ColumnOrder):
    comparison = "<"
    suffix = "_increasing"


class NonIncreasing(ColumnOrder):
    comparison = ">"
    suffix = "_decreasing"


class NonDecreasingWhenPresent(NonDecreasing):
    suffix = "_present_increasing"

    def violation(self, previous: str, following: str) -> str:
        return f"{following} IS NOT NULL AND {following} {self.comparison} {previous}"


class MonotoneColumns(MutationCapability):
    column_orders: ClassVar[tuple[ColumnOrder, ...]]

    @classmethod
    def mutation_guards(cls, row: type[TypedTable]) -> tuple[SQLiteSchemaObject, ...]:
        return tuple(order.trigger(row) for order in row.column_orders)


class MonotoneRevisioned(IncrementingColumn, MonotoneColumns):
    """A table whose revision advances by one and whose declared columns are monotone."""


class AccumulatingBits(MutationCapability):
    accumulating_columns: ClassVar[tuple[str, ...]]

    @classmethod
    def mutation_guards(cls, row: type[TypedTable]) -> tuple[SQLiteSchemaObject, ...]:
        conditions = (
            f'((NEW."{field.wire_name}" | OLD."{field.wire_name}") != NEW."{field.wire_name}")'
            for field in row._fields_named(row.accumulating_columns))
        return (RowMutation.UPDATE.abort_trigger(
            row, when=" OR ".join(conditions), suffix="_accumulating",
            message="Observed bits cannot be erased"),)


class WriteOnceColumns(MutationCapability):
    write_once_columns: ClassVar[tuple[str, ...]]

    @classmethod
    def mutation_guards(cls, row: type[TypedTable]) -> tuple[SQLiteSchemaObject, ...]:
        condition = " OR ".join(
            f"({field.reference('OLD')} IS NOT NULL AND "
            f"{field.reference('NEW')} IS NOT {field.reference('OLD')})"
            for field in row._fields_named(row.write_once_columns))
        return (RowMutation.UPDATE.abort_trigger(
            row, when=condition, suffix="_write_once", message="Recorded values are immutable"),)


class RequiredUpdateColumns(MutationCapability):
    required_update_columns: ClassVar[tuple[str, ...]]

    @classmethod
    def mutation_guards(cls, row: type[TypedTable]) -> tuple[SQLiteSchemaObject, ...]:
        condition = " OR ".join(f"{field.reference('NEW')} IS NULL"
                                for field in row._fields_named(row.required_update_columns))
        return (RowMutation.UPDATE.abort_trigger(
            row, when=condition, suffix="_present", message="Update requires recorded references"),)


class FinalizedColumn(MutationCapability):
    finalized_column: ClassVar[str]

    @classmethod
    def mutation_guards(cls, row: type[TypedTable]) -> tuple[SQLiteSchemaObject, ...]:
        (field,) = row._fields_named((row.finalized_column,))
        return (RowMutation.UPDATE.abort_trigger(
            row, when=f"{field.reference('OLD')} IS NOT NULL", suffix="_recorded",
            message="Recorded row cannot be changed"),)


class StableReferenceColumns(MutationCapability):
    reference_column: ClassVar[str]
    stable_reference_columns: ClassVar[tuple[str, ...]]

    @classmethod
    def mutation_guards(cls, row: type[TypedTable]) -> tuple[SQLiteSchemaObject, ...]:
        (reference,) = row._fields_named((row.reference_column,))
        changes = " OR ".join(
            f"{field.reference('NEW')} IS NOT {field.reference('OLD')}"
            for field in row._fields_named(row.stable_reference_columns))
        return (RowMutation.UPDATE.abort_trigger(
            row, when=(f"{reference.reference('NEW')} IS {reference.reference('OLD')} "
                       f"AND ({changes})"),
            suffix="_reference", message="Values require a new reference"),)


class RequiredColumn(MutationCapability):
    dependent_column: ClassVar[str]
    required_column: ClassVar[str]

    @classmethod
    def mutation_guards(cls, row: type[TypedTable]) -> tuple[SQLiteSchemaObject, ...]:
        dependent, required = row._fields_named((row.dependent_column, row.required_column))
        return (RowMutation.UPDATE.abort_trigger(
            row, when=f"{dependent.reference('NEW')} IS NOT NULL AND "
            f"{required.reference('NEW')} IS NULL", suffix="_required",
            message="Dependent value requires its original reference"),)


class FirstValueState(MutationCapability):
    initial_value_column: ClassVar[str]
    initial_value_state: ClassVar[type[LifecycleState]]

    @classmethod
    def mutation_guards(cls, row: type[TypedTable]) -> tuple[SQLiteSchemaObject, ...]:
        (value,) = row._fields_named((row.initial_value_column,))
        (lifecycle,) = row._fields_named(("lifecycle",))
        names = ",".join(sql_literal(state.declared_name) for state in
                         lifecycle.lifecycle_family.members_with(row.initial_value_state))
        return (RowMutation.UPDATE.abort_trigger(
            row, when=f"{value.reference('OLD')} IS NULL AND {value.reference('NEW')} IS NOT NULL "
            f"AND {lifecycle.discriminator('NEW')} NOT IN ({names})", suffix="_first_value",
            message="Initial value requires its declared lifecycle"),)


class LifecycleTransitions(MutationCapability):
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


class LifecycleChanges(MutationCapability):
    @classmethod
    def mutation_guards(cls, row: type[TypedTable]) -> tuple[SQLiteSchemaObject, ...]:
        (field,) = row._fields_named(("lifecycle",))
        return (RowMutation.UPDATE.abort_trigger(
            row, when=f"{field.discriminator('OLD')} = {field.discriminator('NEW')}",
            suffix="_changed", message="Lifecycle disposition must change"),)


class FinalizedLifecycle(MutationCapability):
    @classmethod
    def mutation_guards(cls, row: type[TypedTable]) -> tuple[SQLiteSchemaObject, ...]:
        (field,) = row._fields_named(("lifecycle",))
        closed = ",".join(sql_literal(name) for name, targets in
                          field.lifecycle_family.transition_table().items() if not targets)
        return (RowMutation.UPDATE.abort_trigger(
            row, when=f"{field.discriminator('OLD')} = {field.discriminator('NEW')} AND "
            f"{field.discriminator('OLD')} IN ({closed})", suffix="_final",
            message="Final lifecycle cannot be rewritten"),)


class CounterDependent:
    """A historical counter reference blocks its owner's advance while still live."""

    counter_reference: ClassVar[ForeignKey]


class CounterAdvance(MutationCapability):
    counter_column: ClassVar[str]

    @classmethod
    def mutation_guards(cls, row: type[TypedTable]) -> tuple[SQLiteSchemaObject, ...]:
        (counter,) = row._fields_named((row.counter_column,))
        blocked = []
        for dependent in TypedTable.members_with(CounterDependent):
            reference = dependent.counter_reference
            if reference.target is not row:
                continue
            keys = " AND ".join(
                f"{source.reference('dependent')} = {target.reference('OLD')}"
                for source, target in zip(dependent._fields_named(reference.columns),
                                          row._fields_named(reference.target_columns), strict=True))
            (state,) = dependent._fields_named(("lifecycle",))
            closed = ",".join(sql_literal(name) for name, targets in
                              state.lifecycle_family.transition_table().items() if not targets)
            blocked.append(
                f"EXISTS (SELECT 1 FROM {_identifier(dependent.declared_name)} dependent "
                f"WHERE {keys} AND {state.discriminator('dependent')} NOT IN ({closed}))"
            )
        condition = (
            f"{counter.reference('NEW')} != {counter.reference('OLD')} AND ("
            + " OR ".join(
                [f"{counter.reference('NEW')} != {counter.reference('OLD')} + 1", *blocked]
            )
            + ")"
        )
        return (RowMutation.UPDATE.abort_trigger(
            row, when=condition, suffix="_counter", message="Counter advance has live dependents"),)


class GuardedUpdateMembership(MutationCapability):
    update_membership_condition: ClassVar[str]

    @classmethod
    def mutation_guards(cls, row: type[TypedTable]) -> tuple[SQLiteSchemaObject, ...]:
        return (RowMutation.UPDATE.abort_trigger(
            row, when=row.update_membership_condition, suffix="_membership",
            message="Update requires published membership"),)


class GuardedInserts(MutationCapability):
    insert_condition: ClassVar[str]

    @classmethod
    def mutation_guards(cls, row: type[TypedTable]) -> tuple[SQLiteSchemaObject, ...]:
        return (RowMutation.INSERT.abort_trigger(
            row, when=row.insert_condition, message="Insert violates row membership"),)


class GuardedRelatedInserts(MutationCapability):
    related_insert_target: ClassVar[type[TypedTable]]
    related_insert_condition: ClassVar[str]

    @classmethod
    def mutation_guards(cls, row: type[TypedTable]) -> tuple[SQLiteSchemaObject, ...]:
        return (RowMutation.INSERT.abort_trigger(
            row.related_insert_target, when=row.related_insert_condition,
            suffix=f"_related_{row.declared_name}",
            message="Insert violates related row membership"),)


class ValidatedInserts(MutationCapability):
    validator_function: ClassVar[str]

    @classmethod
    def mutation_guards(cls, row: type[TypedTable]) -> tuple[SQLiteSchemaObject, ...]:
        arguments = ", ".join(f'NEW."{field.wire_name}"' for field in row._fields if field.init)
        return (RowMutation.INSERT.abort_trigger(
            row, when=f"{row.validator_function}({arguments}) != 1", suffix="_validation",
            message="Insert fails declared validation"),)


class GuardedAfterWrites(MutationCapability):
    after_write_condition: ClassVar[str]

    @classmethod
    def mutation_guards(cls, row: type[TypedTable]) -> tuple[SQLiteSchemaObject, ...]:
        return tuple(mutation.abort_trigger(
            row, when=row.after_write_condition, after=True,
            message="Write violates related row invariants")
            for mutation in (RowMutation.INSERT, RowMutation.UPDATE))


class ImmutableRows(NoUpdate, NoDelete):
    """A row family refuses both destructive mutations."""


class GuardedImmutableRows(GuardedInserts, ImmutableRows):
    """Append-only rows whose inserts pass a declared guard and can never change or delete."""


class AppendOnlyTables(ImmutableRows, TableSchema):
    """Declared history tables reject UPDATE and DELETE, even from raw SQL."""


class SharedFileTables(TableSchema):
    """Tables that share a file with others: only their own tables and indexes compare."""

    __slots__ = ()

    @classmethod
    def stored_schema(
        cls, db: sqlite3.Connection, sharing: tuple[type[TypedTable], ...] = (),
    ) -> list[SQLiteSchemaObject]:
        return TypedTable.objects_of(db, cls.schema_rows(), sharing)

    @classmethod
    def stored_tables(cls, db: sqlite3.Connection) -> list[SQLiteTableName]:
        names = frozenset(row.declared_name for row in cls.schema_rows())
        return [table for table in super().stored_tables(db) if table.name in names]


class AllObjectsTables(TableSchema):
    """A file that declares every object it holds, SQLite's own included."""

    __slots__ = ()

    @classmethod
    def stored_schema(
        cls, db: sqlite3.Connection, sharing: tuple[type[TypedTable], ...] = (),
    ) -> list[SQLiteSchemaObject]:
        return SQLiteSchemaObject.read(db.execute(
            "SELECT name,sql FROM sqlite_master WHERE sql IS NOT NULL"))


class DerivedTables(TableSchema):
    """Rows derived from another source: their owner can recreate schema and contents."""

    __slots__ = ()

    @classmethod
    def backup_rewrite(cls, rewrite: StoreRewrite) -> StoreRewrite:
        return rewrite

    @classmethod
    def projection_rows(cls) -> tuple[type[ProducedTable], ...]:
        return tuple(row for row in cls.schema_rows() if issubclass(row, ProducedTable))

    @classmethod
    def schema_differs(
        cls, db: sqlite3.Connection, sharing: tuple[type[TypedTable], ...] = (),
    ) -> bool:
        return bool(cls.changed_rows(db, sharing))

    @classmethod
    def schema_differences(
        cls, db: sqlite3.Connection, sharing: tuple[type[TypedTable], ...] = (),
    ) -> tuple[SQLiteSchemaDifference, ...]:
        """Each changed row's SQL differences; a row whose SQL matches changed its producer."""
        return tuple(
            difference for row in cls.changed_rows(db, sharing)
            for difference in SQLiteSchemaObject.differences(
                TypedTable.objects_of(db, (row,), sharing), row.schema_objects(),
            ) or (SQLiteSchemaDifference(
                row.declared_name, "rows of an earlier producer", "rows of its producer"),))

    @classmethod
    def changed_rows(
        cls, db: sqlite3.Connection, sharing: tuple[type[TypedTable], ...] = (),
    ) -> tuple[type[TypedTable], ...]:
        """SQL or producer changes; non-produced metadata rows compare SQL only."""
        changed_producers = frozenset(
            row for row in cls.projection_rows() if not ProjectionProducer.matches(db, (row,)))
        return tuple(row for row in cls.schema_rows() if SQLiteSchemaObject.differences(
            TypedTable.objects_of(db, (row,), sharing), row.schema_objects(),
        ) or row in changed_producers)

    @classmethod
    def create_tables(cls, db: sqlite3.Connection, rows: tuple[type[TypedTable], ...]) -> None:
        super().create_tables(db, rows)
        projections = tuple(row for row in cls.projection_rows() if row in rows)
        for producer in ProjectionProducer.records_for(projections):
            producer.upsert(db)

    @classmethod
    def reset_schema(
        cls, db: sqlite3.Connection, *, rebuild: SchemaRebuild = FULL_SCHEMA_REBUILD,
    ) -> None:
        """Inside the caller's transaction: rebuild only this schema's derived tables."""
        changed = cls.changed_rows(db)
        if not changed:
            return
        rebuild.rebuild(cls, db, changed)

    @classmethod
    def drop_rows(cls, db: sqlite3.Connection, rows: tuple[type[TypedTable], ...]) -> None:
        # Unchanged children may reference a rebuilt parent: check after its rows return.
        db.execute("PRAGMA defer_foreign_keys=ON")
        for row in rows:
            row.take_previous_name(db)
        names = frozenset(row.declared_name for row in rows)
        for stored in cls.stored_tables(db):
            if stored.name in names:
                stored.drop(db)

    @classmethod
    def rebuild_rows(cls, db: sqlite3.Connection, rows: tuple[type[TypedTable], ...]) -> None:
        """Projection metadata has no original rows to rebuild."""

    @classmethod
    def replay(
        cls, db: sqlite3.Connection, rows: tuple[type[TypedTable], ...], *, after: int,
    ) -> None:
        """Projection metadata has no history of its own to replay."""

    @classmethod
    def carry_schema(
        cls, db: sqlite3.Connection, sharing: tuple[type[TypedTable], ...] = (),
        *, rebuild: SchemaRebuild = FULL_SCHEMA_REBUILD,
    ) -> None:
        cls.reset_schema(db, rebuild=rebuild)


class DurableTables(TableSchema):
    """Rows nothing else can rebuild: carry them where the declaration says how, retire only
    tables the store explicitly names, and refuse other differences."""

    __slots__ = ()
    retired_tables: ClassVar[tuple[str, ...]] = ()

    @classmethod
    def carry_schema(
        cls, db: sqlite3.Connection, sharing: tuple[type[TypedTable], ...] = (),
        *, rebuild: SchemaRebuild = FULL_SCHEMA_REBUILD,
    ) -> None:
        for table in SQLiteTableName.stored(db):
            if table.name in cls.retired_tables:
                table.drop(db)
        cls.derive_schema(db, sharing)


class ProjectionProducerTables(SharedFileTables, DerivedTables):
    """Verification metadata recreated with its projections when its schema changes."""




@dataclass(frozen=True)
class SQLiteForeignKeys(TypedRow):
    foreign_keys: bool

    @classmethod
    @contextmanager
    def relations_suspended(cls, connection: sqlite3.Connection) -> Iterator[None]:
        """Suspend relations around a transaction owner, restoring this typed setting."""
        if connection.in_transaction:
            raise sqlite3.ProgrammingError("Relations can only be suspended between transactions")
        current, = cls.read(connection.execute("PRAGMA foreign_keys"))
        connection.execute("PRAGMA foreign_keys = OFF")
        try:
            yield
        finally:
            connection.execute(f"PRAGMA foreign_keys = {int(current.foreign_keys)}")


@dataclass(frozen=True)
class SQLiteForeignKeyViolation(TypedRow):
    table: str
    parent: str
    fkid: int


@dataclass(frozen=True)
class SQLiteJournalMode(TypedRow):
    journal_mode: str

    @classmethod
    def write_ahead(cls, answer: sqlite3.Cursor) -> bool:
        """Whether a `PRAGMA journal_mode` answer, read or set, reports WAL."""
        return cls.read(answer) == [cls("wal")]


@dataclass(frozen=True)
class SQLiteUserVersion(TypedRow):
    user_version: int


class DeclaredSchemaFacts(TypedRow, FamilyMember):
    """The schema facts a row derives once from its declaration, and the one fact the
    whole family shares. Follows ``DeclaredFamily`` in a row's bases, so every row
    declaration reaches ``__init_subclass__`` here."""

    indexes: ClassVar[tuple[Index, ...]] = ()

    @classmethod
    @abstractmethod
    def _table_sql(
        cls, *, if_not_exists: bool = False, columns: tuple[str, ...] = (),
        required: frozenset[str] = frozenset(),
    ) -> str: ...

    @classmethod
    @abstractmethod
    def triggers(cls, *, if_not_exists: bool = False) -> dict[str, str]: ...

    @classmethod
    def _fields_named(cls, names: tuple[str, ...]) -> tuple[_Field, ...]:
        """Resolve declared columns, generated ones included, by their declared names."""
        declared = {item.name: item for item in cls._columns}
        if unknown := set(names).difference(declared):
            raise ValueError(f"Unknown columns for {cls.__name__}: {sorted(unknown)}")
        return tuple(declared[name] for name in names)

    @classmethod
    def _column_list(cls, names: tuple[str, ...]) -> str:
        if not names:
            raise ValueError(f"Empty column list for {cls.declared_name}")
        return ", ".join(_identifier(item.wire_name) for item in cls._fields_named(names))

    @classmethod
    def _sql(cls, expression: str) -> str:
        """Durable files compare their stored DDL text with this rendering, so a change
        here is a schema change every retained root would need carried."""
        for item in cls._columns:
            expression = expression.replace("{" + item.name + "}", item.wire_name)
        return expression

    @ClassFact
    @staticmethod
    def _schema_variants(cls: type[DeclaredSchemaFacts]) -> dict[bool, dict[str, str]]:
        """Each built variant of the declared SQL, held while the declarations it read stand."""
        return {}

    @classmethod
    def schema_objects(cls, *, if_not_exists: bool = False) -> dict[str, str]:
        """The table's declared SQL: a function of its class and of the families its columns
        choose from (CHECK ... IN lists every member), built once per declaration generation.
        Every snapshot compares the stored schema against it."""
        variants = cls._schema_variants
        if if_not_exists not in variants:
            variants[if_not_exists] = cls._built_schema(if_not_exists=if_not_exists)
        return variants[if_not_exists]

    @classmethod
    def _built_schema(cls, *, if_not_exists: bool) -> dict[str, str]:
        statements = {cls.declared_name: cls._table_sql(if_not_exists=if_not_exists)}
        indexes = cls.indexes + tuple(
            Index((item.name,)) for item in cls._columns if item.column.index
        )
        for index in indexes:
            if index.name(cls) in statements:
                raise TypeError(f"{cls.__name__} declares two indexes named {index.name(cls)}")
            statements[index.name(cls)] = index.sql(cls, if_not_exists=if_not_exists)
        statements.update(cls.triggers(if_not_exists=if_not_exists))
        return statements

    @ClassFact
    @staticmethod
    def _columns(cls: type[DeclaredSchemaFacts]) -> tuple[_Field, ...]:
        """Every stored column: the record's fields, each generated column after the field
        declared before it."""
        fields = cls._fields
        if any(not item.column.writable for item in fields):
            raise TypeError(
                f"{cls.__name__} must declare generated columns as ClassVar[Generated]")
        names = {item.name for item in fields}
        following: dict[str, list[_Field]] = {}
        for owner in cls.__mro__:
            declared = tuple(
                annotationlib.get_annotations(owner, format=annotationlib.Format.STRING))
            for position, name in enumerate(declared):
                match vars(owner).get(name):
                    case Generated() as declaration:
                        match [before for before in declared[:position] if before in names]:
                            case [*_, anchor]:
                                following.setdefault(anchor, []).append(
                                    declaration.table_column(name))
                            case []:
                                raise TypeError(f"{cls.__name__}.{name} follows no record field")
        return tuple(column for item in fields for column in (item, *following.get(item.name, ())))

    @ClassFact
    @staticmethod
    def schema_names(cls: type[DeclaredSchemaFacts]) -> frozenset[str]:
        """Every object this row declares, by name; overrides change only the SQL."""
        return frozenset(cls.schema_objects())


class StoredRowDecoding(TypedRow):
    """Stream a table's stored records through its decoder with diagnostic identities."""

    declared_name: ClassVar[str]
    row_reference_label: ClassVar[str] = "rowid"

    @classmethod
    def row_reference(cls) -> str:
        """The stored row's diagnostic identity, independent of its decoded value."""
        return cls.row_reference_label

    @classmethod
    @abstractmethod
    def _select_list(cls, table: type[StoredRowDecoding]) -> str:
        """Each stored-row declaration supplies its SQL projection."""

    @classmethod
    def require_decodable_rows(cls, db: sqlite3.Connection) -> None:
        """Decode every row without keeping history-sized results in memory."""
        with closing(db.execute(
            f'SELECT {cls.row_reference()} AS "__stored_reference", '
            f'{cls._select_list(cls)} FROM {_identifier(cls.declared_name)}'
        )) as cursor:
            positions = cls._positions(cls.result_columns(cursor), {"stored_reference": "__stored_reference"})
            for stored in cursor:
                try:
                    cls._decode_row(stored, positions)
                except (ValueError, TypeError) as error:
                    raise RelationViolationError(
                        f"{cls.declared_name} {cls.row_reference_label} {stored[0]} "
                        f"cannot decode: {error}"
                    ) from error


class StoredColumnCarry:
    """The steps that carry a stored table's columns onto its row declaration, keeping
    every row: dropped fields leave, fields the rows can fill arrive, required fields relax."""

    dropped_fields: ClassVar[tuple[str, ...]] = ()
    """Columns an earlier declaration stored that this row no longer has; the writer drops
    the ones it finds and keeps every row. A stored column nothing declares is still refused,
    since only the declaration can say its values are disposable."""

    @staticmethod
    def carry_columns(row: type[TypedTable], db: sqlite3.Connection) -> None:
        """Carry the supplied row declaration before its stored schema is checked."""
        with ExitStack() as lifetime:
            changed = {
                name: expression
                for field in row._columns
                for name, expression in field.column.derived_expressions(
                    row, field, db, lifetime).items()
            }
            if changed:
                row.rebuild(db, changed)
        StoredColumnCarry.drop_declared_fields(row, db)
        StoredColumnCarry.derive_missing_fields(row, db)
        StoredColumnCarry.derive_relaxed_fields(row, db)

    @classmethod
    def derive_missing_fields(cls, row: type[TypedTable], db: sqlite3.Connection) -> None:
        """Only an exact earlier declaration missing fields its rows can fill (nullable, or
        with a declared default) can grow rows.

        Extra columns or any other table difference still require a data conversion.
        Compare through the same DDL owner; do not maintain a second column schema.
        """
        stored = row.stored_columns(db)
        fields = row._columns
        missing = tuple(item for item in fields if item.wire_name not in stored)
        if not stored or not missing:
            return
        if not all(item.fillable and item.column.writable for item in missing):
            return
        previous = row._table_sql(
            columns=tuple(item.name for item in fields if item.wire_name in stored),
        )
        actual = {item.name: item.sql for item in row.stored_objects(db)}
        if actual.get(row.declared_name) == previous:
            row.rebuild(db)

    @classmethod
    def derive_relaxed_fields(cls, row: type[TypedTable], db: sqlite3.Connection) -> None:
        """Only an exact earlier declaration requiring now-nullable fields can relax rows.

        Column additions, removals and other table differences still require a data conversion.
        Compare through the same DDL owner; only writable non-key fields may widen.
        """
        stored = SQLiteColumnNullability.read(db.execute(
            'SELECT name, "notnull" FROM pragma_table_xinfo(?) WHERE hidden != 1',
            (row.declared_name,),
        ))
        if tuple(column.name for column in stored) != tuple(
            item.wire_name for item in row._columns
        ):
            return
        nonnull = frozenset(column.name for column in stored if column.notnull)
        required = frozenset(
            item.name for item in row._columns
            if item.nullable and item.column.writable and not item.column.primary_key
            and item.wire_name in nonnull
        )
        if not required:
            return
        actual = {item.name: item.sql for item in row.stored_objects(db)}
        if actual.get(row.declared_name) == row._table_sql(required=required):
            row.rebuild(db)

    @classmethod
    def drop_declared_fields(cls, row: type[TypedTable], db: sqlite3.Connection) -> None:
        stored = row.stored_columns(db)
        for name in row.dropped_fields:
            if name in stored:
                db.execute(f"ALTER TABLE {_identifier(row.declared_name)} DROP COLUMN {_identifier(name)}")


class TypedTable(
    FrozenColumns, StoredColumnCarry, StoredRowDecoding, DeclaredFamily, DeclaredSchemaFacts,
    affix="Row", discovery_package="agent_comms",
):
    """The row declaration owns its table; no separate table/schema registry.

    Fields declare SQL capabilities with ``Annotated[T, Column(...)]``. Composite keys derive
    from primary-key fields in declaration order. Table-wide constraints and
    indexes live on the same row declaration. SQL predicates contain trusted
    source expressions; values always use bound parameters.
    """

    family_discriminator: ClassVar[str] = "row"
    unique: ClassVar[tuple[tuple[str, ...], ...]] = ()
    checks: ClassVar[tuple[str, ...]] = ()
    @classmethod
    def _storage_suffix(cls) -> str:
        return ""

    @classmethod
    def _validate_rowid_keys(cls, auto_keys: tuple[str, ...], keys: tuple[str, ...]) -> None:
        pass
    renamed_from: ClassVar[tuple[str, ...]] = ()
    """Table names this row's rows were stored under before; the writer renames the one it
    finds, so a renamed declaration needs no hand-written step."""

    @classmethod
    def _member_declarations(cls) -> tuple[type[DeclaredFamily], ...]:
        """Enumerate the schema owner's already imported row declarations.

        Schema owners load their row modules before querying capabilities. A
        checkpoint read must not import unrelated application modules while
        holding its bus lock. External table-name decoding still uses the
        registry's complete lazy discovery through DeclaredFamily.member_named.
        """
        return tuple(dict.values(cls.__registry__))

    @classmethod
    def references(cls) -> tuple[ForeignKey, ...]:
        """Table-level constraints; column references remain on their fields."""
        # A method permits mutually referring row classes without string names.
        return ()

    @classmethod
    def foreign_keys(cls) -> tuple[ForeignKey, ...]:
        """All declared SQL edges, including inherited and generated columns.

        This describes referential integrity, not required dependent children or
        references encoded inside a field's value. SQL generation keeps its
        existing column/table placement; inspection never reparses that SQL.
        """
        return (*cls.references(), *(reference for item in cls._columns
                 for reference in item.column.references.foreign_keys((item.name,))))

    @classmethod
    def _computed_columns(cls) -> frozenset[str]:
        return frozenset(item.wire_name for item in cls._columns if not item.column.writable)



    @classmethod
    def _select_list(cls, table: type[StoredRowDecoding]) -> str:
        return cls._column_list(tuple(cls.column_projection()))


    @classmethod
    def _table_sql(
        cls, *, if_not_exists: bool = False, columns: tuple[str, ...] = (),
        required: frozenset[str] = frozenset(),
    ) -> str:
        existence = "IF NOT EXISTS " if if_not_exists else ""
        definitions = []
        fields = cls._fields_named(columns) if columns else cls._columns
        keys = tuple(item.name for item in fields if item.column.primary_key)
        auto_keys = tuple(item.name for item in fields if item.column.auto_increment)
        if auto_keys and (auto_keys != keys or len(keys) != 1):
            raise TypeError("AUTOINCREMENT requires one rowid primary key")
        for item in fields:
            column = item.column
            sql = f"{_identifier(item.wire_name)} {item.storage.sql_type}"
            if column.auto_increment:
                sql += " PRIMARY KEY AUTOINCREMENT"
            sql += cls._sql(column.generated_sql)
            if not item.nullable or column.primary_key or item.name in required:
                sql += " NOT NULL"
            if column.unique:
                sql += " UNIQUE"
            sql += column.references.reference_sql()
            for constraint in item.storage.constraints(item.wire_name, item.annotation):
                sql += f" CHECK ({constraint})"
            if column.check:
                sql += f" CHECK ({cls._sql(column.check)})"
            definitions.append(sql)
        if keys and not auto_keys:
            definitions.append(f"PRIMARY KEY ({cls._column_list(keys)})")
        else:
            cls._validate_rowid_keys(auto_keys, keys)

        definitions.extend(f"UNIQUE ({cls._column_list(group)})" for group in cls.unique)
        definitions.extend(f"CHECK ({cls._sql(check)})" for check in cls.checks)
        definitions.extend(reference.sql(cls) for reference in cls.references())
        table = _identifier(cls.declared_name)
        return (f"CREATE TABLE {existence}{table} ({', '.join(definitions)}) STRICT"
                + cls._storage_suffix())


    @classmethod
    def triggers(cls, *, if_not_exists: bool = False) -> dict[str, str]:
        guards = (
            trigger for capability in cls.__mro__
            if issubclass(capability, MutationCapability)
            and "mutation_guards" in vars(capability) and capability is not MutationCapability
            for trigger in capability.mutation_guards(cls)
        )
        statements: dict[str, str] = {}
        for trigger in guards:
            if trigger.name in statements:
                raise TypeError(f"{cls.__name__} declares two guards named {trigger.name}")
            statements[trigger.name] = trigger.sql.replace(
                "CREATE TRIGGER ", "CREATE TRIGGER IF NOT EXISTS ", 1
            ) if if_not_exists else trigger.sql
        return statements

    @classmethod
    def ddl(cls, *, if_not_exists: bool = False) -> tuple[str, ...]:
        return tuple(cls.schema_objects(if_not_exists=if_not_exists).values())

    @classmethod
    def create(cls, db: sqlite3.Connection, *, if_not_exists: bool = False) -> None:
        """Create the declared schema; SQLite owns concurrent existence checks."""
        for statement in cls.ddl(if_not_exists=if_not_exists):
            db.execute(statement)

    @classmethod
    def drop(cls, db: sqlite3.Connection) -> None:
        """Drop the declared table; SQLite drops its indexes with it."""
        db.execute(f"DROP TABLE IF EXISTS {_identifier(cls.declared_name)}")

    @classmethod
    def retain_required_rows(
        cls, original: AttachedPracticeRebuild, schema: type[TableSchema],
    ) -> int:
        """Additional groups this row's declaration requires beyond its FK parents."""
        return 0

    @classmethod
    @contextmanager
    def loading(cls, db: sqlite3.Connection) -> Iterator[None]:
        """Create the table, load its rows, then install its declared guards.

        The caller owns rollback. No retained row state is rewritten to pass
        insertion guards that describe ordinary runtime writes.
        """
        db.execute(cls._table_sql())
        yield
        cls.create(db, if_not_exists=True)

    @classmethod
    def rebuild(cls, db: sqlite3.Connection,
                changed: Mapping[str, str] = types.MappingProxyType({})) -> None:
        """Copy writable fields into the declared schema, in the caller's transaction.

        Data conversions supply expressions only for the fields they change.
        The table owns every other column, its indexes, constraints and triggers.
        """
        cls._writable_fields(tuple(changed))
        fields = cls._writable_fields()
        stored = cls.stored_columns(db)
        selected = ", ".join(
            f'{changed[item.name] if item.name in changed else item.rebuild_expression(stored)} AS {_identifier(item.wire_name)}'
            for item in fields
        )
        table = _identifier(cls.declared_name)
        temporary = _identifier(f"rebuild_{cls.declared_name}")
        db.execute(f"CREATE TEMP TABLE {temporary} AS SELECT {selected} FROM {table}")
        SQLiteCatalogObject.release_guards(db, cls)
        cls.drop(db)
        with cls.loading(db):
            columns = cls._column_list(tuple(item.name for item in fields))
            db.execute(f"INSERT INTO {table} ({columns}) SELECT {columns} FROM {temporary}")
        db.execute(f"DROP TABLE {temporary}")

    @classmethod
    def take_previous_name(cls, db: sqlite3.Connection) -> None:
        """Rows stored under a declared earlier name move to the declared one; rows under both
        are refused, since nothing says which to keep."""
        stored = {table.name for table in SQLiteTableName.stored(db)}
        match [name for name in cls.renamed_from if name in stored]:
            case []:
                pass
            case [previous] if cls.declared_name not in stored:
                db.execute(f"ALTER TABLE {_identifier(previous)} RENAME TO "
                           f"{_identifier(cls.declared_name)}")
            case found:
                holders = sorted({*found, cls.declared_name} & stored)
                raise RelationViolationError(
                    f"{cls.declared_name}: tables {holders} could each hold its rows;"
                    " refusing to choose")

    @classmethod
    def stored_columns(cls, db: sqlite3.Connection) -> tuple[str, ...]:
        """The columns the stored table has now, including generated ones, which a carry compares with the declaration."""
        return tuple(name for (name,) in db.execute(
            "SELECT name FROM pragma_table_xinfo(?) WHERE hidden != 1",
            (cls.declared_name,),
        ))

    @classmethod
    def rename_stored_column(cls, db: sqlite3.Connection, stored: str, field_name: str) -> None:
        """A carry renames a stored column to the declared field's column."""
        (declared,) = cls._fields_named((field_name,))
        db.execute(f"ALTER TABLE {_identifier(cls.declared_name)} RENAME COLUMN "
                   f"{_identifier(stored)} TO {_identifier(declared.wire_name)}")

    @ClassFact
    @staticmethod
    def _key_columns(cls: type[TypedTable]) -> dict[tuple[str, ...], tuple[_Field, ...]]:
        """The declared columns each set of key names selects, resolved once per declaration."""
        return {}

    @classmethod
    def _bound(cls, inputs: Mapping[str, object]) -> tuple[tuple[_Field, ...], tuple[object, ...]]:
        """Named query inputs resolved to their declared columns, in the declaration's own
        field order whatever order the caller named them, with each value encoded."""
        names, known = tuple(inputs), cls._key_columns
        if names not in known:
            cls._fields_named(names)
            selected = tuple(item for item in cls._columns if item.name in inputs)
            if len(known) >= cls.shapes_remembered:
                return selected, tuple(item.encode(inputs[item.name]) for item in selected)
            known[names] = selected
        selected = known[names]
        return selected, tuple(item.encode(inputs[item.name]) for item in selected)

    @classmethod
    def _condition_sql(cls, where: str, selected: tuple[_Field, ...]) -> str:
        """The predicate with each selected key column compared null-safely."""
        if selected:
            where = "(" + where + ") AND " + " AND ".join(
                f"{_identifier(item.wire_name)} IS ?" for item in selected)
        return cls._sql(where)

    @classmethod
    def _condition(
        cls, where: str, parameters: tuple, key: dict[str, object]
    ) -> tuple[str, tuple]:
        """Compile predicate field names and declared key values once."""
        selected, values = cls._bound(key)
        return cls._condition_sql(where, selected), (
            (*parameters, *values) if selected else parameters)

    @ClassFact
    @staticmethod
    def _select_statements(cls: type[TypedTable]) -> dict[tuple, str]:
        """This table's SELECT text per query shape. The text is a function of the declaration
        and the shape (projection, predicate, key names, order, limit, source), so it is built
        once per shape and dropped with the declarations it was rendered from; rendering it per
        query cost more than SQLite spent running it (2026-11-13)."""
        return {}

    @classmethod
    def select_keys(cls, db: sqlite3.Connection,
                    keys: Sequence[Mapping[str, object]], *,
                    table_source: TableSource = LOCAL_TABLE_SOURCE) -> list[Self]:
        """Rows equal to any of these named keys under the same null-safe IS equality select()
        uses: the requested keys drive an indexed join, one batch per the connection's own
        variable limit, each distinct key probed once."""
        return list(cls.stream_keys(db, keys, table_source=table_source))

    @classmethod
    def stream_keys(cls, db: sqlite3.Connection,
                    keys: Sequence[Mapping[str, object]], *,
                    table_source: TableSource = LOCAL_TABLE_SOURCE) -> Generator[Self]:
        """Consume the same indexed batches without materializing every matched row."""
        for requested in cls.requested_keys(db, keys, table_source=table_source):
            yield from cls.iterate(db.execute(
                f"WITH {requested.values} "
                f"SELECT {cls.qualified(*cls.column_projection())} {requested.join}",
                requested.bindings))

    @classmethod
    def requested_keys(cls, db: sqlite3.Connection,
                       keys: Sequence[Mapping[str, object]], *,
                       table_source: TableSource = LOCAL_TABLE_SOURCE) -> Iterator[RequestedKeys]:
        """The distinct named keys, encoded by their declared columns, in batches that fit the
        connection's own variable limit; each batch joins this table as ``FROM requested
        JOIN <table> ON ...`` under select()'s null-safe IS equality."""
        bound = tuple(dict.fromkeys(cls._bound(key) for key in keys))
        if not bound:
            return
        field_sets = {tuple(item.name for item in selected) for selected, _ in bound}
        if len(field_sets) != 1:
            raise ValueError(f"{cls.__name__} keys name different fields: {sorted(field_sets)}")
        selected = bound[0][0]
        table = _identifier(cls.declared_name)
        aliases = tuple(f"k{index}" for index in range(len(selected)))
        joined = " AND ".join(f"{table}.{_identifier(item.wire_name)} IS requested.{alias}"
                              for item, alias in zip(selected, aliases, strict=True))
        probe = "(" + ",".join("?" for _ in selected) + ")"
        batch = db.getlimit(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER) // len(selected)
        for chunk in batched(bound, batch):
            yield RequestedKeys(
                f"requested({','.join(aliases)}) AS (VALUES {','.join(probe for _ in chunk)})",
                f"FROM requested JOIN {table_source.qualified(cls.declared_name)} ON {joined}",
                tuple(value for _, values in chunk for value in values))

    @classmethod
    def _query(
        cls, db: sqlite3.Connection, where: str, parameters: tuple,
        order_by: tuple[str, ...], descending: bool, key: dict[str, object],
        row_type: type[RelatedRow] | None, limit: int | None,
        table_source: TableSource,
    ) -> Generator[Self | RelatedRow]:
        columns, values = cls._bound(key)
        selected, source = row_type or cls, table_source.qualified(cls.declared_name)
        shape = (selected, where, tuple(key), tuple(order_by), descending, limit is not None, source)
        statements = cls._select_statements
        if shape not in statements:
            direction = " DESC" if descending else ""
            statement = (
                f"SELECT {selected._select_list(cls)} FROM {source} "
                f"WHERE {cls._condition_sql(where, columns)}"
                + (" ORDER BY " + ", ".join(cls._column_list((name,)) + direction for name in order_by)
                   if order_by else "") + (" LIMIT ?" if limit is not None else ""))
            if len(statements) >= cls.shapes_remembered:
                return selected.iterate(db.execute(
                    statement, (*parameters, *values, *((limit,) if limit is not None else ()))))
            statements[shape] = statement
        return selected.iterate(db.execute(
            statements[shape], (*parameters, *values, *((limit,) if limit is not None else ()))))

    @overload
    @classmethod
    def select(
        cls, db: sqlite3.Connection, *, row_type: type[RelatedRow], where: str = "1",
        parameters: tuple = (), order_by: tuple[str, ...] = (), descending: bool = False,
        limit: int | None = None, table_source: TableSource = LOCAL_TABLE_SOURCE, **key: object,
    ) -> list[RelatedRow]: ...

    @overload
    @classmethod
    def select(
        cls, db: sqlite3.Connection, *, row_type: None = None, where: str = "1",
        parameters: tuple = (), order_by: tuple[str, ...] = (), descending: bool = False,
        limit: int | None = None, table_source: TableSource = LOCAL_TABLE_SOURCE, **key: object,
    ) -> list[Self]: ...

    @classmethod
    def select(
        cls,
        db: sqlite3.Connection,
        *,
        where: str = "1",
        parameters: tuple = (),
        order_by: tuple[str, ...] = (),
        descending: bool = False,
        row_type: type[RelatedRow] | None = None, limit: int | None = None,
        table_source: TableSource = LOCAL_TABLE_SOURCE, **key: object,
    ) -> Sequence[Self | RelatedRow]:
        return list(cls._query(db, where, parameters, order_by, descending, key, row_type, limit,
                               table_source))

    @overload
    @classmethod
    def stream(
        cls, db: sqlite3.Connection, *, row_type: type[RelatedRow], where: str = "1",
        parameters: tuple = (), order_by: tuple[str, ...] = (), descending: bool = False,
        limit: int | None = None, table_source: TableSource = LOCAL_TABLE_SOURCE, **key: object,
    ) -> Generator[RelatedRow]: ...

    @overload
    @classmethod
    def stream(
        cls, db: sqlite3.Connection, *, row_type: None = None, where: str = "1",
        parameters: tuple = (), order_by: tuple[str, ...] = (), descending: bool = False,
        limit: int | None = None, table_source: TableSource = LOCAL_TABLE_SOURCE, **key: object,
    ) -> Generator[Self]: ...

    @classmethod
    def stream(
        cls,
        db: sqlite3.Connection,
        *,
        where: str = "1",
        parameters: tuple = (),
        order_by: tuple[str, ...] = (),
        descending: bool = False,
        row_type: type[RelatedRow] | None = None, limit: int | None = None,
        table_source: TableSource = LOCAL_TABLE_SOURCE, **key: object,
    ) -> Generator[Self | RelatedRow]:
        """Rows decoded as the caller consumes them; close it to release the query."""
        return cls._query(db, where, parameters, order_by, descending, key, row_type, limit,
                          table_source)

    @classmethod
    def wire_record(cls, db: sqlite3.Connection, plan: FieldPlan) -> str:
        """Project one declared field's stored value into its public wire record."""
        item, = cls._fields_named((plan.name,))
        return item.wire_record(db, plan, cls.declared_name)

    @classmethod
    def qualified_table(cls, table_source: TableSource = LOCAL_TABLE_SOURCE) -> str:
        """Name this declared table at its SQL boundary, in the supplied database."""
        return table_source.qualified(cls.declared_name)

    @classmethod
    def qualified(cls, *names: str) -> str:
        """Columns named through this table, for one select joining tables that share names."""
        table = _identifier(cls.declared_name)
        return ", ".join(f"{table}.{_identifier(item.wire_name)}" for item in cls._fields_named(names))

    @classmethod
    def join_to(cls, other: type[TypedTable]) -> str:
        """Join a capability to the other table's declared primary key."""
        keys = tuple(item.name for item in other._fields if item.column.primary_key)
        if not keys:
            raise TypeError(f"{other.__name__} declares no join key")
        condition = " AND ".join(f"{cls.qualified(name)} = {other.qualified(name)}" for name in keys)
        return f'JOIN {_identifier(cls.declared_name)} ON {condition}'

    @classmethod
    def decode_fields_into(
        cls, target: dict[str, object], row: tuple[object, ...], offset: int
    ) -> None:
        """Decode this table's columns, selected by ``qualified`` in declaration order, into ``target``."""
        for index, item in enumerate(cls._fields):
            target[item.name] = item.decode(row[offset + index])

    @classmethod
    def decode_at(cls, row: tuple[object, ...], offset: int) -> Self:
        """Decode this table's columns, selected by ``qualified`` in declaration order at ``offset``."""
        values = {item.name: item.decode(row[offset + index])
                  for index, item in enumerate(cls._fields)}
        instance = FieldCodec.construct(
            cls, {item.name: values[item.name] for item in cls._fields if item.init}
        )
        for item in cls._fields:
            if not item.init:
                object.__setattr__(instance, item.name, values[item.name])
        return instance

    @ClassFact
    @staticmethod
    def retention_key_fields(cls: type[TypedTable]) -> tuple[_Field, ...]:
        """The declaration supplies both raw-copy deduplication and held-row selection."""
        keys = tuple(item for item in cls._columns if item.column.primary_key)
        if not keys:
            raise RelationViolationError(f"{cls.declared_name} has no declared retention key")
        return keys

    def retain_original(self, original: AttachedPracticeRebuild) -> int:
        """Keep this original row's raw SQL through its declared key, not reinsertion."""
        keys = self.retention_key_fields
        plans = {plan.name: plan for plan in FieldCodec.field_plans(type(self))}
        return original.retain_keys(type(self), ({
            item.name: plans[item.name].current(self) for item in keys
        },))

    @classmethod
    def one(cls, db: sqlite3.Connection, *,
            table_source: TableSource = LOCAL_TABLE_SOURCE, **key: object) -> Self | None:
        rows = cls._keyed(db, key, table_source=table_source)
        return next(iter(rows), None)

    @classmethod
    def require(cls, db: sqlite3.Connection, *,
                table_source: TableSource = LOCAL_TABLE_SOURCE, **key: object) -> Self:
        """The one row a reference names; a missing row is corruption."""
        rows = cls._keyed(db, key, table_source=table_source)
        if not rows:
            raise RowNotFoundError(f"Expected one {cls.declared_name} for {tuple(key)}")
        return rows[0]

    @classmethod
    def _keyed(cls, db: sqlite3.Connection, key: dict[str, object], *,
               table_source: TableSource = LOCAL_TABLE_SOURCE) -> list[Self]:
        """At most one row is stored for a key; a repeated key is corruption."""
        stored = cls.select(db, limit=2, table_source=table_source, **key)
        if len(stored) > 1:
            raise MalformedRecord(f"Expected one {cls.declared_name} for {tuple(key)}")
        return stored

    @classmethod
    def stored_objects(cls, db: sqlite3.Connection) -> list[SQLiteSchemaObject]:
        return TypedTable.objects_of(db, (cls,))

    @staticmethod
    def objects_of(
        db: sqlite3.Connection, rows: Iterable[type[TypedTable]],
        sharing: Iterable[type[TypedTable]] = (),
    ) -> list[SQLiteSchemaObject]:
        """The rows' own stored objects, in one catalog read.

        Every object they declare, whichever table a trigger guards, and any object
        attached to their tables that neither they nor the rows ``sharing`` their file
        declare: a stray.
        """
        rows = tuple(rows)
        declared = {name for row in rows for name in row.schema_names}
        tables = tuple(row.declared_name for row in rows)
        claimed = declared | {name for row in sharing for name in row.schema_names}
        stored = SQLiteSchemaObject.read(db.execute(
            "SELECT name,sql FROM sqlite_master WHERE sql IS NOT NULL AND (name IN ("
            + ",".join("?" for _ in declared) + ") OR tbl_name IN ("
            + ",".join("?" for _ in tables) + "))",
            (*declared, *tables)))
        return [item for item in stored if item.name in declared or item.name not in claimed]

    @classmethod
    def present(cls, db: sqlite3.Connection, *,
                table_source: TableSource = LOCAL_TABLE_SOURCE) -> bool:
        return SqlValue.for_annotation(bool).read(db.execute(
            f"SELECT EXISTS(SELECT 1 FROM {table_source.qualified('sqlite_master')} "
            "WHERE type='table' AND name=?)",
            (cls.declared_name,)))[0]

    @classmethod
    def exists(cls, db: sqlite3.Connection, *, where: str = "1", parameters: tuple = (),
               table_source: TableSource = LOCAL_TABLE_SOURCE, **key: object) -> bool:
        condition, parameters = cls._condition(where, parameters, key)
        return SqlValue.for_annotation(bool).read(db.execute(
            f"SELECT EXISTS(SELECT 1 FROM {table_source.qualified(cls.declared_name)} WHERE {condition})",
            parameters))[0]

    @classmethod
    def count(cls, db: sqlite3.Connection, *, where: str = "1", parameters: tuple = (),
              table_source: TableSource = LOCAL_TABLE_SOURCE, **key: object) -> int:
        condition, parameters = cls._condition(where, parameters, key)
        return SqlValue.for_annotation(int).read(db.execute(
            f"SELECT COUNT(*) FROM {table_source.qualified(cls.declared_name)} WHERE {condition}", parameters))[0]

    @classmethod
    @cache
    def _writable_fields(cls, columns: tuple[str, ...] | None = None) -> tuple[_Field, ...]:
        if columns is None:
            return tuple(item for item in cls._fields if item.column.writable)
        selected = cls._fields_named(columns)
        if any(not item.column.writable for item in selected):
            raise ValueError("Generated columns cannot be written")
        return selected

    @classmethod
    @cache
    def insertion_statement(cls, columns: tuple[str, ...] = ()) -> str:
        writable = cls._writable_fields(columns or None)
        return (f"INSERT INTO {_identifier(cls.declared_name)} "
                f"({cls._column_list(tuple(item.name for item in writable))}) "
                f"VALUES ({', '.join('?' for _ in writable)})")

    @classmethod
    def insert_values(cls, db: sqlite3.Connection, **values: object) -> sqlite3.Cursor:
        writable = cls._writable_fields(tuple(values) or None)
        return db.execute(cls.insertion_statement(tuple(item.name for item in writable)),
                          tuple(item.encode(values[item.name]) for item in writable))

    @classmethod
    def delete(
        cls, db: sqlite3.Connection, *, where: str = "1",
        parameters: tuple = (), **key: object,
    ) -> sqlite3.Cursor:
        condition, parameters = cls._condition(where, parameters, key)
        return db.execute(f"DELETE FROM {_identifier(cls.declared_name)} WHERE {condition}", parameters)

    def _insertion(self) -> tuple[str, tuple]:
        writable = self._writable_fields()
        return (self.insertion_statement(),
                tuple(item.encode(getattr(self, item.name)) for item in writable))

    def insertion(self) -> tuple[str, tuple]:
        """The statement and values that insert this row; a table whose insert differs
        overrides this, so one row and a batch of rows insert alike."""
        return self._insertion()

    def insert(self, db: sqlite3.Connection) -> sqlite3.Cursor:
        return db.execute(*self.insertion())

    def insert_if_absent(self, db: sqlite3.Connection) -> sqlite3.Cursor:
        statement, values = self._insertion()
        return db.execute(statement + " ON CONFLICT DO NOTHING", values)

    def upsert(self, db: sqlite3.Connection) -> sqlite3.Cursor:
        """Replace writable values on a declared primary-key conflict."""
        statement, values = self._insertion()
        keys = tuple(item.name for item in self._fields if item.column.primary_key)
        updates = tuple(
            item.wire_name
            for item in self._writable_fields()
            if not item.column.primary_key
        )
        statement += f" ON CONFLICT ({self._column_list(keys)}) DO "
        statement += (
            "UPDATE SET "
            + ", ".join(f"{_identifier(name)}=excluded.{_identifier(name)}" for name in updates)
            if updates
            else "NOTHING"
        )
        return db.execute(statement, values)

    @classmethod
    def update(
        cls,
        db: sqlite3.Connection,
        *,
        where: str,
        parameters: tuple = (),
        **changes: object,
    ) -> sqlite3.Cursor:
        selected = cls._writable_fields(tuple(changes))
        if not selected:
            raise ValueError(f"Update requires fields for {cls.declared_name}")
        return db.execute(
            f"UPDATE {_identifier(cls.declared_name)} SET "
            + ", ".join(f"{_identifier(item.wire_name)}=?" for item in selected)
            + f" WHERE {cls._sql(where)}",
            tuple(item.encode(changes[item.name]) for item in selected) + parameters,
        )


@dataclass(frozen=True)
class WriterOwnedResource(DeclaredFile):
    """An external writer's declared live path, retaining the shared copy behavior."""

    owner: type[ExternalStore]

    def live(self, root: Path) -> Path:
        return self.owner.live(root) / self.path.relative_to(self.owner.retained_filename())



class WithoutImports(ast.NodeTransformer):
    """Drops import statements from a member's body: they say where a name lives, not what
    the member writes."""

    def visit_Import(self, node: ast.Import) -> None:
        return None

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        return None


class ProducedTable(ProducedRow, TypedTable, ProjectionSource, declared_name=None):
    """A table derives its producers from the writers that declare it as an output."""

    @classmethod
    def writer_declarations(cls) -> tuple[type[ProjectionOutputs], ...]:
        """Share output capabilities, not another writer's outputs inherited with its fields."""
        return tuple(owner for owner in super().writer_declarations()
                     if owner.shares_outputs_with(cls))

    @classmethod
    def practice_sequence(cls, db: sqlite3.Connection, source: TableSource) -> int:
        """Only the identity-owning row contributes a verified history prefix."""
        return 0

    @classmethod
    def producer_digest(cls) -> str:
        return cls._producer_digest()

    @classmethod
    @cache
    def _producer_digest(cls) -> str:
        # Readers beside a producer change neither its columns nor its output contract, and
        # neither does the module a declaration lives in: a package move keeps every digest.
        source = "\0".join(sorted({
            f"{owner.__qualname__}\0"
            f"{tuple(base.__qualname__ for base in owner.__mro__)}\0{member}"
            for owner, members in cls.producer_members()
            for member in members
        }))
        return hashlib.sha256(source.encode()).hexdigest()

    @classmethod
    def producer_lineage(cls) -> tuple[tuple[type[ProjectionOutputs], ...], ...]:
        """Each writer's ancestors sharing this table's outputs, the writer included.

        An ancestor declaring other outputs owns those outputs alone.
        """
        return tuple(
            tuple(
                parent for parent in writer.__mro__
                if issubclass(parent, ProjectionOutputs)
                and ("writes" not in vars(parent) or cls in parent.writes)
            )
            for writer in ProjectionSource.writers_for(cls)
        )

    @classmethod
    def producer_members(cls) -> tuple[tuple[type[ProjectionOutputs | FieldRepresentation | NominalText], tuple[str, ...]], ...]:
        """Column declarations and implementations of the declared output capabilities.

        Tables contribute columns, not adjacent queries. Output capabilities supply the
        names their inherited implementations override; column representations contribute
        their encoding declarations. Every owner uses the same statement filter.
        """
        columns = {column.name for column in cls._columns}
        owners = cls.producer_owners()
        production: dict[type[ProjectionOutputs | FieldRepresentation | NominalText], set[str]] = {
            declared_owner: set(columns) for declared_owner in owners if declared_owner in cls.__mro__
        }
        for lineage in cls.producer_lineage():
            names = {
                name for lineage_owner in lineage if lineage_owner.produces_whole()
                for name in vars(lineage_owner)
            }
            for lineage_owner in lineage:
                production.setdefault(lineage_owner, set()).update(names)
        for declared_owner in owners:
            production.setdefault(declared_owner, set(vars(declared_owner)))
        members: list[tuple[type[ProjectionOutputs | FieldRepresentation | NominalText], tuple[str, ...]]] = []
        for member_owner, names in production.items():
            declaration = cast(ast.ClassDef, ast.parse(dedent(getsource(member_owner))).body[0])
            members.append((member_owner, tuple(
                cls.contract_source(statement) for statement in declaration.body
                if names & cls.bound_names(ast.unparse(statement))
            )))
        return tuple(members)

    @staticmethod
    def contract_source(statement: ast.stmt) -> str:
        """A member's source as its contract: the names it uses, never where an import inside it
        finds them, so a package move that respells `from .x` as `from ..x` changes no digest."""
        return ast.unparse(ast.fix_missing_locations(WithoutImports().visit(deepcopy(statement))))

    @staticmethod
    def bound_names(statement: str) -> set[str]:
        """Names one class-body statement binds; a method's locals are its own scope."""
        return {
            symbol.get_name()
            for symbol in symtable(statement, "<class body>", "exec").get_symbols()
            if symbol.is_assigned() or symbol.is_annotated()
        }

    @classmethod
    def producer_owners(cls) -> tuple[type[ProjectionOutputs | FieldRepresentation | NominalText], ...]:
        """This table, its output declarations, column values and their inherited implementations.

        Inherited producer capabilities follow the writer; unrelated mechanisms do not.
        """
        owners: set[type[ProjectionOutputs | FieldRepresentation | NominalText]] = {
            parent for parent in cls.__mro__ if issubclass(parent, ProjectionOutputs)
        }
        owners.update(
            lineage_owner for lineage in cls.producer_lineage() for lineage_owner in lineage
            if lineage_owner.produces_whole()
        )
        annotations: list[object] = (
            [column.annotation for column in cls._columns] if is_dataclass(cls) else []
        )
        while annotations:
            value, representation = FieldCodec.representation(annotations.pop())
            annotations.extend(get_args(value))
            if isinstance(value, type):
                owners.update(
                    parent for parent in value.__mro__
                    if issubclass(parent, (FieldRepresentation, NominalText))
                )
            owners.update(representation.producer_owners())
        return tuple(sorted(owners, key=lambda item: (item.__module__, item.__qualname__)))


@dataclass(frozen=True)
class ProjectionProducer(TypedTable, ProjectionProducerTables):
    projection: Annotated[str, Column(primary_key=True)]
    producer_digest: str

    @staticmethod
    def digests_for(rows: tuple[type[ProducedTable], ...]) -> dict[str, str]:
        digests = STAMP.producer_digests(
            {row.declared_name: row.producer_digest for row in rows},
        )
        return {row.declared_name: digests[row.declared_name] for row in rows}

    @classmethod
    def records_for(cls, rows: tuple[type[ProducedTable], ...]) -> tuple[Self, ...]:
        digests = cls.digests_for(rows)
        return tuple(cls(name, digest) for name, digest in digests.items())

    @classmethod
    def matches(cls, db: sqlite3.Connection, rows: tuple[type[ProducedTable], ...], *,
                table_source: TableSource = LOCAL_TABLE_SOURCE) -> bool:
        if not rows:
            return True
        if not cls.present(db, table_source=table_source):
            return False
        stored = {record.projection: record.producer_digest
                  for record in cls.select(db, table_source=table_source)}
        digests = cls.digests_for(rows)
        return all(stored.get(name) == digest for name, digest in digests.items())


class StoreWriter(PublishedSQLiteFile):
    """A transaction capability shared by stores and their turn-owned writers.

    Whether the file outlives an installation belongs to each store: it inherits a
    CarriedFile kind or RuntimeFile, and a TypedStore inherits DurableStore or DerivedStore.
    """

    # The durability every WAL writer here applies, declared once for the family. WAL keeps
    # the database file consistent at every synchronous level, so NORMAL is correct and loses
    # nothing an application crash could take: only an OS crash or power loss can roll a WAL
    # back, and only to the last checkpoint. FULL fsynced the log on every commit; a message
    # ping committed ~58 times across the coordinator stores and paid ~58 fsyncs for it. A
    # store that must survive power loss raises its own bar (goal stores declare EXTRA).
    synchronous: ClassVar[str] = "NORMAL"

    @classmethod
    def apply_connection_policy(cls, connection: sqlite3.Connection) -> None:
        """The per-connection policy every WAL writer here applies: referential integrity on,
        and the one synchronous durability this family shares. A store that opens a WAL
        connection applies this and nothing of its own, so no two openers can disagree."""
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute(f"PRAGMA synchronous = {cls.synchronous}")

    @property
    @abstractmethod
    def store(self) -> WrittenFile:
        """The file whose kind permits writes and whose committed row changes are published."""

    @contextmanager
    def checked_transaction(
        self, connection: sqlite3.Connection,
    ) -> Iterator[sqlite3.Connection]:
        """Hold SQLite's write lock and ask maintenance under it, so a hold taken before
        this transaction refuses it and an installer's drain of the write lock waits out
        every transaction that passed."""
        with self.write_transaction(connection):
            self.store.require_maintenance_open()
            yield connection

    @contextmanager
    def transaction(
        self, connection: sqlite3.Connection, committed: Callable[[], None] = lambda: None,
    ) -> Iterator[sqlite3.Connection]:
        """Publish through the physical store after its row transaction commits and
        ``committed`` returns; a raise there announces nothing."""
        with self.publishing_changes(connection, self.store.path):
            with self.checked_transaction(connection):
                yield connection
            committed()

    @abstractmethod
    def writing(self) -> AbstractContextManager[sqlite3.Connection]:
        """Borrow one committed write transaction from this lifetime owner."""


class ReconciledFile(SelfDeclaringRootFile, SQLiteFile, StoreLockFile):
    """A SQLite file whose writer reconciles a stored schema that differs from its
    declaration. The installer reconciles every one with the target's runtime under
    maintenance, after the outgoing owners stop, so no owner meets a schema change when
    it opens the file and the backup holds every file the change rewrites."""

    __slots__ = ()

    @classmethod
    def families(cls) -> Iterator[type[Self]]:
        """Schema owners are registered declarations, including dataclass replacements."""
        return iter(cls.members_with(cls))

    @classmethod
    @abstractmethod
    def table_schema(cls) -> type[TableSchema]:
        """The declaration this file's schema is reconciled onto."""

    @classmethod
    def schema_at(cls, path: Path) -> type[TableSchema]:
        return cls.table_schema()

    @classmethod
    def schema_change(cls, path: Path) -> SchemaChange:
        return HeldBusFile(cls, path)

    @classmethod
    def configure_connection(cls, connection: sqlite3.Connection) -> None:
        """Connection behavior needed by this file's declared loading guards."""

    @classmethod
    @contextmanager
    def retaining_rows(
        cls, source: Path, destination: Path, *, maximum_bytes: int,
        original_type: type[AttachedPracticeRebuild] = AttachedPracticeRebuild,
    ) -> Iterator[AttachedPracticeRebuild]:
        """Publish a fresh selected store only after loading and declared closure succeed.

        The caller supplies seeds and owns the wider cross-store cut. The source
        attachment stays read-only in the loading transaction; no runtime writer,
        producer regeneration, lifecycle reset or original coordinate is created.
        """
        if destination.exists() or destination.is_symlink():
            raise FileExistsError(destination)
        schema = cls.schema_at(source)
        PrivateDirectoryRole.make_parents(destination.parent)
        descriptor, staged = cls.stage_file(destination)
        os.close(descriptor)
        try:
            with closing(cls.writer(staged, isolation_level=None, uri=True)) as db:
                cls.configure_connection(db)
                SQLiteDatabase.named(db, "main").limit_bytes(db, maximum_bytes)
                with PracticeRebuild(source).attached(db) as attached:
                    original = original_type(attached.source, attached.destination)
                    with schema.loading_rows(db):
                        original.require_schema(schema)
                        yield original
                        while original.retain_referenced_rows(schema):
                            pass
                        original.retain_sequences()
            retained_bytes = sum(member.stat().st_size for member in cls.files(staged)
                                 if member.is_file())
            if retained_bytes > maximum_bytes:
                raise RelationViolationError("Selected SQLite file group exceeds its byte allowance")
            ExclusiveAtomicFile(destination).replace(staged)
        finally:
            for member in cls.files(staged):
                member.unlink(missing_ok=True)

    @classmethod
    def practice_rebuild(cls, path: Path, practice_root: Path) -> SchemaRebuild:
        """Files without a declared practice replay retain their normal rebuild."""
        return FULL_SCHEMA_REBUILD

    @classmethod
    def reconcile_at(
        cls, path: Path, practice: Practice = NoPractice(),
    ) -> tuple[SQLiteSchemaDifference, ...]:
        """What reconciling the file changed, using the decoded practice choice."""
        schema = cls.schema_at(path)
        with closing(cls.read_snapshot(path)) as snapshot:
            if not schema.schema_differs(snapshot):
                return ()
        rebuild = practice.rebuild_for(cls, path)
        with cls.exclusive_writer(path, uri=True) as db:
            return schema.reconcile_schema(db, cls.schema_change(path), rebuild=rebuild)

class SelfSchemaReconciledFile(ReconciledFile, declared_name=None):
    """A reconciled SQLite file whose declaring class is its own table schema."""

    @classmethod
    def table_schema(cls) -> type[TableSchema]:
        return cls


class ExternalStore(ExternalFile, DeclaredFamily, affix="Store"):
    """Durable files outside the bus that their own writer owns. An installed package declares
    each one through the ``agent_comms.writer_owned_stores`` entry point; the installer
    inventories, backs up, retains and restores the selected ones through these resources."""

    entry_point_group: ClassVar[str] = "agent_comms.writer_owned_stores"
    retained_directory: ClassVar[Path] = Path("writer-owned")

    @classmethod
    def retained_filename(cls) -> Path:
        return cls.retained_directory / cls.declared_name

    @classmethod
    def retained_name(cls, root: Path, path: Path) -> Path:
        return cls.retained_filename() / path.relative_to(cls.live(root))

    @classmethod
    def live(cls, root: Path) -> Path:
        return cls.path()

    @classmethod
    def resource(cls, name: Path) -> WriterOwnedResource:
        return WriterOwnedResource(cls, name)

    @classmethod
    def resources(cls, files: FilesRequest) -> tuple[WriterOwnedResource, ...]:
        """Every declared file, resolved by the caller's live or retained selection."""
        return (cls.resource(cls.retained_filename()),)

    @classmethod
    def external_members(cls, files: FilesRequest) -> Mapping[Path, type[RootFile]]:
        return {files.location(resource): store for store in cls.members_with(cls)
                for resource in store.resources(files)}

    @classmethod
    def require_retained_name(cls, name: Path) -> None:
        names = {store.retained_filename() for store in ExternalStore.members_with(ExternalStore)}
        if name.is_relative_to(cls.retained_directory) and not any(
                name.is_relative_to(directory) for directory in names):
            raise RelationViolationError(f"Unknown writer-owned installation file: {name}")

    @classmethod
    def borrowed_locks(cls, lifetime: ExitStack, files: FilesRequest) -> tuple[BorrowedStoreLock, ...]:
        """A file no store lock guards lends the target's worker nothing."""
        return ()

    @classmethod
    def practice_opening(cls, files: FilesRequest, directory: Path) -> None:
        """A file with no stored schema has no opening to practise."""

    @staticmethod
    def practice_openings(
        files: FilesRequest, *, scratch: Path, stores: tuple[type[ExternalStore], ...],
    ) -> None:
        PrivateDirectoryRole.make_parents(scratch)
        with TemporaryDirectory(dir=scratch) as directory:
            for store in stores:
                store.practice_opening(files, Path(directory))

    @classmethod
    def existing_files(cls, path: Path) -> dict[Path, os.stat_result]:
        """Declared member files currently present on disk, with their stat snapshots."""
        observed: dict[Path, os.stat_result] = {}
        for member in cls.files(path):
            try:
                observed[member] = member.stat()
            except FileNotFoundError:
                continue
        return observed

    @classmethod
    def retained_members(
        cls, path: Path, observed: Mapping[Path, os.stat_result],
    ) -> frozenset[Path]:
        """Which declared members of ``path`` belong to a retained copy."""
        del observed
        return frozenset((path,))

    @classmethod
    def content_members(cls, path: Path) -> frozenset[Path]:
        return cls.retained_members(path, cls.existing_files(path))

    @classmethod
    @abstractmethod
    def path(cls) -> Path:
        """The live file or common root used by this owner's resource declarations."""

    @staticmethod
    @cache
    def load_declarations() -> None:
        """Import each module the installed distributions declare, once per process."""
        for entry in entry_points(group=ExternalStore.entry_point_group):
            entry.load()

    @classmethod
    def _member_declarations(cls) -> tuple[type[DeclaredFamily], ...]:
        """Every family query (names, CLI choices, decoding, lookup) sees the installed members."""
        cls.load_declarations()
        return super()._member_declarations()


class GuardedExternalStore(ExternalStore, StoreGuard, ABC, declared_name=None):
    """External declarations lend the installer their existing file writer lock.

    Keep StoreGuard before the shared ABC ancestor, as SqliteStore does.
    """

    @classmethod
    def borrowed_locks(cls, lifetime: ExitStack, files: FilesRequest) -> tuple[BorrowedStoreLock, ...]:
        return tuple(lifetime.enter_context(cls.retaining(files.location(resource)))
                     for resource in cls.resources(files))


class WriterOwnedStore(SQLiteStorage, GuardedExternalStore, declared_name=None):
    """An external SQLite file its own writer reconciles when it opens it
    (``WriterOwnedFile``). Before cutover the installer opens a copy of each with the
    target's declaration, so a stored schema the declaration cannot carry refuses the install
    and names the file, instead of failing the writer's next launch."""

    @classmethod
    def retained_members(
        cls, path: Path, observed: Mapping[Path, os.stat_result],
    ) -> frozenset[Path]:
        """Retain the original primary and committed WAL bytes without checkpointing."""
        return cls.snapshot_members(path, observed)

    @classmethod
    def practice_opening(cls, files: FilesRequest, directory: Path) -> None:
        for resource in cls.resources(files):
            path = files.location(resource)
            if not path.is_file():
                continue
            copied = directory / resource.path
            copied.parent.mkdir(parents=True, exist_ok=True)
            cls.copy_group(path, copied)
            try:
                with closing(cls.writer(copied)) as db, db:
                    cls.table_schema().install_schema(db, WriterOwnedFile())
                    cls.table_schema().require_readable(db)
            except RelationViolationError as error:
                raise RelationViolationError(
                    f"{path} cannot open on this runtime: {error}") from error

    @classmethod
    @abstractmethod
    def table_schema(cls) -> type[TableSchema]: ...


class CarriedWriter(HolderWrittenFile, StoreWriter):
    """A writer of a file every installation carries, which only the maintenance holder
    writes while maintenance runs."""


class RuntimeWriter(RuntimeFile, StoreWriter):
    """A writer of a file no carry writes: running owners rewrite it at any time,
    maintenance included."""


class WalStore(SelfDeclaringRootFile, SQLiteReader, StoreWriter, StoreLockFile):
    """One WAL file owns connection setup, attachment and retirement.

    Its durability is StoreWriter.synchronous; a store that needs more overrides it."""

    def _create_file(self) -> None:
        """Create only a new inode; never close a descriptor for a live SQLite inode."""
        try:
            descriptor = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600)
        except FileExistsError:
            pass
        else:
            os.close(descriptor)

    @contextmanager
    def committed_or_empty(
        self,
        schema: type[TableSchema],
        opening: Callable[[], AbstractContextManager[sqlite3.Connection]],
    ) -> Iterator[sqlite3.Connection]:
        """Read the committed file, or its declared empty schema before its first write.

        An absent file is established absence: a reader sees every declared table empty
        and creates no storage."""
        if self.path.exists():
            with opening() as connection:
                yield connection
            return
        with closing(self.writer(":memory:", isolation_level=None)) as connection:
            schema.create_schema(connection)
            self._configure_reader(connection)
            self.begin_snapshot(connection)
            yield connection

    @contextmanager
    def _open_writer(self, *, check_same_thread: bool = True) -> Iterator[sqlite3.Connection]:
        """Open one private writer and apply the file's declared WAL policy."""
        self.store.require_maintenance_open()
        if not self.path.exists():
            self._create_file()
        with self._configured_writer(self.path, check_same_thread=check_same_thread) as connection:
            yield connection

    @contextmanager
    def _configured_writer(
        self, path: Path, *, check_same_thread: bool = True,
    ) -> Iterator[sqlite3.Connection]:
        """Apply the same WAL policy before staging or using a published file."""
        connection = self.writer(
            path, isolation_level=None, check_same_thread=check_same_thread)
        try:
            self.apply_connection_policy(connection)
            if not SQLiteJournalMode.write_ahead(connection.execute("PRAGMA journal_mode=WAL")):
                raise RelationViolationError(f"{self.filename} requires WAL")
            yield connection
        finally:
            connection.close()

    @contextmanager
    def writer_connection(self, *, check_same_thread: bool = True) -> Iterator[sqlite3.Connection]:
        """Open a SQLite-owned connection; joined workers may borrow it."""
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with self._open_writer(check_same_thread=check_same_thread) as connection:
            yield connection

    def _retire_committed(self, lifetime: ExitStack) -> None:
        try:
            lifetime.close()
        except (sqlite3.Error, OSError) as error:
            raise StoreCommittedError(
                f"Committed {self.path}, but connection retirement failed: {error}"
            ) from error

    @contextmanager
    def writing(self) -> Iterator[sqlite3.Connection]:
        with ExitStack() as lifetime:
            connection = lifetime.enter_context(self.writer_connection())
            try:
                with self.transaction(connection):
                    yield connection
            except StoreCommittedError:
                self._retire_committed(lifetime)
                raise
            self._retire_committed(lifetime)


class StoreRows:
    """The marker a store's rows inherit; the store names it once and derives its rows."""

    __slots__ = ()


class TablesDeclareSchema:
    """Its schema rows are the TypedTable members of its tables marker."""

    tables: ClassVar[type[StoreRows]]

    @classmethod
    def schema_rows(cls) -> tuple[type[TypedTable], ...]:
        return TypedTable.members_with(cls.tables)


class TypedStore(TablesDeclareSchema, WalStore, TableSchema):
    """One owner-only SQLite file whose schema its TypedTable rows declare.

    Members name the file and their rows' marker, and inherit DurableStore or DerivedStore.
    A transaction installs an absent store; a snapshot reads it as an empty in-memory
    schema without creating storage. Readers refuse a schema that differs; the
    writer reconciles it as the member's kind of file does.
    """

    root: Path

    @PublishedProperty
    def path(self) -> Path:
        """This store's file: its root and its declared name, joined once for the store."""
        return self.path_in(self.root)

    @classmethod
    def schema_change(cls, path: Path) -> SchemaChange:
        return WriterOwnedFile()

    @classmethod
    def declares_schema(cls) -> bool:
        return "tables" in vars(cls)

    def _create_file(self) -> None:
        """Publish a new store only after its own declared schema commits."""
        descriptor, staged = self.stage_file(self.path)
        os.close(descriptor)
        try:
            with self._configured_writer(staged) as initial:
                with self.write_transaction(initial):
                    self.create_schema(initial)
            try:
                ExclusiveAtomicFile(self.path).replace(staged)
            except FileExistsError:
                pass  # Another writer published its complete schema first.
        finally:
            staged.unlink(missing_ok=True)

    @contextmanager
    def _open_writer(self, *, check_same_thread: bool = True) -> Iterator[sqlite3.Connection]:
        """Apply this store's schema policy before handing out its connection."""
        with super()._open_writer(check_same_thread=check_same_thread) as connection:
            self.install_schema(connection, self.schema_change(self.path))
            yield connection

    @contextmanager
    def snapshot(self) -> Iterator[sqlite3.Connection]:
        """Read a committed store, or its declared empty schema before its first write."""
        with self.committed_or_empty(
            type(self), self.reader_snapshot
        ) as connection:
            self.require_schema(connection)
            yield connection


class DurableStore(SelfSchemaReconciledFile, TypedStore, DurableTables, CarriedWriter):
    """Rows nothing else can rebuild, in a file every installation carries."""


class DerivedStore(TypedStore, DerivedTables, RuntimeWriter):
    """Rows rebuilt from another source, in a file running owners rewrite at any time,
    maintenance included, so no installation backs it up, carries it or checks it.

    The file is named by its declared schema: a runtime on another schema keeps its own
    file instead of rebuilding this one under the writer's lock.
    """

    def __init_subclass__(cls, **kwargs: object) -> None:
        super().__init_subclass__(**kwargs)
        schema = json.dumps(cls.declared_schema(), sort_keys=True).encode()
        cls.filename = (
            f"{declared_words(cls.__name__)}.{hashlib.sha256(schema).hexdigest()[:12]}.sqlite3"
        )


class RetainsChildren(TypedTable, declared_name=None):
    """A retained row requires its whole original child group through declared FK edges."""

    __slots__ = ()

    @classmethod
    def retain_required_rows(
        cls, original: AttachedPracticeRebuild, schema: type[TableSchema],
    ) -> int:
        return super().retain_required_rows(original, schema) + schema.retain_referencing_rows(
            original, cls,
        )


class RowidSequenced(TypedTable, declared_name=None):
    """The table's rows are numbered by SQLite's rowid, and an insert answers its number."""

    @classmethod
    def insert_sequence(cls, db: sqlite3.Connection, **values: object) -> int:
        """Insert one row and answer the rowid SQLite assigned it."""
        writable = cls._writable_fields(tuple(values) or None)
        (sequence,) = db.execute(
            cls.insertion_statement(tuple(item.name for item in writable)) + " RETURNING rowid",
            tuple(item.encode(values[item.name]) for item in writable),
        ).fetchone()
        return int(sequence)


class WithoutRowid(TypedTable, declared_name=None):
    """The table is stored directly by its declared primary key."""

    row_reference_label = "key"

    @classmethod
    def _storage_suffix(cls) -> str:
        return ", WITHOUT ROWID"

    @classmethod
    def _validate_rowid_keys(cls, auto_keys: tuple[str, ...], keys: tuple[str, ...]) -> None:
        if auto_keys:
            raise TypeError("AUTOINCREMENT requires one rowid primary key")
        raise TypeError("WITHOUT ROWID requires a declared primary key")

    @classmethod
    def row_reference(cls) -> str:
        return "json_array(" + cls._column_list(tuple(
            item.name for item in cls._fields if item.column.primary_key
        )) + ")"


class ImmutableGuardedWithoutRowid(
    GuardedInserts, ImmutableRows, WithoutRowid, declared_name=None,
):
    """An immutable WITHOUT ROWID table with guarded inserts."""


@dataclass(frozen=True)
class SingletonRow(TypedTable, declared_name=None):
    """The table has one fixed primary key, preceding its owned value fields."""

    singleton: Annotated[Literal[1], Column(primary_key=True)]
