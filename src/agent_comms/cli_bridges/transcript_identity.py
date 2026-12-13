"""The session identity encoded by a harness's transcript path."""

from abc import ABC, abstractmethod
from pathlib import Path


class TranscriptIdentity(ABC):
    @staticmethod
    @abstractmethod
    def conversation_id_of(source: Path) -> str:
        """Decode the external harness's transcript path into its session ID."""
        ...
