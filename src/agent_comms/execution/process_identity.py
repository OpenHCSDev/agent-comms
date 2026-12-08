"""Identity-bound process records, procfs memory samples and OS process inspection.

Split from ``agent_comms.execution.child_process`` so callers that only record, decode or
inspect process incarnations never pull in child-spawning, multiprocessing, helper workers,
systemd units or repository launch machinery.
"""

from __future__ import annotations

import asyncio
import ctypes
import math
import os
import select
import signal
import sys
import time
from abc import ABC, abstractmethod
from collections.abc import Callable, Iterator
from contextlib import suppress
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Annotated, ClassVar, Final, Self

from agent_comms.errors import RelationViolationError

IS_POSIX: Final[bool] = os.name == "posix"
STOP_SIGNALS: Final[tuple[signal.Signals, ...]] = (signal.SIGTERM, signal.SIGINT)
from agent_comms.execution.host_platform import (
    AndroidHostFilesystem,
    CurrentPlatform,
    HostFilesystem,
    LinuxHostFilesystem,
)
from agent_comms.nominal.declared_family import DeclaredFamily
from agent_comms.nominal.field_codec import (
    FieldCodec,
    FieldDirective,
    NullMember,
    RecordMember,
    SubclassUnion,
    WireRequired,
)
from agent_comms.registry.thread_identity import ThreadIncarnation, ThreadRole

STOP_GRACE_SECONDS = 2.0
PR_SET_NAME = 15


@dataclass(frozen=True)
class ProcfsColumn(FieldDirective):
    key: str
    scale: int = 1024

    def value(self, tokens: list[str]) -> int:
        return int(tokens[0]) * self.scale


class ProcfsRecord:
    """Procfs owns the text; field declarations own selection, units and requiredness."""

    filename: ClassVar[str]

    @classmethod
    def read(cls, directory: Path) -> Self:
        fields = {
            key: value.split()
            for line in (directory / cls.filename).read_text().splitlines()
            for key, _, value in (line.partition(":"),)
        }
        return FieldCodec.decode(
            cls,
            {
                plan.key: column.value(fields[column.key])
                for plan in FieldCodec.field_plans(cls)
                for column in ProcfsColumn.single(plan.annotation)
                if column.key in fields
            },
        )


@dataclass(frozen=True)
class ProportionalMemory(ProcfsRecord):
    filename = "smaps_rollup"
    bytes: Annotated[int, ProcfsColumn("Pss"), WireRequired()]


@dataclass(frozen=True)
class ResidentMemory(ProcfsRecord):
    """One procfs status sample, in bytes; kernel threads have no resident pages."""

    filename = "status"
    parent: Annotated[int, ProcfsColumn("PPid", 1), WireRequired()]
    resident: Annotated[int, ProcfsColumn("VmRSS")] = 0
    peak: Annotated[int, ProcfsColumn("VmHWM")] = 0

    @classmethod
    def tree(cls, process: ProcessIdentity, proc: Path) -> dict[int, ResidentMemory]:
        """A sampled descendant set, guarded by the root's exact process birth. The kernel lists
        each task's children, so only the subtree's status files are read."""
        if not process.alive():
            return {}
        rows: dict[int, ResidentMemory] = {}
        pending = [process.pid]
        while pending:
            pid = pending.pop()
            directory = proc / str(pid)
            try:
                rows[pid] = cls.read(directory)
            except (FileNotFoundError, ProcessLookupError):
                continue
            pending.extend(child for child in cls.children(directory) if child not in rows)
        return rows if process.alive() else {}

    @staticmethod
    def children(directory: Path) -> Iterator[int]:
        """Every task's children: a child forked by a non-leader thread is listed only there."""
        for listing in directory.glob("task/*/children"):
            try:
                yield from map(int, listing.read_text().split())
            except (FileNotFoundError, ProcessLookupError):
                continue


