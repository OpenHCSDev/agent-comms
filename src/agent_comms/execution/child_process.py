"""Identity-bound child ownership, process-group retirement and bounded runs.

Linux pidfd operations are lifted from compaction_child_watchdog. Process
identity is captured before releasing the exec gate, including for short jobs.
"""

from __future__ import annotations

import asyncio
import fcntl
import json
import math
import multiprocessing
import os
import pwd
import signal
import stat
import subprocess
import sys
import termios
import threading
import time
from abc import (
    ABC,
    abstractmethod,
)
from collections.abc import (
    Callable,
    Generator,
    Iterable,
    Mapping,
)
from concurrent.futures import (
    Future,
    ProcessPoolExecutor,
    wait,
)
from contextlib import (
    AbstractContextManager,
    ExitStack,
    asynccontextmanager,
    contextmanager,
    nullcontext,
    suppress,
)
from contextvars import copy_context
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import (
    IO,
    Any,
    ClassVar,
    NoReturn,
)

from metaclass_registry.declared_family import DeclaredFamily

from agent_comms.errors import RelationViolationError
from agent_comms.execution.child_outcome import (
    ChildOutcome,
    DetachedExitOutcome,
    FailedToStartOutcome,
    ForcedStopOutcome,
    TimedOutOutcome,
)
from agent_comms.execution.host_platform import (
    CurrentPlatform,
    RelayEnding as RelayEnding,
)
from agent_comms.execution.async_retirement import (
    AsyncWork,
    ChildRetirementCancelled,
    ChildRetirementFailed,
    join_retirement,
)
from agent_comms.execution.host_platform import AndroidHostFilesystem
from agent_comms.execution.process_identity import (
    IS_POSIX,
    STOP_GRACE_SECONDS,
)
from zmqruntime.remote_access import (
    DEFAULT_WORKER_INITIALIZER,
    BoundWorkerInitializer,
    ForkedTemplate,
    ForkedWorkers,
    HelperWorkers,
    SpawnedWorkers,
    WorkerInitializer,
)
from agent_comms.execution.launch_runtime import (
    INHERITED_ENVIRONMENT,
    LaunchRuntime,
    RestoredRuntime,
)
from agent_comms.execution.process_platform import (
    DarwinProcessOperations,
    LinuxProcessOperations,
    ProcessIdentity,
    ProcessName,
    ProcessOperations,
    SessionLeader,
)
from agent_comms.execution.systemd_unit import AgentsSlice, SystemdUnit
from agent_comms.installer.native_build_inputs import (
    AsyncStdioOptions,
    ChildStdio,
    ConfiguredChildStdio,
    DetachedChildStdio,
    GitLaunch,
    StdioOptions,
)
from python_introspect.nominal.field_codec import FieldCodec, Id128
from python_introspect.nominal.sealed import Sealed
from agent_comms.storage.locked_store import ClosableResource



@dataclass(frozen=True)
class ResidentScope:
    """Default resident daemon scope: survives launcher exit and sibling OOMs."""

    def wrap(self, manager: ResidentManager, command: tuple[str, ...]) -> tuple[str, ...]:
        return manager.command(command)


@dataclass(frozen=True)
class BoundedScope(ResidentScope):
    """Named ephemeral scope with kernel-enforced deadline, OOM kill, and memory ceiling."""

    unit: str
    seconds: float

    def wrap(self, manager: ResidentManager, command: tuple[str, ...]) -> tuple[str, ...]:
        return manager.bounded_command(self.unit, command, seconds=self.seconds)


class Platform(CurrentPlatform, ProcessOperations, DeclaredFamily, affix="Platform"):
    def launch(
        self, command: tuple[str, ...], pass_fds: tuple[int, ...], runtime: LaunchRuntime,
        lifetime: type[ChildLifetime], scope: ResidentScope = ResidentScope(),
    ) -> ChildLaunch:
        return ChildLaunch(self, command, pass_fds, runtime, lifetime, scope=scope)

    def worker_start(self) -> WorkerStart:
        """The platform's way to get worker processes: fresh interpreters."""
        return SpawnedHelper()


class LinuxPlatform(LinuxProcessOperations, Platform):
    """Linux child launching and process inspection platform."""


class AndroidPlatform(AndroidHostFilesystem, LinuxPlatform):
    """Termux's Python names Android; its process and file operations use the Linux kernel."""

    def worker_start(self) -> WorkerStart:
        """An Android app's Python is built without named semaphores (bionic has none), so
        it can build no process pool. Termux adds them, and forks serve it as well."""
        return ForkedStart()


class DarwinPlatform(DarwinProcessOperations, Platform):
    """libproc exposes microsecond birth times, unlike formatted ps output."""


class UnitActivity(DeclaredFamily, affix="Unit"):
    """systemd's ActiveState of a unit, an external contract decoded once by its spelling."""

    @classmethod
    def ended(cls) -> bool:
        """Whether the unit has stopped running, cleanly or not."""
        return False

    @classmethod
    def serving(cls) -> bool:
        """Whether ``systemctl is-active`` counts the unit as running."""
        return False


class EndedUnit(UnitActivity, declared_name=None):
    @classmethod
    def ended(cls) -> bool:
        return True


class ServingUnit(UnitActivity, declared_name=None):
    @classmethod
    def serving(cls) -> bool:
        return True


class ActiveUnit(ServingUnit): ...


class ReloadingUnit(ServingUnit): ...


class RefreshingUnit(ServingUnit): ...


class ActivatingUnit(UnitActivity): ...


class DeactivatingUnit(UnitActivity): ...


class MaintenanceUnit(UnitActivity): ...


class InactiveUnit(EndedUnit): ...


class FailedUnit(EndedUnit): ...


