"""Server-only implementations of sidebar and command tools."""

from __future__ import annotations

from abc import abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar, cast

from pydantic import JsonValue
from python_introspect.nominal.field_codec import FieldCodec

from agent_comms.cli_bridges.history import OfflineHistory
from agent_comms.cli_verbs.archive import ArchiveCliCommand
from agent_comms.cli_verbs.cli_command import PreparedTargetAction, TargetActionCommand
from agent_comms.cli_verbs.cli_commands import (
    ThreadArchivedResult,
    ThreadCreatedResult,
    ThreadStoppedResult,
)
from agent_comms.cli_verbs.cli_inbox import (
    CliInboxCliCommand,
    ThreadExecutionResult,
)
from agent_comms.cli_verbs.cli_result import CliResult, TargetEditResult
from agent_comms.cli_verbs.cli_verb import NamedCliCommand
from agent_comms.cli_verbs.delete_view import DeleteViewCliCommand
from agent_comms.cli_verbs.fork import ForkCliCommand
from agent_comms.cli_verbs.history import HistoryCliCommand
from agent_comms.cli_verbs.native_thread import NativeThreadCliCommand
from agent_comms.cli_verbs.pin_channel import PinChannelCliCommand
from agent_comms.cli_verbs.pin_thread import PinThreadCliCommand
from agent_comms.cli_verbs.queue_restart import QueueRestartCliCommand
from agent_comms.cli_verbs.start import StartCliCommand
from agent_comms.cli_verbs.stop import StopCliCommand
from agent_comms.cli_verbs.threads import ThreadsCliCommand
from agent_comms.comms import Comms
from agent_comms.coordination.tables.refusals import SendRefusal
from agent_comms.coordination.working_memory_annotations import WorkingMemoryAnnotations
from agent_comms.errors import SourceOutsideImport
from agent_comms.execution.imported_session_metadata import ImportedSessionMetadata
from agent_comms.execution.input_origin import HumanInputOrigin
from agent_comms.execution.owner_lifecycle import OwnerStartResult
from agent_comms.execution.restart_queue import QueuedRestart, RestartQueue, RestartQueued
from agent_comms.execution.turn_context import ContextManifest, ContextSourceText, SegmentManifest
from agent_comms.messaging.channel_targets import ChannelTarget, CommandTarget
from agent_comms.messaging.channels import Channel, SavedView, ViewPredicate
from agent_comms.messaging.exporting import WireExportProvenance
from agent_comms.messaging.history_result import HistoryPageResult
from agent_comms.messaging.messages import NoticeRole
from agent_comms.messaging.notification_evidence import AfterRecipient
from agent_comms.messaging.notification_reads import LiveNotificationRead
from agent_comms.messaging.published_message import MessagePublished
from agent_comms.messaging.send_result import (
    CorrectionComplete,
    SendResult,
)
from agent_comms.presentation import ChannelView
from agent_comms.projects.checkout_changes import (
    execute_checkout_action,
    read_checkout_changes,
)
from agent_comms.projects.checkout_changes_wire import (
    CheckoutActionResult,
    CheckoutChanges,
)
from agent_comms.projects.checkouts import Checkout
from agent_comms.projects.work_branches import WorkBranches
from agent_comms.registry.agent_settings import AgentSettings
from agent_comms.registry.agent_settings_wire import (
    AgentSettingsScope,
    ScopedSettingsProjection,
)
from agent_comms.registry.thread_identity import ToolName
from agent_comms.registry.thread_model import UndeclaredModel
from agent_comms.registry.thread_results import (
    ProjectChangeResult,
    RenameThreadResult,
    ThreadImported,
    ThreadTitleResult,
)
from agent_comms.registry.threads import (
    ArchiveOwnerControl,
    ConfigurableThreadCommand,
    ExternalOwnerCommand,
    ForkableThreadCommand,
    NativeOwnerCommand,
    OwnerLifecycleControl,
    StartOwnerControl,
)
from agent_comms.task_attachments.task_sources import Constraint, Decision, Subtask
from agent_comms.team.shadow_watch import ShadowWatch
from agent_comms.team.standing import InstallDue
from agent_comms.transport.asked_questions import AskedQuestions
from agent_comms.transport.bus_context import BusContext
from agent_comms.transport.host_logs import HostLogRead
from agent_comms.transport.native_tools import CommunicationCall
from agent_comms.transport.owner_connection import OwnerConnection
from agent_comms.transport.remote_core import AwaitsWork
from agent_comms.transport.runtime_requests import QueueActionRuntimeRequest
from agent_comms.transport.runtime_server import ServedRuntimeRequest
from agent_comms.transport.serving.owner_launch import HostResources
from agent_comms.transport.tool_caller import HumanCaller, ThreadCaller, ToolCaller
from agent_comms.transport.tool_declaration import NativeRequestTools
from agent_comms.transport.tool_request import (
    ChannelsNativeTool,
    GoalsArea,
    HostArea,
    HostNativeTool,
    HostReadTool,
    HumanToolRequest,
    LiveOwnerTool,
    MessagesArea,
    NativeReadTool,
    NativeToolRequest,
    ObservedToolRequest,
    PublishingToolRequest,
    ScreenCoreRead,
    ScreenHumanToolRequest,
    ScreensArea,
    ShortListedReadTool,
    ThreadContextAction,
    ThreadReadTool,
    ThreadsArea,
    ThreadsNativeTool,
    ThreadsThreadTool,
    ThreadToolRequest,
    WorkReadTool,
)
from agent_comms.transport.tool_result import ToolResult
from agent_comms.transport.tools import channels
from agent_comms.transport.tools.checkout_tools import (
    CommsCheckoutActionTool,
    CommsCheckoutChangesTool,
)
from agent_comms.transport.tools.commands import (
    AuthoredTaskRequest,
    AvailableTool,
    ChannelListing,
    CollaborationEdited,
    CollaborationList,
    CommsArchiveTool,
    CommsCancelRestartTool,
    CommsCliInboxTool,
    CommsCollaborationsTool,
    CommsCollaborationTool,
    CommsConstraintTool,
    CommsDecisionTool,
    CommsDeleteViewTool,
    CommsDiscoverTool,
    CommsForkTool,
    CommsHistoryTool,
    CommsHostLogTool,
    CommsInstallTool,
    CommsMessageOutcomesTool,
    CommsNativeThreadTool,
    CommsPinChannelTool,
    CommsPinThreadTool,
    CommsQueueRestartTool,
    CommsRenameSelfTool,
    CommsResourcesTool,
    CommsRestartQueueTool,
    CommsSendRefusalsTool,
    CommsSetChannelMetadataTool,
    CommsSetOwnThreadTitleTool,
    CommsSetProjectTool,
    CommsSetThreadTitleTool,
    CommsSetViewTool,
    CommsStartTool,
    CommsStopTool,
    CommsSubtaskTool,
    CommsTagsTool,
    CommsThreadTagsTool,
    CommsWorkBranchesTool,
    InstallLaunches,
    MessageOutcomes,
    ProjectSet,
    SendRefusalsRead,
    TagList,
    TaskPublished,
    ThreadTags,
    ToolsSelected,
    VisibleCollaborator,
    WorkBranchList,
)
from agent_comms.transport.tools.model_tools import (
    CommsModelTool,
    ModelChanged,
)
from agent_comms.transport.tools.settings_tools import CommsSetAgentSettingsTool
from agent_comms.transport.tools.sidebar import (
    ChannelOrderSet,
    CommsAnswerQuestionTool,
    CommsCaptureHumanInputTool,
    CommsContextInspectionTool,
    CommsExportWireTool,
    CommsImportedSourceTool,
    CommsImportThreadTool,
    CommsMarkPageReadTool,
    CommsMarkThreadViewReadTool,
    CommsMoveThreadProjectTool,
    CommsOwnerRequestTool,
    CommsPrepareTargetActionTool,
    CommsQueueActionTool,
    CommsRenameManagedThreadTool,
    CommsSavedSegmentTool,
    CommsSavedSourceTool,
    CommsSetRelationshipOrderTool,
    CommsShadowTool,
    CommsSortChannelsTool,
    CommsSortChannelTool,
    CommsTargetActionsTool,
    CommsTargetEditTool,
    CommsThreadsTool,
    CommsUserSendTool,
    ContextInspectionRead,
    OwnerAnswered,
    PageMarked,
    QuestionAnswered,
    QueueActionApplied,
    RelationshipOrdered,
    SavedManifestRequest,
    ShadowToggled,
    TargetActionsRead,
    ThreadListing,
    ThreadViewMarked,
)
from agent_comms.working_memory.working_memory_labels import JevClassifier
from agent_comms_hooks import ToolRefusedError


