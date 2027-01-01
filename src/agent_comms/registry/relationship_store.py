from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, fields, replace
from typing import Annotated, ClassVar, Literal

from metaclass_registry.declared_family import DeclaredFamily
from python_introspect.nominal import field_codec

from agent_comms.errors import UnregisteredThreadError
from agent_comms.messaging.channel_targets import CommandTarget
from agent_comms.messaging.display_order import ThreadSort
from agent_comms.messaging.messages import Message
from agent_comms.messaging.routing import DeliveryScope
from agent_comms.nominal.field_codec import GoalId, ThreadLookup
from agent_comms.registry.peer_relation import RelationRecord, RelationRevision
from agent_comms.registry.peer_relevance import (
    CollaboratorRelevance,
    GoalContactRelevance,
    PeerRelevance,
)
from agent_comms.registry.registration import Registration
from agent_comms.registry.registry_document import RegistrySnapshot
from agent_comms.registry.relationship_file import RelationshipFile
from agent_comms.registry.shadow_case import ShadowCase, UnselectedShadowCase
from agent_comms.registry.shared_ledger import SharedLedger
from agent_comms.registry.thread_identity import RecordedThreadIncarnation, ThreadIncarnation
from agent_comms.registry.thread_owned_state import ThreadOwnedState
from agent_comms.registry.thread_views import ThreadView
from agent_comms.registry.threads import Thread
from agent_comms.storage.locked_store import DocumentChange
from agent_comms.storage.maintenance_barrier import (
    DependentCarriedSingleFileStore,
)


@dataclass(frozen=True, slots=True)
class CollaborationLedger(SharedLedger):
    registry: Registration

    def merge(self, updates: Mapping[str, object], author: str) -> None:
        with self.registry.store.current_snapshot() as cut:
            registry = cut.snapshot
            if registry.canonical_name(author) not in registry.threads:
                raise UnregisteredThreadError(f"Author {author!r} is not registered.")
            super().merge(updates, author)


class MutualThreadRelation(ABC):
    """Shared identity behavior for explicit and goal-derived mutual visibility."""

    # Each relation owns the relevance its two threads have toward each other.
    relevance: ClassVar[type[PeerRelevance]]
    source: ClassVar[str]
    # Why the two threads are related, in words an agent can read.
    note: str

    @abstractmethod
    def record(self, peer: ThreadIncarnation) -> RelationRecord:
        """Describe this relation to the thread on the other side of ``peer``."""

    @property
    @abstractmethod
    def owner_incarnation(self) -> ThreadIncarnation: ...

    @property
    @abstractmethod
    def peer_incarnation(self) -> ThreadIncarnation: ...

    @property
    def pair_identity(self) -> frozenset[ThreadIncarnation]:
        return frozenset((self.owner_incarnation, self.peer_incarnation))

    def incident(self, thread: Thread) -> bool:
        return thread.incarnation in self.pair_identity

    def entry_goal_contacts(self) -> tuple[GoalDerivedContact, ...]:
        return ()

    def merged(self, entry: RelationshipEntry, current: RelationshipEntry | None) -> RelationshipEntry:
        """This relation's note, source and goal contacts added to the row already kept for its thread."""
        return replace(
            entry,
            detail=f"{current.detail}\n{self.note}" if current and current.detail else self.note,
            sources=(*current.sources, self.source) if current else (self.source,),
            goal_contacts=(*current.goal_contacts, *self.entry_goal_contacts())
                          if current else self.entry_goal_contacts(),
        )

    def counterpart(self, thread: Thread) -> ThreadIncarnation | None:
        if self.owner_incarnation == thread.incarnation:
            return self.peer_incarnation
        if self.peer_incarnation == thread.incarnation:
            return self.owner_incarnation
        return None


