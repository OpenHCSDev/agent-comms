"""Bounded transcript history and routing store ownership."""

from __future__ import annotations

import logging
from abc import abstractmethod
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field, fields, replace
from functools import partial
from pathlib import Path
from sqlite3 import Connection
from typing import Annotated, ClassVar, NoReturn

from agent_comms.coordination.database import (
    CoordinationStore,
    InvalidStore,
    MissingStore,
)
from agent_comms.coordination.errors import (
    CoordinationReadUnavailable,
    ReloadRequired,
    StaleRevision,
    TranscriptChanged,
)
from agent_comms.errors import RelationViolationError
from agent_comms.execution.agent_backend import RuntimeLocation, TurnPublicationRecorder
from agent_comms.execution.history_view import HistoryView, OwnHistory
from agent_comms.execution.input_disposition import InputDispositions
from agent_comms.execution.native_entries import NativeEvidenceScope
from agent_comms.execution.native_input_owner import RegistryOwner
from agent_comms.execution.native_output import NativeRecordLocation
from agent_comms.execution.session_cut import SessionCut
from agent_comms.execution.native_session_files import NativeSessionFiles
from agent_comms.execution.native_transcript import (
    LiveAssignedTranscriptSource,
    NativeTranscript,
)
from agent_comms.execution.transcript_record_base import PublishedReplyRevision, RecordsCut
from agent_comms.execution.transcript_routes import TranscriptRoutes
from agent_comms.execution.transcript_sources import (
    AssignedTranscriptSource,
    AtFrontier,
    ExternalTranscript,
    LatestPage,
    NativeTranscriptCursor,
    PageLimit,
    PagePosition,
    Through,
    TranscriptCursor,
    TranscriptSource,
    WireFrontier,
)
from agent_comms.execution.turn_bound import TurnBound
from agent_comms.execution.turn_digests import (
    InputAnswerRead,
    ThreadTurns,
    TurnDigestRead,
)
from agent_comms.execution.turn_lease import TurnLeaseFence, TurnState
from agent_comms.messaging.bus import Bus
from agent_comms.messaging.bus_publication import Delivered
from agent_comms.messaging.history_source import HistorySource
from agent_comms.messaging.message_bus import MessageBus
from agent_comms.messaging.message_files import MessageFile, MessageFiles
from agent_comms.messaging.message_notification import (
    MessageNotification,
    NotificationWindow,
)
from agent_comms.messaging.message_reference import MessageReference
from agent_comms.messaging.notification_evidence import OwnerOutcomes
from agent_comms.messaging.notification_source import NotificationSource
from agent_comms.messaging.page_traversal import HistorySourceKey
from agent_comms.messaging.recorded_bus import RecordedBusIdentity
from agent_comms.messaging.routing import TurnRouting
from agent_comms.messaging.sent_message import AssignedSourceIdentity
from agent_comms.messaging.sent_reports import CapturedSentReports
from agent_comms.nominal.declared_family import DeclaredFamily
from agent_comms.nominal.field_codec import (
    ContentExclude,
    FieldCodec,
    MalformedRecord,
    WireName,
    WireOmitDefault,
    projected,
)
from agent_comms.notification_assignment import NotificationAssignmentRead, NotificationSelection
from agent_comms.registry.registry_privacy import RegistryPrivacy
from agent_comms.registry.registration import Registration
from agent_comms.registry.registry_document import RegistrySnapshot
from agent_comms.registry.registry_provenance import RegistryProvenance
from agent_comms.registry.registry_store import RegistryStore
from agent_comms.registry.registry_tables import RegistryRowRevision
from agent_comms.registry.thread_identity import (
    RecordedThreadIncarnation,
    ThreadIncarnation,
)
from agent_comms.registry.thread_presentation import ThreadOwnerBinding, ThreadPresentation
from agent_comms.registry.thread_text import ThreadParent, ThreadText
from agent_comms.registry.threads import Thread, ThreadProvenance
from agent_comms.registry.view_unread import TranscriptReadState
from agent_comms.storage.file_observation import (
    FileObservation,
    FileRevision,
)
from agent_comms.transcript.transcript_drafts import TranscriptDraft
from agent_comms.transcript.transcript_events import (
    ForkOriginTranscript,
    ForkTaskTranscript,
    TranscriptEvent,
)
from agent_comms.transcript.transcript_wire import (
    AcquiredThreadPresentation,
    CapturedTranscriptRead,
    LivePageSource,
    LiveTranscriptReadIdentity,
    NativeCommittedPrefix,
    NotifiedThreadPresentation,
    PageSource,
    RecordedPageSource,
    RecordedTranscriptReadIdentity,
    ResolvedTranscriptSource,
    TranscriptPage,
    TranscriptReadIdentity,
    TranscriptSourceOwner,
)
from agent_comms.transport.bus_contracts import BusTranscripts