@dataclass(frozen=True)
class RestartAttempts(ToolResult):
    restarts: tuple[QueuedRestart, ...]


@dataclass(frozen=True)
class RestartsCancelled(ToolResult):
    cancelled: tuple[QueuedRestart, ...]


def _tag_names(value: str) -> tuple[str, ...]:
    return tuple(dict.fromkeys(tag for part in value.split(",") if (tag := part.strip())))


class ServedCommsDiscoverTool(HostReadTool, CommsDiscoverTool):
    """Serving CommsDiscoverTool."""

    @classmethod
    def loads_tools(cls) -> bool:
        return True

    @classmethod
    def offered_to(cls, grant: ToolCaller) -> bool:
        """It loads tools into a native harness for one turn; a connector's client has its
        own list and nothing for this to load into."""
        return False

    native_call = CommunicationCall

    def apply(self, comms: Comms, caller: ToolCaller) -> ToolsSelected:
        return ToolsSelected(
            tuple(
                AvailableTool(ToolName(tool.declared_name), tool.label, tool.description)
                for tool in self.selection.selected(
                    NativeRequestTools.members_with(NativeRequestTools)
                )
            )
        )


@dataclass(frozen=True, kw_only=True)
class ServedCommsExportWireTool(
    ScreensArea,
    ObservedToolRequest[ToolCaller, WireExportProvenance],
    HumanToolRequest[WireExportProvenance],
    CommsExportWireTool,
):
    """Serving CommsExportWireTool. ObservedToolRequest is itself a dataclass, so this member
    is one too: otherwise its fields would hide the declaration's."""

    def answered(self, comms: Comms) -> WireExportProvenance:
        return comms.views.export_wire(
            self.destination,
            format=self.format,
            scope=self.scope,
            limit=self.limit,
            observer=self.observer,
        )


