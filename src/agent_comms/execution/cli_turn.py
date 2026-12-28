"""The exact turn a live bridge can interrupt without ending its session."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass

from agent_comms.execution.process_platform import ProcessIdentity
from agent_comms.execution.turn_item import NativeTurnId
from agent_comms.nominal.field_codec import ThreadLookup


class CliTurn(ABC):
    def is_interruptible(self) -> bool:
        return False

    def source_address(self) -> str:
        raise ValueError("The CLI has not reported a connected history endpoint to import")

    @abstractmethod
    def require_current(self, owner: ThreadLookup, bridge: ProcessIdentity,
                        observed_at: float) -> InterruptibleCliTurn: ...


@dataclass(frozen=True)
class NoCliTurn(CliTurn):
    def require_current(self, owner: ThreadLookup, bridge: ProcessIdentity,
                        observed_at: float) -> InterruptibleCliTurn:
        raise ValueError("The CLI hasn't offered a current turn to stop.")


@dataclass(frozen=True)
class InterruptibleCliTurn(CliTurn):
    owner: ThreadLookup
    bridge: ProcessIdentity
    session: str
    address: str
    turn_id: NativeTurnId
    opened_at: float

    def is_interruptible(self) -> bool:
        return True

    def source_address(self) -> str:
        return self.address

    def require_current(self, owner: ThreadLookup, bridge: ProcessIdentity,
                        observed_at: float) -> InterruptibleCliTurn:
        if self.owner != owner or self.bridge != bridge:
            raise ValueError("The CLI connection changed. Nothing was stopped.")
        if not self.opened_at <= observed_at:
            raise ValueError("A newer turn started. Nothing was stopped.")
        self.bridge.require_alive()
        return self
