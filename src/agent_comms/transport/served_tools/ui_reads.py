from agent_comms.transport.tool_request import BusContext
"""Fast-path server-side UI read tool implementations, loaded without CLI write verbs or order/runtime stacks."""

from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path
from functools import partial
from pathlib import Path

from agent_comms.comms import Comms
from agent_comms.coordination.work import CoordinationWork
from agent_comms.execution.acp_extension import (
    CoordinationChangedUpdate,
    GoalSnapshotReply,
    TurnChangedUpdate,
    UpdateMetadata,
)
from agent_comms.execution.input_attempt import UNOBSERVED_DELIVERY_SCOPE
from agent_comms.execution.input_disposition import DeliveryOverview
from agent_comms.messaging.bus_identity import BusIdentityStore
from agent_comms.messaging.bus_read import CapturesTranscriptPage
from agent_comms.messaging.channel_targets import CommandTarget
from agent_comms.messaging.channels import Channel
from agent_comms.messaging.display_references import ReferenceNames
from agent_comms.messaging.historical_views import ChannelHistory, DMHistory, HistoryView
from agent_comms.messaging.historical_wire import (
    ConversationRevision,
    ConversationSnapshot,
    UnobservedConversation,
)
from agent_comms.messaging.message_files import MessageFileContent, MessageFilesRead
from agent_comms.messaging.message_page import MessagePage, PageBounds
from agent_comms.messaging.message_reference import MessageReference
from agent_comms.messaging.message_search_wire import MessageSearchHit, MessageSearchResult
from agent_comms.messaging.page_traversal import (
    LatestSequence,
    LiveCursor,
    NewestCursor,
    OlderTraversal,
)
from agent_comms.messaging.read_basis import ReadAuthority
from agent_comms.presentation import WireRevision
from agent_comms.registry.agent_settings import AgentSettings
from agent_comms.registry.agent_settings_wire import (
    AgentSettingsScope,
    ModelSetting,
    ScopedSettingsProjection,
)
from agent_comms.registry.registry_document import (
    ProjectThreadSelection,
    RegistrySlice,
    RegistrySnapshot,
)
from agent_comms.registry.relationships import CommsRelationshipSnapshot
from agent_comms.registry.thread_identity import ThreadIncarnation
from agent_comms.transcript.transcript_wire import NotifiedThreadPresentation
from agent_comms.transcript.transcripts import TranscriptRead
from agent_comms.transport.asked_questions import AskedQuestions
from agent_comms.transport.background_runs import BackgroundRunStore
from agent_comms.transport.runtime_server import AttachedRuntimeRequestContext
from agent_comms.transport.serving.owned_read import OwnedRead, OwnerLiveRead
from agent_comms.transport.tool_caller import ToolCaller
from agent_comms.transport.tool_request import (
    ChannelsArea,
    CoreRead,
    GoalsArea,
    MessagesArea,
    NativeToolRequest,
    ScreenCoreRead,
    ShortListed,
    ThreadReadTool,
    ThreadsArea,
)
from agent_comms.transport.tool_result import ToolResult
from typing import cast
from agent_comms.execution.agent_backend import AgentBackend
from agent_comms.execution.config_options import ModelConfigOption
from agent_comms.execution.pi_vocabulary import ServiceTier, ThinkingChoice
from agent_comms.registry.thread_model import CatalogSelection, ThreadModel
from agent_comms.transport.tools.model_tools import (
    CommsModelCatalogTool,
    CommsProjectModelCatalogTool,
    ModelCatalog,
    ProjectModelCatalog,
)
from agent_comms.transport.tools.reads import InputDeliveryRead, OwnerGoalRead, TranscriptPageRead
from agent_comms.transport.tools.settings_tools import CommsAgentSettingsTool
from agent_comms.transport.tools.sidebar import (
    BackgroundRuns,
    CommsChannelTool,
    CommsConversationPageTool,
    CommsConversationRevisionTool,
    CommsConversationSnapshotTool,
    CommsHistoricalThreadsTool,
    CommsLatestSequenceTool,
    CommsMessageFilesTool,
    CommsMessageFileTool,
    CommsReferenceNamesTool,
    CommsRegistrySliceTool,
    CommsRegistryTool,
    CommsRetiredViewsTool,
    CommsSearchMessagesTool,
    CommsServedRootTool,
    CommsSessionThreadTool,
    CommsThreadBranchTool,
    CommsThreadConfigurationTool,
    CommsThreadPresentationTool,
    CommsThreadRelationshipsTool,
    CommsWireRevisionTool,
    HistoricalThreadsRead,
    MessageFileRead,
    ServedRoot,
    ThreadBranch,
)
from agent_comms.ui_model.retired_views import RetiredViews
from agent_comms_hooks import ToolRefusedError


