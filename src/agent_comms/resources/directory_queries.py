"""Queries that answer "which running processes hold handles on these paths".

The old ``DirectoryUsers`` / ``FreeDirectories`` pair in
``tools/agent_resource_check.py`` discovered its two report modes with
``__subclasses__()`` on the base class — MEMB-1, the family-via-roster
antipattern. Here the modes are declared members of a :class:`DirectoryQuery`
family; the CLI dispatches by iterating that family.

Process-stat parsing is delegated to :class:`LinuxProcessPlatform` in
``child_process``: one owner for ``/proc/*/stat`` reading, and the
kernel-thread filter uses the new ``flags`` field added to
:class:`LinuxProcessRecord`.
"""
from __future__ import annotations

import json
import os
import re
import shlex
import sys
from abc import abstractmethod
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import TextIO

from metaclass_registry.declared_family import DeclaredFamily

from agent_comms.execution.process_identity import LinuxProcessPlatform


@dataclass
class ProcessPathUse:
    """One process observation; paths come from interface matches."""
    pid: int
    start_time: int | None = None
    matches: dict[str, list[str]] = field(default_factory=dict)
    unreadable: dict[str, str] = field(default_factory=dict)

    @property
    def paths(self) -> list[str]:
        return sorted({path for paths in self.matches.values() for path in paths})

    def emit(self, stream: TextIO) -> None:
        print(json.dumps({**asdict(self), "paths": self.paths}, sort_keys=True), file=stream)


@dataclass(frozen=True)
class ProcFile(DeclaredFamily, affix="File", discovery_package="agent_comms.resources"):
    """One real proc file, owning its read operation and query-copy handling."""

    path: Path

    @property
    def name(self) -> str:
        return self.path.name

    @abstractmethod
    def read(self) -> bytes:
        """Read this process interface."""

    def normalize(self, walk: ProcessPathWalk, data: bytes) -> bytes:
        return data

    def record_missing(self, result: ProcessPathUse, error: OSError) -> None:
        result.unreadable[self.name] = str(error)


class FixedProcFile(ProcFile, declared_name=None):
    """A proc filename present once per process."""


class LinkProcFile(ProcFile, declared_name=None):
    """A process interface whose symlink names its resource."""

    def read(self) -> bytes:
        return os.fsencode(self.path.readlink())


class BytesProcFile(ProcFile, declared_name=None):
    """A process interface exposing bytes."""

    def read(self) -> bytes:
        return self.path.read_bytes()


class ExeFile(FixedProcFile, LinkProcFile):
    """The executable link."""


class CwdFile(FixedProcFile, LinkProcFile):
    """The working-directory link."""


class CmdlineFile(FixedProcFile, BytesProcFile):
    """Arguments, with this query removed from ancestor copies."""

    def normalize(self, walk: ProcessPathWalk, data: bytes) -> bytes:
        return walk._command_line(data)


class EnvironFile(FixedProcFile, BytesProcFile):
    """Environment values, preserving all but sudo's copy of this query."""

    def normalize(self, walk: ProcessPathWalk, data: bytes) -> bytes:
        return walk._environment(data)


class MapsFile(FixedProcFile, BytesProcFile):
    """Memory-mapped resource names."""


class FdFile(LinkProcFile):
    """An individual descriptor; a closed descriptor no longer names a resource."""

    @property
    def name(self) -> str:
        return f"{self.declared_name}/{self.path.name}"

    def record_missing(self, result: ProcessPathUse, error: OSError) -> None:
        """Closing a descriptor while it is inspected is ordinary process activity."""


class DirectoryQuery(DeclaredFamily, affix="Query",
                     discovery_package="agent_comms.resources"):
    """Report mode for a path-ownership walk.

    One member declares one way of reporting: list every process holding a
    handle, or list every path with no process holding it. Both read the same
    /proc walk; each carries its own :meth:`report` for the exit-code and
    stdout shape the CLI expects.
    """

    @abstractmethod
    def report(self, walk: ProcessPathWalk) -> int:
        """Emit the query's output and return the process exit code."""


