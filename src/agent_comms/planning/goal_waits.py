"""Declared dependency waits; goal text and private launch grants remain authoritative elsewhere."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from sqlite3 import Connection
from typing import Annotated, ClassVar, Protocol, Self

from metaclass_registry.declared_family import DeclaredFamily
from python_introspect.nominal.field_codec import WireValue

from agent_comms.execution.input_key import BackgroundInputKey
from agent_comms.messaging.bus import BusReader
from agent_comms.messaging.bus_publication import Delivered
from agent_comms.nominal.field_codec import (
    GoalId,
    GoalWaitId,
    ThreadLookup,
    TurnId,
)
from agent_comms.planning.goal_mutation import GoalWaitProjection


class GoalWaitRecoverer(Protocol):
    def recover_replied_goal_wait(self, name: str) -> bool: ...
    def recover_unavailable_goal_wait(self, name: str) -> bool: ...
    def recover_closed_goal_wait(self, name: str) -> bool: ...
from agent_comms.planning.goals import Goal, GoalDeclaration
from agent_comms.registry.agent_activity import AgentActivity
from agent_comms.registry.registry_document import RegistrySnapshot
from agent_comms.registry.thread_identity import RecordedThreadIncarnation
from agent_comms.registry.thread_owned_state import ThreadOwnedState
from agent_comms.registry.threads import Thread
from agent_comms.storage.locked_store import GoalWakeFile
from agent_comms.storage.typed_table import (
    FULL_SCHEMA_REBUILD,
    Column,
    DurableStore,
    ForeignKey,
    Index,
    SchemaRebuild,
    StoreRows,
    TypedTable,
)


@dataclass(frozen=True, slots=True)
class GoalWaitTarget(WireValue):
    incarnation: RecordedThreadIncarnation

    def sent(self, sender_lookup: ThreadLookup) -> bool:
        return sender_lookup == self.incarnation.lookup

    def to_wire(self) -> dict[str, str | float]:
        return self.incarnation.to_wire()

    @classmethod
    def from_wire(cls, data: dict[str, object]) -> GoalWaitTarget:
        return cls(RecordedThreadIncarnation.from_wire(data))

    @classmethod
    def schema(cls) -> dict:
        return RecordedThreadIncarnation.schema()


class WaitAvailability:
    """The dependency wait state owns its input admission and lost producers."""

    def allows_routed_input(self) -> bool:
        return True

    def allows_goal_continuation(self, generation: int) -> bool:
        return False

    def lost_producers(self) -> tuple[GoalWaitTarget, ...]:
        return ()

    def notice(self) -> str:
        return ""


class WaitReadiness(WaitAvailability, DeclaredFamily, affix="WaitReadiness"):
    """Whether the original dependency record still holds the waiter asleep."""

    def retains_independent_work(
        self, wait: RecordedGoalWait, peer: Thread, snapshot: RegistrySnapshot,
        agents: AgentActivity,
    ) -> bool:
        return agents.is_working(peer.incarnation, snapshot) and not peer.turn_lease.reports(
            wait.report_turn_id, wait.report_turn_generation,
        )

    def after_task(self, task: BackgroundInputKey, generation: int) -> WaitReadiness:
        return self

    def after_silence(self, generation: int) -> WaitReadiness:
        return CoordinationRequiredWaitReadiness(wake_generation=generation)

    def execution[Execution](self, source: GoalWaitProjection[Execution]) -> Execution:
        return source.standby_execution()

    def reply_sequence(self) -> int:
        return 0

    def recover(self, name: str, recovery: GoalWaitRecoverer) -> bool:
        return (recovery.recover_replied_goal_wait(name)
                or recovery.recover_unavailable_goal_wait(name)
                or recovery.recover_closed_goal_wait(name))


@dataclass(frozen=True)
class AwaitingProducerWaitReadiness(WaitReadiness):
    """Every declared result still has its original producer."""

    def allows_routed_input(self) -> bool:
        return False


class NoSilentWake:
    """Quiet turn finishes do not release this wait."""

    def after_silence(self, generation: int) -> Self:
        return self


@dataclass(frozen=True)
class AwakeWaitReadiness(NoSilentWake, WaitReadiness, declared_name=None):
    """A wake returns control without claiming that any result was supplied."""

    wake_generation: int = field(kw_only=True)
    through_seq: int = 0
    unavailable: tuple[GoalWaitTarget, ...] = ()

    def allows_goal_continuation(self, generation: int) -> bool:
        return generation == self.wake_generation

    def execution[Execution](self, source: GoalWaitProjection[Execution]) -> Execution:
        if self.allows_goal_continuation(source.wait_generation()):
            return source.generation_execution()
        return source.standby_execution()

    def reply_sequence(self) -> int:
        return self.through_seq

    def lost_producers(self) -> tuple[GoalWaitTarget, ...]:
        return self.unavailable

    def recover(self, name: str, recovery: GoalWaitRecoverer) -> bool:
        return (recovery.recover_replied_goal_wait(name)
                or recovery.recover_unavailable_goal_wait(name))


@dataclass(frozen=True)
class ReplyReceivedWaitReadiness(AwakeWaitReadiness):
    """A message arrived; the waiter still decides which results it supplies."""


@dataclass(frozen=True)
class CoordinationRequiredWaitReadiness(AwakeWaitReadiness):
    """Return control once after silence while retaining the original dependencies."""


@dataclass(frozen=True)
class ProducerUnavailableWaitReadiness(AwakeWaitReadiness):
    """The waiter must arrange a producer; none of these results was supplied."""

    def notice(self) -> str:
        stopped = " ".join(f"@{target.incarnation.name} is stopped."
                           for target in self.unavailable)
        return f"{stopped} Who can get you that result?"


@dataclass(frozen=True)
class AwaitingTaskWaitReadiness(NoSilentWake, WaitReadiness):
    """An explicitly selected native task still owns the next completion input."""

    task: BackgroundInputKey

    def execution[Execution](self, source: GoalWaitProjection[Execution]) -> Execution:
        return source.task_wait_execution(self.task)

    def retains_independent_work(
        self, wait: RecordedGoalWait, peer: Thread, snapshot: RegistrySnapshot,
        agents: AgentActivity,
    ) -> bool:
        return True

    def after_task(self, task: BackgroundInputKey, generation: int) -> WaitReadiness:
        if task != self.task:
            return self
        return TaskHandledWaitReadiness(wake_generation=generation, task=self.task)

    def recover(self, name: str, recovery: GoalWaitRecoverer) -> bool:
        return False


@dataclass(frozen=True)
class TaskHandledWaitReadiness(AwakeWaitReadiness):
    task: BackgroundInputKey = field(kw_only=True)

    def notice(self) -> str:
        return f"Task {self.task.run_id} is no longer holding this goal. Inspect its saved result."


class GoalWait(WaitAvailability, ABC):
    """A resolved dependency state; only RecordedGoalWait is persisted."""

    @property
    @abstractmethod
    def targets(self) -> tuple[GoalWaitTarget, ...]: ...

    @abstractmethod
    def visit_group(
        self, peer: Thread, snapshot: RegistrySnapshot, agents: AgentActivity,
        pending: list[str],
    ) -> bool:
        """Report an independent peer, otherwise enqueue its own wait."""
        ...

    def retains_independent_work(
        self, peer: Thread, snapshot: RegistrySnapshot, agents: AgentActivity,
    ) -> bool:
        return False

    def after_task(self, task: BackgroundInputKey, generation: int) -> GoalWait:
        return self

    def owner_matches(self, owner: RecordedThreadIncarnation) -> bool:
        return False

    def matches(self, original: Delivered, owner: RecordedThreadIncarnation) -> bool:
        return False

    def review_after_seq(
        self, goal: Goal, owner: RecordedThreadIncarnation, targets: tuple[GoalWaitTarget, ...]
    ) -> int:
        return goal.published_seq

    def clear(self, waits: GoalWaits) -> bool:
        return False

    def publish_over(self, prior: GoalWait, waits: GoalWaits) -> bool:
        return prior.clear(waits)

    def after_silence(self, generation: int) -> GoalWait:
        raise ValueError("Only a recorded dependency wait can return control after silence.")

    def interrupted_by(self, unavailable: tuple[GoalWaitTarget, ...],
                       generation: int) -> GoalWait:
        raise ValueError("Only a recorded dependency wait can lose its producer.")

    def after_reply(self, original: Delivered, agents: AgentActivity,
                    snapshot: RegistrySnapshot, generation: int) -> GoalWait:
        raise ValueError("Only a recorded dependency wait can receive a reply.")

    def current_for(self, goal: Goal, owner: RecordedThreadIncarnation) -> bool:
        return False

    def replies(self, bus: BusReader, owner: RecordedThreadIncarnation) -> tuple[Delivered, ...]:
        return ()

    def has_reply(self, bus: BusReader, owner: RecordedThreadIncarnation) -> bool:
        return bool(self.replies(bus, owner))

    @abstractmethod
    def execution[Execution](self, source: GoalWaitProjection[Execution]) -> Execution: ...

    def recover_if_blocked(self, name: str, recovery: GoalWaitRecoverer) -> bool:
        """Report whether recovery released this wait's scheduling hold."""
        return False


