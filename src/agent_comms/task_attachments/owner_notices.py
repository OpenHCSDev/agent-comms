"""Bus-system notices, wakes, and escalations published under the `system` service thread.

Core's heartbeat, escalations, wakes, and fleet alerts publish under `system` (`ServiceThreadRole`)
rather than the human user thread, so real user messages and user-message search stay clean.
"""
from __future__ import annotations

import time
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from typing import ClassVar, Self

from agent_comms.context_segments.wake import MessageDelivery
from agent_comms.errors import RelationViolationError
from agent_comms.execution.turn_context import ContextSegment
from agent_comms.execution.turn_item import NativeTurnId
from agent_comms.messaging.bus import BusReader
from agent_comms.messaging.channel_targets import NamedTarget, ThreadTarget
from agent_comms.messaging.messages import (
    ConversationRole,
    EscalationPosition,
    Message,
    MessageRole,
    NoticeRole,
)
from agent_comms.messaging.projection_source import ProducedRow
from agent_comms.messaging.task_attachment import TaskAttachment
from agent_comms.registry.registry_document import RegistrySnapshot
from agent_comms.registry.service_sender import BusSystemSender
from agent_comms.registry.thread_identity import ThreadIncarnation
from agent_comms.registry.threads import Thread
from agent_comms.storage.typed_table import TypedTable
from agent_comms.transport.bus_contracts import BusMessaging, TeamBusContext
from agent_comms.ui_model.message_category import MessageCategory, OtherCategory


@dataclass(frozen=True)
class OwnerNotice(TaskAttachment, declared_name=None):
    """A bus-system notice Core publishes under the `system` service thread."""

    role: ClassVar[MessageRole] = ConversationRole()

    def user_task_facts(self, message: Message) -> tuple[()]:
        """Nobody typed it, so it is no owner source for any task."""
        return ()

    def require_publication(self, sender: str, registry: RegistrySnapshot,
                            original_source: BusReader) -> None:
        registry.require(sender).role.require_service_publication(
            RelationViolationError("Only a declared service publisher carries a bus system notice"))

    def publish(self, messaging: BusMessaging, target: NamedTarget, body: str) -> Message:
        return messaging.send_owner_notice(target, body, self, role=self.role)


@dataclass(frozen=True)
class RestartNotice(OwnerNotice, declared_name="restart_notice"):
    """A unit restarted while holding orders is told to continue them."""


@dataclass(frozen=True)
class GoalWakeNotice(OwnerNotice, declared_name="goal_wake"):
    """At a turn's end the session whose goal is still active is woken to keep working it. The
    kick rides the Ready edge the session's own stop hook already sits on, as a bus message the
    watch reader delivers and the owner sees on the bus, not Core's heartbeat and not a local
    stop-block a bridged harness drops. It lands as his own line; the hook stops sending it after
    a few turns in a row that changed nothing, so an idle session goes quiet instead of spinning.
    The bus sends the same kick when the owner's UI sets, resumes or edits a goal the bus holds
    for a CLI, so an idle CLI starts on it as it would on a nudge."""

    @staticmethod
    def reasons(thread: Thread) -> tuple[str, ...]:
        """Why `thread`'s goal holds its turn open; only an active goal does."""
        return tuple(reason for goal in thread.goal for reason in goal.held_stop())

    @classmethod
    def send(cls, messaging: BusMessaging, thread: Thread, reasons: tuple[str, ...]) -> None:
        cls().publish(messaging, ThreadTarget(thread.name), "\n".join(reasons))

    @classmethod
    def wake(cls, messaging: BusMessaging, thread: Thread) -> None:
        """Kick `thread` while its goal holds the turn open."""
        if reasons := cls.reasons(thread):
            cls.send(messaging, thread, reasons)


@dataclass(frozen=True)
class OrderNotice(OwnerNotice, declared_name="order_notice"):
    """Core's own word to a holder about its order (an unowned order given to it, its branch
    behind main): Core acts, so no teammate is made its sender."""