class UsersQuery(DirectoryQuery):
    """List every process that holds any handle on the given paths."""
    def report(self, walk: ProcessPathWalk) -> int:
        found = False
        for process in walk:
            process.emit(sys.stdout)
            found = True
        return int(found)


class FreeQuery(DirectoryQuery):
    """List paths with no process handles; leave them uncleared if a process is unreadable."""

    def report(self, walk: ProcessPathWalk) -> int:
        processes = tuple(walk)
        unreadable = tuple(process for process in processes if process.unreadable)
        if unreadable:
            for process in unreadable:
                process.emit(sys.stderr)
            return 1
        used = set().union(*(process.paths for process in processes), set())
        for path in walk.paths:
            if str(path) not in used:
                print(path)
        return 0


PF_KTHREAD = 0x00200000
_SHELL_BOUNDARIES = frozenset(
    (b";", b"&&", b"||", b"|", b"&", b"(", b")", b">", b">>", b"<", b"<<", b">&", b"<&")
)


@dataclass
class ProcessPathWalk:
    """One pass through /proc that reports which processes hold any of these
    paths across their interfaces (exe, cwd, cmdline, environ, maps, fd/*).

    Ignore this process, kernel threads and copies of this exact query in
    ancestor command lines and sudo's command record. Keep other ancestor
    arguments, environment values and actual file handles visible.
    """
    paths: tuple[Path, ...]

    def __post_init__(self) -> None:
        self.query_arguments = tuple(os.fsencode(argument) for argument in sys.argv[1:])
        self.paths = tuple(dict.fromkeys(path.expanduser().absolute() for path in self.paths))
        aliases: dict[bytes, set[str]] = {}
        for path in self.paths:
            for name in (os.fsencode(path), os.fsencode(os.path.realpath(path))):
                aliases.setdefault(name.rstrip(b"/") or b"/", set()).add(str(path))
        # Prefer the longest alias; include its queried ancestors.
        self.path_matches: dict[bytes, set[str]] = {}
        for name in aliases:
            owners: set[str] = set()
            parent = name
            while True:
                owners.update(aliases.get(parent, ()))
                if parent == b"/":
                    break
                parent = parent.rpartition(b"/")[0] or b"/"
            self.path_matches[name] = owners
        expressions = (re.escape(name) + (rb"(?=$|[/\x00\s:'\"])" if name != b"/" else b"")
                       for name in sorted(aliases, key=len, reverse=True))
        self.pattern = re.compile(b"(?:" + b"|".join(expressions) + b")")
        command = Path(sys.argv[0])
        self.commands = {
            os.fsencode(str(command)),
            os.fsencode(str(command.absolute())),
            os.fsencode(command.name),
        }
        self.ancestors: set[tuple[int, int]] = set()
        self.platform = LinuxProcessPlatform()
        pid = os.getpid()
        while pid:
            try:
                record = self.platform._stat(pid)
            except (ProcessLookupError, OSError, ValueError, IndexError):
                break
            key = (record.identity.pid, record.identity.start_time)
            if key in self.ancestors:
                break
            self.ancestors.add(key)
            pid = record.parent

    def _without_query(self, arguments: list[bytes]) -> list[bytes]:
        """Strip this walk's query argument block, preserving other ancestor arguments."""
        result: list[bytes] = []
        index = 0
        query = list(self.query_arguments)
        while index < len(arguments):
            argument = arguments[index]
            end = index + 1 + len(query)
            result.append(argument)
            if (query and argument in self.commands
                    and arguments[index + 1:end] == query
                    and (end == len(arguments) or arguments[end] in _SHELL_BOUNDARIES)):
                index = end
            else:
                index += 1
        return result

    def _mentions_query(self, argument: bytes) -> bool:
        if not self.query_arguments:
            return False
        return (self.query_arguments[0] in argument
                and any(command in argument for command in self.commands))

    def _command_line(self, data: bytes) -> bytes:
        arguments = data.removesuffix(b"\x00").split(b"\x00")
        for index, argument in enumerate(arguments):
            if not self._mentions_query(argument):
                continue
            try:
                lexer = shlex.shlex(os.fsdecode(argument), posix=True, punctuation_chars=True)
                lexer.whitespace_split = True
                lexer.commenters = ""
                tokens = [os.fsencode(token) for token in lexer]
            except ValueError:
                continue  # Unparsed arguments remain visible, never clear.
            arguments[index] = b" ".join(self._without_query(tokens))
        return b"\x00".join(self._without_query(arguments))

    def _environment(self, data: bytes) -> bytes:
        """Normalize sudo's command copy; other environment values remain readers."""
        return b"\x00".join(
            key + separator + (self._command_line(value) if key == b"SUDO_COMMAND" else value)
            for key, separator, value in (entry.partition(b"=") for entry in data.split(b"\x00"))
        )

    def _still_live(self, pid: int, before_key: tuple[int, int], result: ProcessPathUse) -> bool:
        try:
            record = self.platform._stat(pid)
        except (FileNotFoundError, ProcessLookupError):
            return False
        except (PermissionError, OSError, ValueError, IndexError) as error:
            result.unreadable["stat"] = str(error)
            return True
        after_key = (record.identity.pid, record.identity.start_time)
        if after_key != before_key:
            result.unreadable["stat"] = "PID changed during inspection"
        return True

    def _read_interface(self, pid: int, before_key: tuple[int, int], source: ProcFile,
                        result: ProcessPathUse) -> bool:
        try:
            data = source.read()
        except (FileNotFoundError, ProcessLookupError) as error:
            if not self._still_live(pid, before_key, result):
                return False
            source.record_missing(result, error)
        except PermissionError as error:
            result.unreadable[source.name] = str(error)
        else:
            if before_key in self.ancestors:
                data = source.normalize(self, data)
            paths = set().union(*(self.path_matches[match.group()]
                                  for match in self.pattern.finditer(data)), set())
            if paths:
                result.matches[source.name] = sorted(paths)
        return True

    def _inspect(self, pid: int) -> ProcessPathUse | None:
        result = ProcessPathUse(pid)
        try:
            record = self.platform._stat(pid)
        except (FileNotFoundError, ProcessLookupError):
            return None
        except (PermissionError, OSError, ValueError, IndexError) as error:
            result.unreadable["stat"] = str(error)
            return result
        if record.flags & PF_KTHREAD:
            return None  # kernel thread; no userspace handles
        before_key = (record.identity.pid, record.identity.start_time)
        result.start_time = record.identity.start_time
        proc = Path(f"/proc/{pid}")
        for member in ProcFile.members_with(FixedProcFile):
            source = member(proc / member.declared_name)
            if not self._read_interface(pid, before_key, source, result):
                return None
        try:
            for descriptor in (proc / FdFile.declared_name).iterdir():
                if not self._read_interface(pid, before_key, FdFile(descriptor), result):
                    return None
        except (FileNotFoundError, ProcessLookupError) as error:
            if not self._still_live(pid, before_key, result):
                return None
            result.unreadable[FdFile.declared_name] = str(error)
        except PermissionError as error:
            result.unreadable[FdFile.declared_name] = str(error)
        if not self._still_live(pid, before_key, result):
            return None
        return result if result.matches or result.unreadable else None

    def __iter__(self):
        for proc in sorted(
            Path("/proc").iterdir(),
            key=lambda entry: int(entry.name) if entry.name.isdecimal() else -1,
        ):
            if not proc.name.isdecimal() or int(proc.name) == os.getpid():
                continue
            result = self._inspect(int(proc.name))
            if result is not None:
                yield result
