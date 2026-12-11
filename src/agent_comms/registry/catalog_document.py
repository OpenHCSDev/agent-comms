"""Catalog declarations and presentation preferences share one durable document."""

from __future__ import annotations

import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field, replace

from agent_comms.errors import RelationViolationError, UnknownChannelError
from agent_comms.messaging.activity_clocks import ActivityClocks
from agent_comms.messaging.channel_targets import ChannelTarget, DeclaredTag, PersonalChannelTarget, Tag
from agent_comms.messaging.channels import (
    BuiltinChannelView,
    Channel,
    Channels,
    PersonalChannel,
    RetiredTagChannel,
    SavedView,
    SavedViewChannel,
    TagChannel,
)
from agent_comms.messaging.display_order import (
    ChannelSort,
    CreatedThreadSort,
    NameChannelSort,
    ThreadSort,
)
from agent_comms.nominal.field_codec import boundary_decoder
from agent_comms.registry.agent_settings_wire import AgentSettingsScope, GlobalSettingsScope, SettingsScopeContext


@dataclass(frozen=True, slots=True)
class ChannelPreferences:
    order: type[ThreadSort] = CreatedThreadSort
    created_at: float = 0.0
    pinned: bool = False
    parent: str | None = None
    archived: bool = False
    any_mode: bool = False
    pinned_threads: frozenset[str] = frozenset()

    def channel[C: Channel](self, declaration: type[C], name: str, tags: frozenset[str], **identity) -> C:
        return declaration(
            name,
            tags,
            self.order,
            self.created_at,
            self.pinned,
            self.parent,
            self.archived,
            self.any_mode,
            **identity,
        )


class CatalogAccess(ABC):
    """Queries available to a command's acquired catalog context."""

    __slots__ = ()

    @abstractmethod
    def require_channel(self, target: str, activity: ActivityClocks) -> Channel: ...

    @abstractmethod
    def pinned_threads(self, channel: str) -> frozenset[str]: ...


class NoCatalog(CatalogAccess):
    """This target selection did not acquire a channel catalog."""

    __slots__ = ()

    def require_channel(self, target: str, activity: ActivityClocks) -> Channel:
        raise ValueError("Channel lookup requires an acquired catalog")

    def pinned_threads(self, channel: str) -> frozenset[str]:
        raise ValueError("Thread pin lookup requires an acquired catalog")


@dataclass(slots=True)
class CatalogPreferences(CatalogAccess):
    """The channel preference map owns ordering, pin edits and cleanup."""

    preferences: dict[str, ChannelPreferences] = field(default_factory=dict)
    list_order: type[ChannelSort] = NameChannelSort

    def pinned_threads(self, channel: str) -> frozenset[str]:
        return self.preferences.get(channel, ChannelPreferences()).pinned_threads


    def pinned_members(self) -> dict[str, frozenset[str]]:
        return {
            name: value.pinned_threads
            for name, value in self.preferences.items()
            if value.pinned_threads
        }


    def set_preferences(self, name: str, activity: ActivityClocks, **changes) -> Channel:
        channel = self.require_channel(name, activity)
        preference = self.preferences.get(channel.name, ChannelPreferences(created_at=channel.created_at))
        self.preferences[channel.name] = replace(preference, **changes)
        return self.require_channel(channel.name, activity)


    def set_list_order(self, order: type[ChannelSort]) -> type[ChannelSort]:
        self.list_order = order
        return order


    def set_any_mode(self, name: str, enabled: bool, activity: ActivityClocks) -> Channel:
        if type(enabled) is not bool:
            raise ValueError("Channel any_mode must be boolean.")
        unsupported = ValueError("Only existing exact tag channels support any_mode.")
        try:
            channel = self.require_channel(name, activity)
        except UnknownChannelError as error:
            raise unsupported from error
        channel.require_exact(unsupported)
        return self.set_preferences(name, activity, any_mode=enabled)


    def set_thread_pinned(self, channel: str, thread: str, pinned: bool) -> None:
        preference = self.preferences.get(channel, ChannelPreferences())
        selected = preference.pinned_threads
        selected = selected | {thread} if pinned else selected - {thread}
        self.preferences[channel] = replace(preference, pinned_threads=selected)


    def rename_thread(self, previous: str, current: str) -> None:
        """Everything kept under the thread's name follows it: its pin in every channel, and
        its own channel's sort, pin and place under a parent."""
        old, new = PersonalChannelTarget.address(previous), PersonalChannelTarget.address(current)
        self.preferences = {
            new if name == old else name: replace(
                preference,
                pinned_threads=(preference.pinned_threads - {previous}) | {current}
                if previous in preference.pinned_threads else preference.pinned_threads,
                parent=new if preference.parent == old else preference.parent,
            )
            for name, preference in self.preferences.items()
        }


    def remove_thread(self, thread: str) -> None:
        """Nothing the thread had stays behind: its pins, and its own channel's preferences."""
        self.remove_channel(PersonalChannelTarget.address(thread))
        for name in tuple(self.preferences):
            self.set_thread_pinned(name, thread, False)


    def remove_channel(self, name: str) -> None:
        self.preferences.pop(name, None)
        self.preferences = {
            child: replace(p, parent=None) if p.parent == name else p
            for child, p in self.preferences.items()
        }