@dataclass(frozen=True, slots=True)
class NoGoalWait(GoalWait):
    def execution[Execution](self, source: GoalWaitProjection[Execution]) -> Execution:
        return source.generation_execution()

    @property
    def targets(self) -> tuple[GoalWaitTarget, ...]:
        return ()

    def visit_group(
        self, peer: Thread, snapshot: RegistrySnapshot, agents: AgentActivity,
        pending: list[str],
    ) -> bool:
        return agents.answers_later(peer.incarnation, snapshot)

    def recover_for_routed_input(self, goals: GoalWaitRecoverer, canonical: str) -> None:
        pass

    def allows_goal_continuation(self, generation: int) -> bool:
        return True


@dataclass(frozen=True, slots=True)
class RecordedGoalWait(GoalWait):
    goal_id: GoalId
    wait_id: GoalWaitId
    revision: int
    after_seq: int
    targets: tuple[GoalWaitTarget, ...] = field()
    owner: RecordedThreadIncarnation
    # An idle dependency has no turn generation at the moment of declaration.
    target_turn_generations: tuple[int | None, ...]
    # Runtime declarations outside a turn explicitly carry no reporting turn.
    report_turn_id: TurnId | None
    report_turn_generation: int | None
    readiness: WaitReadiness = field(default_factory=AwaitingProducerWaitReadiness)

    def __post_init__(self) -> None:
        if (
            len(self.target_turn_generations) != len(self.targets)
            or any(
                generation is not None and (type(generation) is not int or generation <= 0)
                for generation in self.target_turn_generations
            )
        ):
            raise ValueError("A wait requires its owner incarnation and aligned target turns.")
        if (self.report_turn_id is None) != (self.report_turn_generation is None) or (
            self.report_turn_id is not None
            and (
                type(self.report_turn_generation) is not int
                or self.report_turn_generation <= 0
            )
        ):
            raise ValueError("A reporting turn requires both its ID and generation.")

    @classmethod
    def capture(
        cls, goal: Goal, owner: Thread, after_seq: int, *, readiness: WaitReadiness,
        target_threads: Sequence[Thread] = (),
    ) -> RecordedGoalWait:
        lease = owner.turn_lease
        return cls(
            goal_id=goal.id, wait_id=GoalWaitId.mint(), revision=goal.revision,
            after_seq=after_seq,
            targets=tuple(
                GoalWaitTarget(incarnation=t.incarnation.require_recorded())
                for t in target_threads
            ),
            owner=owner.incarnation.require_recorded(),
            report_turn_id=lease.stored_turn_id(),
            report_turn_generation=lease.stored_generation(),
            target_turn_generations=tuple(
                t.turn_lease.stored_generation() for t in target_threads
            ),
            readiness=readiness,
        )

    def retains_independent_work(
        self, peer: Thread, snapshot: RegistrySnapshot, agents: AgentActivity,
    ) -> bool:
        return self.readiness.retains_independent_work(self, peer, snapshot, agents)

    def visit_group(
        self, peer: Thread, snapshot: RegistrySnapshot, agents: AgentActivity,
        pending: list[str],
    ) -> bool:
        if self.retains_independent_work(peer, snapshot, agents):
            return True
        pending.append(peer.name)
        return False

    def after_task(self, task: BackgroundInputKey, generation: int) -> RecordedGoalWait:
        return replace(self, readiness=self.readiness.after_task(task, generation))

    def recover_for_routed_input(self, goals: GoalWaitRecoverer, canonical: str) -> None:
        goals.recover_replied_goal_wait(canonical)

    def owner_matches(self, owner: RecordedThreadIncarnation) -> bool:
        return self.owner == owner

    def clear(self, waits: GoalWaits) -> bool:
        return waits.consume(self.goal_id, self.wait_id)

    def execution[Execution](self, source: GoalWaitProjection[Execution]) -> Execution:
        return self.readiness.execution(source)

    def allows_routed_input(self) -> bool:
        return self.readiness.allows_routed_input()

    def allows_goal_continuation(self, generation: int) -> bool:
        return self.readiness.allows_goal_continuation(generation)

    def publish_over(self, prior: GoalWait, waits: GoalWaits) -> bool:
        waits.record(self)
        return True

    def after_silence(self, generation: int) -> RecordedGoalWait:
        return replace(self, readiness=self.readiness.after_silence(generation))

    def interrupted_by(self, unavailable: tuple[GoalWaitTarget, ...],
                       generation: int) -> RecordedGoalWait:
        return replace(self, readiness=ProducerUnavailableWaitReadiness(
            wake_generation=generation,
            through_seq=self.readiness.reply_sequence(), unavailable=unavailable,
        ))

    def lost_producers(self) -> tuple[GoalWaitTarget, ...]:
        return self.readiness.lost_producers()

    def notice(self) -> str:
        return self.readiness.notice()

    def after_reply(self, original: Delivered, agents: AgentActivity,
                    snapshot: RegistrySnapshot, generation: int) -> RecordedGoalWait:
        unavailable = tuple(target for target in self.targets
                            if not agents.answers_later(target.incarnation, snapshot))
        readiness = (ProducerUnavailableWaitReadiness if unavailable
                     else ReplyReceivedWaitReadiness)(
            wake_generation=generation,
            through_seq=original.message.seq, unavailable=unavailable,
        )
        return replace(self, readiness=readiness)

    def current_for(self, goal: GoalDeclaration, owner: RecordedThreadIncarnation) -> bool:
        """A retained wait can survive edits, but not replacement of its owner.

        Callers select the row by goal ID before asking this question. A newer
        goal revision preserves the declared wait; a future wait revision does
        not belong to the observed goal snapshot.
        """
        return self.owner_matches(owner) and goal.accepts_observation(
            self.goal_id, self.revision
        )

    def matches(self, original: Delivered, owner: RecordedThreadIncarnation) -> bool:
        """Join original sender and the actual addressed owner through its source."""
        if not self.owner_matches(owner):
            return False
        return (
            original.message.seq > self.reply_after_seq
            and original.direct_for(owner.lookup)
            and any(target.sent(original.sender_lookup) for target in self.targets)
        )

    def review_after_seq(
        self, goal: Goal, owner: RecordedThreadIncarnation, targets: tuple[GoalWaitTarget, ...]
    ) -> int:
        if self.owner_matches(owner) and {
            target.incarnation.lookup for target in targets
        } == {target.incarnation.lookup for target in self.targets}:
            return self.after_seq
        return super().review_after_seq(goal, owner, targets)

    @property
    def reply_after_seq(self) -> int:
        return max(self.after_seq, self.readiness.reply_sequence())

    def replies(self, bus: BusReader, owner: RecordedThreadIncarnation) -> tuple[Delivered, ...]:
        if not self.owner_matches(owner):
            return ()
        return tuple(
            original for original in bus.direct_replies(
                owner.lookup, after=self.reply_after_seq, limit=1, descending=False,
                sender_lookups=tuple(target.incarnation.lookup for target in self.targets),
            ) if self.matches(original, owner)
        )

    def recover_if_blocked(self, name: str, recovery: GoalWaitRecoverer) -> bool:
        return self.readiness.recover(name, recovery)


