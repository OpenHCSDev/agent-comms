from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field, replace

from agent_comms.execution.build_observation import FileIdentity
from agent_comms.messaging.activity_clocks import ActivityClocks
from agent_comms.messaging.bus import BusSnapshot
from agent_comms.messaging.channels import Channels
from agent_comms.messaging.read_basis import (
    ChannelDisplayScope,
    DisplayViewer,
    ReadCursor,
)
from agent_comms.messaging.read_ledger import ReadDocument, ReadLedger
from agent_comms.registry.catalog_document import CatalogDocument
from agent_comms.registry.catalog_store import ChannelCatalog
from agent_comms.registry.registration import Registration
from agent_comms.registry.registry_document import RegistrySnapshot
import json
from agent_comms.messaging.read_basis import UnreadQuery
from agent_comms.messaging.unread_query_source import UnreadQuerySource
from agent_comms.registry.registry_provenance import RegistryProvenance

@dataclass(frozen=True, slots=True)
class DisplayUnreadSelection(UnreadQuerySource):
    """The complete captured inputs that determine an unread count."""

    seen: ReadCursor
    scopes: tuple[ChannelDisplayScope, ...]
    viewer_names: tuple[str, ...]
    registry: RegistryProvenance

    def queries(self) -> tuple[UnreadQuery, ...]:
        """Each scope's count resolved against this registry and cursor."""
        names = json.dumps(self.viewer_names)
        cursor_index = self.seen.index("viewer", self.registry)
        return tuple(
            UnreadQuery(
                scope.channel,
                scope.cursor_rows(cursor_index),
                self.seen.lower_bound(scope, self.registry),
                *scope.condition,
                names,
                scope,
                scope.unread_scan,
            )
            for scope in self.scopes
        )



@dataclass(frozen=True, slots=True)
class ReadCutBasis:
    """One consistent registry, catalog, and read-ledger snapshot."""

    registry: RegistrySnapshot
    catalog: CatalogDocument
    document: ReadDocument

    def same_cut(self, other: ReadCutBasis) -> bool:
        return (
            self.registry is other.registry
            and self.catalog is other.catalog
            and self.document is other.document
        )


class SelectionCut(ABC):
    """Last captured selection held by a reader for cut reuse."""

    @abstractmethod
    def reuse(
        self, snapshot: RegistrySnapshot, catalog: CatalogDocument,
        reads: ReadLedger, document: ReadDocument, viewer: DisplayViewer,
        activity: ActivityClocks,
    ) -> CapturedSelection: ...


class NoSelectionCut(SelectionCut):
    def reuse(
        self, snapshot: RegistrySnapshot, catalog: CatalogDocument,
        reads: ReadLedger, document: ReadDocument, viewer: DisplayViewer,
        activity: ActivityClocks,
    ) -> CapturedSelection:
        return CapturedSelection.capture(snapshot, catalog, reads, document, viewer, activity)


NO_SELECTION_CUT = NoSelectionCut()


@dataclass(frozen=True, slots=True)
class CapturedSelection(ReadCutBasis, SelectionCut):
    """One captured registry/catalog/read basis for local human presentation."""

    activity: ActivityClocks
    viewer: DisplayViewer
    reads: ReadLedger
    _seen_by_source: dict[FileIdentity, ReadCursor] = field(
        default_factory=dict, compare=False, repr=False, hash=False,
    )
    _channels_cache: list[Channels] = field(
        default_factory=list, compare=False, repr=False, hash=False,
    )
    _scopes_cache: list[tuple[ChannelDisplayScope, ...]] = field(
        default_factory=list, compare=False, repr=False, hash=False,
    )

    def seen(self, source: BusSnapshot) -> ReadCursor:
        identity = source.identity
        if identity not in self._seen_by_source:
            self._seen_by_source[identity] = self.viewer.cursor(
                self.reads, self.registry, self.document, source,
            )
        return self._seen_by_source[identity]

    def unread_selection(self, source: BusSnapshot) -> DisplayUnreadSelection:
        return DisplayUnreadSelection(
            self.seen(source), self.scopes, tuple(sorted(self.viewer_names)), self.registry,
        )

    @classmethod
    def capture(
        cls, snapshot: RegistrySnapshot, catalog: CatalogDocument,
        reads: ReadLedger, document: ReadDocument, viewer: DisplayViewer,
        activity: ActivityClocks,
    ) -> CapturedSelection:
        resolved = viewer.resolve(snapshot)
        return cls(snapshot, catalog, document, activity, resolved, reads)

    def _same_stores(self, snapshot: RegistrySnapshot, catalog: CatalogDocument,
                     reads: ReadLedger) -> bool:
        return self.registry is snapshot and self.catalog is catalog and self.reads is reads

    def _same_basis(
        self, snapshot: RegistrySnapshot, catalog: CatalogDocument,
        reads: ReadLedger, document: ReadDocument, resolved_viewer: DisplayViewer,
    ) -> bool:
        return (
            self._same_stores(snapshot, catalog, reads)
            and self.document is document
            and self.viewer == resolved_viewer
        )

    def reuse(
        self, snapshot: RegistrySnapshot, catalog: CatalogDocument,
        reads: ReadLedger, document: ReadDocument, viewer: DisplayViewer,
        activity: ActivityClocks,
    ) -> CapturedSelection:
        resolved_viewer = viewer.resolve(snapshot)
        same_basis = self._same_basis(snapshot, catalog, reads, document, resolved_viewer)
        if same_basis and self.activity is activity:
            return self
        if same_basis and self.activity.channels.keys() == activity.channels.keys():
            return replace(self, activity=activity)
        return CapturedSelection(snapshot, catalog, document, activity, resolved_viewer, reads)

    @classmethod
    def load(
        cls, registry: Registration, catalog: ChannelCatalog,
        reads: ReadLedger, viewer: DisplayViewer, activity: ActivityClocks,
        *, previous: SelectionCut = NO_SELECTION_CUT,
    ) -> CapturedSelection:
        """Use one consistent source cut without borrowing locks for decoding."""
        snapshot, channels, read_document = registry.store.snapshot_with_pair(catalog, reads)
        return previous.reuse(snapshot, channels, reads, read_document, viewer, activity)

    @property
    def channels(self) -> Channels:
        """Every channel, each thread's own included: it has a row and unread like any
        channel, though no list shows it at the top."""
        if not self._channels_cache:
            declared = self.catalog.views(self.activity)
            self._channels_cache.append(Channels({**declared, **{
                channel.name: replace(channel, archived=self.registry.status(name).is_archived())
                for name, thread in self.registry.threads.items()
                for address in thread.own_channels()
                for channel in (self.catalog.require_channel(address, self.activity),)}}))
        return self._channels_cache[0]

    @property
    def scopes(self) -> tuple[ChannelDisplayScope, ...]:
        if not self._scopes_cache:
            self._scopes_cache.append(tuple(
                channel.display_scope(self.registry, ChannelDisplayScope)
                for channel in self.channels.values()
            ))
        return self._scopes_cache[0]

    @property
    def viewer_names(self) -> frozenset[str]:
        return self.viewer.aliases(self.registry)

    def require_viewer(self) -> str:
        return self.viewer.require_name(self.registry)

    def scope(self, target: str) -> ChannelDisplayScope:
        channel = self.catalog.require_channel(target, self.activity)
        return channel.display_scope(self.registry, ChannelDisplayScope)
