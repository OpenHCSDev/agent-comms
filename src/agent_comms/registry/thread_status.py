from __future__ import annotations

import time
from abc import abstractmethod
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import ClassVar, Self

from metaclass_registry.declared_family import DeclaredFamily

from agent_comms.errors import RelationViolationError, ThreadNotStoppedError, ThreadNotVisibleError
from agent_comms.execution.process_identity import (
    ProcessFence,
    ProcessIdentity,
    ProcessSighting,
    ProcessState,
)
from agent_comms.execution.turn_item import SourceTurn
from agent_comms.execution.turn_lease import (
    FinishedTurnFence,
    NoFinishedTurn,
    TurnCompletion,
    TurnLeaseFence,
)
from agent_comms.messaging.message_reference import MessageReference
from agent_comms.messaging.message_send_reads import PresenceMessageSender
from agent_comms.nominal.field_codec import FieldCodec, TextRepresentation
from agent_comms.nominal.lifecycle_capability import LifecycleCapability
from agent_comms.planning.goals import OrphansHolds
from agent_comms.registry.activity import ObservedActivity
from agent_comms.registry.presence_reads import PresenceEntry, PresenceSnapshot, PresenceThread
from agent_comms.registry.recipient_activity import (
    OnlineRecipientActivity,
    RecipientActivity,
    UnavailableRecipientActivity,
)
from agent_comms.registry.roster_visibility import RosterVisibility
from agent_comms.registry.thread_identity import GenerationCounter, OwnerIdentity
from agent_comms.registry.thread_presentation import (
    InactiveThreadPresentationStatus,
    LiveThreadOwnerBinding,
    ThreadOwnerBinding,
    ThreadPresentation,
    UnavailableThreadOwnerBinding,
)
from agent_comms.registry.thread_reads import ThreadOwnerStatus


class AlwaysListed:
    """Presence listed independently of stopped/archived roster filters."""

    def in_view(self, visibility: RosterVisibility) -> bool:
        return True


class PublishingPresence:
    """Publication permission is independent of appearing as an executable colleague."""

    def require_publication(self) -> None:
        pass


class Visible(PublishingPresence):
    """A presence that can be addressed, started and pinned in channels."""

    def reply(
        self, messaging: PresenceMessageSender, sender: str, target: str, body: str, *,
        answers: tuple[MessageReference, ...], source_turn: SourceTurn,
    ) -> tuple[MessageReference, ...]:
        return (messaging.send(
            sender=sender, target=target, body=body,
            answers=answers, source_turn=source_turn,
        ).message.reference,)

    def allows_owner_control(self) -> bool:
        return True

    def require_visible(self, message: str = "Initial direct target must be visible.") -> None:
        pass

    def publish_heartbeat[Sent](self, publish: Callable[[], Sent], unsent: Sent) -> Sent:
        return publish()


