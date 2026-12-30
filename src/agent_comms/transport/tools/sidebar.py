"""The requests a display sends to Core: their fields, wire names and results. Serving them
is in agent_comms.transport.served_tools.served, which only the server imports."""

from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path
from typing import Annotated, ClassVar

from metaclass_registry.declared_family import DeclaredFamily
from pydantic import JsonValue

from agent_comms.cli_bridges.codex_provenance import CodexRolloutProvenance
from agent_comms.cli_verbs.cli_command import (
    PreparedTargetAction,
    TargetAction,
    TargetEdit,
)
from agent_comms.cli_verbs.cli_result import TargetEditResult
from agent_comms.execution.acp_extension import CoordinationChangedUpdate
from agent_comms.execution.context_store import (
    LATEST_CONTEXT,
    CapturedContext,
    ContextManifestCursor,
    ContextManifestPage,
    ContextManifestReference,
)
from agent_comms.execution.process_platform import ProcessIdentity
from agent_comms.execution.questions import Answer
from agent_comms.execution.input_origin import HumanInputOrigin
from agent_comms.execution.session_revision import SessionObservation
from agent_comms.execution.transcript_sources import TranscriptCursor
from agent_comms.execution.context_provenance import Provenance
from agent_comms.execution.turn_context import ContextSourceText, SegmentManifest
from agent_comms.installer.harness_install import Harness
from agent_comms.messaging.channel_targets import (
    ChannelSelection,
    CommandTarget,
    NamedTarget,
    NoChannel,
)
from agent_comms.messaging.channels import Channel
from agent_comms.messaging.display_order import ChannelSort, ThreadSort
from agent_comms.messaging.display_references import ReferenceNames
from agent_comms.messaging.exporting import (
    WireExportFormat,
    WireExportLimit,
    WireExportProvenance,
    WireExportScope,
)
from agent_comms.messaging.historical_wire import (
    AllHistoricalSenders,
    ConversationObservation,
    ConversationRevision,
    ConversationSnapshot,
    HistoricalSenders,
    HistoricalThread,
    UnobservedConversation,
)
from agent_comms.messaging.message_files import (
    MessageFileContent,
    MessageFilesRead,
    SendsFiles,
)
from agent_comms.messaging.message_reference import NamedMessageReference
from agent_comms.registry.shadow_case import KeepShadowCaseEdit, ShadowCaseEdit
from agent_comms.messaging.message_search_wire import MessageSearchResult
from agent_comms.messaging.message_page import NEWEST_PAGE, MessagePage, PageBounds
from agent_comms.messaging.page_traversal import LatestSequence
from agent_comms.messaging.published_message import MessagePublished
from agent_comms.messaging.served_bus import ServedBus, UnidentifiedBus
from python_introspect.nominal.field_codec import AbsolutePathText, WireForm, WireName
from agent_comms.nominal.field_codec import QuestionId, ThreadLookup
from agent_comms.presentation import SentMessageSummary, WireRevision
from agent_comms.projects.checkouts import Checkout
from agent_comms.registry.registry_document import (
    ProjectThreadSelection,
    RegistryEntry,
    RegistrySlice,
    RegistrySnapshot,
)
from agent_comms.registry.relationship_store import ShadowRelation, SortableRelationshipGroup
from agent_comms.registry.relationships import CommsRelationshipSnapshot
from agent_comms.registry.thread_identity import ClaimedIdentity, ThreadIncarnation
from agent_comms.registry.thread_results import (
    ImportDirectory,
    ProjectChangeResult,
    RenameThreadResult,
    ThreadImported,
)
from agent_comms.registry.thread_views import ThreadRecord
from agent_comms.transcript.transcript_wire import NotifiedThreadPresentation
from agent_comms.registry.thread_text import ExpectedSession
from agent_comms.registry.threads import Thread
from agent_comms.transport.request import (
    ObservedRequest,
    OptionalRead,
    ReadRequest,
    ToolRequest,
    tool_field,
)
from agent_comms.transport.runtime_request import RuntimeRequest
from agent_comms.transport.background_runs import BackgroundRun
from agent_comms.transport.asked_questions import AskedQuestion
from agent_comms.transport.tool_result import ToolResult
from agent_comms.ui_model.retired_views import RetiredViews
from agent_comms.working_memory.working_memory_labels import ModelLabel


