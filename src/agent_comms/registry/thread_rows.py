from abc import ABC, abstractmethod
from collections.abc import Callable, Collection, Iterator, Mapping, MutableMapping, Set
from dataclasses import dataclass
from functools import cached_property
from typing import Self

from pydantic import JsonValue

from agent_comms.errors import RelationViolationError
from agent_comms.messaging.snapshot_slices import OwnRow
from agent_comms.nominal.field_codec import (
    ExternalJsonShape,
    FieldCodec,
    MalformedRecord,
    ThreadLookup,
    WireValue,
)
from agent_comms.registry.thread_creation import CreationIdentityCollisionError, CreationTime
from agent_comms.registry.thread_identity import ThreadIncarnation, ThreadIncarnationRecord
from agent_comms.registry.thread_text import ForkedParent
from agent_comms.registry.threads import Thread
from agent_comms.storage.row_mapping import ReadOnlyRows, RowKeys, RowMapping


class InvalidRegistryDocument(RelationViolationError):
    def __init__(self, error: Exception) -> None:
        super().__init__(f"Invalid registry document: {error}")


class ThreadRow(ABC):
    """One declaration owns its stored value and its lazily decoded value."""

    @property
    @abstractmethod
    def thread(self) -> Thread: ...

    @property
    @abstractmethod
    def wire(self) -> dict[str, JsonValue]: ...

    @property
    def birth(self) -> CreationTime:
        return self.thread.created_at

    @property
    def incarnation(self) -> ThreadIncarnation:
        return self.thread.incarnation

    def matches_parent(self, parent: str) -> bool:
        return self.thread.parent.named(parent)

    @abstractmethod
    def rebound(self, binding: Callable[[Thread], Thread]) -> ThreadRow: ...

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, ThreadRow):
            return NotImplemented
        return self is other or self.same(other)

    def same(self, other: ThreadRow) -> bool:
        return self.thread == other.thread

    def same_stored(self, other: StoredThreadRow) -> bool:
        return self.thread == other.thread


@dataclass(eq=False)
class StoredThreadRow(ThreadRow):
    name: str
    row: dict[str, JsonValue]
    binding: Callable[[Thread], Thread]

    @cached_property
    def thread(self) -> Thread:
        try:
            return self.binding(FieldCodec.decode(Thread, self.row))
        except ValueError as error:
            raise InvalidRegistryDocument(error) from error

    @property
    def wire(self) -> dict[str, JsonValue]:
        return self.row

    @cached_property
    def birth(self) -> CreationTime:
        try:
            return CreationTime.from_wire(self.row.get(FieldCodec.record_key(Thread, "created_at")))
        except ValueError as error:
            raise InvalidRegistryDocument(error) from error

    @cached_property
    def incarnation(self) -> ThreadIncarnation:
        return ThreadIncarnationRecord(self.name, self.birth.to_wire()).incarnation()

    def matches_parent(self, parent: str) -> bool:
        return self.row.get(FieldCodec.record_key(Thread, "parent")) == FieldCodec.encode(ForkedParent(parent))

    def rebound(self, binding: Callable[[Thread], Thread]) -> ThreadRow:
        return self if self.binding == binding else StoredThreadRow(self.name, self.row, binding)

    def same(self, other: ThreadRow) -> bool:
        return other.same_stored(self)

    def same_stored(self, other: StoredThreadRow) -> bool:
        return self.row == other.row or self.thread == other.thread


@dataclass(eq=False)
class AssignedThreadRow(ThreadRow):
    value: Thread

    @property
    def thread(self) -> Thread:
        return self.value

    @cached_property
    def wire(self) -> dict[str, JsonValue]:
        return FieldCodec.encode(self.thread)

    def rebound(self, binding: Callable[[Thread], Thread]) -> ThreadRow:
        return AssignedThreadRow(binding(self.thread))