class ResidentManager(DeclaredFamily, affix="Manager"):
    """What owns this home's units, and a handed-off resident once its launcher is gone: a
    host fact, decoded once, and the only caller of ``systemctl`` and ``systemd-run``.

    Leaving the launcher's process tree is not enough when the launcher is itself a systemd
    unit: ending that unit signals its whole cgroup, setsid and the reparent to init included.
    """

    @staticmethod
    def current(environment: Mapping[str, str] = os.environ) -> ResidentManager:
        """Admit the UID's own home before discovering its manager. Explicit runtime
        directories are never replaced; only an absent address uses the UID's standard
        directory. Both the directory and manager socket must belong to that UID."""
        uid = os.getuid()
        home = Path(pwd.getpwuid(uid).pw_dir).resolve()
        if Path(environment.get("HOME", str(home))).resolve() != home:
            return NoResidentManager()
        runtime = Path(environment.get("XDG_RUNTIME_DIR", f"/run/user/{uid}"))
        if not runtime.is_absolute():
            return NoResidentManager()
        runtime = runtime.resolve()
        try:
            directory = runtime.stat()
            socket = (runtime / "systemd/private").stat()
        except (FileNotFoundError, NotADirectoryError, PermissionError):
            return NoResidentManager()
        if directory.st_uid == uid and socket.st_uid == uid and stat.S_ISSOCK(socket.st_mode):
            return SystemdUserManager(runtime)
        return NoResidentManager()

    def command(self, command: tuple[str, ...]) -> tuple[str, ...]:
        """A host with no manager owns the resident only through its process tree."""
        return command

    def bounded_command(
        self, unit: str, command: tuple[str, ...], *, seconds: float,
    ) -> tuple[str, ...]:
        """A host with no manager places a bounded run the same way as any resident."""
        return self.command(command)

    def stop_scope(self, unit: str) -> None:
        """Teardown of a named scope is a no-op when no user manager owns it."""

    def handoff_environment(self, environment: Mapping[str, str]) -> dict[str, str]:
        """Keep the environment required to reach the selected resident manager."""
        return dict(environment)

    def activity(self, unit: str) -> type[UnitActivity]:
        """No manager runs a unit for this home."""
        return InactiveUnit

    def loads(self, unit: str, definition: Path) -> bool:
        """Whether the manager runs ``unit`` from this home's own ``definition``."""
        return False

    def main_pid(self, unit: str, definition: Path) -> int:
        """The process of the unit loaded from ``definition``; zero for any other."""
        return 0

    def listed(self, pattern: str) -> tuple[str, ...]:
        """The names of the active units matching ``pattern``."""
        return ()

    def reload(self) -> None:
        """Load this home's unit definitions; no manager reads a home it does not serve."""

    def install(self, unit: type[SystemdUnit], arguments: tuple[str, ...] = (), *,
                home: Path) -> None:
        """Publish a unit and its declared prerequisites, then load them together."""
        if self.write_unit(unit, arguments, home=home):
            self.reload()

    def required_units(self) -> tuple[type[SystemdUnit], ...]:
        return ()

    def prepare_units(self, *, home: Path) -> None:
        """Install the manager's declared launch prerequisites before releasing a child."""
        for required in self.required_units():
            self.install(required, home=home)

    def write_unit(self, unit: type[SystemdUnit], arguments: tuple[str, ...] = (), *,
                   home: Path) -> bool:
        changed = False
        for required in unit.required_units():
            changed |= self.write_unit(required, home=home)
        destination = unit.unit_file(home)
        definition = unit.unit_text(arguments)
        if not destination.is_file() or destination.read_text(encoding="utf-8") != definition:
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_text(definition, encoding="utf-8")
            changed = True
        return changed

    def control(self, *arguments: str) -> None:
        """Start, stop, enable or disable the manager's units."""
        raise RelationViolationError(
            f"{Path.home()} is not the user's own home, so no user manager belongs to it; "
            f"refused systemctl {' '.join(arguments)}")

    def transient(self, unit: str, command: tuple[str, ...], *, cwd: Path, stdin: Path,
                  stdout: Path, stderr: Path, inherited: tuple[str, ...],
                  assigned: Mapping[str, str], wait: bool) -> None:
        """Run ``command`` as ``unit``, so stopping its caller cannot cut it short; ``wait``
        follows it to its end and raises on its failure. Without a manager only a caller
        that waits can own it."""
        if not wait:
            raise RelationViolationError(
                f"{Path.home()} has no user manager to keep {unit} past its caller")
        environment = {name: os.environ[name] for name in inherited if name in os.environ}
        # As under systemd-run, the unit gets exactly these variables, its import path included.
        with (stdin.open("rb") as given, stdout.open("wb") as answer, stderr.open("wb") as errors,
              SpawnedProcess.launch(command, cwd=cwd, env={**environment, **assigned},
                                    stdio=ConfiguredChildStdio(stdin=given, stdout=answer, stderr=errors),
                                    runtime=RestoredRuntime(Path(command[0]))) as child):
            returncode = child.process.wait()
        if returncode:
            raise subprocess.CalledProcessError(returncode, command)


@dataclass(frozen=True)
class NoResidentManager(ResidentManager): ...


@dataclass(frozen=True)
class SystemdUserManager(ResidentManager):
    """The admitted connection, retained for every command and resident handoff. The user
    manager owns each resident in its own scope; ``systemd-run --scope`` execs in place."""

    runtime_directory: Path

    def command(self, command: tuple[str, ...]) -> tuple[str, ...]:
        return (
            *AgentsSlice.run_prefix(), "--scope",
            f"--unit=agent-comms-resident-{Id128.mint()}",
            "--property=OOMPolicy=continue",
            "--", *command,
        )

    def bounded_command(
        self, unit: str, command: tuple[str, ...], *, seconds: float,
    ) -> tuple[str, ...]:
        runtime_seconds = max(1, math.ceil(seconds))
        return (
            *AgentsSlice.run_prefix(), "--scope",
            f"--unit={unit}",
            "--property=OOMPolicy=kill",
            f"--property=RuntimeMaxSec={runtime_seconds}",
            f"--property=MemoryMax={AgentsSlice.background_run_memory_max}",
            "--", *command,
        )

    def stop_scope(self, unit: str) -> None:
        subprocess.run(
            ("systemctl", "--user", "stop", "--no-block", unit),
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=self.handoff_environment(os.environ),
        )

    def handoff_environment(self, environment: Mapping[str, str]) -> dict[str, str]:
        return {**environment, "XDG_RUNTIME_DIR": str(self.runtime_directory),
                "DBUS_SESSION_BUS_ADDRESS": f"unix:path={self.runtime_directory}/bus"}

    def required_units(self) -> tuple[type[SystemdUnit], ...]:
        return (AgentsSlice,)

    def shown(self, unit: str, name: str) -> str:
        return subprocess.check_output(
            ("systemctl", "--user", "show", "-p", name, "--value", unit), text=True,
            env=self.handoff_environment(os.environ),
        ).strip()

    def activity(self, unit: str) -> type[UnitActivity]:
        return UnitActivity.member_named(self.shown(unit, "ActiveState"))

    def loads(self, unit: str, definition: Path) -> bool:
        """The manager belongs to the UID, not HOME; the same name loaded from another
        directory is not this home's unit."""
        return (definition.is_file()
                and Path(self.shown(unit, "FragmentPath")).resolve() == definition.resolve())

    def main_pid(self, unit: str, definition: Path) -> int:
        return int(self.shown(unit, "MainPID")) if self.loads(unit, definition) else 0

    def listed(self, pattern: str) -> tuple[str, ...]:
        listed = subprocess.check_output(
            ("systemctl", "--user", "list-units", pattern, "--state=active", "--plain",
             "--no-legend"), text=True, env=self.handoff_environment(os.environ))
        return tuple(line.split()[0] for line in listed.splitlines() if line.strip())

    def reload(self) -> None:
        self.control("daemon-reload")

    def control(self, *arguments: str) -> None:
        subprocess.run(("systemctl", "--user", *arguments), check=True,
                       env=self.handoff_environment(os.environ))

    def transient(self, unit: str, command: tuple[str, ...], *, cwd: Path, stdin: Path,
                  stdout: Path, stderr: Path, inherited: tuple[str, ...],
                  assigned: Mapping[str, str], wait: bool) -> None:
        """systemd-run copies each inherited value from this connection's environment,
        including a runtime directory discovered without an ambient XDG value."""
        self.prepare_units(home=Path.home())
        subprocess.run(
            (*AgentsSlice.run_prefix(), *(("--wait",) if wait else ()),
             f"--unit={unit}", f"--working-directory={cwd}",
             f"--property=StandardInput=file:{stdin}",
             f"--property=StandardOutput=file:{stdout}",
             f"--property=StandardError=file:{stderr}",
             *(f"--setenv={name}" for name in inherited),
             *(f"--setenv={name}={value}" for name, value in assigned.items()), *command),
            check=True, env=self.handoff_environment(os.environ),
        )