@dataclass(frozen=True, kw_only=True)
class SavedManifestRequest[R: ToolResult = ToolResult](ReadRequest[R], declared_name=None):
    """A read of one retained context manifest of a stopped thread."""

    owner: Annotated[str, *tool_field("Thread whose retained manifest to read")]
    reference: Annotated[ContextManifestReference, *tool_field("The retained manifest")]
    position: Annotated[int, *tool_field("Segment position")]


@dataclass(frozen=True, kw_only=True)
class BranchGroup[Member]:
    """One kind of thing a thread heads, as the tree draws it: the members it lists, under a
    label and a one-line count. A group with nothing to list is not drawn."""

    label: ClassVar[str]

    live: tuple[Member, ...]

    def members(self) -> tuple[Member, ...]:
        return self.live

    def summary(self) -> str:
        return f"{len(self.live)} running"


@dataclass(frozen=True, kw_only=True)
class BackgroundRuns(BranchGroup[BackgroundRun]):
    """The detached runs this thread started that are still running. An ended run's exit and
    log stay with CommsBackgroundStatusTool; the tree lists only what is going on now."""

    label = "Background runs"


@dataclass(frozen=True)
class BackgroundRunCatalog(ToolResult):
    """Original retained runs, including completed and already announced runs."""

    runs: tuple[BackgroundRun, ...]


@dataclass(frozen=True, kw_only=True)
class CommsThreadRunsTool(ReadRequest[BackgroundRunCatalog]):
    """Read one thread incarnation's task history without acknowledging completion."""

    label = "Thread tasks"
    description = "All retained tasks for one thread, including completed and announced tasks."
    owner: Annotated[ThreadIncarnation, *tool_field("Original thread incarnation")]


@dataclass(frozen=True, kw_only=True)
class ThreadBranch(ToolResult):
    """What one thread heads in the conversation tree, below its own row, beyond its own
    channel: what it is asking the person and the background runs it started. A view walks
    these fields, each a node of the tree. Its own channel, with the subagents working in its
    turns as members, is the sidebar's channel row for ``##owner``, derived from the thread, so
    the answer does not restate it; nor the thread, which the request names."""

    questions: tuple[AskedQuestion, ...]
    """What it is asking the person right now, first because it waits on them; an answered
    or withdrawn question is gone."""
    background_runs: BackgroundRuns


@dataclass(frozen=True)
class ChannelOrderSet(ToolResult):
    order: type[ChannelSort]


@dataclass(frozen=True)
class ContextInspectionRead(ToolResult):
    """A server registry entry keeps its session binding across transport."""

    registry_root: Annotated[Path, AbsolutePathText]
    entry: RegistryEntry
    page: ContextManifestPage
    source: SessionObservation
    annotations: tuple[ModelLabel, ...]
    imported: tuple[CodexRolloutProvenance, ...]

    def __post_init__(self) -> None:
        thread = self.entry.thread
        session = thread.session_file.bound_to(self.registry_root)
        if session is not thread.session_file:
            object.__setattr__(self, "entry", replace(
                self.entry, thread=replace(thread, session_file=session)))


@dataclass(frozen=True)
class HistoricalThreadsRead(ToolResult):
    threads: tuple[HistoricalThread, ...]


@dataclass(frozen=True)
class OwnerAnswered(ToolResult):
    payload: JsonValue


@dataclass(frozen=True)
class PageMarked(ToolResult):
    messages: int


@dataclass(frozen=True)
class QueueActionApplied(ToolResult):
    owner: str


@dataclass(frozen=True)
class RelationshipOrdered(ToolResult):
    order: type[ThreadSort]