class IdentityMismatchError(ProcessLookupError):
    """A recorded process incarnation is absent or has been replaced."""


class ProcessSighting[Status](ABC):
    """A thread's live presence, answering for the process state its owner has."""

    __slots__ = ()

    @abstractmethod
    def heartbeat_seen(self, last_seen: float) -> Status:
        """The presence when no process is recorded: the heartbeat is the evidence."""

    @abstractmethod
    def process_seen(self, process: ProcessState) -> Status:
        """The presence when a process is recorded for it."""


class ProcessFence[Status](ABC):
    """A stored stop, answering for whether a process still binds it."""

    __slots__ = ()

    @abstractmethod
    def unbound(self) -> Status:
        """The stop when no process binds it."""

    @abstractmethod
    def fenced(self) -> Status:
        """The stop while its process still binds it."""


class NativeBinding[Presentation](ABC):
    """A registry lease that presents its thread natively once a process holds it."""

    __slots__ = ()

    @abstractmethod
    def native_presentation(self, ordinary: Presentation) -> Presentation: ...


class ProcessRestart[Change](ABC):
    """A registration change over a prior incarnation, kept or restarted by its processes."""

    __slots__ = ()

    @property
    @abstractmethod
    def previous_incarnation(self) -> ThreadIncarnation: ...

    @abstractmethod
    def kept(self) -> Change:
        """The change as requested: no process restarts it."""

    @abstractmethod
    def restarted(self) -> Change:
        """The change once a process replaces the prior incarnation's."""


class ProcessState(SubclassUnion, affix=""):
    """An exact recorded process or a worker which has never started."""

    @abstractmethod
    def allows_owner_start(self) -> bool: ...

    def require_owner_startable(self) -> None:
        """Refuse if the process state does not allow starting an owner."""
        raise RelationViolationError("Retired session acquired another process")

    @abstractmethod
    def allows_inactive_stop(self) -> bool: ...

    @abstractmethod
    def require_held_by(self, role: type[ThreadRole]) -> None: ...

    @abstractmethod
    def conflicts_with(self, previous: ProcessState) -> bool: ...

    @abstractmethod
    def pid_label(self) -> str:
        """The process as a person reads it."""

    @abstractmethod
    def registration_change[Change](
        self,
        previous: ProcessState,
        change: ProcessRestart[Change],
        incarnation: ThreadIncarnation,
    ) -> Change: ...

    @abstractmethod
    def restarted_registration[Change](
        self,
        change: ProcessRestart[Change],
        incarnation: ThreadIncarnation,
    ) -> Change: ...

    @abstractmethod
    def native_presentation[Presentation](
        self,
        ordinary: Presentation,
        binding: NativeBinding[Presentation],
    ) -> Presentation: ...

    @abstractmethod
    def applied(self, previous: ProcessState) -> ProcessState: ...

    @abstractmethod
    def offline(self) -> bool: ...

    @abstractmethod
    def require(self, message: str = "No worker process has started") -> ProcessIdentity: ...

    @abstractmethod
    def alive(self) -> bool: ...

    @abstractmethod
    def thread_status[Status](self, presence: ProcessSighting[Status], last_seen: float) -> Status: ...

    @abstractmethod
    def stopped_seen[Status](self, stopped: ProcessFence[Status]) -> Status:
        """A stored stop with no process is stopped; one still bound is a fence."""

    @abstractmethod
    def runs_here(self) -> bool: ...

    @abstractmethod
    def signal(self, signum: int) -> None: ...

    @abstractmethod
    def require_release_by(self, process: ProcessIdentity) -> None: ...

    @abstractmethod
    def held_external_stop(self, release: Callable[[], None], name: str) -> str | None:
        """Stop a CLI endpoint this process holds: the name still for the ordinary stop, if any."""


