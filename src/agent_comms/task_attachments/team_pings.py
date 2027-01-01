"""Retained teammate observations are independent of optional bus publication.

The heartbeat retains each observation before attempting delivery. Published messages own
only what was actually sent; the disposable HUD renders the same retained packet. Original
subject actions dispose of requests, never a delivery setting or publication attempt.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field, fields, replace
from functools import cached_property
from pathlib import Path
from typing import Annotated, ClassVar, Self

from metaclass_registry.class_fact import ClassFact
from metaclass_registry.declared_family import DeclaredFamily
from python_introspect.nominal.field_codec import (
    FieldCodec,
    FrozenRecordMember,
    MalformedRecord,
    TaggedRecordMember,
    ValueEncoding,
)
from python_introspect.nominal.text_digest import TextDigest

from agent_comms.cli_bridges.delivery_outcome import DeliveredOutcome, Outcome
from agent_comms.errors import RelationViolationError
from agent_comms.execution.input_root_authority import DeliversInput
from agent_comms.messaging.channel_targets import ThreadTarget
from agent_comms.messaging.message_reference import MessageReference
from agent_comms.messaging.messages import (
    ConversationRole,
    Message,
    MessageRole,
    NoticeRole,
    TeamUpdatePosition,
)
from agent_comms.messaging.projection_source import ProducedRow
from agent_comms.messaging.task_callbacks import TeamObservation
from agent_comms.nominal.field_codec import (
    HudExclude,
    OrderId,
    PublicationExclude,
    ThreadLookup,
)
from agent_comms.registry.heartbeat_delivery import HeartbeatDelivery, OnHeartbeatDelivery
from agent_comms.registry.registry_document import RegistrySnapshot
from agent_comms.registry.thread_identity import ThreadIncarnation
from agent_comms.storage.locked_store import (
    DependentDurableLockedStore,
    EmptyTupleDocument,
    PatternFile,
)
from agent_comms.storage.recorded_time import EventTime, UnrecordedEventTime
from agent_comms.storage.typed_table import TypedTable
from agent_comms.task_attachments.disclosure_text import (
    AccentTone,
    ViewHeading,
    ViewSectionFacts,
    ViewTable,
    WarningTone,
)
from agent_comms.task_attachments.owner_notices import OwnerNotice
from agent_comms.team.board_actions import BoardActionOffer
from agent_comms.team.heartbeat_subjects import HeartbeatSubject, TeamHistory
from agent_comms.team.standing_rules import ServicePassFailing, StandingRule
from agent_comms.transport.bus_context import BusContext
from agent_comms.ui_model.message_category import HeartbeatCategory, MessageCategory
from agent_comms.ui_model.teammate_state import AwaitingTeam, TeammateState
from agent_comms_hooks.board import BoardEntry


@dataclass(frozen=True)
class OrderKey:
    problem: str
    order: OrderId


@dataclass(frozen=True)
class Ping(FrozenRecordMember, TaggedRecordMember, DeclaredFamily, affix="Ping"):
    """One heartbeat line: the work it asks for, what disposes of it, and when it began.

    ``since`` is carried from the previous packet while the observation is unchanged, so a
    line keeps its age until its condition changes or a recorded action on a subject
    disposes of it.
    """

    text: str = field(compare=False, kw_only=True)
    subjects: tuple[HeartbeatSubject, ...] = field(default=(), compare=False, kw_only=True)
    since: EventTime = field(default_factory=UnrecordedEventTime, compare=False, kw_only=True)
    threads: tuple[str, ...] = field(default=(), compare=False, kw_only=True)

    @cached_property
    def _encoded_text(self) -> str:
        # This frozen occurrence owns its text, source subjects and clock. Equal
        # pings may carry different evidence; never share this cache by equality.
        return FieldCodec.compact(FieldCodec.encode_record(self))

    @classmethod
    def encode(cls, value: Ping) -> object:
        # The direct encoding role returns fresh mutable JSON to each caller.
        return cls.encode_shared(value, ValueEncoding())

    @classmethod
    def encode_shared(cls, value: Ping, encoding: ValueEncoding) -> object:
        if not isinstance(value, cls):
            raise MalformedRecord(f"Expected {cls.__name__} record")
        return encoding.json_text(value._encoded_text)

    @ClassFact
    @staticmethod
    def _occurrence_fields(cls: type[Ping]) -> tuple[str, ...]:
        """Each concrete dataclass owns the fields its process packet carries."""
        return tuple(item.name for item in fields(cls))

    def __getstate__(self) -> dict[str, object]:
        """Process packets carry the declared occurrence, never its derived JSON cache."""
        return {name: getattr(self, name) for name in self._occurrence_fields}

    @cached_property
    def occurrence_identity(self) -> tuple[object, ...]:
        """Every exact field that supplies this occurrence's retained rendering."""
        return (type(self), *(getattr(self, name) for name in self._occurrence_fields))

    @staticmethod
    def stored_threads(threads: tuple[ThreadIncarnation, ...]) -> tuple[str, ...]:
        """The threads a line names, in the shape packets on the bus already carry: names.
        Keying them by birth changes the wire and needs a carry of those packets."""
        return tuple(thread.name for thread in threads)

    @property
    def urgent(self) -> bool:
        return False

    @property
    def owner_flagged(self) -> bool:
        return False

    @property
    @abstractmethod
    def key(self) -> object: ...


    @property
    @abstractmethod
    def alarm_kind(self) -> type[DeclaredFamily]: ...

    def acted(self, history: TeamHistory) -> bool:
        """Each subject owns whether its original action clears this line."""
        began = self.since.recorded_at("A line")
        return any(subject.disposed(history, began) for subject in self.subjects)

    def waits_on_team(self, cut: float) -> bool:
        """The teammate's to dispose of, began before ``cut``, and about a subject a verb can
        act on: a line about nothing a verb touches never waits."""
        return self.team_disposes and self.since.before(cut)

    def on_board(self, history: TeamHistory) -> bool:
        """The teammate's to dispose of, and no recorded action has yet."""
        return self.team_disposes and not self.acted(history)

    def names_thread(self, reader: str) -> bool:
        return reader in self.threads

    def addresses(self, reader: str) -> bool:
        """Tristan's own rows address every teammate; any other row, the threads it names."""
        return self.owner_flagged or self.names_thread(reader)

    def parked(self, stopped: frozenset[str]) -> bool:
        """It waits on a thread that reads nothing now, so it leaves the main view."""
        return not stopped.isdisjoint(self.threads)

    def visible_to(self, reader: str, stopped: frozenset[str]) -> bool:
        return self.addresses(reader) and not self.parked(stopped)

    @property
    @abstractmethod
    def team_disposes(self) -> bool:
        """Whether a teammate verb disposes of this line; only such a line goes on the board."""

    def board_entry(self) -> BoardEntry:
        """Content uses precisely this dataclass's equality, never its rendered text or age."""
        ignored = {key for declared, key in FieldCodec.record_fields(type(self)) if not declared.compare}
        content = TextDigest.of(FieldCodec.compact({
            key: value for key, value in FieldCodec.encode(self).items() if key not in ignored
        }))
        since = self.since.recorded_at("A heartbeat line")
        return BoardEntry(content.value, self.text, since, since + AwaitingTeam.seconds)

    def render(self, now: float) -> str:
        return f"{self.text} ({self.since.age(now)})"

    def alarm_pings(self) -> tuple[Ping, ...]:
        return (self,)

    def board_actions(
        self, recipient: ThreadIncarnation | None = None,
    ) -> tuple[BoardActionOffer, ...]:
        return ()


