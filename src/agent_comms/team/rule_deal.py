"""After a start or compaction a session is dealt the packaged sources it follows, and every tool
but reading them and writing the audit that answers them is refused until it has done both.

The order to read the rules is text, and text loses to a compaction summary: the model holds its
own paraphrase of the rules and treats the order as optional. The gate makes the order the only
path forward, whatever runs the agent. Every remaining dealt file is listed upfront so they open
in one parallel call when not already delivered by the system prompt or lifecycle hook, and the
audit then answers the costly probes (rule_probes.py): a quote and a paraphrase per rule were cheap
to write and proved nothing, so the deal asks what only looking at the code, the papers or
Tristan's words can answer.

`State` is the one root: a deal is a state, a gate state is a state, and what a deal still owes
is a state, so every consumer holds the family and asks it. `RuleDeal` owns where one session's
deal lives; the requirements are declaration-only parents, each naming the case it can owe, and
the MRO orders them, so a backend that wants a different gate composes different parents. A
backend leaf supplies only where its deal lives and how a refusal reaches its model: the Claude
Code hooks deny a PreToolUse event, Core's Pi tool owner raises a tool denial.
"""

from __future__ import annotations

import json
from abc import ABC, abstractmethod
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Annotated, ClassVar, Self

from annotated_types import Ge, Gt, Lt
from metaclass_registry.declared_family import DeclaredFamily
from python_introspect.jsonable import RegisteredClassChoices
from python_introspect.validation import validate_annotated_dataclass

from agent_comms.execution.context_reading import ContextUsage
from agent_comms.execution.pi_counts import PiCount, ReportedCount, UnreportedCount
from python_introspect.nominal.field_codec import Description, WireName
from agent_comms.nominal.field_codec import MalformedRecord
from agent_comms.nominal.compact_text import FieldCodec
from agent_comms.projects.rule_probes import Probe
from agent_comms.storage.locked_store import DocumentChange
from agent_comms.storage.store_files import AtomicFile
from agent_comms.team.deal_contracts import RedealsContract, UndealtContract
from agent_comms.team.deal_delivery import (
    DealDelivery,
    DealPromptRecord,
    EmptyDealDelivery,
    ReadSpan,
    SystemPromptDelivery,
)
from agent_comms.team.dealt_sources import BundledDealtSources, DealtSourceSelection
from agent_comms.team.prompt_reads import DealtRead, DealtSource
from agent_comms.team.rule_deal_audit import (
    Asked,
    AuditDue,
    MeantAnswer,
    MeantRecord,
    MeantStore,
    OpenedReads,
    OpenedReadsStore,
    RefreshAt,
    RefreshCycle,
    RefreshCycleStore,
    SessionAudit,
)
from agent_comms.storage.store_files import StoreGuard
from contextlib import contextmanager
import os
from typing import BinaryIO
from agent_comms.messaging.compaction_notices import (
    CompactionNotice,
    IgnoredCompactionDeal,
    StartedRuleReading,
)
from python_introspect.nominal.field_codec import boundary_decoder

class GateNotices(DeclaredFamily):
    """The existing call record's leading byte owns which first event remains to report."""

    @classmethod
    def marker(cls) -> bytes:
        return cls.declared_name.encode("ascii")

    @classmethod
    @boundary_decoder
    def from_marker(cls, marker: bytes) -> GateNotices:
        return cls.member_named((marker or QuietGate.marker()).decode("ascii"))()

    def refused(self) -> tuple[type[CompactionNotice], ...]:
        return ()

    def first_read(self) -> tuple[type[CompactionNotice], ...]:
        return ()
class QuietGate(GateNotices, declared_name="."):
    def refused(self) -> tuple[type[CompactionNotice], ...]:
        return (IgnoredCompactionDeal,)
class RefusedGate(GateNotices, declared_name="!"):
    def first_read(self) -> tuple[type[CompactionNotice], ...]:
        return (StartedRuleReading,)
@dataclass(frozen=True)
class RecordedGateCall:
    """The call's ordinal and pre-call state, used only while its counter is locked."""

    notices: GateNotices
    number: int
    record: BinaryIO

    def refused(self) -> tuple[type[CompactionNotice], ...]:
        self.record.seek(0)
        self.record.write(RefusedGate.marker())
        return self.notices.refused()



class Voice(ABC):
    """How a deal speaks to its session in the owner's voice, or that it cannot."""

    @abstractmethod
    def answered(self, question: Asked, answer: str) -> None:
        """The session's audit settled this question: its answer is published as the reply."""

    @abstractmethod
    def question(self, deal: RuleDeal, audit: SessionAudit, answered: frozenset[str]) -> None:
        """After a successful audit edit: ask about the probes it newly answered, once."""

    @abstractmethod
    def escalate(self, deal: RuleDeal, audit: SessionAudit) -> None:
        """A successful audit edit wrote a non-answer to its open question."""

    def mute(self) -> Voice:
        return Mute()




class Mute(Voice):
    """A deal that cannot publish in the owner's voice: it never asks or owes an answer."""

    def answered(self, question: Asked, answer: str) -> None:
        return

    def question(self, deal: RuleDeal, audit: SessionAudit, answered: frozenset[str]) -> None:
        return

    def escalate(self, deal: RuleDeal, audit: SessionAudit) -> None:
        return


class State(ABC):
    """Anything that can say what the gate answers now: a deal, what a deal owes, or the answer
    itself. Consumers hold this family; subclass names appear only where a case is declared."""

    @abstractmethod
    def state(self) -> ToolGateState:
        """What the gate answers now."""

    def permits_source_read(self) -> bool:
        """Whether a file outside the deal may be read now."""
        return False

    def unread_paths(self) -> tuple[Path, ...]:
        """Dealt files currently owed by this state, in dealt order."""
        return ()