@dataclass(frozen=True)
class ServedRoot(ToolResult):
    """Which bus a Core serves: the key its observation requests and views are read under,
    and the identity that says whose bus that key belongs to.

    The root alone was the whole answer until 2026-11-07, when a reader holding two
    connectors resolved one machine's threads as the other's: every machine in this fleet
    keeps its bus at the same path, so the key matched and the bus did not. `served_bus.py`
    carries that story. A Core older than the identity answers no member at all, which is
    an answer a reader must not resolve rather than one it can compare.
    """

    root: str
    bus: ServedBus = UnidentifiedBus()


@dataclass(frozen=True)
class TargetActionsRead(ToolResult):
    actions: tuple[TargetAction, ...]


@dataclass(frozen=True)
class ThreadViewMarked(ToolResult):
    """The thread whose displayed position the owner acknowledged."""

    thread: str


@dataclass(frozen=True, kw_only=True)
class CommsCaptureHumanInputTool(ToolRequest[HumanInputOrigin]):
    """The original human author witness for input the owner is about to queue, captured
    against the claimed identity on Core's host."""

    label = "Capture human input"
    description = "Capture the human author witness for queued input; requires a human UI caller."
    claimed_identity: Annotated[ClaimedIdentity, *tool_field("The claimed input identity")]


@dataclass(frozen=True, kw_only=True)
class CommsChannelTool(ReadRequest[Channel]):
    """One channel as Core declares it; a UI asks it whether the channel takes input."""

    label = "Channel"
    description = "One channel's declaration: its kind, members and whether it is read-only."
    name: Annotated[str, *tool_field("Channel name")]


@dataclass(frozen=True, kw_only=True)
class CommsContextInspectionTool(ReadRequest[ContextInspectionRead]):
    """One thread's recorded context page, with its annotations and imported sources, as a
    context explorer shows it."""

    label = "Context inspection"
    description = (
        "One thread's recorded context manifests, working-memory annotations and imported sources."
    )
    owner: Annotated[str, *tool_field("Thread whose context to read")]
    cursor: Annotated[ContextManifestCursor, *tool_field("Where the page starts")] = LATEST_CONTEXT
    previous: Annotated[
        tuple[CapturedContext, ...], *tool_field("Contexts the reader already holds")
    ] = ()


@dataclass(frozen=True, kw_only=True)
class CommsConversationPageTool(ReadRequest[MessagePage]):
    """The UI's conversation read: the same request locally and through the connector."""

    label = "Conversation page"
    description = "Read one bounded display page of a channel or a DM as the owner's UI shows it."
    conversation: Annotated[NamedTarget, *tool_field("The channel or the DM's thread")]
    project: Annotated[Checkout, *tool_field("The project whose human user reads the page")]
    bounds: Annotated[PageBounds, *tool_field("Which page: direction, size; default newest")] = (
        NEWEST_PAGE
    )


@dataclass(frozen=True, kw_only=True)
class CommsConversationSnapshotTool(ReadRequest[ConversationSnapshot]):
    """Initial conversation read: revision + newest bounded page in a single round trip."""

    label = "Conversation snapshot"
    description = (
        "Read a channel or DM's initial revision together with its newest bounded display page "
        "in one request."
    )
    conversation: Annotated[NamedTarget, *tool_field("The channel or the DM's thread")]
    project: Annotated[Checkout, *tool_field("The project whose human user reads the page")]
    limit: Annotated[int, *tool_field("Maximum messages in the initial tail page")] = 20


@dataclass(frozen=True, kw_only=True)
class CommsConversationRevisionTool(ReadRequest[ConversationRevision]):
    """The UI's change check for one conversation: the same request locally and through the
    connector. The UI keeps the revision it gets back and sends it with the next check."""

    label = "Conversation revision"
    description = (
        "Check a channel or a DM for changes since the UI's last observation; returns the "
        "revision to compare and keep."
    )
    conversation: Annotated[NamedTarget, *tool_field("The channel or the DM's thread")]
    project: Annotated[Checkout, *tool_field("The project whose human user reads it")]
    seen: Annotated[
        ConversationObservation, *tool_field("What the UI last saw; unobserved the first time")
    ] = UnobservedConversation()