class ThreadScreenAction[Result: ToolResult = ToolResult](
    ScreenHumanToolRequest[Result], declared_name=None,
):
    """Human-only screen mutation on thread lifecycle, naming, and relationships."""


class ConversationScreenAction[Result: ToolResult = ToolResult](
    ScreenHumanToolRequest[Result], declared_name=None,
):
    """Human-only screen mutation on conversation reads, inputs, and queues."""


class ChannelMetadataNativeTool(ChannelsNativeTool, declared_name=None):
    """Channel-area native tool mutating pin, sort order, or channel metadata."""


class ServedCommsImportThreadTool(
    ThreadScreenAction[ThreadImported], CommsImportThreadTool
):
    """Serving CommsImportThreadTool."""

    def answered(self, comms: Comms) -> ThreadImported:
        return comms.threads.import_thread(
            OfflineHistory.stored(self.harness, self.source, self.session),
            name=self.name,
            worktree=self.worktree,
        )


class ServedCommsContextInspectionTool(
    ScreenCoreRead[ContextInspectionRead], CommsContextInspectionTool
):
    """Serving CommsContextInspectionTool."""

    def apply(self, comms: Comms, caller: ToolCaller) -> ContextInspectionRead:
        entry = comms.registry.entry(self.owner).entry
        thread = entry.thread
        page = comms.contexts.page(
            self.owner, comms.registry, cursor=self.cursor, previous=self.previous
        )
        annotations = WorkingMemoryAnnotations.for_context(
            comms.registry.store.coordinator_reader,
            tuple(resource.value for resource in page.resources),
            JevClassifier.version(),
        )
        return ContextInspectionRead(
            comms.root,
            entry,
            page,
            thread.runtime.session_observation(comms.root, thread),
            annotations,
            ImportedSessionMetadata.sources_for_owner(comms.registry, thread),
        )


class ServedCommsImportedSourceTool(
    ScreenCoreRead[ContextSourceText], CommsImportedSourceTool
):
    """Serving CommsImportedSourceTool."""

    def apply(self, comms: Comms, caller: ToolCaller) -> ContextSourceText:
        if self.source not in ImportedSessionMetadata.sources_for_owner(comms.registry, self.owner):
            raise SourceOutsideImport("Source is outside the original imported snapshot")
        return ContextSourceText(self.source.public_description(), self.source.public_text(comms))


class SavedManifestRead[R: ToolResult = ToolResult](
    ScreenCoreRead[R], SavedManifestRequest[R], declared_name=None,
):
    """Serving a read of one retained context manifest of a stopped thread."""

    def manifest(self, comms: Comms) -> ContextManifest:
        return self.reference.read(comms.contexts, self.owner, comms.registry)


class ServedCommsSavedSourceTool(
    SavedManifestRead[ContextSourceText], CommsSavedSourceTool
):
    """Serving CommsSavedSourceTool."""

    def apply(self, comms: Comms, caller: ToolCaller) -> ContextSourceText:
        return self.manifest(comms).public_source_text(comms, self.position, self.source)


class ServedCommsSavedSegmentTool(
    SavedManifestRead[SegmentManifest], CommsSavedSegmentTool
):
    """Serving CommsSavedSegmentTool."""

    def apply(self, comms: Comms, caller: ToolCaller) -> SegmentManifest:
        return self.manifest(comms).selected_segment(self.position, self.contributors)


class ServedCommsOwnerRequestTool(
    ConversationScreenAction[OwnerAnswered], CommsOwnerRequestTool
):
    """Serving CommsOwnerRequestTool."""

    def answered(self, comms: Comms) -> OwnerAnswered:
        snapshot = comms.registry.snapshot()
        thread = snapshot.require(self.owner.name)
        if thread.incarnation != self.owner:
            raise ValueError("Selected thread incarnation changed")
        binding = thread.answering_binding(thread.owner_binding(snapshot))
        return OwnerAnswered(FieldCodec.decode(JsonValue, binding.answer(self, comms, thread)))

    def answer_unowned(self, comms: Comms, thread) -> object:
        return OwnerConnection.exchange_at(comms.root, thread, self.request)

    def answer_native(self, comms: Comms, thread) -> object:
        return OwnerConnection.exchange_at(comms.root, thread, self.request)

    def answer_held(self, comms: Comms, thread) -> object:
        return ServedRuntimeRequest.serving(self.request).held_by_bus(comms, thread)


class ServedCommsMoveThreadProjectTool(
    ThreadScreenAction[ProjectChangeResult], CommsMoveThreadProjectTool
):
    """Serving CommsMoveThreadProjectTool."""

    def answered(self, comms: Comms) -> ProjectChangeResult:
        return comms.threads.set_project(self.owner, self.path)