@dataclass(frozen=True)
class BackgroundRunNotice(OwnerNotice, declared_name="background_run"):
    """Core tells a thread how a run it started in the background ended. Core watched the run,
    so the thread is not made its own sender: a thread cannot message itself, and the result
    starts or steers a turn like any line of his."""


@dataclass(frozen=True)
class ShadowWakeNotice(OwnerNotice, declared_name="shadow_wake"):
    """Event-driven wake to a backseat watcher when its shadowed target hits a turn end,
    reply, or high-leverage tool transition.

    Plain turn text is never auto-sent back to Tristan's DM (`allows_automatic_reply = False`):
    if the watcher inspects the target and sees nothing to act on, the tick stays completely
    silent; to steer or escalate, the watcher calls ``comms_send`` explicitly."""

    target: str
    turn_id: NativeTurnId | None = None
    trigger: str = ""
    skill_redealt: bool = False

    def automatic_reply_items(self) -> tuple[TaskAttachment, ...]:
        return ()

    def format_reply_route(self, route) -> str:
        del route
        return ""

    def automatic_reply_targets(self, message) -> tuple[str, ...]:
        del message
        return ()

    def category(self, spoken: type[MessageCategory]) -> type[MessageCategory]:
        del spoken
        return OtherCategory

    def wake_guidance(self, default: str) -> str:
        del default
        return (
            f"shadow watch wake for {self.target}; plain turn text is NOT auto-sent to user — "
            f"stay silent if nothing needs action, steer via comms_send(to={self.target!r}), "
            "or escalate via comms_send(to='user') only when needed"
        )


@dataclass(frozen=True)
class MeantNotice(OwnerNotice, declared_name="meant_question"):
    """The rule gate asks a session whether it meant the answers it just wrote, and tells off a
    dodge (rule_deal.MeantRecord). It lands mid-turn like any line of his."""

    def message_segment(self, delivery: MessageDelivery) -> ContextSegment:
        """The owner's question is a user contribution on either input route."""
        return delivery.typed()


@dataclass(frozen=True)
class TeamNotice(OwnerNotice, declared_name="fleet_notice"):
    """A line for the whole fleet's channel; it informs and starts no member's turn."""

    role = NoticeRole()


@dataclass(frozen=True)
class EscalationReplyTarget(ThreadTarget):
    """A receipt-linked answer is recorded in the service conversation, not delivered
    to a new inbox. Recheck the answering birth under the publisher's registry cut."""

    teammate: ThreadIncarnation

    def initial_delivery(self, sender: str, message: Message, snapshot: RegistrySnapshot,
                         require_channel) -> tuple[NamedTarget, Message, list[str]]:
        if snapshot.require(sender).incarnation != self.teammate:
            raise RelationViolationError("Only the addressed teammate can answer this check.")
        target = self.selected_name(snapshot)
        role = snapshot.require(target).role
        role.require_service_publication(
            RelationViolationError("The check publisher is no longer a service."))
        return ThreadTarget(target), *role.initial_delivery(message, target)


