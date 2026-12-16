"""Original participant/process facts borrowed by the presence family."""
from __future__ import annotations
from abc import ABC, abstractmethod
from typing import Protocol

from agent_comms.execution.process_platform import ProcessIdentity, ProcessState
from agent_comms.registry.thread_identity import OwnerIdentity, ThreadIncarnation, ThreadRole


class ProcessOwner:
    """Process identity for an owner."""

    __slots__ = ()
    process_identity: ProcessState


class PresenceThread(ProcessOwner, ABC):
    name: str
    role: type[ThreadRole]

    @property
    @abstractmethod
    def incarnation(self) -> ThreadIncarnation: ...

    @property
    @abstractmethod
    def process_alive(self) -> bool: ...

    @abstractmethod
    def require_process(self) -> ProcessIdentity: ...


class PresenceEntry(Protocol):
    @property
    def thread(self) -> PresenceThread: ...

    @property
    def owner_generation(self) -> int: ...

    def matches_name(self, name: str) -> bool: ...


class PresenceSnapshot(ABC):
    __slots__ = ()

    @abstractmethod
    def owner_identity(self, name: str) -> OwnerIdentity: ...
