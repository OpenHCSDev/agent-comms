"""The runtime coordinates and acknowledgement a transcript cursor consumes."""
from abc import ABC, abstractmethod
from collections.abc import Iterable


class MarksSourceRead[Cut](ABC):
    @abstractmethod
    def mark_read(self, viewer: str, source: str, through: int, cut: Cut) -> None: ...


class TranscriptHistorySource(ABC):
    """Abstract transcript source contract returned by RuntimeLocation.history_source."""