class ServedInputDeliveryRead(ThreadsArea, OwnedRead, InputDeliveryRead):
    """Serving the delivery projection: the owner's queue when observed, else the stored one."""

    def unavailable(self, comms: Comms, owner: ThreadIncarnation) -> DeliveryOverview:
        return comms.goals.input_delivery(
            owner.name, include_history=self.include_history, scope=UNOBSERVED_DELIVERY_SCOPE,
        )

    async def owned(self, ctx: AttachedRuntimeRequestContext) -> DeliveryOverview:
        scope = await ctx.server.agent.inputs.delivery_scope(ctx.session)
        return await CoordinationWork.run_worker(
            partial(
                ctx.server.agent._comms.goals.input_delivery,
                ctx.name,
                include_history=self.include_history,
                scope=scope,
            )
        )


class ServedOwnerGoalRead(GoalsArea, OwnerLiveRead, OwnerGoalRead):
    """Serving the goal snapshot from the live native owner, with the turn it read; an
    external CLI's goal is the bus's own, read with no native turn."""

    def held(self, comms: Comms, owner: ThreadIncarnation) -> GoalSnapshotReply:
        return GoalSnapshotReply.from_snapshot(
            comms.goals.goal_snapshot(owner.name), UpdateMetadata.of()
        )

    async def owned(self, ctx: AttachedRuntimeRequestContext) -> GoalSnapshotReply:
        snapshot = await CoordinationWork.run_worker(
            partial(
                ctx.server.agent._comms.goals.goal_snapshot,
                ctx.name,
            )
        )
        turn = await CoordinationWork.run_worker(
            partial(
                ctx.server.agent.turns.turn_state,
                ctx.session,
            )
        )
        return GoalSnapshotReply.from_snapshot(snapshot, UpdateMetadata.of(TurnChangedUpdate(turn)))


class ServedTranscriptPageRead(
    ThreadsArea, CapturesTranscriptPage, ThreadReadTool, TranscriptPageRead
):
    """Serving one transcript page under the reader's authority."""

    def capture_as(self, comms: Comms, reader: ReadAuthority) -> TranscriptRead:
        return comms.transcripts.capture_page_read(
            reader.subject(self.thread),
            position=self.position,
            limit=self.limit,
            page_source=self.page_source,
        )


class ServedCommsChannelTool(ShortListed, ChannelsArea, CoreRead[Channel], CommsChannelTool):
    """Serving CommsChannelTool."""

    def apply(self, comms: Comms, caller: ToolCaller) -> Channel:
        return comms.bus.require_channel(self.name)


class ServedCommsHistoricalThreadsTool(
    ThreadsArea, CoreRead[HistoricalThreadsRead], CommsHistoricalThreadsTool
):
    """Serving CommsHistoricalThreadsTool."""

    def apply(self, comms: Comms, caller: ToolCaller) -> HistoricalThreadsRead:
        return HistoricalThreadsRead(comms.bus.history.threads(self.senders))


class ThreadScreenRead[Result: ToolResult = ToolResult](
    ScreenCoreRead[Result], declared_name=None,
):
    """Screen Core read for thread presentation, branch, and lifecycle state."""


class ConversationScreenRead[Result: ToolResult = ToolResult](
    ScreenCoreRead[Result], declared_name=None,
):
    """Screen Core read for conversation pages, revisions, and wire sequence."""


class SettingsScreenRead[Result: ToolResult = ToolResult](
    ScreenCoreRead[Result], declared_name=None,
):
    """Screen Core read for model catalogs and thread/agent settings."""


class RegistryScreenRead[Result: ToolResult = ToolResult](
    ScreenCoreRead[Result], declared_name=None,
):
    """Screen Core read for served root, registry slices, and reference names."""