@dataclass(frozen=True, kw_only=True)
class OwnerWaitRead:
    """A registry snapshot, the goal owner's thread in it, and that goal's wait, read together."""

    __slots__ = ()

    snapshot: RegistrySnapshot
    owner: Thread
    wait: GoalWait


class GoalWaitsRows(StoreRows):
    """The tables of GoalWaits; each row declares itself one."""


@dataclass(frozen=True, slots=True)
class StoredGoalWaitRow(GoalWaitsRows, TypedTable):
    goal_id: Annotated[GoalId, Column(primary_key=True)]
    wait: RecordedGoalWait

    def record_targets(self, db: Connection) -> None:
        """The stored wait owns the searchable projection of its original targets."""
        GoalWaitTargetRow.delete(db, goal_id=self.goal_id)
        for position, target in enumerate(self.wait.targets):
            GoalWaitTargetRow(self.goal_id, position, target.incarnation.lookup).insert(db)


@dataclass(frozen=True, slots=True)
class GoalWaitTargetRow(GoalWaitsRows, TypedTable):
    goal_id: Annotated[GoalId, Column(primary_key=True)]
    position: Annotated[int, Column(primary_key=True)]
    target_lookup: ThreadLookup
    indexes = (Index(("target_lookup", "goal_id")),)

    @classmethod
    def references(cls) -> tuple[ForeignKey, ...]:
        return (ForeignKey.same(StoredGoalWaitRow, "goal_id", on_delete="CASCADE"),)