class ServedCommsRenameManagedThreadTool(
    ThreadScreenAction[RenameThreadResult], CommsRenameManagedThreadTool
):
    """Serving CommsRenameManagedThreadTool."""

    def answered(self, comms: Comms) -> RenameThreadResult:
        return comms.threads.rename_managed_thread(self.thread, self.display_name, owner=self.owner)


class ServedCommsSetThreadTitleTool(
    ThreadScreenAction[ThreadTitleResult], CommsSetThreadTitleTool
):
    """Serving CommsSetThreadTitleTool."""

    def answered(self, comms: Comms) -> ThreadTitleResult:
        return comms.threads.set_managed_title(self.thread, self.title, owner=self.owner)


class ServedCommsCaptureHumanInputTool(
    ConversationScreenAction[HumanInputOrigin], CommsCaptureHumanInputTool
):
    """Serving CommsCaptureHumanInputTool."""

    def answered(self, comms: Comms) -> HumanInputOrigin:
        return HumanInputOrigin.capture(comms, self.claimed_identity)


class ServedCommsQueueActionTool(
    ConversationScreenAction[QueueActionApplied], CommsQueueActionTool
):
    """Serving CommsQueueActionTool."""

    def answered(self, comms: Comms) -> QueueActionApplied:
        original = comms.registry.snapshot().born(self.lookup)
        QueueActionRuntimeRequest.serving(self.action).at_owner(comms.root, original)
        return QueueActionApplied(original.name)


class ServedCommsMarkPageReadTool(ConversationScreenAction[PageMarked], CommsMarkPageReadTool):
    """Serving CommsMarkPageReadTool."""

    def answered(self, comms: Comms) -> PageMarked:
        comms.views.mark_page_read(self.page, worktree=self.worktree)
        return PageMarked(len(self.page.messages))


class ServedCommsAnswerQuestionTool(
    ScreenHumanToolRequest[QuestionAnswered], CommsAnswerQuestionTool
):
    """Serving CommsAnswerQuestionTool."""

    def answered(self, comms: Comms) -> QuestionAnswered:
        AskedQuestions(comms).answer(self.question_id, self.answer)
        return QuestionAnswered(self.question_id)


class ServedCommsSetRelationshipOrderTool(
    ThreadScreenAction[RelationshipOrdered], CommsSetRelationshipOrderTool
):
    """Serving CommsSetRelationshipOrderTool."""

    def answered(self, comms: Comms) -> RelationshipOrdered:
        return RelationshipOrdered(comms.relationships.set_order(self.owner, self.group, self.order))


class ServedCommsTargetActionsTool(
    ScreenCoreRead[TargetActionsRead], CommsTargetActionsTool
):
    """Serving CommsTargetActionsTool."""

    def apply(self, comms: Comms, caller: ToolCaller) -> TargetActionsRead:
        return TargetActionsRead(
            TargetActionCommand.target_catalog(
                comms,
                TargetActionCommand.selected_targets(self.targets),
                self.channel,
                project=self.project,
            )
        )


class ServedCommsPrepareTargetActionTool(
    ScreenCoreRead[PreparedTargetAction],
    CommsPrepareTargetActionTool,
    AwaitsWork,
):
    """Serving CommsPrepareTargetActionTool."""

    def apply(self, comms: Comms, caller: ToolCaller) -> PreparedTargetAction:
        return self.run_awaited(self.action.prepared(comms.configuration_catalogs))


class ServedCommsTargetEditTool(
    ScreenHumanToolRequest[TargetEditResult | Channel], CommsTargetEditTool
):
    """Serving CommsTargetEditTool."""

    def answered(self, comms: Comms) -> TargetEditResult | Channel:
        """The human check admitted this request, so the edit acts as the owner, as Toad's
        own CoreAccess does."""
        return self.edit.apply_as(HumanCaller(), comms)


class ServedCommsSetAgentSettingsTool(
    ScreenHumanToolRequest[ScopedSettingsProjection], CommsSetAgentSettingsTool
):
    """Serving CommsSetAgentSettingsTool."""

    def answered(self, comms: Comms) -> ScopedSettingsProjection:
        scope = AgentSettingsScope.parse(self.scope)
        projection = AgentSettings.at(comms.root).update_scope(
            scope, self.values, channel=self.channel
        )
        return projection


class ServedCommsCheckoutChangesTool(
    ScreenCoreRead[CheckoutChanges], CommsCheckoutChangesTool
):
    """Serving CommsCheckoutChangesTool."""

    def apply(self, comms: Comms, caller: ToolCaller) -> CheckoutChanges:
        del comms, caller
        return read_checkout_changes(
            Path(self.checkout), scope=self.scope, file_path=self.file_path
        )


class ServedCommsCheckoutActionTool(
    ScreenHumanToolRequest[CheckoutActionResult], CommsCheckoutActionTool
):
    """Serving CommsCheckoutActionTool."""

    def answered(self, comms: Comms) -> CheckoutActionResult:
        return execute_checkout_action(comms, Path(self.checkout), self.action)


