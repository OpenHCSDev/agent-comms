"""The caller bound at tool entry owns caller-relative tool behavior."""

from __future__ import annotations

from abc import abstractmethod
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Annotated

from agent_comms.cli_verbs.cli_result import ToolCatalogResult
from agent_comms.cli_verbs.thread_catalog_result import ThreadToolCatalogResult
from agent_comms.bus_context import BusContext
from agent_comms.coordination.tables.board_delivery import (
    NoObservedBoard,
    ObservedBoard,
    ReaderObservedBoard,
)
from agent_comms.execution.launch_root import LaunchRoot
from agent_comms.execution.turn_phase import IdlePhase, TurnPhase
from agent_comms.messaging.bus_publication import AgentOrigin
from agent_comms.messaging.notification_evidence import OutcomeViewer, OwnerOutcomes
from agent_comms.messaging.read_basis import DisplayViewer, OperatorOutcomes, ReadAuthority
from agent_comms.nominal.field_codec import FieldCodec, WireForm
from agent_comms.presentation import SentMessageSummary
from agent_comms.thread_views import ThreadRecord
from agent_comms.transport.connector_profile import UiGrantId
from agent_comms.projects.head_review import HeadReviewOrder, PullRequestHead
from agent_comms.registry.registration import Registration
from agent_comms.registry.thread_identity import ThreadIncarnation
from agent_comms.registry.threads import ForkThread, OwnerAuthority, SubagentThread, Thread
from agent_comms.transport.tool_result import ToolResult
from agent_comms_hooks import ToolRefusedError
from agent_comms_hooks.watch import SessionEndpoint

if TYPE_CHECKING:
    from agent_comms.transport.tool_request import ServedRequest


@dataclass(frozen=True)
class ThreadListing(ToolResult):
    threads: tuple[Annotated[ThreadRecord, WireForm], ...]
    sent_messages: tuple[SentMessageSummary, ...]

    def compact_text(self) -> str:
        live: list[str] = []
        stopped_unread: list[str] = []
        stopped_idle: list[str] = []
        for record in self.threads:
            if not record.status.is_stopped():
                live.append(record.compact_text())
            elif record.pending.unread_count() > 0:
                stopped_unread.append(record.compact_text())
            else:
                stopped_idle.append(record.thread.name)
        sections: list[str] = []
        if live:
            sections.append(f"Active ({len(live)}):\n" + "\n".join(live))
        if stopped_unread:
            sections.append(f"Stopped with unread ({len(stopped_unread)}):\n" + "\n".join(stopped_unread))
        if stopped_idle:
            sections.append(f"Stopped idle ({len(stopped_idle)}): {', '.join(stopped_idle)}")
        return "\n\n".join(sections) if sections else "No threads"


class ToolCaller(ReadAuthority, OwnerAuthority):
    def acting_caller(self, grant: ToolCaller) -> ToolCaller:
        return self

    @classmethod
    def from_actor(cls, actor: str | None) -> ToolCaller:
        """Each entry boundary (CLI --from, context action) names its actor explicitly."""
        return ThreadCaller(actor) if actor else NoThreadCaller()

    @abstractmethod
    def invoke(self, request: ServedRequest, comms: BusContext) -> ToolResult: ...

    def board(self, comms: BusContext) -> ObservedBoard:
        """The board a verb's reply carries rows from for this caller; a caller acting as no
        thread is named by no row."""
        return NoObservedBoard()

    @abstractmethod
    def listing(self, comms: BusContext, threads: tuple[ThreadRecord, ...]) -> ThreadListing: ...

    @abstractmethod
    def catalog(self, comms: BusContext, tools: tuple[dict[str, object], ...]) -> ToolCatalogResult: ...

    @abstractmethod
    def from_flag(self) -> tuple[str, ...]:
        """The command line's --from argument naming this caller, if it names a thread."""

    def rejoin(self, comms: BusContext) -> None:
        """An ordinary caller needs no teammate-child registration."""
        return None

    def join(self, comms: BusContext, parent: str) -> None:
        """An ordinary caller is nobody's child."""
        return None

    def retire(self, comms: BusContext) -> None:
        self.end(comms)

    def note_activity(self, on_thread: Callable[[str], None]) -> None:
        """Notify a thread activity observer; only callers acting as a bus thread have one."""

    def end(self, comms: BusContext) -> None:
        raise ToolRefusedError('Only a teammate fork can retire through this verb.')

    @abstractmethod
    def teammate(self) -> ThreadCaller:
        """The teammate a team verb acts and is recorded as; there is no lead to fall back on."""

    @abstractmethod
    def require_directive(self, comms: BusContext, body: str) -> None:
        """A caller whose sends direct units refuses a body its directive checks refuse."""

    def require_human(self) -> None:
        """Only a caller acting for the owner may publish human input; a sender name never can."""
        raise ToolRefusedError("Only a human UI caller can publish user messages.")

    def background_owner(self, comms: BusContext, tool_name: str) -> ThreadIncarnation:
        """Only a thread caller can receive a detached background run's completion notice."""
        raise ToolRefusedError(f"{tool_name}: background runs need a thread caller to notify.")

    def renewed_grant(self) -> UiGrantId:
        """The grant a renewal asked by this caller replaces: only a UI grant renews itself."""
        raise ToolRefusedError("Only a UI grant can renew itself.")

    def origin(self) -> AgentOrigin:
        """Who this caller's sends speak for; an agent speaks only for itself."""
        return AgentOrigin()