class StatusPopen(subprocess.Popen[bytes]):
    """Keep the OS wait status at Popen's sole reaping boundary."""

    wait_status: int = -1

    def _handle_exitstatus(
        self, sts: int,
        # Pinned CPython's POSIX hook exists at runtime but is omitted by typeshed.
        _del_safe: object = subprocess._del_safe,  # type: ignore[attr-defined]
        _original: Callable[[subprocess.Popen[bytes], int, object], None] = subprocess.Popen._handle_exitstatus,  # type: ignore[attr-defined]
    ) -> None:
        # Popen calls this under its waitpid lock, including during finalization.
        self.wait_status = sts
        _original(self, sts, _del_safe)


class ChildLifetime(DeclaredFamily, affix="Lifetime"):
    """Whether a launched child may outlive the process that launched it."""

    @classmethod
    def is_handoff(cls) -> bool:
        return False

    @classmethod
    def environment(cls, environment: Mapping[str, str]) -> Mapping[str, str]:
        return environment

    @classmethod
    def command(
        cls, command: tuple[str, ...], scope: ResidentScope = ResidentScope(),
    ) -> tuple[str, ...]:
        """The command the exec gate executes; a child bound to its launcher runs it as given."""
        return command

    @classmethod
    def capture_identity(cls, pid: int) -> ProcessIdentity:
        return Platform.current().identity(pid)

    @classmethod
    def spawned_type(cls) -> type[SpawnedProcess]:
        return SpawnedProcess

    @classmethod
    def attached_type(cls) -> type[AttachedChild]:
        return AttachedChild

    @classmethod
    def spawned(cls, process: StatusPopen, descriptor: int) -> SpawnedProcess:
        return cls.spawned_type()(process, cls.capture_identity(process.pid))

    @classmethod
    async def spawned_async(cls, process: asyncio.subprocess.Process, descriptor: int) -> AttachedChild:
        return cls.attached_type()(process, cls.capture_identity(process.pid))

    @classmethod
    @abstractmethod
    def launcher(cls, platform: Platform) -> int:
        """The PID the exec gate binds the child's life to; zero binds none."""


class DiesWithLauncherLifetime(ChildLifetime):
    """Every child by default: a killed launcher cannot leave it running under init.

    The kernel signal follows the launching thread, so the thread that launches
    the child must outlive it, as the event loop and a pool worker's task do.
    """

    @classmethod
    def launcher(cls, platform: Platform) -> int:
        return platform.parent_death_binding()


class TerminalLifetime(DiesWithLauncherLifetime):
    """A terminal's jobs may change process group but still belong to its session."""

    @classmethod
    def capture_identity(cls, pid: int) -> ProcessIdentity:
        return SessionLeader.owned(super().capture_identity(pid), Platform.current())


class OutlivesLauncherLifetime(ChildLifetime):
    """A resident the launcher hands off, such as a worker, a watcher or a bridge."""

    @classmethod
    def is_handoff(cls) -> bool:
        return True

    @classmethod
    def environment(cls, environment: Mapping[str, str]) -> Mapping[str, str]:
        return ResidentManager.current().handoff_environment(environment)

    @classmethod
    def command(
        cls, command: tuple[str, ...], scope: ResidentScope = ResidentScope(),
    ) -> tuple[str, ...]:
        manager = ResidentManager.current()
        manager.prepare_units(home=Path.home())
        return scope.wrap(manager, command)

    @staticmethod
    def resident(descriptor: int) -> ProcessIdentity:
        encoded = os.read(descriptor, 64)
        if not encoded:
            raise ChildProcessError("Exec gate exited without handing off its resident")
        return Platform.current().identity(int(encoded))

    @classmethod
    def spawned(cls, process: StatusPopen, descriptor: int) -> SpawnedProcess:
        try:
            identity = cls.resident(descriptor)
        finally:
            returncode = process.wait()
        if returncode != 0:
            raise ChildProcessError("Resident handoff failed")
        return HandedOffProcess(process, identity)

    @classmethod
    async def spawned_async(cls, process: asyncio.subprocess.Process, descriptor: int) -> AttachedChild:
        try:
            identity = await asyncio.to_thread(cls.resident, descriptor)
        finally:
            returncode = await process.wait()
        if returncode != 0:
            raise ChildProcessError("Resident handoff failed")
        return HandedOffAttachedChild(process, identity)

    @classmethod
    def launcher(cls, platform: Platform) -> int:
        return 0


