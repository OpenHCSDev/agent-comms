from __future__ import annotations

from abc import abstractmethod
from collections.abc import (
    Awaitable,
    Callable,
)
from dataclasses import (
    dataclass,
    field,
    fields,
    replace,
)
from functools import partial
from typing import (
    TYPE_CHECKING,
    ClassVar,
    Self,
)

import agent_comms.registry.thread_presentation as thread_presentation
from agent_comms.coordination.work import CoordinationWork
from agent_comms.errors import RelationViolationError, RouteChangedError, UnregisteredThreadError
from agent_comms.execution.process_identity import NativeBinding, ProcessIdentity
from agent_comms.execution.native_arguments import GivenArguments
from agent_comms.messaging.message_reference import MessageReference
from agent_comms.nominal.declared_family import DeclaredFamily
from agent_comms.nominal.field_codec import FieldCodec
from agent_comms.registry.notification_selection_read import ThreadSourceReader
from agent_comms.registry.thread_identity import OwnerIdentity
from agent_comms.transport.tool_result import ToolResult

if TYPE_CHECKING:
    from agent_comms.execution.session_lifecycle import AttachedSessionLifecycle
    from agent_comms.presentation import MessageNotification
    from agent_comms.registry.threads import Thread
    from agent_comms.transcript.transcript_wire import (
        AcquiredThreadPresentation,
        TranscriptReadIdentity,
    )


class SessionLoadPlan(CoordinationWork, DeclaredFamily, affix='SessionLoadPlan'):
    @classmethod
    def at_ingress(cls, metadata: object) -> SessionLoadPlan:
        return EnsuringSessionLoadPlan() if metadata is None else FieldCodec.decode(cls, metadata)

    def metadata(self) -> dict:
        return {"agentCommsLoad": FieldCodec.encode(self)}

    @staticmethod
    def witnessed(metadata: object, key: str, witness: type[SessionLoadPlan]) -> SessionLoadPlan:
        """Foreign metadata carries a load witness under its key, or carries none."""
        if isinstance(metadata, dict) and key in metadata:
            return FieldCodec.decode(witness, metadata[key])
        return EnsuringSessionLoadPlan()

    @classmethod
    def at_response(cls, metadata: object) -> SessionLoadPlan:
        return cls.witnessed(metadata, "agentCommsLoad", ExistingSessionLoadPlan)

    @classmethod
    def from_failure(cls, data: object) -> SessionLoadPlan:
        """Decode foreign failure metadata into a plan with its own reload behavior."""
        return cls.witnessed(data, "agentCommsLoadFailure", FailedSessionLoadPlan)

    def superseded_by(self, binding: thread_presentation.ThreadOwnerBinding) -> bool:
        return False

    async def reload_if_superseded(
        self, binding: thread_presentation.LiveThreadOwnerBinding,
        reload: Callable[[SessionLoadPlan], Awaitable[None]],
    ) -> None:
        """A plan without an owner witness cannot request an observed reload."""

    @abstractmethod
    async def resolve(self, lifecycle: AttachedSessionLifecycle, thread: Thread) -> Thread: ...


@dataclass(frozen=True, slots=True)
class EnsuringSessionLoadPlan(SessionLoadPlan):
    async def resolve(self, lifecycle: AttachedSessionLifecycle, thread: Thread) -> Thread:
        return await self.run_worker(partial(
            lifecycle.comms.owners.ensure_owner, thread.name,
            agent_bin=lifecycle.effects.inputs.configuration.launch.binary,
            agent_args=GivenArguments(lifecycle.effects.inputs.configuration.agent_args.argv),
        ))


@dataclass(frozen=True, slots=True)
class WitnessedSessionLoadPlan(SessionLoadPlan):
    """Original load command/response evidence, never current registry state."""

    binding: thread_presentation.ThreadOwnerBinding

    def superseded_by(self, binding: thread_presentation.ThreadOwnerBinding) -> bool:
        return self.binding.superseded_by(binding)

    async def reload_if_superseded(
        self, binding: thread_presentation.LiveThreadOwnerBinding,
        reload: Callable[[SessionLoadPlan], Awaitable[None]],
    ) -> None:
        if self.superseded_by(binding):
            await reload(ExistingSessionLoadPlan(binding))