@dataclass(frozen=True, kw_only=True)
class CommsExportWireTool(ObservedRequest[WireExportProvenance]):
    """A UI exports wire history to a file on Core's host, with progress and cancellation.
    Requires a human caller."""

    label = "Export messages"
    description = (
        "Export message history to a file on Core's host, reporting progress and stopping "
        "when cancelled; requires a human UI caller."
    )
    destination: Annotated[Path, *tool_field("Destination file on Core's host")]
    format: Annotated[WireExportFormat, *tool_field("Export format")]
    scope: Annotated[WireExportScope, *tool_field("What to export")]
    limit: Annotated[WireExportLimit, *tool_field("How much to export")]


@dataclass(frozen=True, kw_only=True)
class CommsHistoricalThreadsTool(ReadRequest[HistoricalThreadsRead]):
    """The preserved identities a UI's saved-sessions view lists, for every sender or one."""

    label = "Historical threads"
    description = (
        "Preserved thread identities from attached history sources, for every sender or one name."
    )
    senders: Annotated[HistoricalSenders, *tool_field("Every sender, or one name")] = (
        AllHistoricalSenders()
    )


@dataclass(frozen=True, kw_only=True)
class CommsImportThreadTool(ToolRequest[ThreadImported]):
    """A UI imports a harness session as a stopped thread; Core's host reads the source file.
    Requires a human caller."""

    label = "Import thread"
    description = (
        "Import a harness session file on Core's host as a stopped thread; requires a "
        "human UI caller."
    )
    source: Annotated[Path, *tool_field("Session file on Core's host")]
    harness: Annotated[type[Harness], *tool_field("Harness that wrote the session")]
    name: Annotated[str, *tool_field("Thread name")]
    session: Annotated[ExpectedSession, *tool_field("Expected session")]
    worktree: Annotated[ImportDirectory, *tool_field("Worktree for the imported thread")]


@dataclass(frozen=True, kw_only=True)
class CommsImportedSourceTool(ReadRequest[ContextSourceText]):
    """The public text of one source an imported thread's snapshot retained."""

    label = "Imported source"
    description = "The public text of one source in an imported thread's original snapshot."
    owner: Annotated[Thread, *tool_field("The imported thread as the reader saw it")]
    source: Annotated[Provenance, *tool_field("The retained source")]


@dataclass(frozen=True, kw_only=True)
class CommsLatestSequenceTool(ReadRequest[LatestSequence]):
    """The bound a UI reads new messages up to, locally or through the connector."""

    label = "Latest sequence"
    description = "The sequence number of the newest message on the bus, whoever it was sent to."


@dataclass(frozen=True, kw_only=True)
class CommsMarkPageReadTool(ToolRequest[PageMarked]):
    """A UI acknowledges exactly the page it painted, as the human user of its project."""

    label = "Mark page read"
    description = (
        "Mark one shown conversation page as read for the project's human user; "
        "requires a human UI caller."
    )
    page: Annotated[MessagePage, *tool_field("The painted page")]
    worktree: Annotated[Checkout, *tool_field("The project whose human user read it")]


@dataclass(frozen=True, kw_only=True)
class CommsMarkThreadViewReadTool(ToolRequest[ThreadViewMarked]):
    """A UI acknowledges what it displayed of one thread, as the owner, locally or across
    the connector; requires a human UI caller."""

    label = "Mark thread view read"
    description = (
        "Acknowledge the transcript position a UI displayed for one thread, through "
        "the thread's receiving contract, as the owner; requires a human UI caller."
    )
    thread: Annotated[str, *tool_field("Thread name")]
    through: Annotated[TranscriptCursor, *tool_field("Displayed transcript position")]


@dataclass(frozen=True, kw_only=True)
class CommsMoveThreadProjectTool(ToolRequest[ProjectChangeResult]):
    """The owner's UI moves one thread incarnation's project; a later occupant of the name
    is refused, never moved."""

    label = "Move thread project"
    description = "Move a thread's project directory; requires a human UI caller."
    owner: Annotated[ThreadIncarnation, *tool_field("The thread the UI holds")]
    path: Annotated[str, *tool_field("New project directory")]


