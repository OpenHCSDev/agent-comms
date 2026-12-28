"""The operations a decoded storage effect may ask its admission context to perform."""

from abc import ABC, abstractmethod
from collections.abc import Callable
from pathlib import Path

from agent_comms.projects.remote_transport import RemoteWriteTarget
from agent_comms.projects.repository_sources import RepositorySource


class CheckoutDestination(ABC):
    """Which checkout a storage effect requests, independent of its Git phase."""

    @classmethod
    @abstractmethod
    def select(cls, reuse: Callable[[], Path], declared: Path, /) -> Path: ...


class StorageAdmission(ABC):
    """Effects depend on admission operations, not the composition root implementing them."""

    @abstractmethod
    def require_write(self, path: Path) -> None: ...

    def require_remote_write(
        self, target: RemoteWriteTarget, shell: tuple[str, ...], cwd: Path,
    ) -> None:
        self.deny(
            'Remote writes need an existing-session transport binding in this storage admission.')

    def require_remote_command(
        self, host: str, command: str, shell: tuple[str, ...], cwd: Path,
    ) -> None:
        self.deny('Remote execution needs a declared command and its bound transport.')

    @abstractmethod
    def deny(self, reason: str) -> None: ...

    def deny_repository_operation(self, reason: str) -> None:
        """Non-Core admission contexts keep the refusal without tool discovery."""
        self.deny(reason)

    @abstractmethod
    def require_floor(self) -> None: ...

    @abstractmethod
    def require_checkout(
        self, path: Path, repository: RepositorySource,
        destination: type[CheckoutDestination],
    ) -> None: ...

    @abstractmethod
    def require_repository_donors(self, repository: RepositorySource) -> None: ...

    @abstractmethod
    def remove_checkout(self, path: Path) -> None: ...