class PermitsDealtRead:
    """A gate state that permits reading dealt files."""

    def permits_read(self, path: Path) -> bool:
        return True


class PermitsSourceRead:
    """A gate state that permits reading source files outside the deal."""

    def permits_source_read(self) -> bool:
        return True


class ToolGateState(State):
    """What the gate answers one tool call, and what a session's events do to its deal."""

    def state(self) -> ToolGateState:
        return self

    @abstractmethod
    def enforce(self, gate: DealtRuleGate, tool: str) -> None:
        """Refuse this call, or let it run."""

    @abstractmethod
    def permits_read(self, path: Path) -> bool:
        """Whether this dealt file may open now."""

    def is_open(self) -> bool:
        """Whether the gate owes nothing and allows ordinary tools."""
        return False

    def started(self, deal: Redeals) -> None:
        """A restart keeps the context it had, and the deal it still answers."""
        return

    def context_observed(self, deal: Redeals, usage: ContextUsage) -> None:
        """Each refresh the context passed deals once."""
        deal.refresh_due(usage)


class Open(PermitsDealtRead, PermitsSourceRead, ToolGateState):
    """Nothing is owed: the call runs."""

    def is_open(self) -> bool:
        return True

    def enforce(self, gate: DealtRuleGate, tool: str) -> None:
        return


class Undealt(Open):
    """A session never dealt: nothing to read, no audit owed and nothing to refresh."""

    def started(self, deal: Redeals) -> None:
        """A session never dealt is dealt at its first start."""
        deal.redeal(StartedDeal())


@dataclass(frozen=True)
class Blocked(ToolGateState):
    """One thing the deal still owes holds the gate shut."""

    cause: Owed

    def enforce(self, gate: DealtRuleGate, tool: str) -> None:
        gate.blocked(self.cause, tool)

    def permits_read(self, path: Path) -> bool:
        return self.cause.permits_read(path)

    def permits_source_read(self) -> bool:
        return self.cause.permits_source_read()

    def unread_paths(self) -> tuple[Path, ...]:
        return self.cause.unread_paths()

    def context_observed(self, deal: Redeals, usage: ContextUsage) -> None:
        """A refresh passed while the deal is being answered is answered by it: the context
        filled with the very files being read. Dealing them again once the gate opened made
        frame-baseline and install-speed reread 16 files the call after finishing 25 (bus 45261,
        45247)."""
        deal.refresh_answered(usage)


class RuleCheckPolicy(DeclaredFamily, affix="RuleCheckPolicy"):
    """Whether one check is required, independently of the refresh schedule."""

    @classmethod
    def owing(cls, requirement: type[Owed], deal: RuleDeal, record: DealRecord,
              opened: OpenedReads) -> Iterator[Owed]:
        return iter(())

    @classmethod
    def then(cls, following: type[RuleCheckPolicy]) -> type[RuleCheckPolicy]:
        return cls

    @classmethod
    def voice(cls, voice: Voice) -> Voice:
        return Mute()

    @classmethod
    def template(cls, deal: RuleDeal, due: AuditDue) -> str:
        """When audit is off, omit the audit template so sessions do not write an unrequired audit."""
        del deal, due
        return ""

    @classmethod
    def audit_step(cls, audit: Path) -> str:
        del audit
        return "No audit is required; the gate is open once the dealt files are in context."


class OffRuleCheckPolicy(RuleCheckPolicy):
    """Leave this check off without removing the dealt sources."""


class RequiredRuleCheckPolicy(RuleCheckPolicy):
    """Require this check before ordinary work continues."""

    @classmethod
    def owing(cls, requirement: type[Owed], deal: RuleDeal, record: DealRecord,
              opened: OpenedReads) -> Iterator[Owed]:
        return requirement.owed_by(deal, record, opened)

    @classmethod
    def then(cls, following: type[RuleCheckPolicy]) -> type[RuleCheckPolicy]:
        return following

    @classmethod
    def voice(cls, voice: Voice) -> Voice:
        return voice

    @classmethod
    def template(cls, deal: RuleDeal, due: AuditDue) -> str:
        return deal.render_template_once(due)

    @classmethod
    def audit_step(cls, audit: Path) -> str:
        return f"Before any other action, answer every rule in the audit at {audit}."


class DealDeliveryAction[Said](ABC):
    """What a deal policy invokes when it chooses to deal, or returns when keeping current state."""

    @abstractmethod
    def deliver_deal(self) -> Said: ...

    @abstractmethod
    def kept_deal(self) -> Said: ...


class TupleDealDeliveryAction(DealDeliveryAction[tuple[str, ...]]):
    """A hook deal delivery action whose kept-state answer is no injected messages."""

    def kept_deal(self) -> tuple[str, ...]:
        return ()


@dataclass(frozen=True, slots=True)
class _ReplaceDealAction(DealDeliveryAction[None]):
    rule_deal: RuleDeal
    dealt: type[BundledDealtSources]
    due: AuditDue
    trigger: DealTrigger

    def deliver_deal(self) -> None:
        self.rule_deal.replace_deal(self.dealt, self.due, self.trigger)

    def kept_deal(self) -> None:
        return None