@dataclass(frozen=True)
class NoProcess(NullMember, ProcessState):
    def allows_owner_start(self) -> bool:
        return True

    def pid_label(self) -> str:
        return "no process"

    def allows_inactive_stop(self) -> bool:
        return True

    def require_held_by(self, role: type[ThreadRole]) -> None:
        """No process is held, so any role may declare it."""

    def conflicts_with(self, previous: ProcessState) -> bool:
        return False

    def registration_change[Change](
        self,
        previous: ProcessState,
        change: ProcessRestart[Change],
        incarnation: ThreadIncarnation,
    ) -> Change:
        return change.kept()

    def restarted_registration[Change](
        self,
        change: ProcessRestart[Change],
        incarnation: ThreadIncarnation,
    ) -> Change:
        return change.kept()

    def native_presentation[Presentation](
        self,
        ordinary: Presentation,
        binding: NativeBinding[Presentation],
    ) -> Presentation:
        return ordinary

    def applied(self, previous: ProcessState) -> ProcessState:
        return previous

    def offline(self) -> bool:
        return False

    def require(self, message: str = "No worker process has started") -> ProcessIdentity:
        raise RelationViolationError(message)

    def alive(self) -> bool:
        return False

    def thread_status[Status](self, presence: ProcessSighting[Status], last_seen: float) -> Status:
        return presence.heartbeat_seen(last_seen)

    def stopped_seen[Status](self, stopped: ProcessFence[Status]) -> Status:
        return stopped.unbound()

    def runs_here(self) -> bool:
        return False

    def signal(self, signum: int) -> None:
        pass

    def require_release_by(self, process: ProcessIdentity) -> None:
        # Stopping before the first start still produces a valid release.
        pass

    def held_external_stop(self, release: Callable[[], None], name: str) -> str | None:
        """Nothing holds the endpoint, so the ordinary stop finishes it on the bus."""
        return name

    def require_owner_startable(self) -> None:
        pass


@dataclass(frozen=True)
class ProcessName:
    """One short kernel-visible name published by the process that owns the role."""

    value: str

    def __post_init__(self) -> None:
        encoded = self.value.encode("utf-8")
        if not encoded or len(encoded) > 15 or not self.value.isprintable():
            raise ValueError("A process name needs 1-15 safe UTF-8 bytes")

    @property
    def encoded(self) -> bytes:
        return self.value.encode("utf-8")

    def publish(self) -> None:
        ProcessPlatform.current().publish_process_name(self)


