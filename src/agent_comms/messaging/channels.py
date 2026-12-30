"""Persistent tag vocabulary and named tag views, shared by every adapter."""

from __future__ import annotations

import time
from abc import abstractmethod
from collections import defaultdict
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from functools import cached_property
from typing import Annotated, ClassVar

from metaclass_registry.declared_family import DeclaredFamily

from agent_comms.cli_verbs.cli_result import ToolCliResult
from agent_comms.errors import RelationViolationError
from agent_comms.messaging.activity_clocks import ChannelActivity
from agent_comms.messaging.channel_sources import (
    ChannelHistorySource,
    ChannelMemberSource,
    ChannelScopeFactory,
)
from agent_comms.messaging.channel_targets import ChannelTarget, PersonalChannelTarget, Tag
from agent_comms.messaging.display_order import ChannelSort, CreatedThreadSort, ThreadSort
from agent_comms.messaging.display_sources import ChannelSortView, SortedChannel
from agent_comms.messaging.projection_source import AwaitingAnswerOutputs, ProjectionSource
from python_introspect.nominal.field_codec import NullMember
from agent_comms.nominal.field_codec import CatalogExclude
from agent_comms.registry.agent_settings_wire import (
    AgentSettingsScope,
    ChannelSettingsScope,
    GlobalSettingsScope,
    SavedViewSettingsScope,
)
from agent_comms.registry.presence_reads import TaggedThreadSource
from agent_comms.registry.registry_names import RegistryNames
from agent_comms.registry.roster_visibility import RosterVisibility
from agent_comms.transport.tool_result import ToolResult


class RoleActivitySource(ProjectionSource, AwaitingAnswerOutputs):
    """A message's role and membership determine its awaited answers."""

    __slots__ = ()


class MembershipTransition(DeclaredFamily, RoleActivitySource, affix="Membership"):
    @classmethod
    def conversation_role[Role](
        cls,
        membership_role: Callable[[type[MembershipTransition]], Role],
        ordinary_role: Callable[[], Role],
    ) -> Role:
        del ordinary_role
        return membership_role(cls)

    @classmethod
    def between(cls, previous: bool, current: bool) -> tuple[type[MembershipTransition], ...]:
        return tuple(member for member in cls.members_with(cls) if member.applies(previous, current))

    @staticmethod
    @abstractmethod
    def applies(previous: bool, current: bool) -> bool: ...


class JoinedMembership(MembershipTransition):
    @staticmethod
    def applies(previous: bool, current: bool) -> bool:
        return not previous and current


class LeftMembership(MembershipTransition):
    @staticmethod
    def applies(previous: bool, current: bool) -> bool:
        return previous and not current


@dataclass(frozen=True, slots=True)
class NoMembershipChange(NullMember, RoleActivitySource):
    def conversation_role[Role](
        self,
        membership_role: Callable[[type[MembershipTransition]], Role],
        ordinary_role: Callable[[], Role],
    ) -> Role:
        del membership_role
        return ordinary_role()


class ExplicitReplyChannel:
    def require_explicit_selected_reply(self) -> None:
        """A reply here must be an explicit send, not automatic completion."""


class ChannelMemberIndex[Member: ChannelMemberSource](dict[str, tuple[Member, ...]]):
    """Executable threads indexed once for one roster, including empty tags."""

    __slots__ = ("threads",)

    def __init__(self, threads: Iterable[Member]):
        by_tag: dict[str, list[Member]] = defaultdict(list)
        executable = []
        for executor in (member for thread in threads for member in thread.role.executor(thread)):
            executable.append(executor)
            for tag in executor.channel_tags():
                by_tag[tag].append(executor)
        self.threads = tuple(executable)
        super().__init__((tag, tuple(members)) for tag, members in by_tag.items())

    def __missing__(self, tag: str) -> tuple[Member, ...]:
        return ()