@dataclass(slots=True)
class CatalogDocument(CatalogPreferences):
    tags: frozenset[str] = frozenset()
    saved_views: dict[str, SavedView] = field(default_factory=dict)
    def __post_init__(self) -> None:
        self.validate()

    def validate(self) -> None:
        for tag in self.tags:
            Tag.validate(tag)
            channel = ChannelTarget.normalize_name(tag)
            if channel not in self.preferences or self.preferences[channel].created_at <= 0:
                raise ValueError(
                    f"Channel {channel} has no recorded creation time; carry its catalog first.")
        if any(name != view.name for name, view in self.saved_views.items()):
            raise ValueError("Saved view key must match its declared name")
        self.validate_parents()

    def validate_parents(self) -> None:
        for name in self.preferences:
            visited = set()
            parent = name
            while parent is not None:
                if parent in visited:
                    raise ValueError("Channel parent relation cannot contain a cycle.")
                visited.add(parent)
                parent = self.preferences.get(parent, ChannelPreferences()).parent


    def set_metadata(self, name: str, activity: ActivityClocks, *, parent: str | None, archived: bool) -> Channel:
        current = self.require_channel(name, activity)
        current.require_metadata()
        if type(archived) is not bool:
            raise ValueError("Channel archived state must be boolean.")
        if parent is not None:
            parent = ChannelTarget.normalize_name(parent)
            try:
                parent_channel = self.require_channel(parent, activity)
            except UnknownChannelError as error:
                raise ValueError(f"Unknown parent channel: {parent!r}") from error
            parent_channel.require_parent()
        result = self.set_preferences(name, activity, parent=parent, archived=archived)
        self.validate_parents()
        return result


    def set_archived(self, name: str, archived: bool, activity: ActivityClocks) -> Channel:
        channel = self.require_channel(name, activity)
        return self.set_metadata(channel.name, activity, parent=channel.parent, archived=archived)


    @property
    def present_tags(self) -> frozenset[str]:
        """The tags this catalog created and every declared tag, which no bus lacks."""
        return self.tags | frozenset(DeclaredTag.names())

    def channel_names(self) -> tuple[str, ...]:
        """Every channel this catalog declares, in views() order: builtins, then sorted tags,
        then saved views; the roster's own order is list_order. Names never read activity:
        a reader that only needs to know which channels exist, such as a link context, asks
        here instead of building every channel."""
        return tuple(dict.fromkeys((
            *BuiltinChannelView.addresses(),
            *map(ChannelTarget.normalize_name, (*sorted(self.present_tags), *self.saved_views)),
        )))

    def views(self, activity: ActivityClocks) -> Channels:
        return Channels((name, self.require_channel(name, activity)) for name in self.channel_names())

    def require_channel(self, target: str, activity: ActivityClocks) -> Channel:
        target = ChannelTarget.normalize_name(target)
        tag = ChannelTarget.bare_name(target)
        if PersonalChannelTarget.names_channel(target):
            preference = self.preferences.get(target, ChannelPreferences())
            return preference.channel(PersonalChannel, target, frozenset({target}))
        if target in BuiltinChannelView.addresses():
            preference = self.preferences.get(target, ChannelPreferences())
            return preference.channel(BuiltinChannelView.addressed(target), target, frozenset())
        if (view := self.saved_views.get(tag)) is not None:
            preference = self.preferences.get(target, ChannelPreferences(created_at=view.created_at))
            return preference.channel(SavedViewChannel, target, view.predicate.tag_set, view=view)
        if tag in self.present_tags:
            preference = self.preferences.get(target, ChannelPreferences())
            return preference.channel(TagChannel, target, frozenset({tag}))
        if target in activity.channels:
            preference = self.preferences.get(target, ChannelPreferences())
            return preference.channel(RetiredTagChannel, target, frozenset({tag}))
        raise UnknownChannelError(f"Unknown channel: {target!r}")

    def targets_for(self, tags: frozenset[str]) -> frozenset[str]:
        return frozenset(
            kind.address() for kind in BuiltinChannelView.members_with(BuiltinChannelView)
            if kind.matches(tags)
        ) | frozenset(map(ChannelTarget.normalize_name, tags))

    def require_available_name(self, name: str) -> None:
        if (bare := ChannelTarget.bare_name(name)) in self.saved_views:
            raise RelationViolationError(f"Name {bare!r} is reserved by a saved view.")

    def require_available_tag_name(self, name: str) -> None:
        """A new tag's name: free of saved views and of every created tag."""
        self.require_available_name(name)
        if name in self.tags:
            raise RelationViolationError(
                f"Tag {name!r} already exists; tag rename does not merge identities."
            )

    def require_available_rename(self, previous: str, name: str) -> None:
        """A rename's new name: the tag itself, or a name no created or declared tag holds."""
        if name == previous:
            return
        self.require_available_tag_name(name)
        if name in DeclaredTag.names():
            raise RelationViolationError(
                f"Tag {name!r} is declared on every bus; tag rename does not merge identities.")

    def require_changeable_tag(self, tag: str) -> None:
        """A created tag may be renamed or deleted; a declared one is on every bus."""
        if tag in DeclaredTag.names():
            raise RelationViolationError(
                f"Tag {tag!r} is declared on every bus; it cannot be renamed or deleted.")
        if tag not in self.tags:
            raise UnknownChannelError(f"Unknown channel: {ChannelTarget.normalize_name(tag)}")

    def remember_tags(self, tags: frozenset[str]) -> None:
        created_at = time.time()
        for tag in tags - self.tags:
            Tag.validate(tag)
            self.preferences[ChannelTarget.normalize_name(tag)] = ChannelPreferences(
                created_at=created_at)
        self.tags |= tags

    def create_tag(self, tag: str) -> None:
        self.require_available_name(tag)
        self.remember_tags(frozenset({tag}))

    @boundary_decoder
    def settings_scope(self, channel: str) -> AgentSettingsScope:
        """Decode a settings address against this catalog's channel declarations."""
        return self.require_channel(channel, ActivityClocks()).settings_scope if channel else GlobalSettingsScope()

    def settings_context(self, channel: str) -> SettingsScopeContext:
        """The selected address and this catalog's complete ordered parent graph."""
        global_scope = GlobalSettingsScope()
        channel_scopes: dict[str, AgentSettingsScope] = {global_scope.scope_id: global_scope}
        channel_scopes.update(
            (declaration.name, declaration.settings_scope)
            for declaration in self.views(ActivityClocks()).listed().values()
        )
        return SettingsScopeContext(
            self.settings_scope(channel),
            {name: view.settings_parents for name, view in self.saved_views.items()},
            channel_scopes,
        )

    def set_view(self, view: SavedView, activity: ActivityClocks) -> SavedView:
        unknown = view.predicate.tag_set - self.present_tags
        if unknown:
            raise ValueError(f"Unknown view tags: {', '.join(sorted(unknown))}")
        if view.name in self.present_tags or (
            view.name not in self.saved_views
            and ChannelTarget.normalize_name(view.name) in activity.channels
        ):
            raise ValueError(
                f"View name conflicts with channel: {ChannelTarget.normalize_name(view.name)}")
        previous = self.saved_views.get(view.name)
        if previous is not None:
            view = replace(
                view, original_targets=previous.original_targets, created_at=previous.created_at
            )
        elif view.original_targets:
            raise ValueError(
                "Historical target provenance can only come from saved-data migration."
            )
        self.saved_views[view.name] = view
        return view

    def delete_view(self, name: str) -> None:
        name = ChannelTarget.bare_name(name)
        if name not in self.saved_views:
            raise ValueError(f"Unknown view: {name!r}")
        if self.saved_views[name].original_targets:
            raise ValueError(
                "Imported history views retain retired targets; archive the view instead."
            )
        del self.saved_views[name]
        self.remove_channel(ChannelTarget.normalize_name(name))

    def change_tag(self, previous: str, current: str | None) -> None:
        self.require_changeable_tag(previous)

        def changed(tags):
            return (tags - {previous}) | ({current} if previous in tags and current else set())

        old_target = ChannelTarget.normalize_name(previous)
        if current:
            new_target = ChannelTarget.normalize_name(current)
            preference = self.preferences.pop(old_target, None)
            if preference is not None:
                self.preferences[new_target] = preference
            self.preferences = {
                child: replace(p, parent=new_target) if p.parent == old_target else p
                for child, p in self.preferences.items()
            }
            self.saved_views = {
                name: replace(
                    view,
                    predicate=view.predicate.renamed(previous, current),
                )
                for name, view in self.saved_views.items()
            }
        else:
            self.remove_channel(old_target)
        self.tags = changed(self.tags)

    def restore_missing(self, source: CatalogDocument, activity: ActivityClocks, *, existing: bool) -> tuple[str, ...]:
        declarations = source.views(activity)
        missing = {
            name: channel
            for name, channel in declarations.items()
            if name not in self.preferences and channel.can_restore_preferences(existing)
        }
        for name, channel in missing.items():
            self.preferences[name] = source.preferences.get(
                name, ChannelPreferences(order=channel.order, created_at=channel.created_at)
            )
        self.tags |= source.tags
        self.saved_views = source.saved_views | {
            name: replace(
                view,
                original_targets=view.original_targets | source.saved_views[name].original_targets,
            )
            if name in source.saved_views
            else view
            for name, view in self.saved_views.items()
        }
        if not existing:
            self.list_order = source.list_order
        self.validate_parents()
        return tuple(missing)