@dataclass(frozen=True, slots=True)
class ExistingSessionLoadPlan(WitnessedSessionLoadPlan):
    binding: thread_presentation.LiveThreadOwnerBinding

    async def resolve(self, lifecycle: AttachedSessionLifecycle, thread: Thread) -> Thread:
        entry = (await self.run_worker(partial(
            lifecycle.comms.registry.entry, thread.name,
        ))).entry
        if thread.incarnation != self.binding.owner.incarnation:
            raise RelationViolationError("Read-only attachment targets a different thread incarnation")
        current = entry.require_owner_process(self.binding.owner, self.binding.process)
        if not self.binding.process.alive():
            raise RelationViolationError("Read-only attachment owner exited; no owner was started")
        return current


@dataclass(frozen=True, slots=True)
class FailedSessionLoadPlan(WitnessedSessionLoadPlan):
    """The original failed load command's witness; never an input permission."""

    def failure_metadata(self) -> dict:
        return {"agentCommsLoadFailure": FieldCodec.encode(self)}

    async def resolve(self, lifecycle: AttachedSessionLifecycle, thread: Thread) -> Thread:
        raise RelationViolationError("A failed load command cannot be replayed")


@dataclass(frozen=True, kw_only=True)
class ThreadPresentationStatus(DeclaredFamily, affix="ThreadPresentationStatus"):
    """Display activity and warnings, not registry presence or turn authority."""

    details: tuple[str, ...] = ()

    def is_working(self) -> bool:
        return False

    def when_idle(self, ordinary: ThreadPresentation,
                  present: Callable[[ThreadPresentation], ThreadPresentation]) -> ThreadPresentation:
        """Compose idle-only explanations without replacing genuine work."""
        shown = present(replace(ordinary, status=replace(self, details=())))
        return shown.status.with_attention(*self.details).present_attention(shown)

    def present_attention(self, ordinary: ThreadPresentation) -> ThreadPresentation:
        """Warnings change idle paint, never the summary of real work."""
        if self.details:
            ordinary = replace(ordinary, marker="!", summary=self.details[0])
        return replace(ordinary, status=self)

    def activity_presentation(self, title: str, activity: str, detail: str) -> ThreadPresentation:
        return self.present_attention(ThreadPresentation(title, "✓", "Ready", status=self))

    def compact_detail(self, summary: str, detail: str) -> str:
        return " · ".join(part for part in (detail, *self.details) if part)

    def require_activity_detail(self, detail: str) -> None:
        if detail:
            raise RelationViolationError("Idle activity cannot carry a detail.")

    def with_attention(self, *details: str) -> ThreadPresentationStatus:
        return replace(self, details=(*self.details, *details))

    def without_work(self) -> ThreadPresentationStatus:
        return IdleThreadPresentationStatus(details=self.details)

    def with_disconnection[T](self, ordinary: T, disconnected: Callable[[], T]) -> T:
        """A failed viewer connection normally supplies the displayed state."""
        return disconnected()

    def include_as_working(self, name):
        """Report whether this thread status counts as working in sidebar aggregation."""
        return ()

    def through_forks[A](self, activity: A, working: Callable[[], A]) -> A:
        """An idle thread whose forks still work reads as working through them."""
        return working()


@dataclass(frozen=True, slots=True)
class IdleThreadPresentationStatus(ThreadPresentationStatus):
    pass


@dataclass(frozen=True, slots=True)
class InactiveThreadPresentationStatus(IdleThreadPresentationStatus):
    """An inactive owner's state is not replaced by a failed viewer connection."""

    def with_disconnection[T](self, ordinary: T, disconnected: Callable[[], T]) -> T:
        return ordinary

    def without_work(self) -> ThreadPresentationStatus:
        return self


@dataclass(frozen=True, slots=True)
class WorkingThreadPresentationStatus(ThreadPresentationStatus):
    def is_working(self) -> bool:
        return True

    def when_idle(self, ordinary: ThreadPresentation,
                  present: Callable[[ThreadPresentation], ThreadPresentation]) -> ThreadPresentation:
        return ordinary

    def present_attention(self, ordinary: ThreadPresentation) -> ThreadPresentation:
        return replace(ordinary, status=self)

    def require_activity_detail(self, detail: str) -> None:
        pass

    def activity_presentation(self, title: str, activity: str, detail: str) -> ThreadPresentation:
        summary = activity.replace("_", " ").replace("-", " ").title()
        if detail := " ".join(detail.split()):
            summary += f" · {detail}"
        return ThreadPresentation(title, "", summary, status=self)

    def compact_detail(self, summary: str, detail: str) -> str:
        return " · ".join(part for part in (detail or summary, *self.details) if part)

    def include_as_working(self, name):
        return (name,)

    def through_forks[A](self, activity: A, working: Callable[[], A]) -> A:
        """A thread already working keeps its own activity."""
        return activity


