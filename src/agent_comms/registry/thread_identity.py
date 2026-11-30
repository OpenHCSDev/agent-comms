from __future__ import annotations

import hashlib
import math
from abc import ABC, abstractmethod
from collections.abc import Callable, Iterable, MutableMapping, Sequence
from dataclasses import dataclass, field, replace
from functools import cached_property
from typing import TYPE_CHECKING, Annotated, ClassVar, Self, TypeVar

from agent_comms.errors import RelationViolationError, RetiredThreadError
from agent_comms.execution.participant_identity import ParticipantIdentity
from agent_comms.messaging.message_clock_source import SenderClockSource
from agent_comms.messaging.projection_source import ProducedRow, ProjectionSource
from agent_comms.messaging.response_policy import (
    CollectivePolicy,
    InformationalPolicy,
    ResponsePolicy,
)
from agent_comms.nominal.class_fact import ClassFact
from agent_comms.nominal.compact_text import CompactText
from agent_comms.nominal.declared_family import (
    DeclaredFamily,
    UniqueExternalSelector,
    UnknownFamilyMember,
    declared_words,
)
from agent_comms.nominal.field_codec import (
    DisclosureIdentity,
    FieldCodec,
    SingleFieldValue,
    ThreadLookup,
    TurnId,
    WireName,
    WireValue,
)
from agent_comms.registry.cli_options import JsonFlagRecord

if TYPE_CHECKING:
    from agent_comms.execution.process_identity import ProcessIdentity
    from agent_comms.messaging.messages import Message
    from agent_comms.messaging.read_ledger import ReadDocument, ReadLedger
    from agent_comms.registry.registry_provenance import RegistryProvenance
    from agent_comms.registry.threads import Thread

T = TypeVar("T")


@dataclass(frozen=True, slots=True, order=True)
class ToolName(SingleFieldValue):
    """A name supplied by the runtime's offered-tool declaration."""

    value: str


class OfferedTools(DeclaredFamily, affix="OfferedTools"):
    """No observation, a reported catalogue, or an explicitly unreported catalogue."""

    @abstractmethod
    def changes_from(self, previous: OfferedTools) -> tuple[str, ...]: ...

    @abstractmethod
    def before_reported(self, current: ReportedTools) -> tuple[str, ...]: ...

    @abstractmethod
    def before_unreported(self, current: UnreportedTools) -> tuple[str, ...]: ...

    @abstractmethod
    def on_version(self, version: str) -> tuple[OfferedTools, ...]: ...

    @abstractmethod
    def restarted_over(self, before: OfferedTools) -> OfferedTools: ...

    def on_catalogue(self, names: frozenset[ToolName]) -> tuple[OfferedTools, ...]:
        return ()

    def without_catalogue(self) -> tuple[OfferedTools, ...]:
        return ()

    def tool_named(self, name: str) -> ToolName:
        """The offered tool ``name`` names; a catalogue that never reported one names none."""
        raise UnknownFamilyMember(f"{name!r} is not a tool this thread was offered")

    def fills_version(self, version: str) -> bool:
        return False

    def filled_by(self, current: OfferedTools) -> bool:
        return False


@dataclass(frozen=True)
class UnobservedTools(OfferedTools):
    """No runtime has reported yet; this member never produces a publication."""

    def changes_from(self, previous: OfferedTools) -> tuple[str, ...]:
        return ()

    def before_reported(self, current: ReportedTools) -> tuple[str, ...]:
        return ()

    def before_unreported(self, current: UnreportedTools) -> tuple[str, ...]:
        return ()

    def on_version(self, version: str) -> tuple[OfferedTools, ...]:
        return (UnreportedTools(version),)

    def restarted_over(self, before: OfferedTools) -> OfferedTools:
        return before  # Nothing observed: the last real record stays the comparison.

    def filled_by(self, current: OfferedTools) -> bool:
        return True


