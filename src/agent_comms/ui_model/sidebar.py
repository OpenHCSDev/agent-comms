"""The comms sidebar as presentation models: channels and the threads they list.

Rows are derived from one CoordinationSnapshot. The view renders them and
updates only what a flush reports as changed; it does not re-derive comms
meaning (unread kinds, activity, labels) itself.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from functools import cached_property
from typing import ClassVar, NoReturn

from agent_comms.messaging.channel_targets import ChannelTarget, PersonalChannelTarget
from agent_comms.messaging.display_order import ChannelSort, NameChannelSort, ThreadSort
from agent_comms.messaging.display_references import (
    ChannelReference,
    ChannelReferenceReader,
    CurrentDisplayReferences,
    DisplayReference,
    PendingReferences,
    ThreadNames,
    ThreadReference,
    ThreadReferenceIdentity,
    ThreadReferenceReader,
    UnavailableReferences,
)
from agent_comms.messaging.read_ledger import NoReadNotice, ReadNotice
from agent_comms.presentation import CoordinationSnapshot
from agent_comms.registry.thread_views import ThreadView
from agent_comms.registry.thread_identity import ThreadIncarnation
from agent_comms.registry.thread_model import ThreadModel
from agent_comms.registry.thread_presentation import (
    SessionDisconnected,
    ThreadOwnerBinding,
    ThreadPresentationStatus,
)
from agent_comms.registry.thread_status import ActiveThreadPresence
from agent_comms.registry.threads import ConversationPreparation
from agent_comms.ui_model.changes import KeyedModel
from agent_comms.ui_model.unread import UnobservedUnread, UnreadPresentation


@dataclass(frozen=True)
class PersonUnread(ConversationPreparation):
    """Native people keep their saved-reply count even while stopped; external people use the bus."""

    person: ThreadView
    snapshot: CoordinationSnapshot

    def native(self) -> UnreadPresentation:
        return UnreadPresentation.for_thread(self.snapshot, self.person.thread.name)

    def external(self) -> UnreadPresentation:
        return UnreadPresentation.for_bus(self.snapshot, self.person.thread.name)


@dataclass(frozen=True)
class ThreadRowModel(ThreadReferenceIdentity):
    title: str
    label: str
    summary: str
    status: ThreadPresentationStatus
    model: ThreadModel
    unread: UnreadPresentation
    active: bool

    def disconnected(self, status: SessionDisconnected) -> ThreadRowModel:
        return self.status.with_disconnection(self, status)

    def apply_disconnection(self, status: SessionDisconnected) -> ThreadRowModel:
        shown = status.presentation(self.title)
        return replace(self, label=shown.label, summary=shown.summary, status=status)

    def tooltip(self, *, pinned: bool = False, pending_detail: str | None = None) -> str:
        """The thread's hover tooltip: title, current detail, unread detail, pin, model texts.
        Both backends ask this method; before it existed, the TUI assembled the same lines
        inline at the row widget while Qt showed only the title."""
        detail = pending_detail if pending_detail is not None else self.summary
        heading = self.title if self.title == self.name else f"{self.title} (@{self.name})"
        lines: list[str | None] = [heading, detail, self.unread.detail]
        if pinned:
            lines.append("Pinned in this channel")
        lines.extend(self.model.texts())
        return "\n".join(line for line in lines if line)

    @classmethod
    def of(cls, person: ThreadView, unread: UnreadPresentation) -> ThreadRowModel:
        presentation = person.presentation
        return cls(
            person.thread.incarnation, presentation.title, presentation.label, presentation.summary,
            presentation.status, person.thread.model,
            unread,
            bool(person.status.items_with(ActiveThreadPresence, person)),
        )


@dataclass(frozen=True)
class ChannelRowModel:
    """One channel's row. It holds the channel's agent counts and tags, and spells them
    for each place they are shown; a row that pre-baked its label had the counts in a
    string the second line could not get at, and its tags only in a tooltip."""

    name: str
    pinned: bool
    active_agents: int
    registered_agents: int
    archived_agents: int
    tag_channels: tuple[str, ...]
    """The tag channels behind this one, from the channel's own class; its first line lists them."""
    unread: UnreadPresentation
    working_agents: int
    members: tuple[str, ...]
    pinned_members: frozenset[str]
    order: type[ThreadSort]
    read_only: bool = False
    """Whether the channel refuses human messages; carried here so opening a listed channel
    needs no separate CommsChannelTool round trip."""
    member_times: tuple[tuple[str, float], ...] = ()
    """Each member's time on the channel's sort clock: what its row's age counts from."""

    @cached_property
    def member_since(self) -> Mapping[str, float]:
        """Each listed member's time on the sort clock, looked up once per row."""
        return dict(self.member_times)

    @property
    def active(self) -> bool:
        return bool(self.working_agents)

    @property
    def stopped_agents(self) -> int:
        """Threads with no live owner that are not archived."""
        return self.registered_agents - self.active_agents - self.archived_agents

    def label(self) -> str:
        """The row's first line: the channel's name and the tag channels behind it."""
        return f"{'* ' if self.pinned else ''}{', '.join((self.name, *self.tag_channels))}"

    turn_spinner: ClassVar[str] = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
    """The in-turn count's spinner; it turns only while someone in the channel is in turn."""

    def summary(self, phase: float = 0.0) -> str:
        """In turn, online, stopped and total (archived included), each behind its symbol;
        `phase` (0 to 1) is how far the spinner has turned, from the clock its row runs on.

        The card box carries no U+FE0F: with it Textual counts two cells and wcwidth
        terminals (st) count one, so every row holding it drew one cell left of where the
        app thinks and each resize repaint left ghost cells. Bare, both count one; the
        glyph still draws wide, so the space keeps it off the digit."""
        frames = self.turn_spinner
        spinner = frames[int(phase * len(frames)) % len(frames) if self.active else 0]
        return (f"{spinner}{self.working_agents} ⏻{self.active_agents} ⏼{self.stopped_agents}"
                f" 🗃 {self.registered_agents}")

    def tooltip(self) -> str:
        """The same counts in words, for a reader who stopped to hover."""
        return (f"{self.working_agents} in turn · {self.active_agents} online"
                f" · {self.stopped_agents} stopped · {self.archived_agents} archived"
                f" · {self.registered_agents} total")

    @classmethod
    def of(cls, view, snapshot: CoordinationSnapshot, working: frozenset[str]) -> ChannelRowModel:
        channel = view.channel
        return cls(
            channel.name,
            channel.pinned,
            view.active_agents,
            view.registered_agents,
            view.archived_agents,
            channel.tag_channels(),
            UnreadPresentation.for_channel(snapshot, channel.name),
            sum(name in working for name in view.members),
            channel.drawn_members((name for name in view.members if name in snapshot.threads),
                                  snapshot.nested),
            frozenset(view.pinned_members),
            channel.order,
            channel.read_only,
            view.member_times,
        )