@dataclass(frozen=True, slots=True)
class StatusPending(ThreadPresentationStatus):
    """The view opened before its first thread observation."""

    def presentation(self, title: str) -> ThreadPresentation:
        return ThreadPresentation(title, "…", "Waiting for agent status", status=self)


@dataclass(frozen=True, slots=True)
class SessionDisconnected(ThreadPresentationStatus):
    """A viewer's session to the thread failed; the owner process may still be live.

    Every place a viewer shows the thread (its row, tab, status line and
    input notice) shows this one state while that session stays failed.
    """

    reason: str

    @property
    def notice(self) -> str:
        return f"Thread disconnected: {self.reason}"

    def presentation(self, title: str) -> ThreadPresentation:
        return ThreadPresentation(title, "✗", self.notice, status=self)

    def over(self, ordinary: ThreadPresentation) -> ThreadPresentation:
        """The ordinary presentation, with its notifications, showing the disconnection."""
        return ordinary.with_paint(self.presentation(ordinary.title))


@dataclass(frozen=True, slots=True)
class ThreadRetired(ThreadPresentationStatus):
    """An observation explicitly reports that the thread is gone."""

    def presentation(self, title: str) -> ThreadPresentation:
        return ThreadPresentation(title, "○", "Thread is no longer available", status=self)


@dataclass(frozen=True, slots=True)
class OtherRouteThread(ThreadPresentationStatus):
    """The view thread lives on a Comms route that is not selected."""

    def presentation(self, title: str) -> ThreadPresentation:
        return ThreadPresentation(title, "↗", RouteChangedError.reader_sentence, status=self)


class ThreadOwnerBinding(
    DeclaredFamily, NativeBinding["ThreadPresentation"], affix="ThreadOwnerBinding",
):
    """A projection of the registry lease, never an alternative owner store."""

    def select_answer[Result](
        self, *, unowned: Callable[[], Result], native: Callable[[], Result],
        held: Callable[[], Result],
    ) -> Callable[[], Result]:
        """Who answers an owner read or request for this binding, chosen without probing
        again: a live native runtime, the bus for an owner whose state the bus holds, or
        nobody (the native owner is not running)."""
        return unowned

    def replaces(self, original: LiveThreadOwnerBinding) -> bool:
        return False

    def superseded_by(self, replacement: ThreadOwnerBinding) -> bool:
        return False

    async def reload_if_superseded(
        self, previous: SessionLoadPlan,
        reload: Callable[[SessionLoadPlan], Awaitable[None]],
    ) -> None:
        """An unavailable owner cannot supply a new existing-session load."""

    def recipient_activity(self, activity, snapshot, thread):
        return snapshot.status(thread.name).recipient_activity(thread.process_identity)

    def native_presentation(self, ordinary: ThreadPresentation) -> ThreadPresentation:
        """Display this acquired binding, without observing another process cut."""
        return replace(ordinary, marker="○", summary="Owner exited",
                       status=ordinary.status.without_work())


@dataclass(frozen=True, slots=True)
class UnavailableThreadOwnerBinding(ThreadOwnerBinding):
    """A native thread whose owner is not running: no runtime answers for it."""


@dataclass(frozen=True, slots=True)
class BusHeldThreadOwnerBinding(ThreadOwnerBinding, declared_name=None):
    """An external CLI's thread. No native runtime serves it; the bus holds its owner state
    (its goal), answers for it, and wakes the CLI through its inbox.

    Who answers is the thread kind's (`Thread.answering_binding`), read beside the published
    lease, so this member never crosses the wire: a viewer decodes the registry lease it has
    always decoded ("unavailable" for a CLI), and a client that predates this member keeps
    reading every presentation (the codec refuses an unknown member)."""

    def select_answer[Result](
        self, *, unowned: Callable[[], Result], native: Callable[[], Result],
        held: Callable[[], Result],
    ) -> Callable[[], Result]:
        return held