@dataclass(frozen=True)
class ObservedTools(OfferedTools, declared_name=None):
    version: str

    def unreported_change(self, version: str) -> tuple[str, ...]:
        return (
            (f"runtime {self.version} -> {version}, tool set unreported",)
            if self.version != version
            else ()
        )

    def before_unreported(self, current: UnreportedTools) -> tuple[str, ...]:
        return self.unreported_change(current.version)

    def on_version(self, version: str) -> tuple[OfferedTools, ...]:
        return (UnreportedTools(version),) if self.version != version else ()

    def on_catalogue(self, names: frozenset[ToolName]) -> tuple[OfferedTools, ...]:
        return (ReportedTools(self.version, names),)

    def without_catalogue(self) -> tuple[OfferedTools, ...]:
        return (UnreportedTools(self.version),)

    def fills_version(self, version: str) -> bool:
        return self.version == version

    def restarted_over(self, before: OfferedTools) -> OfferedTools:
        return self


@dataclass(frozen=True)
class ReportedTools(ObservedTools):
    # Not ``names``: dataclass would take the inherited DeclaredFamily.names as its default.
    tools: Annotated[frozenset[ToolName], WireName("names")]

    def tool_named(self, name: str) -> ToolName:
        offered = ToolName(name)
        return offered if offered in self.tools else super().tool_named(name)

    def changes_from(self, previous: OfferedTools) -> tuple[str, ...]:
        return previous.before_reported(self)

    def before_reported(self, current: ReportedTools) -> tuple[str, ...]:
        missing = self.tools - current.tools
        return (
            (
                f"missing tools {', '.join(sorted(name.value for name in missing))}; "
                f"runtime {current.version}",
            )
            if missing
            else ()
        )


class UnreportedTools(ObservedTools):
    def filled_by(self, current: OfferedTools) -> bool:
        return current.fills_version(self.version)

    def changes_from(self, previous: OfferedTools) -> tuple[str, ...]:
        return previous.before_unreported(self)

    def before_reported(self, current: ReportedTools) -> tuple[str, ...]:
        return self.unreported_change(current.version)


@dataclass(frozen=True, slots=True)
class ThreadIncarnation(CompactText, JsonFlagRecord, WireValue):
    value_flag: ClassVar[str] = "--thread-incarnation"

    def compact_text(self) -> str:
        return self.name
    def hands_out_released_work(self) -> bool:
        """Whether work this actor released goes to an idle unit without a teammate turn."""
        return False
    name: Annotated[str, DisclosureIdentity()]

    @property
    @abstractmethod
    def wire_birth(self) -> float:
        """Only the external spelling of this member's birth evidence."""

    def to_wire(self) -> dict[str, str | float]:
        return {"name": self.name, "created_at": self.wire_birth}

    @classmethod
    def schema(cls) -> dict:
        return FieldCodec.record_schema(ThreadIncarnationRecord)

    @classmethod
    def from_wire(cls, data: dict) -> ThreadIncarnation:
        return FieldCodec.decode(ThreadIncarnationRecord, data).incarnation()

    @classmethod
    def deleted(cls, name: str) -> DeletedThreadIncarnation:
        return DeletedThreadIncarnation(name)

    def __post_init__(self) -> None:
        if not FieldCodec.decode(str, self.name):
            raise ValueError("Thread incarnation requires a recorded name")

    @abstractmethod
    def require_recorded(self) -> RecordedThreadIncarnation:
        """Only the recorded member can expose a lookup capability."""

    @abstractmethod
    def renamed(self, name: str) -> ThreadIncarnation:
        """Retain this member's birth state under an original alias."""

    def resolved(self, snapshot: RegistryProvenance) -> ThreadIncarnation:
        """Follow retained rename aliases only for this exact historical owner."""
        if not self.current(snapshot):
            return self
        return snapshot.threads[snapshot.canonical_name(self.name)].incarnation

    def current(self, snapshot: RegistryProvenance) -> bool:
        thread = snapshot.threads.get(snapshot.canonical_name(self.name))
        return thread is not None and thread.incarnation == self

    def require_current(self, snapshot: RegistryProvenance) -> None:
        if not self.current(snapshot):
            raise RetiredThreadError(f"Thread {self.name!r} was deleted or replaced.")

    def recorded_or(
        self, make: Callable[[RecordedThreadIncarnation], T], otherwise: Callable[[], T]
    ) -> T:
        return otherwise()

    @property
    def acting_identity(self) -> ThreadIncarnation:
        return self

    def acting_for(self, authority: ThreadIncarnation) -> ThreadIncarnation:
        """This recorded assigner acting again under its order's teammate.

        A birthless member (Core's watcher) carries its own authority."""
        return self

    def acts_for(self, creator: ThreadIncarnation) -> bool:
        """Shared work maintenance; this does not authorize taking its holder's work."""
        return creator == self.acting_identity

    @property
    def represented_owners(self) -> tuple[ThreadIncarnation, ...]:
        """The exact owners this actor speaks for, independently of shared maintenance."""
        return (self,)

    def represents(self, owner: ThreadIncarnation) -> bool:
        """Only its own incarnation, unless a real in-turn caller binds a parent."""
        return owner in self.represented_owners

    def answerable(self, owners: Sequence[ThreadIncarnation]) -> tuple[ThreadLookup, ...]:
        """Whose receipts this actor may answer: a birthless member received nothing."""
        return ()

    def selects_lookup(self, lookup: ThreadLookup) -> bool:
        return False

    def matches_recorded_name(self, name: str, snapshot: RegistryProvenance) -> bool:
        """Relate a partial stored name to this original current incarnation.

        The registry owns aliases and birth. A stored name does not supply or
        manufacture either fact, including after a name is reused.
        """
        thread = snapshot.threads.get(snapshot.canonical_name(name))
        return thread is not None and self.resolved(snapshot) == thread.incarnation

    def recorded_names(self, snapshot: RegistryProvenance) -> tuple[ThreadIncarnation, ...]:
        """Original names retained for this exact current incarnation."""
        canonical = self.resolved(snapshot)
        return (
            canonical,
            *(
                canonical.renamed(alias)
                for alias, name in snapshot.aliases.items()
                if name == canonical.name
            ),
        )