@dataclass(frozen=True)
class ReferenceUnread(ABC):
    """The unread count a tab shows from one sidebar observation: under the reference's
    current name, and nothing for a retired reference whose tab can paint once before
    retirement closes it."""

    observation: SidebarObservation

    @abstractmethod
    def under(self, name: str) -> UnreadPresentation:
        """The count this kind of tab reads for a current name."""

    def current(self, reference: DisplayReference) -> UnreadPresentation:
        return self.under(reference.name)

    def retired(self, reference: DisplayReference) -> UnreadPresentation:
        return UnobservedUnread()


@dataclass(frozen=True)
class ThreadUnread(ReferenceUnread, ThreadReferenceReader[UnreadPresentation]):
    """A tab keyed by a thread's birth, following renames and retiring quietly."""


@dataclass(frozen=True)
class PeerUnread(ThreadUnread):
    """A DM tab: the bus conversation with the peer."""

    def under(self, name: str) -> UnreadPresentation:
        return self.observation.bus_unread(name)


@dataclass(frozen=True)
class PersonalChannelUnread(ThreadUnread):
    """A thread's own channel tab: ##name, which a rename moves with the thread."""

    def under(self, name: str) -> UnreadPresentation:
        return self.observation.channel_unread(PersonalChannelTarget.address(name))


