"""Display-only references, derived from the original registry and channel catalog.

Finding a reference never creates a delivery mention or changes recipients.
"""

from __future__ import annotations

import re
from abc import ABC, abstractmethod
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from functools import cached_property
from types import MappingProxyType
from typing import Annotated, Self, overload

from metaclass_registry.declared_family import DeclaredFamily

from agent_comms.messaging.channel_targets import IncarnationThreadTarget, ThreadTarget
from agent_comms.messaging.page_traversal import HistorySourceKey
from agent_comms.messaging.snapshot_slices import (
    MappingRowsSlice,
    SnapshotRestored,
    WholeDocumentValue,
)
from agent_comms.nominal.field_codec import SlicePolicy
from agent_comms.registry.registry_names import RegistryNames
from agent_comms.registry.thread_identity import ThreadIncarnation
from agent_comms.registry.thread_identity_source import ThreadIdentitySource
from agent_comms.storage.file_observation import FileObservation
from agent_comms.transport.tool_result import ToolResult


@dataclass(frozen=True)
class DisplayReference(DeclaredFamily, affix="Reference"):
    root: str

    @property
    @abstractmethod
    def name(self) -> str: ...

    def current_in(self, references: DisplayReferences) -> bool:
        return references.contains(self)

    def historical_entry(self, recorded: DisplayReference | None) -> DisplayReference | None:
        return recorded


@dataclass(frozen=True)
class ThreadReferenceIdentity:
    incarnation: ThreadIncarnation

    @property
    def name(self) -> str:
        return self.incarnation.name


class ReferenceReader[Current: DisplayReference, Retired: DisplayReference, Result](ABC):
    """A question whose answer differs between a current and a retired reference. The
    reference calls the hook for what it is, so no reader tests which member it holds."""

    @abstractmethod
    def current(self, reference: Current) -> Result:
        """The answer for a reference the cut holds."""

    @abstractmethod
    def retired(self, reference: Retired) -> Result:
        """The answer for a reference the cut no longer holds."""


class CurrentReference:
    """A reference present in the cut: dispatches readers to ``current``."""

    def read[Retired: DisplayReference, Result](
        self, reader: ReferenceReader[Self, Retired, Result]
    ) -> Result:
        return reader.current(self)


class RetiredReference:
    """A reference absent from the cut: never current, dispatches readers to ``retired``."""

    def current_in(self, references: DisplayReferences) -> bool:
        return False

    def read[Current: DisplayReference, Result](
        self, reader: ReferenceReader[Current, Self, Result]
    ) -> Result:
        return reader.retired(self)


@dataclass(frozen=True)
class ThreadReference(ThreadReferenceIdentity, DisplayReference, declared_name=None):
    """A thread birth as one cut resolved it; it answers each question for its birth,
    so callers never act on a name a redeclared peer may have taken over."""

    @abstractmethod
    def target(self) -> ThreadTarget:
        """Where a send to this birth goes."""

    @abstractmethod
    def read[Result](self, reader: ThreadReferenceReader[Result]) -> Result:
        """The reader's answer for this birth."""


@dataclass(frozen=True)
class ThreadDisplayReference(CurrentReference, ThreadReference):
    """A birth the cut holds: its name is current."""

    def target(self) -> ThreadTarget:
        return ThreadTarget(self.name)


@dataclass(frozen=True)
class RetiredThreadReference(RetiredReference, ThreadReference):
    """A birth the cut no longer holds: its peer was deleted or redeclared. Its recorded
    name is only a label; a new peer may already carry it."""

    def target(self) -> ThreadTarget:
        # Addresses the original birth, which refuses once it is unregistered.
        return IncarnationThreadTarget(self.incarnation)


class ThreadReferenceReader[Result](
    ReferenceReader[ThreadDisplayReference, RetiredThreadReference, Result]
):
    """A question whose answer differs between a current and a retired birth."""


@dataclass(frozen=True)
class HistoricalDisplayReference(ThreadReferenceIdentity, DisplayReference):
    source: str

    def current_in(self, references: DisplayReferences) -> bool:
        # Recorded identity is intentionally not current registry membership.
        return references.accepts_history(self.root)


@dataclass(frozen=True)
class ChannelReference(DisplayReference, declared_name=None):
    """A listed channel as one cut resolved it: current or retired."""

    target: str

    @property
    def name(self) -> str:
        return self.target

    @abstractmethod
    def read[Result](self, reader: ChannelReferenceReader[Result]) -> Result:
        """The reader's answer for this channel."""


@dataclass(frozen=True)
class ChannelDisplayReference(CurrentReference, ChannelReference):
    """A listed channel the cut holds."""

    def historical_entry(self, recorded: DisplayReference | None) -> DisplayReference:
        return self