@dataclass(frozen=True, eq=False)
class RecordedThreadIncarnation(ThreadIncarnation, ParticipantIdentity):
    """The recorded creation owns identity; names remain registry-resolved routes.

    Equality and hashing use the same birth as ``lookup``. Registry operations
    still require ``current`` / ``resolved`` to prove the original alias lineage.
    """

    name: Annotated[str, DisclosureIdentity()] = field(compare=False)
    created_at: float

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, ThreadIncarnation):
            return NotImplemented
        return self.wire_birth == other.wire_birth

    def __hash__(self) -> int:
        return hash(self.wire_birth)

    @property
    def wire_birth(self) -> float:
        return self.created_at

    @classmethod
    def from_wire(cls, data: dict) -> RecordedThreadIncarnation:
        return ThreadIncarnation.from_wire(data).require_recorded()

    def require_recorded(self) -> RecordedThreadIncarnation:
        return self

    def recorded_or(
        self, make: Callable[[RecordedThreadIncarnation], T], otherwise: Callable[[], T]
    ) -> T:
        return make(self)

    def selects_lookup(self, lookup: ThreadLookup) -> bool:
        return self.lookup == lookup

    def answerable(self, owners: Sequence[ThreadIncarnation]) -> tuple[ThreadLookup, ...]:
        """Its own receipts, and those of every owner it acts for."""
        return (self.lookup, *(owner.require_recorded().lookup
                               for owner in owners if self.acts_for(owner)))

    def acting_for(self, authority: ThreadIncarnation) -> ForkIdentity:
        return ForkIdentity(self.name, self.created_at, authority)

    def as_colleague(self) -> PeerIdentity:
        return PeerIdentity(self.name, self.created_at)

    def renamed(self, name: str) -> RecordedThreadIncarnation:
        return RecordedThreadIncarnation(name, self.created_at)

    def __post_init__(self) -> None:
        super().__post_init__()
        birth = FieldCodec.decode(float, self.created_at)
        if not math.isfinite(birth) or birth <= 0:
            raise ValueError("Thread incarnation requires a positive recorded birth")

    @cached_property
    def lookup(self) -> ThreadLookup:
        """The creation lookup, computed once for this recorded incarnation."""
        identity = f"agent-comms:thread-creation:v1\0{float(self.created_at)!r}".encode()
        return ThreadLookup(hashlib.sha256(identity).hexdigest()[:32])


