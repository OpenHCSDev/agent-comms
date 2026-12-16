"""Declared JSON boundaries shared by Core's CLI and external CLI adapters."""

from __future__ import annotations

import builtins
from abc import ABC
from collections.abc import Mapping
from graphlib import TopologicalSorter
from itertools import groupby
from typing import Annotated, ClassVar, Never, Self, Union

from metaclass_registry.declared_family import UnknownFamilyMember
from pydantic import (
    Discriminator,
    GetCoreSchemaHandler,
    JsonValue,
    Tag,
    computed_field,
    field_validator,
    model_validator,
)
from pydantic_core import CoreSchema
from typing_extensions import TypeForm

from agent_comms.cli_verbs.reply_output import PrintedReply
from agent_comms.cli_bridges.wire_models import DeclaredWireFamily, WireModel
from agent_comms.coordination.errors import CoordinationReadUnavailable
from agent_comms.errors import RelationViolationError, UnexposedToolError
from agent_comms.nominal.field_codec import DeclaredError, DeclaredErrorRecord, ErrorRecorder, TimestampText
from agent_comms.storage.maintenance_barrier import MaintenanceHeldError
from agent_comms.storage.recorded_time import UnrecordedTimeError


class CompactionAwareWire:
    """Wire records that may mark a compaction boundary; most records mark none."""

    def compacted_at(self) -> tuple[Never, ...]:
        return ()


class DeliveryAwareWire:
    """Wire records that may carry bus message delivery evidence; most carry none."""

    def delivered(self) -> tuple[Never, ...]:
        return ()


class TurnEndingWire:
    """Wire records that may end a turn; most records do not."""

    def ends_turn(self) -> bool:
        return False


class RequestTextWire:
    """Wire records that may carry a prompt request text; most carry none."""

    def request(self) -> str:
        """The prompt this record carries, read without the session around it."""
        return ''


class SubagentProgressWire:
    """Wire content blocks that may decide a subagent's progress; most decide nothing."""

    def subagent_progress(self, record: object) -> tuple[Never, ...]:
        return ()


class SessionUpdateWire:
    """Wire records that may emit session-level runtime updates; most emit none."""

    def updates(self, session: object) -> tuple[Never, ...]:
        return ()


class RecordUpdateWire:
    """Wire blocks or payloads that may emit record-scoped runtime updates; most emit none."""

    def updates(self, record: object, session: object) -> tuple[Never, ...]:
        return ()


class HistoryRecord(RequestTextWire, ABC):
    """One stored line of a harness session, as JsonLines reads it."""

    def begins_history(self) -> bool:
        """Whether the harness replaced everything before this record (compaction)."""
        return False

    def owner_words(self) -> tuple[str, ...]:
        """What the person typed in this record; most records carry none."""
        return ()


class BeginsHistory:
    """History or system records that mark the beginning of a retained history slice."""

    def begins_history(self) -> bool:
        return True


class HistoryBoundaryRecord(BeginsHistory, HistoryRecord):
    """History records that mark the beginning of a retained history slice."""


class TimestampedWire(WireModel):
    """A source record's original ISO timestamp, decoded before making any events."""

    timestamp: float

    @model_validator(mode="before")
    @classmethod
    def require_source_time(cls, value):
        if isinstance(value, dict) and value.get("timestamp") is None:
            raise UnrecordedTimeError(f"{cls.__name__} has no recorded timestamp")
        return value

    @field_validator("timestamp", mode="before")
    @classmethod
    def epoch(cls, value: str) -> float:
        return TimestampText.from_text(value).at.timestamp()


class WireHeader(WireModel):
    type: str


class TaggedWire(DeclaredWireFamily, WireModel, ABC, affix="", declared_name=None):
    """A JSON type tag supplied by its declared class, not caller policy."""

    header: ClassVar[builtins.type[WireHeader]] = WireHeader

    @classmethod
    def tag(cls) -> str:
        return cls.declared_name

    @classmethod
    def selection_key(cls) -> str:
        """Select a wire member by its tag, independently of its declaration name."""
        return cls.tag()

    @classmethod
    def declared_tags(cls) -> frozenset[str]:
        return frozenset(member.tag() for member in cls.members_with(cls))

    @classmethod
    def undeclared_tag(cls, tag: str) -> str:
        """The tag to decode a record by when this family declares no member for its own.

        A family whose tags are exactly its declared members keeps the tag, and
        the union refuses the record. A family an external CLI extends names one
        of its members instead, so a tag written by a newer CLI stays readable.
        """
        return tag

    @computed_field
    @property
    def type(self) -> str:
        return self.tag()

    @classmethod
    def refine_tag(cls, value: Mapping[str, object]) -> str:
        """Refine this member's wire tag from extra envelope fields when one wire tag splits
        into specialized record classes."""
        del value
        return cls.tag()

    @classmethod
    def tag_of(cls, value: Mapping[str, object] | TaggedWire) -> str:
        if not isinstance(value, Mapping):
            return value.type
        tag = cls.header.model_validate(value).type
        if tag not in cls.declared_tags():
            return cls.undeclared_tag(tag)
        return cls.member_selected(tag).refine_tag(value)

    @classmethod
    def declared_union(cls) -> TypeForm[Self]:
        variants = []
        declarations = sorted(cls.members_with(cls), key=lambda member: member.tag())
        for wire_tag, group in groupby(declarations, key=lambda member: member.tag()):
            members = tuple(group)
            hierarchy = TopologicalSorter(
                {
                    member: tuple(base for base in member.__mro__[1:] if base in members)
                    for member in members
                }
            )
            # An inherited specialization must precede its general parent.
            alternatives = Union[*reversed(tuple(hierarchy.static_order()))]
            variants.append(Annotated[alternatives, Tag(wire_tag)])
        return Annotated[Union[*variants], Discriminator(cls.tag_of)]