class ThreadRows(ExternalJsonShape, WireValue, MutableMapping[str, Thread]):
    """A revision's thread rows, decoded and bound only when read."""

    def __init__(self) -> None:
        self._rows: RowMapping[str, ThreadRow] = RowMapping()
        self._birth_counts: RowMapping[float, int] = RowMapping()
        self._unreadable_births: RowMapping[str, ThreadRow] = RowMapping()
        self._binding: Callable[[Thread], Thread] = self.unbound

    @staticmethod
    def unbound(thread: Thread) -> Thread:
        return thread

    def bind(self, binding: Callable[[Thread], Thread]) -> None:
        if self._binding == binding:
            return
        self._rows = RowMapping({name: row.rebound(binding) for name, row in self._rows.items()})
        self._binding = binding

    def __eq__(self, other: object) -> bool:
        """Related revisions compare their writes; unchanged cells share their decode.
        Rows equal only rows: a plain mapping is a different value."""
        if not isinstance(other, ThreadRows):
            return NotImplemented
        return self._rows == other._rows

    def differing(self, other: ThreadRows) -> frozenset[str]:
        """The names whose rows differ from ``other``'s, added and removed ones included."""
        return self._rows.differing(other._rows)

    def changed_in_order(self, earlier: ThreadRows) -> tuple[str, ...]:
        return self._rows.changed_in_order(earlier._rows)

    def children(self, parent: str) -> tuple[Thread, ...]:
        """Select the declared parent before decoding any complete thread row."""
        return tuple(row.thread for row in self._rows.values() if row.matches_parent(parent))

    def __getitem__(self, name: str) -> Thread:
        return self._rows[name].thread

    def __iter__(self) -> Iterator[str]:
        return iter(self._rows)

    def __len__(self) -> int:
        return len(self._rows)

    def __contains__(self, name: object) -> bool:
        return name in self._rows

    def __setitem__(self, name: str, thread: Thread) -> None:
        if thread.name != name:
            raise MalformedRecord("thread name differs from its declaration")
        self._put_row(name, AssignedThreadRow(self._binding(thread)))

    def _adjust_birth(self, birth: CreationTime, amount: int) -> None:
        before = self._birth_counts.get(birth, 0)
        after = before + amount
        if after:
            self._birth_counts[birth] = after
        else:
            del self._birth_counts[birth]

    def _index_birth(self, name: str, row: ThreadRow, amount: int) -> None:
        try:
            birth = row.birth.distinct_from(frozenset())
        except (InvalidRegistryDocument, CreationIdentityCollisionError):
            # Retain the source, not an exception with a growing traceback. A local
            # entry read does not need another row's creation metadata to decode.
            if amount > 0:
                self._unreadable_births[name] = row
            else:
                del self._unreadable_births[name]
        else:
            self._adjust_birth(birth, amount)

    def _put_row(self, name: str, row: ThreadRow) -> None:
        if name in self._rows:
            self._index_birth(name, self._rows[name], -1)
        self._index_birth(name, row, 1)
        self._rows[name] = row

    def __delitem__(self, name: str) -> None:
        row = self._rows[name]
        del self._rows[name]
        self._index_birth(name, row, -1)

    def clear(self) -> None:
        self._rows.clear()
        self._birth_counts.clear()
        self._unreadable_births.clear()

    def popitem(self) -> tuple[str, Thread]:
        name = self._rows.any_key()
        thread = self[name]
        del self[name]
        return name, thread

    def wire_at(self, name: str) -> dict[str, JsonValue]:
        return self._rows[name].wire

    def to_wire(self) -> dict[str, JsonValue]:
        """Export all rows, each retaining its own cached encoding.

        The complete export walks the mapping; incremental commits must select
        changed keys before asking their cells for wire values.
        """
        return {name: row.wire for name, row in self._rows.items()}

    @classmethod
    def schema(cls) -> dict[str, JsonValue]:
        """The stored rows are Thread records keyed by name, whatever is decoded yet."""
        return {"type": "object", "additionalProperties": FieldCodec.record_schema(Thread)}

    @classmethod
    def checked_rows(cls, raw: object) -> dict[str, dict[str, JsonValue]]:
        if not isinstance(raw, dict):
            raise MalformedRecord("registry threads must be an object")
        for name, row in raw.items():
            if not isinstance(name, str) or not isinstance(row, dict) or row.get("name") != name:
                raise MalformedRecord("thread name differs from its declaration")
        return dict(raw)

    def birth(self, name: str) -> CreationTime:
        """One row's creation time, read alone: a stored row is never decoded for it."""
        return self._rows[name].birth

    def _require_births(self) -> None:
        if self._unreadable_births:
            row = self._unreadable_births[self._unreadable_births.any_key()]
            row.birth.distinct_from(frozenset())
            raise RelationViolationError("Registry birth data changed outside its row owner.")

    def names(self) -> RowKeys[str]:
        return self._rows.keyset()

    def births(self) -> Set[float]:
        self._require_births()
        return self._birth_counts.keys()

    def incarnation(self, name: str) -> ThreadIncarnation:
        """One row's identity, read from its name and birth alone."""
        return self._rows[name].incarnation

    def lookup_names(self) -> dict[ThreadLookup, str]:
        """Each row's creation lookup, read from its birth alone: resolving one owner never
        decodes the other threads."""
        return {self.incarnation(name).require_recorded().lookup: name for name in self}

    def require_distinct_births(self) -> None:
        """Rows decode late, so a read of one thread never sees two sharing a creation lookup."""
        self._require_births()
        if len(self._rows) != len(self._birth_counts):
            raise CreationIdentityCollisionError()

    @classmethod
    def from_wire(cls, raw: object) -> Self:
        result = cls()
        for name, row in cls.checked_rows(raw).items():
            result._put_row(name, StoredThreadRow(name, row, result._binding))
        return result

    @classmethod
    def from_threads(cls, threads: Mapping[str, Thread]) -> Self:
        result = cls()
        result.update(threads)
        return result

    def _copy_into(self, result: ThreadRows, rows: RowMapping[str, ThreadRow]) -> ThreadRows:
        result._rows = rows
        result._birth_counts = self._birth_counts.copy()
        result._unreadable_births = self._unreadable_births.copy()
        result._binding = self._binding
        return result

    def copy(self) -> ThreadRows:
        return self._copy_into(ThreadRows(), self._rows.copy())

    def only(self, names: frozenset[str]) -> ThreadRows:
        """The selected rows retain their shared decode and wire values."""
        result = ThreadRows()
        result._binding = self._binding
        for name, row in self._rows.only(names).items():
            result._put_row(name, row)
        return result

    def freeze(self) -> ThreadRows:
        return self._copy_into(FrozenThreadRows(), self._rows.freeze())

    def reuse(self, rows: Mapping[str, object], changed_names: Collection[str], earlier: ThreadRows) -> None:
        updated = earlier.copy()
        for name in changed_names:
            if name in rows:
                updated._put_row(name, self._rows[name].rebound(earlier._binding))
            else:
                del updated[name]
        updated._copy_into(self, updated._rows)


class FrozenThreadRows(ReadOnlyRows[str, Thread], ThreadRows):
    """The thread view composes the same read-only capability as other row views."""


class ThreadRowsSlice(OwnRow[ThreadRows]):
    @classmethod
    def copy(cls, value: ThreadRows) -> ThreadRows:
        return value.copy()

    @classmethod
    def freeze(cls, value: ThreadRows) -> ThreadRows:
        return value.freeze()

    @classmethod
    def reuse(cls, rows: Mapping[str, object], changed_names: Collection[str],
              earlier: ThreadRows, changed: ThreadRows) -> ThreadRows:
        changed.reuse(rows, changed_names, earlier)
        return changed

    @classmethod
    def only(cls, value: ThreadRows, names: frozenset[str]) -> ThreadRows:
        return value.only(names)

    @classmethod
    def differing(cls, earlier: ThreadRows, current: ThreadRows) -> frozenset[str]:
        return current.differing(earlier)
