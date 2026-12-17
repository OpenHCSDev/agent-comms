from __future__ import annotations

from abc import ABC, abstractmethod

from agent_comms.cli_bridges.delivery_outcome import Outcome
from agent_comms.execution.input_key import InputKey
from agent_comms.nominal.field_codec import RootId


class MarksSourceRead[Cut](ABC):
    @abstractmethod
    def mark_read(self, viewer: str, source: str, through: int, cut: Cut) -> None: ...


class TranscriptHistorySource(ABC):
    """Abstract transcript source contract returned by RuntimeLocation.history_source."""


class InputLookup[Attempt](ABC):
    __slots__ = ()

    @abstractmethod
    def lookup(self, key: InputKey) -> Attempt: ...


class DeliversInput[Message](ABC):
    """Places a bus message in front of the runtime's model."""

    @abstractmethod
    async def deliver(self, message: Message) -> type[Outcome]:
        """Return the runtime's evidence of delivery; the caller owns completion."""


class InputRootAuthority(ABC):
    __slots__ = ()

    @property
    @abstractmethod
    def namespace(self) -> RootId:
        """Require the original native namespace; a public registry has none."""

    @abstractmethod
    def require_root(self, root_id: RootId, error: Exception) -> None: ...