@dataclass(frozen=True)
class RulePing(Ping):
    rule: type[StandingRule]
    observation: TextDigest
    offers: tuple[BoardActionOffer, ...] = field(default=(), compare=False, kw_only=True)

    @property
    def urgent(self) -> bool:
        return self.rule.is_urgent()

    @property
    def owner_flagged(self) -> bool:
        return self.rule.is_owner_flagged()

    @property
    def alarm_kind(self) -> type[StandingRule]:
        return self.rule

    @property
    def key(self) -> TextDigest:
        return self.observation

    @property
    def team_disposes(self) -> bool:
        return self.rule.disposes_subjects(self.subjects)

    def alarm_pings(self) -> tuple[Ping, ...]:
        return self.rule.alarm_pings(self)

    @classmethod
    def capture(cls, rule: StandingRule) -> Self:
        return cls(
            type(rule), rule.observation_key(), text=rule.line(), subjects=rule.subjects(),
            threads=cls.stored_threads(rule.named_threads()),
        )

    @classmethod
    def capture_actions(cls, rule: StandingRule) -> Self:
        """Capture generic action declarations once for every recipient of this board cut."""
        ping = cls.capture(rule)
        return replace(
            ping,
            offers=rule.action_offers(None, observation=ping.observation),
        )

    def board_actions(
        self, recipient: ThreadIncarnation | None = None,
    ) -> tuple[BoardActionOffer, ...]:
        return tuple(
            offer if recipient is None else offer.bind(recipient)
            for offer in self.offers
        )


