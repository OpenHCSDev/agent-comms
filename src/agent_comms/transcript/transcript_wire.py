"""Wire records and read contracts for bounded transcript pages and thread presentations.

Server-side transcript storage, routing, and page assembly live in
``agent_comms.transcript.transcripts``; clients import these records without
loading native entry parsers, Pi payloads, or turn digests.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass, field, fields, replace
from pathlib import Path
from typing import Annotated, NoReturn

from metaclass_registry.declared_family import DeclaredFamily

from agent_comms.coordination.errors import ReloadRequired, StaleRevision
from agent_comms.execution.agent_backend import RuntimeLocation
from agent_comms.execution.native_output import NativeRecordLocation
from agent_comms.execution.session_cut import SessionCut
from agent_comms.execution.transcript_record_base import PublishedReplyRevision, RecordsCut
from agent_comms.execution.transcript_sources import (
    NativeTranscriptCursor,
    PageLimit,
    PagePosition,
    TranscriptCursor,
    WireFrontier,
)
from agent_comms.execution.turn_lease import TurnState
from agent_comms.messaging.history_source import HistorySource
from agent_comms.messaging.message_files import MessageFile
from agent_comms.messaging.message_notification import (
    MessageNotification,
    NotificationWindow,
)
from agent_comms.messaging.message_reference import MessageReference
from agent_comms.messaging.page_traversal import HistorySourceKey
from agent_comms.messaging.recorded_bus import RecordedBusIdentity
from agent_comms.messaging.sent_message import AssignedSourceIdentity
from python_introspect.nominal.field_codec import FieldCodec, WireOmitDefault, projected
from agent_comms.nominal.field_codec import ContentExclude
from agent_comms.registry.registry_provenance import RegistryProvenance
from agent_comms.registry.registry_tables import RegistryRowRevision
from agent_comms.registry.thread_identity import ThreadIncarnation
from agent_comms.registry.thread_presentation import ThreadOwnerBinding, ThreadPresentation
from agent_comms.registry.thread_text import ThreadParent, ThreadText
from agent_comms.registry.threads import Thread, ThreadProvenance
from agent_comms.storage.file_observation import FileObservation
from agent_comms.transcript.transcript_drafts import TranscriptDraft
from agent_comms.transcript.transcript_events import TranscriptEvent
from agent_comms.messaging.sent_message import PublishedSentMessage
from agent_comms.messaging.sent_reports import ResolvesSentReports
from agent_comms.messaging.sent_reports import SentReportResolution
from agent_comms.transcript.transcript_events import SentTranscript


class ResolvedTranscriptSource(ABC):
    """Opaque handle to a resolved live or archived transcript source."""

    __slots__ = ()


class TranscriptSourceOwner(ABC):
    """Server-side transcript owner contract used by page sources and read witnesses."""

    __slots__ = ()

    @abstractmethod
    def resolve_live_page_source(self, name: str, limit: PageLimit) -> ResolvedTranscriptSource: ...

    @abstractmethod
    def resolve_recorded_page_source(
        self, source: HistorySourceKey, name: str, limit: PageLimit,
    ) -> ResolvedTranscriptSource: ...

    @abstractmethod
    def live_namespace(self) -> RegistryProvenance: ...

    @abstractmethod
    def recorded_namespace(self, source: HistorySource) -> RegistryProvenance: ...

    @abstractmethod
    def recapture_page_identity(self, identity: TranscriptReadIdentity) -> TranscriptReadIdentity: ...


class CapturedTranscriptRead(ABC):
    """Deferred transcript read contract, implemented by ``TranscriptRead``."""

    __slots__ = ()
    identity: TranscriptReadIdentity

    @abstractmethod
    def current(self) -> bool: ...

    @abstractmethod
    def content_current(self) -> bool: ...

    @abstractmethod
    def current_identity(self) -> TranscriptReadIdentity: ...

    @abstractmethod
    def read(self) -> TranscriptPage: ...

    @abstractmethod
    def read_snapshot(self) -> tuple[TranscriptPage, TranscriptDraft]: ...

    @abstractmethod
    def current_draft(self) -> TranscriptDraft: ...


@dataclass(frozen=True)
class NativeCommittedPrefix:
    """Original committed native bytes, without unrelated snapshot revisions."""

    original: NativeRecordLocation
    records_cut: SessionCut
    source: AssignedSourceIdentity

    @property
    def page_bound(self) -> NativeTranscriptCursor:
        return NativeTranscriptCursor(self.original.session_file, self.original.session_entry_end,
                                      file=self.records_cut.file_identity())

    def contains_native_prefix(self, current: TranscriptReadIdentity) -> bool:
        current_source = AssignedSourceIdentity(current.root, current.thread.incarnation)
        return (
            (self.source, self.original.session_file) == (current_source, current.runtime.read_key)
            and self.page_bound.within(current.page_bound)
            and self.records_cut.holds(current.records_cut, self.original.session_entry_end)
        )


@dataclass(frozen=True, slots=True)
class TranscriptPage(ResolvesSentReports):
    sent_resolutions: tuple[SentReportResolution, ...] = field(default=(), kw_only=True)
    events: tuple[TranscriptEvent, ...]
    before: TranscriptCursor
    after: TranscriptCursor
    has_older: bool
    has_newer: bool
    # The read owns this witness; no page exists without its source snapshot.
    snapshot: TranscriptReadIdentity
    files: Annotated[tuple[MessageFile, ...], WireOmitDefault()] = field(default=(), kw_only=True)

    def metadata(self) -> dict[str, object]:
        return {
            field.name: FieldCodec.encode(getattr(self, field.name))
            for field in fields(self)
            if field.name != "events"
        }

    def resolve_sent(
        self, messages: tuple[SentTranscript, ...],
    ) -> tuple[SentTranscript | PublishedSentMessage, ...]:
        answers = {resolution.report: resolution.answer for resolution in self.sent_resolutions}
        return tuple(answers[report] for report in messages)


class PageSource(DeclaredFamily, affix="PageSource"):
    """The chosen live or archived namespace owns its acquisition and witness member."""

    @abstractmethod
    def resolve(
        self, owner: TranscriptSourceOwner, name: str, limit: PageLimit,
    ) -> ResolvedTranscriptSource: ...


@dataclass(frozen=True)
class LivePageSource(PageSource):
    def resolve(
        self, owner: TranscriptSourceOwner, name: str, limit: PageLimit,
    ) -> ResolvedTranscriptSource:
        return owner.resolve_live_page_source(name, limit)


@dataclass(frozen=True)
class RecordedPageSource(PageSource):
    source: HistorySourceKey

    def resolve(
        self, owner: TranscriptSourceOwner, name: str, limit: PageLimit,
    ) -> ResolvedTranscriptSource:
        return owner.resolve_recorded_page_source(self.source, name, limit)


@dataclass(frozen=True)
class TranscriptReadIdentity(DeclaredFamily, affix="TranscriptReadIdentity"):
    """All canonical inputs to a bounded native page, including annotations."""

    root: str
    requested_name: str
    thread: Annotated[ThreadProvenance, ContentExclude()]
    runtime: RuntimeLocation
    records_cut: Annotated[RecordsCut, ContentExclude()]
    route_revision: FileObservation
    bus_revision: Annotated[int, ContentExclude()]
    bus_identity: RecordedBusIdentity
    coordination_revision: Annotated[FileObservation, ContentExclude()]
    reply_revision: PublishedReplyRevision
    read_revision: Annotated[FileObservation, ContentExclude()]
    wire_frontier: WireFrontier
    position: PagePosition
    limit: PageLimit

    def __post_init__(self) -> None:
        # A decoded witness reads its transcript under the root that published its thread.
        bound = self.thread.session_file.bound_to(self.transcript_root)
        if bound is not self.thread.session_file:
            object.__setattr__(self, "thread", replace(self.thread, session_file=bound))

    @property
    def transcript_root(self) -> Path:
        return Path(self.root)

    @projected(view=ContentExclude, name="thread")
    def content_thread(self) -> ThreadIncarnation:
        return self.thread.incarnation

    @property
    def page_source(self) -> PageSource:
        return LivePageSource()

    @abstractmethod
    def namespace(self, owner: TranscriptSourceOwner) -> RegistryProvenance:
        """Reacquire this exact source without substituting a live namespace."""

    @property
    def observed_turn_state(self) -> TurnState:
        """Recorded evidence holds no live turn state."""
        return TurnState()

    def publish_turn(self, publish: Callable[[str, Thread, TurnState], None]) -> None:
        """Recorded evidence cannot settle a turn or permit new input."""

    def recapture(self, owner: TranscriptSourceOwner) -> TranscriptReadIdentity:
        return owner.recapture_page_identity(self)

    def require_binding(self, owner: TranscriptSourceOwner, name: str) -> None:
        registry = self.namespace(owner)
        requested = registry.threads.get(registry.canonical_name(name))
        if requested is None:
            raise ReloadRequired("Transcript request has no current source")
        if self.thread.incarnation.resolved(registry) != requested.incarnation:
            raise ReloadRequired("Transcript witness belongs to another original thread")

    @projected(view=ContentExclude, name="bus")
    def content_bus(self) -> RecordedBusIdentity:
        # Appends beyond this page's assigned messages do not change its content.
        # Replacing the bus file does.
        return self.bus_identity

    @property
    def page_bound(self) -> TranscriptCursor:
        """The last native byte and assigned message included in this page."""
        return self.limit.bound(self.thread.runtime.transcript_cursor(
            self.wire_frontier, self.records_cut, source=self.runtime))

    def contains_records_cut(self, other: TranscriptReadIdentity) -> bool:
        """Whether ``other`` still contains the thread records this read captured."""
        return self.records_cut.holds(other.records_cut, self.page_bound.offset)

    def same_content(self, other: TranscriptReadIdentity) -> bool:
        """Compare the captured records and values that affect this page.

        Reading messages or updating activity does not change the content.
        A committed reply can replace its provisional native output.
        Records appended beyond this page belong to a later update.
        """
        return self.contains_records_cut(other) and (
            FieldCodec.project(self, ContentExclude) == FieldCodec.project(other, ContentExclude)
        )

    def same_snapshot(self, other: TranscriptReadIdentity) -> bool:
        """Finished history and its source projection agree, including the latest record."""
        return self.records_cut == other.records_cut and self.same_content(other)

    def require_draft_snapshot(self, current: TranscriptReadIdentity) -> None:
        """The record source owns whether growth invalidates its current draft."""
        if not self.records_cut.draft_current(current.records_cut) or not self.same_content(current):
            raise StaleRevision("Transcript changed while reading its current draft")


@dataclass(frozen=True, slots=True)
class LiveTranscriptReadIdentity(TranscriptReadIdentity):
    thread: Annotated[Thread, ContentExclude()]
    turn_state: Annotated[TurnState, ContentExclude()] = field(default_factory=TurnState, kw_only=True)

    @projected(view=ContentExclude, name="thread")
    def content_thread(self) -> tuple[ThreadIncarnation, ThreadParent, ThreadText]:
        return self.thread.incarnation, self.thread.parent, self.thread.task

    def namespace(self, owner: TranscriptSourceOwner) -> RegistryProvenance:
        return owner.live_namespace()

    @property
    def observed_turn_state(self) -> TurnState:
        return self.turn_state

    def publish_turn(self, publish: Callable[[str, Thread, TurnState], None]) -> None:
        publish(self.root, self.thread, self.turn_state)


@dataclass(frozen=True, slots=True)
class RecordedTranscriptReadIdentity(TranscriptReadIdentity):
    source: Annotated[HistorySource, ContentExclude()] = field(kw_only=True)

    @property
    def transcript_root(self) -> Path:
        return Path(self.source.original_root)

    @property
    def page_source(self) -> PageSource:
        return RecordedPageSource(self.source.key)

    @projected(view=ContentExclude, name="source")
    def content_source(self) -> tuple[str, str, RecordedBusIdentity, RecordedBusIdentity, int, RegistryRowRevision]:
        return (self.source.key, self.source.original_root, self.source.bus_identity,
                self.source.snapshot_bus_identity, self.source.snapshot_bus_revision,
                self.source.snapshot_registry_revision)

    def namespace(self, owner: TranscriptSourceOwner) -> RegistryProvenance:
        return owner.recorded_namespace(self.source)

    def recapture(self, owner: TranscriptSourceOwner) -> TranscriptReadIdentity:
        self.namespace(owner)
        return TranscriptReadIdentity.recapture(self, owner)


@dataclass(frozen=True, slots=True)
class NotifiedThreadPresentation(ThreadPresentation):
    """A presentation holding the notifications and read identity of its acquired page."""

    notifications: tuple[MessageNotification, ...] = field(default=())
    read_identity: TranscriptReadIdentity | None = field(default=None)

    def answering_binding(self) -> ThreadOwnerBinding:
        """The read thread's kind decides who answers over the published lease (an external
        CLI's goal is the bus's), so the wire carries only the lease every viewer decodes."""
        if self.read_identity is None:
            return super().answering_binding()
        return self.read_identity.thread.answering_binding(self.binding)

    def same_observation(self, other: ThreadPresentation) -> bool:
        """Equal view and turn evidence, not merely equal global store revisions.

        Keep the exact registered thread and binding used for turn settlement.
        The transcript owner decides whether its page changed; unrelated bus,
        read-mark and coordinator writes do not create another page publication.
        """
        if type(other) is not type(self) or replace(self, read_identity=other.read_identity) != other:
            return False
        original, current = self.read_identity, other.read_identity
        if original is None or current is None:
            return original is current
        return (
            original.thread == current.thread
            and original.observed_turn_state == current.observed_turn_state
            and original.same_snapshot(current)
        )


@dataclass(frozen=True, slots=True)
class AcquiredThreadPresentation(NotifiedThreadPresentation):
    """A presentation together with the notification evidence it was acquired from.

    The evidence stays with the reader that acquired it, for its change checks and sent
    summaries; a viewer receives only the published NotifiedThreadPresentation."""

    incoming_references: tuple[MessageReference, ...] = field(kw_only=True)
    sent_references: tuple[MessageReference, ...] = field(kw_only=True)
    notification_window: NotificationWindow = field(kw_only=True)

    def published(self) -> NotifiedThreadPresentation:
        return NotifiedThreadPresentation(**{declared.name: getattr(self, declared.name)
                                             for declared in fields(NotifiedThreadPresentation)})

    def sent_notifications(
        self,
    ) -> tuple[tuple[MessageReference, tuple[MessageNotification, ...]], ...]:
        """Each recent sent source with its outcomes from this presentation's captured window."""
        return tuple(
            (reference,
             self.notification_window.outcomes.get((reference.seq, reference.message_id), ()))
            for reference in self.sent_references
        )

    def collect_revision_input(self, name: str,
                               readable: dict[str, AcquiredThreadPresentation]) -> None:
        readable[name] = self

    def __reduce_ex__(self, protocol: object) -> NoReturn:
        raise TypeError(
            "AcquiredThreadPresentation keeps private delivery evidence with its reader; "
            "send its published() ThreadPresentation")