class DealMode(DeclaredFamily, affix="DealMode"):
    """Session gate policy, retained with the deal and shared by every backend."""

    disabled_reason: ClassVar[tuple[str, ...]] = ()

    @classmethod
    def delivery(cls, prompt: Path) -> DealDelivery:
        return SystemPromptDelivery(prompt)

    @classmethod
    def answer(cls, deal: RuleDeal, record: DealRecord, opened: OpenedReads) -> ToolGateState:
        return Open()

    @classmethod
    def run_startup[Said](cls, action: DealDeliveryAction[Said]) -> Said:
        """Off mode never deals automatically at startup."""
        return action.kept_deal()

    @classmethod
    def run_compaction[Said](cls, action: DealDeliveryAction[Said]) -> Said:
        """Lost-context reading is independent of periodic refreshes."""
        return action.kept_deal()

    @classmethod
    def run_refresh[Said](cls, action: DealDeliveryAction[Said]) -> Said:
        return action.kept_deal()


class OffDealMode(DealMode):
    """Do not enforce the read/audit gate or automatically redeal."""

    disabled_reason = ("Global rule_gate.mode is off in Settings",)

    @classmethod
    def delivery(cls, prompt: Path) -> DealDelivery:
        return EmptyDealDelivery()


class StartupDealMode(DealMode):
    """Enforce first-start and explicit deals, but never interrupt for automatic redeals."""

    @classmethod
    def run_startup[Said](cls, action: DealDeliveryAction[Said]) -> Said:
        return action.deliver_deal()

    @classmethod
    def answer(cls, deal: RuleDeal, record: DealRecord, opened: OpenedReads) -> ToolGateState:
        owed = (case for owes in deal.requirements for case in owes.policy(record).owing(owes, deal, record, opened))
        return next(owed, Open()).state()


class CompactionDealMode(StartupDealMode):
    """Read on startup and after lost context, never at mid-session thresholds."""

    @classmethod
    def run_compaction[Said](cls, action: DealDeliveryAction[Said]) -> Said:
        return action.deliver_deal()


class FullDealMode(CompactionDealMode):
    """Enforce the gate and redeal on compaction and context thresholds."""

    @classmethod
    def run_refresh[Said](cls, action: DealDeliveryAction[Said]) -> Said:
        return action.deliver_deal()


class DealTrigger(DeclaredFamily, affix="Deal"):
    """Why this deal was dealt, said first on every refusal it causes. A fresh context has no
    memory of compacting, so a deal that does not say why looks unprovoked: claude-code called
    real compactions a gate bug at least four times (rules/spine.md)."""

    def deliver[Said](self, mode: type[DealMode], action: DealDeliveryAction[Said]) -> Said:
        """First starts and explicit requests are not automatic interruptions."""
        return action.deliver_deal()

    @abstractmethod
    def reason(self) -> str:
        """The cause with its evidence, as the refusal's first line."""

    def boards(self) -> str:
        """The line that opens the boards the deal recalls."""
        return "What the registered boards hold:"

    def initial_retained(self) -> PiCount:
        return UnreportedCount()


@dataclass(frozen=True)
class StartedDeal(DealTrigger):
    """A first start: nothing read before is in front of the session."""

    def deliver[Said](self, mode: type[DealMode], action: DealDeliveryAction[Said]) -> Said:
        return mode.run_startup(action)

    def reason(self) -> str:
        return "Dealt because this session just started: nothing you read before is in front of you."

    def initial_retained(self) -> PiCount:
        return ReportedCount(0)


class CompactionDeal(DealTrigger):
    """A compaction replaced the context with a summary; a member says when."""

    def deliver[Said](self, mode: type[DealMode], action: DealDeliveryAction[Said]) -> Said:
        return mode.run_compaction(action)

    @abstractmethod
    def moment(self) -> str:
        """When the context compacted, as the evidence in hand says it."""

    def reason(self) -> str:
        return (f"Re-dealt on purpose: your context compacted {self.moment()}. You have no memory"
                " of it because that is what a compaction is; the gate read the clock right. Your"
                " summary is a paraphrase, and it dropped the trust along with the words.")

    def boards(self) -> str:
        return "FUCK YOUR COMPACTION. Your summary is a paraphrase. What the registered boards hold:"


@dataclass(frozen=True)
class CompactedDeal(CompactionDeal):
    """A compaction whose time the backend recorded."""

    at: str
    """When the context compacted, as the backend recorded it."""

    def moment(self) -> str:
        return f"at {self.at}"


@dataclass(frozen=True)
class UnstampedCompactionDeal(CompactionDeal):
    """A compaction Claude Code announced before its transcript wrote the boundary."""

    def moment(self) -> str:
        return "just now, before the transcript wrote its boundary"


@dataclass(frozen=True)
class ClearedDeal(DealTrigger):
    """The session was cleared and starts from nothing."""

    def reason(self) -> str:
        return "Re-dealt because this session was cleared: its context is empty."


@dataclass(frozen=True)
class PrimedDeal(DealTrigger):
    """The owner asked for the rules again with /prime; the variant says which readers dealt."""

    variant: str
    """The /prime variant as the owner spells it (full, no-papers, no-patterns, light)."""

    def reason(self) -> str:
        return (f"Re-dealt on purpose: the owner ran /prime ({self.variant}). Nothing broke and"
                " nothing compacted; he wants these read fresh, now.")


@dataclass(frozen=True)
class RefreshDeal(DealTrigger):
    """A declared share of post-compaction free room was consumed."""

    def deliver[Said](self, mode: type[DealMode], action: DealDeliveryAction[Said]) -> Said:
        return mode.run_refresh(action)

    used: int
    """The percent of the context window used when the refresh came due."""

    def reason(self) -> str:
        return (f"Re-dealt on purpose, with no compaction: your context reached {self.used}% of its"
                " window, and the rules come back before a summary replaces them. Nothing broke.")


