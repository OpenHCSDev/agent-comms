"""Rule-deal audit records, read receipts, and audit stores."""

from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import ClassVar

from agent_comms.execution.context_reading import ContextUsage
from agent_comms.execution.pi_counts import PiCount, UnreportedCount
from agent_comms.nominal.field_codec import FieldCodec, MalformedRecord, MessageId
from agent_comms.projects.repo import Repo
from agent_comms.projects.rule_probes import Probe, ProbeContext
from agent_comms.storage.locked_store import LockedStore
from agent_comms.storage.store_files import DependentStateTier, SingleFileStore
from agent_comms.team.prompt_reads import DealtSource
from agent_comms.team.rule_file import RuleFile


@dataclass(frozen=True)
class OpenedReads:
    """The dealt files the gate let a read open since context was last lost, in order. A
    parallel batch's reads are each judged before any one completes, so the gate counts what
    it opened, not only what finished."""

    sources: tuple[DealtSource, ...] = ()

    def opening(self, path: Path) -> OpenedReads:
        return OpenedReads((*self.sources, DealtSource.of(path)))


@dataclass(frozen=True, slots=True)
class OpenedReadsStore(SingleFileStore, LockedStore[OpenedReads], DependentStateTier):
    """One session's opened reads beside its deal. Each read is judged and recorded in one
    change, so concurrent hooks see every read opened before theirs."""

    record_type = OpenedReads

    def empty(self) -> OpenedReads:
        return OpenedReads()


@dataclass(frozen=True)
class Asked:
    """One line the gate published in the owner's voice: its original message and what it said.
    A refusal repeats these words rather than quoting the audit as it stands now, so the session
    sees the row this id asked about. On 2026-11-04 a session answered four ids about the wrong
    rows, because every refusal quoted the audit's newest answer under the old id."""

    message_id: MessageId
    line: str = "did you mean it?"


@dataclass(frozen=True)
class MeantRecord:
    """Whether the session meant its answers: the probes already asked about, and the open
    question with each line said after it, oldest first. No open question owes nothing.

    Tristan, 2026-10-30, after asking a session that had just read every rule "did you mean
    it?" and watching it answer "I'm going to go look at this now": every batch it answers is
    followed by that question, and the next file stays shut until it says yes or no. A dodge
    gets "fuck you"; a dodge after that gets its own words quoted back, because the second one,
    with the quote and "it's literally your default", is what made his session talk to him."""

    asked: frozenset[str] = frozenset()
    open: tuple[Asked, ...] = ()

    question: ClassVar[str] = Asked.line
    answer: ClassVar[re.Pattern[str]] = re.compile(r"^[\W_]*(yes|yeah|yep|yup|no|nope)\b", re.I)
    answer_words: ClassVar[int] = 12

    def answered_by(self, audit: SessionAudit) -> bool:
        """Only this open question's explanatory audit answer settles its commitment."""
        return bool(self.open and self.answers_in(audit.answers_for(self.open[0].message_id)))

    @classmethod
    def answers_in(cls, words: tuple[str, ...]) -> tuple[str, ...]:
        return tuple(word for word in words
                     if cls.answer.match(word) and len(word.split()) >= cls.answer_words)

    def covering(self, answered: frozenset[str]) -> MeantRecord:
        """An open question covers every probe answered while it stands: nothing new opens until
        it is answered. Asking again would replace it,
        and the session's answer must name the question it read. On 2026-11-02 pi-teammate
        answered "Yes" four times while each audit edit replaced the question it named."""
        return replace(self, asked=self.asked | answered) if self.open else self

    def asking(self, probes: frozenset[str], asked: Asked) -> MeantRecord:
        return replace(self, asked=self.asked | probes, open=(asked,))

    def settled(self, audit: SessionAudit) -> MeantRecord:
        if not self.answered_by(audit):
            raise ValueError("No explanatory audit answer names the open question")
        return replace(self, open=())

    def answer_to_open(self, audit: SessionAudit) -> str:
        """The audit's first explanatory answer naming the open question."""
        return self.answers_in(audit.answers_for(self.open[0].message_id))[0]

    def said(self, asked: Asked) -> MeantRecord:
        return replace(self, open=(*self.open, asked))

    def next_line(self, audit: SessionAudit) -> str:
        """The first dodge is told off; later ones quote the audit's own probe answer."""
        if len(self.open) == 1:
            return "fuck you"
        quoted = audit.last_said(audit.answered_probes())
        return (f"> {quoted}\n\n" if quoted else "") + "fuck you. it's literally your default"


