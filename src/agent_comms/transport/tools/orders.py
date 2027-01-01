from __future__ import annotations

import time
from dataclasses import dataclass, field, replace
from typing import Annotated

from python_introspect.nominal.field_codec import RecordProblems

from agent_comms.coordination.service_passes import (
    BoardUnavailable,
    ServicePassStore,
)
from agent_comms.errors import TodoError
from agent_comms.execution.turn_bound import LastTurns, TurnBound, TurnsSince
from agent_comms.execution.turn_digests import (
    ActivityTurnView,
    OrderEditsRead,
    ThreadTurns,
    TurnView,
    UnavailableOrderEdits,
    UnjudgedEdits,
)
from agent_comms.installer.build_identity import InstalledBuild
from agent_comms.messaging.published_message import MessagePublished
from agent_comms.nominal.field_codec import MessageId, OrderId, ToolCallId
from agent_comms.planning.delivery_evidence import TodoProblems
from agent_comms.planning.order_story import OrderStory, TeamStory
from agent_comms.planning.order_words import DeliveryReport, PlainText
from agent_comms.planning.orders import (
    AssignedClaimReviewer,
    ClaimOrder,
    ClaimReviewer,
    HeadReviewed,
    HeadVerdict,
    JudgedCall,
    NoHeadOrder,
    OrderClaim,
    OrderWork,
    ResumeClaimOrder,
    ToolCallVerdict,
)
from agent_comms.planning.problem_number import ProblemNumber
from agent_comms.planning.pull_requests import PullRequestLink
from agent_comms.projects.head_review import (
    HeadReviewOrder,
    PreparedHeadReview,
    PullRequestHead,
)
from agent_comms.projects.work_branches import WorkBranchError
from agent_comms.registry.thread_identity import ThreadIncarnation
from agent_comms.team.team_hud import RecipientHud, TeamBoardPublicationStore, TeamHud, TeamLoad
from agent_comms.transport.bus_context import BusContext
from agent_comms.transport.request import ToolRequest, tool_field
from agent_comms.transport.tool_caller import ThreadCaller, ToolCaller
from agent_comms.transport.tool_declaration import EditCall
from agent_comms.transport.tool_request import (
    PublishingToolRequest,
    ShortListed,
    ThreadReadTool,
    ThreadsArea,
    ThreadToolRequest,
    WorkArea,
    WorkAreaThreadReadTool,
    WorkAreaThreadTool,
    WorkReadTool,
)
from agent_comms.transport.tool_result import ToolResult
from agent_comms.transport.tools.order_commands import (
    BoardReadTool,
    TodoChanged,
    TodoList,
    _compact_todo_line,
)
from agent_comms_hooks import ToolRefusedError


@dataclass(frozen=True)
class ProblemNumberReserved(ToolResult):
    problem: str

    def compact_text(self) -> str:
        return f"Reserved problem {self.problem}"


@dataclass(frozen=True, kw_only=True)
class CommsVerdictTool(WorkAreaThreadTool):
    """One verdict is a batch of one: Goals.judge_calls owns checking and recording."""
    label = "Judge order tool call"
    description = (
        "Record the teammate's verdict on one tool call the holder made for its "
        "order: an accepted verdict quotes 4+ words of the order; a send-back strikes "
        "the holder and revises its Goal in the same write."
    )
    problem: Annotated[str, *tool_field("Problem ID")]
    operation: Annotated[
        ToolCallVerdict, *tool_field("Accepted or send-back verdict on the judged tool call ID")
    ]

    def apply(self, comms: BusContext, caller: ThreadCaller) -> TodoChanged:
        actor = caller.identity(comms)
        changed, = comms.goals.judge_calls(
            (JudgedCall(self.problem, self.operation.authored_by(actor)),), actor)
        return TodoChanged(changed, changed.strike_count)