class ServedCommsPinChannelTool(ChannelMetadataNativeTool, CommsPinChannelTool):
    """Serving CommsPinChannelTool."""

    def apply(self, comms: Comms, caller: ToolCaller) -> Channel:
        return PinChannelCliCommand(name=self.name, pinned=self.pinned).apply(comms)


class ServedCommsPinThreadTool(ChannelMetadataNativeTool, CommsPinThreadTool):
    """Serving CommsPinThreadTool."""

    def apply(self, comms: Comms, caller: ToolCaller) -> ChannelView:
        PinThreadCliCommand(channel=self.channel, name=self.name, pinned=self.pinned).apply(comms)
        return comms.views.channel_view(ChannelTarget.normalize_name(self.channel))


class ServedCommsModelTool(
    ThreadsArea, ConfigurableThreadCommand, NativeToolRequest, CommsModelTool
):
    """Serving CommsModelTool."""

    def apply(self, comms: Comms, caller: ToolCaller) -> ModelChanged:
        """Change this thread's model or switch execution mode for future turns."""
        thread_name = self.thread.name(caller)
        threads = comms.threads.for_model_owner(self.owner)
        original = comms.registry.snapshot().require_owner_identity(thread_name, self.owner)
        thread = self.model.apply_for(caller, threads, original, self)
        return ModelChanged(
            thread=thread.name,
            model=thread.catalog_model(UndeclaredModel()),
            thinking_level=thread.thinking_level,
            service_tier=thread.service_tier,
            forked_from=original.name if thread.name != original.name else "",
        )


class ServedCommsSortChannelsTool(ChannelMetadataNativeTool, CommsSortChannelsTool):
    """Serving CommsSortChannelsTool."""

    def apply(self, comms: Comms, caller: ToolCaller) -> ChannelOrderSet:
        return ChannelOrderSet(comms.channels.set_channel_order(self.order))


class ServedCommsTagsTool(ChannelsNativeTool, CommsTagsTool):
    """Serving CommsTagsTool."""

    def apply(self, comms: Comms, caller: ToolCaller) -> TagList:
        tags = self.edit.apply(comms.channels)
        return TagList(tuple(sorted(tags)))


class ServedCommsThreadTagsTool(ThreadsNativeTool, CommsThreadTagsTool):
    """Serving CommsThreadTagsTool."""

    def apply(self, comms: Comms, caller: ToolCaller) -> ThreadTags:
        thread = comms.channels.update_tags(
            caller.subject(self.thread),
            add=frozenset(_tag_names(self.add)),
            remove=frozenset(_tag_names(self.remove)),
        )
        return ThreadTags(thread.name, tuple(sorted(thread.tags)))


class ServedCommsSetChannelMetadataTool(
    ChannelMetadataNativeTool, CommsSetChannelMetadataTool
):
    """Serving CommsSetChannelMetadataTool."""

    def apply(self, comms: Comms, caller: ToolCaller) -> Channel:
        parent = self.parent.strip() or None
        return comms.channels.set_channel_metadata(
            self.name, parent=parent, archived=self.archived
        )


class ServedCommsSetViewTool(ChannelsNativeTool, CommsSetViewTool):
    """Serving CommsSetViewTool."""

    def apply(self, comms: Comms, caller: ToolCaller) -> SavedView:
        return comms.channels.set_saved_view(
            self.kind(self.name, ViewPredicate(self.match, _tag_names(self.tags)))
        )


class ServedCommsDeleteViewTool(ChannelsNativeTool, CommsDeleteViewTool):
    """Serving CommsDeleteViewTool."""

    def apply(self, comms: Comms, caller: ToolCaller) -> ChannelListing:
        DeleteViewCliCommand(name=self.name).apply(comms)
        return channels.CommsChannelsTool().apply(comms, caller)


class ServedCommsSortChannelTool(ChannelMetadataNativeTool, CommsSortChannelTool):
    """Serving CommsSortChannelTool."""

    def apply(self, comms: Comms, caller: ToolCaller) -> Channel:
        return comms.channels.set_channel_sort(self.name, self.order)


class ServedCommsSetProjectTool(ThreadsThreadTool, CommsSetProjectTool):
    """Serving CommsSetProjectTool."""

    def apply(self, comms: Comms, caller: ThreadCaller) -> ProjectSet:
        result = comms.threads.set_project(caller.identity(comms), self.path)
        return ProjectSet(
            previous=result.previous,
            current=result.current,
            changed=result.changed,
            thread=result.thread,
            instruction=(
                (
                    "Project saved. End this turn now; the runtime automatically resumes this same "
                    "conversation in the new project with refreshed tools and context."
                )
                if result.changed
                else "This is already your project directory."
            ),
        )


class ServedCommsThreadsTool(ThreadsArea, ShortListedReadTool, CommsThreadsTool):
    """Serving CommsThreadsTool."""

    def apply(self, comms: Comms, caller: ToolCaller) -> ThreadListing:
        threads = ThreadsCliCommand(active_only=self.active_only).apply(comms)
        return caller.listing(comms, threads.threads)


