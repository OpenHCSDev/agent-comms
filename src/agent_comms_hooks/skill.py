"""At session start, resume and compaction, write a bound session's sources, order them read
once, and deal the reminder deck.

Every bound collaborator reads the same papers, rules, voice, failure record, shared skill
and NRA pattern catalog. Explicit prime variants select material, never a rank; a rung file
is read when a source verdict cites its pattern ID. Claude Code caps injected hook text at
10,000 characters and the sources are far longer, so they go into parts beside the transcript
and the hook injects the order to read each part, once; the read gate refuses every other tool
until each part is read. The reminder hook then puts one short slice inline every few tool calls.
"""

from __future__ import annotations

import inspect
import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import ClassVar

from agent_comms.cli_bridges.claude_transcript import ClaudeJsonLines
from agent_comms.cli_bridges.hook_read_gate import BoundTranscriptWords, TranscriptWords
from agent_comms.cli_bridges.session_watch import WatchClaim
from agent_comms.comms import Comms
from agent_comms.nominal.class_fact import ClassFact
from agent_comms.nominal.declared_family import DeclaredFamily
from agent_comms.planning.held_orders import HeldOrders
from agent_comms.projects.slop import Slop
from agent_comms.registry.registry_document import RegistrySnapshot
from agent_comms.team.dealt_sources import DealtSources, DealtSourceSelection
from agent_comms.team.package import TeamPackage
from agent_comms.team.pattern_sources import PostmortemFailure
from agent_comms.team.deal_delivery import (
    DealDelivery,
    EmptyDealDelivery,
    SystemPromptDelivery,
)
from agent_comms.team.rule_deal import (
    ClearedDeal,
    CompactedDeal,
    CompactionDeal,
    DealTrigger,
    PrimedDeal,
    StartedDeal,
    TupleDealDeliveryAction,
    UnstampedCompactionDeal,
)
from agent_comms.team.rule_deal_audit import AuditDue
from agent_comms.team.rule_file import RuleFile
from agent_comms_hooks import ClaudeSubagentHook


