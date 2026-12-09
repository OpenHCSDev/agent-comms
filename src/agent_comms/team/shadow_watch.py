"""Event-driven thread shadow / backseat watch owned by Core.

Reads active ``ShadowRelation`` entries from ``RelationshipStore`` (the single durable source
of truth exposed by ``comms_shadow`` and the client's ``ThreadCommsPanel``), tracks each pair's
cursor in ``ShadowCursorStore``, and publishes a non-auto-replying ``ShadowWakeNotice`` whenever
the shadowed target finishes a turn, sends a reply, hits a high-leverage transition (git commit,
push, PR, install, compute launch), or crosses its tool-call threshold.

Whenever ``redeal_every_seconds`` has elapsed since the previous re-deal (or on the first wake
after enabling shadow mode), the packaged ``backseat-coding/SKILL.md`` is re-dealt directly
into the wake body so the shadowing agent does not drift into passive sportscasting.
"""

from __future__ import annotations

import asyncio
import re
import time
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass, replace
from pathlib import Path
from typing import ClassVar

from agent_comms.comms import Comms
from agent_comms.execution.turn_bound import LastTurns
from agent_comms.execution.turn_item import NativeTurnId
from agent_comms.execution.watch_passes import JoinedWatch
from agent_comms.messaging.channel_targets import ThreadTarget
from agent_comms.registry.registry_document import RegistrySnapshot
from agent_comms.registry.relationship_store import ShadowRelation
from agent_comms.registry.thread_identity import RecordedThreadIncarnation, ThreadIncarnation
from agent_comms.registry.threads import Thread
from agent_comms.storage.locked_store import DocumentChange, LockedStore, RuntimeFile
from agent_comms.storage.store_files import DependentStateTier, SingleFileStore
from agent_comms.task_attachments.owner_notices import ShadowWakeNotice

BACKSEAT_SKILL_PATH = Path(__file__).resolve().parent.parent / "skills" / "backseat-coding" / "SKILL.md"

_HIGH_LEVERAGE_TOOLS = frozenset({
    "comms_send",
    "comms_install",
    "comms_order_deliver",
    "comms_goal",
    "comms_set_goal",
    "comms_edit_goal",
})