_LOG = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class ResolvedPageSource(ResolvedTranscriptSource):
    """The retained stores one thread's transcript page is read from."""

    thread: Thread
    runtime: Annotated[RuntimeLocation, WireName("session_file")]
    view: HistoryView
    root: Path
    bus: Bus
    routes: TranscriptRoutes
    records: TranscriptSource
    identity: Callable[..., TranscriptReadIdentity]
    projection: TranscriptSource


@dataclass(frozen=True, slots=True)
class TranscriptRead(CapturedTranscriptRead):
    """Deferred canonical read retaining its resolved source and captured identity."""

    owner: Transcripts
    identity: TranscriptReadIdentity
    source: ResolvedPageSource
    # Required viewer reads stay pending in the read lifecycle. Their SQL
    # attempt must not consume that wait by blocking a presentation worker.
    source_wait: ClassVar[float] = 0

    @classmethod
    @contextmanager
    def publication_source(cls, root: Path) -> Iterator[Connection | None]:
        privacy = RegistryStore.at(root).privacy()
        store = CoordinationStore.observed(CoordinationStore.path_in(root))
        with store.observing(cls, privacy) as db:
            yield db

    @classmethod
    def capture(cls, db: Connection, privacy: RegistryPrivacy) -> Connection | None:
        return privacy.publication_connection(db)

    @classmethod
    def missing_store(cls, store: MissingStore, privacy: RegistryPrivacy) -> None:
        return None

    @classmethod
    def invalid_store(cls, store: InvalidStore, privacy: RegistryPrivacy) -> NoReturn:
        raise RelationViolationError("Native reply source has an invalid coordinator")

    def current(self) -> bool:
        return self.identity == self.current_identity()

    def content_current(self) -> bool:
        return self.identity.same_content(self.current_identity())

    def current_identity(self) -> TranscriptReadIdentity:
        return self.identity.recapture(self.owner)

    def _read_page(self) -> tuple[TranscriptPage, TranscriptDraft]:
        identity = self.identity
        return self.owner._thread_transcript_page(
            self.source,
            identity=identity,
            position=identity.position,
            max_messages=20,
            max_bytes=64 * 1024,
            through=identity.page_bound,
        )

    def read(self) -> TranscriptPage:
        page, _ = self._read_page()
        if not self.content_current():
            raise StaleRevision("Transcript read inputs changed during preparation")
        return page

    def read_snapshot(self) -> tuple[TranscriptPage, TranscriptDraft]:
        """Read the page and external draft from one retained source lifecycle."""
        page, draft = self._read_page()
        self.identity.require_draft_snapshot(self.current_identity())
        return page, draft

    def current_draft(self) -> TranscriptDraft:
        """Read current text beside this page, before its finished cut changes."""
        with self.source.records.reading() as records:
            draft = records.current_draft(self.source.root, self.source.thread.incarnation)
        self.identity.require_draft_snapshot(self.current_identity())
        return draft