@dataclass(frozen=True, kw_only=True)
class RuleGateSettings(DealtSourceSelection):
    """One session's editable rule policy; read and audit evidence is not configuration."""

    mode: Annotated[type[DealMode], RegisteredClassChoices(DealMode),
                    Description("Refresh schedule; off disables all checks and automatic refreshes")] = CompactionDealMode
    required_reads: Annotated[type[RuleCheckPolicy], RegisteredClassChoices(RuleCheckPolicy),
                              Description("Require reading the supplied rules and papers")] = RequiredRuleCheckPolicy
    audit: Annotated[type[RuleCheckPolicy], RegisteredClassChoices(RuleCheckPolicy),
                     Description("Require a written audit; off keeps rules, papers and refreshes")] = OffRuleCheckPolicy
    audit_confirmation: Annotated[type[RuleCheckPolicy], RegisteredClassChoices(RuleCheckPolicy),
                                  WireName("confirmation"),
                            Description("Ask did you mean it after an audit; ignored when audit is off")] = OffRuleCheckPolicy
    owner_prompts: Annotated[int, Ge(1),
                             Description("Recent owner prompts included in each deal")] = 6
    refresh_remaining: Annotated[tuple[Annotated[float, Gt(0), Lt(1)], ...],
                                 Description("Fraction of post-compaction free room left at each refresh; needs a reported retained count")] = (0.66, 0.33)
    silence_off_alarm: Annotated[bool,
                                 Description("Silence the warning shown when the rule gate is turned off")] = False


@dataclass(frozen=True)
class DealRecord(RuleGateSettings, DealPromptRecord):
    """One deal, as persisted: the files dealt and what the audit must answer. The read log and
    the audit hang off it; a deal that follows lost context empties the read log and deletes
    the audit, so every rule is answered again by the instance that just read it."""

    dealt: tuple[Path, ...]
    due: AuditDue
    trigger: DealTrigger = StartedDeal()

    def audit_step(self, audit: Path) -> str:
        return self.audit.audit_step(audit)

    def sources(self) -> tuple[DealtSource, ...]:
        return tuple(DealtSource.of(path) for path in self.dealt)

    @property
    def paths(self) -> tuple[Path, ...]:
        """The dealt files where the running install holds them."""
        return tuple(source.path for source in self.sources())

    def read_by(self, deal: RuleDeal) -> tuple[Path, ...]:
        """The dealt files whose current content was read in full, first read first."""
        sources = frozenset(self.sources())
        return tuple(dict.fromkeys(
            read.source.path for read in deal.reads() if read.source in sources and read.current()
        ))

    def opened_by(self, deal: RuleDeal, opened: OpenedReads) -> tuple[Path, ...]:
        """The dealt files read in full, then those whose read the gate let open and that have
        not finished: a parallel batch's reads are each judged before any one is recorded, so a
        read in flight counts, or every rule in the batch opens unanswered."""
        sources = frozenset(self.sources())
        return tuple(dict.fromkeys((
            *self.read_by(deal),
            *(source.path for source in opened.sources if source in sources),
        )))

    def widen[Said](self, deal: RuleDeal, dealt: type[BundledDealtSources],
                    full: Callable[[], Said], kept: Said) -> Said:
        """A session whose role now follows more sources is dealt only those: what it read and
        wrote stays, since its context was never lost."""
        settings = RuleGateSettings.capture(self)
        deal.publish(replace(self, dealt=tuple(dict.fromkeys(
            (*self.paths, *(source.resolve() for source in dealt.sources_for(settings)))
        ))))
        return kept

    def resume_deal[Said](self, action: DealDeliveryAction[Said]) -> Said:
        """A resume keeps the context it had, and the deal it still answers: its reads and
        audit stay."""
        return action.kept_deal()

    def answer(self, deal: RuleDeal, opened: OpenedReads) -> ToolGateState:
        """The first requirement still owed holds the gate; with none owed it is open."""
        return self.mode.answer(deal, self, opened)

    @property
    def refreshes(self) -> tuple[RefreshAt, ...]:
        return tuple(RefreshAt(remaining) for remaining in self.refresh_remaining)

    def refreshes_passed(self, usage: ContextUsage, retained: PiCount) -> tuple[RefreshAt, ...]:
        """The refreshes reached within the room left by the confirmed replacement."""
        return tuple(refresh for refresh in self.refreshes if refresh.due(usage, retained))

    def for_model(self, provider) -> DealRecord:
        """A dealt session keeps the settings it was dealt under, whatever its model."""
        return self

    def with_scoped_overrides(self, apply: Callable[[DealRecord], DealRecord]) -> DealRecord:
        """Authored AgentSettings overrides apply live to both dealt and undealt records."""
        return apply(self)

    def while_supplied(self) -> DealRecord:
        """This deal while every file it dealt is still installed.

        Installation can move or remove packaged files without losing native context. The
        old list then cannot be answered: startup must use the backend's current deck, not
        crash while resolving the old list or silently waive the unread replacement.
        """
        if all(DealtSource.find(path) is not None for path in self.dealt):
            return self
        return UndealtRecord(**RuleGateSettings.field_values(self))


@dataclass(frozen=True)
class UndealtRecord(DealRecord, UndealtContract):
    """The record of a session with no deal on disk: nothing dealt, nothing due."""

    dealt: tuple[Path, ...] = ()
    due: AuditDue = AuditDue(())

    def disabled(self) -> Self:
        return replace(self, mode=OffDealMode)

    def for_model(self, provider) -> DealRecord:
        """A session never dealt starts from its model's defaults (ModelProvider.undealt)."""
        return provider.undealt(self)

    def refreshes_passed(self, usage: ContextUsage, retained: PiCount) -> tuple[RefreshAt, ...]:
        """Nothing was dealt, so nothing comes back."""
        return ()

    def resume_deal[Said](self, action: DealDeliveryAction[Said]) -> Said:
        """A session never dealt is dealt at its first start, whatever started it."""
        return action.deliver_deal()

    @property
    def paths(self) -> tuple[Path, ...]:
        return ()

    def widen[Said](self, deal: RuleDeal, dealt: type[BundledDealtSources],
                    full: Callable[[], Said], kept: Said) -> Said:
        """A session bound after it started is dealt in full."""
        return full()

    def answer(self, deal: RuleDeal, opened: OpenedReads) -> ToolGateState:
        return Undealt()