@dataclass(frozen=True, kw_only=True)
class CommsOwnerRequestTool(ToolRequest[OwnerAnswered]):
    """A UI asks one running owner incarnation a declared runtime request, such as its
    context; Core's host reaches the owner's socket. Requires a human caller."""

    label = "Thread runtime request"
    description = (
        "Send a runtime request to a running thread's owner and return its reply; "
        "requires a human UI caller."
    )
    owner: Annotated[ThreadIncarnation, *tool_field("The running thread the UI holds")]
    request: Annotated[RuntimeRequest, *tool_field("The runtime request")]


@dataclass(frozen=True, kw_only=True)
class CommsPrepareTargetActionTool(ReadRequest[PreparedTargetAction]):
    """Opening a menu action, or changing its values, asks Core which choices it offers."""

    label = "Prepare target action"
    description = (
        "The choices Core's configuration offers a menu action's fields, such as the "
        "thinking levels of its chosen model."
    )
    action: Annotated[TargetAction, *tool_field("The action with its current values")]


class QueueAction(DeclaredFamily, affix="QueueAction"):
    """What a UI asks a thread's owner to do with its queued inputs. Core serves each
    member with the owner request that declares it serves it."""


class SendNowQueueAction(QueueAction, declared_name="send_now"):
    """Send the queued message now."""


class ClearQueueQueueAction(QueueAction, declared_name="clear_queue"):
    """Clear the queue."""


@dataclass(frozen=True, kw_only=True)
class CommsQueueActionTool(ToolRequest[QueueActionApplied]):
    """A UI sends a queued message now, or clears a queue, at its original recipient's owner;
    Core's host reaches the owner. Requires a human caller."""

    label = "Queue action"
    description = (
        "Send a queued message now, or clear the queue, at the original recipient's "
        "running owner; requires a human UI caller."
    )
    lookup: Annotated[ThreadLookup, *tool_field("The original recipient's creation lookup")]
    action: Annotated[type[QueueAction], *tool_field("Send now or clear")]


@dataclass(frozen=True, kw_only=True)
class CommsReferenceNamesTool(ReadRequest[ReferenceNames]):
    """A UI resolves @thread and #channel links without the registry or channel activity."""

    label = "Reference names"
    description = (
        "Every linkable thread name and channel name, without full thread records."
    )


@dataclass(frozen=True, kw_only=True)
class CommsRegistrySliceTool(ReadRequest[RegistrySlice]):
    """A remote UI reads the registry facts of the threads it is showing, not every thread's."""

    label = "Thread registry slice"
    description = (
        "The thread registry snapshot holding only the named threads: their rows, "
        "statuses, aliases and owner generations, with the fields every thread shares."
    )
    threads: Annotated[tuple[str, ...], *tool_field("Thread names, current or renamed")]


@dataclass(frozen=True, kw_only=True)
class CommsRegistryTool(ReadRequest[RegistrySnapshot]):
    """A remote UI resolves names, renames and recorded threads against Core's registry."""

    label = "Thread registry"
    description = "The thread registry snapshot: names, aliases, statuses and owner generations."


@dataclass(frozen=True, kw_only=True)
class CommsRenameManagedThreadTool(ToolRequest[RenameThreadResult]):
    """The owner's UI renames the running thread its agent process manages."""

    label = "Rename managed thread"
    description = (
        "Rename a running managed thread after proving its process; requires a human UI caller."
    )
    thread: Annotated[ThreadIncarnation, *tool_field("The thread shown in the UI")]
    display_name: Annotated[str, *tool_field("The new display name")]
    owner: Annotated[ProcessIdentity, *tool_field("The process that manages the thread")]


@dataclass(frozen=True, kw_only=True)
class CommsRetiredViewsTool(ReadRequest[RetiredViews]):
    """A UI asks which of its open thread and channel views lost their source."""

    label = "Retired views"
    description = (
        "Which of these open threads and channels were deleted, replaced, or archived."
    )
    threads: Annotated[frozenset[ThreadIncarnation], *tool_field("Open thread views")]
    channels: Annotated[frozenset[str], *tool_field("Open channel views")]