class ServedCommsMessageOutcomesTool(MessagesArea, NativeReadTool, CommsMessageOutcomesTool):
    """Serving CommsMessageOutcomesTool."""

    def apply(self, comms: Comms, caller: ToolCaller) -> MessageOutcomes:
        source, = comms.bus.bus.deliveries_for_references((self.reference,))
        if not caller.outcome_viewer(comms.registry).sees(source):
            raise ToolRefusedError(f"Message {source.message.seq} is not readable by this caller.")
        window = LiveNotificationRead(
            (self.reference,), after=self.after, limit=self.limit
        ).apply(comms, caller)
        page = window.outcomes.get((source.message.seq, source.message.message_id), ())
        return MessageOutcomes(
            source.message,
            page,
            window.remaining(self.reference),
            AfterRecipient(page[-1].recipient_identity) if page else self.after,
        )


class ServedCommsResourcesTool(HostArea, ThreadReadTool, CommsResourcesTool):
    """Serving CommsResourcesTool."""

    def apply(self, comms: Comms, caller: ToolCaller) -> ToolResult:
        return HostResources.read(comms.root, comms.registry.require(caller.subject(self.thread)))


class ServedCommsHostLogTool(HostReadTool, CommsHostLogTool):
    """Serving CommsHostLogTool."""

    def apply(self, comms: Comms, caller: ToolCaller) -> HostLogRead:
        if not 1 <= self.lines <= self.longest:
            raise ValueError(f"lines must be from 1 to {self.longest}, not {self.lines}")
        return HostLogRead(self.source.read(comms.root, self.lines))


class ServedCommsWorkBranchesTool(WorkReadTool, CommsWorkBranchesTool):
    """Serving CommsWorkBranchesTool."""

    def apply(self, comms: Comms, caller: ToolCaller) -> WorkBranchList:
        branches = WorkBranches(Path(self.checkout)).read(comms.registry.snapshot())
        return WorkBranchList(
            tuple(branch for branch in branches if not (self.unlinked_only and branch.linked))
        )


class ServedCommsCollaborationTool(ThreadsThreadTool, CommsCollaborationTool):
    """Serving CommsCollaborationTool."""

    def apply(self, comms: Comms, caller: ThreadCaller) -> CollaborationEdited:
        return CollaborationEdited(
            comms.relationships.edit(caller.name, self.action, self.peer, self.note)
        )


class ServedCommsCollaborationsTool(ThreadsArea, ThreadReadTool, CommsCollaborationsTool):
    """Serving CommsCollaborationsTool."""

    def apply(self, comms: Comms, caller: ToolCaller) -> CollaborationList:
        contacts = comms.relationships.contacts(caller.subject(self.thread))
        visible = (
            tuple(
                VisibleCollaborator(
                    entry.target,
                    entry.available,
                    entry.sources,
                    entry.detail,
                    entry.goal_contacts,
                )
                for entry in contacts.visible
            )
            if any(entry.goal_contacts for entry in contacts.visible)
            else ()
        )
        return CollaborationList(contacts.explicit, visible, contacts.diagnostics)


class ServedCommsShadowTool(ThreadsNativeTool, CommsShadowTool):
    """Serving CommsShadowTool for both agent threads and human UI callers."""

    def apply(self, comms: Comms, caller: ToolCaller) -> ShadowToggled:
        watcher = caller.subject(self.watcher)
        observer = comms.registry.require(watcher)
        references = self.case.references()
        if references:
            visible = comms.bus.bus.conversation(
                observer.incarnation.require_recorded().lookup,
                sequences=tuple(reference.seq for reference in references), limit=len(references),
            )
            allowed = {row.message.reference for row in visible}
            hidden = tuple(reference for reference in references if reference not in allowed)
            if hidden:
                raise ValueError("These original messages are outside the watcher's conversation: "
                                 + ", ".join(str(reference) for reference in hidden))
        relation = comms.relationships.set_shadow(
            watcher,
            self.target,
            self.enabled,
            tool_call_threshold=self.tool_call_threshold,
            case=self.case,
        )
        if relation is not None:
            ShadowWatch().baseline_pair(comms, relation)
        active = comms.relationships.shadows(watcher=watcher)
        resolved_target = relation.target if relation is not None else comms.registry.canonical_name(self.target)
        return ShadowToggled(
            watcher=watcher,
            target=resolved_target,
            enabled=self.enabled,
            shadow=relation,
            active_shadows=active,
        )


class ServedCommsRenameSelfTool(ThreadsThreadTool, CommsRenameSelfTool):
    """Serving CommsRenameSelfTool."""

    def apply(self, comms: Comms, caller: ThreadCaller) -> RenameThreadResult:
        return comms.threads.rename_self(self.display_name, caller=caller)


class ServedCommsSetOwnThreadTitleTool(ThreadsThreadTool, CommsSetOwnThreadTitleTool):
    """Serving CommsSetOwnThreadTitleTool."""

    def apply(self, comms: Comms, caller: ThreadCaller) -> ThreadTitleResult:
        return comms.threads.set_own_title(self.title, caller=caller)


class ServedCommsSendRefusalsTool(MessagesArea, NativeReadTool, CommsSendRefusalsTool):
    """Serving CommsSendRefusalsTool."""

    def apply(self, comms: Comms, caller: ToolCaller) -> SendRefusalsRead:
        return SendRefusalsRead(
            SendRefusal.recent(
                comms.root, sender=self.sender, target=self.target, limit=self.limit
            )
        )