@dataclass(frozen=True)
class TeammatePing(Ping, declared_name="unit"):
    """One handled observation, not a separately writable current unit state."""
    unit: ThreadIncarnation
    state: type[TeammateState]
    orders: tuple[OrderKey, ...]
    questions: tuple[MessageReference, ...]
    observation: TextDigest

    @property
    def urgent(self) -> bool:
        return self.state.hud_group.needs_hand()

    @property
    def alarm_kind(self) -> type[TeammateState]:
        return self.state

    @property
    def key(self) -> ThreadIncarnation:
        return self.unit

    @property
    def team_disposes(self) -> bool:
        return self.state.disposes_subjects(self.subjects)

    def alarm_pings(self) -> tuple[Ping, ...]:
        """The unit's row already carries this observation and its next action."""
        return ()

    @classmethod
    def capture(cls, state: TeammateState) -> Self:
        return cls(
            state.unit, type(state),
            tuple(OrderKey(todo.id, todo.order.checked().id)
                  for todo in state.source.todos if todo.id in state.orders),
            tuple(message.reference for message in state.owed),
            state.observation_key(), text=state.line(), subjects=state.subjects(),
            threads=cls.stored_threads(state.named_threads()),
        )


@dataclass(frozen=True)
class TeamDelivery:
    """A derived observation and its open set, shared by retention, publication and HUD."""

    packet: TeamUpdate
    open_pings: tuple[Ping, ...]


class PublicationFacts(DeclaredFamily, affix="Facts"):
    """The display evidence carried by an actual committed packet."""


@dataclass(frozen=True)
class UnpublishedFacts(PublicationFacts):
    """Historical and failure packets never claim display data they did not publish."""


@dataclass(frozen=True)
class PublishedFacts(PublicationFacts):
    digest: TextDigest

    @classmethod
    def of(cls, facts: object) -> Self:
        return cls(TextDigest(FieldCodec.comparison_digest(facts)))


class PingLines:
    """Alarm lines share their disposal and stopped-thread rules."""

    handled: tuple[Ping, ...]

    def stopped(self, snapshot: RegistrySnapshot) -> frozenset[str]:
        """The threads its lines name that read nothing now."""
        return snapshot.stopped(name for ping in self.handled for name in ping.threads)

    def open_selected(self, history: TeamHistory, pings: tuple[Ping, ...]) -> tuple[Ping, ...]:
        """Project only ``pings`` from their source-owned disposal history."""
        history.capturing(tuple(dict.fromkeys(
            subject for ping in pings for subject in ping.subjects
        )))
        return tuple(ping for ping in pings if ping.on_board(history))

    def open_pings(self, history: TeamHistory) -> tuple[Ping, ...]:
        """Project this complete handled set from its source-owned disposal history."""
        return self.open_selected(history, self.handled)


@dataclass(frozen=True)
class PingSequence:
    """An ordered sequence of ping occurrences carrying its deduplicated occurrence identity."""

    pings: tuple[Ping, ...]
    identity: tuple[tuple[object, ...], ...] = field(init=False, repr=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "identity", tuple(ping.occurrence_identity for ping in self.pings))


@dataclass(frozen=True)
class HandledPingCut(PingSequence):
    """One recipient's exact retained occurrence sequence."""


@dataclass(frozen=True)
class RetainedPingCuts:
    """Distinct exact handled sequences retained across every recipient."""

    cuts: tuple[HandledPingCut, ...]

    @classmethod
    def from_packets(
        cls,
        packet_groups: Iterable[tuple[TeamUpdate, ...]],
    ) -> RetainedPingCuts:
        cuts: dict[tuple[tuple[object, ...], ...], HandledPingCut] = {}
        for packets in packet_groups:
            cut = HandledPingCut(tuple(
                ping for packet in packets for ping in packet.handled
            ))
            cuts.setdefault(cut.identity, cut)
        return cls(tuple(cuts.values()))

    def enforced(self) -> frozenset[Ping]:
        """Observations already enforced on any retained board cut."""
        return frozenset(ping for cut in self.cuts for ping in cut.pings)

    def began(self) -> dict[Ping, EventTime]:
        """Each equal observation's earliest retained source clock."""
        began: dict[Ping, EventTime] = {}
        for cut in self.cuts:
            for ping in cut.pings:
                began[ping] = min(
                    ping.since,
                    began.get(ping, ping.since),
                    key=lambda since: since.chronology(),
                )
        return began