@dataclass(frozen=True)
class RetiredChannelReference(RetiredReference, ChannelReference):
    """A listed channel the cut no longer holds: deleted or from another bus."""


class ChannelReferenceReader[Result](
    ReferenceReader[ChannelDisplayReference, RetiredChannelReference, Result]
):
    """A question whose answer differs between a declared and a retired channel."""


_NAME_END = re.compile(r"[\w/\\@:-]|\.\w")


@dataclass(frozen=True)
class DisplayReferenceMatch:
    reference: DisplayReference
    start: int
    end: int


class HistoryReferenceSource(ABC):
    """The original recorded identity and names needed to link a history body."""

    __slots__ = ()
    provenance: RegistryNames[ThreadIdentitySource]

    @property
    @abstractmethod
    def key(self) -> HistorySourceKey: ...

    @property
    @abstractmethod
    def snapshot_identity(self) -> tuple[HistorySourceKey, int, FileObservation]: ...


class RegistryReferenceSource(ABC):
    """A UI observation that can read a root's names from Core's registry and channel catalog."""

    @abstractmethod
    async def registry_references(self, root: str) -> ReferenceContext: ...


class ReferenceContext(ABC):
    """Availability is not an empty successful catalog."""
    requires_observation = False

    async def acquire_from(self, read):
        return self

    async def settled(self, observation: RegistryReferenceSource) -> ReferenceContext:
        """The references to draw with now: an answered context is already settled."""
        return self

    @property
    @abstractmethod
    def description(self): ...

    def find(self, text):
        return ()

    def match_whole(self, text: str) -> DisplayReference | None:
        return None

    def contains(self, reference):
        return False

    def accepts_history(self, root):
        return False

    def for_source(self, source: MessageHistory) -> ReferenceContext:
        """The names a body from `source` links through."""
        return source.references_from(self)

    @abstractmethod
    def for_history(self, source: HistoryReferenceSource) -> ReferenceContext:
        """The names a body recorded by an attached history links through."""


class MessageHistory:
    """Where a displayed message was recorded: an attached history snapshot, or nowhere (live)."""

    __slots__ = ()

    def references_from(self, context: ReferenceContext) -> ReferenceContext:
        """The names a body recorded here links through; a live message uses the current ones."""
        return context

    def attached(self) -> tuple[MessageHistory, ...]:
        """The attached source a page lists once for its messages recorded here; none if live."""
        return ()


class NoHistorySource(MessageHistory):
    """A live message: no snapshot recorded it."""

    __slots__ = ()


NO_HISTORY_SOURCE = NoHistorySource()


@dataclass(frozen=True)
class RootedReferences(ReferenceContext):
    root: Annotated[str, SlicePolicy(WholeDocumentValue)]
    requires_observation = True

    async def acquire_from(self, read):
        return await read(self.root)

    def for_history(self, source: HistoryReferenceSource) -> DisplayReferences:
        return DisplayReferences.recorded(self.root, source)


@dataclass(frozen=True)
class ProjectReferences(ReferenceContext):
    """An ordinary project view has no coordination identity to recognize."""
    description = ""

    def for_history(self, source: HistoryReferenceSource) -> ReferenceContext:
        raise ValueError("Recorded references require their original coordination root")


@dataclass(frozen=True)
class PendingReferences(RootedReferences):
    description = "Waiting for the original reference catalog."

    async def settled(self, observation: RegistryReferenceSource) -> ReferenceContext:
        """Names come from the registry and the channel catalog, not from a sidebar capture."""
        return await observation.registry_references(self.root)


@dataclass(frozen=True)
class UnavailableReferences(RootedReferences):
    reason: str

    @property
    def description(self):
        return f"Reference catalog unavailable: {self.reason}"


@dataclass(frozen=True)
class ForeignReferences(RootedReferences):
    observed_root: str

    @property
    def description(self):
        return f"This view belongs to {self.root}; the observed catalog belongs to {self.observed_root}."