@dataclass(frozen=True, eq=False)
class ForkIdentity(RecordedThreadIncarnation):
    """A registered actor's parent authority, resolved before any Todo transaction.

    The ordinary incarnation wire form records the actor, not a reusable authority.
    """

    authority: ThreadIncarnation

    @property
    def acting_identity(self) -> ThreadIncarnation:
        return self.authority.acting_identity

    def acts_for(self, creator: ThreadIncarnation) -> bool:
        """A fork acts with its parent's authority, a teammate peer's included."""
        return self.authority.acts_for(creator)

    @property
    def represented_owners(self) -> tuple[ThreadIncarnation, ...]:
        return (self, *self.authority.represented_owners)


@dataclass(eq=False, frozen=True)
class ActsForAnyCreator:
    """Maintains any creator's shared work under its own identity."""

    def acts_for(self, creator: ThreadIncarnation) -> bool:
        return True


@dataclass(frozen=True, eq=False)
class PeerIdentity(ActsForAnyCreator, RecordedThreadIncarnation):
    """An independent collaborator can maintain shared orders under its own identity.

    Channel tags confer no privilege, and a retired creator does not orphan shared work.
    Storage selection remains explicit; the recorded incarnation names who acted.
    """


class BirthlessIncarnation(
    ThreadIncarnation, UniqueExternalSelector, DeclaredFamily, affix="Incarnation"
):
    """A member whose wire birth is a declared mark, not recorded evidence; never a lookup.

    Each member declares its mark in ``WIRE_BIRTH``; the record decodes a mark to its member."""

    WIRE_BIRTH: ClassVar[float]

    @classmethod
    def selection_key(cls) -> float:
        return cls.WIRE_BIRTH

    @property
    def wire_birth(self) -> float:
        return self.WIRE_BIRTH

    def require_recorded(self) -> RecordedThreadIncarnation:
        raise ValueError("Thread incarnation requires a positive recorded birth")

    def renamed(self, name: str) -> Self:
        return type(self)(name)

    @classmethod
    def recorded_as(cls, name: str) -> BirthlessIncarnation:
        """The member a stored name and this member's wire birth decode to."""
        return cls(name)


@dataclass(frozen=True)
class DeletedThreadIncarnation(BirthlessIncarnation):
    """A deleted participant retains only its name, never a lookup capability."""

    WIRE_BIRTH: ClassVar[float] = -1.0

    def current(self, snapshot: RegistryProvenance) -> bool:
        return snapshot.canonical_name(self.name) not in snapshot.threads

    def resolved(self, snapshot: RegistryProvenance) -> DeletedThreadIncarnation:
        return self


@dataclass(frozen=True)
class UnrecordedThreadIncarnation(BirthlessIncarnation):
    """Historical zero-birth evidence cannot select a live recipient."""

    WIRE_BIRTH: ClassVar[float] = 0.0


@dataclass(frozen=True)
class CoreWatcherIncarnation(ActsForAnyCreator, BirthlessIncarnation):
    """Core records objective check failures and reissues unheld work under its own identity.

    It is not a thread and cannot represent a holder or answer its inputs.
    """

    WIRE_BIRTH: ClassVar[float] = -2.0

    def hands_out_released_work(self) -> bool:
        return True

    @classmethod
    def watcher(cls) -> CoreWatcherIncarnation:
        """Named by its class: ``CoreWatcherIncarnation`` is ``core_watcher``."""
        return cls(declared_words(cls.__name__.removesuffix("Incarnation")))

    @classmethod
    def recorded_as(cls, name: str) -> CoreWatcherIncarnation:
        """The class owns the watcher's name; a stored spelling is never its identity."""
        return cls.watcher()


@dataclass(frozen=True, slots=True)
class ThreadIncarnationRecord:
    """The single exact external name/birth record; members own its meaning."""

    name: str
    created_at: float

    def incarnation(self) -> ThreadIncarnation:
        try:
            member = BirthlessIncarnation.member_selected(self.created_at)
        except UnknownFamilyMember:
            return RecordedThreadIncarnation(self.name, self.created_at)
        return member.recorded_as(self.name)

    @classmethod
    def decode(cls, name: str, birth: float) -> ThreadIncarnation:
        return FieldCodec.decode(cls, {"name": name, "created_at": birth}).incarnation()