class DeckReader(DealtSources):
    """The shared sources every bound collaborator reads, on both native and CLI backends.

    Explicit prime variants change which material is reread, never who may act.
    """

    deck_suffix: ClassVar[str] = ".deck.json"
    """The one shared deck beside each session's transcript."""
    @ClassFact
    def slice_chars(cls: type[DeckReader]) -> int:
        """Whole wake-ups declare the inline packing width; paragraphs split at their lines.

        A rule cannot be cut before its punchline. Its declared text, not a separately
        maintained character count, therefore supplies the width for every reader.
        """
        return max(map(len, cls.tells()))

    @classmethod
    def proofs(cls) -> tuple[Path, ...]:
        """The papers every rule is a consequence of, read before any rule."""
        return TeamPackage.paper()

    @classmethod
    def patterns(cls) -> tuple[Path, ...]:
        """The pattern catalog every collaborator reads after the proofs and rules: each copy
        it is about to write, and its inheritance repair."""
        return (TeamPackage.patterns(),)

    @classmethod
    def rules(cls) -> tuple[RuleFile, ...]:
        return RuleFile.packaged()

    @classmethod
    def catalog_rungs(cls) -> tuple[Path, ...]:
        """The NRA catalog's worked cases, dealt after its index: each is real slop from these
        repositories beside the clean form that replaced it, the few-shot the rules only state.
        Tristan, 2026-11-06: "the nra slop catalog with examples ... its actionable few shot"."""
        return tuple(sorted(path for path in Slop.catalog().glob("*.md") if path.name != "README.md"))

    @classmethod
    def streams(cls) -> tuple[tuple[str, ...], ...]:
        """Interleave the shared voice, pattern catalog, rules and failure catalog."""
        patterns = tuple(paragraph for path in cls.patterns()
                           for paragraph in cls.paragraphs(path.read_text(encoding="utf-8")))
        return tuple(stream for stream in (cls.voice(), patterns, cls.tells(), cls.failures())
                     if stream)

    def header(self, start: DeckStart, trigger: DealTrigger, comms: Comms,
               snapshot: RegistrySnapshot) -> str:
        """Retained work, not a hierarchy of which reader is permitted to judge it."""
        return start.held(trigger, comms, snapshot)

    def deaf(self, session: str) -> tuple[str, ...]:
        deaf = WatchClaim(session).deaf()
        return (deaf.line(),) if deaf is not None else ()

    @classmethod
    def slices(cls) -> list[str]:
        """One slice of each stream per round, so the shortest stream comes back every round
        and the longest runs through once. The failures are the habits caught so far; they are
        called out by name, repeatedly."""
        streams = cls.streams()
        rounds = max(len(stream) for stream in streams)
        return [stream[number % len(stream)] for number in range(rounds) for stream in streams]

    @classmethod
    def voice(cls) -> tuple[str, ...]:
        return cls.paragraphs(TeamPackage.voice().read_text(encoding="utf-8"))

    @classmethod
    def tells(cls) -> tuple[str, ...]:
        return tuple(rule.reminder for rule in cls.rules())

    @classmethod
    def failures(cls) -> tuple[str, ...]:
        return tuple(f"Recorded failure {line}" for line in PostmortemFailure.catalog().splitlines())

    @classmethod
    def sources(cls) -> tuple[Path, ...]:
        """One source order for every collaborator and every backend."""
        return cls.sources_for(DealtSourceSelection())

    @classmethod
    def sources_for(cls, selection: DealtSourceSelection) -> tuple[Path, ...]:
        """Compose only the enabled bundled decks plus any user-configured local sources."""
        items: list[Path] = []
        if selection.include_papers:
            items.extend(cls.proofs())
        if selection.include_rules:
            items.extend(rule.path for rule in cls.rules())
        if selection.include_voice:
            items.append(TeamPackage.voice())
            items.append(Path(inspect.getfile(PostmortemFailure)))
        if selection.include_team_skill:
            items.append(TeamPackage.skill())
        if selection.include_patterns:
            items.append(Slop.catalog() / "README.md")
            items.extend(cls.catalog_rungs())
            items.extend(cls.patterns())
        items.extend(selection.expand_custom_sources())
        return tuple(dict.fromkeys(items))

    @classmethod
    def paragraphs(cls, text: str) -> tuple[str, ...]:
        """Blank-line paragraphs; a heading stays with the paragraph it introduces, and a
        paragraph longer than one slice splits at its line breaks."""
        found: list[str] = []
        heading = ""
        for block in (block.strip() for block in text.split("\n\n")):
            if block.startswith("#"):
                heading = f"{heading}{block}\n"
            elif block:
                found.extend(cls.sliced(heading + block))
                heading = ""
        return tuple(found)

    @classmethod
    def sliced(cls, paragraph: str) -> tuple[str, ...]:
        """Consecutive whole lines of a paragraph, each run within `slice_chars`."""
        runs: list[str] = []
        for line in paragraph.splitlines():
            if runs and len(runs[-1]) + 1 + len(line) <= cls.slice_chars:
                runs[-1] += "\n" + line
            else:
                runs.append(line)
        return tuple(runs)


class RulesOnly(DeckReader):
    """A refresh dealt before any compaction: the papers are still in the context word for word,
    so it deals the rules, the voice and the failures again, never the papers a second time."""

    @classmethod
    def proofs(cls) -> tuple[Path, ...]:
        return ()


class PatternFree(DeckReader):
    """A prime asked for mid-context without the pattern catalog, so it does not fill the window."""

    @classmethod
    def patterns(cls) -> tuple[Path, ...]:
        return ()


class LightReader(RulesOnly, PatternFree):
    """Explicitly reread rules without papers or pattern catalog, independent of authority."""


class Prime(DeclaredFamily):
    """An explicit material selection over the one shared deal, never a role selector."""

    reader: ClassVar[type[DeckReader]]

    @classmethod
    def trigger(cls) -> PrimedDeal:
        """Why this variant's deal was dealt: the owner asked for it by this variant's name."""
        return PrimedDeal(cls.declared_name)


class FullPrime(Prime, declared_name="full"):
    """The same complete source set as a start or compaction."""

    reader = DeckReader


class PaperlessPrime(Prime, declared_name="no-papers"):
    reader = RulesOnly


class PatternlessPrime(Prime, declared_name="no-patterns"):
    reader = PatternFree


class LightPrime(Prime, declared_name="light"):
    reader = LightReader


