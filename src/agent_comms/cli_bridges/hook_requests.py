"""Declared hook events execute in the already resident Claude session owner."""
from __future__ import annotations

import asyncio
import json
from functools import partial
from abc import abstractmethod
from dataclasses import dataclass, field, replace
from typing import ClassVar

from pydantic import JsonValue

from agent_comms.cli_bridges.hook_forks import (
    AgentCall,
    SessionSubagents,
    SubagentHook,
    SubagentStopHook,
)
from agent_comms.cli_bridges.hook_read_gate import GatedCall
from agent_comms.cli_bridges.monitor import (
    MonitorPeer,
    SessionReady,
    SessionRefused,
    SessionReply,
    SessionRequest,
)
from agent_comms.cli_bridges.shared import Binding, MonitorService
from agent_comms.cli_verbs.merge_review import ReviewedMerge
from agent_comms.comms import Comms
from agent_comms.execution.process_platform import ProcessIdentity
from agent_comms.execution.questions import (
    ChoiceField,
    ChoiceRequest,
    FormField,
    FormQuestion,
    MultiChoiceField,
    PermissionOptionId,
    PermissionQuestion,
    Question,
    QuestionOption,
)
from agent_comms.transport.asked_questions import AskedQuestions, AskingCall
from agent_comms_hooks import (
    Bash,
    ClaudeHook,
    ClaudeToolHook,
    HookOutput,
    ToolRefusedError,
)
from agent_comms_hooks.bounded_waits import BoundedWaits
from agent_comms_hooks.permission_prompt import PermissionPrompt
from agent_comms_hooks.deferral import DeferralGuard
from agent_comms_hooks.forks import SubagentStartProgram, SubagentStopProgram
from agent_comms_hooks.queue_bypass import QueueBypassGuard
from agent_comms_hooks.read_gate import ReadGateProgram
from agent_comms_hooks.reread import ReminderProgram
from agent_comms_hooks.session import SessionEnded
from agent_comms_hooks.subagent_reuse import SubagentReuseGuard
from agent_comms_hooks.skill import DeckStart, Prime
from agent_comms_hooks.watch import HookAnswer, SkillText, UninstalledHookProgram
import time
from collections.abc import Mapping
from agent_comms.coordination.tables.board_delivery import ReaderBoardDelivery
from agent_comms.registry.registry_document import RegistrySnapshot
from agent_comms_hooks import ClaudeSubagentHook
from agent_comms_hooks.skill import DeckReader
import re
from abc import ABC
from collections.abc import (
    Iterable,
    Iterator,
)
from functools import cached_property
from typing import (
    Self,
    cast,
)
from metaclass_registry.declared_family import DeclaredFamily
from agent_comms.cli_bridges.claude_transcript import ClaudeJsonLines
from agent_comms.cli_bridges.goal_semantics import ClaudeGoalHarness
from agent_comms.cli_bridges.session_watch import WatchClaim
from agent_comms.messaging.sending import Messaging
from agent_comms.team.rule_deal import RuleDeal
from agent_comms.team.idle_units import IdleExecutors
from agent_comms.team.rule_deal_audit import MeantStore, SessionAudit
from agent_comms_hooks import ClaudeTranscriptHook, HookRecord

class Tagged(HookRecord, DeclaredFamily):
    """A record Claude Code tags with "type"; each member declares its tag, and the family's
    one `Untagged` member answers for every tag nobody declared."""

    family_discriminator = "type"

    @classmethod
    def of(cls, record: Mapping[str, object]) -> Self:
        return cls.member_or_default(record.get(cls.family_discriminator), Untagged).decode(record)
class Untagged:
    """The member of a tagged family that stands for every record whose tag it does not read."""
class ReplyBlock(Tagged, declared_name=None):
    """One content block of a model reply."""

    def acts(self) -> bool:
        return False

    def said(self) -> str:
        return ""
@dataclass(frozen=True)
class TextBlock(ReplyBlock, declared_name="text"):
    text: str

    def said(self) -> str:
        return self.text