class TeamPings(PingLines):
    """Prepare one board's alarm ages and captures for all its recipients."""

    @staticmethod
    def capture(
        states: tuple[TeammateState, ...],
        rules: tuple[StandingRule, ...],
    ) -> tuple[Ping, ...]:
        """The observation's one action-bearing ping projection."""
        return (
            *(TeammatePing.capture(active) for state in states for active in state.attention_items()),
            *(RulePing.capture_actions(rule) for rule in rules),
        )

    def __init__(self, states: tuple[TeammateState, ...], rules: tuple[StandingRule, ...],
                 previous: RetainedPingCuts, *, now: float, history: TeamHistory,
                 not_applied: tuple[str, ...] = (),
                 captured: tuple[Ping, ...] | None = None) -> None:
        began = previous.began()
        captures = self.capture(states, rules) if captured is None else captured
        self.handled = tuple(sorted(
            (replace(ping, since=began.get(ping, ping.since).continued_from(now))
             for ping in captures),
            key=lambda ping: not ping.urgent,
        ))
        self.opened = self.open_pings(history)
        open_members = frozenset(self.opened)
        self.stopped_threads = self.stopped(history.snapshot)
        self.open_wakes = any(not ping.parked(self.stopped_threads) for ping in self.opened)
        self.waiting = tuple(ping for ping in self.handled
                             if ping in began and ping in open_members
                             and ping.waits_on_team(now - AwaitingTeam.seconds))
        self.not_applied = not_applied

    def delivery(self, recipient: ThreadIncarnation, *,
                 published: tuple[TeamUpdate, ...],
                 delivery: type[HeartbeatDelivery] = OnHeartbeatDelivery) -> TeamDelivery:
        """Only the recipient's actual publications decide which lines are new."""
        announced = {ping.key: ping for packet in published for ping in packet.handled}
        new = (delivery.published_entries(self, announced))
        wakes = delivery.publishes() and (
            self.open_wakes or any(not ping.parked(self.stopped_threads) for ping in new)
        )
        packet = (TeamDecisions(recipient, self.handled, new, self.waiting,
                                not_applied=self.not_applied)
                  if wakes or self.not_applied
                  else TeamUpdateNotice(recipient, self.handled, not_applied=self.not_applied))
        return TeamDelivery(packet, self.opened)