class ServedCommsUserSendTool(
    ScreensArea, PublishingToolRequest[ToolCaller, MessagePublished], CommsUserSendTool
):
    """Serving CommsUserSendTool."""

    def publish(self, comms: Comms, caller: ToolCaller) -> MessagePublished:
        caller.require_human()
        message = comms.messaging.send_user_message(
            CommandTarget.named(self.target),
            self.body,
            worktree=Checkout(comms.root),
            files=self.files,
        )
        return MessagePublished.from_send(SendResult(message, CorrectionComplete()))


class ServedCommsMarkThreadViewReadTool(
    ConversationScreenAction[ThreadViewMarked], CommsMarkThreadViewReadTool
):
    """Serving CommsMarkThreadViewReadTool."""

    def answered(self, comms: Comms) -> ThreadViewMarked:
        comms.views.mark_thread_view_read(
            self.thread, worktree=Checkout(comms.root), through=self.through
        )
        return ThreadViewMarked(self.thread)


class CommsAuthoredTaskTool(
    GoalsArea,
    ThreadToolRequest,
    PublishingToolRequest[ThreadCaller, TaskPublished],
    AuthoredTaskRequest,
    declared_name=None,
):
    """One original authorized publication path for authored task declarations."""

    @abstractmethod
    def declaration(self, owner): ...

    @abstractmethod
    def original_body(self, declaration): ...

    def publish(self, comms: Comms, caller: ThreadCaller) -> TaskPublished:
        owner = comms.registry.require(caller.name)
        declaration = self.declaration(owner)
        result = comms.messaging.send(
            owner.name,
            self.target,
            self.original_body(declaration),
            role=NoticeRole(),
            task=declaration,
        )
        return TaskPublished(result.message.reference, result.message.task, result.correction)


class ServedCommsDecisionTool(CommsAuthoredTaskTool, CommsDecisionTool):
    """Serving CommsDecisionTool."""

    def declaration(self, owner):
        return Decision.from_claim(
            owner, self.scope, self.change, chosen=self.chosen, rejected=self.rejected
        )

    def original_body(self, declaration):
        return declaration.text


class ServedCommsConstraintTool(CommsAuthoredTaskTool, CommsConstraintTool):
    """Serving CommsConstraintTool."""

    def declaration(self, owner):
        return Constraint.from_claim(owner, self.scope, self.change)

    def original_body(self, declaration):
        if not self.text.strip():
            raise ToolRefusedError("An authored constraint requires exact nonempty wording")
        return self.text


class ServedCommsSubtaskTool(CommsAuthoredTaskTool, CommsSubtaskTool):
    """Serving CommsSubtaskTool."""

    def declaration(self, owner):
        if not self.text.strip():
            raise ToolRefusedError("A subtask observation requires its exact description")
        return Subtask.from_claim(owner, self.scope, self.change, completed=self.completed)

    def original_body(self, declaration):
        return self.text


class ServedCommsHistoryTool(MessagesArea, ShortListedReadTool, CommsHistoryTool):
    """Serving CommsHistoryTool."""

    def apply(self, comms: Comms, caller: ToolCaller) -> HistoryPageResult:
        target = CommandTarget.named(self.peer)
        return HistoryCliCommand(
            target=target.canonical_name(lambda name: comms.registry.require(name).name),
            me=caller.history_viewer(self.participant),
            limit=self.limit,
            before=self.before,
            sender=self.sender,
        ).apply(comms)


def _recorded_incarnation(comms: Comms, name: str):
    return comms.registry.require(name).incarnation.require_recorded()


class ServedCommsRestartQueueTool(HostReadTool, CommsRestartQueueTool):
    """Serving CommsRestartQueueTool."""

    def apply(self, comms: Comms, caller: ToolCaller) -> RestartAttempts:
        return RestartAttempts(tuple(RestartQueue(comms.root).history(_recorded_incarnation(comms, self.name))))


class ServedCommsCancelRestartTool(HostNativeTool, CommsCancelRestartTool):
    """Serving CommsCancelRestartTool."""

    def apply(self, comms: Comms, caller: ToolCaller) -> RestartsCancelled:
        return RestartsCancelled(tuple(RestartQueue(comms.root).cancel(_recorded_incarnation(comms, self.name))))


class ServedCommsForkTool(
    ThreadsArea, LiveOwnerTool, ForkableThreadCommand, CommsForkTool
):
    """Serving CommsForkTool."""

    action_label = "Fork from this thread"

    def apply(self, comms: Comms, caller: ToolCaller) -> ThreadCreatedResult:
        parent = comms.registry.require(self.parent)
        return ForkCliCommand(
            name=self.name,
            parent=parent.name,
            task=self.task,
            project=parent.worktree,
            model=parent.catalog_model(UndeclaredModel()),
            thinking_level=parent.thinking_level,
            tags=self.tags,
        ).apply(comms)