class ToolUseBlock(ReplyBlock, declared_name="tool_use"):
    def acts(self) -> bool:
        return True
class OtherBlock(ReplyBlock, Untagged):
    pass
class ReplyBlocks(tuple[ReplyBlock, ...]):
    """The message decodes each content block once at its existing field boundary."""

    def __new__(cls, blocks: Iterable[Mapping[str, object]]) -> Self:
        return super().__new__(cls, (ReplyBlock.of(block) for block in blocks))
@dataclass(frozen=True)
class ReplyMessage(HookRecord):
    content: ReplyBlocks
class TranscriptRecord(Tagged, declared_name=None):
    """One transcript line, read backwards to find the reply that ends the turn."""

    @property
    def ends_reply(self) -> bool:
        return False

    def said(self) -> str:
        return ""
@dataclass(frozen=True)
class AssistantRecord(TranscriptRecord, declared_name="assistant"):
    message: ReplyMessage

    @property
    def ends_reply(self) -> bool:
        return any(block.acts() for block in self.message.content)

    def said(self) -> str:
        return "".join(block.said() for block in self.message.content)
class UserRecord(TranscriptRecord, declared_name="user"):
    """A prompt or a tool result; the final reply comes after it."""

    @property
    def ends_reply(self) -> bool:
        return True
class OtherRecord(TranscriptRecord, Untagged):
    pass
class Deferral(ABC):
    """A shape of reply owns when its deferred work or attention blocks a stop."""

    phrases: ClassVar[tuple[str, ...]]

    @classmethod
    def pattern(cls) -> re.Pattern[str]:
        return re.compile("|".join(rf"\b{phrase}\b" for phrase in cls.phrases), re.IGNORECASE)

    @classmethod
    def found(cls, reply: str) -> Iterator[str]:
        return (match.group(0) for match in cls.pattern().finditer(reply))

    @classmethod
    def reasons(cls, deferred: tuple[str, ...], stop: StopHook) -> Iterator[str]:
        yield from stop.idle.reasons(deferred)
class NextTick(Deferral):
    phrases = (r"(?:goes|go|going|comes)(?: to(?: \w+){1,2})? next", r"after this", r"next tick")
class Later(Deferral):
    phrases = (r"later", r"follow-?up", r"when I get to", r"in a bit", r"for now")
class FutureOrder(Deferral):
    phrases = (
        r"will (?:order|assign|dispatch)",
        r"goes? to a teammate",
        r"I['’]?ll (?:order|assign|dispatch|hand)",
        r"to be ordered",
        r"(?:has|have) no owner",
    )
class Waiting(Deferral):
    phrases = (
        r"waiting\s+on",
        r"still\s+waiting",
        r"once\s+[^\n.!?;:]+?\s+reports?",
        r"when\s+the\s+forks\s+report",
        r"next:\s*[^\n]*?\bas\s+[^\n.!?;:]+?\s+reports?",
    )

    @classmethod
    def reasons(cls, deferred: tuple[str, ...], stop: StopHook) -> Iterator[str]:
        yield (f"You ended on {quoted(deferred)}; every wait is prep: read the next teammate's "
               "trajectory or hunt a hot path now")
@dataclass(frozen=True)
class ReadIdle:
    """The idle owner's answer; Core read bugs propagate instead of becoming a reply."""

    units: tuple[str, ...]

    @classmethod
    def read(cls, comms: Comms, binding: Binding) -> Self:
        return cls(tuple(unit.name for unit in IdleExecutors.read_idle(comms.goals)))

    def reasons(self, deferred: tuple[str, ...]) -> Iterator[str]:
        if self.units:
            yield (f"You deferred {quoted(deferred)} while {', '.join(self.units)} hold no order:"
                   " order it now.")
def quoted(phrases: tuple[str, ...]) -> str:
    return ", ".join(f"'{phrase}'" for phrase in dict.fromkeys(phrases))