@dataclass(frozen=True)
class DealtDeck(TranscriptWords):
    """The deal and the slices the session start hook dealt beside the transcript."""

    def deck(self, reader: DeckReader) -> Path:
        return self.stem.with_suffix(reader.deck_suffix)


@dataclass(frozen=True, slots=True)
class _StartDealAction(TupleDealDeliveryAction):
    start: DeckStart
    reader: DeckReader
    trigger: DealTrigger
    comms: Comms
    snapshot: RegistrySnapshot

    def deliver_deal(self) -> tuple[str, ...]:
        return self.start.dealt(self.reader, self.trigger, self.comms, self.snapshot)


class StartReason(DeclaredFamily):
    """Why Claude Code started the session; a member declares Claude Code's own spelling."""

    def deal(self, start: DeckStart, reader: DeckReader, comms: Comms,
             snapshot: RegistrySnapshot) -> tuple[str, ...]:
        """The context is gone: the deck is dealt from its start and every file is read again."""
        trigger = self.trigger(start)
        return trigger.deliver(
            start.current().mode, _StartDealAction(start, reader, trigger, comms, snapshot),
        )

    def trigger(self, start: DeckStart) -> DealTrigger:
        """The cause every refusal of this deal opens with."""
        return StartedDeal()


class LostContext(StartReason):
    """A first start, or any start Claude Code names that no member declares: what the session
    read is no longer in front of it."""


class Compaction(StartReason, declared_name="compact"):
    """A summary replaced the context. The fresh context cannot remember it, so the deal says
    when, from the transcript's own compact boundary."""

    def trigger(self, start: DeckStart) -> DealTrigger:
        return start.compaction()


class Clear(StartReason, declared_name="clear"):
    """The session was cleared."""

    def trigger(self, start: DeckStart) -> DealTrigger:
        return ClearedDeal()


class Resume(StartReason, declared_name="resume"):
    """Claude Code reattaches a session with its context intact. On 2026-10-30 a resume at
    07:17 re-dealt claude-code mid-gate: its answered audit was unlinked and 23 read files
    were demanded again."""

    def deal(self, start: DeckStart, reader: DeckReader, comms: Comms,
             snapshot: RegistrySnapshot) -> tuple[str, ...]:
        return start.current().resume_deal(
            _StartDealAction(start, reader, self.trigger(start), comms, snapshot)
        )


class SessionSource(str):
    """Claude Code's name for why a session started, as its hook record spells it."""

    def reason(self) -> StartReason:
        return StartReason.member_or_default(self, LostContext)()


