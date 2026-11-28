"""Original locked-namespace read contract for capturing local executable authority."""

from __future__ import annotations

from abc import abstractmethod

from agent_comms.registry.claim_generation_read import ClaimGenerationRead
from agent_comms.registry.threads import Thread


class NativeOwnerRegistry(ClaimGenerationRead):
    """The original locked namespace reads needed to capture local executable authority."""

    __slots__ = ()

    @abstractmethod
    def require_active(self, name: str) -> Thread: ...

    @abstractmethod
    def require_member[Kind: Thread](self, name: str, kind: type[Kind]) -> Kind: ...