class ChildLaunch(ClosableResource):
    def __init__(self, platform: Platform, command: tuple[str, ...],
                 pass_fds: tuple[int, ...], runtime: LaunchRuntime,
                 lifetime: type[ChildLifetime], scope: ResidentScope = ResidentScope()):
        self.runtime = runtime
        self.platform = platform
        self.command = command
        self.pass_fds = pass_fds
        self.lifetime = lifetime
        self.scope = scope
        self.read_fd, self.write_fd = os.pipe()
        self.error_r, error_w = os.pipe()
        self.error_writer = os.fdopen(error_w, "wb", buffering=0)
        self.identity_r, identity_w = os.pipe()
        self.identity_writer = os.fdopen(identity_w, "wb", buffering=0)

    def argv(self, stdio: ChildStdio) -> tuple[str, ...]:
        return (
            str(LaunchRuntime.running().interpreter),
            str(Path(__file__).with_name("exec_gate.py")),
            str(self.read_fd),
            str(self.error_writer.fileno()),
            str(self.lifetime.launcher(self.platform)),
            str(int(self.lifetime.is_handoff())),
            str(self.identity_writer.fileno()),
            str(stdio.controlling_terminal_fd),
            *self.lifetime.command(self.command, self.scope),
        )

    @property
    def options(self) -> dict:
        return {
            "start_new_session": True,
            "pass_fds": (self.read_fd, self.error_writer.fileno(),
                         self.identity_writer.fileno(), *self.pass_fds),
        }

    def spawned(self, process: StatusPopen) -> SpawnedProcess:
        self.identity_writer.close()
        return self.lifetime.spawned(process, self.identity_r)

    async def spawned_async(self, process: asyncio.subprocess.Process) -> AttachedChild:
        self.identity_writer.close()
        return await self.lifetime.spawned_async(process, self.identity_r)

    def spawn(
        self,
        *,
        cwd=None,
        env: Mapping[str, str] = INHERITED_ENVIRONMENT,
        stdio: ChildStdio,
    ) -> SpawnedProcess:
        """Hand back the launch handle before the platform allows exec."""
        process = StatusPopen(
            self.argv(stdio), cwd=cwd,
            env=self.lifetime.environment(self.runtime.child_environment(env)),
            **stdio.streams, **self.options,
        )
        return self.spawned(process)

    async def spawn_async(self, *, cwd, env, stdio: ChildStdio) -> AttachedChild:
        argv = self.argv(stdio)
        process = await asyncio.create_subprocess_exec(
            argv[0], *argv[1:], cwd=cwd,
            env=self.lifetime.environment(self.runtime.child_environment(env)),
            **stdio.options, **self.options,
        )
        child = await self.spawned_async(process)
        child._stderr_task = asyncio.create_task(child._drain_stderr())
        return child

    def release(self, identity: ProcessIdentity) -> None:
        self.error_writer.close()
        os.write(self.write_fd, b"G")

    def cancel_before_release(self, identity: ProcessIdentity) -> None:
        # The exec gate has not released user code or spawned descendants.
        with suppress(ProcessLookupError):
            self.platform.send(identity, signal.SIGKILL)

    def verify(self) -> None:
        error = os.read(self.error_r, 64)
        if error:
            code = int(error)
            raise OSError(code, os.strerror(code), self.command[0])

    async def verify_async(self) -> None:
        await _exec_error(self.error_r, self.command[0])

    def close(self) -> None:
        self.error_writer.close()
        self.identity_writer.close()
        for fd in (self.read_fd, self.write_fd, self.error_r, self.identity_r):
            os.close(fd)


class _StopStage(ABC):
    """One phase of retiring a process group: graceful termination, then forced kill."""

    @abstractmethod
    def outcome(self, termination: ChildOutcome) -> ChildOutcome: ...

    @abstractmethod
    def deadline(self, grace_deadline: float, final_deadline: float) -> float: ...

    @abstractmethod
    def advance(
        self,
        process: ChildProcess,
        guard: Callable[[], AbstractContextManager[None]],
        now: float,
        grace_deadline: float,
        final_deadline: float,
        members: tuple[ProcessIdentity, ...],
    ) -> tuple[_StopStage, bool]: ...


class _GracefulStop(_StopStage):
    def outcome(self, termination: ChildOutcome) -> ChildOutcome:
        return termination

    def deadline(self, grace_deadline: float, final_deadline: float) -> float:
        return grace_deadline

    def advance(
        self,
        process: ChildProcess,
        guard: Callable[[], AbstractContextManager[None]],
        now: float,
        grace_deadline: float,
        final_deadline: float,
        members: tuple[ProcessIdentity, ...],
    ) -> tuple[_StopStage, bool]:
        if now >= grace_deadline:
            with guard():
                process.platform.force_group(process.identity)
            return _FORCED_STOP, True
        return self, False


class _ForcedStop(_StopStage):
    def outcome(self, termination: ChildOutcome) -> ChildOutcome:
        return ForcedStopOutcome(termination)

    def deadline(self, grace_deadline: float, final_deadline: float) -> float:
        return final_deadline

    def advance(
        self,
        process: ChildProcess,
        guard: Callable[[], AbstractContextManager[None]],
        now: float,
        grace_deadline: float,
        final_deadline: float,
        members: tuple[ProcessIdentity, ...],
    ) -> tuple[_StopStage, bool]:
        if now >= final_deadline:
            raise ChildRetirementFailed(f"Process group still alive: {members}")
        with guard():
            process.platform.force_group(process.identity)
        return self, False


_GRACEFUL_STOP = _GracefulStop()
_FORCED_STOP = _ForcedStop()


@dataclass(frozen=True)
class ChildResult:
    outcome: ChildOutcome
    stdout: bytes = b""
    stderr: bytes = b""

    @classmethod
    def from_timeout(cls, error: subprocess.TimeoutExpired) -> ChildResult:
        """A killed subprocess retains the bytes captured before its deadline."""
        return cls(TimedOutOutcome(ChildOutcome.from_returncode(-signal.SIGKILL)),
                   error.output or b"", error.stderr or b"")

    @property
    def diagnostics(self) -> str:
        """The observed process outcome and both captured streams."""
        return (f"Process {self.outcome.summary}\n"
                f"stdout:\n{self.stdout.decode(errors="replace")}\n"
                f"stderr:\n{self.stderr.decode(errors="replace")}")


async def _exec_error(fd: int, command: str) -> None:
    os.set_blocking(fd, False)
    loop = asyncio.get_running_loop()
    ready: asyncio.Future[bytes] = loop.create_future()

    def receive() -> None:
        if not ready.done():
            ready.set_result(os.read(fd, 64))

    loop.add_reader(fd, receive)
    try:
        data = await ready
        if data:
            code = int(data)
            raise OSError(code, os.strerror(code), command)
    finally:
        loop.remove_reader(fd)


class DroppableRead[Result](Future[Result], threading.Thread):
    """Read-only work may leave with its process instead of holding its shutdown.

    Unlike the default executor, a daemon reader is not joined by asyncio.run or
    Python's executor shutdown. Its future still receives completion safely if the
    loop has already closed. Only a declared read capability may use this owner.
    """

    def __init__(self, operation: Callable[[], Result]) -> None:
        Future.__init__(self)
        threading.Thread.__init__(self, daemon=True, name="droppable-read")
        self.operation = operation

    def run(self) -> None:
        if not self.set_running_or_notify_cancel():
            return
        try:
            result = self.operation()
        except BaseException as error:
            self.set_exception(error)
        else:
            self.set_result(result)

    async def answer(self) -> Result:
        self.start()
        return await asyncio.wrap_future(self)