class ClaudeWireRecord(
    TaggedWire, CompactionAwareWire, TurnEndingWire, SessionUpdateWire, declared_name=None
):
    """Tagged Claude wire record carrying compaction, turn-ending, and session-update hooks."""


class DeclaredMembers:
    """Decodes the annotated family as the union of its declared members."""

    def __get_pydantic_core_schema__(
        self, family: type[TaggedWire], handler: GetCoreSchemaHandler
    ) -> CoreSchema:
        return handler(family.declared_union())


class OpenWire(TaggedWire, declared_name=None):
    """A family whose source adds kinds freely: a tag it does not declare decodes as its
    member tagged 'foreign', which carries no conversation."""

    @classmethod
    def tag_of(cls, value: Mapping[str, object] | TaggedWire) -> str:
        tag = super().tag_of(value)
        try:
            cls.member_selected(tag)
        except UnknownFamilyMember:
            return "foreign"
        return tag


class WatchLine(TaggedWire, affix=""):
    """One declared line a Core command writes for its caller to decode."""


class CoreError(PrintedReply, WatchLine, declared_name=None):
    """One-line Core failure; each member owns its source and watch behavior."""

    exception_type: ClassVar[builtins.type]
    """The errors this member carries: the first member along an error's MRO carries it."""

    def is_retryable(self) -> bool:
        return False
    error: str

    def to_wire(self) -> object:
        return self.model_dump(mode="json", by_alias=True)

    def compact_text(self) -> str:
        return f"{self.declared_name}: {self.error}"

    @classmethod
    def decoded(cls, text: str) -> CoreError:
        """Read the declared error family once at a reply boundary."""
        return WireModel.adapter(cls.declared_union()).validate_json(text)

    def raise_error(self) -> Never:
        """Keep the failure's declared recovery contract across the wire."""
        raise self.exception_type(self.error)

    @classmethod
    def from_exception(cls, error: BaseException) -> CoreError:
        members = {member.exception_type: member for member in cls.members_with(cls)}
        message = str(error)
        cause = error.__cause__ or (None if error.__suppress_context__ else error.__context__)
        while cause is not None:
            message += f"; caused by {builtins.type(cause).__name__}: {cause}"
            cause = cause.__cause__ or (None if cause.__suppress_context__ else cause.__context__)
        for declaration in builtins.type(error).__mro__:
            if declaration in members:
                return members[declaration].carrying(error, message)
        raise TypeError("No declared Core error handles this exception")

    @classmethod
    def carrying(cls, error: BaseException, message: str) -> Self:
        """This member carrying ``error``, told as ``message``."""
        return cls(error=message)


class UnavailableCoreError(CoreError, declared_name="unavailable"):
    exception_type = CoordinationReadUnavailable

    def is_retryable(self) -> bool:
        return True


class HeldCoreError(CoreError, declared_name="held"):
    """The bus went into maintenance."""

    exception_type = MaintenanceHeldError


class UnexposedCoreError(CoreError, declared_name="unexposed"):
    """The connector exposes no such tool to this caller (`UnexposedToolError`)."""

    exception_type = UnexposedToolError


class DeclaredCoreError(CoreError, declared_name="declared"):
    """A declared error crosses as itself: its class's name and its declared form, rebuilt on
    the far side as that same error. A refusal a caller recovers from (a ReloadRequired page
    read, a Refused command) stays that refusal on a remote UI rather than a failed call."""

    exception_type = DeclaredError
    error_class: str
    declared: JsonValue

    @classmethod
    def carrying(cls, error: BaseException, message: str) -> Self:
        record = ErrorRecorder.declared(error)
        return cls(error=message, error_class=record.error_class, declared=record.declared)

    def raise_error(self) -> Never:
        raise DeclaredErrorRecord(self.error_class, self.declared).error(BaseException)


class FailedCoreError(CoreError, declared_name="failed"):
    """Any other failure. Declared on ``object``, which every MRO ends with: a declared error
    lists DeclaredError after its exception base, so BaseException precedes it in that MRO
    (ErrorRecorder declares its reported form on ``object`` for the same reason)."""

    exception_type = object

    def raise_error(self) -> Never:
        """An unspecified Core failure remains a failed call, never a deferral."""
        raise RelationViolationError(self.error)


type Declared[Family: TaggedWire] = Annotated[Family, DeclaredMembers()]


class StructuredTurnWire(CompactionAwareWire, TurnEndingWire, SessionUpdateWire):
    """A wire record carrying compaction, turn-ending, and session-update signals."""