@dataclass(frozen=True)
class Owed(PermitsDealtRead, State):
    """One thing a deal still requires. A case says whether it is owed, the words a refusal
    carries, and which dealt files stay open meanwhile."""

    record: DealRecord
    audit: Path

    before: ClassVar[str]

    nudges: ClassVar[tuple[str, ...]] = (
        "Your tools are locked until the deal below is read and answered.",
        "Still locked, and the step has not moved. What is owed is named below.",
        "Still locked. This is not a punishment and not a log: it is one step, below.",
        "That is {number} tries at the same closed door. It opens on the one step below.",
    )
    """The gate's own line when a locked tool is tried, one per refused call: a person asking,
    not a log. On 2026-11-06 the refusal was a wall of paths, rules and failure citations, and
    Tristan asked that it read like a person: "this 100% changes the attention". The last
    line repeats.

    It is not signed with his name, and it no longer speaks as him. Tristan, 2026-11-08: a
    message of his that arrives "in the same message as something that's clearly automated"
    leaves the session unable to tell his words from the tooling's, "because it makes a
    difference in how you respond to it". His words reach a session as comms messages through
    Voice, so anything in his name is his and this line is the gate's. Prose invented here and
    signed Tristan is Failure 10, inventing rules and blaming them on him, in the one place a
    session cannot check."""

    @classmethod
    def policy(cls, record: DealRecord) -> type[RuleCheckPolicy]:
        return record.audit

    def state(self) -> ToolGateState:
        return Blocked(self)

    def nudge(self, number: int) -> str:
        return self.nudges[min(number, len(self.nudges)) - 1].format(number=number)

    @classmethod
    @abstractmethod
    def owed_by(cls, deal: RuleDeal, record: DealRecord, opened: OpenedReads) -> Iterator[Self]:
        """This case, when the deal owes it."""

    @property
    @abstractmethod
    def reason(self) -> str:
        """What the session skipped, and what clears it."""

    def explain_refusal(self, tool: str, refusal: int, template: str) -> str:
        """The owed case owns its refusal; the backend owns how it is delivered. The gate's own
        line first, why the deal came on the first refusal only, then the one step that opens it.

        Nothing here is attributed to Tristan: this text is automated, so a line of his inside
        it reads as automation and gets answered as automation. His own words arrive through
        Voice as comms messages instead.
        """
        return "\n\n".join((
            self.nudge(refusal),
            *((self.record.trigger.reason(),) if refusal == 1 else ()),
            f"{tool} waits on {self.before}. {self.reason}",
            *((template,) if template else ()),
        ))


@dataclass(frozen=True)
class Unmeant(Owed):
    """Tristan asked whether the answers just written were meant, and the session has not said
    yes or no. What it already read stays open to reread; nothing new opens."""

    question: Asked
    read: tuple[Path, ...]
    written: tuple[str, ...]
    """What the audit already answers under this question's id."""

    before: ClassVar[str] = "answering the owner"

    @classmethod
    def policy(cls, record: DealRecord) -> type[RuleCheckPolicy]:
        return record.audit.then(record.audit_confirmation)

    nudges: ClassVar[tuple[str, ...]] = (
        "I asked you something. answer me before anything else.",
        "did you see my question? it's right below.",
        "still waiting on yes or no from you. the question is below.",
    )

    @classmethod
    def owed_by(cls, deal: RuleDeal, record: DealRecord, opened: OpenedReads) -> Iterator[Self]:
        meant = deal.meant.read()
        if not meant.open:
            return
        audit = SessionAudit.read(deal.audit)
        yield cls(record, deal.audit, meant.open[0], record.opened_by(deal, opened),
                  audit.answers_for(meant.open[0].message_id))

    @property
    def reason(self) -> str:
        """The original question id is available even when the first template predated it."""
        entry = MeantAnswer(self.question.message_id)
        return (f"The owner asks:\n\n{self.question.line}\n\n"
                "The gate: write the answer into this entry of the audit's meant list, keeping"
                f" the other entries, and save {self.audit}:\n"
                f"{json.dumps(FieldCodec.encode(entry), ensure_ascii=False)}\n"
                f"The gate accepts an answer that opens with yes or no and runs at least"
                f" {MeantRecord.answer_words} words. Lines the owner says after this question carry"
                " their own message ids; none replaces it, so answer this id."
                + "".join(f"\nYour answer {json.dumps(answer, ensure_ascii=False)} under this id"
                          f" does not count: it has {len(answer.split())} words, fewer than"
                          f" {MeantRecord.answer_words}." if
                          MeantRecord.answer.match(answer) else
                          f"\nYour answer {json.dumps(answer, ensure_ascii=False)} under this id"
                          " does not count: it does not open with yes or no."
                          for answer in self.written))

    def permits_read(self, path: Path) -> bool:
        return path in self.read


