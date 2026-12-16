"""Composition root: state and behavior live on their explicit owners."""

from __future__ import annotations

from agent_comms.context_segments.watcher import WatcherRole
from agent_comms.execution.agent_backend import TurnInputAcknowledger
from agent_comms.execution.context_owner import ContextOwner
from agent_comms.execution.context_store import ContextStore
from agent_comms.execution.harness_session import HarnessSession
from agent_comms.cli_verbs.cli_verb import CliBus
from agent_comms.execution.input_attempt import InputAttempt
from agent_comms.execution.input_disposition import InputDispositions
from agent_comms.execution.input_ingress import InputIngressContext
from agent_comms.execution.input_lookup import InputLookup
from agent_comms.execution.turn_context import NextContextTurn, TurnContext
from agent_comms.messaging.history_views import HistoryViews
from agent_comms.messaging.message_notification import CapturedNotificationEvidence

from collections.abc import AsyncGenerator, Callable
from contextlib import AbstractContextManager, aclosing
from functools import cached_property, partial
from pathlib import Path
from typing import ClassVar

from agent_comms.coordination.work import CoordinationWork
from agent_comms.execution.owner_lifecycle import OwnerLifecycle
from agent_comms.execution.transcript_sources import TranscriptSource
from agent_comms.installer.active_route import CommsRoute, resolve_comms_route
from agent_comms.messaging.agent_inbox import TakenInputStart
from agent_comms.messaging.channel_management import ChannelManagement
from agent_comms.messaging.message_bus import MessageBus
from agent_comms.messaging.message_page import InboxPage
from agent_comms.messaging.message_reference import InboxStart
from agent_comms.messaging.messages import Message
from agent_comms.messaging.publisher import OwnerPublisher
from agent_comms.messaging.watched import FileSource
from agent_comms.registry.catalog_store import ChannelCatalog
from agent_comms.registry.collaboration_ledger import CollaborationLedger
from agent_comms.registry.peer_relation import PeerRelation
from agent_comms.registry.relationships import ThreadRelationships
from agent_comms.registry.roster_visibility import DEFAULT_ROSTER
from agent_comms.registry.thread_identity import ThreadIncarnation
from agent_comms.registry.thread_management import ThreadManagement
from agent_comms.registry.threads import Thread
from agent_comms.storage.maintenance_barrier import MaintenanceBarrier
from agent_comms.team.team_comms import TeamComms
from agent_comms.transcript.transcripts import Transcripts
from agent_comms.transport.bus_context import BusContext
from agent_comms.execution.config_option import ConfigCatalogSource
from agent_comms.execution.config_option import ConfigOption
from dataclasses import dataclass
from agent_comms.execution.context_provenance import OwnerProvenance
from agent_comms.execution.turn_context import InstructionSegment
from agent_comms.nominal.field_codec import FieldCodec
from agent_comms.registry.peer_relation import RelationRecord
import os
from agent_comms.execution.acp_extension import CoordinationChangedUpdate
from agent_comms.execution.process_platform import ProcessIdentity
from agent_comms.registry.agent_activity import AgentActivity
from agent_comms.registry.registration import Registration
from agent_comms.planning.goal_history import GoalHistoryEntry
from agent_comms.planning.goals import GoalPeerChange
from agent_comms.registry.peer_relevance import Informed
from collections.abc import Sequence
from agent_comms.execution.context_provenance import WireProvenance
from agent_comms.messaging.bus import Bus
from agent_comms.messaging.message_reference import MessageReference
from agent_comms.registry.peer_relevance import Prioritized

@dataclass(frozen=True, kw_only=True)
class AwarenessSegment(InstructionSegment):
    """The sources a reader may consult. Each is rendered as its canonical
    `MessageReference.name`, the compact spelling a reader parses into
    `MessageReference(seq, message_id)`; `sources` keeps the references themselves."""

    bus: str
    sources: tuple[MessageReference, ...]

    @classmethod
    def capture(cls, path, records):
        sources = tuple(record.reference for record in records)
        return super().capture(tuple(WireProvenance(reference) for reference in sources),
                               bus=str(path), sources=sources)

    @classmethod
    def for_owner(
        cls, bus: Bus, owner: Thread, relations: Sequence[PeerRelation],
    ) -> tuple[AwarenessSegment, ...]:
        """Bounded frozen-recipient pointers, independent of UI read state.

        The window is the newest received rows, shown in sequence order. Peer relevance
        orders the selected rows, never changes their window.
        """
        first = {
            relation.peer.require_recorded().lookup
            for relation in relations
            if relation.relevance.grants(Prioritized)
        }
        rows = tuple(
            delivery
            for record in bus.received(
                owner.incarnation.require_recorded().lookup, limit=100,
            )
            for delivery in record.deliveries()
        )
        rows = tuple(sorted(
            rows, key=lambda row: (row.sender_lookup not in first, row.seq),
        ))
        return (cls.capture(bus.path, rows),) if rows else ()

    def values(self):
        return {"pointers": FieldCodec.compact({
            "bus": self.bus, "sources": [source.name for source in self.sources],
        }, ensure_ascii=True)}