@dataclass(frozen=True, kw_only=True)
class CommsVerdictsTool(WorkAreaThreadTool):
    label = "Judge many order tool calls"
    description = (
        "Record many verdicts in one call: each is checked against its order before any is "
        "written and every refusal is listed together; accepted, superseded, rewritten and "
        "dropped verdicts land in one transaction, and each send-back strikes with its Goal."
    )
    verdicts: Annotated[tuple[JudgedCall, ...], *tool_field("One verdict per judged tool call")]

    def apply(self, comms: BusContext, caller: ThreadCaller) -> TodoList:
        actor = caller.identity(comms)
        return TodoList(comms.goals.judge_calls(
            tuple(replace(call, operation=call.operation.authored_by(actor))
                  for call in self.verdicts),
            actor))


@dataclass(frozen=True, kw_only=True)
class HeadVerdictTool:
    label = "Review a PR head"
    description = (
        "Record acceptance or rejection of an exact repository/PR/head and post "
        "agent-comms/review. An order link is optional; linked reviews quote 4+ "
        "words of the order, and rejection strikes its holder in the same write."
    )
    request: Annotated[PullRequestHead, *tool_field("Repository, PR number and reviewed head")]
    operation: Annotated[HeadVerdict, *tool_field("Accepted or rejected head verdict")]
    order: Annotated[HeadReviewOrder, *tool_field("Optional held-order link")] = NoHeadOrder()

    def apply(self, comms: BusContext, caller: ThreadCaller) -> HeadReviewed:
        actor = caller.head_review_actor(comms, self.request, self.order)
        problems: dict[str, str] = {}
        orders = self.order.prepared(comms.goals, problems)
        heads = []
        with RecordProblems.collecting(problems, '--head', 'supply the current PR head SHA with --head'):
            heads.append(self.operation.current_head(self.request))
        preparations = []
        for current in heads:
            with RecordProblems.collecting(problems, self.operation.preparation_field,
                                          self.operation.preparation_fix):
                preparations.append(PreparedHeadReview(current, self.operation.subject(comms.goals, current)))
        if problems:
            raise TodoProblems(problems)
        order, = orders
        prepared, = preparations
        return self.operation.reviewed(comms.goals, self.request, prepared, actor, order)


@dataclass(frozen=True, kw_only=True)
class CommsHeadVerdictTool(HeadVerdictTool, ThreadToolRequest):
    """The native/CLI member of the shared authenticated head-review operation."""


@dataclass(frozen=True, kw_only=True)
class CommsUnjudgedTool(WorkAreaThreadReadTool):
    label = "Unjudged edits"
    description = "Read original edit calls since each open order, excluding that order's recorded verdicts."

    def apply(self, comms: BusContext, caller: ToolCaller) -> UnjudgedEdits:
        owner = comms.registry.require(caller.subject(self.thread)).incarnation.require_recorded()
        passes = ServicePassStore.at(comms.root).read()
        edits: list[EditCall] = []
        unavailable: list[UnavailableOrderEdits] = []
        for read in OrderEditsRead.for_team(comms.goals, owner.name):
            try:
                edits.extend(read.read())
            except (WorkBranchError, OSError) as error:
                unavailable.append(UnavailableOrderEdits(
                    ProblemNumber.parse(read.todo.id), read.thread.incarnation, error))
        return UnjudgedEdits(tuple(edits), tuple(unavailable)).with_services(passes, owner)


@dataclass(frozen=True, kw_only=True)
class CommsTeamLoadTool(BoardReadTool, declared_name="comms_team_load"):
    label = "Measured team load"
    description = "Read team-wide load from the latest frame, or directly from live bus stores."

    def apply(self, comms: BusContext, caller: ToolCaller) -> TeamLoad:
        try:
            return TeamBoardPublicationStore.read_for(comms, caller.subject(self.thread)).load_reading()
        except BoardUnavailable:
            return TeamLoad.live(comms)