@dataclass(frozen=True, slots=True)
class LiveThreadOwnerBinding(ThreadOwnerBinding):
    owner: OwnerIdentity
    process: ProcessIdentity

    def select_answer[Result](
        self, *, unowned: Callable[[], Result], native: Callable[[], Result],
        held: Callable[[], Result],
    ) -> Callable[[], Result]:
        return native

    def native_presentation(self, ordinary: ThreadPresentation) -> ThreadPresentation:
        return ordinary

    def recipient_activity(self, activity, snapshot, thread):
        from agent_comms.registry.agent_activity import LiveRecipientActivity

        return LiveRecipientActivity(thread, activity[thread.name])

    def superseded_by(self, replacement: ThreadOwnerBinding) -> bool:
        return replacement.replaces(self)

    async def reload_if_superseded(
        self, previous: SessionLoadPlan,
        reload: Callable[[SessionLoadPlan], Awaitable[None]],
    ) -> None:
        await previous.reload_if_superseded(self, reload)

    def replaces(self, original: LiveThreadOwnerBinding) -> bool:
        # Both operands are the ORIGINAL registry owner/process witnesses.
        # Queued-input generations use a different counter.
        if self.owner.incarnation != original.owner.incarnation:
            return False
        if self.owner.generation < original.owner.generation:
            return False
        return self != original


@dataclass(frozen=True, slots=True)
class ThreadStatusDisplay:
    """The displayed status, independent of acquired notification history."""

    title: str
    marker: str
    summary: str
    status: ThreadPresentationStatus = IdleThreadPresentationStatus()
    binding: ThreadOwnerBinding = field(default=UnavailableThreadOwnerBinding(), kw_only=True)

    def status_display(self) -> ThreadStatusDisplay:
        return ThreadStatusDisplay(**{
            declared.name: getattr(self, declared.name)
            for declared in fields(ThreadStatusDisplay)
        })

    def same_status(self, other: ThreadStatusDisplay) -> bool:
        """Status equality never traverses acquired source history."""
        return self.status_display() == other.status_display()


@dataclass(frozen=True, slots=True)
class ThreadPresentation(ThreadStatusDisplay, ToolResult):
    """What a viewer shows for a thread, or its declared absence: no acquired evidence."""

    @property
    def notifications(self) -> tuple[MessageNotification, ...]:
        return ()

    @property
    def read_identity(self) -> TranscriptReadIdentity | None:
        return None

    def answering_binding(self) -> ThreadOwnerBinding:
        """Who answers this thread's owner reads and requests. Without a read thread, the
        published registry lease says."""
        return self.binding

    def published(self) -> ThreadPresentation:
        """The value a viewer may receive: this presentation itself."""
        return self

    def sent_notifications(
        self,
    ) -> tuple[tuple[MessageReference, tuple[MessageNotification, ...]], ...]:
        """A presentation without acquired sources holds no sent message."""
        return ()

    def require(self, name: str) -> ThreadPresentation:
        """Require a presentation for a caller already bound to this thread."""
        return self

    def for_status(self, name: str) -> ThreadPresentation:
        """The acquired presentation is already suitable for its status row."""
        return self

    def with_paint(self, shown: ThreadPresentation) -> Self:
        """Change display fields without changing this member or its source evidence."""
        return replace(self, title=shown.title, marker=shown.marker,
                       summary=shown.summary, status=shown.status)

    def collect_revision_input(self, name: str,
                               readable: dict[str, AcquiredThreadPresentation]) -> None:
        """Only acquired evidence can say whether a later revision changed it."""

    def read_sources(self, reader: ThreadSourceReader[ThreadPresentation],
                     name: str) -> ThreadPresentation:
        return reader.read_source(name, self)

    def same_observation(self, other: ThreadPresentation) -> bool:
        """Without acquired evidence, the same observation is the same presentation."""
        return self == other

    @property
    def label(self) -> str:
        return f"{self.marker} {self.title}".strip()


@dataclass(frozen=True, slots=True)
class NoThreadPresentation(ThreadPresentation):
    """No acquired thread: no sources, notifications or readable revision."""

    title: str = ""
    marker: str = ""
    summary: str = ""

    def require(self, name: str) -> ThreadPresentation:
        raise UnregisteredThreadError(f"Thread presentation unavailable: {name}")

    def for_status(self, name: str) -> ThreadPresentation:
        return self.with_paint(ThreadRetired().presentation(name))

    def read_sources(self, reader: ThreadSourceReader[ThreadPresentation],
                     name: str) -> ThreadPresentation:
        return self