@dataclass(frozen=True)
class EscalationBurst(OwnerNotice, declared_name=None):
    """One line of a burst to a teammate birth, deduplicated against its own kind."""

    teammate: ThreadIncarnation
    gap: ClassVar[float] = 2.0
    horizon: ClassVar[int] = 6 * 60 * 60

    writes: ClassVar[tuple[type[ProducedRow], ...]] = (EscalationPosition,)

    def projections(self, message: Message) -> Iterator[TypedTable]:
        yield EscalationPosition(message.seq, self.teammate.require_recorded().lookup, message.timestamp)

    def require_target(self, target: str, registry: RegistrySnapshot) -> None:
        if registry.require(target).incarnation != self.teammate:
            raise RelationViolationError("An escalation changed recipient incarnation")

    @classmethod
    def of(cls, snapshot: RegistrySnapshot, teammate: str) -> Self:
        return cls(snapshot.require(teammate).incarnation)

    @classmethod
    def burst(cls, comms: TeamBusContext, teammate: ThreadIncarnation, lines: Sequence[str]) -> None:
        """Every line is addressed to this birth; require_target refuses a replacement."""
        notice = cls(teammate)
        first, *rest = lines
        notice.publish(comms.messaging, ThreadTarget(teammate.name), first)
        for line in rest:
            time.sleep(cls.gap)
            notice.publish(comms.messaging, ThreadTarget(teammate.name), line)

    @classmethod
    def burst_once(cls, comms: TeamBusContext, teammate: ThreadIncarnation, lines: Sequence[str],
                   identity: str) -> None:
        """A burst is sent once per identity line: the bus, not a process's memory, says it
        went out, so a restarted heartbeat that sees the rule as new again does not resend it."""
        with comms.bus.bus.reading() as source:
            sent = cls.lines(source, comms.registry.snapshot(), teammate.name, time.time())
        if not any(message.body == identity for message in sent):
            cls.burst(comms, teammate, lines)

    @classmethod
    def since(cls) -> float:
        """The oldest line of this kind still open: a burst stops asking after its horizon."""
        return time.time() - cls.horizon

    @classmethod
    def lines(cls, source: BusReader, snapshot: RegistrySnapshot, teammate: str,
              before: float) -> tuple[Message, ...]:
        """This burst kind's lines to the teammate's birth still open, newest first."""
        notice = cls.of(snapshot, teammate)
        with source.observing() as db:
            sent = EscalationPosition.sent(
                db, notice.teammate.require_recorded().lookup, cls.since(), before)
        return tuple(message for message in sent if message.task == notice)


@dataclass(frozen=True)
class ChokeholdStatusNotice(EscalationBurst, declared_name="chokehold_status"):
    """Reporting a hold or release must not turn the answer into a new unanswered check."""


@dataclass(frozen=True)
class EscalationNotice(EscalationBurst, declared_name=None):
    """An answer naming any line covers every line of that burst sent before it."""

    title: ClassVar[str]
    reply_route: ClassVar[str] = (
        f"Use comms_send to '{BusSystemSender.sender}' with answers naming"
    )

    def answer_route(self, publisher: str, destination: NamedTarget) -> NamedTarget | None:
        if publisher in destination.direct_names:
            return EscalationReplyTarget(publisher, self.teammate)
        return None

    @classmethod
    def newest_answer(cls, source: BusReader, snapshot: RegistrySnapshot, teammate: str,
                      lines: Sequence[Message]) -> tuple[Message, ...]:
        """The newest answer naming any of those lines from the addressed teammate itself. The
        lines are already this birth's (lines() reads by its lookup); another teammate's
        reply, quote included, never covers or releases them."""
        return source.latest_reply(
            tuple(line.reference for line in lines), frozenset(snapshot.names_for(teammate)))

    @classmethod
    def unanswered(cls, source: BusReader, snapshot: RegistrySnapshot, teammate: str,
                   before: float) -> tuple[Message, ...]:
        """Lines sent by ``before`` that the bus ordered after the newest answer to any line of
        this burst kind. Whether a line is answered is decided by bus sequence alone, the one total
        order every writer shares: a reply whose clock ran behind still covers what it follows."""
        sent = cls.lines(source, snapshot, teammate, time.time())
        covered = max((answer.seq for answer in cls.newest_answer(source, snapshot, teammate, sent)),
                      default=0)
        return tuple(message for message in sent if message.seq > covered and message.timestamp <= before)


@dataclass(frozen=True)
class VibeCheckNotice(EscalationNotice, declared_name="vibe_check"):
    title = "vibe check"


@dataclass(frozen=True)
class ChokeholdNotice(EscalationNotice, declared_name="chokehold"):
    title = "chokehold"

    @classmethod
    def since(cls) -> float:
        """A chokehold's pause has no horizon, so neither has its question: the paused birth's
        answer releases it however long after the burst it comes. With a horizon, a goal paused
        past it could never be answered or replaced (claude-laptop, paused 2026-11-09)."""
        return 0.0
