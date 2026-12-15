"""Context-manager protocol for resources closed on exit."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Self


class ClosableResource(ABC):
    """A resource whose context-manager exit closes it."""

    @abstractmethod
    def close(self) -> None: ...

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_exc) -> None:
        self.close()