@dataclass(frozen=True)
class ThreadStatus(
    LifecycleCapability,
    DeclaredFamily,
    ProcessFence['ThreadStatus'],
    ThreadOwnerStatus[PresenceSnapshot, PresenceThread],
    affix='ThreadStatus',
):
    def may_be_active(self) -> bool:
        return False

    def stopped_items[T](self, item: T) -> tuple[T, ...]:
        return ()

    def unstopped_items[T](self, item: T) -> tuple[T, ...]:
        return (item,)

    def stopping_items[T](self, item: T) -> tuple[T, ...]:
        """Return ``item`` only while this thread is fenced awaiting host session retirement."""
        return ()

    def select_owner_start[R](
        self, *, active: Callable[[], R], stopping: Callable[[], R], vacant: Callable[[], R],
    ) -> R:
        """Choose how starting a native owner treats a thread that still has a live host."""
        return vacant()

    def classify_listing(
        self, record, live: list[str], stopped_unread: list[str], stopped_idle: list[str],
    ) -> None:
        del stopped_unread, stopped_idle
        live.append(record.compact_text())

    def receiving_items[T](self, item: T) -> tuple[T, ...]:
        return ()

    def unreceiving_items[T](self, item: T) -> tuple[T, ...]:
        return (item,)

    def recipient_activity(self, process: ProcessState) -> RecipientActivity:
        return UnavailableRecipientActivity()

    def is_archived(self) -> bool:
        return False

    def is_vacant(self) -> bool:
        return False

    def holds_process(self) -> bool:
        return False

    def require_hold_consent(self, require_consent: Callable[[], None]) -> None:
        """A thread that can still act owns the work it holds: changing it needs its consent."""
        require_consent()

    @abstractmethod
    def in_view(self, visibility: RosterVisibility) -> bool:
        """Whether this lifecycle belongs in the requested executable roster."""

    def reply(
        self, messaging: PresenceMessageSender, sender: str, target: str, body: str, *,
        answers: tuple[MessageReference, ...], source_turn: SourceTurn,
    ) -> tuple[MessageReference, ...]:
        """Unavailable recipients retain their answer in the transcript, not a new DM."""
        return ()

    def registered(self, thread: PresenceThread, last_seen: float) -> ThreadStatus:
        return self

    def declaration(self) -> ThreadStatus:
        return self

    def unbound(self) -> ThreadStatus:
        return self

    def fenced(self) -> ThreadStatus:
        """This stored status while its process still binds it; only a stop has a fence."""
        return self

    def external_registered(self, thread: PresenceThread, now: float) -> ThreadStatus:
        return NoBridgeThreadStatus().registered(thread, now)

    def paused_since(self, last_seen: float) -> tuple[float, ...]:
        return ()

    def seen_at(self, previous: ThreadStatus, recorded: float, now: float) -> float:
        """Timestamp to record on registration; a continuing pause keeps its start time."""
        return now

    def continues_pause(self, recorded: float, now: float) -> float:
        """A non-paused prior status starts a fresh pause clock."""
        return now

    def claimed_readers(self, name: str) -> tuple[str, ...]:
        """The inbox this status claims a reader is taking right now. Every other status
        already says it is not reading, so its inbox is never read to check."""
        return ()

    def answering_later_items[T](self, item: T) -> tuple[T, ...]:
        """Whether a wait on this thread is answered once it reads; a running thread does."""
        return ()

    def require_visible(self, message: str = "Initial direct target must be visible.") -> None:
        raise ThreadNotVisibleError(message)

    def publish_heartbeat[Sent](self, publish: Callable[[], Sent], unsent: Sent) -> Sent:
        """Core's heartbeat never messages an unaddressable thread (archived, deleting, a service):
        its board frame is still written. On 2026-11-02 a packet to such a lead, then a rebase
        reminder to such a branch holder, each failed every pass for the whole team."""
        return unsent

    def require_publication(self) -> None:
        raise RelationViolationError("Message sender is not permitted to publish.")

    def running_items[T](self, item: T) -> tuple[T, ...]:
        return ()

    def require_running(self, message: str = "goal owner is not running") -> None:
        raise RelationViolationError(message)

    def require_active(self, message: str = "live owner is stopped or unavailable") -> None:
        self.require(ActiveThreadPresence, RelationViolationError(message))

    def require_inactive(self, message: str) -> None:
        """Inactive declarations may be changed without an active owner's session."""

    def require_checkout_adoption(self) -> None:
        raise RelationViolationError("Checkout adoption requires an archived source owner")

    def require_stopped(self) -> None:
        raise ThreadNotStoppedError("Retired owner is no longer stopped")

    def require_self_rename(self) -> None:
        """Only the thread's present participant may rename it."""
        raise RelationViolationError("Only a running thread can rename itself.")

    def require_mutable(self, name: str) -> None:
        """Registration/heartbeat may update this thread's presence."""

    def withdraw_owner(self, counter: GenerationCounter, name: str) -> None:
        """Withdraw this presence without inventing an owner it did not hold."""

    def starts_owner(self, nxt: ThreadStatus) -> bool:
        return bool(nxt.items_with(ActiveThreadPresence, nxt))

    def changes_owner(self, nxt: ThreadStatus) -> bool:
        return self.starts_owner(nxt) or nxt.starts_owner(self)

    def native_owner_binding(self, snapshot: PresenceSnapshot, thread: PresenceThread) -> ThreadOwnerBinding:
        return UnavailableThreadOwnerBinding()

    def restart_candidates(self, thread: PresenceThread) -> tuple[PresenceThread, ...]:
        return ()

    def deletable_threads(self, thread: PresenceThread) -> tuple[PresenceThread, ...]:
        return () if thread.process_alive else (thread,)

    def owns_entry(self, entry: PresenceEntry, owner: OwnerIdentity, process: ProcessIdentity) -> bool:
        return False

    def completed_turn(self, lease: TurnLeaseFence) -> TurnCompletion:
        return NoFinishedTurn()

    def restored(self) -> ThreadStatus:
        """Restoring saved provenance never restarts its original process."""
        return StoppedThreadStatus()

    def after_heartbeat(self, name: str) -> ThreadStatus:
        self.require_mutable(name)
        return ProcessThreadStatus()

    def require_deleting(self) -> None:
        raise RelationViolationError("Thread has not entered permanent deletion.")

    def for_deletion(self) -> ThreadStatus:
        return DeletingThreadStatus()

    def allows_owner_control(self) -> bool:
        return False

    def allows_owner_start(self, *, process: ProcessState) -> bool:
        return self.allows_owner_control()

    def native_presentation(
        self, process: ProcessState, ordinary: ThreadPresentation, binding: ThreadOwnerBinding,
    ) -> ThreadPresentation:
        return ordinary

    def external_presentation(
        self, process: ProcessState, ordinary: ThreadPresentation,
    ) -> ThreadPresentation:
        return ordinary

    def presentation(
        self, title: str, activity: ObservedActivity,
        idle: Callable[[ThreadPresentation], ThreadPresentation],
    ) -> ThreadPresentation:
        return ThreadPresentation(title, "○", self.display_label(),
                                  status=InactiveThreadPresentationStatus())

    def active_checkout_matches(self, thread):
        """Report whether a non-archived thread matches the resolved worktree path."""
        return (thread.name,)