class ReadWork(AsyncWork):
    """Declared read-only work can leave with its process without joining its thread."""

    @classmethod
    async def run_async[Result](cls, operation: Callable[[], Result]) -> Result:
        context = copy_context()

        def observe() -> Result:
            with GitLaunch.acquiring():
                return operation()

        return await DroppableRead(lambda: context.run(observe)).answer()

    @classmethod
    def cancel_on_shutdown[Result](cls, pending: asyncio.Future[Result]) -> None:
        pending.cancel()


class WorkerStart(ABC):
    """How the application gets the processes it lends CPU work to: its render workers, the
    workers that read and decode a remote Core's replies. Each platform declares its member
    (``Platform.worker_start``); an owner of workers asks it, and never the platform."""

    def prepare(self) -> None:
        """Whatever the member needs done before a UI takes the terminal; nothing by default."""

    @abstractmethod
    def workers(self, max_workers: int, initializer: Callable[..., object] | None = None,
                initargs: tuple[object, ...] = ()) -> HelperWorkers:
        """Workers that each run ``initializer`` once, then the calls submitted to them."""


class HelperStart(WorkerStart):
    """How a helper interpreter that runs the application's own code starts: a route
    observer, a render worker. Each owner that starts one declares its member.

    The application spawns a fresh interpreter: it leaves through normal finalisation, so its
    atexit hooks (the exit heap freeze, launch_root.started) run. A test runner that already
    holds the application imported declares an owner whose member forks from that warm
    interpreter instead.
    """

    @abstractmethod
    def context(self) -> multiprocessing.context.SpawnContext | multiprocessing.context.ForkServerContext:
        """Every member speaks spawn's protocol (a pickled process object on a pipe); a
        member decides only what interpreter receives it."""

    def prepare(self) -> None:
        """Initialize POSIX spawn bookkeeping before a UI captures stderr.

        Python 3.14's resource tracker inherits stderr's file descriptor on first startup.
        A terminal UI's capture can report -1 instead of raising UnsupportedOperation,
        which is invalid in spawn's pass-fd list. The tracker is multiprocessing-owned and
        shared with every other process pool in this interpreter.
        """
        if IS_POSIX:
            # Android's Python has no _multiprocessing (bionic lacks named semaphores) and
            # uses ForkedStart instead of HelperStart, so keep resource_tracker off module load.
            from multiprocessing import resource_tracker

            resource_tracker.ensure_running()

    def retire(self) -> None:
        """Release any process-wide helper infrastructure started by ``prepare``."""

    def workers(self, max_workers: int, initializer: Callable[..., object] | None = None,
                initargs: tuple[object, ...] = ()) -> HelperWorkers:
        init_hook: WorkerInitializer = (
            BoundWorkerInitializer(fn=initializer, args=initargs)
            if initializer is not None
            else DEFAULT_WORKER_INITIALIZER
        )
        method = self.context()._name
        return SpawnedWorkers(max_workers=max_workers, start_method=method, initializer=init_hook)


class SpawnedHelper(HelperStart):
    """A fresh interpreter per helper, importing what it runs."""

    def context(self) -> multiprocessing.context.SpawnContext:
        return multiprocessing.get_context("spawn")


class ForkedStart(WorkerStart):
    """Workers forked from the application through its one-thread template
    (``helper_workers.ForkedTemplate``). For a platform whose Python cannot build a process
    pool: an Android app's is built without named semaphores. A forked worker imports
    nothing, where a fresh interpreter on a phone imported the application again for minutes."""

    def prepare(self) -> None:
        """Fork the template now, on the thread and at the moment the application chose:
        its workers hold the modules loaded by then."""
        ForkedTemplate.current()

    def workers(self, max_workers: int, initializer: Callable[..., object] | None = None,
                initargs: tuple[object, ...] = ()) -> HelperWorkers:
        init_hook: WorkerInitializer = (
            BoundWorkerInitializer(fn=initializer, args=initargs)
            if initializer is not None
            else DEFAULT_WORKER_INITIALIZER
        )
        return ForkedWorkers(max_workers, initializer=init_hook)




class ChildProcess(Sealed, ABC):
    """The sole stop algorithm; cancellation retains the cleanup task."""

    stop_grace_seconds: ClassVar[float] = STOP_GRACE_SECONDS

    def __init__(self, identity: ProcessIdentity):
        self.identity = identity
        self.platform = Platform.current()
        self._stop_task: asyncio.Task[ChildOutcome] | None = None

    @property
    def pid(self) -> int:
        return self.identity.pid

    def alive(self) -> bool:
        return self.platform.matches(self.identity)

    def force(self) -> None:
        """Signal the original owned group, including an exited leader's members."""
        self.platform.force_group(self.identity)

    @property
    def retired(self) -> bool:
        """Exact child and its owned group are gone, independent of pipe callbacks."""
        return not self.alive() and not self.platform.group_members(self.identity)

    @abstractmethod
    async def wait(self) -> ChildOutcome: ...

    def begin_stop(self) -> None:
        self.platform.terminate_group(self.identity)

    def _stop_plan(
        self, guard: Callable[[], AbstractContextManager[None]], deadline: float = math.inf,
    ) -> Generator[tuple[tuple[ProcessIdentity, ...], float], None, Callable[[ChildOutcome], ChildOutcome]]:
        with guard():
            self.begin_stop()
        grace_deadline = min(time.monotonic() + self.stop_grace_seconds, deadline)
        stage: _StopStage = _GRACEFUL_STOP
        while members := self.platform.group_members(self.identity):
            now = time.monotonic()
            stage, recheck = stage.advance(self, guard, now, grace_deadline, deadline, members)
            if recheck:
                continue
            yield members, max(0, stage.deadline(grace_deadline, deadline) - now)
        return stage.outcome

    def _retire_group(self, guard, deadline=math.inf):
        """Use the same guarded stop plan for synchronous and asynchronous cleanup."""
        plan = self._stop_plan(guard, deadline)
        while True:
            try:
                members, timeout = next(plan)
            except StopIteration as done:
                return done.value
            self.platform.wait_any_exited(members, timeout)

    async def _stop(self) -> ChildOutcome:
        pending = asyncio.get_running_loop().run_in_executor(
            None, self._retire_group, nullcontext
        )
        stage = await join_retirement(pending)
        self._release_retired_io()
        async with asyncio.timeout(STOP_GRACE_SECONDS):
            return stage(await self.wait())

    def _release_retired_io(self) -> None:
        """Release owned IO after the identity-bound process group has retired."""
        return None

    async def stop(self) -> ChildOutcome:
        if self._stop_task is None:
            self._stop_task = asyncio.create_task(self._stop())
        try:
            return await join_retirement(self._stop_task)
        except asyncio.CancelledError:
            # join_retirement completed the owned task before propagating cancellation.
            # Its original result, not the caller's exception, owns cleanup certainty.
            try:
                self._stop_task.result()
            except BaseException as error:
                raise ChildRetirementCancelled("Child retirement was not attested") from error
            raise
        except (OSError, RuntimeError) as error:
            raise ChildRetirementFailed("Child retirement was not attested") from error