@dataclass(frozen=True)
class ProcessIdentity(RecordMember, ProcessState):
    pid: int
    start_time: int

    def __post_init__(self) -> None:
        if self.pid <= 0 or self.start_time <= 0:
            raise ValueError("A positive PID and platform start time are required")

    def pid_label(self) -> str:
        return f"pid {self.pid}"

    def memory(self, proc: Path = Path("/proc")) -> ResidentMemory:
        platform = ProcessPlatform.current()
        platform.require(self)
        result = ResidentMemory.read(proc / str(self.pid))
        platform.require(self)
        return result

    @classmethod
    def pid_argument(cls, value: str) -> dict[str, object]:
        return FieldCodec.encode_record(cls.capture(int(value)))

    @classmethod
    def capture(cls, pid: int) -> ProcessIdentity:
        return cls.current() if pid == os.getpid() else ProcessPlatform.current().identity(pid)

    @classmethod
    def current(cls) -> ProcessIdentity:
        """The caller's immutable birth; a fork selects its own PID, not its parent's."""
        return cls._current(os.getpid())

    @staticmethod
    @cache
    def _current(pid: int) -> ProcessIdentity:
        return ProcessPlatform.current().identity(pid)

    def allows_owner_start(self) -> bool:
        return False

    def allows_inactive_stop(self) -> bool:
        return self.runs_here()

    def require_held_by(self, role: type[ThreadRole]) -> None:
        role.require_executable(
            RelationViolationError("A human thread cannot hold an owner process")
        )

    def conflicts_with(self, previous: ProcessState) -> bool:
        return self != previous

    def offline(self) -> bool:
        return not self.alive()

    def native_presentation[Presentation](
        self,
        ordinary: Presentation,
        binding: NativeBinding[Presentation],
    ) -> Presentation:
        return binding.native_presentation(ordinary)

    def applied(self, previous: ProcessState) -> ProcessState:
        return self

    def require(self, message: str = "No worker process has started") -> ProcessIdentity:
        return self

    @staticmethod
    def in_group(pid: int, start_time: int, pgid: int) -> ProcessIdentity:
        return GroupLeader(pid, start_time) if pgid == pid else GroupMember(pid, start_time)

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, ProcessIdentity):
            return NotImplemented
        return (self.pid, self.start_time) == (other.pid, other.start_time)

    def alive(self) -> bool:
        return ProcessPlatform.current().matches(self)

    def arguments(self) -> tuple[str, ...]:
        return ProcessPlatform.current().arguments(self)

    def environment(self) -> dict[str, str]:
        return ProcessPlatform.current().environment(self)

    def require_alive(self) -> ProcessIdentity:
        """Validate this recorded PID and start time against the live process."""
        return ProcessPlatform.current().require(self)

    def runs_here(self) -> bool:
        return os.getpid() == self.pid

    def signal(self, signum: int) -> None:
        ProcessPlatform.current().send(self, signum)

    def lineage(self) -> Iterator[ProcessIdentity]:
        """This incarnation and its exact ancestors, ending at PID 1."""
        platform = ProcessPlatform.current()
        current = self
        while True:
            yield current
            if current.pid == 1:
                return
            current = platform.parent_identity(current.pid)

    def require_ancestor_of(self, pid: int) -> None:
        """A supplied process is authority only for its actual descendant."""
        platform = ProcessPlatform.current()
        platform.require(self)
        if self in platform.identity(pid).lineage():
            return
        raise IdentityMismatchError("The declared process is not an ancestor of this hook")

    async def wait_exited(self) -> None:
        await ProcessPlatform.current().wait_exited(self)

    def require_release_by(self, process: ProcessIdentity) -> None:
        if self != process:
            raise RelationViolationError("Only the registered owner may release itself.")

    def held_external_stop(self, release: Callable[[], None], name: str) -> str | None:
        """A live holder (a CLI bridge or the connector's inbox watch) serves no owner runtime to
        retire, so its binding is released for it. A dead holder left a binding the ordinary stop
        finishes."""
        if not self.alive():
            return name
        release()
        return None

    def thread_status[Status](self, presence: ProcessSighting[Status], last_seen: float) -> Status:
        return presence.process_seen(self)

    def stopped_seen[Status](self, stopped: ProcessFence[Status]) -> Status:
        return stopped.fenced()

    def registration_change[Change](
        self,
        previous: ProcessState,
        change: ProcessRestart[Change],
        incarnation: ThreadIncarnation,
    ) -> Change:
        return previous.restarted_registration(change, incarnation)

    def restarted_registration[Change](
        self,
        change: ProcessRestart[Change],
        incarnation: ThreadIncarnation,
    ) -> Change:
        return change.restarted() if incarnation != change.previous_incarnation else change.kept()

    def members(self, platform: ProcessOperations) -> tuple[ProcessIdentity, ...]:
        return ()  # A stored, exited identity cannot grant group ownership.


NO_PROCESS = NoProcess()


class GroupLeader(ProcessIdentity, declared_name=None):
    def members(self, platform: ProcessOperations) -> tuple[ProcessIdentity, ...]:
        return tuple(
            member
            for member in platform.members_of_group(self.pid)
            if member.start_time >= self.start_time
        )


class GroupMember(ProcessIdentity, declared_name=None):
    def members(self, platform: ProcessOperations) -> tuple[ProcessIdentity, ...]:
        return (self,) if platform.matches(self) else ()