class ServedCommsThreadPresentationTool(
    ThreadScreenRead[NotifiedThreadPresentation], CommsThreadPresentationTool
):
    """Serving CommsThreadPresentationTool."""

    def apply(self, comms: Comms, caller: ToolCaller) -> NotifiedThreadPresentation:
        return comms.views.thread_presentations((self.thread,)).read(self.thread).published()


class ServedCommsWireRevisionTool(ConversationScreenRead[WireRevision], CommsWireRevisionTool):
    """Serving CommsWireRevisionTool."""

    def apply(self, comms: Comms, caller: ToolCaller) -> WireRevision:
        return comms.views.revision()


class ServedCommsThreadBranchTool(ThreadScreenRead[ThreadBranch], CommsThreadBranchTool):
    """Serving CommsThreadBranchTool."""

    def apply(self, comms: Comms, caller: ToolCaller) -> ThreadBranch:
        owner = comms.registry.snapshot().require(self.thread)
        return ThreadBranch(
            background_runs=BackgroundRuns(
                live=BackgroundRunStore.of(comms).live_for_thread(owner.incarnation)),
            questions=AskedQuestions(comms).open_for(owner.incarnation),
        )


class ServedCommsThreadRelationshipsTool(
    ThreadScreenRead[CommsRelationshipSnapshot], CommsThreadRelationshipsTool
):
    """Serving CommsThreadRelationshipsTool."""

    def apply(self, comms: Comms, caller: ToolCaller) -> CommsRelationshipSnapshot:
        return comms.relationships.subject_snapshot(self.owner)


class ServedCommsRetiredViewsTool(ThreadScreenRead[RetiredViews], CommsRetiredViewsTool):
    """Serving CommsRetiredViewsTool."""

    def apply(self, comms: Comms, caller: ToolCaller) -> RetiredViews:
        return comms.views.retired_views(self.threads, self.channels)


class ServedCommsModelCatalogTool(SettingsScreenRead[ModelCatalog], CommsModelCatalogTool):
    """Serving CommsModelCatalogTool."""

    def apply(self, comms: Comms, caller: ToolCaller) -> ModelCatalog:
        """Picks for one captured connection, using that thread's resolved settings."""
        selection = comms.threads.running_selection(self.thread)
        settings = AgentSettings.at(comms.root).model_settings_for(
            selection.project_path, selection.thread.name)
        option = cast(ModelConfigOption, comms.configuration_catalogs.catalog_for(ModelConfigOption))
        return ModelCatalog(
            tuple(replace(instance, listing=instance.listing.preferred_by(selection.thread, ()))
                  for instance in option.catalogue(selection, settings, refresh=self.refresh)),
            selection.connection,
            current_backend=selection.preferred_backend_name(),
        )


class ServedCommsThreadConfigurationTool(
    SettingsScreenRead[CoordinationChangedUpdate], CommsThreadConfigurationTool
):
    """Serving CommsThreadConfigurationTool."""

    def apply(self, comms: Comms, caller: ToolCaller) -> CoordinationChangedUpdate:
        return comms.configuration.answer(self.thread)


class ServedCommsAgentSettingsTool(
    SettingsScreenRead[ScopedSettingsProjection], CommsAgentSettingsTool
):
    """Serving CommsAgentSettingsTool."""

    def apply(self, comms: Comms, caller: ToolCaller) -> ScopedSettingsProjection:
        scope = AgentSettingsScope.parse(self.scope)
        return AgentSettings.at(comms.root).projection(scope, channel=self.channel)


def _message_snippet(body: str, needle: str, radius: int = 70) -> str:
    flat = " ".join(body.split())
    if not flat:
        return ""
    pos = flat.lower().find(needle)
    if pos < 0:
        return flat[: radius * 2]
    start = max(0, pos - radius)
    end = min(len(flat), pos + len(needle) + radius)
    prefix = "…" if start > 0 else ""
    suffix = "…" if end < len(flat) else ""
    return f"{prefix}{flat[start:end]}{suffix}"