@dataclass(frozen=True)
class StreamingChildStdio(ChildStdio):
    input_enabled: bool = True
    limit: int = 65536
    stderr: int | IO[bytes] | IO[str] = subprocess.PIPE

    @property
    def streams(self) -> StdioOptions:
        return {
            "stdin": subprocess.PIPE if self.input_enabled else subprocess.DEVNULL,
            "stdout": subprocess.PIPE,
            "stderr": self.stderr,
        }

    @property
    def options(self) -> AsyncStdioOptions:
        return {**self.streams, "limit": self.limit}


@dataclass(frozen=True)
class TerminalChildStdio(ChildStdio):
    terminal: IO[bytes] | IO[str]

    @property
    def controlling_terminal_fd(self) -> int:
        return 0

    @property
    def streams(self) -> StdioOptions:
        return {"stdin": self.terminal, "stdout": self.terminal, "stderr": self.terminal}


class AttachedChild(ChildProcess):
    stderr_limit: ClassVar[int] = 16000

    def __init__(self, process: asyncio.subprocess.Process, identity: ProcessIdentity):
        super().__init__(identity)
        self.process = process
        self.stdin = process.stdin
        self.stdout = process.stdout
        self.stderr = process.stderr
        self._stderr_task: asyncio.Task[bytes]

    @classmethod
    async def start(
        cls,
        command: tuple[str, ...],
        *,
        cwd: str | Path | None = None,
        env: Mapping[str, str] = INHERITED_ENVIRONMENT,
        pass_fds: tuple[int, ...] = (),
        stdio: ChildStdio = StreamingChildStdio(),
        runtime: LaunchRuntime = LaunchRuntime.running(),
        lifetime: type[ChildLifetime] = DiesWithLauncherLifetime,
    ) -> AttachedChild:
        if not command:
            raise ValueError("A child command is required")
        platform = Platform.current()
        with platform.launch(command, pass_fds, runtime, lifetime) as launch:
            child = await launch.spawn_async(cwd=cwd, env=env, stdio=stdio)
            try:
                launch.release(child.identity)
                await launch.verify_async()
            except BaseException:
                await child.stop()
                raise
        return child

    def send(self, data: bytes) -> None:
        """Write synchronously while this child's input still exists and it runs."""
        if self.stdin is None or self.returncode is not None:
            raise BrokenPipeError
        self.stdin.write(data)

    async def drain(self) -> None:
        await self.stdin.drain()

    async def write(self, data: bytes) -> None:
        """Write to this still-running child's input and observe transport backpressure."""
        self.send(data)
        await self.drain()

    @property
    def returncode(self) -> int | None:
        return self.process.returncode

    async def wait(self) -> ChildOutcome:
        outcome = ChildOutcome.from_returncode(await self.process.wait())
        await asyncio.shield(self._stderr_task)
        return outcome

    def _release_retired_io(self) -> None:
        # asyncio's wait also waits for pipe disconnects. A cancelled reader
        # can leave a full pipe paused forever, even after process exit. Close
        # the owned subprocess transport only after the group has retired;
        # don't decode, accumulate, or replay abandoned output to unblock wait.
        self.process._transport.close()

    async def _drain_stderr(self) -> bytes:
        """The one pipe reader, started before releasing the child's exec gate."""
        tail = b""
        if self.stderr is not None:
            while chunk := await self.stderr.read(4096):
                tail = (tail + chunk)[-self.stderr_limit:]
        return tail

    async def stderr_tail(self, max_bytes: int = stderr_limit) -> str:
        return (
            (await asyncio.shield(self._stderr_task))[-max_bytes:].decode(errors="replace").strip()
        )

    async def _collect_stdout(self) -> bytes:
        output = bytearray()
        if self.stdout is not None:
            while chunk := await self.stdout.read(65536):
                output.extend(chunk)
        return bytes(output)

    async def communicate(self, data: bytes | None) -> tuple[bytes, bytes]:
        """Collect stdout without competing with the owned bounded stderr reader."""
        output = asyncio.create_task(self._collect_stdout())
        try:
            try:
                if data:
                    await self.write(data)
            except (BrokenPipeError, ConnectionResetError):
                pass  # A command may finish before consuming all supplied input.
            finally:
                self.close_input()
            return await output, await asyncio.shield(self._stderr_task)
        finally:
            if not output.done():
                output.cancel()
            await asyncio.gather(output, return_exceptions=True)

    def close_input(self) -> None:
        if self.stdin is not None:
            self.stdin.close()

    async def finish(self) -> ChildOutcome:
        """Allow a completed streaming protocol to flush and exit after EOF."""
        self.close_input()
        try:
            async with asyncio.timeout(STOP_GRACE_SECONDS):
                outcome = await self.wait()
            await self.stop()  # Also retire descendants of an exited leader.
            return outcome
        except TimeoutError:
            return TimedOutOutcome(await self.stop())

    def exit_code_diagnostic(self):
        """Return the exit-code diagnostic mapping when the child has exited."""
        return {'exit_code': self.returncode} if self.returncode is not None else {}


class HandedOffAttachedChild(AttachedChild):
    """The gate was reaped; resident completion has no parent exit status."""

    @property
    def returncode(self) -> None:
        return None

    async def wait(self) -> ChildOutcome:
        await self.identity.wait_exited()
        await asyncio.shield(self._stderr_task)
        return DetachedExitOutcome()




