"""POSIX observations and private path roles, never enrollment authority.

These values describe the observed filesystem. Possessing one cannot mint a
fresh native session, accept an input or replace a returned durable acknowledgement.
"""

from __future__ import annotations


import os
import stat
from abc import ABC, abstractmethod
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, ClassVar

from agent_comms.errors import RelationViolationError
from agent_comms.execution.host_platform import HostPlatform
from agent_comms.nominal.declared_family import DeclaredFamily
from agent_comms.storage.file_observation import FileIdentity


class ObservedPath(ABC):
    @staticmethod
    def at(path: Path) -> ObservedPath:
        return ObservedPath.observe(path.stat)

    @staticmethod
    def observe(read_stat: Callable[[], os.stat_result]) -> ObservedPath:
        """Decode a pathname or pinned-descriptor observation at the boundary."""
        try:
            observed = read_stat()
        except FileNotFoundError:
            return AbsentPath()
        return PresentPath(FileIdentity.from_stat(observed))

    @abstractmethod
    def same_file(self, identity: FileIdentity) -> bool: ...

    def is_absent(self) -> bool:
        return False


@dataclass(frozen=True, slots=True)
class AbsentPath(ObservedPath):
    def same_file(self, identity: FileIdentity) -> bool:
        return False

    def is_absent(self) -> bool:
        return True


@dataclass(frozen=True, slots=True)
class PresentPath(ObservedPath):
    identity: FileIdentity

    def same_file(self, identity: FileIdentity) -> bool:
        return self.identity == identity


class FilesystemRole(DeclaredFamily, affix="Role"):
    @classmethod
    @abstractmethod
    def kind_flags(cls) -> int: ...

    @classmethod
    @abstractmethod
    def accepts_kind(cls, mode: int) -> bool: ...

    @classmethod
    def accepts_owner(cls, uid: int) -> bool:
        return uid == os.geteuid()

    @classmethod
    @abstractmethod
    def accepts_permissions(cls, observed: os.stat_result) -> bool: ...

    @classmethod
    def accepts_links(cls, nlink: int) -> bool:
        return True

    @classmethod
    def violation(cls, observed: os.stat_result) -> type[FilesystemRule] | None:
        return next((rule for rule in FilesystemRule.members_with(FilesystemRule)
                     if rule.violated(cls, observed)), None)

    @classmethod
    def require(cls, observed: os.stat_result, refusal: Exception) -> None:
        failed = cls.violation(observed)
        if failed is not None:
            raise refusal from RelationViolationError(f"{cls.declared_name}: {failed.declared_name}")

    @classmethod
    def _checked(
        cls, path: str | Path, flags: int, refusal: Exception, *,
        dir_fd: int | None = None, mode: int = 0o600,
    ) -> int:
        """Open and check this path. Private because an int owns nothing: the two
        owners below are the only ways a descriptor leaves this class."""
        fd = os.open(path, flags | os.O_NOFOLLOW | cls.kind_flags(), mode, dir_fd=dir_fd)
        try:
            cls.require(os.fstat(fd), refusal)
        except BaseException:
            os.close(fd)
            raise
        return fd

    @classmethod
    @contextmanager
    def opened(
        cls, path: str | Path, flags: int, refusal: Exception, *,
        dir_fd: int | None = None, mode: int = 0o600,
    ) -> Iterator[int]:
        """Open this path under the role's rule; the scope that asked for it closes it.

        A descriptor is an int, so a role that returned one made its own lifetime a fact
        every caller restated as try/finally, and a caller that forgot held the file for
        as long as its process lived. A live worker host held 157 descriptors on one
        database this way. Yielding it leaves no int to forget: a caller that must keep
        the file open enters this on an ExitStack it owns, and that stack is the scope.
        """
        fd = cls._checked(path, flags, refusal, dir_fd=dir_fd, mode=mode)
        try:
            yield fd
        finally:
            os.close(fd)

    @classmethod
    def _as_stream(cls, fd: int, mode: str) -> BinaryIO:
        """The one place a checked descriptor becomes a file object that owns it."""
        try:
            return os.fdopen(fd, mode)
        except BaseException:
            os.close(fd)
            raise

    @classmethod
    def stream(
        cls, path: str | Path, refusal: Exception, *, dir_fd: int | None = None,
    ) -> BinaryIO:
        """Give this path to a file object, which owns the descriptor and closes it.

        Some holders outlive any scope: a source that reopens itself keeps its stream on
        the object and closes it there. Those take this owner rather than a bare int.
        """
        return cls._as_stream(cls._checked(path, os.O_RDONLY, refusal, dir_fd=dir_fd), "rb")

    @classmethod
    def reading(
        cls, path: str | Path, refusal: Exception, *, dir_fd: int | None = None,
    ) -> AbstractContextManager[int]:
        return cls.opened(path, os.O_RDONLY, refusal, dir_fd=dir_fd)

    @classmethod
    def updating(
        cls, path: str | Path, refusal: Exception, *, dir_fd: int | None = None,
    ) -> AbstractContextManager[int]:
        return cls.opened(path, os.O_RDWR, refusal, dir_fd=dir_fd)

    @classmethod
    def held(cls, fd: int, path: Path, refusal: Exception) -> None:
        observed = os.fstat(fd)
        cls.require(observed, refusal)
        if FileIdentity.from_stat(observed) != FileIdentity.from_stat(path.lstat()):
            raise refusal