@dataclass(frozen=True, slots=True)
class CollaborationRevision(MutualThreadRelation):
    """One mutual contact, created by either participant and visible to both.

    Creation timestamps identify the registered incarnations. A new thread
    reusing a deleted name does not inherit that thread's work relationships.
    """

    owner: str
    peer: str
    owner_created: float
    peer_created: float
    note: str
    created_at: float
    updated_at: float
    relevance: ClassVar[type[PeerRelevance]] = CollaboratorRelevance
    source: ClassVar[str] = "explicit"

    def earlier_notes(self) -> tuple[RelationRevision, ...]:
        return ()

    def record(self, peer: ThreadIncarnation) -> RelationRecord:
        # The stored owner is the thread that created the collaboration.
        return RelationRecord(
            peer.name, self.relevance, self.owner, self.created_at, self.note,
            self.earlier_notes(),
        )

    @property
    def owner_incarnation(self) -> ThreadIncarnation:
        return RecordedThreadIncarnation(self.owner, self.owner_created)

    @property
    def peer_incarnation(self) -> ThreadIncarnation:
        return RecordedThreadIncarnation(self.peer, self.peer_created)

    def oriented(self, thread: Thread):
        if self.owner_incarnation == thread.incarnation:
            return self
        return replace(
            self,
            owner=self.peer,
            peer=self.owner,
            owner_created=self.peer_created,
            peer_created=self.owner_created,
        )

    def resolved(self, registry: RegistrySnapshot):
        return replace(
            self,
            owner=self.owner_incarnation.resolved(registry).name,
            peer=self.peer_incarnation.resolved(registry).name,
        )


@dataclass(frozen=True, slots=True)
class Collaboration(CollaborationRevision):
    # Earlier revisions are kept as history, never as parallel active edges.
    history: tuple[CollaborationRevision, ...] = ()

    def revision(self) -> CollaborationRevision:
        return CollaborationRevision(
            **{field.name: getattr(self, field.name) for field in fields(CollaborationRevision)}
        )

    def earlier_notes(self) -> tuple[RelationRevision, ...]:
        return tuple(
            RelationRevision(revision.note, revision.updated_at) for revision in self.history
        )

    def updated(self, note: str, now: float) -> Collaboration:
        return replace(self, note=note, updated_at=now, history=(*self.history, self.revision()))


@dataclass(frozen=True, slots=True)
class GoalDerivedContact(MutualThreadRelation):
    """Mutual *visibility* only; a mention never accepts work or dispatches a wake."""

    owner: str
    owner_created_at: float
    peer: str
    peer_created_at: float
    goal_id: GoalId
    text_revision: int
    relevance: ClassVar[type[PeerRelevance]] = GoalContactRelevance
    source: ClassVar[str] = "goal_mention"

    def entry_goal_contacts(self) -> tuple[GoalDerivedContact, ...]:
        return (self,)

    @property
    def note(self) -> str:
        return (
            f"Mentioned by {self.owner}'s goal {self.goal_id} "
            f"text revision {self.text_revision} (awareness only)"
        )

    def record(self, peer: ThreadIncarnation) -> RelationRecord:
        # The goal's owner wrote the mention; a mention records no time.
        return RelationRecord(peer.name, self.relevance, self.owner, None, self.note, ())

    @property
    def owner_incarnation(self) -> ThreadIncarnation:
        return RecordedThreadIncarnation(self.owner, self.owner_created_at)

    @property
    def peer_incarnation(self) -> ThreadIncarnation:
        return RecordedThreadIncarnation(self.peer, self.peer_created_at)


class RelationshipEntryPresenter[T](ABC):
    """What a frontend does with each kind of relationship row."""

    @abstractmethod
    def person(self, entry: PersonEntry, person: ThreadView) -> T: ...

    @abstractmethod
    def named(self, entry: NamedEntry) -> T: ...

    @abstractmethod
    def unavailable(self, entry: UnavailableEntry) -> T: ...


