"""Identity-bound process records, procfs memory samples and OS process inspection.

Split from ``agent_comms.execution.child_process`` so callers that only record, decode or
inspect process incarnations never pull in child-spawning, multiprocessing, helper workers,
systemd units or repository launch machinery.
"""

from __future__ import annotations

import os
import signal
from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated, Final

from agent_comms.errors import RelationViolationError
from agent_comms.execution.process_platform import (
    DarwinProcessOperations,
    LinuxProcessOperations,
    NativeBinding,
    ProcessFence,
    ProcessIdentity,
    ProcessPlatform,
    ProcessRestart,
    ProcessSighting,
    ProcessState,
    ProcfsColumn,
    ProcfsRecord,
)

IS_POSIX: Final[bool] = os.name == "posix"
STOP_SIGNALS: Final[tuple[signal.Signals, ...]] = (signal.SIGTERM, signal.SIGINT)
from agent_comms.execution.host_platform import AndroidHostFilesystem
from agent_comms.nominal.field_codec import (
    NullMember,
    WireRequired,
)
from agent_comms.registry.thread_identity import ThreadIncarnation, ThreadRole

STOP_GRACE_SECONDS = 2.0


@dataclass(frozen=True)
class ProportionalMemory(ProcfsRecord):
    filename = "smaps_rollup"
    bytes: Annotated[int, ProcfsColumn("Pss"), WireRequired()]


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


NO_PROCESS = NoProcess()


class AndroidProcessOperations(AndroidHostFilesystem, LinuxProcessOperations):
    """Termux's Python names Android; its process and file operations use the Linux kernel."""


class LinuxProcessPlatform(LinuxProcessOperations, ProcessPlatform):
    """Linux process inspection and filesystem platform."""


class AndroidProcessPlatform(AndroidProcessOperations, LinuxProcessPlatform):
    """Android process inspection and filesystem platform."""


class DarwinProcessPlatform(DarwinProcessOperations, ProcessPlatform):
    """Darwin process inspection and filesystem platform."""