@dataclass(frozen=True)
class PartnerGoalChange(GoalPeerChange):
    """The latest recorded change to one peer's goal."""

    peer: str
    observed_at: float
    @classmethod
    def latest(cls, peer: str, history: tuple[GoalHistoryEntry, ...]):
        if not history:
            return None
        entry = history[-1]
        goal = entry.after
        values = goal.peer_change_values()
        return cls(peer=peer, observed_at=entry.observed_at,
                   goal=values.goal, state=values.state, progress=values.progress)
@dataclass(frozen=True, kw_only=True)
class PartnerActivitySegment(InstructionSegment):
    changes: tuple[PartnerGoalChange, ...]
    LATEST: ClassVar[int] = 4

    @classmethod
    def capture(cls, owner, relations, goals):
        """The most recent goal change of each peer whose relevance keeps ``owner`` informed."""
        changes = tuple(
            change
            for relation in relations
            if relation.relevance.grants(Informed)
            for change in (
                PartnerGoalChange.latest(relation.peer.name, goals.goal_history(relation.peer.name)),
            )
            if change is not None
        )
        if not changes:
            return None
        changes = tuple(sorted(changes, key=lambda change: change.observed_at)[-cls.LATEST:])
        return super().capture((OwnerProvenance.for_encoded(owner.incarnation, FieldCodec.encode(changes)),), changes=changes)

    def values(self):
        return {"changes": FieldCodec.compact(FieldCodec.encode(self.changes))}


class ThreadConfiguration:
    """Joins a declared thread, its resolved model and its observed context usage."""

    def __init__(self, root: Path, registry: Registration, threads: ThreadManagement,
                 agents: AgentActivity) -> None:
        self.root, self.registry, self.threads, self.agents = root, registry, threads, agents

    def answer(self, name: str) -> CoordinationChangedUpdate:
        """The pick a picker marks current is the model the thread runs: a CLI inbox thread's
        is the model its CLI reported (that CLI's provider), not plain CLI inbox."""
        thread = self.registry.require(name)
        info = self.agents.agent_info_of(thread.name)
        connection = self.threads.connection(thread.name)
        return CoordinationChangedUpdate(
            thread.incarnation.require_recorded(),
            str(self.root.resolve()),
            ProcessIdentity.capture(os.getpid()),
            thread.worktree,
            str(connection.running_model),
            thread.thinking_level.wire_value(),
            thread.display_title,
            info.context_reading(),
            thread.model,
            connection,
        )


@dataclass(frozen=True, kw_only=True)
class RelationshipsSegment(InstructionSegment):
    records: tuple[RelationRecord, ...]

    @classmethod
    def capture(cls, owner, relations):
        """Every relation ``owner`` has, in the order its peers are listed."""
        records = tuple(record for relation in relations for record in relation.records)
        if not records:
            return None
        return super().capture((OwnerProvenance.for_encoded(owner.incarnation, FieldCodec.encode(records)),), records=records)

    def values(self):
        return {"records": FieldCodec.compact(FieldCodec.encode(self.records))}