@dataclass(frozen=True, slots=True)
class OwnerIdentity:
    """An allocation from RegistryDocument.owners, used with process proof."""

    incarnation: ThreadIncarnation
    generation: int

    def owns(self, thread: Thread, generation: int, process: ProcessIdentity) -> bool:
        return (
            self.incarnation == thread.incarnation
            and self.generation == generation
            and thread.same_local_process(process)
        )

    def require_current(self, thread: Thread, generation: int, process: ProcessIdentity) -> None:
        if self.incarnation != thread.incarnation:
            raise RelationViolationError("Thread incarnation changed during owner attachment")
        if self.generation != generation:
            raise RelationViolationError("Owner lease changed during attachment")
        thread.require_local_process(process)


@dataclass(frozen=True, slots=True)
class ClaimedIdentity:
    """A registry-allocated input generation, never an owner lease."""

    incarnation: ThreadIncarnation
    claimed_generation: int

    def includes(self, previous: ClaimedIdentity) -> bool:
        """Compare order only within this registry's input-generation counter."""
        return (
            self.incarnation == previous.incarnation
            and self.claimed_generation >= previous.claimed_generation
        )


@dataclass(frozen=True)
class ClaimScoped:
    """A record scoped to one registry-allocated input identity."""

    claimed_identity: ClaimedIdentity


@dataclass(frozen=True, slots=True)
class ThreadAuthority:
    """One registry participant's owner lease and allocated input claim."""

    owner: OwnerIdentity
    claim: ClaimedIdentity


@dataclass(frozen=True, slots=True)
class TurnIdentity:
    incarnation: ThreadIncarnation
    generation: int

    def resolved(self, snapshot: RegistryProvenance) -> TurnIdentity:
        """Resolve the original incarnation; retain this turn allocation."""
        return replace(self, incarnation=self.incarnation.resolved(snapshot))


class ObservedTurn(ABC):
    """What a thread can witness about its current or last-completed turn."""

    @abstractmethod
    def can_attest(self, claim_scope: int) -> bool: ...


@dataclass(frozen=True, slots=True)
class TurnFence(ObservedTurn):
    """One exact turn identity and its recorded input generation."""

    identity: TurnIdentity
    turn_id: TurnId
    claimed_generation: int

    def renamed(self, name: str) -> Self:
        """Registry alias resolution changes the name, never incarnation or epochs."""
        return replace(
            self,
            identity=replace(
                self.identity, incarnation=replace(self.identity.incarnation, name=name)
            ),
        )

    def can_attest(self, claim_scope: int) -> bool:
        return (
            self.identity.generation > 0
            and self.claimed_generation > 0
            and self.claimed_generation == claim_scope
        )

    def __eq__(self, other: object) -> bool:
        """Lease and finished observations share the same turn identity."""
        if not isinstance(other, TurnFence):
            return NotImplemented
        return (
            self.identity == other.identity
            and self.turn_id == other.turn_id
            and self.claimed_generation == other.claimed_generation
        )


@dataclass(frozen=True, slots=True)
class NoObservedTurn(ObservedTurn):
    """No turn has run on this thread; it attests nothing and matches no fence."""

    def can_attest(self, claim_scope: int) -> bool:
        return False


@dataclass(slots=True)
class GenerationCounter(ProjectionSource):
    """One monotonic allocation domain, including deleted-name tombstones."""

    counter: int = 0
    generations: MutableMapping[str, int] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.counter < 0 or any(
            not 0 < value <= self.counter for value in self.generations.values()
        ):
            raise ValueError("invalid registry generation counter")

    @staticmethod
    def require_positive(value: int) -> int:
        value = FieldCodec.decode(int, value)
        if value < 1:
            raise ValueError("live owner requires a positive generation")
        return value

    def advance(self, name: str) -> int:
        self.counter += 1
        self.generations[name] = self.counter
        return self.counter

    def rename(self, old: str, new: str) -> None:
        self.generations[new] = self.generations.pop(old)


