"""Status lines for the threads open in views, from one observation per Core revision.

Replaces a read per open view per coordination change: the observation
service reads every open thread's presentation in its own process, and the
model flushes the rows that changed once per frame.
"""

from __future__ import annotations

from abc import ABC
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace

from agent_comms.registry.thread_presentation import (
    IdleThreadPresentationStatus,
    OtherRouteThread,
    SessionDisconnected,
    StatusPending,
    ThreadPresentation,
    ThreadPresentationStatus,
    ThreadRetired,
    ThreadStatusDisplay,
)
from agent_comms.ui_model.changes import KeyedModel
from agent_comms.ui_model.delivery import DeliveryView


class ObservedThreadsContract(ABC):
    """Contract base for an observed batch of thread status updates."""

    __slots__ = ()
    changed: frozenset[str]
    results: Mapping[str, object]


NOTIFICATION_EXCERPT = 110


@dataclass(frozen=True)
class ThreadStatusModel:
    """What an open thread's status line shows, and its one-line overview."""

    name: str
    shown: bool
    lines: tuple[str, ...]
    presentation: ThreadPresentation = field(compare=False)
    summary: tuple[str, ...] = ()
    """Overview parts for a collapsed status: first summary line, latest inbound, recent count."""

    _display: ThreadStatusDisplay = field(init=False, repr=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "_display", self.presentation.status_display())

    @property
    def title(self) -> str:
        """The display label for this thread: its presentation title, or its canonical slug."""
        return self.presentation.title or self.name

    @property
    def status(self) -> ThreadPresentationStatus:
        return self.presentation.status

    def with_delivery(self, delivery: DeliveryView) -> ThreadStatusModel:
        return replace(self, presentation=delivery.presentation(self.presentation))

    def disconnected(self, status: SessionDisconnected) -> ThreadStatusModel:
        return self.status.with_disconnection(self, status)

    def apply_disconnection(self, status: SessionDisconnected) -> ThreadStatusModel:
        return ThreadStatusModel.known(self.name, status.over(self.presentation))

    @classmethod
    def known(cls, name: str, presentation: ThreadPresentation) -> ThreadStatusModel:
        """Let the presentation member own its status-row projection."""
        presentation = presentation.for_status(name)
        lines = [presentation.summary, *(detail for detail in presentation.status.details
                                         if detail != presentation.summary)]
        excerpts = []
        latest_summary: str | None = None
        for acknowledgement in presentation.notifications:
            message = acknowledgement.message
            if message is None:
                continue
            excerpt = " ".join(message.body.split())
            if len(excerpt) > NOTIFICATION_EXCERPT:
                excerpt = excerpt[:NOTIFICATION_EXCERPT - 3] + "…"
            excerpts.append(f"{message.target} · {message.sender}: {excerpt} — {acknowledgement.label}")
            if latest_summary is None:
                latest_summary = f"Latest inbound {message.target} from @{message.sender}: {acknowledgement.label}"
        if excerpts:
            lines += ["Recent incoming messages:", *excerpts]
        summary = [presentation.summary.partition("\n")[0] or "Ready"]
        if latest_summary is not None:
            summary.append(latest_summary)
        if len(presentation.notifications) > 1:
            summary.append(f"{len(presentation.notifications)} recent")
        return cls(name, True, tuple(lines), presentation,
                   summary=tuple(summary))

    @classmethod
    def pending(cls, name: str) -> ThreadStatusModel:
        return cls.known(name, StatusPending().presentation(name))

    @classmethod
    def retired(cls, name: str) -> ThreadStatusModel:
        return cls.known(name, ThreadRetired().presentation(name))

    @classmethod
    def other_route(cls, name: str) -> ThreadStatusModel:
        return cls.known(name, OtherRouteThread().presentation(name))

    @classmethod
    def unreadable(cls, name: str, error: Exception) -> ThreadStatusModel:
        return cls.known(name, ThreadPresentation(
            name, "!", str(error), status=IdleThreadPresentationStatus().with_attention(str(error))))


class OpenThreadStatus:
    """Status rows for the threads currently open in views."""

    def __init__(self, schedule: Callable[[Callable[[], None]], None]):
        self.rows: KeyedModel[str, ThreadStatusModel] = KeyedModel(schedule)

    def open(self, name: str) -> ThreadStatusModel:
        """Register the first observation gap; every open view holds a real member."""
        if name not in self.rows.rows:
            self.rows.replace({**self.rows.rows, name: ThreadStatusModel.pending(name)})
        return self.rows.rows[name]

    def observed(self, result: ObservedThreadsContract) -> None:
        """Publish one observation of the open threads.

        A thread whose store was busy keeps its previous row, or its initial
        StatusPending member until the service completes its first read.
        """
        rows = {name: row for name, row in self.rows.rows.items() if name not in result.changed}
        rows.update((name, answer.status_row(name, self)) for name, answer in result.results.items())
        self.rows.replace(rows)

    def clear(self) -> None:
        self.rows.replace({})
