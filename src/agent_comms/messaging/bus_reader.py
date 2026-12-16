"""Read-only bus snapshots, unread counts, inbox pages, and display read marks."""

from __future__ import annotations

import threading
from abc import ABC, abstractmethod
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from functools import partial
from pathlib import Path

from agent_comms.coordination.session import CaptureBus
from agent_comms.execution.build_observation import FileIdentity
from agent_comms.messaging.activity_clocks import ActivityClocks
from agent_comms.messaging.bus import Bus, BusSnapshot
from agent_comms.messaging.bus_route_counts import HeldUnseenCounts
from agent_comms.messaging.channel_targets import NamedTarget
from agent_comms.messaging.channels import AnyChannel, Channel
from agent_comms.messaging.message_page import (
    DisplayedMessagePage,
    InboxPage,
    MessagePageRequest,
    PageBounds,
)
from agent_comms.messaging.message_reference import FirstUnreadStart, InboxStart, NewestUnreadStart
from agent_comms.messaging.messages import Message
from agent_comms.messaging.read_basis import (
    AnonymousViewer,
    Conversation,
    DisplayBasis,
    DisplayedConversation,
    DisplayViewer,
    ListedDeliveries,
    NamedViewer,
    ReadCursor,
)
from agent_comms.messaging.read_ledger import ReadDocument, ReadLedger
from agent_comms.messaging.read_selection import (
    NO_SELECTION_CUT,
    CapturedSelection,
    ReadCutBasis,
    SelectionCut,
)
from agent_comms.messaging.recorded_bus import RecordedBus
from agent_comms.messaging.routing import DeliveryScope
from agent_comms.registry.catalog_store import ChannelCatalog
from agent_comms.registry.registration import Registration
from agent_comms.registry.registry_document import RegistrySnapshot
from agent_comms.registry.registry_store import RegistryCut
from agent_comms.messaging.display_sources import ActivitySource
from agent_comms.registry.catalog_document import CatalogAccess
from agent_comms.messaging.channel_targets import ChannelTarget


class PendingProjection(ABC):
    """Held unseen counts and the cut they were computed against."""

    @abstractmethod
    def counts_for(self, actor: str) -> Mapping[str, int]: ...

    def serves(self, basis: CapturedSelection, actor_set: frozenset[str], source: BusSnapshot) -> bool:
        return False

    def base_for(self, source: BusSnapshot) -> HeldUnseenCounts:
        return HeldUnseenCounts()


class NoPendingProjection(PendingProjection):
    def counts_for(self, actor: str) -> Mapping[str, int]:
        return {}


@dataclass(frozen=True, slots=True)
class CachedPendingProjection(ReadCutBasis, PendingProjection):
    held: HeldUnseenCounts
    actors: frozenset[str]
    source_identity: FileIdentity

    def counts_for(self, actor: str) -> Mapping[str, int]:
        return self.held.counts[actor]

    def same_bus(self, source: BusSnapshot) -> bool:
        return self.source_identity == source.identity and source.revision() == self.held.through

    def serves(self, basis: CapturedSelection, actor_set: frozenset[str], source: BusSnapshot) -> bool:
        return self.same_bus(source) and self.same_cut(basis) and actor_set <= self.actors

    def base_for(self, source: BusSnapshot) -> HeldUnseenCounts:
        return self.held if self.source_identity == source.identity else HeldUnseenCounts()


_NO_PENDING_PROJECTION = NoPendingProjection()


class ActivityClockCut:
    """Last observed ActivityClocks and the bus cut that produced them."""

    def read(self, source: BusSnapshot) -> tuple[ActivityClockCut, ActivityClocks]:
        through = source.revision()
        clocks = source.activity_clocks()
        return CachedActivityClocks(source.identity, through, clocks), clocks


@dataclass(frozen=True, slots=True)
class CachedActivityClocks(ActivityClockCut):
    source_identity: FileIdentity
    through: int
    clocks: ActivityClocks

    def read(self, source: BusSnapshot) -> tuple[ActivityClockCut, ActivityClocks]:
        through = source.revision()
        if self.source_identity == source.identity and self.through == through:
            return self, self.clocks
        return super().read(source)


_NO_ACTIVITY_CLOCK_CUT = ActivityClockCut()

_pending_counts_lock = threading.Lock()
_pending_counts_cache: dict[tuple[Path, FileIdentity], PendingProjection] = {}


@dataclass(frozen=True)
class UnreadCut:
    """One unread page's rows in one source cut; a count of the rest must read the same cut."""

    source: BusSnapshot
    snapshot: RegistrySnapshot
    require_channel: Callable[[str], Channel]
    delivery: DeliveryScope
    seen: ReadCursor
    cursor: int
    request: MessagePageRequest
    document: ReadDocument

    def counts(self) -> dict[str, int]:
        """Inside the cut: what is pending for this thread, per conversation."""
        actor = self.delivery.actor
        counts: dict[str, int] = self.source.unseen_counts(
            self.snapshot, {actor: self.delivery}, {actor: self.seen}, after=self.cursor,
        )[actor]
        return counts