@dataclass(frozen=True)
class ListedChannelUnread(ReferenceUnread, ChannelReferenceReader[UnreadPresentation]):
    """A listed #channel tab: its count while declared, nothing once retired."""

    def under(self, name: str) -> UnreadPresentation:
        return self.observation.channel_unread(name)


class SidebarObservation(ABC):
    @abstractmethod
    def status_text(self) -> str: ...

    def shows_status(self) -> bool:
        return True

    def require_snapshot(self) -> CoordinationSnapshot:
        self.unavailable()

    def channel_order(self) -> type[ChannelSort]:
        return NameChannelSort

    def read_marker_notice(self) -> ReadNotice:
        return NoReadNotice()

    def channel_unread(self, target: str) -> UnreadPresentation:
        return UnobservedUnread()

    def bus_unread(self, target: str) -> UnreadPresentation:
        return UnobservedUnread()

    def peer_unread(self, peer: ThreadIncarnation) -> UnreadPresentation:
        """A DM peer's unread, named by its birth: before a read there is no count to show."""
        return UnobservedUnread()

    def personal_unread(self, owner: ThreadIncarnation) -> UnreadPresentation:
        """A thread's own channel's unread, named by the owner's birth: before a read there is
        no count to show."""
        return UnobservedUnread()

    def listed_channel_unread(self, channel: ChannelTarget) -> UnreadPresentation:
        """A listed #channel tab's unread: before a read there is no count to show."""
        return UnobservedUnread()

    def unavailable(self) -> NoReturn:
        raise RuntimeError("Sidebar source has not been observed")

    def thread_names(self) -> ThreadNames:
        """Names only a read answers; a destination that needs none never asks."""
        return UnobservedThreadNames(self)

    @abstractmethod
    def references_for(self, root): ...

    def current_references(
        self, read: Callable[[], CurrentDisplayReferences]
    ) -> CurrentDisplayReferences:
        """Observed display references when already held in memory, else read from Core."""
        return read()

    def thread_owner_binding(self, name: str) -> ThreadOwnerBinding | None:
        """Who answers owner reads for `name` when this observation already holds its thread."""
        return None

    def listed_channel_names(self) -> tuple[str, ...]:
        """The channels the lists show, in order: none before a read."""
        return ()


@dataclass(frozen=True)
class UnobservedThreadNames(ThreadNames):
    """Before the sidebar is read, a thread's or channel's name is this observation's refusal."""

    observation: SidebarObservation

    def thread(self, incarnation: ThreadIncarnation) -> ThreadReference:
        self.observation.unavailable()

    def known_thread_name(self, incarnation: ThreadIncarnation) -> str:
        return incarnation.name

    def channel(self, name: str) -> ChannelReference:
        self.observation.unavailable()


@dataclass(frozen=True)
class WaitingSidebar(SidebarObservation):
    def status_text(self) -> str:
        return "Reading comms"

    def references_for(self, root):
        return PendingReferences(root)


@dataclass(frozen=True)
class FailedSidebar(SidebarObservation):
    error: Exception

    def status_text(self) -> str:
        return str(self.error)

    def unavailable(self) -> NoReturn:
        raise self.error

    def references_for(self, root):
        return UnavailableReferences(root, str(self.error))


