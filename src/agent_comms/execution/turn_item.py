from __future__ import annotations

import re
from abc import abstractmethod
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import (
    TYPE_CHECKING,
    Self,
)

from python_introspect.nominal.field_codec import (
    Id128,
    NominalSpelling,
    NominalText,
    NullMember,
    RecordMember,
    SubclassUnion,
)

from agent_comms.errors import RelationViolationError
from agent_comms.messaging.channel_targets import NamedTarget
from agent_comms.messaging.message_reference import MessageReference

if TYPE_CHECKING:
    from agent_comms.coordination.session import NativeCapture
    from agent_comms.execution.transcript_routes import _SessionRoutes
    from agent_comms.execution.transcript_sources import ExternalTranscript
    from agent_comms.messaging.routing import Routing


class NativeTurnId(NominalText):
    """A harness's own turn key: a Codex turn id, a Claude opening record UUID, an OpenCode message id
    or a Pi input id. Never one of our Id128 kinds; only equality is defined.
    """


class NativeTurnIdText(NominalSpelling[NativeTurnId]):
    spelling = re.compile(r"\S{1,4096}")


class SourceTurn(SubclassUnion, affix="SourceTurn"):
    """A source-named turn, never a guess from the newest transcript row."""

    def external_answers(
        self, open_capture: Callable[[], AbstractContextManager[NativeCapture]],
        transcript: ExternalTranscript, route: NamedTarget,
    ) -> tuple[MessageReference, ...]:
        """An absent source opens neither the registry nor the external transcript."""
        return ()

    @abstractmethod
    def require_id(self) -> NativeTurnId: ...


@dataclass(frozen=True)
class NoSourceTurn(NullMember, SourceTurn):
    """No external turn was supplied; no external answer links may be inferred."""

    def require_id(self) -> NativeTurnId:
        raise RelationViolationError("Confirmed input has no source turn")


@dataclass(frozen=True)
class NamedSourceTurn(RecordMember, SourceTurn):
    id: NativeTurnId

    def require_id(self) -> NativeTurnId:
        return self.id

    def external_answers(
        self, open_capture: Callable[[], AbstractContextManager[NativeCapture]],
        transcript: ExternalTranscript, route: NamedTarget,
    ) -> tuple[MessageReference, ...]:
        with open_capture() as boundary, boundary.reading() as source:
            return source.answering(transcript.opening_for(self.id), route, boundary.registry)


class EntryRoutingSource:
    """Contract for a native entry or ID that resolves its routing in a route map."""

    def routing_in(self, routes):
        raise NotImplementedError


class FreshNativeId(EntryRoutingSource, NominalText):
    """An opaque harness key Core may mint, with the harness's free text spelling."""

    @classmethod
    def fresh(cls) -> Self:
        return cls(Id128.mint())

    def routing_in(self, routes: _SessionRoutes) -> Routing:
        return routes[self]


class FreshNativeIdText(NominalSpelling[FreshNativeId]):
    spelling = NativeTurnIdText.spelling


class PiRequestKey(FreshNativeId):
    """A Pi command's request correlation key."""


class NativeItemId(FreshNativeId):
    """One item within a harness's turn."""


class UsageChargeId(NominalText):
    """A billing entry within a goal attempt."""


class UsageChargeIdText(NominalSpelling[UsageChargeId]):
    spelling = NativeTurnIdText.spelling


class ProviderResponseId(UsageChargeId):
    """The provider's original response identity, decoded from Pi."""


class CompactionChargeId(UsageChargeId, FreshNativeId):
    """A locally minted billing entry for a compaction without a response id."""


@dataclass(frozen=True)
class TurnItem:
    turn_id: NativeTurnId
    item_id: NativeItemId

    @property
    def key(self) -> TurnItem:
        return TurnItem(self.turn_id, self.item_id)
