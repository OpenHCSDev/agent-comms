"""Original participant/process facts borrowed by the presence family."""
from __future__ import annotations
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Protocol

from agent_comms.execution.process_platform import ProcessIdentity, ProcessState
from agent_comms.nominal.field_codec import AcpSessionId, TurnId
from agent_comms.registry.thread_identity import OwnerIdentity, ThreadIncarnation, ThreadRole
from agent_comms.registry.thread_identity_source import ThreadIdentitySource


class RegistryPathRead(ABC):
    __slots__ = ()
    path: Path


class ActivityRegistration[Owner, NativeOwner, Snapshot, Storage, Route, Lease, Completion](ABC):
    __slots__ = ()
    store: RegistryPathRead
    storage_rule: Storage

    @abstractmethod
    def snapshot(self) -> Snapshot: ...

    @abstractmethod
    def require(self, name: str) -> Owner: ...

    @abstractmethod
    def lease_local_turn(
        self, name: str, turn_id: TurnId, *, routing: Route = ...,
    ) -> tuple[NativeOwner, int]: ...

    @abstractmethod
    def release_turn(self, lease: Lease) -> tuple[bool, Completion]: ...


class TaggedThreadSource(ThreadIdentitySource):
    __slots__ = ()

    tags: frozenset[str]

    def personal_channels(self) -> frozenset[str]:
        """The ``##owner`` channels this source is a member of beside its tags."""
        return frozenset()

    def channel_tags(self) -> frozenset[str]:
        """What makes this source a channel member: its tags and its personal channels."""
        return self.tags | self.personal_channels()


class NativeAnswerRead[Reference](ABC):
    @abstractmethod
    def answered_inputs(self, references: tuple[Reference, ...]) -> frozenset[Reference]: ...


class CursorMetadataRead[Update](ABC):
    @abstractmethod
    async def observed_metadata(self, thread_name: str, session_id: AcpSessionId) -> tuple[Update, ...]: ...


class ThreadSourceReader[Presentation](ABC):
    """A presentation asks its captured source owner to acquire its evidence."""

    @abstractmethod
    def read_source(self, name: str, ordinary: Presentation) -> Presentation: ...


class NotificationSelectionRead[Reply](ABC):
    @abstractmethod
    def read_without_assignments(self) -> Reply: ...


class ThreadRoleSource(ABC):
    __slots__ = ()

    role: type[ThreadRole]


class ClaimGenerationRead(ABC):
    """Reads the current claim generation of a name."""

    __slots__ = ()

    @abstractmethod
    def claim_generation(self, name: str) -> int: ...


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