class NonDirectiveToolCaller(ToolCaller):
    """A tool caller that imposes no directive requirement."""

    def require_directive(self, comms: BusContext, body: str) -> None:
        ...


@dataclass(frozen=True)
class NoThreadCaller(OperatorOutcomes, NonDirectiveToolCaller):
    def history_viewer(self, named: str) -> DisplayViewer:
        """Omitted participant means an anonymous channel read, not an agent identity."""
        return FieldCodec.decode(DisplayViewer, named or None)

    def acting_caller(self, grant: ToolCaller) -> ToolCaller:
        return grant

    def teammate(self) -> ThreadCaller:
        raise ToolRefusedError(
            "Team verbs act as the teammate running them: pass --as NAME, or --fork NAME for a "
            "fork acting for its teammate. There is no lead to act as.")

    def invoke(self, request: ServedRequest, comms: BusContext) -> ToolResult:
        return request.apply_without_thread(comms, self)

    def listing(self, comms: BusContext, threads: tuple[ThreadRecord, ...]) -> ThreadListing:
        return ThreadListing(threads, ())

    def catalog(self, comms: BusContext, tools: tuple[dict[str, object], ...]) -> ToolCatalogResult:
        return ToolCatalogResult(tools)


    def from_flag(self) -> tuple[str, ...]:
        return ()


@dataclass(frozen=True)
class HumanCaller(NoThreadCaller):
    """An owner-operated UI has human authority without an executable thread."""

    def require_human(self) -> None:
        """The owner's UI may publish human input."""


@dataclass(frozen=True)
class ThreadCaller(NonDirectiveToolCaller):
    name: str

    def teammate(self) -> ThreadCaller:
        return self

    def authority(self, comms: BusContext) -> Thread:
        return comms.registry.require(self.name)

    def identity(self, comms: BusContext) -> ThreadIncarnation:
        return comms.registry.require(self.name).acting_identity

    def background_owner(self, comms: BusContext, tool_name: str) -> ThreadIncarnation:
        return self.own_incarnation(comms)

    def head_review_actor(self, comms: BusContext, request: PullRequestHead,
                          order: HeadReviewOrder) -> ThreadIncarnation:
        actor = self.identity(comms)
        order.require_reviewer(comms.goals, request, actor)
        return actor

    def invoke(self, request: ServedRequest[ThreadCaller], comms: BusContext) -> ToolResult:
        return request.apply(comms, self)

    def board(self, comms: BusContext) -> ObservedBoard:
        """The board naming this thread, its new rows stamped delivered in the call that prints
        them, so the session's hook and its verb replies print a row once between them."""
        return ReaderObservedBoard.read(comms, self.authority(comms).incarnation)

    def listing(self, comms: BusContext, threads: tuple[ThreadRecord, ...]) -> ThreadListing:
        presentation = comms.views.thread_presentations((self.name,)).require(self.name)
        return ThreadListing(threads, SentMessageSummary.for_sources(presentation.sent_notifications()))

    def outcome_viewer(self, registry: Registration) -> OutcomeViewer:
        return OwnerOutcomes.of(registry.require(self.name).incarnation)

    def catalog(self, comms: BusContext, tools: tuple[dict[str, object], ...]) -> ToolCatalogResult:
        return ThreadToolCatalogResult(
            tools,
            comms.registry.require(self.name).service_tier,
            LaunchRoot.from_path(comms.root).arguments(),
        )


    def from_flag(self) -> tuple[str, ...]:
        return ("--from", self.name)

    def own_thread(self) -> str:
        return self.name

    def note_activity(self, on_thread: Callable[[str], None]) -> None:
        on_thread(self.name)

    def own_incarnation(self, comms: BusContext) -> ThreadIncarnation:
        """The thread this caller is, whoever it acts for: what is started for a caller is
        told to that caller."""
        return comms.registry.require(self.name).incarnation


@dataclass(frozen=True)
class SubagentCaller(ThreadCaller):
    """A child working inside its parent session's turn."""

    def end(self, comms: BusContext) -> None:
        """A child that stopped without answering reports it as it is archived."""
        self.archive(comms, self.leaving)

    def answered(self, comms: BusContext) -> None:
        """A child whose harness reports it finished has handed its answer to its parent's
        session, so nothing of its work is missing: it is archived without a report."""
        self.archive(comms, lambda comms: None)

    def archive(self, comms: BusContext, report: Callable[[BusContext], None]) -> None:
        """A child that has stopped is archived, so no ended child stays subscribed; the next
        declaration of the same name redeclares onto it and keeps its history, and a child
        already archived has already ended."""
        if comms.registry.status(self.name).is_archived():
            return
        comms.registry.require_member(self.name, SubagentThread)
        report(comms)
        comms.agents.enter_phase(self.name, IdlePhase())
        comms.registry.unregister(self.name)
        comms.threads.archive(self.name)

    def leaving(self, comms: BusContext) -> None:
        """What a child reports as it ends; a role slot's history is already on its thread."""