@dataclass(frozen=True)
class TeamBoard(ToolResult):
    """The team board as Tristan reads it: the rendered text, without the records under it."""

    lines: tuple[str, ...]

    def compact_text(self) -> str:
        return "\n".join(self.lines)

    @classmethod
    def live(cls, comms: BusContext) -> TeamBoard:
        """Read a live board directly from bus stores when no heartbeat frame exists for this caller."""
        lines: list[str] = []
        passes = ServicePassStore.at(comms.root).read()
        for notice in passes.failure_lines(time.time()):
            lines.append(notice)
        installed = InstalledBuild.read()
        lines.append(f"Installed: {installed.short_label()}")
        snapshot = comms.registry.snapshot()
        active = sorted(
            snapshot.active_threads(snapshot.active_candidates()),
            key=lambda thread: thread.name,
        )
        lines.append(f"Active teammates ({len(active)}):")
        for thread in active:
            status = snapshot.status(thread.name).declared_name
            tags = " " + ",".join(f"#{tag}" for tag in sorted(thread.tags)) if thread.tags else ""
            goal = thread.goal.compact_text()
            goal_bit = f" — {goal.splitlines()[0]}" if goal != "No goal" else ""
            lines.append(f"  {thread.name} [{status}]{tags}{goal_bit}")
        todos = tuple(comms.goals.todos.board())
        if todos:
            lines.append(f"Open problems ({len(todos)}):")
            for todo in todos:
                lines.append(f"  {_compact_todo_line(todo, installed)}")
        else:
            lines.append("Open problems: none")
        return cls(tuple(lines))


@dataclass(frozen=True, kw_only=True)
class CommsBoardTool(ShortListed, BoardReadTool):
    label = "Team board"
    description = (
        "Read the team board as text: installed build, active teammates and goals, "
        "open problems/PRs, and any heartbeat alerts."
    )

    def apply(self, comms: BusContext, caller: ToolCaller) -> TeamBoard:
        try:
            return TeamBoard(
                TeamBoardPublicationStore.read_for(comms, caller.subject(self.thread)).frame
            )
        except BoardUnavailable:
            return TeamBoard.live(comms)


@dataclass(frozen=True, kw_only=True)
class CommsHudTool(WorkAreaThreadReadTool):
    label = "Teammate HUD"
    description = (
        "Read this teammate's orders, review timers, strikes, edits, PRs and named alerts "
        "alongside team-wide load and a count of shared alerts. Falls back to live stores."
    )
    full: Annotated[bool, *tool_field(
        "Include the full team board, plan phases, requests and packet history (can be large)"
    )] = False

    def apply(self, comms: BusContext, caller: ToolCaller) -> RecipientHud | TeamHud:
        hud = TeamBoardPublicationStore.read_or_live(comms, caller.subject(self.thread))
        return hud if self.full else RecipientHud.of(hud)


@dataclass(frozen=True, kw_only=True)
class CommsCorrectWordingTool(WorkAreaThreadTool):
    label = "Correct teammate wording"
    description = (
        "Answer a teammate's jargon with a correction naming its open orders; the teammate's "
        "strikes stay as they are. Only its teammate may invoke this tool."
    )
    unit: Annotated[str, *tool_field("Teammate thread whose message used jargon")]
    message_id: Annotated[MessageId, *tool_field("The teammate's message")]
    text: Annotated[str, *tool_field("The teammate's message text")]

    def apply(self, comms: BusContext, caller: ThreadCaller) -> MessagePublished:
        orders = [todo.id for todo in comms.goals.todos.board()
                  if todo.holder == self.unit]
        if not orders:
            raise ToolRefusedError(f"{self.unit} holds no open order from {caller.name}.")
        if not (words := PlainText.found(self.text)):
            raise ToolRefusedError(
                f"Message {self.message_id} is plain; there is nothing to correct."
            )
        result = comms.messaging.send(
            caller.name, self.unit,
            f"Correction, no strike, on {', '.join(orders)}: message {self.message_id} used "
            f"{', '.join(words)}. Say what you did and what broke in plain words from now on.")
        return MessagePublished.from_send(result)


@dataclass(frozen=True, kw_only=True)
class CommsStandingRulesTool(WorkAreaThreadReadTool):
    label = "Read broken standing rules"
    description = (
        "Read the published Tristan board and HUD. Tristan owns "
        "enforcement; this read never repeats it. Recorded failures precede stale retained rows; "
        "a missing frame falls back to live stores."
    )

    def apply(self, comms: BusContext, caller: ToolCaller) -> TeamHud:
        return TeamBoardPublicationStore.read_or_live(comms, caller.subject(self.thread))


