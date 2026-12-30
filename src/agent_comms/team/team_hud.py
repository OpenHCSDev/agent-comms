"""Team display derived from the native record owners in one read."""

from __future__ import annotations

import threading
import time
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from functools import cached_property
from pathlib import Path
from types import MappingProxyType
from typing import Annotated, Self

from pydantic import JsonValue
from rich.text import Text

from agent_comms.cli_bridges.usage_reading import RateLimitReading
from agent_comms.coordination.service_passes import (
    BoardUnavailable,
    ServiceFailures,
    ServicePasses,
    ServicePassStore,
    ServiceReading,
)
from agent_comms.installer.build_identity import InstalledBuild
from python_introspect.nominal.field_codec import (
    DisclosedRecord,
    FieldCodec,
    MalformedRecord,
    RecordProblems,
    WireExclude,
    WireTransient,
    projected,
)
from agent_comms.nominal.field_codec import HudExclude, PublicationExclude
from python_introspect.nominal.field_codec import SharedJson
from agent_comms.planning.orders import NoCommitProgress, Todo
from agent_comms.planning.request_reading import RequestWithOrders
from agent_comms.planning.plan_phase_base import Plan, PlanPhase
from agent_comms.registry.thread_identity import RecordedThreadIncarnation, ThreadIncarnation
from agent_comms.storage.file_observation import FileRevision
from agent_comms.storage.locked_store import JsonDocument
from agent_comms.task_attachments.disclosure_text import (
    HudTone,
    PlainTone,
    ViewFacts,
    ViewSectionFacts,
    ViewTable,
)
from agent_comms.task_attachments.team_pings import (
    AlarmDisplay,
    AlarmGroup,
    AlarmSection,
    Ping,
    PublishedFacts,
    TeamDelivery,
    TeamUpdate,
)
from agent_comms.team.standing_rules import HeartbeatFrame
from agent_comms.team.team_board_selection import AllTeamBoards, TeamBoardSelection
from agent_comms.team.team_frame_file import TeamBoardFile
from agent_comms.team.team_hud_records import (
    FinishedPhases,
    HudSection,
    ProblemCard,
    RequestCard,
    Teammate,
    TeamOrder,
    TeamPhase,
)
from agent_comms.team.team_service import TeamService
from agent_comms.transport.bus_context import BusContext
from agent_comms.ui_model.teammate_state import Idle, Moving, NoPendingClock, TeammateState
from agent_comms_hooks.board import BoardEntry
from abc import abstractmethod
from collections.abc import Sequence
from typing import ClassVar
from agent_comms.errors import BirthChangedError
from agent_comms.messaging.bus import BusReader
from agent_comms.messaging.messages import Message
from agent_comms.planning.goal_actions import (
    ChokeholdPausedGoalAction,
    CompliedGoalAction,
    OwnerInvocable,
)
from agent_comms.planning.orders import OwnerRequest
from agent_comms.registry.registry_document import RegistrySnapshot
from agent_comms.registry.threads import Thread
from agent_comms.storage.recorded_time import RecordedEventTime
from agent_comms.task_attachments.owner_notices import (
    ChokeholdNotice,
    ChokeholdStatusNotice,
    EscalationNotice,
    VibeCheckNotice,
)
from agent_comms.team.standing_rules import (
    BlocksRelease,
    Degradation,
    OwedAnswer,
    Sign,
    FamilyScan,
    UndatedIndependentStandingRule,
    UndatedStandingRule,
)
from agent_comms.transport.tool_result import ToolResult

class Escalation(OwedAnswer, declared_name=None):
    """An answer owed to an escalation itself. Ignoring one is the chokehold's signal."""

    notice: ClassVar[type[EscalationNotice]]

    @classmethod
    def read_open(cls, source: BusReader, snapshot: RegistrySnapshot,
                  held: Mapping[ThreadIncarnation, Sequence[Todo]], debtors: tuple[Thread, ...],
                  requests: Mapping[ThreadIncarnation, Sequence[OwnerRequest]]) -> tuple[Self, ...]:
        return tuple(cls(message) for debtor in debtors for message in
                     cls.notice.unanswered(source, snapshot, debtor.name, time.time()))

    def clearing_action(self) -> str:
        return f"{self.notice.reply_route} {self.message.reference.name}."

    def source_valid_until(self) -> float:
        """When this line leaves the notice owner's bounded source window."""
        return self.message.timestamp + self.notice.horizon

    def answered_by(self, named: tuple[Message, ...]) -> bool:
        """An escalation arrives as a burst: an answer naming any line of it covers every line
        of that burst sent before the answer, which unanswered reads once the answer is sent.
        The gate runs just before the answer is sent, so it reads the answer the same way."""
        return any(message.task == self.message.task for message in named)