@dataclass(frozen=True, slots=True)
class MeantStore(SingleFileStore, LockedStore[MeantRecord], DependentStateTier):
    """One session's questions beside its deal. A parallel batch's hooks each decide under the
    lock, so one dodge is answered once, not once per refused call."""

    record_type = MeantRecord

    def empty(self) -> MeantRecord:
        return MeantRecord()


@dataclass(frozen=True)
class OwnerWordsAnswer:
    """One of the owner's own prompts the deal showed, and what the session is doing about it."""

    words: str
    doing: str

    def acts(self) -> bool:
        """An answer that names no action is not an answer."""
        return bool(self.doing.strip())


@dataclass(frozen=True)
class MeantAnswer:
    """The session's own written commitment to one exact published question."""

    asked: MessageId
    answer: str = ""


@dataclass(frozen=True)
class SessionAudit:
    """The session's owner actions, probe answers and question commitments, decoded once."""

    owner_words: tuple[OwnerWordsAnswer, ...]
    meant: tuple[MeantAnswer, ...] = field(default=(), kw_only=True)
    probes: tuple[Probe, ...] = field(default=(), kw_only=True)

    @classmethod
    def read(cls, path: Path) -> SessionAudit:
        """The audit on disk; one that is absent or does not decode answers nothing and says so."""
        try:
            return FieldCodec.decode(cls, FieldCodec.parse(path.read_bytes()))
        except FileNotFoundError:
            return AbsentAudit(())
        except MalformedRecord as error:
            return UndecodableAudit((), str(error))

    def fault(self) -> str:
        """Why nothing written here can answer anything; a decoded audit has no such fault."""
        return ""

    def unreadable(self) -> str:
        """Why the file on disk is not an audit at all. A missing audit is not this: the deal
        writes it, and a blank one is simply unanswered."""
        return ""

    def answers_for(self, question: MessageId) -> tuple[str, ...]:
        """Written answers naming this question, in the session's original order."""
        return tuple(entry.answer for entry in self.meant if entry.asked == question)

    def answered_probes(self) -> frozenset[str]:
        """The probes this audit answers, by name; the gate judges each answer separately."""
        return frozenset(probe.declared_name for probe in self.probes if probe.text().strip())

    def last_said(self, probes: frozenset[str]) -> str:
        """The last nonempty line of the session's own answer to one of these probes, bounded."""
        return next((line.strip()[:200] for probe in reversed(self.probes)
                     if probe.declared_name in probes
                     for line in probe.text().splitlines() if line.strip()), "")

    def his_question(self, probes: frozenset[str]) -> str:
        """His question quotes the session's own answer and asks; it never narrates what the
        session did. An audit that says nothing hears the question alone."""
        statement = self.last_said(probes)
        return f"> {statement}\n\n{MeantRecord.question}" if statement else MeantRecord.question


class AbsentAudit(SessionAudit):
    """No audit is on disk."""

    def fault(self) -> str:
        return "no audit is written"


@dataclass(frozen=True)
class UndecodableAudit(SessionAudit):
    """A file that is not a SessionAudit."""

    error: str

    def fault(self) -> str:
        return f"the audit does not decode: {self.error}"

    def unreadable(self) -> str:
        return self.fault()