@dataclass(frozen=True)
class DeckStart(BoundTranscriptWords, DealtDeck):
    """A session start, resume or compaction: the deal, its order and the deck, under the
    bound thread's Settings scope like every call the gate then judges."""

    source: SessionSource = field(default=SessionSource("startup"), kw_only=True)
    system_prompt: str = field(default="", kw_only=True)
    """The prompt file claude_launch gave this Claude process (LaunchedPrompt), if any."""

    @classmethod
    def of(cls, record: Mapping[str, object], **context: object) -> DeckStart:
        return (SubagentDeckStart if cls.raised_by_subagent(record) else cls).decode(record, **context)

    def owner_bus_recall(
        self, comms: Comms, snapshot: RegistrySnapshot, thread_name: str,
    ) -> tuple[str, ...]:
        """Tristan's last verbatim bus messages for this bound thread, injected on deals."""
        thread = snapshot.threads.get(thread_name)
        if thread is None:
            return ()
        words = comms.bus.owner_bus_words(thread, snapshot)
        return (words,) if words else ()

    def take(self, number: int = 0) -> tuple[str, ...]:
        """The captured resident identity admits the shared reader at one registry cut."""
        snapshot = self.comms.registry.snapshot()
        snapshot.born(self.binding.owner.require_recorded().lookup)
        dealt = self.taken(DeckReader(), number, self.comms, snapshot)
        if not dealt:
            return ()
        return (*dealt, *self.owner_bus_recall(self.comms, snapshot, self.binding.owner.name))

    def taken(self, reader: DeckReader, number: int, comms: Comms,
              snapshot: RegistrySnapshot) -> tuple[str, ...]:
        return self.source.reason().deal(self, reader, comms, snapshot)

    def primed(self, prime: type[Prime]) -> tuple[str, ...]:
        """The owner-selected variant, dealt through the same bound resident context."""
        snapshot = self.comms.registry.snapshot()
        snapshot.born(self.binding.owner.require_recorded().lookup)
        dealt = self.dealt(prime.reader(), prime.trigger(), self.comms, snapshot)
        return (*dealt, *self.owner_bus_recall(self.comms, snapshot, self.binding.owner.name))

    def delivery(self) -> DealDelivery:
        """A session claude_launch started holds the deal in its system prompt; any other reads
        it. The hook record's field is the boundary where that foreign fact becomes ours."""
        return SystemPromptDelivery(Path(self.system_prompt)) if self.system_prompt else EmptyDealDelivery()

    def dealt(self, reader: DeckReader, trigger: DealTrigger, comms: Comms,
              snapshot: RegistrySnapshot) -> tuple[str, ...]:
        """The order that goes with the deal, opening with why: read it, or answer what the
        system prompt already holds."""
        prompts = self.prompts()
        # The repositories the bus registers travel with the deal: the gate reads a probe's
        # cited file:line from the audit on every later tool call, with no snapshot in hand.
        self.prepare(reader, AuditDue(prompts, snapshot.team_project.unique_repositories()), trigger)
        return (
            trigger.reason() + " " + self.delivery().told(self.current(), self.audit),
            self.template_once(self.current().due),
            self.owner_words(prompts),
            reader.header(self, trigger, comms, snapshot),
        )

    def owner_words(self, prompts: tuple[str, ...]) -> str:
        """The person's own last prompts, verbatim from the transcript: the summary turned them
        into its paraphrase and a next step, and on 2026-10-29 the session followed the
        paraphrase while his words sat unanswered."""
        return "\n\n".join((
            "WHAT TRISTAN ACTUALLY SAID LAST, verbatim, oldest first. Not your summary of it."
            " Your audit answers each one, and your next action serves them, not the summary's"
            " next step:",
            *(f"> {words}" for words in prompts),
        ))

    def compaction(self) -> CompactionDeal:
        """The compaction, timed by the newest compact boundary in the transcript."""
        transcript = Path(self.transcript_path)
        with transcript.open("rb") as stream:
            for moment in ClaudeJsonLines().last_compaction(stream, transcript.stat().st_size):
                return CompactedDeal(
                    datetime.fromtimestamp(moment).astimezone().isoformat(timespec="seconds"))
        return UnstampedCompactionDeal()

    def prompts(self) -> tuple[str, ...]:
        """A new session starts before Claude Code writes its transcript: nobody has spoken."""
        transcript = Path(self.transcript_path)
        if not transcript.exists():
            return ()
        with transcript.open("rb") as stream:
            return ClaudeJsonLines().owner_words(
                stream, transcript.stat().st_size, self.owner_prompts)

    def held(self, trigger: DealTrigger, comms: Comms, snapshot: RegistrySnapshot) -> str:
        """The one shared board's held orders, from the same bus and cut that selected the reader."""
        return "\n".join((
            trigger.boards(),
            *(hold.recalled() for hold in HeldOrders.of(comms.goals.todos, snapshot).live),
        ))

    def prepare(self, reader: DeckReader, due: AuditDue, trigger: DealTrigger) -> None:
        """The deal, and the deck dealt again from its start."""
        self.deal(type(reader), due, trigger)
        self.deck(reader).write_text(json.dumps(reader.slices()), encoding="utf-8")

    def widened(self, reader: DeckReader, comms: Comms,
                snapshot: RegistrySnapshot) -> tuple[str, ...]:
        """A session newly bound after startup receives the shared sources. Retained reads
        and audit survive when the context remains; changing a tag adds no second deck."""
        deck = self.deck(reader)
        if deck.exists():
            return ()
        said = self.current().widen(
            self, type(reader), lambda: self.dealt(reader, self.source.reason().trigger(self), comms, snapshot), ())
        deck.write_text(json.dumps(reader.slices()), encoding="utf-8")
        return said


@dataclass(frozen=True)
class SubagentDeckStart(DeckStart, ClaudeSubagentHook):
    """A subagent's compaction deals the subagent's own deck: on 2026-10-30 a teammate fork's
    compaction dealt the main agent's stem, whose audit was then mid-answer."""