class BoundedRun:
    @classmethod
    @asynccontextmanager
    async def session(cls, command: tuple[str, ...], *, timeout: float, **options):
        """One bounded request/response exchange; caller owns its protocol."""
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("A positive finite timeout is required")
        child = None
        try:
            async with asyncio.timeout(timeout):
                child = await AttachedChild.start(command, **options)
                yield child
        finally:
            if child is not None:
                await child.stop()

    @classmethod
    async def run(cls, command: tuple[str, ...], *, timeout: float, **options) -> ChildResult:
        """Collect a result and join retirement before returning it."""
        async with cls.exchange(command, timeout=timeout, **options) as result:
            return result

    @classmethod
    @asynccontextmanager
    async def exchange(
        cls,
        command: tuple[str, ...],
        *,
        timeout: float,
        input: bytes | None = None,
        cwd: str | Path | None = None,
        env: Mapping[str, str] = INHERITED_ENVIRONMENT,
        pass_fds: tuple[int, ...] = (),
        runtime: LaunchRuntime = LaunchRuntime.running(),
    ):
        """Borrow a collected result; this scope still owns child retirement.

        Launch and collection consume one absolute deadline. Consumers may deliver
        a verified response before group cleanup completes. Leaving the scope always
        joins that cleanup, including under cancellation.
        """
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("A positive finite timeout is required")
        deadline = asyncio.get_running_loop().time() + timeout
        try:
            async with asyncio.timeout_at(deadline):
                child = await AttachedChild.start(
                    command, cwd=cwd, env=env, pass_fds=pass_fds, runtime=runtime
                )
        except TimeoutError:
            raise  # A launch expiry is not evidence that user code never started.
        except FileNotFoundError as error:
            yield ChildResult(FailedToStartOutcome(str(error)))
            return
        exchange = asyncio.create_task(child.communicate(input))
        try:
            try:
                async with asyncio.timeout_at(deadline):
                    stdout, stderr = await asyncio.shield(exchange)
                    outcome = await child.wait()
            except TimeoutError:
                outcome = TimedOutOutcome(await child.stop())
                stdout, stderr = await exchange
            yield ChildResult(outcome, stdout, stderr)
        finally:
            try:
                await child.stop()
            finally:
                await join_retirement(exchange)


class SynchronousProcess(ChildProcess):
    """Identity-checked process control; each subclass supplies synchronous reaping."""

    async def wait(self) -> ChildOutcome:
        await self.platform.wait_exited(self.identity)
        return self.reap()

    def __init__(self, identity: ProcessIdentity):
        super().__init__(identity)
        self._retirement_lock = threading.Lock()
        self._retirement: Future[ChildOutcome] = Future()

    def require_stop_authority(self) -> None:
        """A retained parent handle already establishes stop/reap authority."""

    def force(self) -> None:
        self.platform.require(self.identity)
        super().force()

    async def stop(self) -> ChildOutcome:
        if self._stop_task is None:
            self.require_stop_authority()
        return await super().stop()

    async def _stop(self) -> ChildOutcome:
        return await join_retirement(asyncio.create_task(asyncio.to_thread(self.stop_sync)))

    @abstractmethod
    def reap(self) -> ChildOutcome: ...

    def stop_sync(self, *, guard=nullcontext, deadline=math.inf) -> ChildOutcome:
        return SynchronousProcess.stop_together(((self, guard),), deadline=deadline)[0]

    @staticmethod
    def stop_together(
        stops: Iterable[tuple[SynchronousProcess, Callable[[], AbstractContextManager[None]]]],
        *, deadline: float = math.inf,
    ) -> tuple[ChildOutcome, ...]:
        """Concurrent cleanup callers share each actual process's one retirement."""
        owned = []
        pending: list[Future[ChildOutcome]] = []
        for process, guard in stops:
            with process._retirement_lock:
                retirement = process._retirement
                if not retirement.running() and not retirement.done():
                    retirement.set_running_or_notify_cancel()
                    owned.append((process, guard, retirement))
                pending.append(retirement)
        if owned:
            try:
                outcomes = SynchronousProcess._stop_together(
                    tuple((process, guard) for process, guard, _future in owned), deadline=deadline)
            except BaseException as error:
                for _process, _guard, future in owned:
                    future.set_exception(error)
                raise
            else:
                for (_process, _guard, future), outcome in zip(owned, outcomes, strict=True):
                    future.set_result(outcome)
        collected: list[ChildOutcome] = []
        for retirement in pending:
            # A waiter borrows the original stop, not its owner's deadline.
            # wait distinguishes wait expiry from an exception stored by that owner.
            remaining = None if deadline == math.inf else max(0, deadline - time.monotonic())
            _done, unattested = wait((retirement,), timeout=remaining)
            if unattested:
                raise ChildRetirementFailed("Child retirement was not attested before deadline") from (
                    TimeoutError("The original stop owner has not completed retirement"))
            collected.append(retirement.result())
        return tuple(collected)

    @staticmethod
    def _stop_together(
        stops: Iterable[tuple[SynchronousProcess, Callable[[], AbstractContextManager[None]]]],
        *, deadline: float = math.inf,
    ) -> tuple[ChildOutcome, ...]:
        """Step every member's stop plan together: one signal pass, one shared grace, one force pass.

        Each member still runs the sole stop plan under its own guard. Expected
        identity and retirement failures are raised once every other plan has
        finished; storage, ownership and programming faults propagate immediately.
        """
        errors: list[Exception] = []
        plans = {}
        for index, (process, guard) in enumerate(stops):
            try:
                process.require_stop_authority()
            except ProcessLookupError as error:
                errors.append(error)
                continue
            plans[index] = process._stop_plan(guard, deadline)
        stages = {}
        while plans:
            waits = []
            for index, plan in tuple(plans.items()):
                try:
                    waits.append(next(plan))
                except StopIteration as done:
                    stages[index] = done.value
                    del plans[index]
                except (ProcessLookupError, ChildRetirementFailed) as error:
                    errors.append(error)
                    del plans[index]
            if waits:
                members = tuple(dict.fromkeys(
                    member for identities, _timeout in waits for member in identities
                ))
                Platform.current().wait_any_exited(
                    members, min(timeout for _identities, timeout in waits),
                )
        if errors:
            cause = errors[0] if len(errors) == 1 else ExceptionGroup("Process retirement failed", errors)
            raise ChildRetirementFailed("Child retirement was not attested") from cause
        return tuple(stages[index](process.reap()) for index, (process, _) in enumerate(stops))


class ObservedProcess(SynchronousProcess):
    """A recorded incarnation: may signal it, cannot claim a parent's exit code."""

    def require_stop_authority(self) -> None:
        self.identity = self.platform.require(self.identity)

    def reap(self) -> ChildOutcome:
        return DetachedExitOutcome()