class BusReader(CaptureBus, ActivitySource):
    """Live read-only bus access independent of publication, history archive, and coordination."""

    bus: Bus
    reads: ReadLedger
    _channels: ChannelCatalog
    def __init__(self, root: Path, registry: Registration):
        self.bus = Bus(Bus.path_in(root))
        self.reads = ReadLedger.at(root)
        self._registry = registry
        self._channels = ChannelCatalog.at(root)
        self._pending: PendingProjection = _NO_PENDING_PROJECTION
        self._activity_cut: ActivityClockCut = _NO_ACTIVITY_CLOCK_CUT
        self._selection: SelectionCut = NO_SELECTION_CUT

    def capture_registry_cut(self) -> RegistryCut:
        return self._registry.store.snapshot_with_authority()

    def capture_entries_cut(self, owners: frozenset[str]) -> RegistryCut:
        return self._registry.store.entries_cut(owners)

    def capture_current_snapshot(self) -> AbstractContextManager[RegistryCut]:
        return self._registry.store.current_snapshot()

    @contextmanager
    def snapshot(self, viewer: DisplayViewer = AnonymousViewer()) -> Iterator[tuple[CapturedSelection, BusSnapshot]]:
        with self.bus.reading() as source:
            self._activity_cut, activity = self._activity_cut.read(source)
            basis = CapturedSelection.load(
                self._registry, self._channels, self.reads, viewer, activity,
                previous=self._selection,
            )
            self._selection = basis
            yield basis, source

    def inbox(
        self, name: str, target: NamedTarget = AnyChannel.target(), *,
        after: InboxStart = NewestUnreadStart(), bounds: PageBounds = PageBounds(),
    ) -> InboxPage:
        """A glance at a thread's unread messages: newest first, with the unread beyond them."""
        return self.inbox_at(name, self._registry.snapshot(), target, after=after, bounds=bounds)

    def inbox_at(
        self, name: str, snapshot: RegistrySnapshot, target: NamedTarget = AnyChannel.target(), *,
        after: InboxStart = FirstUnreadStart(), bounds: PageBounds = PageBounds(),
    ) -> InboxPage:
        with self._unread_cut(name, snapshot, target, after, bounds) as cut:
            counts = cut.counts()
        result = self._displayed(cut)
        total = target.pending_count(counts, snapshot, cut.require_channel)
        return InboxPage(result.page, result.displayed, total - len(result.page.messages))

    def untaken_at(
        self, name: str, snapshot: RegistrySnapshot, target: NamedTarget = AnyChannel.target(), *,
        after: InboxStart = FirstUnreadStart(), bounds: PageBounds = PageBounds(),
    ) -> DisplayedMessagePage:
        """The page alone. A watch wakes on every bus commit and never reads the remainder:
        counting it was a second full route query per empty wake per open socket."""
        with self._unread_cut(name, snapshot, target, after, bounds) as cut:
            pass
        return self._displayed(cut)

    def _displayed(self, cut: UnreadCut) -> DisplayedMessagePage:
        page: DisplayedMessagePage = cut.request.displayed(
            self.reads, cut.document, cut.delivery.actor, cut.snapshot, cut.snapshot, self.bus,
        )
        return page

    @contextmanager
    def _unread_cut(
        self, name: str, snapshot: RegistrySnapshot, target: NamedTarget, after: InboxStart,
        bounds: PageBounds,
    ) -> Iterator[UnreadCut]:
        catalog = self._channels.read_shared()
        require_channel = partial(self.channel_in, catalog)
        delivery = DeliveryScope.capture(name, snapshot, catalog)
        selection = delivery.selection(target, snapshot, require_channel)
        document, seen = after.read_basis(self.reads, delivery.actor, snapshot)
        self.bus.messages_for_references(after.references())
        cursor = after.cursor()
        traversal = after.traversal()
        with self.bus.reading() as source:
            with source.observing() as db:
                seen = seen.attached(db, self.bus.path.parent, self._registry.store.privacy())
            unread = source.unseen_deliveries(
                snapshot, delivery, seen, after=cursor, scope=selection, limit=bounds.limit + 1,
                traversal=traversal,
            )
            yield UnreadCut(
                source, snapshot, require_channel, delivery, seen, cursor,
                MessagePageRequest.listed(
                    ListedDeliveries(selection, frozenset(row.seq for row in unread),
                                     frozenset(row.target for row in unread)),
                    PageBounds(traversal, bounds.limit),
                ), document,
            )

    def pending_count(self, name: str, target: NamedTarget = AnyChannel.target()) -> int:
        with self.snapshot() as (basis, source):
            counts = self._pending_projection(source, basis, [name])[name]
            return target.pending_count(counts, basis.registry,
                lambda name: basis.catalog.require_channel(name, basis.activity))

    def pending_counts_all(self, names: Sequence[str]) -> Mapping[str, int]:
        if not names:
            return {}
        with self.snapshot() as (basis, source):
            return {name: sum(counts.values())
                    for name, counts in self._pending_projection(source, basis, names).items()}

    def _pending_projection(self, source: BusSnapshot, basis: CapturedSelection, names: Sequence[str]):
        actors = {name: basis.registry.canonical_name(name) for name in names}
        actor_set = frozenset(actors.values())
        cache_key = (self.bus.path, source.identity)
        with _pending_counts_lock:
            cached = _pending_counts_cache.get(cache_key, _NO_PENDING_PROJECTION)
        if cached.serves(basis, actor_set, source):
            return {name: cached.counts_for(actor) for name, actor in actors.items()}
        deliveries = {actor: DeliveryScope.capture(actor, basis.registry, basis.catalog)
                      for actor in actor_set}
        seen = {actor: basis.document.cursor(actor, basis.registry, source)
                for actor in deliveries}
        updated = source.advanced_unseen_counts(cached.base_for(source), basis.registry, deliveries, seen)
        with _pending_counts_lock:
            _pending_counts_cache[cache_key] = CachedPendingProjection(
                basis.registry, basis.catalog, basis.document, updated, actor_set, source.identity,
            )
        return {name: updated.counts[actor] for name, actor in actors.items()}

    def pending_counts_opened(
        self, source: BusSnapshot, selection: CapturedSelection, *, conversations: Iterable[str] = (),
    ) -> Mapping[str, int]:
        actor = selection.require_viewer()
        actor_set = frozenset((actor,))
        if not self._pending.serves(selection, actor_set, source):
            delivery = DeliveryScope.capture(actor, selection.registry, selection.catalog)
            # Every viewer snapshot asks; between two of them only appended rows can be new.
            updated = source.advanced_unseen_counts(
                self._pending.base_for(source),
                selection.registry, {actor: delivery}, {actor: selection.seen(source)},
            )
            self._pending = CachedPendingProjection(
                selection.registry, selection.catalog, selection.document,
                updated, actor_set, source.identity,
            )
        return {**dict.fromkeys(conversations, 0), **self._pending.counts_for(actor)}

    def mark_read_through(
        self, name: str, sequence: int, *, target: NamedTarget = AnyChannel.target(),
    ) -> None:
        if sequence < 0:
            raise ValueError("Delivery sequence cannot be negative.")
        with self.snapshot(NamedViewer(name)) as (basis, source):
            canonical = basis.require_viewer()
            delivery = DeliveryScope.capture(canonical, basis.registry, basis.catalog)
            scope = delivery.selection(target, basis.registry,
                lambda channel: basis.catalog.require_channel(channel, basis.activity))
            displayed = scope.capture_deliveries(
                self.reads, canonical, basis.registry, source, document=basis.document,
                audience=delivery, through=sequence,
            )
            self.reads.mark_displayed(canonical, displayed)

    def mark_messages_displayed(self, name: str, messages: Sequence[Message]) -> None:
        """Advance the read ledger for exactly these delivered messages without skipping others."""
        deliveries = tuple(message for message in messages if message.seq > 0)
        if not deliveries:
            return
        with self.snapshot(NamedViewer(name)) as (basis, source):
            canonical = basis.require_viewer()
            delivery = DeliveryScope.capture(canonical, basis.registry, basis.catalog)
            grouped: dict[Conversation, list[int]] = {}
            for message in deliveries:
                conversation = delivery.read_key(message.sender, message.target, basis.registry)
                grouped.setdefault(conversation, []).append(message.seq)
            displayed = DisplayBasis(
                canonical,
                basis.registry.require(canonical).incarnation.wire_birth,
                tuple(
                    DisplayedConversation(conversation, tuple(sorted(set(sequences))))
                    for conversation, sequences in grouped.items()
                ),
                RecordedBus(source.identity),
            )
            self.reads.mark_displayed(canonical, displayed)

    def channels(self) -> Sequence[str]:
        return list(self.channel_declarations())

    def require_channel(self, target: str) -> Channel:
        return self.channel_in(self._channels.read_shared(), target)

    def channel_in(self, catalog: CatalogAccess, target: str) -> Channel:
        """A lookup needs its own channel's clocks only. Every inbox read makes several, and the
        whole index is a thousand rows."""
        name = ChannelTarget.normalize_name(target)
        return catalog.require_channel(name, self.bus.channel_clocks(name))

    def channel_declarations(self):
        with self.opened_activity() as activity:
            return self._channels.read_shared().views(activity)

    @contextmanager
    def opened_activity(self) -> Iterator[ActivityClocks]:
        yield self.bus.activity_clocks()