@dataclass(frozen=True, slots=True)
class Channel(
    DeclaredFamily,
    ToolCliResult,
    ProjectionSource,
    SortedChannel[ChannelSortView[type[ChannelSort]], type[ChannelSort]],
    affix='Channel',
):
    """A captured channel presentation with behavior supplied by its declaration."""

    def listed_entry[V](self, name: str, value: V) -> tuple[tuple[str, V], ...]:
        """Channel-list entry for this channel; personal channels omit themselves."""
        return ((name, value),)

    def require_exact(self, error: Exception) -> None:
        raise error

    def exact_bindings[T](self, command: T) -> tuple[T, ...]:
        return ()

    def tag_channels(self) -> tuple[str, ...]:
        """The tag channels behind this one that its own name does not already say, for its
        row's first line beside the name."""
        return tuple(channel for channel in (f"#{tag}" for tag in sorted(self.tags))
                     if channel != self.name)

    def drawn_members(self, members: Iterable[str], nested: Callable[[str], bool]) -> tuple[str, ...]:
        """The members its row draws: a thread working inside another's turns is drawn under
        that thread, not beside it."""
        return tuple(name for name in members if not nested(name))

    name: str
    tags: frozenset[str] = frozenset()
    order: type[ThreadSort] = CreatedThreadSort
    created_at: float = 0
    pinned: bool = False
    parent: str | None = None
    archived: bool = False
    any_mode: bool = False

    def history_page[Page, Messages](
        self,
        channel: Callable[[str, Messages, bool], Page],
        everything: Callable[[str, Messages, bool], Page],
        messages: Messages,
        has_older: bool,
    ) -> Page:
        del everything
        return channel(self.name, messages, has_older)

    @property
    def settings_scope(self) -> AgentSettingsScope:
        return GlobalSettingsScope()

    def __post_init__(self) -> None:
        name = ChannelTarget.normalize_name(self.name)
        object.__setattr__(self, "name", name)
        if self.parent is not None:
            object.__setattr__(self, "parent", ChannelTarget.normalize_name(self.parent))
        if not isinstance(self.order, type) or self.order not in ThreadSort.members_with(ThreadSort):
            raise ValueError("Channel ordering must be a declared ThreadSort.")
        if self.any_mode:
            self.require_exact(ValueError("Only exact tag channels can include member activity."))
        if self.parent is not None:
            ChannelTarget(self.parent).validate()
        if self.parent == name:
            raise RelationViolationError("A channel cannot be its own parent.")
        self.validate_declaration()

    @abstractmethod
    def validate_declaration(self) -> None: ...

    def matches(self, tags: frozenset[str]) -> bool:
        """Whether ``tags`` match this channel; channels without tag matching match none."""
        return False

    def admits(self, thread: TaggedThreadSource) -> bool:
        """Whether ``thread`` is a member: by its tags, unless the kind says otherwise."""
        return self.matches(thread.tags)

    @abstractmethod
    def members[Member: ChannelMemberSource](self, index: ChannelMemberIndex[Member]) -> tuple[Member, ...]: ...

    def exact_tags(self) -> tuple[str, ...]:
        """The tag a tag command (rename, delete) acts on through this channel: none, unless
        the channel is exactly one tag."""
        return ()

    @property
    @abstractmethod
    def read_only(self) -> bool: ...

    @abstractmethod
    def can_set_archived(self, archived: bool) -> bool: ...

    @classmethod
    def require_routable(cls) -> None:
        pass

    def require_explicit_selected_reply(self) -> None:
        raise RelationViolationError("This conversation requires its automatic selected reply.")

    @classmethod
    def exact_stored_target(cls) -> bool:
        return True

    @abstractmethod
    def history_scope[Scope](self, scopes: type[ChannelScopeFactory[Scope]]) -> Scope: ...

    def display_scope[Scope](
        self, snapshot: RegistryNames[TaggedThreadSource], scopes: type[ChannelScopeFactory[Scope]]
    ) -> Scope:
        return self.history_scope(scopes)

    @abstractmethod
    def target_values[V](self, values: Mapping[str, V]) -> Iterable[V]: ...

    @abstractmethod
    def require_metadata(self) -> None: ...

    @abstractmethod
    def require_parent(self) -> None: ...

    @abstractmethod
    def can_restore_preferences(self, existing: bool) -> bool: ...

    @abstractmethod
    def sort_key(self, ordering, view) -> tuple: ...

    def delete_view_bindings(self, command) -> tuple:
        return ()

    @abstractmethod
    def membership_changes(self, before: frozenset[str], after: frozenset[str]) -> tuple[type[MembershipTransition], ...]: ...

    def history_activity(self, by_target: Mapping[str, ChannelActivity]) -> ChannelActivity:
        return ChannelActivity.combine(self.target_values(by_target))

    def pending_count(self, counts: dict[str, int]) -> int:
        return sum(self.target_values(counts))