@dataclass(frozen=True, kw_only=True)
class CommsProblemNumberTool(WorkAreaThreadTool):
    label = "Reserve problem number"
    description = (
        "Reserve the next free problem number for comms_todo_create, the same allocation "
        "order send uses: concurrent callers each get a distinct number, so none guesses one."
    )

    def apply(self, comms: BusContext, caller: ThreadCaller) -> ProblemNumberReserved:
        return ProblemNumberReserved(comms.goals.todos.allocate_problem())


@dataclass(frozen=True, kw_only=True)
class CommsOrderDeliverTool(WorkArea, PublishingToolRequest[ThreadCaller, TodoChanged], ThreadToolRequest):
    label = "Claim order delivery"
    description = (
        "Record the holder's delivery claim and answer its teammate. "
        "Only the holder may claim a pending order; this does not accept its delivery. "
        "Self-assigned work selects an independent reviewer explicitly."
    )
    problem: Annotated[str, *tool_field("Held problem ID")]
    pull_request: Annotated[PullRequestLink, *tool_field(
        "The delivering pull request: its repository (owner/name) and number"
    )]
    head: Annotated[str, *tool_field("Claimed head commit")]
    report: Annotated[DeliveryReport, *tool_field(
        "Delivery report: the slop you killed or the broken thing you fixed, with file:line, "
        "in the owner's voice"
    )]
    reviewer: Annotated[ClaimReviewer, *tool_field(
        "Assignment parent by default; self-assigned work selects an independent "
        "reviewer's exact name and birth. Saved claims retain this choice."
    )] = AssignedClaimReviewer()

    def publish(self, comms: BusContext, caller: ThreadCaller) -> TodoChanged:
        todo = comms.goals.todos.get(self.problem)
        actor = comms.registry.require(caller.name).incarnation
        generation = todo.held().generation
        todo.require_assignee(actor, generation)
        reviewer = self.reviewer.identity(todo)
        if not comms.goals.agents.answers_later(reviewer, comms.registry.snapshot()):
            raise TodoError(
                f"@{reviewer.name} will not answer this review: it has no live bridge or process, "
                "so the claim would wait unjudged. Name a live teammate with `reviewer` "
                "(its exact name and birth)."
            )
        # The identical call resumes a retained claim's publication; nothing is claimed again.
        for claim in todo.order.team_claims():
            if claim.resumed_by(self.pull_request, self.head, self.report.text, self.reviewer):
                operation: ClaimOrder = ResumeClaimOrder(todo.revision, actor, generation, claim)
                break
        else:
            claim = OrderClaim.for_order(
                todo, actor, self.pull_request, self.head, self.report.text,
                tuple(comms.bus.bus.lookup_message(answered).reference
                      for answered in todo.held().consent.answered(todo)),
                reviewer=self.reviewer,
            )
            operation = ClaimOrder(todo.revision, actor, generation, claim)
        changed = operation.record(comms.goals, todo.id)
        return TodoChanged(changed, changed.strike_count)


@dataclass(frozen=True, kw_only=True)
class CommsTurnsTool(ThreadsArea, ThreadReadTool):
    label = "Read turns"
    description = (
        "Read a thread's turns newest-first, including any live in-flight turn, with "
        "labeled events (kind: thinking, assistant, user, incoming, tool_start, tool_end), "
        "model thought traces, and tool call outcomes (calls_started). "
        "Default detail=activity returns compact excerpts and recent tool call outcomes "
        "(events are oldest-first within each turn); use detail=original for full unexcerpted "
        "events and raw tool outputs. Send the returned older window to read the next older page."
    )
    window: Annotated[
        TurnBound, *tool_field("Turn window (newest-first); send back older for the next page")
    ] = field(default_factory=LastTurns)
    detail: Annotated[
        type[TurnView],
        *tool_field(
            "activity (default) returns compact thought/reply excerpts and tool outcomes; "
            "original returns complete unexcerpted events and raw tool outputs"
        ),
    ] = ActivityTurnView

    def apply(self, comms: BusContext, caller: ToolCaller) -> ThreadTurns:
        answer = replace(
            comms.transcripts.turns(caller.subject(self.thread), self.window),
            detail=self.detail,
        )
        return answer.without_tool_results(type(self).declared_name)


