"""What a message carries beside its record, named before the commit its readers wake on."""

from __future__ import annotations

from abc import ABC, abstractmethod

from agent_comms.messaging.message_reference import MessageReference


class Carried(ABC):
    @abstractmethod
    def named(self, message: MessageReference) -> None:
        """The publication has its reference and has not committed."""


class CarriesNothing(Carried):
    def named(self, message: MessageReference) -> None:
        pass