@dataclass(frozen=True)
class DisplayReferences(RootedReferences):
    """One observation's unfiltered names; no store, widget or wake state."""

    description = ""
    targets: Mapping[str, DisplayReference] = field(default_factory=dict)

    def at(self, root: str) -> RootedReferences:
        """These names for a view at ``root``; another root's view cannot resolve them."""
        return self if root == self.root else ForeignReferences(root, self.root)

    @staticmethod
    def recorded(root, source) -> DisplayReferences:
        registry = source.provenance
        targets = {name: HistoricalDisplayReference(str(root), thread.incarnation, source.key)
                   for name, thread in registry.named_members()}
        return DisplayReferences(str(root), targets)

    def for_history(self, source: HistoryReferenceSource) -> DisplayReferences:
        try:
            return self.sourced[source.snapshot_identity]
        except KeyError:
            recorded = self.recorded(self.root, source)
            return self.sourced.setdefault(source.snapshot_identity, DisplayReferences(self.root, {
                **{name: entry for name, reference in self.targets.items()
                   if (entry := reference.historical_entry(recorded.targets.get(name))) is not None},
                **recorded.targets,
            }))

    @cached_property
    def sourced(self) -> dict[object, DisplayReferences]:
        """One answer per source: every historical body on a page asks with the same one."""
        return {}

    @cached_property
    def _name_index(
        self,
    ) -> tuple[int, dict[str, tuple[str, ...]], dict[str, tuple[str, ...]], re.Pattern[str]]:
        """3-char prefix buckets (plus 1-char buckets for <3-char names), longest first,
        and a start matcher restricted to declared initials."""
        names = tuple(name for name in self.targets if name and not name[0].isspace())
        if not names:
            return 1, {}, {}, re.compile(r"(?!)")
        min_len = min(len(name) for name in names)
        long_buckets: dict[str, list[str]] = {}
        short_buckets: dict[str, list[str]] = {}
        initials: set[str] = set()
        for name in names:
            if len(name) >= 3:
                long_buckets.setdefault(name[:3], []).append(name)
            else:
                short_buckets.setdefault(name[0], []).append(name)
            initials.add(name[0])
        ordered_long = {
            prefix: tuple(sorted(group, key=len, reverse=True))
            for prefix, group in long_buckets.items()
        }
        ordered_short = {
            prefix: tuple(sorted(group, key=len, reverse=True))
            for prefix, group in short_buckets.items()
        }
        escaped = "".join(re.escape(ch) for ch in sorted(initials))
        start_pattern = re.compile(rf"(?<![\w@/\\.#:-])@?(?=[{escaped}])")
        return min_len, ordered_long, ordered_short, start_pattern

    @staticmethod
    def _match_in_buckets(
        text: str,
        start: int,
        long_buckets: dict[str, tuple[str, ...]],
        short_buckets: dict[str, tuple[str, ...]],
    ) -> int:
        candidates = long_buckets.get(text[start:start + 3])
        if candidates is not None:
            for name in candidates:
                if text.startswith(name, start):
                    end = start + len(name)
                    if not _NAME_END.match(text, end):
                        return end
        if short_buckets:
            candidates = short_buckets.get(text[start:start + 1])
            if candidates is not None:
                for name in candidates:
                    if text.startswith(name, start):
                        end = start + len(name)
                        if not _NAME_END.match(text, end):
                            return end
        return start

    def name_end(self, text: str, start: int) -> int:
        """Where the longest declared name beginning at start ends; start itself when none does."""
        _min_len, long_buckets, short_buckets, _ = self._name_index
        return self._match_in_buckets(text, start, long_buckets, short_buckets)

    def match_whole(self, text: str) -> DisplayReference | None:
        """Exact whole-string reference lookup (with optional leading `@`), O(1) without regex."""
        if not text or not self.targets:
            return None
        if text[0] == "@":
            candidate = text[1:]
            if candidate and not candidate[0].isspace():
                found = self.targets.get(candidate)
                if found is not None:
                    return found
        if not text[0].isspace():
            return self.targets.get(text)
        return None

    def find(self, text: str) -> tuple[DisplayReferenceMatch, ...]:
        """Names are looked up where a declared initial can start: thousands of threads never become a regex."""
        if not self.targets:
            return ()
        min_len, long_buckets, short_buckets, start_pattern = self._name_index
        if len(text) < min_len:
            return ()
        found: list[DisplayReferenceMatch] = []
        position = 0
        search = start_pattern.search
        match_buckets = self._match_in_buckets
        targets = self.targets
        while candidate := search(text, position):
            start = candidate.end()
            end = match_buckets(text, start, long_buckets, short_buckets)
            if end == start:
                position = candidate.start() + 1
            else:
                found.append(DisplayReferenceMatch(targets[text[start:end]], candidate.start(), end))
                position = end
        return tuple(found)

    def accepts_history(self, root):
        return self.root == root

    def contains(self, reference: DisplayReference) -> bool:
        return self.targets.get(reference.name) == reference


class ThreadNames(ABC):
    """What resolves a thread's exact birth or a listed channel name against one cut."""

    @abstractmethod
    def thread(self, incarnation: ThreadIncarnation) -> ThreadReference:
        """The incarnation as this source resolves it, or this source's refusal to say."""

    def known_thread_name(self, incarnation: ThreadIncarnation) -> str:
        """This incarnation's resolved name when observed, or its recorded birth name before observation."""
        return self.thread(incarnation).name

    @abstractmethod
    def channel(self, name: str) -> ChannelReference:
        """The listed channel as this source resolves it, or this source's refusal to say."""