class ActsForTeam(ThreadCaller):
    """Recorded under its own incarnation, holding its teammate's authority: the teammate
    verbs accept its orders and verdicts as the teammate's, and the record names who acted."""

    @abstractmethod
    def authority(self, comms: BusContext) -> Thread: ...

    def identity(self, comms: BusContext) -> ThreadIncarnation:
        own = comms.registry.require(self.name).incarnation
        authority = self.authority(comms)
        if authority.incarnation == own:
            return authority.acting_identity
        return own.require_recorded().acting_for(authority.acting_identity)


@dataclass(frozen=True)
class PeerCaller(ThreadCaller):
    """A teammate acts and is recorded under its own incarnation, independently of channel
    tags. There is no lead whose records a peer selects: its orders name it as creator."""


class ForkRecordOwed(ToolRefusedError):
    """A fork asked to stop before recording what it found: its stop is sent back once.
    Any other refusal (an unregistered fork, a foreign parent) is a failure, never a send-back."""


@dataclass(frozen=True)
class ForkCaller(ActsForTeam, SubagentCaller):
    """Team verbs use a registered child without copying registry procedures."""

    def rejoin(self, comms: BusContext) -> None:
        """A verb resumes the fork under the parent that spawned it, never under whichever
        thread the bus records as teammate."""
        self.join(comms, self.spawner(comms))

    def join(self, comms: BusContext, parent: str) -> None:
        """The SubagentStart hook declares the fork under the session that spawned it, in its
        own process, before the fork's first call; the child inherits that parent's tags.
        A connector grant names its holder, so a fork of another parent is refused."""
        comms.registry.register_child(self.name, parent, ForkThread, comms.goals)

    def started(self, comms: BusContext, parent: str, phase: TurnPhase) -> None:
        """The one start of a Claude subagent's fork, whichever signal reaches Core first: one
        of its hook events, or its transcript appearing beside its parent's. A fork already
        working is not declared again; it only enters ``phase``."""
        if not self.working(comms):
            self.join(comms, parent)
        comms.agents.enter_phase(self.name, phase)

    def unarchived(self, comms: BusContext) -> bool:
        """Whether the fork is declared and not yet archived, live or lapsed."""
        return self.name in comms.registry and not comms.registry.status(self.name).is_archived()

    def working(self, comms: BusContext) -> bool:
        """Whether the fork is declared and not yet archived."""
        return self.name in comms.registry and not comms.registry.status(self.name).is_vacant()

    def spawner(self, comms: BusContext) -> str:
        """The parent the hook registered; before it has, the bus thread the calling Claude
        session is bound to, which is the session that spawned this fork."""
        if self.name in comms.registry:
            parent, = comms.registry.require(self.name).parent.names()
            return parent
        claim = SessionEndpoint(SessionEndpoint.environment_session())
        bindings = claim.bindings()
        if not bindings:
            raise ToolRefusedError(
                f"{self.name} has no registered parent and Claude session {claim.thread}"
                " has no bus binding to name one.")
        binding, = bindings
        return binding.bus

    def authority(self, comms: BusContext) -> Thread:
        return comms.registry.require(comms.registry.require(self.name).teammate())

    @staticmethod
    def joined(comms: BusContext, callers: Iterable[ForkCaller]) -> tuple[ForkCaller, ...]:
        """The children that joined this bus: only they can be ended."""
        return tuple(caller for caller in callers if caller.name in comms.registry)

    @classmethod
    def end_session(cls, comms: BusContext, callers: tuple[ForkCaller, ...]) -> tuple[ForkCaller, ...]:
        """Every child still on the bus ends with its session; every entry uses the same owner."""
        registered = cls.joined(comms, callers)
        for caller in registered:
            caller.end(comms)
        return registered

    def recorded(self, comms: BusContext) -> bool:
        """A fork's record in Core is what it sent on the bus or a head verdict it recorded:
        a verdict on an orderless head posts nothing, yet Core holds it."""
        own = comms.registry.require(self.name).incarnation.require_recorded()
        return (self.name in comms.bus.bus.activity_clocks().sent
                or comms.goals.todos.recorded_head_review(own))

    def retire(self, comms: BusContext) -> None:
        """A fork asking to stop is sent back once to record what it found."""
        if not self.recorded(comms):
            raise ForkRecordOwed(
                f"{self.name} recorded nothing in Core: record a head verdict with"
                f" `agent-comms-team judge ... --fork {self.name}` or post what it found with"
                f" `agent-comms-team order say '#comms' FILE --fork {self.name}` before it stops.")
        self.end(comms)

    def leaving(self, comms: BusContext) -> None:
        """A fork that recorded nothing tells its teammate the work is missing."""
        if not self.recorded(comms):
            teammate = self.authority(comms).name
            comms.messaging.send(self.name, teammate, (
                f"{self.name} stopped without recording what it found: its work is missing."
                " Read its transcript or give the work to another fork."))
