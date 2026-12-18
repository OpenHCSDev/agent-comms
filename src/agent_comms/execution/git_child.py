from __future__ import annotations

import asyncio
import subprocess
import threading
import time
from collections.abc import Iterator, Mapping
from contextlib import ExitStack, contextmanager, nullcontext
from functools import cached_property

from agent_comms.execution.async_retirement import ChildRetirementError
from agent_comms.execution.child_outcome import ChildOutcome
from agent_comms.execution.child_process import SpawnedProcess, SynchronousProcess
from agent_comms.execution.process_identity import STOP_GRACE_SECONDS
from agent_comms.installer.native_build_inputs import (
    ChildStdio,
    GitAcquisitionCancelled,
    GitOpening,
    ReportingGitOpening,
)


class GitChildPermission:
    """An entered business operation retains its child launches through shutdown."""

    def require_open(self, closing: threading.Event) -> None:
        pass

    def stopping(self, child: SpawnedProcess) -> tuple[SpawnedProcess, ...]:
        return ()

    def completed(self) -> None:
        pass


class CancellableGitChild(GitChildPermission):
    """This exchange belongs to a declared observation or publication acquisition."""

    def __init__(self) -> None:
        self.cancelled = threading.Event()

    def require_open(self, closing: threading.Event) -> None:
        if closing.is_set():
            raise GitAcquisitionCancelled("Connector closed acquisition launches")

    def stopping(self, child: SpawnedProcess) -> tuple[SpawnedProcess, ...]:
        self.cancelled.set()
        return (child,)

    def completed(self) -> None:
        if self.cancelled.is_set():
            raise GitAcquisitionCancelled("Connector stopped this acquisition")


class GitChildren:
    """One connector's actual gated children, registered with their operation's permission."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.closing = threading.Event()
        self.active: dict[SpawnedProcess, GitChildPermission] = {}

    def enter_phase(self) -> None:
        with self.lock:
            if self.closing.is_set():
                raise GitAcquisitionCancelled("Connector closed new phases")

    def register(self, child: SpawnedProcess, permission: GitChildPermission) -> None:
        with self.lock:
            permission.require_open(self.closing)
            self.active[child] = permission

    def retire(self, child: SpawnedProcess) -> None:
        # Never hold the launch lock while signalling, waiting, draining or closing streams.
        child.stop_sync(deadline=time.monotonic() + 2 * STOP_GRACE_SECONDS)
        child.close_streams()
        with self.lock:
            del self.active[child]

    @cached_property
    def _shutdown_task(self) -> asyncio.Task[tuple[ChildOutcome, ...]]:
        with self.lock:
            self.closing.set()
            stops = tuple((permitted, nullcontext)
                          for child, permission in self.active.items()
                          for permitted in permission.stopping(child))
        return asyncio.create_task(asyncio.to_thread(
            SynchronousProcess.stop_together, stops,
            deadline=time.monotonic() + 2 * STOP_GRACE_SECONDS))

    def start_shutdown(self) -> asyncio.Task[tuple[ChildOutcome, ...]]:
        return self._shutdown_task


class OwnedGitOpening(GitOpening):
    """Core's constructor capability; permission stays with the entered operation."""

    permission: type[GitChildPermission] = GitChildPermission

    def __init__(self, children: GitChildren) -> None:
        self.children = children

    def enter_phase(self) -> None:
        self.children.enter_phase()

    @contextmanager
    def acquiring(self) -> Iterator[None]:
        self.children.enter_phase()
        with AcquisitionGitOpening(self.children).bound():
            yield
            self.children.enter_phase()

    @contextmanager
    def opening(
        self, command: tuple[str, ...], *, env: Mapping[str, str], stdio: ChildStdio,
    ) -> Iterator[subprocess.Popen[bytes]]:
        permission = self.permission()
        try:
            with self.children.lock:
                permission.require_open(self.children.closing)
            with ExitStack() as cleanup:
                with SpawnedProcess.launching(
                    command, env=env, stdio=stdio,
                ) as child:
                    self.children.register(child, permission)
                    cleanup.callback(self.children.retire, child)
                yield child.process
        except ChildRetirementError:
            raise  # Failed physical retirement must never be relabelled cancellation.
        except BaseException:
            permission.completed()
            raise
        permission.completed()


class AcquisitionGitOpening(ReportingGitOpening, OwnedGitOpening):
    permission = CancellableGitChild