@dataclass(frozen=True, kw_only=True)
class CommsSavedSegmentTool(SavedManifestRequest[SegmentManifest]):
    """One segment of a stopped thread's retained manifest, with its selected contributors."""

    label = "Saved context segment"
    description = "One segment of a stopped thread's retained context manifest."
    contributors: Annotated[tuple[int, ...], *tool_field("Contributor positions")] = ()


@dataclass(frozen=True, kw_only=True)
class CommsSavedSourceTool(SavedManifestRequest[ContextSourceText]):
    """The public text of one source in a stopped thread's retained manifest."""

    label = "Saved context source"
    description = "The public text of one source in a stopped thread's retained context manifest."
    source: Annotated[Provenance, *tool_field("The retained source")]


@dataclass(frozen=True, kw_only=True)
class CommsServedRootTool(ReadRequest[ServedRoot]):
    """A remote UI keys its observation by the root the connector's Core serves."""

    label = "Served root"
    description = "The bus root this Core serves; a UI keys its observation requests by it."


@dataclass(frozen=True, kw_only=True)
class CommsSessionThreadTool(ReadRequest[ProjectThreadSelection]):
    """An unbound UI session finds its project's thread; Core's host resolves the path its
    registry records, so a detached copy never matches through a local alias."""

    label = "Session thread"
    description = (
        "Select the thread an unbound session at a project names: its preferred name, "
        "else the project's sole declared ACP thread."
    )
    project: Annotated[str, *tool_field("Project path as the UI names it")]
    preferred: Annotated[str, *tool_field("Preferred thread name")]


@dataclass(frozen=True, kw_only=True)
class CommsSetRelationshipOrderTool(ToolRequest[RelationshipOrdered]):
    """A UI sets how one of a thread's relationship groups is sorted; requires a human caller."""

    label = "Set relationship order"
    description = (
        "Set how one sortable relationship group of a thread is ordered; requires a human UI"
        " caller."
    )
    owner: Annotated[str, *tool_field("Thread whose group to order")]
    group: Annotated[type[SortableRelationshipGroup], *tool_field("Relationship group")]
    order: Annotated[type[ThreadSort], *tool_field("Thread order")]


@dataclass(frozen=True)
class ThreadListing(ToolResult):
    threads: tuple[Annotated[ThreadRecord, WireForm], ...]
    sent_messages: tuple[SentMessageSummary, ...]

    def compact_text(self) -> str:
        live: list[str] = []
        stopped_unread: list[str] = []
        stopped_idle: list[str] = []
        for record in self.threads:
            record.status.classify_listing(record, live, stopped_unread, stopped_idle)
        sections: list[str] = []
        if live:
            sections.append(f"Active ({len(live)}):\n" + "\n".join(live))
        if stopped_unread:
            sections.append(f"Stopped with unread ({len(stopped_unread)}):\n" + "\n".join(stopped_unread))
        if stopped_idle:
            sections.append(f"Stopped idle ({len(stopped_idle)}): {', '.join(stopped_idle)}")
        return "\n\n".join(sections) if sections else "No threads"


@dataclass(frozen=True)
class ShadowToggled(ToolResult):
    watcher: str
    target: str
    enabled: bool
    shadow: ShadowRelation | None = None
    active_shadows: tuple[ShadowRelation, ...] = ()


@dataclass(frozen=True, kw_only=True)
class CommsThreadsTool(ReadRequest[ThreadListing]):
    label = "Comms Threads"
    description = (
        "List agent threads with status and pending counts, plus one delivery summary "
        "for each of this caller's recent sent messages; comms_message_outcomes reads one "
        "message's recipients."
    )
    active_only: Annotated[bool, *tool_field("Exclude stopped threads")] = False