@dataclass(frozen=True, slots=True)
class RelationshipEntry(DeclaredFamily, affix="Entry"):
    """One row in a thread's relationship groups; the member is what is known about its target."""

    target: str
    sequence: int = 0
    timestamp: float = 0
    detail: str = ""
    sources: tuple[str, ...] = ()
    goal_contacts: tuple[GoalDerivedContact, ...] = ()
    sort_timestamp: float = field(default=0, kw_only=True)
    available: ClassVar[bool] = True

    @property
    def identity(self) -> str:
        """The row key; ordinary thread groups retain their target-name identity."""
        return self.target

    @abstractmethod
    def present[T](self, presenter: RelationshipEntryPresenter[T]) -> T: ...

    def revalidates(self, earlier: RelationshipEntry) -> bool:
        """A fresh navigation row must keep its identity and thread incarnation."""
        return self.available and self.identity == earlier.identity and earlier.kept_by(self)

    def kept_by(self, current: RelationshipEntry) -> bool:
        """Whether ``current`` still shows what this earlier row showed."""
        return True

    def holds(self, incarnation: ThreadIncarnation) -> bool:
        return False

    def names_thread_in(self, names: frozenset[str]) -> bool:
        return False

    def sort_key(self, order: type[ThreadSort], sent: dict[str, float]) -> tuple[float, float, str]:
        return order.key(self.target, 0, 0, 0)


@dataclass(frozen=True, slots=True)
class PersonEntry(RelationshipEntry):
    """A live thread, shown as that thread's own row."""

    person: ThreadView = field(kw_only=True)

    def present[T](self, presenter: RelationshipEntryPresenter[T]) -> T:
        return presenter.person(self, self.person)

    def kept_by(self, current: RelationshipEntry) -> bool:
        return current.holds(self.person.thread.incarnation)

    def holds(self, incarnation: ThreadIncarnation) -> bool:
        return self.person.thread.incarnation == incarnation

    def names_thread_in(self, names: frozenset[str]) -> bool:
        return self.person.thread.name in names

    def sort_key(self, order: type[ThreadSort], sent: dict[str, float]) -> tuple[float, float, str]:
        return order.key(
            self.target,
            self.person.thread.created_at,
            self.person.activity.timestamp,
            sent.get(self.target, 0),
        )


@dataclass(frozen=True, slots=True)
class NamedEntry(RelationshipEntry):
    """A target known only by name: a channel, or a thread this snapshot has no view of."""

    def present[T](self, presenter: RelationshipEntryPresenter[T]) -> T:
        return presenter.named(self)


@dataclass(frozen=True, slots=True)
class UnavailableEntry(RelationshipEntry):
    """A thread the relation names that no longer exists in that incarnation."""

    available = False

    def present[T](self, presenter: RelationshipEntryPresenter[T]) -> T:
        return presenter.unavailable(self)


@dataclass(frozen=True, kw_only=True)
class FrozenEntryIdentity:
    """A send-time participant keeps its creation lookup across renames and reuse."""

    lookup: ThreadLookup

    @property
    def identity(self) -> str:
        return str(self.lookup)


@dataclass(frozen=True, slots=True)
class FrozenPersonEntry(FrozenEntryIdentity, PersonEntry):
    """The frozen participant is still present in the captured registry."""


@dataclass(frozen=True, slots=True)
class FrozenUnavailableEntry(FrozenEntryIdentity, UnavailableEntry):
    """The original participant is no longer in the captured registry."""


@dataclass(frozen=True, slots=True)
class RelationshipGroup(DeclaredFamily, affix="RelationshipGroup"):
    """A declared group owns its identity, presentation and entry source."""

    entries: dict[str, RelationshipEntry]
    family_discriminator: ClassVar[str] = "key"
    title: ClassVar[str]
    empty_text: ClassVar[str]
    order: ClassVar[type[ThreadSort] | None] = None

    @classmethod
    @abstractmethod
    def supply(cls, context: RelationshipContext) -> tuple[RelationshipEntry, ...]: ...

    @classmethod
    def build(cls, context: RelationshipContext) -> RelationshipGroup:
        return cls({entry.identity: entry for entry in cls.supply(context)})

    def selectable(self) -> tuple[SortableRelationshipGroup, ...]:
        return ()