_HIGH_LEVERAGE_COMMAND = re.compile(
    r"\b("
    r"git\s+(commit|push|merge|rebase|reset|tag)"
    r"|gh\s+pr\s+(create|merge|close)"
    r"|comms_install"
    r"|agent-comms\s+install"
    r"|runpod|vastai|modal\s+(run|deploy)|torchrun|accelerate\s+launch"
    r"|ssh\s+\S+"
    r")\b",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class ShadowCursor:
    """Last observed position of one ``(watcher, target)`` shadow watch."""

    watcher: str
    target: str
    watcher_created: float
    target_created: float
    last_turn_id: NativeTurnId | None = None
    last_turn_event_count: int = 0
    last_tool_count: int = 0
    last_bus_seq: int = 0
    last_working: bool = False
    last_woken_at: float = 0.0
    last_redealt_at: float = 0.0
    wake_count: int = 0

    @property
    def pair_identity(self) -> tuple[ThreadIncarnation, ThreadIncarnation]:
        return (
            RecordedThreadIncarnation(self.watcher, self.watcher_created),
            RecordedThreadIncarnation(self.target, self.target_created),
        )


@dataclass(frozen=True, slots=True)
class ShadowCursorDocument:
    cursors: tuple[ShadowCursor, ...] = ()

    def by_pair(self) -> dict[tuple[ThreadIncarnation, ThreadIncarnation], ShadowCursor]:
        return {cursor.pair_identity: cursor for cursor in self.cursors}


class ShadowCursorStore(
    SingleFileStore, LockedStore[ShadowCursorDocument], DependentStateTier, RuntimeFile
):
    """Runtime cursors for active shadow watches under a bus root."""

    filename = "shadow_cursors.json"
    record_type = ShadowCursorDocument

    def empty(self) -> ShadowCursorDocument:
        return ShadowCursorDocument()


@dataclass(frozen=True, slots=True)
class TargetObservation:
    """Current snapshot of a shadowed target's turn, tool calls, activity, and sent replies."""

    turn_id: NativeTurnId | None
    event_count: int
    tool_count: int
    has_new_assistant: bool
    high_leverage_calls: tuple[str, ...]
    sent_messages: tuple[tuple[int, str, str], ...]
    latest_bus_seq: int
    working: bool
    worktree: str
    goal_summary: str


def _high_leverage_label(tool_name: str, digest: str) -> str | None:
    if tool_name in _HIGH_LEVERAGE_TOOLS:
        return digest[:120]
    match = _HIGH_LEVERAGE_COMMAND.search(digest)
    if match is not None:
        return digest[:120]
    return None


def observe_target(
    comms: Comms,
    snapshot: RegistrySnapshot,
    target: Thread,
    previous: ShadowCursor | None,
) -> TargetObservation:
    """Read target's latest turn digest, activity state, and newly sent bus messages."""
    source = target.runtime.history_source(comms.root, target.incarnation)
    turns = source.turns(LastTurns(count=1))
    turn_id: NativeTurnId | None = None
    event_count = 0
    tool_count = 0
    has_new_assistant = False
    high_leverage: list[str] = []

    if turns:
        latest = turns[0]
        turn_id = latest.turn_id
        event_count = len(latest.events)
        calls = latest.activity_calls
        tool_count = len(calls)
        same_turn = previous is not None and previous.last_turn_id == turn_id
        prev_events = previous.last_turn_event_count if same_turn else 0
        prev_tools = previous.last_tool_count if same_turn else 0
        if event_count > prev_events:
            has_new_assistant = any(
                bool(event.assistant_parts())
                for event in latest.events[prev_events:]
            )
        for call in calls[prev_tools:]:
            label = _high_leverage_label(call.tool_name, call.digest)
            if label is not None:
                high_leverage.append(label)

    lookup = target.incarnation.require_recorded().lookup
    after_seq = previous.last_bus_seq if previous is not None else 0
    sent_rows = comms.bus.bus.sent(lookup, after=after_seq, limit=16, descending=False)
    sent_messages: list[tuple[int, str, str]] = []
    latest_bus_seq = after_seq
    for delivered in sent_rows:
        msg = delivered.message
        if msg.seq > latest_bus_seq:
            latest_bus_seq = msg.seq
        sent_messages.extend(
            (active.seq, active.target, active.body[:120].replace("\n", " "))
            for active in msg.type.conversation_items(msg)
        )

    observed_activity = snapshot.observed_activity(comms.views.agents, (target.name,))
    activity = observed_activity.activity.get(target.name)
    working = bool(activity is not None and activity.state.busy)

    goal_summary = next(
        (goal.text[:200].replace("\n", " ") for goal in target.goal.active()),
        "(no active goal)",
    )

    return TargetObservation(
        turn_id=turn_id,
        event_count=event_count,
        tool_count=tool_count,
        has_new_assistant=has_new_assistant,
        high_leverage_calls=tuple(high_leverage),
        sent_messages=tuple(sent_messages),
        latest_bus_seq=latest_bus_seq,
        working=working,
        worktree=str(target.worktree.path),
        goal_summary=goal_summary,
    )


def _format_wake_body(
    relation: ShadowRelation,
    previous: ShadowCursor,
    obs: TargetObservation,
    triggers: tuple[str, ...],
    skill_text: str | None,
) -> str:
    same_turn = previous.last_turn_id == obs.turn_id
    prev_tools = previous.last_tool_count if same_turn else 0
    prev_events = previous.last_turn_event_count if same_turn else 0
    lines = [
        f"[shadow watch · {relation.target}] {', '.join(triggers)}",
        f"turn_id={obs.turn_id or 'none'} | tools={prev_tools}->{obs.tool_count} | "
        f"events={prev_events}->{obs.event_count} | bus_seq={previous.last_bus_seq}->{obs.latest_bus_seq} | "
        f"state={'working' if obs.working else 'idle'}",
        f"worktree={obs.worktree}",
        f"goal={obs.goal_summary}",
    ]
    if obs.sent_messages:
        for seq, dest, preview in obs.sent_messages[-3:]:
            lines.append(f"  sent seq {seq} -> {dest}: {preview}")
    if obs.high_leverage_calls:
        for call_label in obs.high_leverage_calls[-3:]:
            lines.append(f"  tool: {call_label}")
    lines.append(
        f"Inspect: comms_turns(thread={relation.target!r}, detail='original', "
        "window={'kind': 'last_turns', 'count': 2}) + git -C worktree diff. "
        f"Quiet ticks are silent (no auto-reply to user): steer via comms_send(to={relation.target!r}) "
        "or escalate via comms_send(to='user') only if something actually needs intervention."
    )
    if skill_text:
        lines.append("")
        lines.append("## Re-dealt skill: backseat-coding")
        lines.append(skill_text.strip())
    return "\n".join(lines)


class ShadowWatch(JoinedWatch, declared_name="shadow_watch"):
    """Connector watch that wakes backseat watchers on target transitions."""

    active_period: ClassVar[float] = 2.0
    idle_period: ClassVar[float] = 5.0
    tool_coalesce_seconds: ClassVar[float] = 15.0

    def __init__(self) -> None:
        self._has_active_shadows = False

    async def wait_next(self, default_period: float) -> None:
        period = self.active_period if self._has_active_shadows else min(default_period, self.idle_period)
        await asyncio.sleep(period)

    def baseline_pair(self, comms: Comms, relation: ShadowRelation) -> None:
        """Record the target's current position immediately when shadow mode is toggled on,
        so events happening right after toggling on are never absorbed into a later baseline."""
        snapshot = comms.registry.snapshot()
        watcher = snapshot.threads.get(relation.watcher)
        target = snapshot.threads.get(relation.target)
        if watcher is None or target is None:
            return
        obs = observe_target(comms, snapshot, target, None)
        cursor = ShadowCursor(
            watcher=watcher.name,
            target=target.name,
            watcher_created=watcher.incarnation.wire_birth,
            target_created=target.incarnation.wire_birth,
            last_turn_id=obs.turn_id,
            last_turn_event_count=obs.event_count,
            last_tool_count=obs.tool_count,
            last_bus_seq=obs.latest_bus_seq,
            last_working=obs.working,
        )
        store = ShadowCursorStore.at(comms.root)

        def write(doc: ShadowCursorDocument) -> DocumentChange[ShadowCursorDocument, ShadowCursorDocument]:
            kept = tuple(c for c in doc.cursors if c.pair_identity != cursor.pair_identity) + (cursor,)
            return DocumentChange.to(ShadowCursorDocument(kept))

        store.update(write)

    def watch_pass(self, opened_wire: Callable[[], AbstractContextManager[Comms]]) -> None:
        with opened_wire() as comms:
            self.step(comms)

    def step(self, comms: Comms, *, now: float | None = None) -> tuple[ShadowWakeNotice, ...]:
        """Inspect all active shadow relations once and publish any due shadow wakes."""
        clock = time.time() if now is None else now
        snapshot = comms.registry.snapshot()
        relations = comms.relationships.store.read().resolved(snapshot).shadows
        self._has_active_shadows = bool(relations)
        cursor_store = ShadowCursorStore.at(comms.root)
        if not relations:
            if cursor_store.read().cursors:
                cursor_store.update(lambda _doc: DocumentChange.to(ShadowCursorDocument()))
            return ()

        current_cursors = cursor_store.read().by_pair()
        updated_cursors: list[ShadowCursor] = []
        pending_wakes: list[tuple[ShadowRelation, ShadowWakeNotice, str]] = []
        skill_cache: str | None = None

        for relation in relations:
            watcher = snapshot.threads.get(relation.watcher)
            target = snapshot.threads.get(relation.target)
            if (
                watcher is None
                or target is None
                or watcher.incarnation != relation.watcher_incarnation
                or target.incarnation != relation.target_incarnation
            ):
                continue

            previous = current_cursors.get(relation.pair_identity)
            obs = observe_target(comms, snapshot, target, previous)

            if previous is None:
                # Baseline cursor on first observation: do not replay old history, but leave
                # last_redealt_at=0 so the very first real event deals backseat-coding/SKILL.md.
                updated_cursors.append(ShadowCursor(
                    watcher=watcher.name,
                    target=target.name,
                    watcher_created=watcher.incarnation.wire_birth,
                    target_created=target.incarnation.wire_birth,
                    last_turn_id=obs.turn_id,
                    last_turn_event_count=obs.event_count,
                    last_tool_count=obs.tool_count,
                    last_bus_seq=obs.latest_bus_seq,
                    last_working=obs.working,
                ))
                continue

            same_turn = previous.last_turn_id == obs.turn_id
            prev_tools = previous.last_tool_count if same_turn else 0
            new_tools = max(0, obs.tool_count - prev_tools)
            had_progress = (
                (obs.turn_id and obs.turn_id != previous.last_turn_id)
                or obs.event_count > (previous.last_turn_event_count if same_turn else 0)
                or obs.latest_bus_seq > previous.last_bus_seq
            )

            triggers: list[str] = []
            high_priority = False

            if obs.sent_messages:
                destinations = ", ".join(dict.fromkeys(dest for _seq, dest, _body in obs.sent_messages))
                triggers.append(f"reply_sent -> {destinations}")
                high_priority = True
            if previous.last_working and not obs.working:
                triggers.append("turn_ended")
                high_priority = True
            elif obs.has_new_assistant and not obs.working:
                triggers.append("assistant_reply")
                high_priority = True
            if obs.high_leverage_calls:
                triggers.append(f"high_leverage_tool ({len(obs.high_leverage_calls)})")
                high_priority = True
            if new_tools >= relation.tool_call_threshold:
                if high_priority or (clock - previous.last_woken_at) >= self.tool_coalesce_seconds:
                    triggers.append(f"+{new_tools} tool calls")

            redeal_due = (
                previous.last_redealt_at == 0.0
                or (clock - previous.last_redealt_at) >= relation.redeal_every_seconds
            )
            if not triggers and had_progress and redeal_due and previous.wake_count > 0:
                triggers.append("periodic_skill_redeal")

            if not triggers:
                # Track working-state rise without advancing tool/event wake baseline so
                # turn_ended and tool_call_threshold still trigger accurately.
                updated_cursors.append(replace(
                    previous,
                    watcher=watcher.name,
                    target=target.name,
                    last_working=obs.working,
                    last_bus_seq=max(previous.last_bus_seq, obs.latest_bus_seq),
                ))
                continue

            skill_text: str | None = None
            if redeal_due and BACKSEAT_SKILL_PATH.is_file():
                if skill_cache is None:
                    skill_cache = BACKSEAT_SKILL_PATH.read_text(encoding="utf-8")
                skill_text = skill_cache

            trigger_summary = "; ".join(triggers)
            body = _format_wake_body(relation, previous, obs, tuple(triggers), skill_text)
            notice = ShadowWakeNotice(
                target=target.name,
                turn_id=obs.turn_id,
                trigger=trigger_summary,
                skill_redealt=skill_text is not None,
            )
            pending_wakes.append((relation, notice, body))
            updated_cursors.append(ShadowCursor(
                watcher=watcher.name,
                target=target.name,
                watcher_created=watcher.incarnation.wire_birth,
                target_created=target.incarnation.wire_birth,
                last_turn_id=obs.turn_id,
                last_turn_event_count=obs.event_count,
                last_tool_count=obs.tool_count,
                last_bus_seq=obs.latest_bus_seq,
                last_working=obs.working,
                last_woken_at=clock,
                last_redealt_at=clock if skill_text is not None else previous.last_redealt_at,
                wake_count=previous.wake_count + 1,
            ))

        cursor_store.update(lambda _doc: DocumentChange.to(ShadowCursorDocument(tuple(updated_cursors))))
        published: list[ShadowWakeNotice] = []
        for relation, notice, body in pending_wakes:
            notice.publish(comms.messaging, ThreadTarget(relation.watcher), body)
            published.append(notice)
        return tuple(published)
