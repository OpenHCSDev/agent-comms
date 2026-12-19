"""The launch contract shared by argv programs and compiled shell scripts."""

from abc import ABC, abstractmethod
from collections.abc import Mapping
from pathlib import Path


class TerminalInvocation(ABC):
    env: Mapping[str, str]

    def working_directory(self) -> Path | None:
        """An invocation without its own directory keeps the Core's current directory."""
        return None

    @property
    @abstractmethod
    def argv(self) -> tuple[str, ...]: ...

    def environment(self) -> Mapping[str, str]:
        return self.env