class HostBoundPresence:
    """A session still running in the recorded process: it keeps that host alive, and a
    restart retires and relaunches it while the process lives."""

    def holds_process(self) -> bool:
        return True

    def restart_candidates(self, thread: PresenceThread) -> tuple[PresenceThread, ...]:
        return thread.role.executor(thread) if thread.process_alive else ()


class ActiveThreadPresence(
    HostBoundPresence, AlwaysListed, Visible, ThreadStatus, ProcessSighting[ThreadStatus],
    declared_name=None,
):
    """Shared semantics of running and idle owners; not a second state family."""

    def may_be_active(self) -> bool:
        return True

    def receiving_items[T](self, item: T) -> tuple[T, ...]:
        return (item,)

    def unreceiving_items[T](self, item: T) -> tuple[T, ...]:
        return ()

    def recipient_activity(self, process: ProcessState) -> RecipientActivity:
        return UnavailableRecipientActivity() if process.offline() else OnlineRecipientActivity()

    def registered(self, thread: PresenceThread, last_seen: float) -> ThreadStatus:
        return thread.process_identity.thread_status(self, last_seen)

    def process_seen(self, process: ProcessState) -> ThreadStatus:
        return self if process.alive() else StoppedThreadStatus()

    def heartbeat_seen(self, last_seen: float) -> ThreadStatus:
        return HeartbeatThreadStatus().when_seen(last_seen)

    def require_inactive(self, message: str) -> None:
        raise RelationViolationError(message)

    def select_owner_start[R](
        self, *, active: Callable[[], R], stopping: Callable[[], R], vacant: Callable[[], R],
    ) -> R:
        return active()

    def starts_owner(self, nxt: ThreadStatus) -> bool:
        return False

    def withdraw_owner(self, counter: GenerationCounter, name: str) -> None:
        counter.advance(name)

    def native_owner_binding(self, snapshot: PresenceSnapshot, thread: PresenceThread) -> ThreadOwnerBinding:
        if not thread.process_alive:
            return super().native_owner_binding(snapshot, thread)
        return LiveThreadOwnerBinding(snapshot.owner_identity(thread.name), thread.require_process())

    def deletable_threads(self, thread: PresenceThread) -> tuple[PresenceThread, ...]:
        return ()

    def owns_entry(self, entry: PresenceEntry, owner: OwnerIdentity, process: ProcessIdentity) -> bool:
        return (entry.matches_name(owner.incarnation.name)
                and entry.thread.owned_by(owner, entry.owner_generation, process))

    def completed_turn(self, lease: TurnLeaseFence) -> TurnCompletion:
        return FinishedTurnFence(
            identity=lease.identity, turn_id=lease.turn_id,
            claimed_generation=lease.claimed_generation,
        )

    def for_deletion(self) -> ThreadStatus:
        raise RelationViolationError("Stop a running thread before permanently deleting it.")

    def allows_owner_start(self, *, process: ProcessState) -> bool:
        return process.allows_owner_start()

    def native_presentation(
        self, process: ProcessState, ordinary: ThreadPresentation, binding: ThreadOwnerBinding,
    ) -> ThreadPresentation:
        return process.native_presentation(ordinary, binding)

    def external_presentation(
        self, process: ProcessState, ordinary: ThreadPresentation,
    ) -> ThreadPresentation:
        if process.offline():
            return replace(
                ordinary, marker="○", summary="CLI offline", status=ordinary.status.without_work(),
            )
        return ordinary

    def presentation(
        self, title: str, activity: ObservedActivity,
        idle: Callable[[ThreadPresentation], ThreadPresentation],
    ) -> ThreadPresentation:
        ordinary = activity.ordinary_presentation(title)
        ordinary = ordinary.status.when_idle(ordinary, idle)
        return activity.readiness.presentation(ordinary)