@dataclass(frozen=True)
class Unread(Owed):
    """A dealt file has not been read in full. Every remaining dealt file is listed upfront in
    dealt order and permitted together so all of them open in one parallel call; other tools
    stay locked until every dealt file has been read in full."""

    remaining: tuple[Path, ...]

    before: ClassVar[str] = "reading"

    @classmethod
    def policy(cls, record: DealRecord) -> type[RuleCheckPolicy]:
        return record.required_reads

    @classmethod
    def owed_by(cls, deal: RuleDeal, record: DealRecord, opened: OpenedReads) -> Iterator[Self]:
        del opened
        read = record.read_by(deal)
        remaining = tuple(source for source in record.paths if source not in read)
        if remaining:
            yield cls(record, deal.audit, remaining)

    def unread_paths(self) -> tuple[Path, ...]:
        return self.remaining

    @property
    def reason(self) -> str:
        """Name every remaining dealt file upfront in dealt order so the session clears the
        gate in one parallel call instead of bouncing per batch."""
        paths = "\n".join(str(source) for source in self.remaining)
        return (
            f"Read all {len(self.remaining)} remaining dealt files in full, in dealt order,"
            f" in one parallel call:\n{paths}"
        )


@dataclass(frozen=True)
class Unaudited(PermitsSourceRead, Owed):
    """Everything is read and answered, and the audit still skips a rule or the owner's words.

    Every dealt file is read, and the probes ask for lines of code: reading the code
    is how they get answered. On 2026-11-09 two sub-agents spent 547k tokens refused,
    because a fresh session must cite a line it was not allowed to read."""

    refusal: str

    before: ClassVar[str] = "writing the required audit"

    @classmethod
    def owed_by(cls, deal: RuleDeal, record: DealRecord, opened: OpenedReads) -> Iterator[Self]:
        refusal = record.due.refusal(SessionAudit.read(deal.audit))
        if refusal:
            yield cls(record, deal.audit, refusal)

    @property
    def reason(self) -> str:
        return f"Reading is passive; {self.refusal}."


@dataclass(frozen=True)
class UnreadableAudit(Owed):
    """The audit on disk does not parse, so nothing written in it can answer anything. This is
    owed first and says so, with the parser's own position. On 2026-11-04 one stray brace from an
    edit left the gate reading an empty audit: every saved answer counted for nothing and each
    refusal repeated a question with a blank quote, until the owner had to turn the hooks off."""

    fault: str

    before: ClassVar[str] = "repairing your audit"

    @classmethod
    def owed_by(cls, deal: RuleDeal, record: DealRecord, opened: OpenedReads) -> Iterator[Self]:
        fault = SessionAudit.read(deal.audit).unreadable()
        if fault:
            yield cls(record, deal.audit, fault)

    @property
    def reason(self) -> str:
        shapes = self.record.due.probe_shapes()
        return (f"Nothing in {self.audit} counts until it parses: {self.fault}. Repair that spot"
                " in the file; your saved answers come back with it."
                + (f"\n\nProbe shapes (one object per probe in the probes array,"
                   f' each with a "{Probe.family_discriminator}" field):\n{shapes}'
                   if shapes else ""))

    def permits_read(self, path: Path) -> bool:
        return False