@dataclass(frozen=True)
class TeamUpdate(OwnerNotice, TeamObservation, PingLines, declared_name=None):
    teammate: ThreadIncarnation
    handled: tuple[Ping, ...]
    not_applied: tuple[str, ...] = field(default=(), kw_only=True)
    publication: PublicationFacts = field(default_factory=UnpublishedFacts, compare=False, kw_only=True)
    role: ClassVar[MessageRole]

    writes: ClassVar[tuple[type[ProducedRow], ...]] = (TeamUpdatePosition,)

    def projections(self, message: Message) -> Iterator[TypedTable]:
        """The packet's position under the teammate birth it was published for."""
        yield TeamUpdatePosition(message.seq, self.teammate.require_recorded().lookup)

    def team_update(self, recipient: ThreadLookup) -> tuple[TeamUpdate, ...]:
        return (self,) if self.teammate.require_recorded().lookup == recipient else ()

    def category(self, spoken: type[MessageCategory]) -> type[MessageCategory]:
        """A board packet speaks in the owner's voice yet is not his words: its own category."""
        return HeartbeatCategory

    def should_publish(self, facts: PublishedFacts, previous: tuple[TeamUpdate, ...]) -> bool:
        return True

    def new_pings(self) -> tuple[Ping, ...]:
        return ()

    def body(self, hud: tuple[str, ...]) -> str:
        """The existing HUD owns presentation; only a sent message claims this text."""
        return "\n".join((
            "BOARD (Core heartbeat; the owner's own words never arrive in this format)",
            "Each rule prints its shared words once; '…' in a header is each row's own words.",
            *hud, "",
            "Full evidence: comms_hud board/open_pings, or the client Team Board (f2)",
        ))

    def board(self, comms: BusContext) -> tuple[BoardEntry, ...]:
        """Any teammate's recorded action disposes of its subject on the shared board."""
        return tuple(ping.board_entry() for ping in self.open_pings(TeamHistory.of_team(comms)))

    def reader_board(self, comms: BusContext, reader: str) -> tuple[BoardEntry, ...]:
        """The open lines addressing ``reader`` that wait on no stopped thread: a tool call
        carries what is that session's own, and the whole board stays in comms_hud."""
        history = TeamHistory.of_team(comms)
        stopped = self.stopped(history.snapshot)
        addressed = tuple(
            ping for ping in self.handled
            if ping.visible_to(reader, stopped)
        )
        return tuple(ping.board_entry() for ping in self.open_selected(history, addressed))

    async def delivered_by(self, bridge: DeliversInput[Message], message: Message) -> type[Outcome]:
        return await self.wake(bridge, message)

    @abstractmethod
    async def wake(self, bridge: DeliversInput[Message], message: Message) -> type[Outcome]:
        """The packet's wake decision is the same on every harness."""

    def require_target(self, target: str, registry: RegistrySnapshot) -> None:
        if registry.require(target).incarnation != self.teammate:
            raise RelationViolationError("Team observations changed recipient incarnation")

    @classmethod
    def latest(cls, comms: BusContext, recipient: ThreadIncarnation) -> tuple[TeamUpdate, ...]:
        """The recipient packet from the heartbeat's one atomic retained publication."""
        # Local import breaks the declaration cycle: TeamHud owns the stored frame and
        # contains TeamUpdate, while TeamUpdate exposes the reader-facing projection.
        from agent_comms.team.team_hud import TeamBoardPublicationStore

        store = TeamBoardPublicationStore.at(comms.root)
        return store.packet_map().get(recipient, ())

    @classmethod
    def published(cls, comms: BusContext, recipient: ThreadIncarnation) -> tuple[TeamUpdate, ...]:
        """The last actual publication: what was announced, not just observed."""
        lookup = recipient.require_recorded().lookup
        with comms.bus.bus.observing() as db:
            messages = TeamUpdatePosition.latest(db, lookup)
        return tuple(packet for message in messages
                     for packet in message.task.team_update(lookup))

    @classmethod
    def published_among(
        cls,
        comms: BusContext,
        recipients: tuple[ThreadIncarnation, ...],
    ) -> dict[ThreadIncarnation, tuple[TeamUpdate, ...]]:
        """The last actual publication for each selected recipient from one bus cut."""
        by_lookup = {
            recipient.require_recorded().lookup: recipient
            for recipient in recipients
        }
        with comms.bus.bus.observing() as db:
            messages = TeamUpdatePosition.latest_among(db, tuple(by_lookup))
        return {
            recipient: tuple(
                packet
                for message in messages.get(lookup, ())
                for packet in message.task.team_update(lookup)
            )
            for lookup, recipient in by_lookup.items()
        }

    @classmethod
    def current_board(cls, comms: BusContext, reader: ThreadIncarnation) -> tuple[BoardEntry, ...]:
        """The retained observation's rows for ``reader``'s tool calls, derived when asked."""
        return tuple(entry for latest in cls.latest(comms, reader)
                     for entry in latest.reader_board(comms, reader.name))

    @classmethod
    def report_failure(cls, recipient: ThreadIncarnation, failure: ServicePassFailing,
                       previous: tuple[TeamUpdate, ...], *,
                       published: tuple[TeamUpdate, ...],
                       now: float) -> TeamUpdate | None:
        """A failed pass clears nothing. Keep its original age, and retry an occurrence
        not yet published even when a muted/failed attempt already retained it."""
        ping = RulePing.capture(failure)
        if any(ping in packet.handled for packet in published):
            return None
        handled = tuple(line for packet in previous for line in packet.handled)
        retained = (handled if ping in handled else
                    (*handled, replace(ping, since=ping.since.continued_from(now))))
        current = next(line for line in retained if line == ping)
        return TeamDecisions(
            recipient, retained, (current,), (),
            not_applied=tuple(line for packet in previous for line in packet.not_applied),
        )

    def send(self, comms: BusContext, hud: tuple[str, ...], *,
             publication: PublicationFacts = UnpublishedFacts()) -> tuple[Message, ...]:
        recipient = comms.registry.require(self.teammate.name)
        packet = replace(self, publication=publication)
        return comms.registry.status(recipient.name).publish_heartbeat(
            lambda: recipient.heartbeat_delivery.publish(lambda: packet.publish(
                comms.messaging, ThreadTarget(packet.teammate.name), packet.body(hud))), ())



@dataclass(frozen=True)
class TeamUpdateNotice(TeamUpdate, declared_name="team_notice"):
    """Publish a changed quiet frame once, without waking for an identical copy."""

    role = NoticeRole()

    def should_publish(self, facts: PublishedFacts, previous: tuple[TeamUpdate, ...]) -> bool:
        return not any(packet.publication == facts for packet in previous)

    async def wake(self, bridge: DeliversInput[Message], message: Message) -> type[Outcome]:
        """The current display has no unresolved request that needs model input."""
        return DeliveredOutcome