class PidfdHandles:
    @staticmethod
    def open_pidfd(pid: int) -> int:
        """Use libc when a portable Python build omitted Linux wrappers."""
        if hasattr(os, "pidfd_open"):
            return os.pidfd_open(pid)
        libc = ctypes.CDLL(None, use_errno=True)
        function = getattr(libc, "pidfd_open", None)
        if function is None:
            raise NotImplementedError("Linux libc pidfd_open unavailable")
        function.argtypes = (ctypes.c_int, ctypes.c_uint)
        function.restype = ctypes.c_int
        descriptor = function(pid, 0)
        if descriptor < 0:
            code = ctypes.get_errno()
            raise OSError(code, os.strerror(code))
        return int(descriptor)

    @staticmethod
    def signal_pidfd(pidfd: int, sig: int) -> None:
        if hasattr(signal, "pidfd_send_signal"):
            signal.pidfd_send_signal(pidfd, sig)
            return
        libc = ctypes.CDLL(None, use_errno=True)
        function = getattr(libc, "pidfd_send_signal", None)
        if function is None:
            raise NotImplementedError("Linux libc pidfd_send_signal unavailable")
        function.argtypes = (ctypes.c_int, ctypes.c_int, ctypes.c_void_p, ctypes.c_uint)
        function.restype = ctypes.c_int
        if function(pidfd, sig, None, 0) < 0:
            code = ctypes.get_errno()
            raise OSError(code, os.strerror(code))


class ProcessOperations(HostFilesystem, ABC):
    """OS process inspection, liveness, naming and signalling without child spawning."""

    @abstractmethod
    def require_watched_procfs(self, refusal: Exception) -> None: ...

    def terminate_group(self, identity: ProcessIdentity) -> None:
        self.signal_group(identity, signal.SIGTERM)

    def force_group(self, identity: ProcessIdentity) -> None:
        self.signal_group(identity, signal.SIGKILL)

    @abstractmethod
    def identity(self, pid: int) -> ProcessIdentity: ...

    def started_at(self, identity: ProcessIdentity) -> float:
        """This recorded process's birth on the monotonic clock."""
        raise NotImplementedError("This platform does not expose process elapsed time")

    @abstractmethod
    def arguments(self, process: ProcessIdentity) -> tuple[str, ...]: ...

    @abstractmethod
    def environment(self, process: ProcessIdentity) -> dict[str, str]: ...

    @abstractmethod
    def process_name(self, pid: int) -> str: ...

    def publish_process_name(self, name: ProcessName) -> None:
        """Keep the inherited executable name on platforms without a naming operation."""
        return None

    def parent_identity(self, pid: int) -> ProcessIdentity:
        raise NotImplementedError("This platform does not expose exact parent identities")

    async def wait_exited(self, identity: ProcessIdentity) -> None:
        """Wait for one incarnation's exit; members with a loop-readable handle override this."""
        await asyncio.to_thread(self.wait_any_exited, (identity,), math.inf)

    @abstractmethod
    def wait_any_exited(
        self, identities: tuple[ProcessIdentity, ...], timeout: float,
    ) -> None:
        """Wait for a member's exit or the caller's remaining deadline."""

    def matches(self, identity: ProcessIdentity) -> bool:
        if identity.runs_here():
            return identity == ProcessIdentity.current()
        try:
            return self.identity(identity.pid) == identity
        except ProcessLookupError:
            return False

    def require(self, identity: ProcessIdentity) -> ProcessIdentity:
        with suppress(ProcessLookupError):
            current = self.identity(identity.pid)
            if current == identity:
                return current
        raise IdentityMismatchError(f"Process incarnation changed: {identity.pid}")

    def send(self, identity: ProcessIdentity, signum: int) -> None:
        self.require(identity)
        os.kill(identity.pid, signum)

    def group_members(self, leader: ProcessIdentity) -> tuple[ProcessIdentity, ...]:
        try:
            current = self.identity(leader.pid)
        except ProcessLookupError:
            return leader.members(self)
        if current != leader:
            raise IdentityMismatchError(f"Process incarnation changed: {leader.pid}")
        return current.members(self)

    def signal_group(self, leader: ProcessIdentity, signum: int) -> None:
        # Snapshot identities, then signal each exact member. Never signal a
        # numeric group after its leader may have been reaped and reused.
        signalled = 0
        for member in self.group_members(leader):
            try:
                self.send(member, signum)
            except ProcessLookupError:
                continue
            signalled += 1
        if not signalled and self.matches(leader):
            raise RuntimeError(f"Live process {leader.pid} was not signalled")

    def parent_death_binding(self) -> int:
        """Darwin has no parent-death signal: its exec gate binds no launcher."""
        return 0

    @abstractmethod
    def members_of_group(self, pgid: int) -> tuple[ProcessIdentity, ...]: ...