@dataclass(frozen=True, slots=True)
class SortableRelationshipGroup(RelationshipGroup):
    """Only this capability has saved ordering, defaults and ordered entries."""

    order: type[ThreadSort] = field()
    default_order: ClassVar[type[ThreadSort]]

    @classmethod
    def selected_order(cls, context: RelationshipContext) -> type[ThreadSort]:
        return context.orders.get(cls, cls.default_order)

    @classmethod
    def build(cls, context: RelationshipContext) -> SortableRelationshipGroup:
        order = cls.selected_order(context)

        keyed = ((entry.sort_key(order, context.sent), entry) for entry in cls.supply(context))
        ordered = sorted(keyed, key=lambda item: item[0])
        return cls({
            entry.identity: replace(entry, sort_timestamp=-key[0])
            for key, entry in ordered
        }, order)

    def selectable(self) -> tuple[SortableRelationshipGroup, ...]:
        return (self,)

    @classmethod
    def ordered(cls, document: RelationshipDocument, owner: Thread,
                order: type[ThreadSort]) -> RelationshipDocument:
        row = RelationshipOrder(owner.name, owner.incarnation.wire_birth, cls, order)
        return replace(document, orders=tuple(
            saved for saved in document.orders if saved.identity != row.identity
        ) + (row,))


@dataclass(frozen=True, slots=True)
class ShadowRelation:
    """Directed event-driven backseat watch: ``watcher`` shadows ``target``."""

    watcher: str
    target: str
    watcher_created: float
    target_created: float
    created_at: float
    tool_call_threshold: int = 8
    start_bus_seq: int = field(kw_only=True)
    case: ShadowCase = field(default_factory=UnselectedShadowCase)

    def __post_init__(self) -> None:
        if self.tool_call_threshold < 1:
            raise ValueError("Shadow tool_call_threshold must be at least 1")

    @property
    def watcher_incarnation(self) -> ThreadIncarnation:
        return RecordedThreadIncarnation(self.watcher, self.watcher_created)

    @property
    def target_incarnation(self) -> ThreadIncarnation:
        return RecordedThreadIncarnation(self.target, self.target_created)

    @property
    def pair_identity(self) -> tuple[ThreadIncarnation, ThreadIncarnation]:
        return (self.watcher_incarnation, self.target_incarnation)

    def detail(self) -> str:
        return f"Event-driven backseat watch (tools ≥{self.tool_call_threshold})"

    def resolved(self, registry: RegistrySnapshot) -> ShadowRelation:
        return replace(
            self,
            watcher=self.watcher_incarnation.resolved(registry).name,
            target=self.target_incarnation.resolved(registry).name,
        )


@dataclass(frozen=True, slots=True)
class RelationshipContext:
    registry: RegistrySnapshot
    thread: Thread
    people: dict[str, ThreadView]
    messages: tuple[Message, ...]
    delivery: DeliveryScope
    edges: tuple[Collaboration, ...]
    goal_contacts: tuple[GoalDerivedContact, ...]
    orders: dict[type[SortableRelationshipGroup], type[ThreadSort]]
    sent: dict[str, float]
    shadows: tuple[ShadowRelation, ...] = ()

    def entry(self, name: str, *, message: Message | None = None,
              detail: str = "") -> RelationshipEntry:
        name = CommandTarget.named(name).canonical_name(self.registry.canonical_name)
        sequence = message.seq if message else 0
        timestamp = message.timestamp if message else 0
        if name in self.people:
            return PersonEntry(name, sequence, timestamp, detail, person=self.people[name])
        return NamedEntry(name, sequence, timestamp, detail)

    def thread_entry(self, identity: ThreadIncarnation, *, timestamp: float = 0, detail: str = "",
                     sources: tuple[str, ...] = ()) -> RelationshipEntry:
        """A row for one thread incarnation: its view while it exists, else unavailable."""
        person = self.people.get(identity.name)
        if person is not None and person.thread.incarnation == identity:
            return PersonEntry(identity.name, timestamp=timestamp, detail=detail,
                               sources=sources, person=person)
        return UnavailableEntry(identity.name, timestamp=timestamp, detail=detail, sources=sources)