@dataclass(frozen=True, slots=True)
class TeamUpdateStore(
    PatternFile,
    EmptyTupleDocument,
    DependentDurableLockedStore[tuple[TeamUpdate, ...]],
    declared_name="team_update_store",
):
    """Legacy per-recipient files retained only for their existing migration controls.

    Product readers and heartbeat writers use TeamBoardPublicationStore, the one atomic
    owner.  No running source path writes these files.
    """

    filename: ClassVar[str] = "team_updates/{lookup}.json"
    record_type = tuple[TeamUpdate, ...]

    @classmethod
    def for_team(cls, root: Path, recipient: ThreadIncarnation) -> Self:
        return cls(cls.path_in(root, lookup=str(recipient.require_recorded().lookup)))

    @classmethod
    def record(cls, root: Path, packet: TeamUpdate) -> None:
        store = cls.for_team(root, packet.teammate)
        store.replace_if_changed((packet,))


@dataclass(frozen=True)
class TeamDecisions(TeamUpdate, declared_name="team_decisions"):
    """The new lines first, then the lines still undisposed, oldest first."""

    decisions: tuple[Ping, ...]
    waiting: tuple[Ping, ...]
    role = ConversationRole()

    async def wake(self, bridge: DeliversInput[Message], message: Message) -> type[Outcome]:
        return await bridge.deliver(message)

    def new_pings(self) -> tuple[Ping, ...]:
        return self.decisions


class AlarmGroup(ViewHeading, affix="Alarms"):
    """Alarm membership shares heading behavior, not the unit-group registry."""

    @classmethod
    @abstractmethod
    def members(cls, packets: tuple[TeamUpdate, ...],
                opened: tuple[Ping, ...], new: tuple[Ping, ...]) -> tuple[Ping, ...]: ...

    @classmethod
    def disposal_sections(cls, section: AlarmSection) -> tuple[AlarmSection, ...]:
        """The heartbeat prints these above the unit tables; the rest follow them."""
        return (section,)

    @classmethod
    def retained_sections(cls, section: AlarmSection) -> tuple[AlarmSection, ...]:
        return ()

    @classmethod
    @abstractmethod
    def admits(cls, ping: Ping, stopped: frozenset[str]) -> bool: ...

    @classmethod
    def row_lines(cls, section: AlarmSection, now: float) -> tuple[str, ...]:
        """Every line of every rule, its shared words printed once in the rule's header."""
        return tuple(line for folded in section.display.folded_rules for line in folded.lines(now))

    @classmethod
    def displays(cls, packets: tuple[TeamUpdate, ...], opened: tuple[Ping, ...],
                 stopped: frozenset[str]) -> tuple[AlarmDisplay, ...]:
        """The recipient-neutral occurrence sets that own alarm display facts."""
        new = tuple(line for packet in packets for ping in packet.new_pings()
                    for line in ping.alarm_pings())
        return tuple(AlarmDisplay(members, group=group)
                     for group in cls.members_with(cls)
                     for members in (tuple(ping for ping in group.members(packets, opened, new)
                                           if group.admits(ping, stopped)),) if members)

class MainAlarms(AlarmGroup, declared_name=None):
    """The groups of the main view: together they are what a parked line would have shown."""

    @classmethod
    def admits(cls, ping: Ping, stopped: frozenset[str]) -> bool:
        """A line waiting on a stopped thread leaves every main-view group."""
        return not ping.parked(stopped)


class NewAlarms(MainAlarms):
    tone = AccentTone

    @classmethod
    def members(cls, packets: tuple[TeamUpdate, ...],
                opened: tuple[Ping, ...], new: tuple[Ping, ...]) -> tuple[Ping, ...]:
        return new


class StillOpenAlarms(MainAlarms):
    tone = WarningTone

    @classmethod
    def members(cls, packets: tuple[TeamUpdate, ...],
                opened: tuple[Ping, ...], new: tuple[Ping, ...]) -> tuple[Ping, ...]:
        new_members = frozenset(new)
        return tuple(line for ping in opened for line in ping.alarm_pings() if line not in new_members)


class RetainedAlarmGroup(AlarmGroup, declared_name=None):
    """An alarm group that does not require disposal."""

    @classmethod
    def disposal_sections(cls, section: AlarmSection) -> tuple[AlarmSection, ...]:
        return ()

    @classmethod
    def retained_sections(cls, section: AlarmSection) -> tuple[AlarmSection, ...]:
        return (section,)


