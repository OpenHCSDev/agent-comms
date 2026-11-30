"""Private coordinator storage and declaration-owned schema installation."""

from __future__ import annotations

import os
import sqlite3
import stat
import tempfile
from abc import abstractmethod
from collections.abc import Iterator
from contextlib import closing, contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Self

from agent_comms.coordination.errors import CoordinationReadUnavailable, CoordinationError
from agent_comms.coordination.schema import CoordinatorTable
from agent_comms.execution.host_platform import HostPlatform
from agent_comms.nominal.declared_family import DeclaredFamily
from agent_comms.storage.locked_store import FileStore, InputCaptureFile, SQLiteReader
from agent_comms.storage.store_files import DEFAULT_STORE_CONTENTION, StoreContention
from agent_comms.storage.typed_table import (
    CarriedWriter,
    ReconciledFile,
    SQLiteJournalMode,
    StoreWriter,
    TableSchema,
)


class StoreFile(DeclaredFamily):
    """One decoded file state, with the consumer's result inside its read lifetime."""

    @property
    def failure_reason(self) -> str:
        """Public reason spelling; an invalid file's diagnostic details stay private."""
        return self.declared_name

    @contextmanager
    def observing(self, consumer, *arguments):
        yield from self._capture(consumer, *arguments)

    @abstractmethod
    def _capture(self, consumer, *arguments): ...


@dataclass(frozen=True)
class MissingStore(StoreFile, declared_name="missing"):
    def _capture(self, consumer, *arguments):
        yield consumer.missing_store(self, *arguments)


@dataclass(frozen=True)
class InvalidStore(StoreFile):
    reason: str

    def _capture(self, consumer, *arguments):
        yield consumer.invalid_store(self, *arguments)


@dataclass(frozen=True)
class ReadableStore(FileStore, StoreFile, SQLiteReader):
    """Read-only coordinator view; SQLiteReader shares its file's handles across views."""

    def _capture(self, consumer, *arguments):
        with self.reader_snapshot() as connection:
            yield consumer.capture(connection, *arguments)


class CoordinationStore(FileStore, CarriedWriter, ReconciledFile, InputCaptureFile):
    """The private coordinator database and its declared schema."""

    filename = "coordination.sqlite3"

    @classmethod
    def table_schema(cls) -> type[CoordinatorTable]:
        return CoordinatorTable

    @classmethod
    def schema_at(cls, path: Path) -> type[TableSchema]:
        from agent_comms.registry.registry_store import RegistryStore

        return RegistryStore.at(path.parent).coordinator_schema()

    @classmethod
    def observed(cls, path: Path) -> StoreFile:
        """Classify through SQLite without dropping another connection's process locks.

        Both rollback and WAL snapshots are readable. SQLite may maintain its own
        WAL companions; observation never changes stored rows, installs a schema,
        chmods a file, or permits recovery to write through a read-only connection.
        """
        try:
            info = path.lstat()
            if not stat.S_ISREG(info.st_mode):
                return InvalidStore("Coordinator is not a regular file")
            if not info.st_size:
                return InvalidStore("Coordinator is empty")
            store = ReadableStore(path)
            with CoordinationReadUnavailable.checking(), store.reader_snapshot():
                pass
        except FileNotFoundError:
            return MissingStore()
        except PermissionError as error:
            return InvalidStore(str(error))
        except sqlite3.DatabaseError as error:
            return InvalidStore(str(error))
        return store

    def __init__(
        self,
        path: str | os.PathLike[str],
        contention: StoreContention = DEFAULT_STORE_CONTENTION,
    ) -> None:
        super().__init__(Path(path))
        self._prepare_private_file()
        with CoordinationReadUnavailable.checking():
            self._connection = self._open_connection(contention)
            try:
                self.configure_connection(self._connection)
                self._initialize_schema()
                self._enforce_private_modes()
            except BaseException:
                self._connection.close()
                raise

    def _open_connection(self, contention: StoreContention) -> sqlite3.Connection:
        return self.writer(self.path, contention, isolation_level=None)

    def _initialize_schema(self) -> None:
        """The root's own composition of this file decides its schema and its strays."""
        self.schema_at(self.path).install_schema(self._connection, self.schema_change(self.path))

    @classmethod
    def configure_connection(cls, connection: sqlite3.Connection) -> None:
        """Ordinary opening and selected loading use the same row-owned SQL behavior."""
        for row_type in CoordinatorTable.declarations():
            row_type.configure_connection(connection)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        # WAL is set once, on the private stage before the file is published (or by the
        # coordinator_wal carry with every owner stopped), and persists in the file header, so
        # no opener switches the mode and fresh openers cannot race over it. The durability of
        # a commit is the one StoreWriter policy every WAL writer shares, not a literal here.
        connection.execute(f"PRAGMA synchronous = {cls.synchronous}")

    def _prepare_private_file(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            self.path.lstat()
        except FileNotFoundError:
            # Closing *any* fd for an already-published SQLite inode can release
            # this process's classic fcntl locks, even those held by another
            # connection.  Close the private staging fd before publishing it.
            descriptor, staging = tempfile.mkstemp(prefix=".coord-init-", dir=self.path.parent)
            try:
                os.close(descriptor)
                self.write_ahead(Path(staging))
                # Another initializer may win; never overwrite its inode.
                with suppress(FileExistsError):
                    HostPlatform.current().publish_new_file(staging, self.path)
            finally:
                Path(staging).unlink(missing_ok=True)
        self._private_file()
        HostPlatform.current().make_private(self.path, 0o600)

    @classmethod
    def write_ahead(cls, path: Path) -> None:
        """Put the file in WAL mode while nothing else has it open: a stage not yet
        published, or a carried file whose owners are stopped."""
        with closing(sqlite3.connect(path, isolation_level=None)) as connection:
            if not SQLiteJournalMode.write_ahead(connection.execute("PRAGMA journal_mode=WAL")):
                raise CoordinationError(f"{path} could not enter WAL mode")

    def _private_file(self) -> os.stat_result:
        try:
            info = self.path.lstat()
        except FileNotFoundError as error:
            raise CoordinationError("coordination database is missing") from error
        if not stat.S_ISREG(info.st_mode):
            raise CoordinationError("coordination database must be a regular file")
        return info

    @classmethod
    def _begin_transaction(cls, connection: sqlite3.Connection) -> None:
        """Every write to the coordinator file, a session's or the store's: never nested, and
        exclusive (the same as IMMEDIATE on this WAL file, and still exclusive on any file a
        carry has not converted)."""
        if connection.in_transaction:
            raise CoordinationError("nested coordinator transaction is not allowed")
        connection.execute("BEGIN EXCLUSIVE")

    @contextmanager
    def read(self) -> Iterator[None]:
        """Project one committed database state, or reuse an enclosing write transaction."""
        db = self._connection
        if db.in_transaction:
            yield
            return
        with CoordinationReadUnavailable.checking():
            try:
                self.begin_snapshot(db)
                yield
            finally:
                if db.in_transaction:
                    db.execute("ROLLBACK")

    @contextmanager
    def writing(self) -> Iterator[sqlite3.Connection]:
        with CoordinationReadUnavailable.checking(), StoreWriter.transaction(self, self._connection) as db:
            yield db

    def _enforce_private_modes(self) -> None:
        for candidate in self.files(self.path):
            HostPlatform.current().make_private(candidate, 0o600)

    def close(self) -> None:
        self._connection.close()
        self._enforce_private_modes()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()