@dataclass(frozen=True, kw_only=True)
class CommsOrderStoryTool(WorkReadTool):
    label = "Order story"
    description = (
        "Read a saved order's dated facts from its Todo, oldest first. "
        "Send-back and its implied strike share one reason. "
        "Overwritten order bodies cannot be reconstructed."
    )
    order_id: Annotated[OrderId, *tool_field("Immutable order ID")]

    def apply(self, comms: BusContext, caller: ToolCaller) -> OrderStory:
        return OrderStory.collect(self.order_id, comms.goals.todos.for_order(self.order_id))


@dataclass(frozen=True, kw_only=True)
class CommsTeamStoryTool(WorkReadTool, declared_name="comms_fleet_story"):
    label = "Team story"
    description = ("Read what each held order on the shared board is doing now, one line per "
                   "order; orders held by unregistered participants collapse into one line.")

    def apply(self, comms: BusContext, caller: ToolCaller) -> TeamStory:
        return TeamStory.collect(comms.goals.held_orders())


@dataclass(frozen=True, kw_only=True)
class CommsOrderWorkTool(WorkReadTool):
    label = "Order work"
    description = (
        "Read every tool call the problem's assignee made since its order, newest "
        "first, from the teammate's own turn records."
    )
    problem: Annotated[str, *tool_field("Problem ID")]

    def apply(self, comms: BusContext, caller: ToolCaller) -> OrderWork:
        todo = comms.goals.todos.get(self.problem)
        since = todo.order.at.recorded_at("An order")
        turns = comms.transcripts.turns(todo.held().owner, TurnsSince(since))
        return OrderWork.read(self.problem, turns.thread, since, turns.turns)


@dataclass(frozen=True)
class WaivedEdits:
    """One order's edits an emergency release took out of the unjudged count."""

    problem: ProblemNumber
    edits: tuple[ToolCallId, ...]


@dataclass(frozen=True)
class EmergencyRelease:
    """Whose chokehold lifted, which edits were waived, and which orders could not be read
    (their edits still count)."""

    released: tuple[ThreadIncarnation, ...]
    waived: tuple[WaivedEdits, ...]
    unreadable: tuple[UnavailableOrderEdits, ...]

    def text(self, puller: str) -> str:
        """The #comms line, derived from the records it reports."""
        held = f" ({', '.join(identity.name for identity in self.released)})" if self.released else ""
        unreadable = (" Unreadable, still counting: "
                      + ", ".join(str(order.problem) for order in self.unreadable)
                      if self.unreadable else "")
        return (f"Emergency release pulled by {puller}: every chokehold is lifted{held} and "
                f"{sum(len(order.edits) for order in self.waived)} unjudged edits are waived as "
                "of now. Nobody forks judges for the old pile. Waived is not approved; new edits "
                f"count again.{unreadable}")


@dataclass(frozen=True)
class EmergencyReleased(ToolResult):
    """The release and the #comms notice that reports it, which the lifted goals resume on."""

    notice: MessageId
    release: EmergencyRelease


@dataclass(frozen=True, kw_only=True)
class CommsEmergencyReleaseTool(ToolRequest[EmergencyReleased], declared_name="comms_emergency_release"):
    """The andon cord: any teammate may pull it, the way anyone on a Toyota line can stop the
    line. The rules stay; only the current pile and the current holds go, and the pull is
    posted under the puller's name, so a cheat is caught in the open."""

    label = "Emergency release"
    description = (
        "The team's emergency stop, open even while tools are locked: disable your session's "
        "rule gate, lift every chokehold and waive every "
        "unjudged edit as of now. Posts the pull to #comms under your name; waived edits are "
        "neither approved nor struck, and new edits and vibe checks count again afterwards.")