class Comms(
    BusContext,
    CliBus,
    TeamComms,
    InputIngressContext[Thread],
    TurnInputAcknowledger,
):
    input_dispositions: ClassVar[Callable[[Path], InputLookup[InputAttempt]]] = InputDispositions

    def context_for(self, owner: ContextOwner) -> TurnContext:
        """Preview the next Core context, without recording or authorizing a native request."""
        registry = self.registry.snapshot()
        current = registry.require(owner.name)
        relations = self.relationships.context_relations_at(registry, current)
        context = TurnContext.for_owner(
            current, NextContextTurn(), "",
            tuple(registry.visible_threads(DEFAULT_ROSTER)), relations, self.goals,
        ).with_goal(current, self.goals)
        return self.context_with_awareness(context, current, relations)

    def context_with_awareness(
        self, context: TurnContext, owner: ContextOwner, relations: tuple[PeerRelation, ...],
    ) -> TurnContext:
        """Append relationships, addressed messages and partner goal changes."""
        segments = list(AwarenessSegment.for_owner(self.bus.bus, owner, relations))
        segments.extend(WatcherRole.for_owner(
            owner, self.relationships.shadows(watcher=owner.name),
        ).segments())
        if (rel := RelationshipsSegment.capture(owner, relations)) is not None:
            segments.append(rel)
        if (act := PartnerActivitySegment.capture(owner, relations, self.goals)) is not None:
            segments.append(act)
        for segment in segments:
            context = context.append(segment)
        return context

    def acknowledge_direct_turn_inputs(
        self,
        thread: Thread,
        origins: tuple[Message, ...],
        *,
        bridge: type[HarnessSession],
    ) -> None:
        self.messaging.acknowledge_direct_turn_inputs(
            thread,
            origins,
            bridge=bridge,
        )

    def ignore_direct_turn_inputs(
        self,
        thread: Thread,
        origins: tuple[Message, ...],
        *,
        bridge: type[HarnessSession],
    ) -> None:
        self.messaging.ignore_direct_turn_inputs(
            thread,
            origins,
            bridge=bridge,
        )

    def __init__(self, root: CommsRoute) -> None:
        super().__init__(root)
        self.ledger = CollaborationLedger.at(self.root, self.registry)
        self.contexts = ContextStore(self.root)
        self.owners = OwnerLifecycle(self.root, self.registry, self.bus, self.goals, self.messaging)
        self.transcripts = Transcripts(self.root, self.registry, self.bus)
        self.configuration = ThreadConfiguration(self.root, self.registry, self.threads, self.agents)
        self.channels = ChannelManagement(self.root, self.registry, self.bus, self.threads)
        self.views = HistoryViews(
            self.root,
            self.registry,
            self.bus,
            self.channels,
            self.agents,
            self.transcripts,
            self.messaging,
            self.goals,
            self.ledger,
        )
        self.relationships = ThreadRelationships(self.views)

    def notification_evidence(self) -> CapturedNotificationEvidence:
        reads = self.bus.reads
        return CapturedNotificationEvidence(
            self.root, reads, reads.read_shared(), self.registry.snapshot())

    async def watch(
        self, name: str, *, after: InboxStart = TakenInputStart(),
    ) -> AsyncGenerator[Message]:
        """Wait unlocked; each inbox read owns one client call on a worker, so the caller's loop
        keeps serving, and streaming records nothing."""
        reader = await CoordinationWork.run_worker(partial(self.watched_reader, name))
        maintenance = MaintenanceBarrier(self.registry.store.path)
        bus = self.bus.bus
        sources = (*bus.commit_sources(), FileSource(maintenance.state_path))
        async with aclosing(bus.watch_sources(*sources)) as changes:
            async for _ in changes:
                while True:
                    batch = await CoordinationWork.run_worker(
                        partial(self.watched_batch, name, reader, after))
                    for message in batch.page.messages:
                        yield message
                        after = after.advanced(message.reference)
                    if not batch.remaining:
                        break

    @cached_property
    def threads(self) -> ThreadManagement:
        return ThreadManagement(
            self.root, self.registry, self.bus,
            ChannelCatalog.at(self.root), self.agents, self.owners, self.ledger,
        )

    @cached_property
    def bus(self) -> MessageBus[OwnerPublisher]:
        return MessageBus(self.root, self.registry, OwnerPublisher)

    def watched_reader(self, name: str) -> ThreadIncarnation:
        with Comms.client(self.route) as comms:
            return comms.registry.require(name).incarnation

    def watched_batch(self, name: str, reader: ThreadIncarnation, after: InboxStart) -> InboxPage:
        with Comms.client(self.route) as comms:
            batch = comms.bus.inbox_at(name, comms.registry.snapshot(), after=after)
            reader.require_current(comms.registry.snapshot())
            return batch

    def history_source(self, name: str) -> TranscriptSource:
        """The named thread's transcript source, whose requests a watch follows."""
        with Comms.client(self.route) as comms:
            thread = comms.registry.require(name)
            return thread.runtime.history_source(comms.root, thread.incarnation)


    route: CommsRoute

    @cached_property
    def configuration_catalogs(self) -> ConfigCatalogSource:
        return ConfigOption.catalogs_for(self.route)


def wire(root: Path | str | None = None) -> Comms:
    """Build a Comms wire from an explicit root or the active default route."""
    route = resolve_comms_route(root)
    return Comms(route)


def client_wire(root: Path | str | None = None) -> AbstractContextManager[Comms]:
    """One client call: it borrows the published route until it retires and answers in full.

    Every reader observes committed bus rows without preparing another store.
    """
    return Comms.client(resolve_comms_route(root))