@dataclass(frozen=True, slots=True)
class TranscriptSourceWindow:
    """One transcript read and its same-cut conversation source windows."""

    read: TranscriptRead
    sources: tuple[Delivered, ...]
    sent_sources: tuple[Delivered, ...]

    @property
    def notification_sources(self) -> tuple[Delivered, ...]:
        """The exact delivered sources this captured window projects, once each."""
        return tuple({source.message.reference: source
                      for source in (*self.sources, *self.sent_sources)}.values())

    def notification_selection(self) -> NotificationSelection:
        """The assignment selection derived from this captured thread source window."""
        viewer = OwnerOutcomes.of(self.read.identity.thread.incarnation)
        return NotificationSelection.of(viewer, self.notification_sources)

    def presentation(
        self, ordinary: ThreadPresentation, assignments: NotificationSource,
        *, snapshot: RegistrySnapshot | None = None,
    ) -> AcquiredThreadPresentation:
        """Project incoming and sent outcomes from this one acquired source window."""
        return self.project_presentation(
            ordinary, assignments, assignments.read_assignments(self.notification_selection()),
            snapshot=snapshot,
        )

    def project_presentation(
        self, ordinary: ThreadPresentation, assignments: NotificationSource,
        assignment_read: NotificationAssignmentRead,
        *, snapshot: RegistrySnapshot | None = None,
    ) -> AcquiredThreadPresentation:
        """Project this window through its exact already-acquired assignment read."""
        transcripts = self.read.owner
        sources = self.notification_sources
        projected = MessageNotification.delivery_window(
            assignments, transcripts.registry, assignment_read, snapshot=snapshot)
        incoming = tuple(
            replace(notification, message=source.envelope)
            for source in self.sources
            for notification in projected.outcomes[source.message.seq, source.message.message_id]
        )
        return AcquiredThreadPresentation(
            **{declared.name: getattr(ordinary, declared.name)
               for declared in fields(ThreadPresentation)},
            notifications=incoming,
            read_identity=self.read.identity,
            notification_window=projected,
            incoming_references=tuple(source.message.reference for source in self.sources),
            sent_references=tuple(source.message.reference for source in self.sent_sources))