class ProcessThreadStatus(ActiveThreadPresence):
    """A registration awaiting observation, not a saved liveness answer."""

    def process_seen(self, process: ProcessState) -> ThreadStatus:
        return RunningThreadStatus().process_seen(process)


class LiveAnsweringThreadStatus(ThreadStatus, declared_name=None):
    """A thread status whose bridge answers deliveries later."""

    def answering_later_items[T](self, item: T) -> tuple[T, ...]:
        return (item,)


class SelfRenaming(Visible):
    """The current participant may rename its own inbox."""

    def require_self_rename(self) -> None:
        pass


class RunningThreadStatus(
    LiveAnsweringThreadStatus,
    SelfRenaming,
    ActiveThreadPresence,
):
    def running_items[T](self, item: T) -> tuple[T, ...]:
        return (item,)

    def declaration(self) -> ThreadStatus:
        return ProcessThreadStatus()

    def require_running(self, message: str = "goal owner is not running") -> None:
        pass


class HeartbeatThreadStatus(RunningThreadStatus):
    """A processless participant whose presence expires without another heartbeat."""

    max_age: ClassVar[float] = 120.0

    def when_seen(self, last_seen: float) -> ThreadStatus:
        return self if time.time() - last_seen <= self.max_age else StoppedThreadStatus()


class IdleThreadStatus(ActiveThreadPresence):
    pass


class VacantThreadStatus(ThreadStatus, declared_name=None):
    """A thread status representing a vacant thread slot."""

    def is_vacant(self) -> bool:
        return True


class StoppedPresence(Visible, VacantThreadStatus, declared_name=None):
    def stopped_items[T](self, item: T) -> tuple[T, ...]:
        return (item,)

    def unstopped_items[T](self, item: T) -> tuple[T, ...]:
        return ()

    def classify_listing(
        self, record, live: list[str], stopped_unread: list[str], stopped_idle: list[str],
    ) -> None:
        del live
        if record.pending.unread_count() > 0:
            stopped_unread.append(record.compact_text())
        else:
            stopped_idle.append(record.thread.name)

    def registered(self, thread: PresenceThread, last_seen: float) -> ThreadStatus:
        """Stopped never keeps a process binding, so a stored stop still bound is a fence
        whose host has not completed the session."""
        return thread.process_identity.stopped_seen(self)

    def fenced(self) -> ThreadStatus:
        return StoppingThreadStatus()

    def require_stopped(self) -> None:
        pass

    def in_view(self, visibility: RosterVisibility) -> bool:
        return visibility.stopped


class StoppedThreadStatus(OrphansHolds, StoppedPresence):
    """Stopped for good: nothing is running to answer, and work must not wait on it. A session
    finishing its last turn can still write to what it holds, and one whose bridge dropped comes
    back on its own, so those members of StoppedPresence keep their holds."""


class StoppingThreadStatus(HostBoundPresence, StoppedPresence):
    """Fenced against new work while its host completes the session. The binding stays
    until that completion, so a restart cannot race it; a stop sent again completes a
    session the host no longer holds. It is stored as stopped: the kept binding is what
    tells it apart, so the registry's stored format does not change."""

    def declaration(self) -> ThreadStatus:
        return StoppedThreadStatus()

    def stopping_items[T](self, item: T) -> tuple[T, ...]:
        return (item,)

    def select_owner_start[R](
        self, *, active: Callable[[], R], stopping: Callable[[], R], vacant: Callable[[], R],
    ) -> R:
        return stopping()


