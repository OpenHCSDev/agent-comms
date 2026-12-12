"""Client-safe wire records and scope identity for scoped agent settings.

Kept free of ``objectstate`` and ``rule_deal`` so client/Android and CLI import paths
stay light while sharing the exact ``ScopeKey`` hierarchy and wire payload with Core.
"""

from __future__ import annotations

from abc import abstractmethod
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import ClassVar, Self

from pydantic import JsonValue

from agent_comms.nominal.declared_family import DeclaredFamily
from agent_comms.nominal.field_codec import FieldCodec, WireValue, boundary_decoder
from agent_comms.transport.tool_result import ToolResult
from agent_comms.team.prompt_reads import DealtSource

SCOPE_SEPARATOR = "::"


def _require_segment(name: str, value: str) -> str:
    stripped = value.strip()
    if not stripped or SCOPE_SEPARATOR in stripped:
        raise ValueError(f"Invalid agent settings scope {name}: {value!r}")
    return stripped


class AgentSettingsScope(WireValue):
    """One scope in the settings lattice:

    - Workspace/execution tree: ``Global -> Project -> Thread`` (or ``Global -> Agent``)
    - Conversation/tag axis (orthogonal to Project):
      * ``Global -> Channel`` (a ``TagChannel``, 1-to-1 with a single exact tag)
      * ``Global -> View`` (a ``SavedViewChannel``, read-only predicate over a tag combination)

    ``scope_id`` uses ``objectstate.ScopeKey``'s ``"::"`` segment convention directly so
    both Core and Toad share ``parent`` / ``ancestors()`` with zero translation glue.
    """

    __slots__ = ()
    separator: ClassVar[str] = SCOPE_SEPARATOR

    def to_wire(self) -> str:
        return self.scope_id

    @classmethod
    def from_wire(cls, data: JsonValue) -> Self:
        value = cls.parse(FieldCodec.decode(str, data))
        if not isinstance(value, cls):
            raise ValueError(f"Expected {cls.__name__}, got {type(value).__name__}")
        return value

    @property
    @abstractmethod
    def scope_id(self) -> str: ...

    @property
    @abstractmethod
    def label(self) -> str:
        """Plain-English display label for this scope."""
        ...

    @property
    def authored_source_text(self) -> str:
        """Where this scope's explicit value is stored, in the settings form's words."""
        return f"Override for {self.label}"

    def ancestry(self, *, channel: str = "") -> tuple[AgentSettingsScope, ...]:
        """Ordered scopes from global root down to this scope (inclusive)."""
        del channel
        return (GlobalSettingsScope(), self)

    @property
    def context_channel(self) -> str:
        """The channel selector this scope supplies to Core's settings boundary."""
        return ""

    def parent_scopes(self, context: SettingsScopeContext) -> tuple[AgentSettingsScope, ...]:
        """Direct parents, most specific first; native ObjectState C3 orders ancestors."""
        return (GlobalSettingsScope(),)

    def with_fallback(self, fallback: AgentSettingsScope) -> tuple[AgentSettingsScope, ...]:
        return (self, fallback)

    def owned_by_any(self, thread_names: Collection[str]) -> bool:
        return False

    def renamed_thread(self, old_name: str, new_name: str) -> AgentSettingsScope:
        return self

    def matches_thread(self, project: str, thread: str) -> bool:
        """Whether this scope sits in the ancestry of ``(project, thread)``."""
        del project, thread
        return False

    @classmethod
    @boundary_decoder
    def parse(cls, scope_id: str) -> AgentSettingsScope:
        """Decode a ``ScopeKey`` string into its nominal scope member."""
        if scope_id == "":
            return GlobalSettingsScope()
        parts = tuple(scope_id.split(cls.separator))
        if any(not part for part in parts):
            raise ValueError(f"Malformed agent settings scope: {scope_id!r}")
        match parts:
            case ("project", project):
                return ProjectSettingsScope(project)
            case ("channel", channel):
                return ChannelSettingsScope(channel)
            case ("project", _project, "channel", channel):
                # Legacy project-nested channel scope IDs upgrade cleanly to orthogonal channels.
                return ChannelSettingsScope(channel)
            case ("view", view):
                return SavedViewSettingsScope(view)
            case ("project", project, "thread", thread):
                return ThreadSettingsScope(project, thread)
            case ("agent", thread):
                return AgentOnlySettingsScope(thread)
        raise ValueError(f"Unknown agent settings scope shape: {scope_id!r}")