class Transcripts(TurnPublicationRecorder, TranscriptSourceOwner, BusTranscripts):
    def __init__(self, root: Path, registry: Registration, bus: MessageBus):
        self.root = root
        self.registry = registry
        self.bus = bus
        self.routes = TranscriptRoutes(root)
        self.files = MessageFiles(root)
        self.page_reads = 0

    def resolve_live_page_source(self, name: str, limit: PageLimit) -> ResolvedPageSource:
        registry = self.registry.snapshot()
        thread, runtime, view = self._thread_transcript_source(name, limit, registry=registry)
        records = runtime.history_source(self.root, thread.incarnation)
        return ResolvedPageSource(
            thread, runtime, view, self.root, self.bus.bus, self.routes, records,
            partial(LiveTranscriptReadIdentity, turn_state=thread.turn_state),
            LiveAssignedTranscriptSource.for_thread(self.root, thread, self.bus.bus))

    def resolve_recorded_page_source(
        self, source_key: HistorySourceKey, name: str, limit: PageLimit,
    ) -> ResolvedPageSource:
        source = HistorySource.require(self.bus.history.sources(), source_key)
        thread = source.provenance.require(name)
        runtime = thread.runtime
        if not limit.accepts_runtime(runtime):
            raise TranscriptChanged()
        root = Path(source.root)
        bus = Bus(Bus.path_in(root))
        records = runtime.history_source(root, thread.incarnation)
        return ResolvedPageSource(
            thread, runtime, OwnHistory(), root, bus, TranscriptRoutes(root), records,
            partial(RecordedTranscriptReadIdentity, source=source),
            AssignedTranscriptSource.for_recorded(root, thread, bus, records))

    def live_namespace(self) -> RegistryProvenance:
        return self.registry.snapshot()

    def recorded_namespace(self, source: HistorySource) -> RegistryProvenance:
        current = HistorySource.require(self.bus.history.sources(), source.key)
        if current != source:
            raise ReloadRequired("Transcript witness belongs to another recorded source")
        return current.provenance

    def answered_inputs(
        self, thread: Thread, references: tuple[MessageReference, ...], privacy: RegistryPrivacy,
    ) -> frozenset[MessageReference]:
        """The same source family owns bounded answer evidence for native and external turns."""
        return InputAnswerRead(self.root, thread, references, privacy).read()

    def bind_page_read(
        self,
        name: str,
        identity: TranscriptReadIdentity,
        *,
        position: PagePosition = LatestPage(),
        limit: PageLimit = AtFrontier(),
    ) -> TranscriptRead:
        """Bind the original published witness to this actual source request."""
        if identity.root != str(self.root):
            raise ReloadRequired("Transcript witness belongs to another root")
        if (identity.position, identity.limit) != (position, limit):
            raise ReloadRequired("Transcript witness belongs to another page window")
        identity.require_binding(self, name)
        source = identity.page_source.resolve(self, name, Through(identity.page_bound))
        return TranscriptRead(self, identity, source)

    def capture_native_output(
        self, name: str, location: NativeRecordLocation,
    ) -> NativeCommittedPrefix:
        page = LivePageSource().resolve(self, name, AtFrontier())
        cut = page.records.committed_output_cut(location)
        original = NativeRecordLocation(**{
            item.name: getattr(location, item.name)
            for item in fields(NativeRecordLocation) if item.init
        })
        return NativeCommittedPrefix(
            original, cut, AssignedSourceIdentity(str(page.root), page.thread.incarnation),
        )

    def capture_page_read(
        self,
        name: str,
        *,
        position: PagePosition = LatestPage(),
        limit: PageLimit = AtFrontier(),
        page_source: PageSource = LivePageSource(),
    ) -> TranscriptRead:
        page = page_source.resolve(self, name, limit)
        frontier = page.projection.frontier
        identity = self._capture_page_identity(
            page, name, frontier, position=position, limit=limit,
        )
        return TranscriptRead(self, identity, page)

    def capture_page_window(
        self,
        name: str,
        *,
        source_limit: int = 1,
        sent_source_limit: int = 0,
        position: PagePosition = LatestPage(),
        limit: PageLimit = AtFrontier(),
        page_source: PageSource = LivePageSource(),
    ) -> TranscriptSourceWindow:
        """Expose the source owner's complete identity without parsing its page.

        Native bytes alone are insufficient: input display/routing and older
        bus evidences contribute to the same projection. Registry-owned thread
        metadata also carries inherited fork text and source selection.
        """
        if not 1 <= source_limit <= NotificationSelection.window_limit:
            raise ValueError("Transcript source capture requires a bounded window")
        if not 0 <= sent_source_limit <= NotificationSelection.window_limit:
            raise ValueError("Sent source capture requires a bounded window")
        page = page_source.resolve(self, name, limit)
        captured = page.projection.window(limit=source_limit, sent_limit=sent_source_limit)
        identity = self._capture_page_identity(
            page, name, captured.cursor, position=position, limit=limit,
        )
        return TranscriptSourceWindow(
            TranscriptRead(self, identity, page), captured.sources, captured.sent_sources
        )

    def recapture_page_identity(
        self, identity: TranscriptReadIdentity,
    ) -> TranscriptReadIdentity:
        """Recapture identity facts without reconstructing presentation source windows."""
        page = identity.page_source.resolve(self, identity.requested_name, identity.limit)
        frontier = page.projection.frontier
        return self._capture_page_identity(
            page,
            identity.requested_name,
            frontier,
            position=identity.position,
            limit=identity.limit,
        )

    def _capture_page_identity(
        self,
        page: ResolvedPageSource,
        name: str,
        wire_frontier: WireFrontier,
        *,
        position: PagePosition,
        limit: PageLimit,
    ) -> TranscriptReadIdentity:
        root, thread, records = page.root, page.thread, page.records
        with records.reading() as captured_records:
            records_cut = captured_records.cut()
        return page.identity(
            str(self.root),
            name,
            thread,
            page.runtime,
            records_cut,
            page.routes.revision(),
            page.bus.revision(),
            RecordedBusIdentity.capture(page.bus.path),
            FileRevision.capture(CoordinationStore.source_paths(root)[0]),
            page.projection.reply_revision(records),
            FileRevision.capture(root / self.bus.reads.path.name),
            wire_frontier,
            position,
            limit,
        )

    def turns(self, name: str, bound: TurnBound) -> ThreadTurns:
        return TurnDigestRead(self.root, self.registry.snapshot().require(name), bound).read()

    def external(self, name: str) -> ExternalTranscript:
        """Where a CLI bridge publishes the items of its sessionless bus thread."""
        thread = self.registry.snapshot().require(name)
        return thread.runtime.external_records(self.root, thread.incarnation)

    def _thread_transcript_source(
        self, name: str, limit: PageLimit, *, registry: RegistrySnapshot
    ) -> tuple[Thread, RuntimeLocation, HistoryView]:
        """Resolve a temporary inherited view without changing runtime ownership."""
        thread = registry.require(name)
        for location, view in thread.runtime.history_locations(thread, registry, set()):
            if limit.accepts_runtime(location):
                return thread, location, view
        raise TranscriptChanged()

    @staticmethod
    def _fork_start_events(thread: Thread) -> tuple[TranscriptEvent, ...]:
        return tuple(
            event for parent in thread.parent.names() for event in (
                ForkOriginTranscript(f"Forked from @{parent}. This thread started with:",
                                     timestamp=thread.incarnation.wire_birth),
                *(ForkTaskTranscript(task, timestamp=thread.incarnation.wire_birth)
                  for task in thread.task.texts()),
            )
        )

    def _thread_transcript_page(
        self,
        page: ResolvedPageSource,
        *,
        identity: TranscriptReadIdentity,
        position: PagePosition,
        max_messages: int,
        max_bytes: int,
        through: TranscriptCursor,
    ) -> tuple[TranscriptPage, TranscriptDraft]:
        """Read page and draft while their record owner retains one source lifecycle; the
        page reaches through its witness's painted bound."""
        self.page_reads += 1
        thread, runtime = page.thread, page.runtime
        source = page.projection
        with page.records.reading() as reader:
            current = reader.cut()
            through.require_readable(runtime, reader, current, current.offset)
            position.require_readable(runtime, reader, current, through.offset)
            frontier = through
            source.require_cursor(frontier)
            if frontier.wire.sequence < 0 or not position.within(frontier):
                raise TranscriptChanged()
            traversal = position.traversal()
            initial = position.initial(frontier)
            with reader.projection(source, page.routes) as project:
                consumed, records = traversal.read_records(
                    reader, project, source, initial, frontier, page.view,
                    max_messages=max_messages, max_bytes=max_bytes,
                )
            draft = reader.current_draft(page.root, thread.incarnation)
            start, end = traversal.bounds(initial, consumed)
            has_older = reader.has_older(start.offset) or start.wire.sequence > 0
            requested_earlier = traversal.request_earlier(reader, start.offset)
        events = traversal.finish(records)
        if requested_earlier and not events:
            raise CoordinationReadUnavailable("Waiting for the bridge's earlier transcript page")
        events = page.view.framed(
            events, partial(self._fork_start_events, thread),
            ends_at_fork=position.shows_fork_start(frontier), reaches_start=not has_older)
        sent_resolutions = source.capture_sent_reports(
            report for event in events for report in event.sent_reports())
        file_refs = (
            *(ref for event in events for ref in event.live_references()),
            *(ref for resolution in sent_resolutions for ref in resolution.answer.live_references()),
        )
        files = self.files.of(file_refs) if file_refs else ()
        return (
            TranscriptPage(
                events, start, end,
                has_older,
                end != frontier,
                identity,
                sent_resolutions=sent_resolutions,
                files=files,
            ),
            draft,
        )

    def transcript_checkpoint(self, name: str) -> TranscriptCursor:
        registry = self.registry.snapshot()
        thread = registry.require(name)
        with thread.runtime.history_source(self.root, thread.incarnation).reading() as source:
            cut = source.cut()
        frontier = AssignedTranscriptSource.for_thread(self.root, thread, self.bus.bus).frontier
        return thread.runtime.transcript_cursor(frontier, cut, source=thread.runtime)

    def record_turn_publication(
        self, *, lease: TurnLeaseFence, checkpoint: TranscriptCursor,
        routing: TurnRouting, published: tuple[MessageReference, ...],
    ) -> None:
        """Join a completed native producer to its original committed wire rows.

        Finish reading native history before locking the sources. Existing wire,
        registry and input owners remain held until durable annotations commit.
        A partial successful send subset remains published if a later send fails.
        """
        if not routing.requires_annotation(published):
            return
        initial = self.registry.snapshot()
        incarnation = lease.identity.incarnation.resolved(initial)
        thread = RegistryOwner.capture_local(initial, incarnation.name).thread
        if thread.turn_lease != lease:
            raise RelationViolationError("Native publication has no current original turn")
        thread.runtime.record_turn_publication(
            self,
            lease=lease,
            checkpoint=checkpoint,
            routing=routing,
            published=published,
            incarnation=incarnation,
            thread=thread,
        )

    def record_native_turn_publication(
        self,
        *,
        lease: TurnLeaseFence,
        checkpoint: TranscriptCursor,
        routing: TurnRouting,
        published: tuple[MessageReference, ...],
        incarnation: RecordedThreadIncarnation,
        thread: Thread,
    ) -> None:
        path = Path(thread.runtime.path)
        revision = FileRevision.capture(path).require(
            RelationViolationError("Native publication has no retained session"))
        reader = NativeTranscript(path)
        floor = checkpoint.offset if thread.runtime.read_key == checkpoint.session_file else 0
        try:
            final, user = reader.publication_input(
                after=floor, through=revision.size,
                files=NativeSessionFiles.for_identity(NativeEvidenceScope.locate_session(str(path)),
                                                      root=self.bus.bus.path.parent, owner=incarnation),
            )
        except MalformedRecord as error:
            raise RelationViolationError("Native publication evidence is invalid") from error
        ids = routing.annotation_ids(reader, checkpoint, thread.runtime, final.end)
        inputs = InputDispositions(self.bus.bus.path.parent)
        lookup = incarnation.lookup
        with self.bus.bus.reading() as source, self.registry.store.current_snapshot() as cut:
            snapshot = cut.snapshot
            incarnation = lease.identity.incarnation.resolved(snapshot)
            current = RegistryOwner.capture_local(snapshot, incarnation.name).thread
            if current.turn_lease != lease:
                raise RelationViolationError("Native publication turn lease changed")
            if (
                current.runtime.read_key != thread.runtime.read_key
                or FileRevision.capture(path) != revision
            ):
                raise RelationViolationError("Native publication session changed")
            if not inputs.in_turn(lease.turn_id).started_for_native(
                lease, user.require_input_id(), user.message.text, snapshot=snapshot
            ):
                raise RelationViolationError("Native publication has no original STARTED input")
            references = tuple(dict.fromkeys((*routing.requests, *published)))
            originals = (
                source.conversation(
                    lookup,
                    sequences=tuple(ref.seq for ref in references),
                    limit=len(references),
                    descending=False,
                )
                if references
                else ()
            )
            if {item.message.reference for item in originals} != set(references) or len(
                set(published)
            ) != len(published):
                raise RelationViolationError("Publication is not its original seq/id relation")
            routing.require_publications(
                tuple(item for item in originals if item.message.reference in published), lookup
            )
            self.routes.record_publication(
                thread.runtime.read_key, ids, final.entry.id, routing, published
            )