@dataclass(frozen=True)
class LinuxProcessRecord:
    identity: ProcessIdentity
    group: int
    parent: int
    flags: int = 0


class LinuxProcessOperations(PidfdHandles, LinuxHostFilesystem, ProcessOperations):
    def require_watched_procfs(self, refusal: Exception) -> None:
        return None

    def parent_death_binding(self) -> int:
        """The exec gate arms PR_SET_PDEATHSIG and binds to this launcher's PID."""
        return os.getpid()

    @staticmethod
    def _stat(pid: int) -> LinuxProcessRecord:
        """One process as the kernel has it now. A process changes group at exec and its PID
        is reused after it dies, so no earlier read answers for a later one."""
        try:
            # comm can contain whitespace and ')'; fields after its final ')'
            # start at field 3. Kernel starttime is field 22, pgrp is field 5,
            # flags field 9 (0-indexed within the post-comm split: 6).
            fields = Path(f"/proc/{pid}/stat").read_text().rsplit(") ", 1)[1].split()
        except FileNotFoundError:
            raise ProcessLookupError(pid) from None
        if fields[0] in {"Z", "X"}:
            raise ProcessLookupError(pid)
        group = int(fields[2])
        return LinuxProcessRecord(
            ProcessIdentity.in_group(pid, int(fields[19]), group),
            group,
            int(fields[1]),
            flags=int(fields[6]),
        )

    def identity(self, pid: int) -> ProcessIdentity:
        return self._stat(pid).identity

    def started_at(self, identity: ProcessIdentity) -> float:
        started = identity.start_time / os.sysconf("SC_CLK_TCK")
        age = time.clock_gettime(time.CLOCK_BOOTTIME) - started
        return time.monotonic() - age

    def arguments(self, process: ProcessIdentity) -> tuple[str, ...]:
        return self._proc_cmdline(process.pid)

    def environment(self, process: ProcessIdentity) -> dict[str, str]:
        try:
            raw = Path(f"/proc/{process.pid}/environ").read_bytes()
        except FileNotFoundError:
            raise ProcessLookupError(process.pid) from None
        values = (item.split(b"=", 1) for item in raw.split(b"\0") if b"=" in item)
        return {os.fsdecode(key): os.fsdecode(value) for key, value in values}

    def process_name(self, pid: int) -> str:
        try:
            return Path(f"/proc/{pid}/comm").read_text().strip()
        except FileNotFoundError:
            raise ProcessLookupError(pid) from None

    def publish_process_name(self, name: ProcessName) -> None:
        operation = ctypes.CDLL(None, use_errno=True).prctl
        operation.argtypes = (
            ctypes.c_int,
            ctypes.c_char_p,
            ctypes.c_ulong,
            ctypes.c_ulong,
            ctypes.c_ulong,
        )
        operation.restype = ctypes.c_int
        if operation(PR_SET_NAME, name.encoded, 0, 0, 0):
            code = ctypes.get_errno()
            raise OSError(code, os.strerror(code))

    def _lock_holder_command(self, pid: int) -> tuple[str, ...]:
        return self.arguments(self.identity(pid))

    def parent_identity(self, pid: int) -> ProcessIdentity:
        return self.identity(self._stat(pid).parent)

    async def wait_exited(self, identity: ProcessIdentity) -> None:
        try:
            descriptor = self.open_pidfd(identity.pid)
        except ProcessLookupError:
            return
        try:
            self.require(identity)
            loop = asyncio.get_running_loop()
            exited = loop.create_future()

            def observe() -> None:
                if not exited.done():
                    exited.set_result(None)

            loop.add_reader(descriptor, observe)
            try:
                await exited
            finally:
                loop.remove_reader(descriptor)
        except ProcessLookupError:
            return
        finally:
            os.close(descriptor)

    def wait_any_exited(
        self, identities: tuple[ProcessIdentity, ...], timeout: float,
    ) -> None:
        descriptors: list[int] = []
        try:
            pending = select.poll()
            for identity in identities:
                try:
                    descriptor = self.open_pidfd(identity.pid)
                    descriptors.append(descriptor)
                    current = self.identity(identity.pid)
                except ProcessLookupError:
                    return
                if current != identity:
                    return  # Another incarnation holds the pid: this member exited.
                pending.register(descriptor, select.POLLIN)
            pending.poll(None if math.isinf(timeout) else max(0, math.ceil(timeout * 1000)))
        finally:
            for descriptor in descriptors:
                os.close(descriptor)

    def members_of_group(self, pgid: int) -> tuple[ProcessIdentity, ...]:
        """The kernel answers an empty group in one call; only a live one walks /proc."""
        try:
            os.killpg(pgid, 0)
        except ProcessLookupError:
            return ()
        except PermissionError:
            pass
        members = []
        for entry in Path("/proc").iterdir():
            if entry.name.isdecimal():
                with suppress(ProcessLookupError):
                    record = self._stat(int(entry.name))
                    if record.group == pgid:
                        members.append(record.identity)
        return tuple(members)

    def send(self, identity: ProcessIdentity, signum: int) -> None:
        # Bind first; recheck start time against the pidfd-bound incarnation
        # before signaling. A concurrent exit can never target a reused PID.
        descriptor = self.open_pidfd(identity.pid)
        try:
            self.require(identity)
            self.signal_pidfd(descriptor, signum)
        finally:
            os.close(descriptor)