@dataclass(frozen=True, kw_only=True)
class CommsShadowTool(ToolRequest[ShadowToggled]):
    label = "Toggle thread shadow watch"
    description = (
        "Enable or disable event-driven backseat shadowing of another agent thread. "
        "Stored in Core's relationship store and exposed in the Comms panel. While enabled, "
        "Core wakes the watcher with the target's turn_id and cursor delta on turn end, "
        "replies, high-leverage transitions (git commit/push/PR, install, compute launch), "
        "or tool-call thresholds. The assigned watcher role arrives through context delivery; "
        "work wakes carry the case, and quiet ticks send no automatic DM reply."
    )
    target: Annotated[str, *tool_field("Agent thread name or alias to shadow")]
    enabled: Annotated[bool, *tool_field("True to enable shadow watch, False to disable")]
    watcher: Annotated[
        str | None,
        *tool_field("Watcher thread name; defaults to the calling thread (required for UI callers)"),
    ] = None
    tool_call_threshold: Annotated[
        int | None,
        *tool_field("Wake after this many new tool calls in a single turn. Omit to keep an "
                    "existing threshold or use a new watch's default."),
    ] = None
    case: Annotated[
        ShadowCaseEdit,
        *tool_field("Keep the current case, or set its live question and other unfinished original "
                    "message references. Change this when the question changes, not on every wake. "
                    "A reply alone does not resolve a challenge."),
    ] = KeepShadowCaseEdit()


@dataclass(frozen=True, kw_only=True)
class CommsSortChannelTool(ToolRequest[Channel]):
    label = "Sort channel members"
    description = "Persist one channel's member ordering, shared by all attached views."
    name: Annotated[str, *tool_field("Channel name")]
    order: Annotated[type[ThreadSort], *tool_field("Member ordering")]


@dataclass(frozen=True, kw_only=True)
class CommsSortChannelsTool(ToolRequest[ChannelOrderSet]):
    label = "Sort Channels"
    description = (
        "Persist channel-list ordering independently of member ordering. Pinned "
        "channels stay first, with built-in channels first within each pin group."
    )
    order: Annotated[type[ChannelSort], *tool_field("Channel list order")]


@dataclass(frozen=True, kw_only=True)
class CommsTargetActionsTool(ReadRequest[TargetActionsRead]):
    """A UI's thread or channel menu: the actions its selection offers. Opening one prepares
    its fields through CommsPrepareTargetActionTool, so listing never runs Pi."""

    label = "Target actions"
    description = "The actions a thread or channel menu offers for these targets."
    project: Annotated[Checkout, *tool_field("Project the menu was opened in")]
    targets: Annotated[tuple[CommandTarget, ...], *tool_field("Selected threads or channels")]
    channel: Annotated[ChannelSelection, *tool_field("Surrounding channel")] = NoChannel()


@dataclass(frozen=True, kw_only=True)
class CommsTargetEditTool(ToolRequest[TargetEditResult | Channel]):
    """A UI applies one menu action, as the owner, locally or across the connector."""

    label = "Apply target action"
    description = (
        "Apply a thread or channel menu action with the values its editor accepted; "
        "requires a human UI caller."
    )
    edit: Annotated[TargetEdit, *tool_field("The accepted action and its values")]


@dataclass(frozen=True, kw_only=True)
class CommsThreadConfigurationTool(ReadRequest[CoordinationChangedUpdate]):
    """A UI shows a thread's configuration from Core, in process or across the connector."""

    label = "Thread configuration"
    description = "One thread's configuration: its model, thinking level, title and worktree."
    thread: Annotated[str, *tool_field("Thread name")]


@dataclass(frozen=True, kw_only=True)
class CommsThreadPresentationTool(ReadRequest[NotifiedThreadPresentation]):
    """One thread's published presentation, as the sidebar and session header show it.

    The result is the published NotifiedThreadPresentation, with its notifications and read
    identity: a read answered across a pipe decodes as the declared type, and on 2026-11-10
    declaring the parent made every local Toad read refuse those two fields as unknown."""

    label = "Thread presentation"
    description = "Read one thread's published presentation."
    thread: Annotated[str, *tool_field("Thread name")]


@dataclass(frozen=True)
class QuestionAnswered(ToolResult):
    question_id: QuestionId