@dataclass(frozen=True, slots=True)
class GlobalSettingsScope(AgentSettingsScope):
    """Process-wide global defaults (``ScopeKey("")``)."""

    @property
    def scope_id(self) -> str:
        return ""

    @property
    def label(self) -> str:
        return "Global"

    @property
    def authored_source_text(self) -> str:
        return "Global setting"

    def ancestry(self, *, channel: str = "") -> tuple[AgentSettingsScope, ...]:
        del channel
        return (self,)

    def parent_scopes(self, context: SettingsScopeContext) -> tuple[AgentSettingsScope, ...]:
        return ()

    def with_fallback(self, fallback: AgentSettingsScope) -> tuple[AgentSettingsScope, ...]:
        return (fallback,)

    def matches_thread(self, project: str, thread: str) -> bool:
        del project, thread
        return True


@dataclass(frozen=True, slots=True)
class ProjectSettingsScope(AgentSettingsScope):
    """Overrides shared by every channel and thread in one project."""

    project: str

    def __post_init__(self) -> None:
        _require_segment("project", self.project)

    @property
    def scope_id(self) -> str:
        return self.separator.join(("project", self.project))

    @property
    def label(self) -> str:
        return f"Project {self.project}"

    def matches_thread(self, project: str, thread: str) -> bool:
        del thread
        return project == self.project


class ChannelViewSettingsScope(AgentSettingsScope):
    """A channel view, selected by one tag or an ordered saved predicate."""

    __slots__ = ()


@dataclass(frozen=True, slots=True)
class ChannelSettingsScope(ChannelViewSettingsScope):
    """Overrides for one exact-tag channel (``#tag``), orthogonal to projects.

    A tag channel spans threads across any number of repositories, so its parent is
    ``Global``, never a project.
    """

    channel: str

    def __post_init__(self) -> None:
        _require_segment("channel", self.channel)

    @property
    def scope_id(self) -> str:
        return self.separator.join(("channel", self.channel))

    @property
    def label(self) -> str:
        return f"Channel {self.channel}"

    @property
    def context_channel(self) -> str:
        return self.channel


@dataclass(frozen=True, slots=True)
class SavedViewSettingsScope(ChannelViewSettingsScope):
    """Overrides for one saved tag-predicate view (combination of tags), orthogonal to projects."""

    view: str

    def __post_init__(self) -> None:
        _require_segment("view", self.view)

    @property
    def scope_id(self) -> str:
        return self.separator.join(("view", self.view))

    @property
    def label(self) -> str:
        return f"View {self.view}"

    @property
    def context_channel(self) -> str:
        return self.view

    def parent_scopes(self, context: SettingsScopeContext) -> tuple[AgentSettingsScope, ...]:
        return context.views[self.view]


class ThreadOwnedScope(AgentSettingsScope):
    """A scope owned by one thread declaration; deleted or renamed with that thread."""

    __slots__ = ()
    thread: str

    def parent_scopes(self, context: SettingsScopeContext) -> tuple[AgentSettingsScope, ...]:
        return (context.selected,)

    def owned_by_any(self, thread_names: Collection[str]) -> bool:
        return self.thread in thread_names


@dataclass(frozen=True, slots=True)
class ThreadSettingsScope(ThreadOwnedScope):
    """Overrides for one thread within a project."""

    project: str
    thread: str

    def __post_init__(self) -> None:
        _require_segment("project", self.project)
        _require_segment("thread", self.thread)

    @property
    def scope_id(self) -> str:
        return self.separator.join(("project", self.project, "thread", self.thread))

    @property
    def label(self) -> str:
        return f"Thread {self.thread}"

    def ancestry(self, *, channel: str = "") -> tuple[AgentSettingsScope, ...]:
        # A thread belongs to one project and 0..N orthogonal tag channels; channels never sit
        # between Project and Thread in the workspace scope tree.
        del channel
        return (
            GlobalSettingsScope(),
            ProjectSettingsScope(self.project),
            self,
        )

    def parent_scopes(self, context: SettingsScopeContext) -> tuple[AgentSettingsScope, ...]:
        return context.selected.with_fallback(ProjectSettingsScope(self.project))

    def renamed_thread(self, old_name: str, new_name: str) -> AgentSettingsScope:
        return ThreadSettingsScope(self.project, new_name) if self.thread == old_name else self

    def matches_thread(self, project: str, thread: str) -> bool:
        return project == self.project and thread == self.thread