class Channels(dict[str, Channel]):
    """The captured declarations select the channels shown by a roster."""

    def history_activity(self, by_target: Mapping[str, ChannelActivity]) -> Mapping[str, ChannelActivity]:
        return {name: channel.history_activity(by_target) for name, channel in self.items()}

    def listed(self) -> Channels:
        """The channels a channel list shows at the top, each thread's own left out."""
        return Channels(
            entry for name, channel in self.items() for entry in channel.listed_entry(name, channel)
        )

    def visible(self, visibility: RosterVisibility) -> Iterator[Channel]:
        return (channel for channel in self.values() if visibility.archived or not channel.archived)


class PredicateChannel:
    """Builtins and saved predicates select from the index's executable set."""

    __slots__ = ()

    def members[Member: ChannelMemberSource](self, index: ChannelMemberIndex[Member]) -> tuple[Member, ...]:
        return tuple(thread for thread in index.threads if self.matches(thread.tags))


class GroupedChannel(ChannelHistorySource):
    """Tag and saved-view declarations share finite history and presentation metadata."""

    __slots__ = ()

    def history_scope[Scope](self, scopes: type[ChannelScopeFactory[Scope]]) -> Scope:
        return scopes.channel_scope(self.name, self.history_targets)

    def target_values[V](self, values: Mapping[str, V]) -> Iterable[V]:
        return (values[target] for target in self.history_targets if target in values)

    def can_set_archived(self, archived: bool) -> bool:
        return self.archived != archived

    def require_metadata(self) -> None:
        pass

    def require_parent(self) -> None:
        pass

    def can_restore_preferences(self, existing: bool) -> bool:
        return True

    def sort_key(self, ordering, view) -> tuple:
        return not self.pinned, len(BuiltinChannelView.addresses()), *ordering.sort_fields(view)


class MembershipChannel(Channel, declared_name=None):
    """Actual membership channels publish joins/leaves, never saved projections."""

    __slots__ = ()

    @property
    def read_only(self) -> bool:
        return False

    def membership_changes(self, before: frozenset[str], after: frozenset[str]) -> tuple[type[MembershipTransition], ...]:
        return MembershipTransition.between(self.matches(before), self.matches(after))


class BuiltinChannelView(PredicateChannel, MembershipChannel, declared_name=None):
    _addresses_cache: ClassVar[dict[type[BuiltinChannelView], tuple[str, ...]]] = {}

    def __init_subclass__(cls, **kwargs) -> None:
        super().__init_subclass__(**kwargs)
        BuiltinChannelView._addresses_cache.clear()

    @classmethod
    def address(cls) -> str:
        """The channel's address, derived from its declared name with the channel sigil."""
        return ChannelTarget.normalize_name(cls.declared_name)

    @classmethod
    def addresses(cls) -> tuple[str, ...]:
        if cls not in cls._addresses_cache:
            cls._addresses_cache[cls] = tuple(member.address() for member in cls.members_with(cls))
        return cls._addresses_cache[cls]

    @classmethod
    def addressed(cls, address: str) -> type[BuiltinChannelView]:
        return cls.member_named(ChannelTarget.bare_name(address))

    @classmethod
    def target(cls) -> ChannelTarget:
        return ChannelTarget(cls.address())

    def validate_declaration(self) -> None:
        if self.name != self.address():
            raise ValueError("Built-in channel must retain its declaration identity.")
        if self.tags:
            raise ValueError("Built-in channels cannot have tag filters.")
        if self.parent is not None or self.archived:
            raise ValueError("Built-in channels cannot be grouped or archived.")

    @classmethod
    def matches(cls, tags: frozenset[str]) -> bool:
        return True

    def can_set_archived(self, archived: bool) -> bool:
        return False

    @classmethod
    def history_scope[Scope](cls, scopes: type[ChannelScopeFactory[Scope]]) -> Scope:
        return scopes.channel_scope(cls.address(), frozenset((cls.address(),)))

    def target_values[V](self, values: Mapping[str, V]) -> Iterable[V]:
        address = self.address()
        return (values[address],) if address in values else ()

    def require_metadata(self) -> None:
        raise ValueError("Built-in channels cannot be grouped or archived.")

    def require_parent(self) -> None:
        raise ValueError("Built-in channels cannot be presentation parents.")

    def can_restore_preferences(self, existing: bool) -> bool:
        return not existing

    def sort_key(self, ordering, view) -> tuple:
        return not self.pinned, BuiltinChannelView.addresses().index(self.name), 0, 0, self.name