class PrivateRole(FilesystemRole):
    permissions: ClassVar[int]

    @classmethod
    def accepts_permissions(cls, observed: os.stat_result) -> bool:
        return stat.S_IMODE(observed.st_mode) == cls.permissions

    create_flags: ClassVar[int] = os.O_WRONLY | os.O_CREAT | os.O_EXCL

    @classmethod
    def creating(
        cls, path: str | Path, refusal: Exception, *, dir_fd: int | None = None,
    ) -> AbstractContextManager[int]:
        """Create this path with the role's own permissions; its scope closes it."""
        return cls.opened(path, cls.create_flags, refusal,
                          dir_fd=dir_fd, mode=cls.permissions)

    @classmethod
    def created_stream(
        cls, path: str | Path, refusal: Exception, *, dir_fd: int | None = None,
    ) -> BinaryIO:
        """Create this path and give it to a file object that owns the descriptor."""
        return cls._as_stream(cls._checked(
            path, cls.create_flags, refusal, dir_fd=dir_fd, mode=cls.permissions), "wb")


class NonBlockingFilesystemRole(PrivateRole, declared_name=None):
    """A filesystem role opened with O_NONBLOCK."""

    @classmethod
    def kind_flags(cls) -> int:
        return os.O_NONBLOCK


class PrivateFileRole(NonBlockingFilesystemRole):
    permissions = 0o600

    @classmethod
    def accepts_kind(cls, mode: int) -> bool:
        return stat.S_ISREG(mode)

    @classmethod
    def accepts_links(cls, nlink: int) -> bool:
        return nlink == 1


class PrivateDirectoryRole(PrivateRole):
    permissions = 0o700

    @classmethod
    def make_parents(cls, path: Path) -> None:
        """Create every missing ancestor privately; existing ancestors keep their owner policy."""
        missing = [parent for parent in (path, *path.parents) if not parent.exists()]
        for parent in reversed(missing):
            parent.mkdir(mode=cls.permissions, exist_ok=True)
            cls.require(parent.lstat(), RelationViolationError("New directory is not private"))
            HostPlatform.current().sync_directory(parent.parent)

    @classmethod
    def require_private_tree(
        cls, directory: Path, refusal: Callable[[str], Exception],
    ) -> None:
        if ".." in directory.parts:
            raise refusal("Native Pi session directory is not lexical")
        TrustedAncestorRole.require_path(
            directory, refusal("Native Pi session directory has unsafe ancestor"))
        cls.require(
            directory.lstat(), refusal("Native Pi session directory must be owner-only"))

    @classmethod
    def kind_flags(cls) -> int:
        return os.O_DIRECTORY

    @classmethod
    def accepts_kind(cls, mode: int) -> bool:
        return stat.S_ISDIR(mode)


class PrivateSocketRole(NonBlockingFilesystemRole):
    permissions = 0o600

    @classmethod
    def accepts_kind(cls, mode: int) -> bool:
        return stat.S_ISSOCK(mode)

    @classmethod
    @contextmanager
    def address(cls, path: Path) -> Iterator[Path]:
        """Borrow a directory, not its arbitrarily long pathname, for AF_UNIX.

        The socket inode remains at path. Linux resolves this short proc address
        through the held directory FD; native children may use it while the
        listener owns that FD. Reply paths never derive from this address.
        POSIX platforms without proc use a private, temporary directory link
        for the same inode. No socket or acknowledgement moves into that directory.
        """
        path = Path(path).absolute()
        refusal = ValueError("Socket directory changed during acquisition")
        with TrustedAncestorRole.reading(path.parent, refusal) as fd:
            TrustedAncestorRole.held(fd, path.parent, refusal)
            with HostPlatform.current().socket_address(path, fd) as address:
                yield address


class OwnedDirectoryRole(FilesystemRole):
    @classmethod
    def kind_flags(cls) -> int:
        return os.O_DIRECTORY

    @classmethod
    def accepts_kind(cls, mode: int) -> bool:
        return stat.S_ISDIR(mode)

    @classmethod
    def accepts_permissions(cls, observed: os.stat_result) -> bool:
        return True


class TrustedAncestorRole(FilesystemRole):
    @classmethod
    def kind_flags(cls) -> int:
        return os.O_DIRECTORY

    @classmethod
    def require_path(cls, directory: Path, refusal: Exception) -> None:
        for ancestor in (directory, *directory.parents):
            cls.require(ancestor.lstat(), refusal)

    @classmethod
    def accepts_kind(cls, mode: int) -> bool:
        return stat.S_ISDIR(mode)

    @classmethod
    def accepts_owner(cls, uid: int) -> bool:
        return HostPlatform.current().trusted_ancestor_owner(uid)

    @classmethod
    def accepts_permissions(cls, observed: os.stat_result) -> bool:
        return not HostPlatform.current().ancestor_write_bits(observed) or bool(observed.st_mode & stat.S_ISVTX)


class FilesystemRule(DeclaredFamily, affix="Rule"):
    @classmethod
    @abstractmethod
    def violated(cls, role: type[FilesystemRole], observed: os.stat_result) -> bool: ...


class WrongNodeKindRule(FilesystemRule):
    @classmethod
    def violated(cls, role, observed):
        return not role.accepts_kind(observed.st_mode)


class ForeignNodeOwnerRule(FilesystemRule):
    @classmethod
    def violated(cls, role, observed):
        return not role.accepts_owner(observed.st_uid)


class UnsafeNodePermissionsRule(FilesystemRule):
    @classmethod
    def violated(cls, role, observed):
        return not role.accepts_permissions(observed)


class MultipleLinksRule(FilesystemRule):
    @classmethod
    def violated(cls, role, observed):
        return not role.accepts_links(observed.st_nlink)