@dataclass(frozen=True)
class StopHook(ClaudeTranscriptHook):
    stop_hook_active: bool
    comms: Comms = field(kw_only=True, compare=False, repr=False)
    binding: Binding = field(kw_only=True, compare=False, repr=False)

    idle_turns_asked: ClassVar[int] = 3

    @cached_property
    def idle(self) -> ReadIdle:
        return ReadIdle.read(self.comms, self.binding)

    @cached_property
    def idle_turns(self) -> int:
        """Turns in a row that changed nothing, read once per stop from the transcript tail."""
        return ClaudeJsonLines().ledger(self.tail()).idle_turns

    def reply(self) -> str:
        """The text of the reply that ends the turn: what the model said after its last act."""
        said: list[str] = []
        for line in reversed(self.tail()):
            record = TranscriptRecord.of(json.loads(line))
            if record.ends_reply:
                break
            said.insert(0, record.said())
        return "\n".join(said)

    def guard(self) -> None:
        """A stop this hook already sent back is let through, so it never loops."""
        if self.stop_hook_active:
            return
        snapshot = self.comms.registry.snapshot()
        thread = snapshot.born(self.binding.owner.require_recorded().lookup)
        deaf_watch = WatchClaim(self.session_id).deaf()
        deaf = (deaf_watch.line(),) if deaf_watch is not None else ()
        ClaudeGoalHarness.continue_on_stop(
            cast(Messaging, self.comms.messaging), thread, self.idle_turns,
        )
        if reasons := (*deaf, *self.deferred()):
            self.output.line(json.dumps({"decision": "block", "reason": "\n".join(reasons)}))

    def deferred(self) -> tuple[str, ...]:
        """Every bound collaborator answers for its own deferred work."""
        reply = self.reply()
        return (*(
            reason
            for shape in Deferral.__subclasses__()
            if (deferred := tuple(shape.found(reply)))
            for reason in shape.reasons(deferred, self)
        ), *self.unkept_word())

    def unkept_word(self) -> Iterator[str]:
        """A yes opens the deal, because a session mid-deal can only read and could never prove
        one. The proof comes at the turn's end: turns in a row that changed nothing are held up
        against what the session wrote, and he asks again. stop_hook_active lets the next stop
        through, so this asks once per stop and never loops. A question still open is the
        session answering, not idling."""
        if MeantStore(self.stem.with_suffix(".meant")).read().open:
            return
        if self.idle_turns >= self.idle_turns_asked:
            audit = SessionAudit.read(RuleDeal.audit_beside(self.stem))
            yield audit.his_question(audit.answered_probes())


