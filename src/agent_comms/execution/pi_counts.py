"""Pi's reported counts and their wire domains, decoded once by FieldCodec."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from typing import Annotated, ClassVar

from python_introspect.nominal.field_codec import (
    AcceptsNull,
    ExternalField,
    ExternalJsonShape,
    FieldCodec,
    NullMember,
    PresentMember,
    WireValue,
    boundary_decoder,
)

from agent_comms.execution.agent_event import AgentEvent
from agent_comms.execution.context_reading import (
    ContextReading,
    ContextUsage,
    UnmeasuredContext,
    UnsizedContextUsage,
)


class UsageSession(ABC):
    """Session contract observed when Pi counts settle or report provisional context usage."""

    usage: UsageAccount

    @property
    @abstractmethod
    def accepts_output(self) -> bool: ...

    @abstractmethod
    def context_info(self) -> AgentEvent: ...


class PiCountWire(AcceptsNull):
    """Positive native counts: zero and omission mean not reported."""

    minimum: ClassVar[int] = 1

    @classmethod
    @boundary_decoder
    def decode(cls, value: object) -> PiCount:
        if value is None:
            return UnreportedCount()
        count = FieldCodec.decode(int, value)
        return ReportedCount(count) if count >= cls.minimum else UnreportedCount()

    @classmethod
    def encode(cls, value: object) -> object:
        return FieldCodec.encode(value)

    @classmethod
    def schema(cls) -> dict[str, object]:
        return {"anyOf": [FieldCodec.value_schema(int), UnreportedCount.schema()]}


class TotalCountWire(PiCountWire, ExternalField):
    """Only external totals treat a non-integer as unreported; retained values stay strict."""

    @classmethod
    @boundary_decoder
    def decode_external_value(cls, value: object, record: Mapping[str, object]) -> object:
        return cls.decode(value) if type(value) is int else UnreportedCount()


class NonnegativeCountWire(PiCountWire):
    """Message and component counts may explicitly report zero."""

    minimum = 0


class PiCount(AcceptsNull, ExternalJsonShape, WireValue):
    """Whether Pi reported a count; wire omission is decided once at the field boundary."""

    @classmethod
    def from_wire(cls, value: object) -> PiCount:
        return PiCountWire.decode(value)

    @classmethod
    def schema(cls) -> dict[str, object]:
        return PiCountWire.schema()

    @abstractmethod
    def present(self) -> tuple[ReportedCount, ...]:
        """The reported count, or nothing: NullMember and PresentMember answer it."""

    def matches(self, count: int) -> bool:
        return False

    def observe_size(self, account: UsageAccount) -> None:
        account.size = self

    def update_size(self, account: UsageAccount) -> None:
        pass

    def reading(self, used: PiCount) -> ContextReading:
        return used.unsized()

    def unsized(self) -> ContextReading:
        return UnmeasuredContext()

    def with_size(self, size: int) -> ContextReading:
        return UnmeasuredContext()

    def otherwise(self, other: PiCount) -> PiCount:
        return other

    def plus(self, other: PiCount) -> PiCount:
        """The sum of two counts; an unreported count adds nothing."""
        return other

    def added(self, count: int) -> PiCount:
        return ReportedCount(count)

    def provisional(self, session: UsageSession) -> Iterator[AgentEvent]:
        return iter(())

    def confirm(self, account: UsageAccount) -> None:
        """Only a reported total confirms the context usage."""

    def settle(self, session: UsageSession) -> Iterator[AgentEvent]:
        if session.usage.provisional:
            session.usage.rollback()
            yield session.context_info()


@dataclass(frozen=True)
class UnreportedCount(NullMember, PiCount):
    pass


@dataclass
class UsageAccount:
    used: PiCount = field(default_factory=UnreportedCount)
    size: PiCount = field(default_factory=UnreportedCount)
    confirmed: PiCount = field(default_factory=UnreportedCount)
    provisional: bool = False

    def invalidate(self) -> None:
        self.used = self.confirmed = UnreportedCount()
        self.provisional = False

    def observe(self, tokens: PiCount) -> None:
        self.used = tokens
        self.provisional = True

    def confirm(self, tokens: PiCount) -> None:
        self.used = self.confirmed = tokens
        self.provisional = False

    def rollback(self) -> None:
        self.used = self.confirmed
        self.provisional = False


@dataclass(frozen=True)
class ReportedCount(PresentMember, PiCount):
    count: int

    def to_wire(self) -> int:
        return self.count

    def matches(self, count: int) -> bool:
        return self.count == count

    def update_size(self, account: UsageAccount) -> None:
        account.size = self

    def reading(self, used: PiCount) -> ContextReading:
        return used.with_size(self.count)

    def with_size(self, size: int) -> ContextReading:
        return ContextUsage(self.count, size)

    def unsized(self) -> ContextReading:
        return UnsizedContextUsage(self.count)

    def otherwise(self, other: PiCount) -> PiCount:
        return self

    def plus(self, other: PiCount) -> PiCount:
        return other.added(self.count)

    def added(self, count: int) -> PiCount:
        return ReportedCount(self.count + count)

    def confirm(self, account: UsageAccount) -> None:
        account.confirm(self)

    def provisional(self, session: UsageSession) -> Iterator[AgentEvent]:
        session.usage.observe(self)
        yield session.context_info()

    def settle(self, session: UsageSession) -> Iterator[AgentEvent]:
        if not session.accepts_output:
            yield from super().settle(session)
            return
        session.usage.confirm(self)
        yield session.context_info()


NonnegativePiCount = Annotated[PiCount, NonnegativeCountWire]
TotalPiCount = Annotated[PiCount, TotalCountWire]