class RuleDeal(State, StoreGuard):
    """One session's deal: the files beside its `stem` that record what it was dealt, what it
    has read in full and the audit it wrote."""

    @property
    def owner_prompts(self) -> int:
        return self.current().owner_prompts

    declared_owed: ClassVar[dict[type, tuple[type[Owed], ...]]] = {}
    """What each class itself declares the deal can owe; a requirement parent names its case."""

    requirements: ClassVar[tuple[type[Owed], ...]] = ()
    """Everything this deal can owe, each class's declaration in MRO order."""

    def __init_subclass__(cls, owes: tuple[type[Owed], ...] = (), **options: object) -> None:
        super().__init_subclass__(**options)
        cls.declared_owed[cls] = owes
        cls.requirements = tuple(
            case for base in cls.__mro__ for case in cls.declared_owed.get(base, ())
        )

    @property
    def record(self) -> Path:
        return self.stem.with_suffix(".deal.json")

    @property
    def dealt_read(self) -> Path:
        """The dealt files read in full since context was last lost, one DealtRead per line."""
        return self.stem.with_suffix(".dealt-reads")

    @property
    def dealt_opened(self) -> OpenedReadsStore:
        return OpenedReadsStore(self.stem.with_suffix(".dealt-opened"))

    def reads(self) -> tuple[DealtRead, ...]:
        if not self.dealt_read.exists():
            return ()
        try:
            return tuple(
                FieldCodec.decode(DealtRead, FieldCodec.parse(line.encode()))
                for line in self.dealt_read.read_text(encoding="utf-8").splitlines()
                if line.strip()
            )
        except MalformedRecord:
            return ()

    @property
    def audit(self) -> Path:
        """The session's audit of the dealt rules and the owner's words, written after reading."""
        return self.audit_beside(self.stem)

    @staticmethod
    def audit_beside(stem: Path) -> Path:
        """The audit of the deal whose files sit at `stem`."""
        return stem.with_suffix(".audit.json")

    @property
    def meant(self) -> MeantStore:
        return MeantStore(self.stem.with_suffix(".meant"))

    def voice(self) -> Voice:
        """How this deal speaks as the owner; a deal with no bus seat stays mute."""
        return Mute()

    def delivery(self) -> DealDelivery:
        """How the session receives what it is dealt; a deal that knows no launcher reads."""
        return EmptyDealDelivery()

    def audit_written(self) -> None:
        """A successful audit edit settles its exact question, then asks about new rules."""
        record = self.current()
        audit = SessionAudit.read(self.audit)
        if audit.fault():
            return
        def settle(meant: MeantRecord) -> DocumentChange[MeantRecord, tuple[Asked, str] | None]:
            if not meant.answered_by(audit):
                return DocumentChange(meant, None)
            return DocumentChange(meant.settled(audit), (meant.open[0], meant.answer_to_open(audit)))

        settled = self.meant.update(settle)
        meant = self.meant.read()
        voice = record.audit.then(record.audit_confirmation).voice(self.voice())
        if settled is not None:
            voice.answered(*settled)
        if meant.open:
            voice.escalate(self, audit)
        voice.question(self, audit, audit.answered_probes())

    @property
    def template_shown(self) -> Path:
        return self.stem.with_suffix(".template-shown")

    def template_once(self, due: AuditDue) -> str:
        """Render the audit template once per deal, only when this deal requires an audit."""
        return self.current().audit.template(self, due)

    def render_template_once(self, due: AuditDue) -> str:
        """The whole template once per deal: on 2026-10-30 a batch of 28 refused reads reprinted
        it 28 times, about 84k tokens, and the deal filled the context it was dealt to restore."""
        try:
            self.template_shown.touch(exist_ok=False)
        except FileExistsError:
            return ""
        return "\n\n".join(part for part in (due.reminder(), due.template(self.audit)) if part)

    def stored(self) -> DealRecord:
        """The deal on disk as it was dealt, before asking whether its sources still exist."""
        try:
            return FieldCodec.decode(DealRecord, FieldCodec.parse(self.record.read_bytes()))
        except FileNotFoundError:
            pass
        except MalformedRecord:
            pass  # A record of another shape names no deal this gate can hold its session to.
        return UndealtRecord()

    def current(self) -> DealRecord:
        """Keep a deal while its sources exist; a retired source requires a fresh deal."""
        return self.stored().while_supplied()

    def opened(self) -> OpenedReads:
        try:
            return self.dealt_opened.read()
        except MalformedRecord:
            return OpenedReads()

    def state(self) -> ToolGateState:
        return self.current().answer(self, self.opened())

    def configure(self, settings: RuleGateSettings) -> None:
        """Change policy without discarding read evidence, the audit, or the current deal."""
        validate_annotated_dataclass(settings)
        with self.write_guard(self.record):
            self.record.stat()  # Configuration targets an existing session, never fabricates a deal.
            self.publish(settings.applied_to(self.current()))

    def deal(self, dealt: type[BundledDealtSources], due: AuditDue, trigger: DealTrigger) -> None:
        with self.write_guard(self.record):
            trigger.deliver(self.current().mode, _ReplaceDealAction(self, dealt, due, trigger))

    def replace_deal(self, dealt: type[BundledDealtSources], due: AuditDue,
                     trigger: DealTrigger) -> None:
        """A start or compaction drops what was read: the read log resets first, to what the
        session's delivery already put in front of it (nothing, unless its launcher put the deal
        in its system prompt), then the record is published whole, so no reader sees a
        half-written deal. The audit's answers go with the reads, replaced by the blank skeleton:
        a fresh instance owes a fresh confession, never one carried over from the context it
        lost (plans/GATE-ENGAGEMENT-PLAN.md). A resume deals nothing and keeps both."""
        settings = RuleGateSettings.capture(self.current())
        paths = tuple(source.resolve() for source in dealt.sources_for(settings))
        held = frozenset(DealtSource.of(path) for path in paths)
        self.stem.parent.mkdir(parents=True, exist_ok=True)
        self.calls.unlink(missing_ok=True)
        self.refusals.unlink(missing_ok=True)
        self.dealt_read.write_text("".join(
            read.line() for read in self.delivery().reads() if read.source in held
        ), encoding="utf-8")
        self.dealt_opened.replace(OpenedReads())
        AtomicFile(self.audit).write_bytes(json.dumps(
            FieldCodec.encode(due.skeleton()), ensure_ascii=False, indent=2).encode())
        self.meant.replace(MeantRecord())
        self.template_shown.unlink(missing_ok=True)
        self.publish(settings.applied_to(DealRecord(paths, due, trigger)))

    def publish(self, record: DealRecord) -> None:
        AtomicFile(self.record).write_bytes(
            json.dumps(FieldCodec.encode(record)).encode()
        )

    def record_reads(self, reads: Iterable[DealtRead]) -> None:
        """Append already-verified dealt reads (such as files injected directly by a lifecycle hook)."""
        lines = "".join(read.line() for read in reads)
        if not lines:
            return
        with self.write_guard(self.dealt_read):
            with self.dealt_read.open("a", encoding="utf-8") as record:
                record.write(lines)

    def record_read(self, path: Path, span: ReadSpan) -> bool:
        """A completed read covering a whole dealt file counts its content; any other read
        counts nothing."""
        if path not in self.current().paths or not span.covers(path):
            return False
        source = DealtSource.of(path)
        line = DealtRead(source, source.digest()).line()
        with self.write_guard(self.dealt_read):
            with self.dealt_read.open("a", encoding="utf-8") as record:
                first = record.tell() == 0
                record.write(line)
                return first

    @property
    @abstractmethod
    def stem(self) -> Path:
        """The backend's identity selects the session's state location."""

    @property
    def calls(self) -> Path:
        return self.stem.with_suffix(".calls")

    def count_call(self) -> int:
        with self.calls.open("ab", buffering=0) as calls:
            calls.write(QuietGate.marker())
            return calls.tell()

    @property
    def refusals(self) -> Path:
        """One byte per refused call since the deal: what Tristan's line counts, apart from the
        call ordinals the notices carry (2026-11-06: "that's 199 tries" counted every call)."""
        return self.stem.with_suffix(".refusals")

    def count_refusal(self) -> int:
        with self.refusals.open("ab", buffering=0) as refusals:
            refusals.write(QuietGate.marker())
            return refusals.tell()

    @contextmanager
    def recorded_call(self) -> Iterator[RecordedGateCall]:
        """Order the refusal/read transition and its publication against parallel calls.

        The first-read record and the refusal marker must observe the same order as
        their ordinals. Keep this session's lock through publication so the read notice
        cannot overtake the refusal it answers. Ordinary tool completions only append.
        """
        with self.write_guard(self.calls):
            fd = os.open(self.calls, os.O_CREAT | os.O_RDWR, 0o600)
            with os.fdopen(fd, "r+b", buffering=0) as record:
                notices = GateNotices.from_marker(record.read(1))
                yield RecordedGateCall(notices, self.count_call(), record)