class CliInboxPresence:
    """The declared inbox resolves its bridge process at every read."""

    def may_be_active(self) -> bool:
        return True

    def registered(self, thread: PresenceThread, last_seen: float) -> ThreadStatus:
        return (ConnectedThreadStatus() if thread.process_identity.alive()
                else NoBridgeThreadStatus())

    def restored(self) -> ThreadStatus:
        """Restoration preserves the inbox declaration, never a liveness answer."""
        return NoBridgeThreadStatus()

    def after_heartbeat(self, name: str) -> ThreadStatus:
        """A CLI command is not a bridge; a heartbeat keeps the inbox as it is."""
        self.require_mutable(name)
        return self


class DeclaredReaderPresence(CliInboxPresence):
    """The session bridge's reader state survives registration and storage."""

    def declaration(self) -> Self:
        return self

    def external_registered(self, thread: PresenceThread, now: float) -> ThreadStatus:
        return self.registered(thread, now)


class ConnectedThreadStatus(DeclaredReaderPresence, RunningThreadStatus):
    """A CLI inbox whose bridge process is watching it. A stopped or frozen process is still
    alive, so the connection is a claim; the inbox it stopped taking is the evidence."""

    def claimed_readers(self, name: str) -> tuple[str, ...]:
        return (name,)


class PausedPresence(ThreadStatus, declared_name=None):
    """A CLI bridge with no confirmed Monitor; last_seen records when the pause began."""

    def paused_since(self, last_seen: float) -> tuple[float, ...]:
        return (last_seen,)

    def seen_at(self, previous: ThreadStatus, recorded: float, now: float) -> float:
        return previous.continues_pause(recorded, now)

    def continues_pause(self, recorded: float, now: float) -> float:
        return recorded


class PausedBridgeThreadStatus(
    LiveAnsweringThreadStatus,
    SelfRenaming,
    DeclaredReaderPresence,
    AlwaysListed,
    PausedPresence,
    StoppedPresence,
):
    """A live session bridge waiting for a Monitor to confirm its probe."""

    def registered(self, thread: PresenceThread, last_seen: float) -> ThreadStatus:
        return self if thread.process_identity.alive() else NoBridgeThreadStatus()


class NoBridgeThreadStatus(SelfRenaming, CliInboxPresence, PausedPresence, StoppedPresence):
    """A CLI inbox with no bridge attached; its messages wait unread.

    Disconnected is its own visibility flag, separate from stopped: a stopped thread
    finished its work, while a disconnected one just has no bridge right now."""

    def in_view(self, visibility: RosterVisibility) -> bool:
        return visibility.disconnected

    def presentation(
        self, title: str, activity: ObservedActivity,
        idle: Callable[[ThreadPresentation], ThreadPresentation],
    ) -> ThreadPresentation:
        return replace(super().presentation(title, activity, idle), summary="CLI inbox · no bridge")


class HiddenThreadStatus(ThreadStatus, declared_name=None):
    """A thread status excluded from user roster views."""

    def in_view(self, visibility: RosterVisibility) -> bool:
        return False


class UnrestorableThreadStatus(ThreadStatus, declared_name=None):
    """A thread status that remains unchanged when restoration is requested."""

    def restored(self) -> ThreadStatus:
        return self


class ServiceThreadStatus(
    UnrestorableThreadStatus,
    PublishingPresence,
    HiddenThreadStatus,
):
    """A service can publish, but has no executable roster row or owner controls."""

    def external_registered(self, thread: PresenceThread, now: float) -> ThreadStatus:
        return self

    def after_heartbeat(self, name: str) -> ThreadStatus:
        return self


class ArchivedThreadStatus(UnrestorableThreadStatus, OrphansHolds, VacantThreadStatus):

    def require_checkout_adoption(self) -> None:
        """Only retired declarations can surrender their checkout grants."""

    def is_archived(self) -> bool:
        return True

    def in_view(self, visibility: RosterVisibility) -> bool:
        return visibility.archived

    def active_checkout_matches(self, thread):
        return ()


class DeletingThreadStatus(HiddenThreadStatus):
    def require_deleting(self) -> None:
        pass

    def require_mutable(self, name: str) -> None:
        raise RelationViolationError(f"Thread {name!r} is being permanently deleted.")


class ThreadStatusName(TextRepresentation[ThreadStatus]):
    @classmethod
    def encode(cls, value: object) -> object:
        return FieldCodec.encode(type(value))

    @classmethod
    def from_text(cls, value: str) -> ThreadStatus:
        return ThreadStatus.member_named(value)()