@dataclass(frozen=True)
class ObservedSidebar(SidebarObservation):
    snapshot: CoordinationSnapshot

    def status_text(self) -> str:
        return ""

    def shows_status(self) -> bool:
        return False

    def require_snapshot(self) -> CoordinationSnapshot:
        return self.snapshot

    def thread_names(self) -> ThreadNames:
        return self.snapshot.references

    def channel_order(self) -> type[ChannelSort]:
        return self.snapshot.channel_order

    def read_marker_notice(self) -> ReadNotice:
        return self.snapshot.read_marker_notice

    def channel_unread(self, target: str) -> UnreadPresentation:
        return UnreadPresentation.for_channel(self.snapshot, target)

    def bus_unread(self, target: str) -> UnreadPresentation:
        return UnreadPresentation.for_bus(self.snapshot, target)

    def peer_unread(self, peer: ThreadIncarnation) -> UnreadPresentation:
        """The peer's current name and its unread count come from this one snapshot. A name the
        caller resolved from an earlier cut can be one a rename has since replaced, and a
        retired birth answers for itself."""
        return self.snapshot.references.thread(peer).read(PeerUnread(self))

    def personal_unread(self, owner: ThreadIncarnation) -> UnreadPresentation:
        """The owner's current ##channel and its unread count from this one snapshot: a renamed
        owner's tab reads its new channel, and a retired owner's tab reads nothing."""
        return self.snapshot.references.thread(owner).read(PersonalChannelUnread(self))

    def listed_channel_unread(self, channel: ChannelTarget) -> UnreadPresentation:
        """A listed #channel tab's unread from this one snapshot: its count while declared, and
        nothing for a channel this cut no longer holds while retirement closes the tab."""
        return self.snapshot.references.channel(channel.name).read(ListedChannelUnread(self))

    def references_for(self, root):
        return self.snapshot.references.at(root)

    def listed_channel_names(self) -> tuple[str, ...]:
        return tuple(self.snapshot.listed_channels)

    def current_references(
        self, read: Callable[[], CurrentDisplayReferences]
    ) -> CurrentDisplayReferences:
        return self.snapshot.references

    def thread_owner_binding(self, name: str) -> ThreadOwnerBinding | None:
        view = self.snapshot.threads.get(name)
        return None if view is None else view.thread.answering_binding(view.binding)


class SidebarModel:
    """Channels and threads derived from one observed snapshot.

    ``derive`` inspects process identity off the UI thread; ``apply`` publishes
    the resulting rows and observation. Keyed models flush changes once per
    frame through the backend scheduler.
    """

    def __init__(self, schedule: Callable[[Callable[[], None]], None]):
        self.channels: KeyedModel[str, ChannelRowModel] = KeyedModel(schedule)
        self.threads: KeyedModel[str, ThreadRowModel] = KeyedModel(schedule)
        self.observation: SidebarObservation = WaitingSidebar()

    @staticmethod
    def derive(snapshot: CoordinationSnapshot) -> tuple[dict[str, ChannelRowModel], dict[str, ThreadRowModel]]:
        threads = {name: ThreadRowModel.of(
            person, person.thread.prepare_conversation(PersonUnread(person, snapshot)))
            for name, person in snapshot.threads.items()}
        working = frozenset(_item for name, row in threads.items() for _item in row.status.include_as_working(name))
        channels = {name: ChannelRowModel.of(view, snapshot, working)
                    for name, view in snapshot.channels.items()}
        return channels, threads

    def thread_row(self, incarnation: ThreadIncarnation) -> ThreadRowModel | None:
        """The observed row for ``incarnation``, following renames by birth."""
        current = self.observation.thread_names().known_thread_name(incarnation)
        row = self.threads.rows.get(current)
        return row if row is not None and row.incarnation == incarnation else None

    def thread_title(self, incarnation: ThreadIncarnation) -> str:
        """This incarnation's display title when observed, else its best known name."""
        row = self.thread_row(incarnation)
        if row is not None:
            return row.title
        return self.observation.thread_names().known_thread_name(incarnation)

    def listed_channels(self) -> dict[str, ChannelRowModel]:
        """The channel lists' rows, in order. ``channels.rows`` is the lookup by name, which
        also holds every thread's own channel; the observed snapshot decides which are listed."""
        return {name: self.channels.rows[name] for name in self.observation.listed_channel_names()}

    def clear(self, error: Exception) -> None:
        """Retain why the source is unreadable, not a successful empty catalog."""
        self.observation = FailedSidebar(error)
        self.threads.replace({})
        self.channels.replace({})

    def apply(self, snapshot: CoordinationSnapshot,
              derived: tuple[dict[str, ChannelRowModel], dict[str, ThreadRowModel]]) -> None:
        """Publish rows derived from ``snapshot`` (on the UI thread; derivation is not)."""
        channels, threads = derived
        self.observation = ObservedSidebar(snapshot)
        self.threads.replace(threads)
        self.channels.replace(channels)
