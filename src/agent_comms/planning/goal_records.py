from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from agent_comms.execution.input_attempt import ReservedInput, StoredInput, UnresolvedInput
from agent_comms.execution.input_disposition import InputDispositions
from agent_comms.execution.input_key import BackgroundInputKey, InputKey
from agent_comms.execution.reported_turn import ReportedTurnState
from agent_comms.messaging.live_bus import LivePublishedBus
from agent_comms.messaging.messages import Message
from agent_comms.nominal.field_codec import GoalId
from agent_comms.nominal.lifecycle_capability import Settled
from agent_comms.planning.attempt_resolution import ComplianceDecision, RetryDecision
from agent_comms.planning.goal_wait_recovery import (
    _INELIGIBLE_EXCLUSION_REASON,
    ExcludedInput,
    GoalWaitRecovery,
    GoalWaitReview,
    StandbyReview,
)
from agent_comms.planning.goal_waits import (
    AwaitingProducerWaitReadiness,
    AwaitingTaskWaitReadiness,
    GoalWaits,
    GoalWaitTarget,
    RecordedGoalWait,
)
from agent_comms.planning.goals import Goal
from agent_comms.registry.agent_activity import AgentActivity
from agent_comms.registry.registration import Registration
from agent_comms.registry.registration_change import RegistrationChange
from agent_comms.registry.registry_document import RegistrySnapshot
from agent_comms.registry.registry_store import RegistryEdit
from agent_comms.registry.threads import Thread
from agent_comms.planning.goal_work import GoalWorkSource


@dataclass(frozen=True, slots=True, kw_only=True)
class RecordedGoalInputReview(GoalWaitReview):
    """A prepared dependency-reply review bound to the store that will publish its wait."""

    through_seq: int
    targets: tuple[GoalWaitTarget, ...]
    unknown: tuple[StoredInput, ...]
    eligible_keys: frozenset[InputKey]
    goals: GoalRecords = field(repr=False, compare=False)

    def _current_goal(self, owner: Thread) -> bool:
        """Publishing an input review still requires the exact prepared goal."""
        return owner.goal == self.owner.goal

    def current_for(self, goals: GoalWaitRecovery) -> bool:
        if not super(RecordedGoalInputReview, self).current_for(goals):
            return False
        snapshot = goals.registry.snapshot()
        before = self.snapshot
        return all(any(
            snapshot.same_thread(actual, before, before.require(target.incarnation.name))
            for actual in snapshot.threads_for(target.incarnation)
        ) for target in self.targets)

    def standby_review(self) -> StandbyReview:
        eligible: list[UnresolvedInput] = []
        reviewed: list[UnresolvedInput] = []
        excluded: list[ExcludedInput] = []
        for row in self.unknown:
            if row.key not in self.eligible_keys:
                excluded.append(ExcludedInput.of(row, reason=_INELIGIBLE_EXCLUSION_REASON.for_key(row.key)))
            elif row.reviewed_for_goal(self.goal_id):
                reviewed.append(UnresolvedInput.of(row))
            else:
                eligible.append(UnresolvedInput.of(row))
        return StandbyReview(
            self.goal_id,
            tuple(target.incarnation.name for target in self.targets),
            tuple(item.input_id for item in eligible),
            tuple(eligible),
            tuple(reviewed),
            tuple(excluded),
        )

    def commit_standby(
        self,
        goal: Goal,
        thread: Thread,
        reported_turn: ReportedTurnState,
        wait_for: tuple[str, ...],
        reviewed_inputs: tuple[InputKey, ...],
    ) -> None:
        self.require_current(self.goals, thread)
        wait_targets = self.targets
        aliases = self.owners
        dispositions = self.goals.dispositions
        unknown = {row.key: row for row in self.unknown}
        # An input delivered into this recipient's turn after the inbox cut is already handled.
        delivered = dispositions.read(
            tuple(key for key in reviewed_inputs if key not in unknown)
        ).started_for(aliases)
        reviewed_keys = tuple(
            key for key in dict.fromkeys(reviewed_inputs) if key not in delivered
        )
        for key in reviewed_keys:
            if key not in unknown:
                raise ValueError("Review only this recipient's exact unresolved bus input keys.")
            key.require_bus_input()
        if not set(reviewed_keys) <= self.eligible_keys:
            raise ValueError("Review only direct inputs from these declared dependencies.")
        pending = next(
            (
                row
                for row in self.unknown
                if row.key in self.eligible_keys
                and row.key not in reviewed_keys
                and not row.reviewed_for_goal(goal.id)
            ),
            None,
        )
        if pending is not None:
            sequence = pending.sequence
            raise ValueError(
                f"Dependency reply {sequence} is already pending or UNKNOWN. "
                f"Call comms_inbox with standby={{'goal_id': {goal.id!r}, "
                f"'wait_for': {list(wait_for)!r}}}. Inspect standby_review.messages, then "
                "pass only standby_review.reviewed_inputs to comms_goal to wait "
                "for a later reply. Do not pass excluded owner or other dependency inputs. "
                "This does not mark them STARTED or replay them."
            )
        snapshot = self.goals.registry.snapshot()
        unavailable = tuple(
            target for target in wait_targets
            if not self.goals.agents.answers_later(target.incarnation, snapshot)
        )
        if unavailable:
            stopped = " ".join(f"@{target.incarnation.name} is stopped."
                               for target in unavailable)
            raise ValueError(f"{stopped} Who can get you that result?")
        closed = GoalWaits.closed_wait_group(
            thread.name,
            wait_targets,
            self.goals.waits.read(),
            snapshot,
            self.goals.agents,
        )
        if closed:
            names = ", ".join(f"@{name}" for name in closed)
            raise ValueError(
                f"Standby would close a dependency wait group ({names}). "
                "At least one agent must remain able to work or reply. "
                "Continue independent work or change the dependencies."
            )
        dispositions.review_for_goal(
            reviewed_keys,
            observed=tuple(unknown[key] for key in reviewed_keys),
            owners=aliases,
            goal_id=goal.id,
            goal_revision=goal.revision,
            turn_id=reported_turn,
        )
        # Commit scheduling authority first. A crash before the registry
        # progress update must leave this same goal waiting, not runnable.
        self.goals.waits.record(
            RecordedGoalWait.capture(
                goal, thread, self.through_seq,
                readiness=AwaitingProducerWaitReadiness(), targets=wait_targets,
                target_turn_generations=tuple(
                    snapshot.threads[snapshot.canonical_name(target.incarnation.name)]
                    .turn_lease.stored_generation()
                    for target in wait_targets
                ),
            )
        )