@dataclass(frozen=True)
class OverloadDegradation(Degradation, BlocksRelease, ToolResult):
    """More owed orders, expired timers and unjudged edits than the team keeps up with.
    Every edit a verdict can still clear is a point, so one unit running unwatched trips it
    alone; edits under a merged order are nobody's review and count nothing. Forks relieve it
    by judging and ordering, which lowers the debt; load moves every beat, so it stops the
    team once per round while it stays over."""

    ceiling: ClassVar[float] = 100.0
    timer_weight: ClassVar[int] = 2
    round_seconds: ClassVar[int] = 30 * 60

    owed: int
    timers_up: int
    unjudged: int

    @classmethod
    def from_frame(cls, comms: BusContext, frame: HeartbeatFrame) -> Self:
        return cls.from_orders(
            frame.todos,
            len(frame.review_timers),
            sum(frame.edit_counts(comms).values()),
        )

    @classmethod
    def from_orders(cls, orders: Sequence[Todo], timers_up: int, unjudged: int) -> Self:
        """One load projection shared by the heartbeat's HUD and standing rules."""
        return cls(sum(todo.pending for todo in orders), timers_up, unjudged)

    @projected(view=WireExclude)
    def total(self) -> float:
        return self.owed + self.timer_weight * self.timers_up + self.unjudged

    @projected(view=WireExclude)
    def overloaded(self) -> bool:
        return self.total >= self.ceiling

    def __str__(self) -> str:
        return (
            f"Team load {self.total:.0f} ({self.owed} open orders, "
            f"{self.timers_up} review timers up × {self.timer_weight}, "
            f"{self.unjudged} unjudged edits)"
        )

    @classmethod
    def found(cls, comms: BusContext, frame: HeartbeatFrame) -> tuple[Sign, ...]:
        load = cls.from_frame(comms, frame)
        if not load.overloaded:
            return ()
        return (Sign(cls, (int(time.time() // cls.round_seconds),),
                     f"{load}; overload starts at {cls.ceiling:.0f}."),)
@dataclass(frozen=True)
class VibeCheck(UndatedStandingRule):
    """Each degraded sign breaks it once: the heartbeat enforces a rule when it newly breaks, so a
    sign that persists stops the team once, and a new message, a newly stalled phase or a
    doubled stall stops it again. Pings are decisions, each once."""

    sign: Sign
    # The same occurrence survives a handoff; the holder at this observation does not.
    assignments: Mapping[ThreadIncarnation, tuple[str, ...]] = field(compare=False, repr=False)

    @classmethod
    def scan_observed(cls, comms: BusContext,
                      observed: Sequence[TeammateState], frame: HeartbeatFrame) -> tuple[Self, ...]:
        assignments = {who: tuple(todo.id for todo in orders if todo.pending)
                       for who, orders in frame.holders.items()}
        return tuple(
            cls(sign, assignments)
            for member in Degradation.members_with(Degradation)
            for sign in member.found(comms, frame)
        )

    def enforce(self, comms: BusContext) -> None:
        """The degraded team is everyone's: each running teammate gets the burst and owes its
        answer."""
        for teammate in TeamService.running(comms.registry.snapshot()):
            burst = self.burst(teammate.incarnation)
            VibeCheckNotice.burst_once(comms, teammate.incarnation, burst, burst[0])

    def burst(self, recipient: ThreadIncarnation) -> tuple[str, ...]:
        held = ", ".join(self.assignments.get(recipient, ())) or "none"
        return (
            f"VIBE CHECK ({self.sign.mark}). Every live teammate gets this notice and answers for itself.",
            f"{self.sign.line} Your pending orders at check time: {held}.",
            f"{VibeCheckNotice.reply_route} this message (seq-message_id). State who owns the "
            "signal and what you are changing this turn. Unanswered checks can pause active goals.",
        )

    def line(self) -> str:
        return (f"vibe check: {self.sign.signal.declared_name}. you seeing this?"
                f" -> answer the {VibeCheckNotice.title} messages now")
@dataclass(frozen=True)
class VibeCheckUnanswered(Escalation, UndatedStandingRule):
    """A vibe check is owed an answer like a directive: the gate refuses until it gets one."""

    notice = VibeCheckNotice

    seconds: ClassVar[int] = 5 * 60

    def due(self, now: float) -> bool:
        return self.message.timestamp <= now - self.seconds

    def line(self) -> str:
        return (f"vibe check {self.cited} to {self.message.target} from"
                f" {RecordedEventTime(self.message.timestamp).stamp()}."
                " still ignoring it? -> answer it")
@dataclass(frozen=True)
class Chokehold(UndatedIndependentStandingRule):
    """A vibe check ignored past its window: the teammate who ignored it is paused, never the
    teammates whose work shares its board, and told in a burst it cannot skim what resumes it."""

    teammate: ThreadIncarnation = field(compare=False)
    """Whose check was ignored. Its check message is already that birth's, so an occurrence
    keeps its identity (and age) whatever this adds."""
    check: Message
    after: ClassVar[int] = 10 * 60

    @classmethod
    def violations(cls, comms: BusContext, *,
                   snapshot: RegistrySnapshot | None = None) -> tuple[Self, ...]:
        """One chokehold per teammate who ignored its own vibe check, for its oldest one."""
        snapshot = snapshot if snapshot is not None else comms.registry.snapshot()
        with comms.bus.bus.reading() as source:
            return tuple(
                cls(teammate.incarnation, message)
                for teammate in TeamService.running(snapshot)
                for message in VibeCheckNotice.unanswered(
                    source, snapshot, teammate.name, time.time() - cls.after)[:1]
            )

    def enforce(self, comms: BusContext) -> None:
        """Only the birth that ignored its check is paused or told: a thread that replaced it
        under the same name is refused at the read and again inside the goal write."""
        births = comms.registry.snapshot().threads_for(self.teammate.require_recorded())
        if not births:
            raise BirthChangedError()
        (current,) = births
        # The state's declared transition table decides whether work can be paused. The
        # ignored check still earns its notice when terminal or blocked work cannot be.
        declaration = current.goal
        if any(goal.state.accepts_pause() and not goal.state.protected for goal in declaration):
            declaration = comms.goals.update_born_goal(self.teammate, ChokeholdPausedGoalAction())
        ChokeholdNotice.burst_once(
            comms, self.teammate, self.burst(declaration.held_for_compliance), self.ignored())

    def ignored(self) -> str:
        return f"Ignored: vibe check {self.check.seq}:{self.check.message_id}."

    def burst(self, held: bool) -> tuple[str, ...]:
        return (
            ("Your goal is paused for an unanswered vibe check. After you answer, Core resumes "
             "it once blocking overload clears." if held else
             "A vibe check is unanswered. This check has not paused a goal."),
            self.ignored(),
            f"{ChokeholdNotice.reply_route} this message (seq-message_id) and "
            f"{self.check.reference.name}. State each "
            "degraded signal, who owns it, and what you changed this turn.",
        )

    def line(self) -> str:
        return (
            f"{self.teammate.name} ignored vibe check {self.check.seq}:{self.check.message_id},"
            " so its"
            f" goal is paused. happy now? -> answer the {ChokeholdNotice.title} burst"
        )
@dataclass(frozen=True)
class ChokeholdUnanswered(Escalation, UndatedStandingRule):
    """Every chokehold message gates the teammate it paused from the moment it lands."""

    notice = ChokeholdNotice

    def line(self) -> str:
        return (f"chokehold {self.cited} to {self.message.target} is still unanswered. why?"
                " -> answer it by the protocol")
@dataclass(frozen=True)
class ChokeholdAnswer(UndatedStandingRule, FamilyScan, declared_name=None):
    """A paused teammate's newest answer to its chokehold, once every chokehold message to it is
    answered. The family judges each answer against one read of the signs still blocking release."""

    teammate: ThreadIncarnation = field(compare=False)
    answer: Message
    blocking: tuple[Sign, ...] = field(compare=False)

    @classmethod
    def scan_observed(cls, comms: BusContext,
                      observed: Sequence[TeammateState], frame: HeartbeatFrame) -> tuple[Self, ...]:
        held = tuple(teammate.incarnation
                     for teammate in TeamService.teammates(frame.snapshot, comms.goals)
                     if teammate.goal.held_for_compliance)
        blocking = cls.blocking_signs(comms, frame) if held else ()
        return tuple(
            rule
            for teammate in held
            for answer in cls.newest(comms, teammate.name, snapshot=frame.snapshot)
            for member in cls.members_with(cls)
            for rule in member.judged(teammate, answer, blocking)
        )

    @classmethod
    @abstractmethod
    def judged(cls, teammate: ThreadIncarnation, answer: Message,
               blocking: tuple[Sign, ...]) -> tuple[Self, ...]: ...

    @staticmethod
    def newest(comms: BusContext, teammate: str, *,
               snapshot: RegistrySnapshot | None = None) -> tuple[Message, ...]:
        snapshot = snapshot if snapshot is not None else comms.registry.snapshot()
        with comms.bus.bus.reading() as source:
            if ChokeholdNotice.unanswered(source, snapshot, teammate, time.time()):
                return ()
            return ChokeholdNotice.newest_answer(
                source, snapshot, teammate,
                ChokeholdNotice.lines(source, snapshot, teammate, time.time()))

    @staticmethod
    def blocking_signs(comms: BusContext, frame: HeartbeatFrame) -> tuple[Sign, ...]:
        """The signs still degraded that a quote does not clear."""
        return tuple(
            sign
            for member in Degradation.members_with(BlocksRelease)
            for sign in member.found(comms, frame)
        )


@dataclass(frozen=True)
class ChokeholdReleased(ChokeholdAnswer):
    """Any substantive answer clears the chokehold once blocking overload is clear."""

    @classmethod
    def judged(cls, teammate: ThreadIncarnation, answer: Message,
               blocking: tuple[Sign, ...]) -> tuple[Self, ...]:
        return ((cls(teammate, answer, blocking),)
                if not blocking and answer.body.strip() else ())

    def enforce(self, comms: BusContext) -> None:
        comms.goals.update_born_goal(
            self.teammate, CompliedGoalAction(witness=self.answer.message_id), actor=OwnerInvocable)
        ChokeholdStatusNotice.burst(
            comms,
            self.teammate,
            ("Goal resumed. Follow through on the fix you named.",),
        )

    def line(self) -> str:
        return f"CHOKEHOLD RELEASED by {self.answer.seq}:{self.answer.message_id}"
@dataclass(frozen=True)
class ChokeholdHeld(ChokeholdAnswer):
    """Load stays degraded while answered: the teammate stays paused until overload clears."""

    @classmethod
    def judged(cls, teammate: ThreadIncarnation, answer: Message,
               blocking: tuple[Sign, ...]) -> tuple[Self, ...]:
        return ((cls(teammate, answer, blocking),)
                if blocking and answer.body.strip() else ())

    def enforce(self, comms: BusContext) -> None:
        verdict = f"Answered, and still degraded: {self.answer.seq}:{self.answer.message_id}."
        ChokeholdStatusNotice.burst_once(
            comms,
            self.teammate,
            (
                verdict,
                *(sign.line for sign in self.blocking),
                "Your goal stays paused until these clear.",
            ),
            verdict,
        )

    def line(self) -> str:
        return (f"answer {self.answer.seq}:{self.answer.message_id} arrived, but load"
                " is still degraded, so the chokehold holds.")



@dataclass(frozen=True)
class HudLine:
    text: str
    tone: type[HudTone] = PlainTone

    def __rich__(self) -> Text:
        return Text(self.text, style=self.tone.style)

    def terminal_text(self, colour: bool) -> str:
        return self.tone.paint(self.text, colour)


@dataclass(frozen=True)
class TeamPlan:
    """The beat's plan phases: one copy for the whole team, which every frame reads."""

    phases: tuple[TeamPhase, ...] = ()

    def ready(self) -> tuple[type[PlanPhase], ...]:
        return tuple(phase.phase for phase in self.phases if phase.ready)


@dataclass(frozen=True)
class TeamBoardCut:
    """One selected board value and the publication-owned identities it changed."""

    huds: tuple[TeamHud, ...] = ()
    changed: frozenset[ThreadIncarnation] = frozenset()

    def selected(self, selection: TeamBoardSelection) -> TeamBoardCut:
        """Keep one selection's frames and changed identities together."""
        return TeamBoardCut(
            tuple(hud for hud in self.huds if selection.includes(hud.teammate)),
            frozenset(owner for owner in self.changed if selection.includes(owner)),
        )


@dataclass(frozen=True)
class TeamBoardPublication:
    """One atomic plan, recipient-frame and changed-identity cut."""

    plan: TeamPlan = field(default_factory=TeamPlan)
    frames: SharedJson = field(default_factory=SharedJson)
    changed: tuple[ThreadIncarnation, ...] = ()


@dataclass(frozen=True)
class UnreadableUsage(RateLimitReading):
    reason: str

    def line(self) -> str:
        return f'usage unreadable: {self.reason}'

    def needs_hand(self) -> bool:
        return True


@dataclass(frozen=True)
class LiveSnapshotUsage(RateLimitReading):
    """Direct bus-store read; no Codex usage probe runs on a live snapshot."""

    def line(self) -> str:
        return "not probed"


@dataclass(frozen=True)
class LiveBusReading(ServiceReading):
    """Direct read of live bus stores when no retained heartbeat frame exists."""

    @projected(view=WireExclude)
    def service_status(self) -> tuple[str, ...]:
        return self.services.failure_lines(time.time())

    def retained_status(self) -> str:
        return "Live bus snapshot:"


@dataclass(frozen=True)
class CodexUsage:
    reading: RateLimitReading

    def line(self) -> str:
        return f"Codex {self.reading.line()}"

    def needs_hand(self) -> bool:
        return self.reading.needs_hand()


@dataclass(frozen=True)
class TeamStatus(DisclosedRecord):
    load: float
    reviews_due: int
    """Its label is derived from this name, and "Review Up: 0" told a reader nothing."""
    unjudged: int
    forks: int
    usage: str
    heartbeat: Annotated[str, PublicationExclude()] = field(compare=False)


@dataclass(frozen=True)
class HudDisplayFacts:
    status: ViewFacts
    groups: tuple[ViewSectionFacts, ...]
    alarms: tuple[ViewSectionFacts, ...]
    alarm_membership: tuple[AlarmDisplay, ...]
    not_applied: tuple[str, ...]
    failures: ServiceFailures


@dataclass(frozen=True)
class HudDisplay:
    """The exact recipient-neutral sources of one published display."""

    status: TeamStatus
    groups: tuple[HudSection, ...]
    alarms: tuple[AlarmDisplay, ...]
    not_applied: tuple[str, ...]
    failures: ServiceFailures

    @cached_property
    def facts(self) -> HudDisplayFacts:
        return HudDisplayFacts(
            ViewTable(TeamStatus, HudExclude, (self.status,)).facts,
            tuple(ViewSectionFacts(section.heading(), tuple(table.facts for table in section.tables))
                  for section in self.groups),
            tuple(alarm.facts for alarm in self.alarms),
            self.alarms,
            self.not_applied,
            self.failures,
        )

    @cached_property
    def publication(self) -> PublishedFacts:
        return PublishedFacts.of(self.facts)


@dataclass(frozen=True)
class TeamLoad(ServiceReading):
    """Retained load with the same recorded service evidence as its published frame."""

    load: OverloadDegradation

    def retained_status(self) -> str:
        """Whether what follows is being kept up to date, in the words a person uses.

        It shouted "STALE retained board rows and load:" while service_status separately
        announced "no failure recorded, so no heartbeat is running" - one fact, two
        vocabularies, stacked, which is most of why this header read as a block of
        unrelated text (Tristan, 2026-11-08, on the teams window: "there is like a big
        block of random text").
        """
        if self.services.heartbeat_current(self.heartbeat):
            return 'The team, right now:'
        return 'Nothing is refreshing these rows. Last time they were read:'

    def health_lines(self) -> tuple[str, ...]:
        return (*self.service_status, self.retained_status())

    @projected(view=WireExclude)
    def header(self) -> tuple[str, ...]:
        return (*self.health_lines(), str(self.load))

    def compact_text(self) -> str:
        return "\n".join(self.header)

    @classmethod
    def live(cls, comms: BusContext) -> TeamLoad:
        """Read live load directly from bus stores when no heartbeat frame exists for this caller."""
        passes = ServicePassStore.at(comms.root).read()
        todos = tuple(comms.goals.todos.board())
        return LiveTeamLoad(services=passes, load=OverloadDegradation.from_orders(todos, 0, 0))


@dataclass(frozen=True)
class LiveTeamLoad(LiveBusReading, TeamLoad):
    """Live bus-store load snapshot; never mislabelled as a stale retained heartbeat frame."""


@dataclass(frozen=True)
class TeamHud(TeamLoad):
    """One disposable view of native records, shared by comms_hud and the team board.

    TodoStore owns orders, review timers and strikes; OrderEditCountRead owns edit counts;
    PullRequests owns ready/draft facts; PlanPhase owns phase state; OverloadDegradation
    owns the load formula and decision; ForkThread owns which threads are forks. Nothing here
    makes independent board decisions; its lines come from the retained observation.
    """

    teammate: ThreadIncarnation
    units: tuple[Teammate, ...]
    forks: tuple[ThreadIncarnation, ...]
    usage: CodexUsage
    packets: tuple[TeamUpdate, ...] = ()
    requests: tuple[RequestWithOrders, ...] = field(default=(), kw_only=True)
    open_pings: tuple[Ping, ...] = field(kw_only=True)
    stopped: frozenset[str] = field(default=frozenset(), kw_only=True)
    phases: Annotated[tuple[TeamPhase, ...], WireTransient()] = field(default=(), kw_only=True)
    """The team plan's phases, read from the atomic board publication with the frame, never stored in it."""

    def with_plan(self, plan: TeamPlan) -> Self:
        if self.phases == plan.phases:
            return self
        updated = replace(self, phases=plan.phases)
        for name in ("alarm_source", "alarm_displays", "alarms", "board"):
            if name in self.__dict__:
                object.__setattr__(updated, name, self.__dict__[name])
        return updated

    def with_services(self, passes: ServicePasses, owner: RecordedThreadIncarnation) -> Self:
        heartbeat = passes.heartbeat_completed_at(owner)
        if self.services == passes and self.heartbeat == heartbeat:
            return self
        updated = super().with_services(passes, owner)
        for name in ("groups", "group_lines", "alarm_source", "alarm_displays", "alarms", "board"):
            if name in self.__dict__:
                object.__setattr__(updated, name, self.__dict__[name])
        return updated

    def compact_text(self) -> str:
        return "\n".join(self.frame)

    @classmethod
    def live(cls, comms: BusContext, recipient: str) -> TeamHud:
        """Synthesize a live HUD directly from bus stores when no heartbeat frame exists."""
        snapshot = comms.registry.snapshot()
        thread = snapshot.require(recipient)
        owner = snapshot.require(thread.teammate()).incarnation.require_recorded()
        installed = InstalledBuild.read()
        todo_store = comms.goals.todos
        todos = tuple(todo_store.board())
        by_holder: dict[str, list[Todo]] = {}
        for todo in todos:
            if todo.holder:
                by_holder.setdefault(todo.holder, []).append(todo)
        active = sorted(
            snapshot.active_threads(snapshot.active_candidates()),
            key=lambda candidate: candidate.name,
        )
        shown = tuple(dict.fromkeys((
            *active,
            *(snapshot.threads[name] for name in by_holder if name in snapshot.threads),
        )))
        units = tuple(
            Teammate(
                candidate.incarnation,
                Moving if by_holder.get(candidate.name) or candidate.goal.active().visible else Idle,
                NoPendingClock(),
                tuple(
                    TeamOrder(
                        todo.id,
                        todo.text,
                        checked.id,
                        todo.order.installed_line(installed),
                        NoCommitProgress(),
                        (),
                        todo.strike_count,
                        0,
                    )
                    for todo in by_holder.get(candidate.name, ())
                    for checked in todo.order.declarations
                ),
                sum(todo.strikes_against(candidate.incarnation) for todo in todos),
                (),
                (),
            )
            for candidate in shown
        )
        passes = ServicePassStore.at(comms.root).read()
        return LiveTeamHud(
            teammate=owner,
            units=units,
            requests=RequestWithOrders.board(todo_store),
            phases=(),
            load=OverloadDegradation.from_orders(todos, 0, 0),
            forks=(),
            usage=CodexUsage(LiveSnapshotUsage()),
            packets=(),
            open_pings=(),
            services=passes,
            stopped=frozenset(),
            heartbeat=passes.heartbeat_completed_at(owner),
        )

    @classmethod
    def of(cls, comms: BusContext, frame: HeartbeatFrame,
           states: tuple[TeammateState, ...], *, delivery: TeamDelivery,
           usage: CodexUsage) -> TeamHud:
        """The one team board, prepared with its first teammate's delivery; for_delivery gives
        every other teammate the same board. Cards follow ``states``, already in the
        TeammateState family's declared order."""
        snapshot = frame.snapshot
        owner = delivery.packet.teammate.require_recorded()
        pulls, reading = frame.pulls, frame.plan
        todo_history = reading.todos
        held = frame.todos
        progress = pulls.progress(held, comms.registry, snapshot=snapshot)
        timers = frame.review_timers
        installed = InstalledBuild.read()
        edits = frame.edit_counts(comms)
        units = []
        for state in states:
            unit, orders = state.unit, state.source.todos
            requests = {
                (todo.repo, request.number): request
                for todo in orders
                for request in pulls.open_for(todo)
            }
            units.append(Teammate(
                unit, type(state), state.clock(),
                tuple(TeamOrder(
                    todo.id, todo.text, todo.order.checked().id, todo.order.installed_line(installed),
                    progress[todo.id],
                    tuple(at for due, at in timers if due.id == todo.id),
                    todo.strike_count, edits[todo.id],
                ) for todo in orders),
                sum(todo.strikes_against(unit) for todo in todo_history),
                tuple(ready for request in requests.values() for ready in request.as_ready()),
                tuple(draft for request in requests.values() for draft in request.as_draft()),
            ))
        phases = tuple(TeamPhase(
            phase, phase.done(reading), phase.ready(reading),
            tuple(dict.fromkeys(todo.held().owner_identity for todo in phase.holding(reading))),
        ) for phase in PlanPhase.members_with(PlanPhase))
        forks = tuple(
            incarnation
            for fork in TeamService.forks(snapshot, TeamService.running(snapshot))
            for incarnation in snapshot.status(fork.name).receiving_items(fork.incarnation)
        )
        passes = ServicePassStore.at(comms.root).read()
        return cls(teammate=owner, units=tuple(units), phases=phases,
                   requests=frame.requests,
                   load=OverloadDegradation.from_orders(held, len(timers), sum(edits.values())),
                   forks=forks, usage=usage, packets=(delivery.packet,),
                   open_pings=delivery.open_pings, services=passes,
                   stopped=delivery.packet.stopped(snapshot),
                   heartbeat=passes.heartbeat_completed_at(owner))

    def for_delivery(self, delivery: TeamDelivery) -> TeamHud:
        """Keep the prepared shared board; packet history and completion belong to its recipient."""
        owner = delivery.packet.teammate.require_recorded()
        hud = replace(self, teammate=owner, packets=(delivery.packet,),
                      open_pings=delivery.open_pings).with_services(self.services, owner)
        # Units, problems and plan phases are the heartbeat's one shared board.  Dataclass
        # replacement deliberately drops cached properties; without carrying this derived
        # owner every recipient rebuilt every table and field-dispatch plan independently.
        object.__setattr__(hud, "groups", self.groups)
        object.__setattr__(hud, "group_lines", self.group_lines)
        displays = AlarmGroup.displays(hud.packets, hud.open_pings, hud.stopped)
        object.__setattr__(
            hud,
            "alarm_displays",
            self.alarm_displays if displays == self.alarm_displays else displays,
        )
        display = hud.display
        if display == self.display:
            object.__setattr__(hud, "display", self.display)
        return hud

    def retaining_rendering(self, previous: TeamHud) -> TeamHud:
        """Carry each derived owner only when its complete source remains unchanged.

        Service completion clocks remain fresh on ``self``. Recipient-neutral display
        sources retain their facts and folded words independently of dispatch binding.
        """
        if self == previous:
            for name in ('groups', 'group_lines'):
                if name in previous.__dict__:
                    object.__setattr__(self, name, previous.__dict__[name])
        if self.alarm_source == previous.alarm_source:
            for name in ('alarm_displays', 'alarms'):
                if name in previous.__dict__:
                    object.__setattr__(self, name, previous.__dict__[name])
        if self.display == previous.display:
            object.__setattr__(self, 'display', previous.display)
        return self

    @cached_property
    def board(self) -> tuple[BoardEntry, ...]:
        """The one action-filtered set captured from Ping.on_board for this observation."""
        return tuple(ping.board_entry() for ping in self.open_pings)

    @cached_property
    def alarm_source(self) -> tuple[object, ...]:
        """The exact occurrences supplying alarm membership, words, actions and clocks."""
        return (
            self.stopped,
            tuple(
                (
                    type(packet),
                    packet.teammate,
                    packet.not_applied,
                    tuple(ping.occurrence_identity for ping in packet.handled),
                    tuple(ping.occurrence_identity for ping in packet.new_pings()),
                )
                for packet in self.packets
            ),
            tuple(ping.occurrence_identity for ping in self.open_pings),
        )

    @cached_property
    def publication_identity(self) -> tuple[object, ...]:
        """Every semantic value and exact occurrence supplying the stored recipient frame."""
        return self, self.alarm_source, self.display

    @cached_property
    def alarm_displays(self) -> tuple[AlarmDisplay, ...]:
        return AlarmGroup.displays(self.packets, self.open_pings, self.stopped)

    @cached_property
    def alarms(self) -> tuple[AlarmSection, ...]:
        return tuple(map(AlarmSection, self.alarm_displays))

    @cached_property
    def groups(self) -> tuple[HudSection, ...]:
        finished = tuple(phase.phase for phase in self.phases if phase.finished)
        live = frozenset(phase.phase.plan for phase in self.phases if not phase.finished)
        folded = tuple(FinishedPhases(plan, phases)
                       for plan in Plan.members_with(Plan) if plan in live
                       for phases in (tuple(phase for phase in finished if phase.plan is plan),)
                       if phases)
        linked = frozenset(todo.id for request in self.requests for todo in request.pending_orders)
        return HudSection.partition((
            *(RequestCard(request) for request in self.requests),
            # Linked orders are actions of the shared ask, not duplicate board items.
            # Unlinked problems remain visible beside all their current actors.
            *(ProblemCard(order, tuple(holders)) for order, holders in self.held_problems().items()
              if order.problem not in linked),
            *self.units, *(phase for phase in self.phases if not phase.finished), *folded,
        ))

    def held_problems(self) -> dict[TeamOrder, list[ThreadIncarnation]]:
        """Every problem on this board, and who holds it."""
        held: dict[TeamOrder, list[ThreadIncarnation]] = {}
        for unit in self.units:
            for order in unit.orders:
                held.setdefault(order, []).append(unit.unit)
        return held

    def status(self, now: float) -> TeamStatus:
        return TeamStatus(
            self.load.total, self.load.timers_up, self.load.unjudged,
            len(self.forks), self.usage.line(), self.heartbeat.age(now),
        )

    def status_table(self, now: float) -> ViewTable[TeamStatus]:
        return ViewTable(TeamStatus, HudExclude, (self.status(now),))

    def status_strip(self, now: float) -> str:
        return "\n".join((*self.health_lines(), *self.status_table(now).labelled_lines()))

    @cached_property
    def group_lines(self) -> tuple[HudLine, ...]:
        """The shared cards retain their tones until a reader chooses a format."""
        result: list[HudLine] = []
        for section in self.groups:
            group = section.group
            result.extend((HudLine(""), HudLine(section.heading(), group.tone)))
            result.extend(HudLine(row, group.tone) for row in group.table_lines(
                table.folded_lines() for table in section.tables
            ))
        return tuple(result)

    @cached_property
    def display(self) -> HudDisplay:
        """The publication owner: content sources only; recipient routing stays on the HUD."""
        return HudDisplay(
            self.status(0),
            self.groups,
            self.alarm_displays,
            tuple(line for packet in self.packets for line in packet.not_applied),
            ServiceFailures.of(self.services),
        )

    @staticmethod
    def alarm_lines(sections: tuple[AlarmSection, ...], now: float) -> tuple[HudLine, ...]:
        return tuple(line for section in sections for line in (
            HudLine(section.display.heading(), section.display.group.tone),
            *(HudLine(text) for text in section.text_lines(now)),
        ))

    @staticmethod
    def alarm_text(sections: tuple[AlarmSection, ...], now: float, *,
                   colour: bool = False) -> tuple[str, ...]:
        return tuple(line.terminal_text(colour) for line in TeamHud.alarm_lines(sections, now))

    @staticmethod
    def alarm_detail(sections: tuple[AlarmSection, ...], now: float) -> tuple[str, ...]:
        """Every original line; the section title already owns its compact heading."""
        return tuple(ping.render(now) for section in sections for ping in section.display.pings)

    def hud_lines(self, now: float) -> tuple[HudLine, ...]:
        """One compact layout; native rows retain their roles instead of parsing ANSI."""
        result = [HudLine(line) for line in (
            *self.health_lines(), *self.status_table(now).labelled_lines(),
        )]
        # What is owed, by how much and for how long, before any row: one line per section.
        result.extend((HudLine(""), *(HudLine(section.display.digest(now)) for section in self.alarms),
                       HudLine("Cards: " + ", ".join(section.heading() for section in self.groups))))
        result.extend((HudLine(""), *self.alarm_lines(
            tuple(item for section in self.alarms
                  for item in section.display.group.disposal_sections(section)), now),
                       *(HudLine(line) for packet in self.packets for line in packet.not_applied)))
        result.extend(self.group_lines)
        result.extend((HudLine(""), *self.alarm_lines(
            tuple(item for section in self.alarms
                  for item in section.display.group.retained_sections(section)), now)))
        return tuple(result)

    def hud_text(self, now: float, *, colour: bool = False) -> tuple[str, ...]:
        return tuple(line.terminal_text(colour) for line in self.hud_lines(now))

    @projected(view=WireExclude)
    def frame(self) -> tuple[str, ...]:
        return self.hud_text(time.time())

    @classmethod
    def for_failure(
        cls,
        teammate: ThreadIncarnation,
        packet: TeamUpdate,
        open_pings: tuple[Ping, ...] = (),
        stopped: frozenset[str] = frozenset(),
    ) -> TeamHud:
        """Retain a service-failure packet before any full board pass has published a HUD."""
        return cls(
            teammate=teammate,
            units=(),
            phases=(),
            load=OverloadDegradation.from_orders((), 0, 0),
            forks=(),
            usage=CodexUsage(UnreadableUsage(reason="heartbeat failed")),
            packets=(packet,),
            open_pings=open_pings,
            stopped=stopped,
        )

    def load_reading(self) -> TeamLoad:
        return TeamLoad(self.load, services=self.services, heartbeat=self.heartbeat)


@dataclass(frozen=True)
class LiveTeamHud(LiveBusReading, TeamHud):
    """Live bus-store HUD snapshot; shows live freshness and omits stale heartbeat warnings."""

    def status(self, now: float) -> TeamStatus:
        return TeamStatus(
            self.load.total, self.load.timers_up, self.load.unjudged,
            len(self.forks), self.usage.line(), "live",
        )

    def load_reading(self) -> TeamLoad:
        return LiveTeamLoad(self.load, services=self.services, heartbeat=self.heartbeat)


@dataclass(frozen=True)
class RecipientHud(ToolResult):
    """The named registration's obligations and the team's reading from the same frame."""

    teammate: ThreadIncarnation
    unit: Teammate | None
    alerts: tuple[BoardEntry, ...]
    shared_alert_count: int
    team: TeamLoad

    @classmethod
    def of(cls, hud: TeamHud) -> Self:
        reader = hud.teammate.name
        visible = tuple(ping for ping in hud.open_pings if ping.visible_to(reader, hud.stopped))
        alerts = tuple(ping.board_entry() for ping in visible if ping.names_thread(reader))
        return cls(
            hud.teammate,
            next((row for row in hud.units if row.unit == hud.teammate), None),
            alerts,
            len(visible) - len(alerts),
            hud.load_reading(),
        )

    def compact_text(self) -> str:
        lines = [self.team.compact_text()]
        if self.unit is None:
            lines.append(f"{self.teammate.name}: no row in this snapshot")
        else:
            lines.append(f"{self.teammate.name}: {self.unit.clock.line(time.time())}, "
                         f"{self.unit.strikes} strikes, {len(self.unit.ready_prs)} ready PRs, "
                         f"{len(self.unit.draft_prs)} drafts")
            lines.extend(f"{order.problem} {order.state}: timers up: {len(order.review_timers_up)}, "
                         f"{order.unjudged_edits} unjudged edits" for order in self.unit.orders)
        lines.extend(alert.text for alert in self.alerts)
        if self.shared_alert_count:
            lines.append(f"{self.shared_alert_count} shared alerts on the full board (full=true)")
        return "\n".join(lines)


@dataclass(frozen=True)
class RetainedTeamBoard:
    """The decoded board and the exact publication that supplied it."""

    publication: TeamBoardPublication
    huds: tuple[TeamHud, ...]

    def packet_map(self) -> dict[ThreadIncarnation, tuple[TeamUpdate, ...]]:
        return {hud.teammate: hud.packets for hud in self.huds}


@dataclass(frozen=True)
class _BoardPublicationView:
    """One board publication cut, decoded directly unless cached by FileRevision."""

    publication: TeamBoardPublication

    @staticmethod
    def _decode_packets(
        records: Mapping[ThreadIncarnation, JsonValue],
    ) -> dict[ThreadIncarnation, tuple[TeamUpdate, ...]]:
        if not records:
            return {}
        packets = FieldCodec.record_key(TeamHud, "packets")
        decoded = FieldCodec.decode_shared(
            tuple[tuple[TeamUpdate, ...], ...],
            [raw[packets] for raw in records.values()],
        )
        return dict(zip(records, decoded, strict=True))

    def records_mapping(self) -> Mapping[ThreadIncarnation, JsonValue]:
        return TeamBoardPublicationStore.frame_records(self.publication.frames)

    def _require_record(
        self, owner: RecordedThreadIncarnation, health: ServiceReading, path: Path
    ) -> JsonValue:
        records = self.records_mapping()
        if owner not in records:
            raise BoardUnavailable(health, f"Tristan frame missing for {owner.name}: {path}")
        return records[owner]

    def huds(self, selection: TeamBoardSelection) -> tuple[TeamHud, ...]:
        records = self.records_mapping()
        raws = [raw for recipient, raw in records.items() if selection.includes(recipient)]
        if not raws:
            return ()
        return FieldCodec.decode_shared(tuple[TeamHud, ...], raws)

    def packet_map(self) -> dict[ThreadIncarnation, tuple[TeamUpdate, ...]]:
        return self._decode_packets(self.records_mapping())

    def _decode_hud_for(
        self, owner: RecordedThreadIncarnation, health: ServiceReading, path: Path
    ) -> TeamHud:
        return FieldCodec.decode_shared(TeamHud, self._require_record(owner, health, path))

    def _decorate_for(
        self, owner: RecordedThreadIncarnation, base: TeamHud, passes: ServicePasses
    ) -> TeamHud:
        return base.with_services(passes, owner).with_plan(self.publication.plan)

    def read_cut_huds(
        self, selection: TeamBoardSelection, passes: ServicePasses
    ) -> tuple[TeamHud, ...]:
        return tuple(
            sorted(
                (
                    self._decorate_for(hud.teammate.require_recorded(), hud, passes)
                    for hud in self.huds(selection)
                ),
                key=lambda hud: hud.teammate.name,
            )
        )

    def read_for(
        self,
        owner: RecordedThreadIncarnation,
        passes: ServicePasses,
        health: ServiceReading,
        path: Path,
    ) -> TeamHud:
        return self._decorate_for(owner, self._decode_hud_for(owner, health, path), passes)


@dataclass(frozen=True)
class _CachedBoardPublication(_BoardPublicationView):
    """Process-local cache entry keyed by exact FileRevision of team_frames.json."""

    revision: FileRevision
    _huds: dict[ThreadIncarnation, TeamHud] = field(default_factory=dict, repr=False, compare=False)
    _served_huds: dict[ThreadIncarnation, TeamHud] = field(
        default_factory=dict, repr=False, compare=False
    )

    @cached_property
    def _records(self) -> Mapping[ThreadIncarnation, JsonValue]:
        return MappingProxyType(TeamBoardPublicationStore.frame_records(self.publication.frames))

    @cached_property
    def _packets(self) -> Mapping[ThreadIncarnation, tuple[TeamUpdate, ...]]:
        return MappingProxyType(self._decode_packets(self._records))

    def records_mapping(self) -> Mapping[ThreadIncarnation, JsonValue]:
        return self._records

    def huds(self, selection: TeamBoardSelection) -> tuple[TeamHud, ...]:
        records = self._records
        selected = tuple(recipient for recipient in records if selection.includes(recipient))
        if not selected:
            return ()
        with _board_publication_lock:
            cached = dict(self._huds)
        missing = tuple(recipient for recipient in selected if recipient not in cached)
        if not missing:
            return tuple(cached[recipient] for recipient in selected)
        decoded_missing = FieldCodec.decode_shared(
            tuple[TeamHud, ...],
            [records[recipient] for recipient in missing],
        )
        newly_decoded = dict(zip(missing, decoded_missing, strict=True))
        with _board_publication_lock:
            self._huds.update(newly_decoded)
        return tuple(
            newly_decoded[recipient] if recipient in newly_decoded else cached[recipient]
            for recipient in selected
        )

    def packet_map(self) -> dict[ThreadIncarnation, tuple[TeamUpdate, ...]]:
        return dict(self._packets)

    def _decode_hud_for(
        self, owner: RecordedThreadIncarnation, health: ServiceReading, path: Path
    ) -> TeamHud:
        with _board_publication_lock:
            if owner in self._huds:
                return self._huds[owner]
        base = super()._decode_hud_for(owner, health, path)
        with _board_publication_lock:
            self._huds[owner] = base
        return base

    def _decorate_for(
        self, owner: RecordedThreadIncarnation, base: TeamHud, passes: ServicePasses
    ) -> TeamHud:
        with _board_publication_lock:
            if owner in self._served_huds:
                previous = self._served_huds[owner]
                decorated = previous.with_services(passes, owner)
                if decorated is not previous:
                    self._served_huds[owner] = decorated
                return decorated
        decorated = super()._decorate_for(owner, base, passes)
        with _board_publication_lock:
            self._served_huds[owner] = decorated
        return decorated

    def read_for(
        self,
        owner: RecordedThreadIncarnation,
        passes: ServicePasses,
        health: ServiceReading,
        path: Path,
    ) -> TeamHud:
        with _board_publication_lock:
            if owner in self._served_huds:
                previous = self._served_huds[owner]
                decorated = previous.with_services(passes, owner)
                if decorated is not previous:
                    self._served_huds[owner] = decorated
                return decorated
        return super().read_for(owner, passes, health, path)


_board_publication_lock = threading.Lock()
_board_publication_cache: dict[Path, _CachedBoardPublication] = {}


@dataclass(frozen=True)
class TeamBoardPublicationStore(
    TeamBoardFile,
    JsonDocument[TeamBoardPublication],
):
    """The only retained board writer and reader."""

    path: Path
    record_type = TeamBoardPublication

    @classmethod
    def at(cls, root: Path) -> Self:
        return cls(cls.path_in(root))

    def empty(self) -> TeamBoardPublication:
        return TeamBoardPublication()

    def _stat_revision(self) -> FileRevision | None:
        try:
            return FileRevision.from_stat(self.path.stat())
        except FileNotFoundError:
            with _board_publication_lock:
                _board_publication_cache.pop(self.path, None)
            return None

    def _read_view(self) -> _BoardPublicationView:
        revision = self._stat_revision()
        if revision is None:
            return _BoardPublicationView(self.empty())
        with _board_publication_lock:
            cached = _board_publication_cache.get(self.path)
            if cached is not None and cached.revision == revision:
                return cached
        publication = self._read_unlocked()
        if self._stat_revision() == revision:
            entry = _CachedBoardPublication(publication, revision)
            with _board_publication_lock:
                _board_publication_cache[self.path] = entry
            return entry
        return _BoardPublicationView(publication)

    def _view_for(self, publication: TeamBoardPublication) -> _BoardPublicationView:
        with _board_publication_lock:
            cached = _board_publication_cache.get(self.path)
            if cached is not None and cached.publication is publication:
                return cached
        return _BoardPublicationView(publication)

    def read(self) -> TeamBoardPublication:
        return self._read_view().publication

    def _publish_encoded_unlocked(self, encoded: JsonValue) -> None:
        with _board_publication_lock:
            _board_publication_cache.pop(self.path, None)
        super()._publish_encoded_unlocked(encoded)
        with _board_publication_lock:
            _board_publication_cache.pop(self.path, None)

    @staticmethod
    def frame_records(frames: SharedJson) -> dict[ThreadIncarnation, JsonValue]:
        recipient = FieldCodec.field_plan(TeamHud, "teammate")
        records = tuple(
            (recipient.read(raw), raw)
            for raw in frames.expanded()
        )
        identities = tuple(
            owner.require_recorded().lookup for owner, _raw in records
        )
        if len(identities) != len(set(identities)):
            raise MalformedRecord("A team snapshot repeats a recipient")
        return dict(records)

    def records(
        self,
        publication: TeamBoardPublication | None = None,
    ) -> dict[ThreadIncarnation, JsonValue]:
        publication = self.read() if publication is None else publication
        return dict(self._view_for(publication).records_mapping())

    def huds(
        self,
        selection: TeamBoardSelection = AllTeamBoards(),
        publication: TeamBoardPublication | None = None,
    ) -> tuple[TeamHud, ...]:
        publication = self.read() if publication is None else publication
        return self._view_for(publication).huds(selection)

    def retained(
        self,
        publication: TeamBoardPublication | None = None,
    ) -> RetainedTeamBoard:
        """Decode one publication once and retain the source that makes reuse valid."""
        if publication is None:
            try:
                publication = self.read()
            except RecordProblems:
                return RetainedTeamBoard(self.empty(), ())
        return RetainedTeamBoard(
            publication,
            tuple(
                hud.with_plan(publication.plan)
                for hud in self.huds(publication=publication)
            ),
        )

    def packet_map(
        self,
        publication: TeamBoardPublication | None = None,
    ) -> dict[ThreadIncarnation, tuple[TeamUpdate, ...]]:
        """Per-recipient packets derived from the one shared retained frame cut."""
        publication = self.read() if publication is None else publication
        return self._view_for(publication).packet_map()

    @staticmethod
    def captured_frames(huds: tuple[TeamHud, ...]) -> SharedJson:
        recipients = {
            hud.teammate.require_recorded().lookup: hud for hud in huds
        }
        return SharedJson.of(
            tuple(recipients.values()),
            tuple[TeamHud, ...],
        )

    @staticmethod
    def retained_huds(
        plan: TeamPlan,
        huds: tuple[TeamHud, ...],
    ) -> tuple[TeamHud, ...]:
        """The semantic values actually retained by the recipient-keyed frame cut."""
        recipients = {
            hud.teammate.require_recorded().lookup: hud.with_plan(plan)
            for hud in huds
        }
        return tuple(recipients.values())

    @classmethod
    def publication(
        cls,
        plan: TeamPlan,
        huds: tuple[TeamHud, ...],
        before: dict[ThreadIncarnation, TeamHud],
    ) -> TeamBoardPublication:
        retained = cls.retained_huds(plan, huds)
        frames = cls.captured_frames(retained)
        after = {hud.teammate: hud for hud in retained}
        changed = tuple(sorted(
            (owner for owner in before.keys() | after.keys()
             if owner not in before or owner not in after
             or before[owner].publication_identity != after[owner].publication_identity),
            key=lambda owner: (owner.name, owner.created_at),
        ))
        return TeamBoardPublication(plan, frames, changed)

    @classmethod
    def replace_all(
        cls,
        root: Path,
        plan: TeamPlan,
        huds: tuple[TeamHud, ...],
        retained: RetainedTeamBoard | None = None,
    ) -> RetainedTeamBoard:
        store = cls.at(root)
        store.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        try:
            previous = retained.publication if retained is not None else store.read()
        except RecordProblems:
            successor = cls.publication(plan, huds, {})
            store._publish_unlocked(successor)
            return RetainedTeamBoard(
                successor,
                cls.retained_huds(plan, huds),
            )
        if retained is None or retained.publication != previous:
            retained = store.retained(previous)
        before = {hud.teammate: hud for hud in retained.huds}
        after = {
            hud.teammate: hud
            for hud in cls.retained_huds(plan, huds)
        }
        same_frames = before.keys() == after.keys() and all(
            before[owner].publication_identity == hud.publication_identity
            for owner, hud in after.items()
        )
        if previous.plan == plan and same_frames:
            # SharedJson is a storage encoding, not the board's equality owner.  Re-encoding
            # equal HUDs may choose different reference positions; comparing those raw graphs
            # made every recipient look changed and woke every reader on every heartbeat.
            if previous.changed:
                previous = replace(previous, changed=())
                store._publish_unlocked(previous)
            return RetainedTeamBoard(previous, tuple(after.values()))
        successor = cls.publication(plan, huds, before)
        if successor != previous:
            store._publish_unlocked(successor)
        return RetainedTeamBoard(successor, tuple(after.values()))

    @classmethod
    def write_all(
        cls,
        root: Path,
        huds: tuple[TeamHud, ...],
        retained_board: RetainedTeamBoard | None = None,
    ) -> frozenset[Path]:
        if not huds:
            return frozenset()
        store = cls.at(root)
        try:
            publication = store.read()
        except RecordProblems:
            publication = store.empty()
            retained_board = RetainedTeamBoard(publication, ())
        if retained_board is None or retained_board.publication != publication:
            retained_board = store.retained(publication)
        huds_before = retained_board.huds
        before = {
            hud.teammate: hud for hud in huds_before
        }
        retained_huds = {
            hud.teammate.require_recorded().lookup: hud for hud in huds_before
        }
        retained_huds.update(
            (hud.teammate.require_recorded().lookup, hud) for hud in huds
        )
        store._publish_unlocked(cls.publication(
            publication.plan, tuple(retained_huds.values()), before
        ))
        return frozenset((store.path,))

    @classmethod
    def read_cut(
        cls,
        root: Path,
        selection: TeamBoardSelection = AllTeamBoards(),
    ) -> TeamBoardCut:
        passes = ServicePassStore.at(root).read()
        health = ServiceReading(services=passes)
        store = cls.at(root)
        view = store._read_view()
        huds = view.read_cut_huds(selection, passes)
        if not huds and passes.failing:
            raise BoardUnavailable(health, "no published teammate frame.")
        return TeamBoardCut(
            huds,
            frozenset(owner for owner in view.publication.changed if selection.includes(owner)),
        )

    @classmethod
    def read_all(
        cls,
        root: Path,
        selection: TeamBoardSelection = AllTeamBoards(),
    ) -> tuple[TeamHud, ...]:
        return cls.read_cut(root, selection).huds

    @classmethod
    def read_or_live(cls, comms: BusContext, recipient: str) -> TeamHud:
        try:
            return cls.read_for(comms, recipient)
        except BoardUnavailable:
            return TeamHud.live(comms, recipient)

    @classmethod
    def read_for(cls, comms: BusContext, recipient: str) -> TeamHud:
        thread = comms.registry.require(recipient)
        owner = comms.registry.require(
            thread.teammate()
        ).incarnation.require_recorded()
        passes = ServicePassStore.at(comms.root).read()
        health = ServiceReading().with_services(passes, owner)
        store = cls.at(comms.root)
        return store._read_view().read_for(owner, passes, health, store.path)