@dataclass(frozen=True)
class ReminderCall(DeckStart, GatedCall):
    """One completed event supplies both its read result and its inline reminder."""

    every: ClassVar[int] = 5

    @classmethod
    def of(cls, record: Mapping[str, object], **context: object) -> ReminderCall:
        return (SubagentReminderCall if cls.raised_by_subagent(record) else cls).decode(record, **context)

    def owner_bus_recall(
        self, comms: Comms, snapshot: RegistrySnapshot, thread_name: str,
    ) -> tuple[str, ...]:
        """Mid-turn reminder slices do not repeat the full owner bus history block."""
        return ()

    def take(self, number: int = 0) -> tuple[str, ...]:
        return (*super().take(number),
                *ReaderBoardDelivery.lines(self.comms, self.binding.owner, time.time()))

    def taken(self, reader: DeckReader, number: int, comms: Comms,
              snapshot: RegistrySnapshot) -> tuple[str, ...]:
        deck = self.deck(reader)
        if not deck.exists():
            taken = self.widened(reader, comms, snapshot)
        elif not number or number % self.every:
            taken = ()
        else:
            slices = json.loads(deck.read_text(encoding="utf-8"))
            taken = (slices[(number // self.every - 1) % len(slices)],)
        return taken + reader.deaf(self.session_id)
@dataclass(frozen=True)
class SubagentReminderCall(ClaudeSubagentHook, ReminderCall):
    """A completed subagent call updates only its own deal and counter."""



@dataclass(frozen=True)
class PromptedCall(ClaudeToolHook, ChoiceRequest[None]):
    """A tool call Claude Code would prompt the person for."""

    tool: ClassVar[str | None] = None
    allow: ClassVar[PermissionOptionId] = PermissionOptionId("allow-once")
    deny: ClassVar[PermissionOptionId] = PermissionOptionId("deny")
    waiter: ProcessIdentity = field(kw_only=True, compare=False)

    @classmethod
    def of(cls, record, **context: object) -> PromptedCall:
        """The tool picks the member: AskUserQuestion is a form, every other tool a permission."""
        return next(
            (member for member in cls.__subclasses__() if member.tool == record.get("tool_name")),
            cls,
        ).decode(record, **context)

    def call(self) -> AskingCall:
        return AskingCall.for_hook(self)

    def question(self) -> Question:
        """The whole input the tool would run with, so the person sees what they allow."""
        return PermissionQuestion(
            title=self.tool_name,
            body=json.dumps(self.tool_input, indent=2, ensure_ascii=False),
            call_id=f"claude-{self.session_id}",
            options=(
                QuestionOption.allow_once(self.allow),
                QuestionOption.reject_once(self.deny),
            ),
        )

    def decide(self, decision: dict[str, JsonValue]) -> None:
        self.respond(decision=decision)  # type: ignore[arg-type]

    def choice(self, option_id: PermissionOptionId) -> None:
        if option_id == self.allow:
            self.decide({"behavior": "allow"})
        else:
            self.decide({"behavior": "deny", "message": "The person denied this from Toad."})

    def cancelled(self) -> None:
        """Nothing answered: print nothing and the terminal's own prompt decides."""


@dataclass(frozen=True)
class AskedUserQuestions(PromptedCall):
    """AskUserQuestion: each of its questions is one field of the form."""

    tool: ClassVar[str | None] = "AskUserQuestion"

    def fields(self) -> tuple[FormField, ...]:
        return tuple(
            (MultiChoiceField if asked.get("multiSelect") else ChoiceField)(
                name=asked["question"], title=asked["question"],
                options=tuple(option["label"] for option in asked.get("options", ())),
            )
            for asked in self.tool_input.get("questions", ())
        )

    def question(self) -> Question:
        return FormQuestion(message="Claude is asking", fields=self.fields())

    def filled(self, content: dict[str, JsonValue]) -> None:
        answers = {name: self.answer_text(value) for name, value in content.items()}
        self.decide({"behavior": "allow", "updatedInput": {**self.tool_input, "answers": answers}})

    @staticmethod
    def answer_text(value: JsonValue) -> JsonValue:
        """Claude Code reads a multi-select answer as its labels joined by commas."""
        match value:
            case list() as labels:
                return ", ".join(str(label) for label in labels)
        return value

    def choice(self, option_id: PermissionOptionId) -> None:
        """A form is answered by filling it, never by a permission option."""


@dataclass
class ResidentHookOutput(HookOutput):
    """Each request owns its explicit answer; no global stdout redirection."""

    lines: list[str] = field(default_factory=list)

    def line(self, text: str) -> None:
        self.lines.append(text + "\n")

    def answer(self, *, stderr: str = "", status: int = 0) -> HookReply:
        return HookReply(stdout="".join(self.lines), stderr=stderr, status=status)


@dataclass(frozen=True)
class HookReply(HookAnswer, SessionReply, declared_name=HookAnswer.request):
    """The stdlib client consumes the same declared result Core emits."""


@dataclass(frozen=True)
class HookRequest[Event: ClaudeHook](SessionRequest[HookReply], UninstalledHookProgram, declared_name=None):
    """The generic event declaration owns decoding; the request class owns its effect."""

    payload: dict[str, JsonValue]
    reply_timeout: ClassVar[float] = HookAnswer.timeout

    @classmethod
    def event_type(cls) -> type[Event]:
        return cls.declared_argument(HookRequest)

    def decode_event(self, comms: Comms, binding: Binding, output: ResidentHookOutput) -> Event:
        """The request supplies non-wire context only where its event requires it."""
        return self.event_type().decode(self.payload, output=output)

    @abstractmethod
    def run_hook(self, event: Event, comms: Comms, binding: Binding) -> None: ...

    async def from_service(self, event: Event, service: MonitorService, peer: MonitorPeer) -> Event:
        """What the event takes from the bridge serving it and the hook process that sent it;
        most take nothing."""
        return event

    def completed(self, service: MonitorService) -> None:
        """Most hook events do not retire the session that answered them."""

    def evaluate(self, event: Event, comms: Comms, output: ResidentHookOutput,
                 binding: Binding) -> HookReply:
        try:
            self.run_hook(event, comms, binding)
        except ToolRefusedError as refused:
            return output.answer(stderr=f"{refused}\n", status=self.failure_status())
        return output.answer()

    async def handle(self, service: MonitorService, peer: MonitorPeer) -> SessionReply:
        output = ResidentHookOutput()
        event = await asyncio.to_thread(self.decode_event, service.bridge.comms,
                                        service.bridge.binding, output)
        if event.session_id != service.bridge.binding.thread or event.hook_event_name not in self.events:
            return SessionRefused(error="Hook event does not belong to this resident session/program")
        event = await self.from_service(event, service, peer)
        reply = await asyncio.to_thread(self.evaluate, event, service.bridge.comms, output,
                                        service.bridge.binding)
        self.completed(service)
        return reply


class GatedHookRequest(HookRequest, declared_name=None):
    """A hook request decoded into a gated call via its declared event_type."""

    def decode_event(self, comms: Comms, binding: Binding, output: ResidentHookOutput) -> GatedCall:
        return self.event_type().of(self.payload, output=output, comms=comms, binding=binding)


@dataclass(frozen=True)
class ReadGateRequest(
    GatedHookRequest,
    ReadGateProgram,
    HookRequest[GatedCall],
    declared_name=ReadGateProgram.wire_name(),
):
    def run_hook(self, event: GatedCall, comms: Comms, binding: Binding) -> None:
        event.judge()


@dataclass(frozen=True)
class ReminderRequest(
    GatedHookRequest,
    ReminderProgram,
    HookRequest[ReminderCall],
    declared_name=ReminderProgram.wire_name(),
):
    def run_hook(self, event: ReminderCall, comms: Comms, binding: Binding) -> None:
        AskedQuestions(comms).withdraw_call(
            partial(binding.recipient, comms),
            AskingCall.for_hook(event),
        )
        event.warn(*event.take(event.completed()))


@dataclass(frozen=True)
class DeckRequest(HookRequest[DeckStart], declared_name=None):
    """A request that deals the deck: the deal is bound to the session's thread, so its
    Settings scope is the thread's."""

    def decode_event(self, comms: Comms, binding: Binding, output: ResidentHookOutput) -> DeckStart:
        return DeckStart.of(self.payload, output=output, comms=comms, binding=binding)


@dataclass(frozen=True)
class SkillRequest(SkillText, DeckRequest, declared_name=SkillText.wire_name()):
    def run_hook(self, event: DeckStart, comms: Comms, binding: Binding) -> None:
        event.warn(*event.take())


@dataclass(frozen=True)
class PrimeRequest(DeckRequest, declared_name="prime"):
    """The explicit /prime command uses the same resident transport as startup."""

    prime: type[Prime]
    events = ("Prime",)

    def run_hook(self, event: DeckStart, comms: Comms, binding: Binding) -> None:
        event.warn(*event.primed(self.prime))


@dataclass(frozen=True)
class StopRequest(DeferralGuard, HookRequest[StopHook], declared_name=DeferralGuard.wire_name()):
    def decode_event(self, comms: Comms, binding: Binding, output: ResidentHookOutput) -> StopHook:
        return self.event_type().decode(self.payload, output=output, comms=comms, binding=binding)

    def run_hook(self, event: StopHook, comms: Comms, binding: Binding) -> None:
        AskedQuestions(comms).withdraw_thread(partial(binding.recipient, comms))
        event.guard()


@dataclass(frozen=True)
class SubagentStartRequest(SubagentStartProgram, HookRequest[SubagentHook], declared_name=SubagentStartProgram.wire_name()):
    def run_hook(self, event: SubagentHook, comms: Comms, binding: Binding) -> None:
        event.register(comms, binding)


@dataclass(frozen=True)
class SubagentReuseRequest(SubagentReuseGuard, HookRequest[AgentCall],
                           declared_name=SubagentReuseGuard.wire_name()):
    async def from_service(self, event: AgentCall, service: MonitorService,
                           peer: MonitorPeer) -> AgentCall:
        """The session bridge's subagents this call should resume instead."""
        return replace(event, idle=await asyncio.to_thread(
            service.bridge.resumable_idle, event.agent_type))

    def run_hook(self, event: AgentCall, comms: Comms, binding: Binding) -> None:
        event.require_none_idle()


@dataclass(frozen=True)
class SubagentStopRequest(SubagentStopProgram, HookRequest[SubagentStopHook], declared_name=SubagentStopProgram.wire_name()):
    def run_hook(self, event: SubagentStopHook, comms: Comms, binding: Binding) -> None:
        event.retire(comms, binding)


@dataclass(frozen=True)
class SessionEndRequest(SessionEnded, HookRequest[SessionSubagents], declared_name=SessionEnded.wire_name()):
    def run_hook(self, event: SessionSubagents, comms: Comms, binding: Binding) -> None:
        AskedQuestions(comms).withdraw_thread(partial(binding.recipient, comms))
        if (refusal := event.end_subagents(comms, binding)) is not None:
            raise ToolRefusedError(refusal)

    def completed(self, service: MonitorService) -> None:
        SessionReady().end_session(service)


@dataclass(frozen=True)
class PermissionPromptRequest(
    PermissionPrompt, HookRequest[PromptedCall], declared_name=PermissionPrompt.wire_name(),
):
    """Put the prompt to the person, wait for their answer, and answer Claude Code with it."""

    def decode_event(self, comms: Comms, binding: Binding, output: ResidentHookOutput) -> PromptedCall:
        return PromptedCall.of(self.payload, output=output, waiter=ProcessIdentity.current())

    async def from_service(self, event: PromptedCall, service: MonitorService,
                           peer: MonitorPeer) -> PromptedCall:
        """The hook process waits for the answer: its death, an Esc, withdraws the question."""
        return replace(event, waiter=peer.process())

    def run_hook(self, event: PromptedCall, comms: Comms, binding: Binding) -> None:
        questions = AskedQuestions(comms)
        asked = questions.ask(binding.recipient(comms), event.call(), event.question(), event.waiter)
        questions.await_answer(asked).answer(event)


@dataclass(frozen=True)
class BoundedWaitRequest(BoundedWaits, HookRequest[ClaudeToolHook], declared_name=BoundedWaits.wire_name()):
    def run_hook(self, event: ClaudeToolHook, comms: Comms, binding: Binding) -> None:
        BoundedWaits.judge(event)


@dataclass(frozen=True)
class QueueBypassRequest(ReviewedMerge, QueueBypassGuard, HookRequest[ClaudeToolHook],
                         declared_name=QueueBypassGuard.wire_name()):
    def run_hook(self, event: ClaudeToolHook, comms: Comms, binding: Binding) -> None:
        if not self.binds(event):
            return
        reasons: tuple[str, ...] = ()
        try:
            bypasses = self.bypasses(Bash.decode(event.tool_input).command)
            if bypasses:
                self.reviewed_merges(comms, comms.registry.snapshot(),
                                     binding.owner.require_recorded(), bypasses)
        except ToolRefusedError as refused:
            reasons = (str(refused),)
        self.refuse(event, reasons)
