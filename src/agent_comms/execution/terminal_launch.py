"""The process invocation shared by native terminal launch policies."""

from dataclasses import dataclass
import os

from agent_comms.execution.terminal_invocation import TerminalInvocation
from agent_comms.execution.thread_launch import ThreadLaunch


@dataclass(frozen=True)
class TerminalLaunch(TerminalInvocation):

    command: tuple[str, ...]

    env: dict[str, str]

    @property
    def argv(self) -> tuple[str, ...]:
        return self.command

    @staticmethod
    def clean_environment() -> dict[str, str]:
        """A user terminal must not inherit a running agent's launch identity."""
        environment = os.environ.copy()
        ThreadLaunch.strip(environment)
        environment.pop("AGENT_COMMS_PROJECT_SOCKET", None)
        environment.pop("AGENT_COMMS_PROJECT_REQUEST", None)
        return environment