@dataclass(frozen=True, slots=True)
class GoalWaits(ThreadOwnedState, DurableStore, GoalWakeFile):
    root: Path
    filename: ClassVar[str] = "goal_waits.sqlite3"
    tables = GoalWaitsRows

    @classmethod
    def carry_schema(
        cls, db: Connection, sharing: tuple[type[TypedTable], ...] = (),
        *, rebuild: SchemaRebuild = FULL_SCHEMA_REBUILD,
    ) -> None:
        super().carry_schema(db, sharing, rebuild=rebuild)
        # Only this materialized index is replaceable; the saved wait records are original.
        GoalWaitTargetRow.delete(db)
        for stored in StoredGoalWaitRow.select(db):
            stored.record_targets(db)

    def _read_all(self) -> dict[str, RecordedGoalWait]:
        with self.snapshot() as db:
            return {
                row.goal_id: row.wait
                for row in StoredGoalWaitRow.read(
                    db.execute(f"SELECT * FROM {StoredGoalWaitRow.declared_name}")
                )
            }

    def read(self) -> dict[str, RecordedGoalWait]:
        return dict(self.remembered("rows", self._read_all))

    def record(self, wait: RecordedGoalWait) -> None:
        self.record_many((wait,))

    def record_many(self, waits: Iterable[RecordedGoalWait]) -> None:
        with self.writing() as db:
            for wait in waits:
                stored = StoredGoalWaitRow(wait.goal_id, wait)
                stored.upsert(db)
                stored.record_targets(db)

    def targeting(
        self, target: RecordedThreadIncarnation
    ) -> tuple[RecordedGoalWait, ...]:
        with self.snapshot() as db:
            return tuple(
                row.wait
                for row in StoredGoalWaitRow.read(
                    db.execute(
                        f"SELECT * FROM {StoredGoalWaitRow.declared_name} WHERE goal_id IN "
                        f"(SELECT goal_id FROM {GoalWaitTargetRow.declared_name} "
                        "WHERE target_lookup=?)",
                        (target.lookup,),
                    )
                )
            )

    def remove_threads(self, threads: Sequence[Thread]) -> None:
        """A wait belongs to its owner's goal, which ends with the declaration."""
        owners = {thread.incarnation.require_recorded().lookup for thread in threads}
        with self.writing() as db:
            for row in StoredGoalWaitRow.read(
                db.execute(f"SELECT * FROM {StoredGoalWaitRow.declared_name}")
            ):
                if row.wait.owner.lookup in owners:
                    StoredGoalWaitRow.delete(db, goal_id=row.goal_id)

    def clear(self, goal_id: GoalId) -> bool:
        if not self.path.exists():
            return False
        with self.writing() as db:
            return StoredGoalWaitRow.delete(db, goal_id=goal_id).rowcount > 0

    def consume(self, goal_id: GoalId, wait_id: GoalWaitId) -> bool:
        if not self.path.exists():
            return False
        with self.writing() as db:
            return StoredGoalWaitRow.delete(
                db, where="goal_id=? AND json_extract(wait, '$.wait_id')=?",
                parameters=(goal_id, wait_id),
            ).rowcount > 0

    def resolve(self, goal: GoalDeclaration) -> GoalWait:
        with self.snapshot() as db:
            return self.resolve_in(db, goal)

    @staticmethod
    def resolve_in(db: Connection, goal: GoalDeclaration) -> GoalWait:
        """One keyed wait from the caller's admitted source cut."""
        for row in StoredGoalWaitRow.select(
            db, where="{goal_id} = ?", parameters=(goal.active().reported_id(),),
        ):
            return row.wait
        return NoGoalWait()

    @staticmethod
    def for_goal(goal: GoalDeclaration, rows: dict[str, RecordedGoalWait]) -> GoalWait:
        return rows.get(goal.active().reported_id(), NoGoalWait())

    @staticmethod
    def current_waits(goal: GoalDeclaration, rows: dict[str, RecordedGoalWait],
                      owner: RecordedThreadIncarnation) -> tuple[RecordedGoalWait, ...]:
        wait = rows.get(goal.reported_id())
        return (wait,) if wait is not None and wait.current_for(goal, owner) else ()

    @classmethod
    def closed_wait_group(
        cls,
        owner: str,
        targets: tuple[GoalWaitTarget, ...],
        rows: dict[str, RecordedGoalWait],
        snapshot: RegistrySnapshot,
        agents: AgentActivity,
    ) -> tuple[str, ...]:
        """Find waits closed by dead targets or waits leading back into the group.

        A live target with no wait of its own is an independent worker even
        while idle between turns. One independent target keeps the group open,
        even if another branch cycles. Call under the wire lock before recording
        a proposed wait so concurrent standby reports cannot both pass.
        """
        pending = [owner]
        seen: set[str] = set()
        while pending:
            name = pending.pop()
            if name in seen:
                continue
            seen.add(name)
            thread = snapshot.threads[name]
            goal = thread.goal.active()
            wait = next(iter(cls.current_waits(
                goal, rows, thread.incarnation.require_recorded(),
            )), NoGoalWait())
            dependencies = targets if name == owner else wait.targets
            for target in dependencies:
                canonical = snapshot.canonical_name(target.incarnation.name)
                peer = snapshot.threads.get(canonical)
                if peer is None or target.incarnation.resolved(snapshot) != peer.incarnation:
                    continue
                if canonical == owner:
                    pending.append(owner)
                    continue
                peer_goal = peer.goal.active()
                peer_wait = next(iter(cls.current_waits(
                    peer_goal, rows, peer.incarnation.require_recorded(),
                )), NoGoalWait())
                if peer_wait.visit_group(peer, snapshot, agents, pending):
                    return ()
        return tuple(sorted(seen))