@dataclass(frozen=True, slots=True)
class AgentOnlySettingsScope(ThreadOwnedScope):
    """Overrides for a global-only thread without a project scope."""

    thread: str

    def __post_init__(self) -> None:
        _require_segment("thread", self.thread)

    @property
    def scope_id(self) -> str:
        return self.separator.join(("agent", self.thread))

    @property
    def label(self) -> str:
        return f"Agent {self.thread}"

    def renamed_thread(self, old_name: str, new_name: str) -> AgentSettingsScope:
        return AgentOnlySettingsScope(new_name) if self.thread == old_name else self


@dataclass(frozen=True)
class SettingsScopeContext:
    """The selected channel and the catalog's ordered view-parent declarations."""

    selected: AgentSettingsScope
    views: Mapping[str, tuple[AgentSettingsScope, ...]]
    channel_scopes: Mapping[str, AgentSettingsScope]

    @classmethod
    def global_only(cls) -> SettingsScopeContext:
        """A non-Core view has only the global root, with no declared channel parents."""
        scope = GlobalSettingsScope()
        return cls(scope, {}, {scope.scope_id: scope})

    def for_channel(self, channel: str) -> SettingsScopeContext:
        """Select a declared address without the client recovering its scope kind."""
        return replace(self, selected=self.channel_scopes[channel])


@dataclass(frozen=True)
class ResolvedSetting:
    """One resolved agent setting with its ``objectstate`` provenance."""

    value: JsonValue
    source_scope: str
    source_type: str
    authored: bool


@dataclass(frozen=True)
class ScopedSettingsProjection(ToolResult):
    """Typed wire projection of one scope's authored ancestor layers and resolved fields.

    ``parents`` carries each scope's ordered direct parents. ``layers`` carries authored
    ``GlobalAgentSettings`` overrides (absent/``None`` means inherit), so Toad hydrates the
    same native ObjectState graph. ``resolved`` carries Core's effective values and origins.
    ``rule_sources`` names configured files for the next refresh, not past session delivery.
    """

    scope: str
    ancestry: tuple[str, ...]
    parents: dict[str, tuple[str, ...]]
    layers: dict[str, dict[str, JsonValue]]
    resolved: dict[str, ResolvedSetting]
    rule_sources: tuple[DealtSource, ...]


@dataclass(frozen=True)
class AgentSettingsDocument:
    """Persisted authored-only overrides keyed by ``ScopeKey`` string."""

    scopes: dict[str, dict[str, JsonValue]] = field(default_factory=dict)

    def overrides_at(self, scope_id: str) -> dict[str, JsonValue]:
        return dict(self.scopes.get(scope_id, {}))

    def with_scope_overrides(
        self, scope_id: str, values: dict[str, JsonValue]
    ) -> AgentSettingsDocument:
        updated = dict(self.scopes)
        if values:
            updated[scope_id] = dict(values)
        else:
            updated.pop(scope_id, None)
        return AgentSettingsDocument(updated)

    def without_threads(self, names: Collection[str]) -> AgentSettingsDocument:
        if not names:
            return self
        kept: dict[str, dict[str, JsonValue]] = {}
        for scope_id, values in self.scopes.items():
            parsed = AgentSettingsScope.parse(scope_id)
            if not parsed.owned_by_any(names):
                kept[scope_id] = values
        return AgentSettingsDocument(kept)

    def renamed_thread(self, old_name: str, new_name: str) -> tuple[AgentSettingsDocument, int]:
        if old_name == new_name:
            return (self, 0)
        renamed: dict[str, dict[str, JsonValue]] = {}
        changed = 0
        for scope_id, values in self.scopes.items():
            parsed = AgentSettingsScope.parse(scope_id)
            target = parsed.renamed_thread(old_name, new_name)
            if target.scope_id != scope_id:
                changed += 1
            renamed[target.scope_id] = values
        return (AgentSettingsDocument(renamed), changed)


class AgentSettingsAccess(
    DeclaredFamily,
    affix="AgentSettingsAccess",
    discovery_package="agent_comms.registry.agent_settings",
):
    """Server-side settings store discovery, keeping ``objectstate`` and ``rule_deal``
    off client startup paths."""

    @classmethod
    @abstractmethod
    def at(cls, root: Path): ...

    @classmethod
    def active(cls) -> type[AgentSettingsAccess]:
        return next(iter(cls.members_with(cls)))
