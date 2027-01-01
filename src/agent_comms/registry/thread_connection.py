"""What runs a thread and how it is connected, as the Coordination panel shows it.

The thread family builds one of these (``Thread.connection``): a native thread names the
backend Core starts and its owner process; a CLI inbox thread names the bridge reading its
inbox and what that CLI reported about itself. Every frontend draws the same lines.
"""

from __future__ import annotations

from abc import abstractmethod
from dataclasses import dataclass, field

from python_introspect.nominal.field_codec import RecordMember, SubclassUnion

from agent_comms.execution.agent_backend import AgentBackend
from agent_comms.execution.process_platform import ProcessState
from agent_comms.projects.checkouts import Checkout
from agent_comms.registry.cli_identity import CliIdentity
from agent_comms.registry.model_access import ModelPickAccess, UnsupportedCliModelAccess
from agent_comms.registry.thread_identity import OwnerIdentity
from agent_comms.registry.thread_model import ThreadModel


@dataclass(frozen=True)
class ThreadConnection(ModelPickAccess, SubclassUnion, affix="Connection"):
    """The model running now, and the process and status Core holds for the thread."""

    running_model: ThreadModel
    process: ProcessState
    status: str
    owner: OwnerIdentity = field(kw_only=True)

    @abstractmethod
    def summary(self) -> str:
        """One line: what runs the thread."""

    @abstractmethod
    def connection_lines(self, worktree: Checkout) -> tuple[str, ...]:
        """The details under the summary, one fact a line."""

    def model_line(self) -> str:
        return f"Model: {self.running_model.picker_label()}"


@dataclass(frozen=True)
class NativeConnection(RecordMember, ThreadConnection):
    """A backend Core starts for the thread; its owner process serves every turn."""

    backend: type[AgentBackend]

    def summary(self) -> str:
        return f"{self.backend.display_label()} · {self.status}"

    def connection_lines(self, worktree: Checkout) -> tuple[str, ...]:
        return (
            self.model_line(),
            f"Backend: {self.backend.display_label()}",
            f"Owner: {self.status} · {self.process.pid_label()}",
            f"Worktree: {worktree.path}",
        )


@dataclass(frozen=True)
class CliConnection(UnsupportedCliModelAccess, RecordMember, ThreadConnection):
    """An outside CLI reading the thread's inbox through its bridge; Core never starts it, so
    what it is comes from what its bridge reported."""

    cli: CliIdentity
    session_id: str
    directory: str

    def admits_live_cli(self, harness: object) -> bool:
        """True only while this CLI inbox's bridge is live and matches ``harness``."""
        return self.process.alive() and self.cli.matches_harness(harness)

    def summary(self) -> str:
        return f"{self.cli.label()} · CLI inbox · {self.status}"

    def connection_lines(self, worktree: Checkout) -> tuple[str, ...]:
        return (
            f"CLI: {self.cli.label()}",
            self.model_line(),
            f"Bridge: {self.status} · {self.process.pid_label()}",
            self.model_pick_notice(),
            f"CLI session: {self.session_id or 'not reported'}",
            self.directory_line(worktree),
        )

    def directory_line(self, worktree: Checkout) -> str:
        if not self.directory:
            return f"CLI directory: not reported (thread worktree {worktree.path})"
        if self.directory == str(worktree.path):
            return f"CLI directory: {self.directory} (the thread's worktree)"
        return f"CLI directory: {self.directory} (thread worktree is {worktree.path})"