class ServedCommsSearchMessagesTool(
    MessagesArea, CoreRead[MessageSearchResult], CommsSearchMessagesTool
):
    """Serving CommsSearchMessagesTool."""

    def apply(self, comms: Comms, caller: ToolCaller) -> MessageSearchResult:
        cleaned = self.query.strip()
        if not cleaned:
            return MessageSearchResult(query=self.query, target=self.target, hits=(), scanned=0)
        needle = cleaned.lower()
        target = CommandTarget.named(self.target)
        viewer = caller.history_viewer("")
        bounds = PageBounds(NewestCursor().older(), 600)
        page = HistoryView.read_page(target, comms.views.presentation, bounds, viewer=viewer)
        max_hits = max(1, min(self.limit, 200))
        hits: list[MessageSearchHit] = []
        for msg in page.messages:
            haystack = f"{msg.sender} {msg.target} {msg.body}".lower()
            if needle not in haystack:
                continue
            hits.append(
                MessageSearchHit(
                    seq=msg.seq,
                    message_id=msg.message_id,
                    sender=msg.sender,
                    target=msg.target,
                    timestamp=str(msg.timestamp),
                    snippet=_message_snippet(msg.body, needle),
                )
            )
            if len(hits) >= max_hits:
                break
        return MessageSearchResult(
            query=self.query,
            target=self.target,
            hits=tuple(hits),
            scanned=len(page.messages),
        )


class ServedCommsSessionThreadTool(
    ThreadScreenRead[ProjectThreadSelection], CommsSessionThreadTool
):
    """Serving CommsSessionThreadTool."""

    def apply(self, comms: Comms, caller: ToolCaller) -> ProjectThreadSelection:
        return comms.registry.session_thread(Path(self.project), self.preferred)


def _read_conversation_page(comms: Comms, history, bounds: PageBounds) -> MessagePage:
    page = history.page(comms.views.presentation, bounds)
    references = tuple(ref for message in page.messages for ref in message.live_references())
    files = comms.messaging.files.of(references) if references else ()
    return replace(page, files=files) if files else page


class ServedCommsConversationPageTool(
    ConversationScreenRead[MessagePage], CommsConversationPageTool
):
    """Serving CommsConversationPageTool."""

    def apply(self, comms: Comms, caller: ToolCaller) -> MessagePage:
        history = self.conversation.display_history(comms.views, self.project)
        return _read_conversation_page(comms, history, self.bounds)


class ServedCommsConversationSnapshotTool(
    ConversationScreenRead[ConversationSnapshot], CommsConversationSnapshotTool
):
    """Serving CommsConversationSnapshotTool: initial revision and newest page in one read."""

    def apply(self, comms: Comms, caller: ToolCaller) -> ConversationSnapshot:
        history = self.conversation.display_history(comms.views, self.project)
        revision = history.revision(
            comms.views, self.conversation, UnobservedConversation(), worktree=self.project,
        )
        bounds = PageBounds(OlderTraversal(LiveCursor(revision.latest_sequence.sequence + 1)), self.limit)
        page = _read_conversation_page(comms, history, bounds)
        return ConversationSnapshot(revision, page)


class ServedCommsConversationRevisionTool(
    ConversationScreenRead[ConversationRevision], CommsConversationRevisionTool
):
    """Serving CommsConversationRevisionTool."""

    def apply(self, comms: Comms, caller: ToolCaller) -> ConversationRevision:
        history = self.conversation.display_history(comms.views, self.project)
        return history.revision(comms.views, self.conversation, self.seen, worktree=self.project)


class ServedCommsLatestSequenceTool(
    ConversationScreenRead[LatestSequence], CommsLatestSequenceTool
):
    """Serving CommsLatestSequenceTool."""

    def apply(self, comms: Comms, caller: ToolCaller) -> LatestSequence:
        return LatestSequence(LiveCursor(comms.views.latest_sequence()))


class ServedCommsServedRootTool(RegistryScreenRead[ServedRoot], CommsServedRootTool):
    """Serving CommsServedRootTool."""

    def apply(self, comms: Comms, caller: ToolCaller) -> ServedRoot:
        root = comms.root.resolve()
        return ServedRoot(str(root), BusIdentityStore.serving(root))


class ServedCommsRegistryTool(ThreadsArea, CoreRead[RegistrySnapshot], CommsRegistryTool):
    """Serving CommsRegistryTool."""

    def apply(self, comms: Comms, caller: ToolCaller) -> RegistrySnapshot:
        return comms.registry.snapshot()


