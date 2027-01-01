"""Bus-domain nominal identifiers, session selections, and view exclusions."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import ClassVar, Self

from python_introspect.nominal.field_codec import (
    BoundedText,
    HexDigits,
    Id128,
    MalformedRecord,
    NominalSpelling,
    NominalText,
    NullMember,
    Sha256Text,
    ViewExclusion,
)
from python_introspect.nominal.json_schema import JsonValue


class ActivityExclude(ViewExclusion):
    pass


class HudExclude(ViewExclusion):
    pass


class StatusExclude(ViewExclusion):
    pass


class ReportExclude(ViewExclusion):
    pass


class ArgumentsExclude(ViewExclusion):
    pass


class ContentExclude(ViewExclusion):
    pass


class PublicationExclude(ViewExclusion):
    pass


class PresenceExclude(ViewExclusion):
    pass


class PublicExclude(ViewExclusion):
    pass


class HistoryExclude(ViewExclusion):
    pass


class ArtifactExclude(ViewExclusion):
    pass


class CatalogExclude(ViewExclusion):
    pass


class SealExclude(ViewExclusion):
    pass


class IdentityExclude(ViewExclusion):
    pass


class AcpSessionSelection:
    """Whether an ACP session is bound; each answer here is the unbound one, and the bound
    id overrides it."""

    bound: ClassVar[bool] = False

    def accepts(self, session: AcpSessionId) -> bool:
        """An unbound attachment takes whichever session answers first."""
        return True

    def selected[T](self, unbound: T, bound: Callable[[AcpSessionId], T]) -> T:
        """The caller's answer for this selection: its unbound answer, or its bound one."""
        return unbound


class AcpSessionId(NominalText, AcpSessionSelection):
    """A local ACP attachment/execution identifier, not a native Pi journal ID."""

    bound = True

    def accepts(self, session: AcpSessionId) -> bool:
        return self == session

    def selected[T](self, unbound: T, bound: Callable[[AcpSessionId], T]) -> T:
        return bound(self)


class AcpSessionIdText(NominalSpelling[AcpSessionId]):
    spelling = re.compile(r"\S{1,4096}")


@dataclass(frozen=True)
class NoAcpSessionId(NullMember, AcpSessionSelection):
    """No ACP session is bound yet: a tab or saved row before the agent answers new_session."""


class StoredSessionId(NominalText):
    """The session a harness's stored history names: a Claude transcript's stem, a Codex
    rollout's or an OpenCode export's session, a Pi journal's entry."""


class StoredSessionIdText(NominalSpelling[StoredSessionId]):
    spelling = re.compile(r"\S{1,4096}")


class UiGrantId(Id128):
    """Public revocation identity; it is not the bearer secret."""


class QuestionId(Id128):
    """One question a harness put to the person on the bus."""


class ClaimId(Id128):
    pass


class RpcCallId(Id128):
    """One JSON-RPC call this client posts: its request id and its progress token."""


class TurnId(Id128):
    pass


class GoalId(Id128):
    pass


class RootId(Id128):
    pass


class ThreadLookup(Id128):
    pass


class ToolCallId(NominalText):
    """A provider's own tool call identity, spelled exactly as the provider sends it
    (OpenAI Responses joins ``call_...|fc_...``). Only equality is defined; slots hash it.
    """


class ToolCallIdText(NominalSpelling[ToolCallId]):
    spelling = re.compile(r"\S{1,256}")


class BackgroundRunId(NominalText):
    """A retained background run identity returned by run_background."""


class BackgroundRunIdText(NominalSpelling[BackgroundRunId]):
    spelling = re.compile(r"[^/\x00]+")


class InputId(Id128):
    pass


class SlotId(Id128):
    """The consumed tool slot, distinct from the input that produced it."""


class GoalWaitId(Id128):
    """One recorded dependency wait for a goal."""


class AttemptId(Id128):
    """One reserved execution attempt of a goal generation."""


@dataclass(frozen=True)
class NoAttemptId(NullMember):
    """A ready goal generation has not reserved an attempt."""


class AttemptToken(Id128):
    """The authority held by the owner of a reserved attempt."""


class RetryDecisionId(Id128):
    """One explicit authorization to retry goal work."""


class PageRequestId(Id128):
    """One request for an earlier transcript page."""


class RestartId(Id128):
    """One queued owner restart."""


class RoomTicket(Id128):
    """One storage-room claim."""


class HuntId(Id128):
    """One recorded teammate hunt."""


class ContextStoreId(Id128):
    """The original context store shared by its recorded turns."""


class ScratchName(Id128):
    """A unique suffix for a disposable file."""


class OwnerRequestKey(Id128):
    """One original owner directive and the work serving it."""


class TranscriptRecordId(NominalText):
    """One record of a harness's own transcript, as the harness writes it."""


class TranscriptRecordIdText(NominalSpelling[TranscriptRecordId]):
    """Claude Code spells every transcript record with a UUID."""

    spelling = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


class MessageId(NominalText):
    @classmethod
    def mint(cls, text: str) -> Self:
        return cls(hashlib.sha256(text.encode()).hexdigest()[: MessageIdText.digits])


class MessageIdText(NominalSpelling[MessageId], HexDigits):
    """A bus message's content identity, the first twelve hex digits of the SHA-256
    of sender, target, timestamp and body.
    """

    digits = 12


class OrderId(NominalText):
    """One immutable problem order identity."""

    @classmethod
    def mint(cls) -> Self:
        return cls(Id128.mint()[: OrderIdText.digits])


class OrderIdText(NominalSpelling[OrderId], HexDigits):
    digits = 12


class AssignmentId(NominalText):
    """One recipient's wake claim on one bus message."""

    cohort_codec: ClassVar[str] = "cohort-v1:"

    @classmethod
    def cohort(cls, identity: bytes) -> Self:
        """The claim a sealed cohort mints for one member's identity."""
        return cls(cls.cohort_codec + hashlib.sha256(identity).hexdigest())

    def require_cohort(self) -> Self:
        """Only a cohort-minted claim binds a wake."""
        if not self.startswith(self.cohort_codec):
            raise MalformedRecord("AssignmentId is not cohort-minted")
        Sha256Text.from_text(self.removeprefix(self.cohort_codec))
        return self


class AssignmentIdText(NominalSpelling[AssignmentId]):
    """Spelled and stored as BoundedText, so the wake claim's stored form is unchanged."""

    spelling = re.compile(rf"[\s\S]{{1,{BoundedText.max_length}}}")

    @classmethod
    def schema(cls) -> dict[str, JsonValue]:
        return BoundedText.schema()