class WatchingAlarms(RetainedAlarmGroup, MainAlarms):
    """A still-failing source remains visible, but it has no teammate disposal to wake for."""

    @classmethod
    def members(cls, packets: tuple[TeamUpdate, ...],
                opened: tuple[Ping, ...], new: tuple[Ping, ...]) -> tuple[Ping, ...]:
        new_members = frozenset(new)
        return tuple(line for packet in packets for ping in packet.handled
                     if not ping.team_disposes for line in ping.alarm_pings() if line not in new_members)


class ParkedAlarms(RetainedAlarmGroup):
    """Lines waiting on a stopped thread: one count below the cards, never on the board.
    Their rows stay in comms_hud's records, and return when the thread runs again."""

    @classmethod
    def row_lines(cls, section: AlarmSection, now: float) -> tuple[str, ...]:
        return ()

    @classmethod
    def admits(cls, ping: Ping, stopped: frozenset[str]) -> bool:
        return ping.parked(stopped)

    @classmethod
    def members(cls, packets: tuple[TeamUpdate, ...],
                opened: tuple[Ping, ...], new: tuple[Ping, ...]) -> tuple[Ping, ...]:
        """Exactly what the main-view groups would have shown, each line once."""
        return tuple(dict.fromkeys(line for group in MainAlarms.members_with(MainAlarms)
                                   for line in group.members(packets, opened, new)))


@dataclass(frozen=True)
class AlarmLine:
    kind: type[DeclaredFamily]
    line: str
    age: Annotated[str, PublicationExclude()]


@dataclass(frozen=True)
class AlarmDisplay(PingSequence):
    """One exact, recipient-neutral alarm occurrence set and its displayed facts."""

    group: type[AlarmGroup]

    def heading(self) -> str:
        return self.group.count_heading(len(self.pings))

    @cached_property
    def by_kind(self) -> Mapping[type[DeclaredFamily], tuple[Ping, ...]]:
        """Rows of one rule share what they ask, so the reader takes them as one decision."""
        grouped: dict[type[DeclaredFamily], list[Ping]] = {}
        for ping in self.pings:
            grouped.setdefault(ping.alarm_kind, []).append(ping)
        return {kind: tuple(pings) for kind, pings in grouped.items()}

    @cached_property
    def folded_rules(self) -> tuple[FoldedRule, ...]:
        """The recipient-neutral words shared by every projection of this display."""
        return tuple(FoldedRule.of(kind, pings) for kind, pings in self.by_kind.items())

    @cached_property
    def digest_source(self) -> tuple[Ping, str, str]:
        """The age-independent digest owned by this exact alarm membership."""
        oldest = min(self.pings, key=lambda ping: ping.since.chronology())
        words = oldest.text.split(" ")
        named = " ".join(words[:14]) + (" …" if len(words) > 14 else "")
        counts = ", ".join(
            f"{len(pings)} {kind.display_label().lower()}"
            for kind, pings in self.by_kind.items()
        )
        return oldest, counts, named

    def digest(self, now: float) -> str:
        """The section in one line: how many of each rule, and the line left longest, so the
        reader sees what is owed and for how long before reading any row."""
        oldest, counts, named = self.digest_source
        return f"{self.heading()}: {counts}. Oldest, {oldest.since.age(now)}: {named}"

    @cached_property
    def facts(self) -> ViewSectionFacts:
        """The publication cells derived once from this exact occurrence set."""
        table = ViewTable(AlarmLine, HudExclude, tuple(
            AlarmLine(ping.alarm_kind, ping.text, ping.since.age(0)) for ping in self.pings
        ))
        return ViewSectionFacts(self.heading(), (table.facts,))


@dataclass(frozen=True)
class AlarmSection:
    """One projection of a shared alarm display source."""

    display: AlarmDisplay

    def text_lines(self, now: float) -> tuple[str, ...]:
        return self.display.group.row_lines(self, now)


class ActionWord(ABC):
    """One word of an action a rule's rows share: written once in the rule's header."""

    @abstractmethod
    def label(self) -> str:
        """How the header prints this word."""

    def filled(self, row: RuleRow) -> tuple[str, ...]:
        """The row's own value for this word; a word every row shares has none."""
        return ()


@dataclass(frozen=True)
class SharedWord(ActionWord):
    word: str

    def label(self) -> str:
        return self.word


@dataclass(frozen=True)
class RowWord(ActionWord):
    """A word each row fills; the header prints its place."""

    position: int

    def label(self) -> str:
        return "…"

    def filled(self, row: RuleRow) -> tuple[str, ...]:
        return (row.action[self.position],)