class GoalRecords(GoalWaitRecovery, GoalWorkSource):
    def __init__(self, root: Path, registry: Registration, bus: LivePublishedBus, agents: AgentActivity):
        super().__init__(root, agents)
        self.registry = registry
        self.bus = bus
        self.dispositions = InputDispositions(root)

    def require_thread(self, name: str) -> Thread:
        return self.registry.require(name)

    def is_thread_running(self, name: str) -> bool:
        return bool(self.registry.status(name).running_items(name))

    def registry_snapshot(self) -> RegistrySnapshot:
        return self.registry.snapshot()

    def commit_registration(self, edit: RegistryEdit, change: RegistrationChange) -> None:
        self.registry._commit_registration(edit, change)

    def bus_revision(self) -> int:
        return self.bus.bus.revision()

    def clear_goal_wait(self, goal_id: GoalId) -> bool:
        return self.waits.clear(goal_id)

    def record_task_wait(
        self, owner: Thread, goal_id: GoalId, task: BackgroundInputKey,
    ) -> None:
        """Hold this same active goal on the native task validated at its tool boundary."""
        after_seq = self.bus_revision()
        with self.registry.store.editing() as edit:
            current, = edit.original.snapshot.threads_for(owner.incarnation.require_recorded())
            goal = current.goal.require().require_id(goal_id).require_active()
            self.waits.record(RecordedGoalWait.capture(
                goal, current, after_seq, readiness=AwaitingTaskWaitReadiness(task),
            ))

    def prepare_standby_review(
        self, thread: Thread, goal_id: GoalId, wait_for: Sequence[str]
    ) -> RecordedGoalInputReview:
        return self._goal_input_review(thread, goal_id, wait_for)

    def resume_goal_generation(self, goal_id: GoalId, executing: bool) -> None:
        generation = self.open_goal_store().require_generation(goal_id)
        generation.lifecycle.resume_status(executing)

    def comply_goal_generation(
        self, goal_id: GoalId, decision: ComplianceDecision, executing: bool
    ) -> None:
        store = self.open_goal_store()
        generation = store.require_generation(goal_id)
        generation.lifecycle.continue_work(store, generation, decision)
        resumed = store.require_generation(goal_id)
        resumed.lifecycle.resume_status(executing)

    def retire_goal_generation(self, goal_id: GoalId) -> None:
        # Revoke the old protected goal before replacing its registry identity.
        attempts = self.open_goal_store()
        generation = attempts.snapshot(goal_id)
        if generation is not None and not generation.lifecycle.items_with(Settled, generation):
            attempts.retire_goal(
                goal_id, expected_generation=generation.number,
                attempt_id=generation.attempt_id,
            )

    def create_goal_generation(self, goal_id: GoalId) -> None:
        self.open_goal_store().create_goal(goal_id)

    def authorize_goal_retry(self, goal_id: GoalId, decision: RetryDecision) -> None:
        self.open_goal_store().authorize_current_retry(goal_id, decision)

    def _goal_input_review(
        self, thread: Thread, goal_id: GoalId, wait_for: Sequence[str]
    ) -> RecordedGoalInputReview:
        captured = GoalWaitReview.capture(self, thread.incarnation.require_recorded())
        thread = captured.owner
        snapshot = captured.snapshot
        goal = thread.goal.require().require_id(goal_id).require_active()
        if not wait_for:
            raise ValueError("Standby requires explicit wait_for thread names.")
        resolved = tuple(snapshot.require(target.removeprefix("@")) for target in wait_for)
        if any(target.incarnation == thread.incarnation for target in resolved):
            raise ValueError("A goal cannot wait for its own thread.")
        targets = tuple(
            dict.fromkeys(GoalWaitTarget(target.incarnation.require_recorded()) for target in resolved)
        )
        owners = captured.owners
        dispositions = self.dispositions
        unknown = {row.key: row for row in
                   dispositions.unresolved((snapshot.entry(thread.name),)).unknown(owners)}
        eligible = set()
        incarnation = thread.incarnation.require_recorded()
        lookup = incarnation.lookup
        after_seq = captured.wait.review_after_seq(
            goal, incarnation, targets
        )
        sequences = tuple({
            sequence for row in unknown.values()
            for sequence in row.bus_sequences_through(after_seq)
        })
        senders = tuple(target.incarnation.lookup for target in targets)
        replies: dict[str, Message] = {}
        with self.bus.bus.reading() as source:
            through_seq = source.revision()
            # Preserve older UNKNOWN rows; new inputs begin at this wait's own cursor.
            # Both selections use the same frozen recipient and sender projections.
            page = source.direct_replies(
                lookup, sequences=sequences, limit=len(sequences), descending=False,
                sender_lookups=senders,
            ) if sequences else ()
            while True:
                replies.update({
                    original.message.bus_key(thread): original.message
                    for original in page
                })
                page = source.direct_replies(
                    lookup, after=after_seq, limit=100, descending=False,
                    sender_lookups=senders,
                )
                if not page:
                    break
                after_seq = page[-1].seq
        # Pure document inspection; only explicit successful review persists it.
        document = dispositions.read(tuple(replies)).record(*(
            ReservedInput(
                key, message.seq, thread.name, snapshot.claim_generation(thread.name),
                message.target, message.body,
            )
            for key, message in replies.items()
        ))
        for pending in document.unknown(owners):
            unknown[pending.key] = pending
            eligible.add(pending.key)
        return RecordedGoalInputReview(
            snapshot=captured.snapshot,
            owner=thread,
            wait=captured.wait,
            turn=captured.turn,
            through_seq=through_seq,
            targets=targets,
            unknown=tuple(sorted(unknown.values(), key=lambda row: row.order)),
            eligible_keys=frozenset(eligible),
            goals=self,
        )
