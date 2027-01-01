"""An attached history's source snapshot and the messages it recorded, as display values.

These carry no delivery authority. A message page holds them, so this module sits below
message pages and reads none.
"""

from __future__ import annotations

import shutil
from abc import ABC, abstractmethod
from collections.abc import Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from functools import partial
from pathlib import Path
from typing import Annotated, Self

from python_introspect.nominal.field_codec import (
    FieldCodec,
    FieldRepresentation,
    JsonValue,
    MalformedRecord,
    TaggedRecordMember,
)

from agent_comms.coordination.errors import DMScopeChanged, HistoricalSourceChanged
from agent_comms.execution.host_platform import HostPlatform
from agent_comms.execution.transcript_routes import TranscriptRoutes
from agent_comms.messaging.bus import Bus
from agent_comms.messaging.display_references import (
    HistoryReferenceSource,
    MessageHistory,
    ReferenceContext,
)
from agent_comms.messaging.human_read_cut import HumanReadCut
from agent_comms.messaging.message_notification import MessageNotification, NotificationWindow
from agent_comms.messaging.message_reference import MessageReference
from agent_comms.messaging.messages import CarriesEnvelope, Message
from agent_comms.messaging.notification_evidence import (
    FirstRecipient,
    OutcomeViewer,
    RecipientCursor,
    RecipientLimit,
)
from agent_comms.messaging.page_traversal import HistoryCursor, HistorySourceKey
from agent_comms.messaging.read_basis import DisplayBasis, SelectedDisplay, SourceDisplayIdentity
from agent_comms.messaging.read_ledger import ReadLedger
from agent_comms.messaging.recorded_bus import RecordedBusIdentity
from agent_comms.projects.checkouts import Checkout
from agent_comms.registry.catalog_store import ChannelCatalog
from agent_comms.registry.registration import Registration
from agent_comms.registry.registry_provenance import RegistryProvenance
from agent_comms.registry.registry_tables import RegistryRowRevision
from agent_comms.registry.thread_creation import CreationTime
from agent_comms.storage.file_observation import FileRevision
from agent_comms.storage.locked_store import RegistryFile
from agent_comms.storage.private_path import ObservedPath


@dataclass(frozen=True, slots=True)
class HistoricalSelection(TaggedRecordMember, SelectedDisplay):
    displayed: HistoricalDisplay

    @property
    def identity(self) -> SourceDisplayIdentity:
        return SourceDisplayIdentity(
            viewer=self.displayed.displayed.viewer_identity,
            history_revision=self.history_revision,
            bus_identity=self.displayed.displayed.bus_identity,
        )

    def acknowledge(self, views, page, *, worktree: Checkout) -> None:
        # SelectedDisplay declares these parameters; the views type sits above message pages.
        self.displayed.acknowledge(views.bus.history.sources(), views.registry)

    def select_evidence(self, selected: frozenset[int]) -> Self:
        return replace(self, displayed=self.displayed.select(selected))


@dataclass(frozen=True, slots=True)
class HistoricalDisplay:
    source: HistorySource
    displayed: DisplayBasis

    def select(self, sequences: Collection[int]) -> HistoricalDisplay:
        return HistoricalDisplay(self.source, self.displayed.select(sequences))

    def acknowledge(self, attached: tuple[HistorySource, ...], registry: Registration) -> None:
        """Acknowledge exactly painted historical membership in its own ledger, while its
        source is still among the ``attached`` ones."""
        viewer = registry.require(self.displayed.viewer)
        viewer.role.require_user(DMScopeChanged("Historical viewer changed; refresh history"))
        if viewer.incarnation != self.displayed.viewer_identity:
            raise DMScopeChanged("Historical viewer changed; refresh history")
        if self.source not in attached:
            raise HistoricalSourceChanged("Historical source detached; refresh history")
        self.source.acknowledge(self.displayed)


class RecordedSource(ABC):
    """The history a recorded message names: the attached source itself or, as a message
    page's wire carries it, the key that page lists the source under."""

    __slots__ = ()
    key: HistorySourceKey

    @abstractmethod
    def bound_message(
        self, message: HistoricalMessage, sources: Mapping[HistorySourceKey, MessageHistory],
    ) -> HistoricalMessage:
        """The message holding the attached source this names, from its page's sources."""