class NonRoutableChannel:
    """Views refuse sends and never identify an immutable addressed target."""

    @classmethod
    def require_routable(cls) -> None:
        raise RelationViolationError("The selected view is a projection, not a routable target.")

    @classmethod
    def exact_stored_target(cls) -> bool:
        return False


class AnyChannel(NonRoutableChannel, BuiltinChannelView):
    def history_page[Page, Messages](
        self,
        channel: Callable[[str, Messages, bool], Page],
        everything: Callable[[str, Messages, bool], Page],
        messages: Messages,
        has_older: bool,
    ) -> Page:
        del channel
        return everything(self.name, messages, has_older)

    @classmethod
    def history_scope[Scope](cls, scopes: type[ChannelScopeFactory[Scope]]) -> Scope:
        return scopes.all_channel_scope(cls.address())

    def target_values[V](self, values: Mapping[str, V]) -> Iterable[V]:
        return values.values()


class NoneChannel(BuiltinChannelView):
    @classmethod
    def matches(cls, tags: frozenset[str]) -> bool:
        return not tags


class AllChannel(ExplicitReplyChannel, BuiltinChannelView):
    pass


class ReadOnlyChannel(NonRoutableChannel, GroupedChannel):
    """History projections never acquire routing or membership authority."""

    @property
    def read_only(self) -> bool:
        return True

    def membership_changes(self, before: frozenset[str], after: frozenset[str]) -> tuple[type[MembershipTransition], ...]:
        return ()


@dataclass(frozen=True, slots=True, kw_only=True)
class SavedViewChannel(ReadOnlyChannel, PredicateChannel, Channel):
    view: SavedView

    @property
    def settings_scope(self) -> SavedViewSettingsScope:
        return SavedViewSettingsScope(self.view.name)

    def validate_declaration(self) -> None:
        if (self.name != ChannelTarget.normalize_name(self.view.name)
                or self.tags != self.view.predicate.tag_set):
            raise ValueError("Saved projection must retain its declaration identity.")

    def matches(self, tags: frozenset[str]) -> bool:
        return self.view.predicate.matches(tags)

    @property
    def history_targets(self) -> frozenset[str]:
        return self.view.history_targets

    def delete_view_bindings(self, command) -> tuple:
        return (command(name=self.view.name),)


@dataclass(frozen=True, slots=True)
class TagChannelIdentity(GroupedChannel, Channel):
    """A tag's original address remains its history identity after retirement."""

    def validate_declaration(self) -> None:
        Tag.validate(ChannelTarget.bare_name(self.name))
        if self.tags != frozenset({ChannelTarget.bare_name(self.name)}):
            raise ValueError("A routable channel must be its exact tag.")

    def require_exact(self, error: Exception) -> None:
        pass

    def exact_bindings[T](self, command: T) -> tuple[T, ...]:
        return (command,)

    @property
    def history_targets(self) -> frozenset[str]:
        return frozenset({self.name})

    def exact_tags(self) -> tuple[str, ...]:
        return (ChannelTarget.bare_name(self.name),)


@dataclass(frozen=True, slots=True)
class TagChannel(MembershipChannel, TagChannelIdentity):
    @property
    def settings_scope(self) -> ChannelSettingsScope:
        return ChannelSettingsScope(self.name)

    def display_scope[Scope](
        self, snapshot: RegistryNames[TaggedThreadSource], scopes: type[ChannelScopeFactory[Scope]]
    ) -> Scope:
        if self.any_mode:
            return scopes.member_activity_scope(self, snapshot)
        return self.history_scope(scopes)

    def members[Member: ChannelMemberSource](self, index: ChannelMemberIndex[Member]) -> tuple[Member, ...]:
        return index[ChannelTarget.bare_name(self.name)]

    def matches(self, tags: frozenset[str]) -> bool:
        return bool(self.tags & tags)


