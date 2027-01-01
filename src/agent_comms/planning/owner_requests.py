"""Owner request identities, lifecycle, and original directive references."""

from __future__ import annotations

import time
from abc import abstractmethod
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, ClassVar, Self

from metaclass_registry.declared_family import DeclaredFamily
from python_introspect.nominal.field_codec import (
    NullMember,
    RecordMember,
    SingleFieldValue,
    SubclassUnion,
)

from agent_comms.errors import RelationViolationError
from agent_comms.messaging.channel_targets import NamedTarget
from agent_comms.nominal.field_codec import OwnerRequestKey
from agent_comms.registry.thread_identity import ThreadIncarnation

if TYPE_CHECKING:
    from agent_comms.messaging.bus import BusReader
    from agent_comms.messaging.messages import Message
    from agent_comms.planning.orders import OwnerRequest, Todo, TodoStore
    from agent_comms.registry.registration import Registration


class RequestValue(SubclassUnion, affix=""):
    """One id can be a stored link and an explicitly selected request."""


class RequestLink(RequestValue, declared_name=None):
    @abstractmethod
    def existing_ids(self) -> tuple[OwnerRequestId, ...]: ...

    @abstractmethod
    def require(self) -> OwnerRequestId: ...


class RequestSelection(RequestValue, declared_name=None):
    def for_message(
        self,
        store: TodoStore,
        target: NamedTarget,
        registry: Registration,
    ) -> tuple[OwnerRequest, ...]:
        return tuple(
            request
            for name in target.direct_names
            for request in self.select(store, registry.require(name).acting_identity)
        )

    def for_order(
        self, store: TodoStore, actor: ThreadIncarnation,
        existing: tuple[RequestLink, ...] = (),
    ) -> OwnerRequestId:
        selected = self.select_for_order(store, actor, existing)
        if len(selected) != 1:
            raise RelationViolationError(
                "An order needs exactly one open owner request; "
                "pass --request explicitly to join problems from different requests.")
        return selected[0].id

    def select_for_order(
        self, store: TodoStore, actor: ThreadIncarnation,
        existing: tuple[RequestLink, ...],
    ) -> tuple[OwnerRequest, ...]:
        """An explicit selection may change the request of an existing order."""
        return self.select(store, actor)

    @abstractmethod
    def select(
        self,
        store: TodoStore,
        actor: ThreadIncarnation,
    ) -> tuple[OwnerRequest, ...]: ...


@dataclass(frozen=True, slots=True)
class OwnerRequestId(SingleFieldValue, RequestLink, RequestSelection):
    value: OwnerRequestKey

    def __str__(self) -> str:
        return str(self.value)

    @classmethod
    def new(cls) -> Self:
        return cls(OwnerRequestKey.mint())

    def require(self) -> Self:
        return self

    def existing_ids(self) -> tuple[OwnerRequestId, ...]:
        return (self,)

    def for_message(
        self,
        store: TodoStore,
        target: NamedTarget,
        registry: Registration,
    ) -> tuple[OwnerRequest, ...]:
        return self.select(store, registry.require(target.require_dm_peer()).acting_identity)

    def select(
        self,
        store: TodoStore,
        actor: ThreadIncarnation,
    ) -> tuple[OwnerRequest, ...]:
        request = store.owner_request(self)
        request.require_open(actor)
        return (request,)


@dataclass(frozen=True)
class NoRequestLink(NullMember, RequestLink):
    def existing_ids(self) -> tuple[OwnerRequestId, ...]:
        return ()

    def require(self) -> OwnerRequestId:
        raise RelationViolationError("An unordered problem has no owner request.")


@dataclass(frozen=True)
class NewestOpenRequest(NullMember, RequestSelection):
    def select(
        self,
        store: TodoStore,
        actor: ThreadIncarnation,
    ) -> tuple[OwnerRequest, ...]:
        return store.open_requests(actor, limit=1)

    def select_for_order(
        self, store: TodoStore, actor: ThreadIncarnation,
        existing: tuple[RequestLink, ...],
    ) -> tuple[OwnerRequest, ...]:
        """Only a new problem defaults to the newest open request."""
        identities = tuple(dict.fromkeys(
            identity for link in existing for identity in link.existing_ids()))
        if not identities:
            return self.select(store, actor)
        return tuple(
            request
            for identity in identities
            for request in identity.select(store, actor)
        )


class RequestState(DeclaredFamily, affix="RequestState"):
    def require_open(self, request: OwnerRequestId) -> OpenRequestState:
        raise ValueError(f"Request {request.value} is already completed.")


@dataclass(frozen=True)
class OpenRequestState(RequestState):
    def require_open(self, request: OwnerRequestId) -> Self:
        return self

    def complete(
        self,
        request: OwnerRequestId,
        orders: Sequence[Todo],
        reason: str,
    ) -> CompletedRequestState:
        if orders:
            raise ValueError(f"Request {request.value} still has pending orders.")
        return CompletedRequestState(reason)


@dataclass(frozen=True)
class CompletedRequestState(RequestState):
    reason: str

    def __post_init__(self) -> None:
        if not self.reason.strip():
            raise ValueError("Completing an owner request requires a reason.")


class RequestRevision(SubclassUnion, affix="RequestRevision"):
    @abstractmethod
    def validate(self, requests: Mapping[OwnerRequestId, OwnerRequest]) -> None: ...


@dataclass(frozen=True)
class NoRequestRevision(NullMember, RequestRevision):
    def validate(self, requests: Mapping[OwnerRequestId, OwnerRequest]) -> None:
        pass


@dataclass(frozen=True)
class RequestAtRevision(RecordMember, RequestRevision):
    """A historical directive prefix, not another writable request state."""

    id: OwnerRequestId
    directive_count: int

    def __post_init__(self) -> None:
        if self.directive_count < 0:
            raise ValueError("A directive prefix cannot have negative length.")

    def validate(self, requests: Mapping[OwnerRequestId, OwnerRequest]) -> None:
        request = requests[self.id]
        if self.directive_count > len(request.directives):
            raise RelationViolationError("Request history exceeds its recorded directives.")


@dataclass(frozen=True)
class RequestDirective:
    """One original directive; only a reply linked to that message answers it."""

    window: ClassVar[int] = 10 * 60
    seq: int
    deadline: float

    @property
    def due_time(self) -> str:
        return time.strftime("%H:%M", time.localtime(self.deadline))

    @classmethod
    def from_message(cls, message: Message) -> Self:
        return cls(message.seq, message.timestamp + cls.window)

    def original(self, source: BusReader) -> Message:
        return source.lookup(self.seq)