class SpawnedProcess(ClosableResource, SynchronousProcess):
    """A launched process handle; surviving the launcher does not preserve its parent."""

    def __init__(self, process: StatusPopen, identity: ProcessIdentity):
        super().__init__(identity)
        self.process = process

    @classmethod
    @contextmanager
    def launching(
        cls,
        command: tuple[str, ...],
        *,
        cwd: str | Path | None = None,
        env: Mapping[str, str] = INHERITED_ENVIRONMENT,
        stdio: ChildStdio = DetachedChildStdio(),
        pass_fds: tuple[int, ...] = (),
        runtime: LaunchRuntime = LaunchRuntime.running(),
        lifetime: type[ChildLifetime] = DiesWithLauncherLifetime,
        scope: ResidentScope = ResidentScope(),
    ) -> Generator[SpawnedProcess]:
        """Yield the child before it executes; leaving the body releases it, raising reaps it."""
        if not command:
            raise ValueError("A child command is required")
        with Platform.current().launch(command, pass_fds, runtime, lifetime, scope=scope) as launch:
            child = launch.spawn(cwd=cwd, env=env, stdio=stdio)
            try:
                yield child
            except BaseException:
                launch.cancel_before_release(child.identity)
                child.reap()
                child.close_streams()
                raise
            try:
                launch.release(child.identity)
                launch.verify()
            except BaseException:
                child.close()
                raise

    @classmethod
    def launch(cls, command: tuple[str, ...], **options: Any) -> SpawnedProcess:
        """Launch with nothing to reserve before the child executes."""
        with cls.launching(command, **options) as child:
            return child

    def collect(self, *, timeout: float) -> subprocess.CompletedProcess[bytes]:
        """Collect within the caller's owned context; its exit retires descendants."""
        stdout, stderr = self.process.communicate(timeout=timeout)
        return subprocess.CompletedProcess(self.process.args, self.process.wait(), stdout, stderr)

    @classmethod
    def run(
        cls,
        command: tuple[str, ...],
        *,
        timeout: float,
        cwd: str | Path,
        env: dict[str, str],
        runtime: LaunchRuntime = LaunchRuntime.running(),
        stdio: ChildStdio = DetachedChildStdio(stdout=subprocess.PIPE, stderr=subprocess.PIPE),
    ) -> subprocess.CompletedProcess[bytes]:
        """A one-shot interpreter exchange, including forced descendant retirement.

        Containers use launch/collect instead: their graceful scope exit lets
        nested owners retire their own groups before the outer force pass.
        """
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("A positive finite timeout is required")
        deadline = time.monotonic() + timeout
        with cls.launch(
            command,
            cwd=cwd,
            env=env,
            runtime=runtime,
            stdio=stdio,
        ) as child:
            try:
                return child.collect(timeout=max(0, deadline - time.monotonic()))
            finally:
                child.platform.force_group(child.identity)

    def reap(self) -> ChildOutcome:
        """Collect the owned child's actual exit; stop grace belongs to its stop plan."""
        return ChildOutcome.from_returncode(self.process.wait())

    def close_streams(self) -> None:
        for stream in (self.process.stdin, self.process.stdout, self.process.stderr):
            if stream is not None:
                stream.close()

    def close(self) -> None:
        try:
            self.stop_sync()
        finally:
            self.close_streams()


class HandedOffProcess(ObservedProcess, SpawnedProcess):
    """Keep launch streams, while observed-process behavior owns resident retirement."""

    def collect(self, *, timeout: float) -> subprocess.CompletedProcess[bytes]:
        raise ChildProcessError("A handed-off resident has no parent exit status to collect")


class PoolWorkerStopped(BaseException):
    """A pool's parent stopped; unwind owned work before the worker exits."""


class ForkedProcessPool(ExitStack, ProcessPoolExecutor):
    """Parallel work whose workers and nested child owners cannot outlive its parent."""

    variable = "AGENT_COMMS_PARENT_LIFELINE_FD"
    def __init__(self, workers: int, process_name: ProcessName) -> None:
        """The caller declares width and role; the generic pool cannot invent either one."""
        if workers < 1:
            raise ValueError("A pool needs at least one worker")
        ExitStack.__init__(self)
        ForkedProcessPool.__enter__(self)
        self.callback(ForkedProcessPool.__exit__, self)
        try:
            ProcessPoolExecutor.__init__(
                self, max_workers=workers, mp_context=multiprocessing.get_context("fork"),
                initializer=self._initialize,
                initargs=(self.read_fd, self.write_fd, process_name),
            )
        except BaseException:
            self.close()
            raise
        self.callback(ProcessPoolExecutor.shutdown, self)

    @staticmethod
    def _stopped(signum: int, frame: object) -> NoReturn:
        # A second notification must not interrupt the current child's retirement.
        signal.signal(signum, signal.SIG_IGN)
        raise PoolWorkerStopped()

    @classmethod
    def _initialize(cls, read_fd: int, write_fd: int, process_name: ProcessName) -> None:
        process_name.publish()
        signal.signal(signal.SIGTERM, cls._stopped)
        os.close(write_fd)
        cls.watch(read_fd, partial(os.kill, os.getpid(), signal.SIGTERM))

    @staticmethod
    def _work[T](work: Callable[[], T]) -> T:
        try:
            return work()
        except PoolWorkerStopped:
            # ProcessPoolExecutor otherwise catches BaseException and waits for
            # another task from the dead parent. Owned scopes have now unwound.
            os._exit(1)

    def submit[T, **P](
        self, fn: Callable[P, T], /, *args: P.args, **kwargs: P.kwargs,
    ) -> Future[T]:
        return super().submit(self._work, partial(fn, *args, **kwargs))

    def __enter__(self):
        self.read_fd, self.write_fd = os.pipe()
        return self

    def __exit__(self, *_):
        os.close(self.read_fd)
        os.close(self.write_fd)

    @property
    def environment(self) -> dict[str, str]:
        return {**os.environ, self.variable: str(self.read_fd)}

    @staticmethod
    def watch(descriptor: int, lost: Callable[[], None]) -> None:
        os.fstat(descriptor)

        def parent_watchdog() -> None:
            try:
                os.read(descriptor, 1)
            finally:
                lost()

        threading.Thread(target=parent_watchdog, daemon=True).start()

    @classmethod
    def guard(cls) -> None:
        cls.watch(int(os.environ.pop(cls.variable)), partial(os._exit, 1))




@dataclass(frozen=True)
class ControllingTerminalCommand:
    """Acquire stdin's PTY after exec, inside the acquired child's new session."""

    command: tuple[str, ...]

    def argv(self) -> tuple[str, ...]:
        return (
            str(LaunchRuntime.running().interpreter),
            "-c",
            "from agent_comms.execution.child_process import ControllingTerminalCommand; "
            "ControllingTerminalCommand.main()",
            json.dumps(FieldCodec.encode(self)),
        )

    @classmethod
    def main(cls) -> None:
        FieldCodec.decode(cls, json.loads(sys.argv[1])).run()

    def run(self) -> None:
        fcntl.ioctl(0, termios.TIOCSCTTY, 0)
        os.execvpe(self.command[0], self.command, os.environ)