class ServedCommsRegistrySliceTool(RegistryScreenRead[RegistrySlice], CommsRegistrySliceTool):
    """Serving CommsRegistrySliceTool."""

    def apply(self, comms: Comms, caller: ToolCaller) -> RegistrySlice:
        return comms.registry.snapshot().only(self.threads)


class ServedCommsReferenceNamesTool(
    RegistryScreenRead[ReferenceNames], CommsReferenceNamesTool
):
    """Serving CommsReferenceNamesTool."""

    def apply(self, comms: Comms, caller: ToolCaller) -> ReferenceNames:
        return ReferenceNames.of(
            comms.registry.snapshot(), comms.channels.catalog.read().channel_names()
        )


class ServedMessageFileRead[Result: ToolResult = ToolResult](
    MessagesArea, MessageFileRead, CoreRead[Result], NativeToolRequest, declared_name=None,
):
    """Files are read through their messages, by the rule that reads the messages: the
    conversation's display scope, captured for this caller, must include every one."""

    def readable(
        self,
        comms: Comms,
        caller: ToolCaller,
        references: tuple[MessageReference, ...],
    ) -> tuple[MessageReference, ...]:
        target = CommandTarget.named(self.conversation)
        scope = target.history_view(
            caller.history_viewer(self.participant),
            comms.bus.require_channel,
            ChannelHistory,
            DMHistory,
        ).capture(comms.registry.snapshot())
        found = {
            message.reference: message
            for message in comms.bus.bus.messages_for_references(references)
        }
        refused = tuple(
            reference.name
            for reference in references
            if reference not in found or not scope.includes(found[reference])
        )
        if refused:
            raise ToolRefusedError(
                f"Not in {self.conversation} as you may read it: {', '.join(refused)}"
            )
        return references


class ServedCommsMessageFilesTool(
    ServedMessageFileRead[MessageFilesRead],
    CommsMessageFilesTool,
):
    """Serving CommsMessageFilesTool."""

    def apply(self, comms: Comms, caller: ToolCaller) -> MessageFilesRead:
        return MessageFilesRead(
            comms.messaging.files.of(self.readable(comms, caller, self.messages))
        )


class ServedCommsMessageFileTool(
    ServedMessageFileRead[MessageFileContent],
    CommsMessageFileTool,
):
    """Serving CommsMessageFileTool."""

    def apply(self, comms: Comms, caller: ToolCaller) -> MessageFileContent:
        (message,) = self.readable(comms, caller, (self.message,))
        files = comms.messaging.files
        return files.content(files.require(message, self.position))


@dataclass(frozen=True, slots=True)
class ProjectCatalogSelection(CatalogSelection):
    """Pre-creation catalog selection anchored to a project checkout and target backend."""

    _project_path: Path
    model: ThreadModel
    thinking_level: type[ThinkingChoice]
    service_tier: ServiceTier
    backend: str = ""

    @property
    def project_path(self) -> Path:
        return self._project_path

    def preferred_backend_name(self) -> str:
        return self.backend


class ServedCommsProjectModelCatalogTool(
    SettingsScreenRead[ProjectModelCatalog], CommsProjectModelCatalogTool
):
    """Serving CommsProjectModelCatalogTool."""

    def apply(self, comms: BusContext, caller: ToolCaller) -> ProjectModelCatalog:
        """Backend-aware model picks for creating a new thread in a project checkout."""
        project_path = Path(self.project) if self.project else comms.root
        agent_settings = AgentSettings.at(comms.root)
        defaults = agent_settings.thread_defaults_for(project_path)
        preferred_backend = self.backend or defaults.model.catalog_backend_name(
            lambda provider: AgentBackend.for_provider(provider).declared_name,
        )
        selection = ProjectCatalogSelection(
            _project_path=project_path,
            model=defaults.model,
            thinking_level=defaults.thinking_level,
            service_tier=defaults.service_tier,
            backend=preferred_backend,
        )
        settings = agent_settings.model_settings_for_project(project_path)
        option = cast(ModelConfigOption, cast(Comms, comms).configuration_catalogs.catalog_for(ModelConfigOption))
        return ProjectModelCatalog(
            tuple(replace(instance, listing=instance.listing.preferred_by(defaults, ()))
                  for instance in option.catalogue(selection, settings, refresh=self.refresh)),
            defaults.model.otherwise(""),
            current_backend=preferred_backend,
        )