class AndroidProcessOperations(AndroidHostFilesystem, LinuxProcessOperations):
    """Termux's Python names Android; its process and file operations use the Linux kernel."""


class DarwinProcessOperations(ProcessOperations):
    """libproc exposes microsecond birth times, unlike formatted ps output."""

    def require_watched_procfs(self, refusal: Exception) -> None:
        raise refusal

    class ProcessInfo(ctypes.Structure):
        # External Darwin proc_bsdinfo ABI, from xnu/bsd/sys/proc_info.h.
        _fields_ = [
            (name, ctypes.c_uint32)
            for name in (
                "flags",
                "status",
                "xstatus",
                "pid",
                "ppid",
                "uid",
                "gid",
                "ruid",
                "rgid",
                "svuid",
                "svgid",
                "reserved",
            )
        ] + [
            ("comm", ctypes.c_char * 16),
            ("name", ctypes.c_char * 32),
            ("nfiles", ctypes.c_uint32),
            ("pgid", ctypes.c_uint32),
            ("pjobc", ctypes.c_uint32),
            ("tdev", ctypes.c_uint32),
            ("tpgid", ctypes.c_uint32),
            ("nice", ctypes.c_int32),
            ("start_seconds", ctypes.c_uint64),
            ("start_microseconds", ctypes.c_uint64),
        ]

    def __init__(self) -> None:
        self.libproc = ctypes.CDLL("/usr/lib/libproc.dylib", use_errno=True)
        self.libproc.proc_pidinfo.argtypes = (
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_uint64,
            ctypes.c_void_p,
            ctypes.c_int,
        )
        self.libproc.proc_pidinfo.restype = ctypes.c_int
        self.libproc.proc_listpids.argtypes = (
            ctypes.c_uint32,
            ctypes.c_uint32,
            ctypes.c_void_p,
            ctypes.c_int,
        )
        self.libproc.proc_listpids.restype = ctypes.c_int

    def identity(self, pid: int) -> ProcessIdentity:
        info = self.ProcessInfo()
        size = self.libproc.proc_pidinfo(pid, 3, 0, ctypes.byref(info), ctypes.sizeof(info))
        if size != ctypes.sizeof(info):
            code = ctypes.get_errno()
            if code == 3:  # ESRCH, the actual OS absence result.
                raise ProcessLookupError(pid)
            raise OSError(code, os.strerror(code))
        if info.status == 5:  # SZOMB: exited, awaiting reap.
            raise ProcessLookupError(pid)
        return ProcessIdentity.in_group(
            pid,
            info.start_seconds * 1_000_000 + info.start_microseconds,
            info.pgid,
        )

    def started_at(self, identity: ProcessIdentity) -> float:
        return time.monotonic() - (time.time() - identity.start_time / 1_000_000)

    def arguments(self, process: ProcessIdentity) -> tuple[str, ...]:
        raise NotImplementedError(f"{type(self).__name__} does not read process arguments")

    def environment(self, process: ProcessIdentity) -> dict[str, str]:
        raise NotImplementedError(f"{type(self).__name__} does not read process environment")

    def process_name(self, pid: int) -> str:
        raise NotImplementedError(f"{type(self).__name__} does not read process names")

    def members_of_group(self, pgid: int) -> tuple[ProcessIdentity, ...]:
        # proc_listpids returns bytes. Grow until one query fits; never mistake
        # a full buffer for a complete process-group observation.
        capacity = 16
        while True:
            buffer = (ctypes.c_int * capacity)()
            size = self.libproc.proc_listpids(2, pgid, buffer, ctypes.sizeof(buffer))
            if size < 0:
                code = ctypes.get_errno()
                raise OSError(code, os.strerror(code))
            if size < ctypes.sizeof(buffer):
                break
            capacity *= 2
        members = []
        for pid in buffer[: size // ctypes.sizeof(ctypes.c_int)]:
            if pid > 0:
                with suppress(ProcessLookupError):
                    members.append(self.identity(pid))
        return tuple(members)

    def wait_any_exited(
        self, identities: tuple[ProcessIdentity, ...], timeout: float,
    ) -> None:
        with select.kqueue() as pending:
            events = [
                select.kevent(
                    identity.pid,
                    filter=select.KQ_FILTER_PROC,
                    flags=select.KQ_EV_ADD | select.KQ_EV_ONESHOT,
                    fflags=select.KQ_NOTE_EXIT,
                )
                for identity in identities
            ]
            for identity in identities:
                try:
                    current = self.identity(identity.pid)
                except ProcessLookupError:
                    return
                if current != identity:
                    return  # Another incarnation holds the pid: this member exited.
            try:
                returned = pending.control(
                    events, 1, None if math.isinf(timeout) else max(0, timeout),
                )
                for event in returned:
                    if event.flags & select.KQ_EV_ERROR:
                        raise OSError(event.data, os.strerror(event.data))
            except ProcessLookupError:
                return


class ProcessPlatform(CurrentPlatform, ProcessOperations, DeclaredFamily, affix="ProcessPlatform"):
    """Lightweight OS declaration for callers needing process identity or inspection."""


class LinuxProcessPlatform(LinuxProcessOperations, ProcessPlatform):
    """Linux process inspection and filesystem platform."""


class AndroidProcessPlatform(AndroidProcessOperations, LinuxProcessPlatform):
    """Android process inspection and filesystem platform."""


class DarwinProcessPlatform(DarwinProcessOperations, ProcessPlatform):
    """Darwin process inspection and filesystem platform."""