class ThreadRole(
    DeclaredFamily,
    ProjectionSource,
    SenderClockSource,
    affix='ThreadRole',
):
    """Whether a thread executes turns is the member's type; its wire name is its spelling."""

    @ClassFact
    def writes(cls) -> tuple[type[ProducedRow], ...]:
        from agent_comms.messaging.bus_activity_index import BusActivityIndex
        from agent_comms.messaging.bus_display_index import BusDisplayIndex
        return (BusActivityIndex, BusDisplayIndex)


    origin_label: ClassVar[str]

    @classmethod
    def choose(cls, current: type[ThreadRole], previous: type[ThreadRole]) -> type[ThreadRole]:
        """The declared role owns operational re-registration, like other field policies."""
        return current.registered_over(previous)

    @classmethod
    def registered_over(cls, previous: type[ThreadRole]) -> type[ThreadRole]:
        """Ordinary metadata cannot change the original author's role."""
        return previous

    @classmethod
    def independent_threads(cls, thread: Thread) -> tuple[Thread, ...]:
        """Derive work actors from this role's executors and their declared independence."""
        return tuple(peer for executor in cls.executor(thread)
                     for peer in executor.independent_threads())

    @classmethod
    def allows_automatic_reply(cls) -> bool:
        return False

    @classmethod
    def hears_each_reply(cls) -> bool:
        """Whether this sender is sent everything a session says in the turn their message
        is in, as it is said. An agent is sent the turn's last words only: each message wakes
        it, and what a session says between its calls is not an answer to act on."""
        return False

    @classmethod
    def require_automated_publication(cls, refusal: Exception) -> None:
        raise refusal

    @classmethod
    def require_service_publication(cls, refusal: Exception) -> None:
        raise refusal

    @classmethod
    def acp_thread[T](cls, thread: T) -> tuple[T, ...]:
        """Only the declared ACP role contributes to project session discovery."""
        return ()

    @classmethod
    @abstractmethod
    def initial_delivery(cls, message: Message, target: str) -> tuple[Message, list[str]]: ...

    @classmethod
    @abstractmethod
    def require_executable(cls, refusal: Exception) -> None: ...

    @classmethod
    @abstractmethod
    def require_user(cls, refusal: Exception) -> None: ...

    @classmethod
    @abstractmethod
    def executor[T](cls, item: T) -> tuple[T, ...]:
        """The item when its thread executes turns, else nothing."""

    @classmethod
    @abstractmethod
    def human[T](cls, item: T) -> tuple[T, ...]:
        """The item when its thread is a human reader, else nothing."""

    @classmethod
    @abstractmethod
    def unread_since(cls, since: float | None, recorded_delivery: bool) -> float | None:
        """A routed display's unread boundary, never permission to start an input."""

    @classmethod
    @abstractmethod
    def displayed_recipient_effect(
        cls,
        reads: ReadLedger,
        message: Message,
        thread: Thread,
        snapshot: RegistryProvenance,
        document: ReadDocument | None,
    ) -> tuple[ThreadIncarnation, ...]:
        """Only a human recipient's display records a read."""

    @classmethod
    @abstractmethod
    def channel_policy(cls) -> ResponsePolicy: ...

    @classmethod
    @abstractmethod
    def reply_target(cls, message: Message) -> str | None:
        """An external sender may receive an automatic live reply."""

    @classmethod
    @abstractmethod
    def user_task_facts(cls, message: Message) -> Iterable[object]: ...

    @classmethod
    def format_reply_route(cls, owner) -> str:
        """Format the reply route line only when this sender role hears each reply."""
        return ''


class NonExecutingThreadRole:
    """Authorship without an owner turn: human readers and service publishers."""

    @classmethod
    def require_executable(cls, refusal: Exception) -> None:
        raise refusal

    @classmethod
    def executor[T](cls, item: T) -> tuple[T, ...]:
        return ()


