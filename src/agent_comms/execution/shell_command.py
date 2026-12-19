"""Compile shell scripts and ACP argv once for shared terminal execution."""

from __future__ import annotations

import os
import shlex
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType

from agent_comms.execution.terminal_environment import for_child, login_shell
from agent_comms.execution.terminal_invocation import TerminalInvocation


@dataclass
class Command(TerminalInvocation):
    """A command and corresponding environment."""

    script: str
    """One compiled shell invocation; never reclassified from its text."""
    env: Mapping[str, str]
    """Environment variables."""
    cwd: str = ""
    """Current working directory."""
    shell: str = field(default_factory=lambda: login_shell(os.environ), kw_only=True)
    """Original launch shell; catalog scripts explicitly select /bin/sh."""

    @classmethod
    def for_script(
        cls, script: str, *, env: Mapping[str, str] = MappingProxyType({}), cwd: str = ""
    ) -> Command:
        """Catalog shell scripts use the standard shell and terminal environment."""
        return cls(script, for_child(os.environ) | dict(env), cwd, shell="/bin/sh")

    @classmethod
    def for_argv(
        cls, command: str, args: list[str], *, env: Mapping[str, str], cwd: str
    ) -> Command:
        """Compile ACP executable/arguments exactly once at its typed boundary."""
        return cls(shlex.join([command, *args]), env, cwd)

    def working_directory(self) -> Path:
        return Path(self.cwd) if self.cwd else Path.cwd()

    def environment(self) -> Mapping[str, str]:
        return os.environ | self.env

    @property
    def argv(self) -> tuple[str, str, str]:
        return self.shell, "-c", self.script

    def __str__(self) -> str:
        return self.script