@dataclass(frozen=True, slots=True)
class PersonalChannel(MembershipChannel, TagChannelIdentity):
    """A thread's own channel, ``##owner``: the thread, the subagents working in its turns,
    and the person. Resolved from the owner, never stored, and gone with it; it is listed only
    in its owner's branch."""

    def listed_entry[V](self, name: str, value: V) -> tuple[tuple[str, V], ...]:
        return ()

    def tag_channels(self) -> tuple[str, ...]:
        """No tag is behind a thread's own channel; its address is how it holds its members."""
        return ()

    def drawn_members(self, members: Iterable[str], nested: Callable[[str], bool]) -> tuple[str, ...]:
        """Its subagents are what it lists, beside the owner."""
        return tuple(members)

    def validate_declaration(self) -> None:
        PersonalChannelTarget(self.name).validate()
        if self.tags != frozenset({self.name}):
            raise ValueError("A thread's own channel is its exact address.")

    def members[Member: ChannelMemberSource](self, index: ChannelMemberIndex[Member]) -> tuple[Member, ...]:
        return index[self.name]

    def admits(self, thread: TaggedThreadSource) -> bool:
        return self.name in thread.channel_tags()

    def exact_tags(self) -> tuple[str, ...]:
        """No tag is behind a thread's own channel."""
        return ()

    def display_scope[Scope](
        self, snapshot: RegistryNames[TaggedThreadSource], scopes: type[ChannelScopeFactory[Scope]]
    ) -> Scope:
        """Every post to the owner under any name it has had: a rename keeps the channel's
        history, which was posted to ##old, in the one channel."""
        return scopes.channel_scope(self.name, frozenset(map(
            PersonalChannelTarget.address,
            snapshot.names_for(PersonalChannelTarget.bare_name(self.name)))))


@dataclass(frozen=True, slots=True)
class RetiredTagChannel(ReadOnlyChannel, TagChannelIdentity):
    def validate_declaration(self) -> None:
        super(RetiredTagChannel, self).validate_declaration()
        if self.any_mode:
            raise ValueError("Retired channels cannot include member activity.")

    def members[Member: ChannelMemberSource](self, index: ChannelMemberIndex[Member]) -> tuple[Member, ...]:
        return ()


class ViewMatch(DeclaredFamily, affix="Match"):
    """A tag relation, selected once at the external boundary."""

    @staticmethod
    @abstractmethod
    def matches(required: frozenset[str], observed: frozenset[str]) -> bool:
        """Whether the observed tags satisfy this relation."""


class AnyOfMatch(ViewMatch):
    @staticmethod
    def matches(required: frozenset[str], observed: frozenset[str]) -> bool:
        return bool(required & observed)


class AllOfMatch(ViewMatch):
    @staticmethod
    def matches(required: frozenset[str], observed: frozenset[str]) -> bool:
        return required <= observed


@dataclass(frozen=True)
class ViewPredicate:
    """A typed tag predicate; expression syntax is deliberately unsupported."""

    match: type[ViewMatch]
    tags: tuple[str, ...]

    def __post_init__(self) -> None:
        if not self.tags:
            raise ValueError("A view predicate requires at least one tag.")
        if len(self.tags) != len(self.tag_set):
            raise ValueError("A view declares each parent tag once.")
        for tag in self.tags:
            Tag.validate(tag)

    @cached_property
    def tag_set(self) -> frozenset[str]:
        """Membership matching ignores the declared settings-parent order."""
        return frozenset(self.tags)

    def renamed(self, previous: str, current: str) -> ViewPredicate:
        """Rename a parent in place, retaining the first position when tags merge."""
        return type(self)(self.match, tuple(dict.fromkeys(
            current if tag == previous else tag for tag in self.tags
        )))

    def matches(self, tags: frozenset[str]) -> bool:
        return self.match.matches(self.tag_set, tags)


@dataclass(frozen=True, slots=True)
class SavedView(DeclaredFamily, ToolResult, affix="View"):
    """A named non-routable projection over authoritative channels or activity."""

    name: Annotated[str, CatalogExclude()]
    predicate: ViewPredicate
    created_at: float = field(default_factory=time.time)
    original_targets: frozenset[str] = frozenset()

    @property
    def history_targets(self) -> frozenset[str]:
        # Original addressed messages remain attached to their immutable target;
        # this is a read projection, never a rewritten message or delivery scope.
        return self.original_targets | frozenset(
            map(ChannelTarget.normalize_name, self.predicate.tags))

    @property
    def settings_parents(self) -> tuple[ChannelSettingsScope, ...]:
        return tuple(ChannelSettingsScope(ChannelTarget.normalize_name(tag)) for tag in self.predicate.tags)

    def __post_init__(self) -> None:
        Tag.validate(self.name)


class ParticipantsView(SavedView):
    """A saved participant projection over its declared tag predicate."""


class ActivityView(SavedView):
    """A saved activity projection over its declared tag predicate."""