@dataclass(frozen=True, slots=True)
class RelationshipOrder:
    owner: str
    owner_created: float
    group: type[SortableRelationshipGroup]
    order: type[ThreadSort]

    @property
    def incarnation(self) -> ThreadIncarnation:
        return RecordedThreadIncarnation(self.owner, self.owner_created)

    @property
    def identity(self) -> tuple[ThreadIncarnation, type[SortableRelationshipGroup]]:
        return self.incarnation, self.group

    def resolved(self, registry: RegistrySnapshot) -> RelationshipOrder:
        return replace(self, owner=self.incarnation.resolved(registry).name)


@dataclass(frozen=True, slots=True)
class RelationshipDocument:
    collaborations: Annotated[tuple[Collaboration, ...], field_codec.WireRequired()] = (
        ()
    )
    orders: Annotated[tuple[RelationshipOrder, ...], field_codec.WireRequired()] = ()
    version: Annotated[Literal[2], field_codec.WireRequired()] = 2
    shadows: Annotated[tuple[ShadowRelation, ...], field_codec.WireOmitDefault()] = ()

    def __post_init__(self):
        pairs = [edge.pair_identity for edge in self.collaborations]
        if len(pairs) != len(set(pairs)):
            raise ValueError("Duplicate collaboration pairs require explicit migration")
        order_keys = [row.identity for row in self.orders]
        if len(order_keys) != len(set(order_keys)):
            raise ValueError("Duplicate relationship sort preferences")
        shadow_keys = [row.pair_identity for row in self.shadows]
        if len(shadow_keys) != len(set(shadow_keys)):
            raise ValueError("Duplicate shadow watch pairs")

    def resolved(self, registry: RegistrySnapshot) -> RelationshipDocument:
        # Rename aliases are current domain data; deleted/rebound names stay historical.

        return replace(
            self,
            collaborations=tuple(edge.resolved(registry) for edge in self.collaborations),
            orders=tuple(row.resolved(registry) for row in self.orders),
            shadows=tuple(row.resolved(registry) for row in self.shadows),
        )


class RelationshipStore(
    DependentCarriedSingleFileStore[RelationshipDocument],
    ThreadOwnedState,
    RelationshipFile,
):
    """One current durable typed schema; retired formats are rejected."""

    json_indent = 2
    json_suffix = "\n"

    record_type = RelationshipDocument

    def empty(self) -> RelationshipDocument:
        return RelationshipDocument()

    def remove_threads(self, threads: Sequence[Thread]) -> None:
        """A collaboration or order ends with either deleted incarnation."""
        deleted = {thread.incarnation for thread in threads}

        def remove(
            document: RelationshipDocument,
        ) -> DocumentChange[RelationshipDocument, RelationshipDocument]:
            collaborations = tuple(
                edge for edge in document.collaborations
                if not {edge.owner_incarnation, edge.peer_incarnation} & deleted
            )
            orders = tuple(order for order in document.orders if order.incarnation not in deleted)
            shadows = tuple(
                shadow for shadow in document.shadows
                if not {shadow.watcher_incarnation, shadow.target_incarnation} & deleted
            )
            if (collaborations, orders, shadows) == (
                document.collaborations, document.orders, document.shadows
            ):
                return DocumentChange.to(document)
            return DocumentChange.to(
                replace(document, collaborations=collaborations, orders=orders, shadows=shadows)
            )

        self.update(remove)