class ServedCommsInstallTool(HostNativeTool, CommsInstallTool):
    """Serving CommsInstallTool."""

    def apply(self, comms: Comms, caller: ToolCaller) -> InstallLaunches:
        return InstallLaunches(InstallDue.launch_due(comms))


class NamedCliCommandTool[Answer: CliResult]:
    """Served tool delegating directly to a single named CLI command."""

    name: str
    cli_command: ClassVar[type[NamedCliCommand[CliResult]]]

    def apply(self, comms: BusContext, caller: ToolCaller) -> Answer:
        return cast(Answer, self.cli_command(name=self.name).apply(cast(Comms, comms)))


class NativeOwnerLifecycleControl(NativeOwnerCommand, OwnerLifecycleControl):
    """Owner lifecycle control routed through a native owner command."""

    __slots__ = ()


class ServedCommsStopTool(NamedCliCommandTool[ThreadStoppedResult], ThreadsArea, NativeOwnerLifecycleControl, ThreadContextAction, CommsStopTool):
    """Serving CommsStopTool."""
    action_label = "Stop process"
    cli_command = StopCliCommand


class ServedCommsCliInboxTool(NamedCliCommandTool[ThreadExecutionResult], ThreadsArea, NativeOwnerLifecycleControl, NativeToolRequest, CommsCliInboxTool):
    """Serving CommsCliInboxTool."""
    cli_command = CliInboxCliCommand


class ServedCommsNativeThreadTool(NamedCliCommandTool[ThreadExecutionResult], ThreadsArea, ExternalOwnerCommand, OwnerLifecycleControl, NativeToolRequest, CommsNativeThreadTool):
    """Serving CommsNativeThreadTool."""
    cli_command = NativeThreadCliCommand


class ServedCommsStartTool(NamedCliCommandTool[OwnerStartResult], ThreadsArea, LiveOwnerTool, NativeOwnerCommand, StartOwnerControl, CommsStartTool):
    """Serving CommsStartTool."""
    action_label = "Start thread"
    cli_command = StartCliCommand


class ServedCommsQueueRestartTool(NamedCliCommandTool[RestartQueued], HostArea, LiveOwnerTool, NativeOwnerLifecycleControl, CommsQueueRestartTool):
    """Serving CommsQueueRestartTool."""
    action_label = "Queue idle restart"
    cli_command = QueueRestartCliCommand


class ServedCommsArchiveTool(NamedCliCommandTool[ThreadArchivedResult], ThreadsArea, ArchiveOwnerControl, ThreadContextAction, CommsArchiveTool):
    """Serving CommsArchiveTool."""
    action_label = "Archive stopped thread"
    cli_command = ArchiveCliCommand


from agent_comms.execution.input_key import BackgroundInputKey
from agent_comms.planning.goal_waits import AwaitingTaskWaitReadiness, RecordedGoalWait
from agent_comms.registry.threads import NativeThread as _WaitNativeThread
from agent_comms.transport.background_runs import BackgroundRunStore
from agent_comms.transport.tool_caller import ThreadCaller as _WaitThreadCaller
from agent_comms.transport.tool_request import GoalsArea, ThreadToolRequest
from agent_comms.transport.tools.goals import GoalProgress as _WaitGoalProgress
from agent_comms.transport.tools.task_goals import CommsWaitForTaskTool


@dataclass(frozen=True, kw_only=True)
class ServedCommsWaitForTaskTool(
    GoalsArea, ThreadToolRequest[_WaitGoalProgress, Comms], CommsWaitForTaskTool,
):
    def apply(self, comms: Comms, caller: _WaitThreadCaller) -> _WaitGoalProgress:
        caller.require_goal_owner()
        snapshot = comms.registry.snapshot()
        owner = snapshot.require_member(caller.name, _WaitNativeThread)
        owner.goal.require().require_id(self.goal_id).require_active()
        task = BackgroundInputKey(run_id=str(self.run_id))
        after_seq = comms.bus.bus.revision()
        runs = BackgroundRunStore.of(comms)
        with comms.registry.store.editing() as edit:
            (current,) = edit.original.snapshot.threads_for(owner.incarnation.require_recorded())
            goal = current.goal.require().require_id(self.goal_id).require_active()
            run = runs.run(task.run_id).require_present()
            if run.thread != current.incarnation or run.run_id != task.run_id:
                raise ValueError("Select only this thread incarnation's original retained task")
            run.require_native_goal_wait()
            original = comms.goals.dispositions.lookup(task)
            if original.stored_items():
                raise ValueError(
                    f"Task {run.run_id} already has original input {task}; "
                    "inspect its saved result without replaying it."
                )
            comms.goals.waits.record(
                RecordedGoalWait.capture(
                    goal,
                    current,
                    after_seq,
                    readiness=AwaitingTaskWaitReadiness(task),
                )
            )
        snapshot = comms.registry.snapshot()
        owner = snapshot.require_member(caller.name, _WaitNativeThread)
        owner.goal.require().require_id(self.goal_id).require_active()
        return _WaitGoalProgress.from_snapshot(
            comms.goals.snapshot_for(
                owner,
                snapshot,
                comms.goals.waits.resolve,
            )
        )
