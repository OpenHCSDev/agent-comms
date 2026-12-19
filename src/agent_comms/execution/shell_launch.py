"""Interactive shell policy over the shared native terminal process invocation."""

from dataclasses import dataclass
from pathlib import Path
import shlex

from agent_comms.execution.terminal_environment import for_child, login_shell
from agent_comms.execution.terminal_launch import TerminalLaunch


@dataclass(frozen=True)
class ShellLaunch(TerminalLaunch):
    directory: Path

    @classmethod
    def for_directory(cls, directory: Path) -> ShellLaunch:
        environment = for_child(cls.clean_environment())
        shell = login_shell(environment)
        return cls(
            (shell, "-c", f"exec {shlex.quote(shell)} -i"),
            environment,
            directory,
        )

    def working_directory(self) -> Path:
        return self.directory