@dataclass(frozen=True, eq=False)
class CurrentTargets(Mapping[str, DisplayReference]):
    """Each target is built when its name is asked for; a channel wins a name it shares with a member.

    Separate from `CurrentDisplayReferences` so `FieldCodec` encodes/decodes
    `CurrentDisplayReferences` as its dataclass fields rather than a wire `Mapping`.
    """

    root: str
    members: Mapping[str, ThreadIncarnation] = field(repr=False)
    channel_names: frozenset[str]

    def __getitem__(self, name: str) -> DisplayReference:
        if name in self.channel_names:
            return ChannelDisplayReference(self.root, name)
        return ThreadDisplayReference(self.root, self.members[name])

    def __contains__(self, name: object) -> bool:
        return name in self.members or name in self.channel_names

    def __iter__(self) -> Iterator[str]:
        return iter(dict.fromkeys((*self.members, *self.channel_names)))

    @overload
    def get(self, key: str, /) -> DisplayReference | None: ...

    @overload
    def get[Default](self, key: str, default: Default, /) -> DisplayReference | Default: ...

    def get(self, key: str, default: object = None, /) -> object:
        if key in self.channel_names:
            return ChannelDisplayReference(self.root, key)
        incarnation = self.members.get(key)
        if incarnation is not None:
            return ThreadDisplayReference(self.root, incarnation)
        return default

    def __bool__(self) -> bool:
        return bool(self.members or self.channel_names)

    @cached_property
    def _length(self) -> int:
        return len(self.members) + len(self.channel_names - self.members.keys())

    def __len__(self) -> int:
        return self._length


@dataclass(frozen=True)
class CurrentDisplayReferences(SnapshotRestored, DisplayReferences, ThreadNames):
    """Current targets keep each member's current incarnation by name, read once from the
    registry cut, never the cut itself: every rendered line, link and draft holds its
    reference set, and a held cut pins every thread's whole registry record.

    Recorded catalogs share name recognition but cannot resolve a live target.
    """

    targets: Mapping[str, DisplayReference] = field(init=False, compare=False)
    members: Annotated[Mapping[str, ThreadIncarnation], SlicePolicy(MappingRowsSlice)] = field(
        default_factory=dict, repr=False)
    channels: Annotated[tuple[str, ...], SlicePolicy(WholeDocumentValue)] = ()

    @classmethod
    def from_registry(cls, root: str, registry: RegistryNames[ThreadIdentitySource], channels: tuple[str, ...] = ()) -> CurrentDisplayReferences:
        return ReferenceNames.of(registry, channels).references(root)

    def __post_init__(self) -> None:
        """Restoring a packet copies the member map; lookups derive from it when asked."""
        object.__setattr__(self, "members", MappingRowsSlice.freeze(self.members))
        object.__setattr__(self, "targets", CurrentTargets(self.root, self.members, self.channel_names))

    @cached_property
    def current(self) -> Mapping[float, ThreadIncarnation]:
        """Each member's incarnation by its recorded birth."""
        return MappingProxyType({
            incarnation.require_recorded().wire_birth: incarnation for incarnation in self.members.values()})

    @cached_property
    def channel_names(self) -> frozenset[str]:
        """Each listed channel declared in this cut."""
        return frozenset(self.channels)

    def thread(self, incarnation: ThreadIncarnation) -> ThreadReference:
        """Resolve an exact birth to its current name; a birth this cut no longer holds is retired."""
        birth = incarnation.require_recorded().wire_birth
        if birth in self.current:
            return ThreadDisplayReference(self.root, self.current[birth])
        return RetiredThreadReference(self.root, incarnation)

    def channel(self, name: str) -> ChannelReference:
        """Resolve a listed channel name; one this cut no longer holds is retired."""
        if name in self.channel_names:
            return ChannelDisplayReference(self.root, name)
        return RetiredChannelReference(self.root, name)


@dataclass(frozen=True)
class ReferenceNames(ToolResult):
    """The names a UI links through: each registry name's incarnation and every declared channel.

    A remote UI reads this instead of the whole registry (megabytes of thread
    records over a tunnel) when all it needs is which names are linkable.
    """

    members: Mapping[str, ThreadIncarnation]
    channels: tuple[str, ...]

    @classmethod
    def of(cls, registry: RegistryNames[ThreadIdentitySource], channels: tuple[str, ...] = ()) -> ReferenceNames:
        """The one construction of the linkable names; the registry decodes no row for it."""
        return cls(dict(registry.named_incarnations()), channels)

    def references(self, root: str) -> CurrentDisplayReferences:
        return CurrentDisplayReferences(root, self.members, self.channels)
