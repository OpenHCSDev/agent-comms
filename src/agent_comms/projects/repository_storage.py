"""The donor-path contract repository sources need from their storage owner."""

from abc import ABC, abstractmethod
from pathlib import Path

from agent_comms.projects.repository_name import RepositoryName




class RepositoryReader(ABC):
    """A declared tool that can show its actual read-only repository call."""

    @classmethod
    @abstractmethod
    def example(cls, root: Path) -> str: ...