@dataclass(frozen=True)
class FlagValue(RowWord):
    """A word each row fills after a shared ``--flag``: the header names it by the flag, and a
    row whose own words already show it prints nothing more."""

    flag: str

    def label(self) -> str:
        return self.flag.upper()

    def filled(self, row: RuleRow) -> tuple[str, ...]:
        value = row.action[self.position]
        return () if value in row.shown else (f"{self.flag}={value}",)


@dataclass(frozen=True)
class RuleRow:
    """One ping's own words: what differs from the rest of its rule's rows."""

    ping: Ping
    words: tuple[str, ...]
    action: tuple[str, ...]

    @cached_property
    def shown(self) -> str:
        """Its own words, each short commit spelled in full when its action names that commit,
        so the line carries the full head once instead of twice."""
        return " ".join(next((value for value in self.action if len(word) >= 7 and value.startswith(word)),
                             word) for word in self.words)


@dataclass(frozen=True)
class FoldedRule:
    """A rule's rows share their opening, their closing question and the shape of their action:
    those print once in the header, and each row keeps only its own words and values."""

    kind: type[DeclaredFamily]
    prefix: tuple[str, ...]
    suffix: tuple[str, ...]
    template: tuple[ActionWord, ...]
    rows: tuple[RuleRow, ...]

    arrow: ClassVar[str] = " -> "

    @classmethod
    def of(
        cls, kind: type[DeclaredFamily], pings: tuple[Ping, ...],
    ) -> FoldedRule:
        words = tuple(tuple(ping.text.split(" ")) for ping in pings)
        actions = tuple(cls.action_words(ping.board_actions()) for ping in pings)
        # A lone row shares nothing with anyone: it keeps every word it has.
        room = min(len(row) for row in words) - 1 if len(pings) > 1 else 0
        prefix = cls.common(words, room)
        suffix = cls.common(tuple(row[::-1] for row in words), room - len(prefix))[::-1]
        template = cls.shared_action(actions) if len(pings) > 1 else ()
        return cls(kind, prefix, suffix, template, tuple(
            RuleRow(ping, row[len(prefix):len(row) - len(suffix)], action)
            for ping, row, action in zip(pings, words, actions)))

    @staticmethod
    def action_words(offers: tuple[BoardActionOffer, ...]) -> tuple[str, ...]:
        return tuple(word for index, offer in enumerate(offers)
                     for word in (("or", *offer.words) if index else offer.words))

    @staticmethod
    def common(rows: tuple[tuple[str, ...], ...], room: int) -> tuple[str, ...]:
        shared: list[str] = []
        for column in zip(*rows):
            if len(shared) >= room or len(set(column)) != 1:
                break
            shared.append(column[0])
        return tuple(shared)

    @staticmethod
    def shared_action(actions: tuple[tuple[str, ...], ...]) -> tuple[ActionWord, ...]:
        """Actions of one length align word for word; any other set stays on its rows."""
        if len({len(action) for action in actions}) != 1 or not actions[0]:
            return ()
        template: list[ActionWord] = []
        for position, column in enumerate(zip(*actions)):
            before = template[-1].label() if template else ""
            template.append(
                SharedWord(column[0]) if len(set(column)) == 1
                else FlagValue(position, before[2:]) if before.startswith("--")
                else RowWord(position))
        return tuple(template)

    @cached_property
    def header(self) -> str:
        head = f"{self.kind.declared_name} · {len(self.rows)}"
        shape = " ".join((*self.prefix, "…", *self.suffix)) if self.prefix or self.suffix else ""
        action = (f"{self.arrow}{' '.join(word.label() for word in self.template)}"
                  if self.template else "")
        return f"{head}: {shape}{action}" if shape or action else head

    @cached_property
    def row_stems(self) -> tuple[str, ...]:
        """The exact recipient-bound row text; heartbeat time owns only the trailing ages."""
        result = []
        for row in self.rows:
            values = tuple(value for word in self.template for value in word.filled(row))
            own = f"{self.arrow}{' '.join(row.action)}" if row.action and not self.template else ""
            tail = f" [{' '.join(values)}]" if values else ""
            result.append(f"  {row.shown}{tail}{own}")
        return tuple(result)

    def lines(self, now: float) -> tuple[str, ...]:
        return (
            self.header,
            *(
                f"{stem} · {row.ping.since.age(now)}"
                for stem, row in zip(self.row_stems, self.rows, strict=True)
            ),
        )