@dataclass(frozen=True)
class AuditDue:
    """What the deal requires the audit to answer: the prompts shown, then the probes."""

    owner_words: tuple[str, ...]
    """The owner's prompts exactly as the deal showed them, each occurrence once."""
    repos: tuple[Repo, ...] = ()
    """The team's registered repositories when the deal was dealt, where a probe's cited
    file:line is read. Recorded with the deal because the gate answers from the audit on
    every tool call, long after the registry snapshot that knew them."""

    guidance: tuple[str, ...] = ()
    """Role instructions accompanying this deal, separate from the human's words."""

    def reminder(self) -> str:
        """His last words, shown once with the template; the audit carries them after."""
        return "\n\n".join(
            f"The owner told you, verbatim:\n{words}\nYou did not." for words in self.owner_words[-1:]
        )

    def skeleton(self) -> SessionAudit:
        """The audit owed before anything is answered: every prompt, every field blank.
        A deal writes it in place of the audit it drops, so the file a session fills always
        exists in the right shape: on 2026-11-02 compacted sessions met a missing audit, the
        template already scrolled away, and rebuilt the format wrong from memory."""
        return SessionAudit(
            owner_words=tuple(OwnerWordsAnswer(words, "") for words in self.owner_words),
        )

    def probe_shapes(self) -> str:
        """Each owed probe's question beside the shape its answer takes.

        The blank audit shows ``probes: []`` and nothing about what belongs in it, while
        ``meant`` has had its declaration-derived shape printed all along. rule_probes.py is
        unreadable until the audit parses, so the only documentation left was a sequence of
        type errors that each give away half the answer: a tagged object is told the
        discriminator is wrong, a bare string is told it wants an object. On 2026-11-08 that
        cost four sessions an hour between them. Same family, same derivation, both fields."""
        return "\n".join(
            f"{probe.declared_name}: {probe.question}\n"
            + json.dumps(FieldCodec.record_schema(probe), ensure_ascii=False)
            for probe in Probe.owed(self.owner_words)
        )

    def template(self, audit_path: Path) -> str:
        """Render the required answers from their declarations, not another JSON schema."""
        audit = self.skeleton()
        return "\n\n".join(
            (
                "When a question arrives, add its exact id and your explanatory answer to meant."
                " Each entry has this declaration-derived shape: "
                + json.dumps(FieldCodec.record_schema(MeantAnswer), ensure_ascii=False),
                "Every probe this deal owes, one object each in probes, each naming its member"
                f' in a {Probe.family_discriminator} field, as in'
                f' {{"{Probe.family_discriminator}": "prior", ...}}:\n' + self.probe_shapes(),
                f"The deal wrote this SessionAudit blank to {audit_path}; fill quote, does, why and"
                " doing in place (write it whole if the file is gone), keeping every rule name and"
                " quoted words unchanged. Doing names your current action; probes come after:\n"
                + json.dumps(FieldCodec.encode(audit), ensure_ascii=False, indent=2),
            )
        )

    def refusal(self, audit: SessionAudit) -> str:
        """Why this audit does not answer the deal, or nothing when it does: every shown prompt
        is answered by its own words with an action, and every owed probe costs its look."""
        if fault := audit.fault():
            return fault
        if idle := [answer.words for answer in audit.owner_words if not answer.acts()]:
            return "the audit names no action for: " + self.quoted(idle)
        unanswered = Counter(self.owner_words) - Counter(
            answer.words for answer in audit.owner_words
        )
        if unanswered:
            return ("the audit does not answer the owner's prompts, each copied exactly as this"
                    " JSON string into owner_words.words: " + self.quoted(unanswered.elements()))
        return self.probe_refusal(audit)

    def probe_refusal(self, audit: SessionAudit) -> str:
        """Why the audit's probes do not answer them: one answer per probe, each checked against
        what the rules cannot supply, and none mostly copied from the rules or another answer."""
        if missing := Probe.missing(audit.probes, self.owner_words):
            return "the audit answers no " + "; no ".join(
                f"{probe.declared_name} probe: {probe.question}" for probe in missing)
        dealt = tuple(f"{rule.wakeup}\n{rule.body}" for rule in RuleFile.packaged())
        faults = []
        for answer in audit.probes:
            others = tuple(other.text() for other in audit.probes if other is not answer)
            try:
                cwd = Path.cwd()
            except FileNotFoundError:
                faults.append("the session's working directory no longer exists; start a new session")
                break
            context = ProbeContext(self.owner_words, cwd, self.repos, (*dealt, *others))
            if fault := answer.fault(context):
                faults.append(f"its {answer.declared_name} probe does not answer: {fault}")
        return "; ".join(faults)

    @staticmethod
    def quoted(words: Iterable[str]) -> str:
        """Prompts as JSON strings: the quotes bound the exact text, so punctuation a refusal
        sentence adds after them is never copied in (2026-11-02: two sessions copied a period)."""
        return ", ".join(json.dumps(text, ensure_ascii=False) for text in words)


@dataclass(frozen=True)
class RefreshAt:
    """Deal the rules again, once per compaction, when the context left falls to `remaining`
    of the window the backend itself reports."""

    remaining: float

    def due(self, usage: ContextUsage, retained: PiCount) -> bool:
        """Only measured, positive post-compaction room can cross a relative threshold."""
        return any(
            usage.size > count.count
            and usage.size - usage.used <= self.remaining * (usage.size - count.count)
            for count in retained.present()
        )

    @property
    def key(self) -> str:
        return f"{self.remaining}"


@dataclass(frozen=True)
class RefreshCycle:
    """The retained count and consumed crossings from one successful replacement.

    An unreported retained count leaves the budget unknown. Ordinary usage reports,
    restarts and aborted compactions cannot manufacture or move this baseline.
    """

    retained: PiCount = field(default_factory=UnreportedCount)
    passed: frozenset[str] = frozenset()

    def consume(self, keys: tuple[str, ...]) -> RefreshCycle:
        return replace(self, passed=self.passed.union(keys))


@dataclass(frozen=True, slots=True)
class RefreshCycleStore(SingleFileStore, LockedStore[RefreshCycle], DependentStateTier):
    """One session's relative refresh budget and once-per-crossing receipts."""

    record_type = RefreshCycle

    def empty(self) -> RefreshCycle:
        return RefreshCycle()