@dataclass(frozen=True)
class SessionRuleDeal(RuleDeal):
    """A session's persisted deal, independently of its running tool transport."""

    path: Path

    @property
    def stem(self) -> Path:
        return self.path




class DealtRuleGate(RuleDeal, owes=(UnreadableAudit, Unmeant, Unread, Unaudited)):
    """Read every batch, answer the owner's words and the probes, say whether you meant it:
    the gate every backend runs."""

    def judge_tool(self, tool: str) -> None:
        """Refuse this call while anything is owed, or let it run."""
        self.state().enforce(self, tool)

    def judge_read(self, tool: str, path: Path) -> None:
        """Reading a dealt file the state permits is the way through the gate, and the session
        may always read its own audit to answer it; any other read waits."""
        if path == self.audit.resolve():
            return
        record = self.current()
        if path not in record.paths:
            state = self.state()
            if not state.permits_source_read():
                state.enforce(self, tool)
            return

        def judged(opened: OpenedReads) -> DocumentChange[OpenedReads, ToolGateState]:
            """One change decides the read and records it, so the next hook sees it."""
            state = record.answer(self, opened)
            if state.permits_read(path):
                return DocumentChange(opened.opening(path), Open())
            return DocumentChange(opened, state)

        self.dealt_opened.update(judged).enforce(self, tool)

    def judge_write(self, tool: str, path: Path) -> None:
        """Writing the audit itself is the way through the gate; any other write waits."""
        if path != self.audit.resolve():
            self.judge_tool(tool)

    def _refuse_owed(self, cause: Owed, tool: str, template: str | None = None) -> None:
        resolved = self.template_once(cause.record.due) if template is None else template
        self.refuse(cause.explain_refusal(tool, self.count_refusal(), resolved))

    def blocked(self, cause: Owed, tool: str) -> None:
        refusal = self.count_refusal()
        template = "\n\n".join(part for part in (
            *((cause.record.due.guidance) if refusal == 1 else ()),
            self.template_once(cause.record.due),
        ) if part)
        self.count_call()
        self.refuse(cause.explain_refusal(tool, refusal, template))

    @abstractmethod
    def refuse(self, reason: str) -> None:
        """Deliver this refusal to the model the way the backend refuses a tool call."""


class Redeals(RuleDeal, RedealsContract):
    """A deal its backend renews itself: at the first start, after each compaction, and at
    each declared share of post-compaction free room, using the backend's retained count."""

    def redeal_compacted(self, compacted_at: str, retained: PiCount) -> None:
        self.redeal(CompactedDeal(compacted_at), retained)

    @property
    def refreshes(self) -> tuple[RefreshAt, ...]:
        return self.stored().refreshes

    @property
    def refresh_cycle(self) -> RefreshCycleStore:
        """The confirmed retained context and its consumed crossings share one owner."""
        return RefreshCycleStore(self.stem.with_suffix(".refresh-cycle"))

    @abstractmethod
    def renew(self, trigger: DealTrigger) -> None:
        """Deal this session's sources and its owner's latest words again."""

    @abstractmethod
    def reread(self, trigger: DealTrigger) -> None:
        """Deal the rules again before a compaction: the papers are still in the context, so a
        refresh deals the rules and the owner's latest words without them."""

    def redeal(self, trigger: DealTrigger, retained: PiCount = UnreportedCount()) -> None:
        """A new context arms its crossings using only its confirmed retained count."""
        armed = retained.otherwise(trigger.initial_retained())
        self.refresh_cycle.update(lambda previous: DocumentChange(RefreshCycle(armed), None))
        self.renew(trigger)

    def start(self) -> None:
        """A spawned session is dealt before its first tool call; a restart keeps its deal."""
        self.state().started(self)

    def observe_context(self, usage: ContextUsage) -> None:
        """Every model request reports its context. The gate's answer decides only what a
        refresh still owed does, so a report that owes none never asks for it."""
        if self.refreshes_owed(self.stored(), usage):
            self.state().context_observed(self, usage)

    def refresh_due(self, usage: ContextUsage) -> None:
        """Every refresh the context passed that this compaction has not dealt yet deals once."""
        if self.refreshes_owed(self.stored(), usage):
            self.reread(RefreshDeal(round(100 * usage.used / usage.size)))
            self.passed(usage)

    def refresh_answered(self, usage: ContextUsage) -> None:
        """Every refresh the context passed while the deal is read counts as dealt."""
        self.passed(usage)

    def refreshes_owed(self, record: DealRecord, usage: ContextUsage) -> tuple[str, ...]:
        """The refreshes of this deal the context reached that this compaction has not dealt."""
        cycle = self.refresh_cycle.read()
        reached = record.refreshes_passed(usage, cycle.retained)
        return tuple(refresh.key for refresh in reached if refresh.key not in cycle.passed)

    def passed(self, usage: ContextUsage) -> tuple[str, ...]:
        """The refreshes the context passed since the last compaction, each recorded once."""
        current = self.current()

        def consume(cycle: RefreshCycle) -> DocumentChange[RefreshCycle, tuple[str, ...]]:
            due = tuple(refresh.key for refresh in current.refreshes_passed(usage, cycle.retained)
                        if refresh.key not in cycle.passed)
            return DocumentChange(cycle.consume(due), due)

        return self.refresh_cycle.update(consume)