@dataclass(frozen=True, kw_only=True)
class CommsAnswerQuestionTool(ToolRequest[QuestionAnswered]):
    """The person answers a question a thread's harness is asking them."""

    label = "Answer question"
    description = (
        "Answer a permission or form a thread is asking you; the first answer wins and"
        " requires a human UI caller."
    )
    question_id: Annotated[QuestionId, *tool_field("The question, as the thread's branch shows it")]
    answer: Annotated[Answer, *tool_field("The chosen option, the filled form, or cancelled")]


@dataclass(frozen=True, kw_only=True)
class CommsThreadBranchTool(ReadRequest[ThreadBranch]):
    """One thread's branch of the conversation tree."""

    label = "Thread branch"
    description = "What one thread heads: the subagents in its turns and its background runs."
    thread: Annotated[str, *tool_field("Thread name")]


@dataclass(frozen=True, kw_only=True)
class CommsThreadRelationshipsTool(ReadRequest[CommsRelationshipSnapshot]):
    """A thread or channel's relationship groups, as its sidebar shows them."""

    label = "Conversation relationships"
    description = "A thread's work relationships, or a channel's recorded senders and frozen recipients."
    owner: Annotated[str, *tool_field("Thread or #channel whose relationships to read")]


@dataclass(frozen=True, kw_only=True)
class CommsUserSendTool(SendsFiles, ToolRequest[MessagePublished]):
    """Local and connector UI input use the existing durable human publication."""

    label = "Send message"
    description = (
        "Send a message typed by the user to a thread or channel; requires a human UI caller."
    )
    target: Annotated[str, *tool_field("Target thread name or channel", WireName("to"))]
    body: Annotated[str, *tool_field("Human input text")]


@dataclass(frozen=True, kw_only=True)
class MessageFileRead:
    """A read of message files names the conversation its caller reads them in; a message
    outside what that reader may read is refused, as its page would be."""

    conversation: Annotated[
        str, *tool_field("The #channel, or the DM's other participant, the messages are in")]
    participant: Annotated[
        str, *tool_field("Participant reading a DM; omit to use the caller")] = ""


@dataclass(frozen=True, kw_only=True)
class CommsMessageFilesTool(MessageFileRead, OptionalRead[MessageFilesRead]):
    """The files a page's messages carry, read beside the page; the page itself never names them.
    A bus older than message files carries none, so its pages list none."""

    label = "Message files"
    description = (
        "List the files these messages carry: name, MIME type, size and SHA-256 for each. "
        "Every message must be in the conversation you may read.")
    messages: Annotated[
        tuple[NamedMessageReference, ...],
        *tool_field("The messages (seq-message_id) whose files to list"),
    ]

    def absent(self) -> MessageFilesRead:
        return MessageFilesRead(files=())


@dataclass(frozen=True, kw_only=True)
class CommsMessageFileTool(MessageFileRead, ReadRequest[MessageFileContent]):
    """One file of one message, with its bytes."""

    label = "Message file"
    description = (
        "Read one file a message carries, with its bytes as base64. The message must be in "
        "the conversation you may read.")
    message: Annotated[
        NamedMessageReference,
        *tool_field("The message (seq-message_id) that carries the file"),
    ]
    position: Annotated[int, *tool_field("The file's position among the message's files, from 0")]


@dataclass(frozen=True, kw_only=True)
class CommsWireRevisionTool(ReadRequest[WireRevision]):
    """What every wire view derives from; an equal revision shows the same thing."""

    label = "Bus revision"
    description = "The bus revision that thread, relationship, and conversation views derive from."


@dataclass(frozen=True, kw_only=True)
class CommsSearchMessagesTool(ReadRequest[MessageSearchResult]):
    """Full-text search across bus messages, optionally scoped to one channel or DM target."""

    label = "Search messages"
    description = (
        "Case-insensitive full-text search across newest-first bus history for a target "
        "('#any' for all conversations, '#channel', or '@thread')."
    )
    query: Annotated[str, *tool_field("Text to search for in message body, sender, or target")]
    target: Annotated[
        str,
        *tool_field("Scope: '#any' for all visible conversations, '#channel', or '@peer'"),
    ] = "#any"
    limit: Annotated[int, *tool_field("Maximum matching messages to return")] = 40