@dataclass(frozen=True, slots=True)
class ListedSource(RecordedSource):
    """A source named by key on a page's wire. The page that lists it completes it as its
    messages are built, so no message on a page keeps one."""

    key: HistorySourceKey

    def bound_message(
        self, message: HistoricalMessage, sources: Mapping[HistorySourceKey, MessageHistory],
    ) -> HistoricalMessage:
        if self.key not in sources:
            raise MalformedRecord(f"The page lists no history source {self.key}")
        return replace(message, source=sources[self.key])


class SourceKeyForm(FieldRepresentation[RecordedSource]):
    """A recorded message's source crosses as its key: the page carries each source, with
    its registry snapshot, once, so a message's record does not grow with that registry."""

    @classmethod
    def encode(cls, value: RecordedSource) -> object:
        return FieldCodec.encode(value.key, HistorySourceKey)

    @classmethod
    def decode(cls, value: object) -> RecordedSource:
        return ListedSource(FieldCodec.decode(HistorySourceKey, value))

    @classmethod
    def schema(cls) -> dict[str, JsonValue]:
        return FieldCodec.value_schema(HistorySourceKey)


@dataclass(frozen=True, slots=True)
class HistorySource(MessageHistory, HistoryReferenceSource, RecordedSource):
    """An immutable bus/registry snapshot attached by the destination MessageBus."""

    root: str
    original_root: str
    bus_identity: RecordedBusIdentity
    snapshot_bus_identity: RecordedBusIdentity
    snapshot_bus_revision: int
    snapshot_registry_revision: RegistryRowRevision
    provenance: RegistryProvenance

    def references_from(self, context: ReferenceContext) -> ReferenceContext:
        return context.for_history(self)

    def attached(self) -> tuple[HistorySource, ...]:
        return (self,)

    def bound_message(
        self, message: HistoricalMessage, sources: Mapping[HistorySourceKey, MessageHistory],
    ) -> HistoricalMessage:
        return message

    def selection(self, displayed: DisplayBasis) -> HistoricalSelection:
        return HistoricalSelection(HistoricalDisplay(self, displayed))

    def __post_init__(self) -> None:
        # Archived transcripts stay with the original root; the snapshot copies no sessions.
        object.__setattr__(self, "provenance", self.provenance.bound_to(Path(self.original_root)))

    @property
    def key(self) -> HistorySourceKey:
        return HistorySourceKey(self.root)

    @property
    def snapshot_identity(self) -> tuple[HistorySourceKey, int, RegistryRowRevision]:
        """One root is captured again at later revisions, and those captures record other names."""
        return self.key, self.snapshot_bus_revision, self.snapshot_registry_revision

    @classmethod
    def capture_original(cls, root: Path) -> HistorySource:
        """The original namespace and file revision come from the same retained document."""
        captured = Registration(RegistryFile.path_in(root)).store.read_revision()
        identity = RecordedBusIdentity.capture(Bus.path_in(root))
        return cls(
            str(root), str(root), identity, identity, Bus(Bus.path_in(root)).revision(),
            captured.source.revision, RegistryProvenance.capture(captured.document),
        )

    @staticmethod
    def matching_original(sources: tuple[HistorySource, ...], root: Path) -> Iterator[HistorySource]:
        """Every archive of this original, in the catalog's declared order."""
        return (source for source in sources if source.original_root == str(root))

    def retain(self, destination: Path) -> HistorySource:
        """Copy this original into an unpublished directory without changing its inputs."""
        root = Path(self.original_root)
        self.require_original(root)
        catalog_path = ChannelCatalog.path_in(root)
        catalog_revision = FileRevision.capture(catalog_path)
        archived = Bus(Bus.path_in(destination))
        Bus(Bus.path_in(root)).backup(archived.path)
        registry = Registration(RegistryFile.path_in(root)).store.retain(destination)
        if catalog_path.exists():
            target = destination / catalog_path.name
            shutil.copy2(catalog_path, target)
            HostPlatform.current().sync_file(target)
        TranscriptRoutes(root).retain(destination)
        self.require_original(root)
        if FileRevision.capture(catalog_path) != catalog_revision:
            raise ValueError("Historical catalog changed during snapshot; retry")
        if archived.revision() != self.snapshot_bus_revision:
            raise ValueError("Historical bus changed during snapshot; retry")
        if not self.provenance.threads:
            raise ValueError("Historical source has no identity declarations")
        HostPlatform.current().sync_directory(destination)
        return HistorySource(
            str(destination.resolve()), self.original_root, self.bus_identity,
            RecordedBusIdentity.capture(archived.path), self.snapshot_bus_revision,
            registry.source.revision, self.provenance,
        )

    def validate(self) -> None:
        root = Path(self.root)
        error = ValueError("Historical snapshot changed; restore it before browsing")
        if not self.snapshot_bus_identity.matches(ObservedPath.at(Bus.path_in(root))):
            raise error
        if Bus(Bus.path_in(root)).revision() != self.snapshot_bus_revision:
            raise error
        if not Registration(RegistryFile.path_in(root)).store.has_revision(self.snapshot_registry_revision):
            raise error

    def acknowledge(self, displayed: DisplayBasis) -> None:
        """Validate this archived source before updating its own read ledger."""
        self.validate()
        ReadLedger.at(self.root).mark_displayed(displayed.viewer, displayed)

    def require_original(self, root: Path) -> None:
        """Check an original typed acquisition before destination publication."""
        root = root.resolve()
        if self.root != str(root) or self.original_root != str(root):
            raise ValueError("Recorded provenance belongs to another original source")
        self.validate()
        if not self.bus_identity.matches(ObservedPath.at(Bus.path_in(root))):
            raise ValueError("Recorded provenance lost original bus ownership")

    @classmethod
    def require(cls, sources: tuple[HistorySource, ...], key: HistorySourceKey) -> HistorySource:
        for source in sources:
            if source.key == key:
                source.validate()
                return source
        raise HistoricalSourceChanged("Historical source detached; refresh history")

    def notification_references(
        self,
        sources: tuple[HistorySource, ...],
        references: Sequence[MessageReference],
        viewer: OutcomeViewer,
        *,
        after: RecipientCursor = FirstRecipient(),
        limit: RecipientLimit = RecipientLimit(),
    ) -> NotificationWindow:
        """Read this namespace within its archive's current catalogue read, as this viewer
        may see it."""

        if self.require(sources, self.key) != self:
            raise HistoricalSourceChanged("Historical source changed; refresh history")
        root = Path(self.root)
        result = MessageNotification.read_references(
            Bus(Bus.path_in(root)),
            references,
            partial(
                MessageNotification.recorded_delivery_window,
                HumanReadCut(root),
                self.provenance,
                viewer=viewer,
                after=after,
                limit=limit,
            ),
        )
        self.validate()
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class HistoricalMessage(CarriesEnvelope):
    source: Annotated[RecordedSource, SourceKeyForm]
    source_order: int
    sender_created_at: CreationTime | None
    target_created_at: CreationTime | None

    @classmethod
    def project(
        cls, message: Message, source: HistorySource, order: int, snapshot: RegistryProvenance
    ) -> HistoricalMessage:
        message = message.history_snapshot

        def creation(name: str) -> float | None:
            declaration = snapshot.threads.get(snapshot.canonical_name(name))
            # A registration created after the message cannot identify its sender
            # or recipient. The saved registry can still be inspected separately.
            return (
                declaration.created_at
                if declaration is not None and declaration.created_at <= message.timestamp
                else None
            )

        return cls.from_message(
            message,
            source=source,
            source_order=order,
            sender_created_at=creation(message.sender),
            target_created_at=creation(message.target),
        )

    def __post_init__(self) -> None:
        """A recorded message answers with its role's historical form, however it was built."""
        super().__post_init__()
        object.__setattr__(self, "role", self.role.as_historical())

    def with_page_sources(self, sources: Mapping[HistorySourceKey, MessageHistory]) -> Self:
        return self.source.bound_message(self, sources)

    def live_references(self) -> tuple[MessageReference, ...]:
        """The live bus holds no message an attached history recorded, nor its files."""
        return ()

    @property
    def history_source(self) -> HistorySource:
        return self.source

    @property
    def view_cursor(self) -> HistoryCursor:
        return HistoryCursor(source=self.source.key, sequence=self.seq)

    @property
    def view_key(self) -> tuple[str, int]:
        return self.source.key, self.seq

    @property
    def view_order(self) -> tuple[int, int, int]:
        return 0, self.source_order, self.seq

    @property
    def display_metadata(self) -> dict:
        return {
            "history": {
                "source": self.source.original_root,
                "bus_identity": FieldCodec.encode(self.source.bus_identity),
                "sender_created_at": self.sender_created_at,
                "target_created_at": self.target_created_at,
            },
        }