class AutomatedThreadRole(ThreadRole):
    """Shared informational authorship, independent of owning an executable turn."""

    @classmethod
    def require_automated_publication(cls, refusal: Exception) -> None:
        pass

    @classmethod
    def initial_delivery(cls, message: Message, target: str) -> tuple[Message, list[str]]:
        return message, [target]

    @classmethod
    def require_user(cls, refusal: Exception) -> None:
        raise refusal

    @classmethod
    def human[T](cls, item: T) -> tuple[T, ...]:
        return ()

    @classmethod
    def unread_since(cls, since: float | None, recorded_delivery: bool) -> float | None:
        return since if recorded_delivery else None

    @classmethod
    def displayed_recipient_effect(
        cls,
        reads: ReadLedger,
        message: Message,
        thread: Thread,
        snapshot: RegistryProvenance,
        document: ReadDocument | None,
    ) -> tuple[ThreadIncarnation, ...]:
        return ()

    @classmethod
    def channel_policy(cls) -> ResponsePolicy:
        return InformationalPolicy.instance()

    @classmethod
    def reply_target(cls, message: Message) -> str | None:
        return None

    @classmethod
    def last_user_input(cls, previous: float, timestamp: float) -> float:
        return previous

    @classmethod
    def user_task_facts(cls, message: Message) -> Iterable[object]:
        return ()


class AgentThreadRole(AutomatedThreadRole):
    origin_label = "external agent"

    @classmethod
    def require_executable(cls, refusal: Exception) -> None:
        """An agent executes owner turns."""

    @classmethod
    def executor[T](cls, item: T) -> tuple[T, ...]:
        return (item,)


class ServiceThreadRole(NonExecutingThreadRole, AutomatedThreadRole):
    """A platform publisher is not another colleague or a human reader."""

    origin_label = "service"

    @classmethod
    def registered_over(cls, previous: type[ThreadRole]) -> type[ThreadRole]:
        """A declared publisher replaces its former automated role, never a human identity."""
        previous.require_automated_publication(RelationViolationError(
            "A service publisher cannot replace a human participant."))
        return cls

    @classmethod
    def require_service_publication(cls, refusal: Exception) -> None:
        pass


class AcpThreadRole(AgentThreadRole):
    """An agent created by the ACP session lifecycle, independent of channel tags."""

    @classmethod
    def acp_thread[T](cls, thread: T) -> tuple[T, ...]:
        return (thread,)


class UserThreadRole(NonExecutingThreadRole, ThreadRole):
    origin_label = "human"

    @classmethod
    def allows_automatic_reply(cls) -> bool:
        return True

    @classmethod
    def hears_each_reply(cls) -> bool:
        """A person steering a session that is hours into one turn cannot tell whether it
        read them if its words reach them only when the turn ends (2026-11-21: an hour of
        answers stayed in the session while their sender wrote "you're dodging me")."""
        return True

    @classmethod
    def initial_delivery(cls, message: Message, target: str) -> tuple[Message, list[str]]:
        return replace(message, role=message.role.as_notice()), []

    @classmethod
    def require_user(cls, refusal: Exception) -> None:
        """A user is the original human sender."""

    @classmethod
    def human[T](cls, item: T) -> tuple[T, ...]:
        return (item,)

    @classmethod
    def unread_since(cls, since: float | None, recorded_delivery: bool) -> float | None:
        return since

    @classmethod
    def displayed_recipient_effect(
        cls,
        reads: ReadLedger,
        message: Message,
        thread: Thread,
        snapshot: RegistryProvenance,
        document: ReadDocument | None,
    ) -> tuple[ThreadIncarnation, ...]:
        return reads.displayed_incarnation(message, thread.incarnation, snapshot, document=document)

    @classmethod
    def channel_policy(cls) -> ResponsePolicy:
        return CollectivePolicy.instance()

    @classmethod
    def reply_target(cls, message: Message) -> str | None:
        return message.exact_reply_target

    @classmethod
    def last_user_input(cls, previous: float, timestamp: float) -> float:
        return max(previous, timestamp)

    @classmethod
    def user_task_facts(cls, message: Message) -> Iterable[object]:
        return message.task.user_task_facts(message)

    @classmethod
    def format_reply_route(cls, owner) -> str:
        return '\n' + owner.reply_route.format(target=owner.message.exact_reply_target)
