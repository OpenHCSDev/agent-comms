"""Hierarchical lazy agent settings built on ``objectstate`` and ``FieldCodec``.

``GlobalAgentSettings`` is the single declared root holding every agent configuration
dataclass group (``ThreadSettings``, ``RuleGateSettings``, and future groups) as
attributes, and one group per installed-CLI harness, named for it and holding its
``settings`` class (``CliModelSettings``): the harness family declares those groups. Each scope layer (Global -> Project -> [Channel] -> Thread) stores only
authored overrides keyed by exact dotted field paths; omitted fields stay ``None`` and
resolve through native ``ScopeState`` inheritance and ObjectState's snapshot resolver.
Each group's field declares the scopes Core reads it at (``ReadAt``): resolution, writes
and every reader take a group's overrides only from those scopes.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field, is_dataclass, make_dataclass, replace
from functools import cache
from pathlib import Path
from typing import cast, Annotated

from objectstate import (
    GlobalConfigBase,
    LazyDataclassFactory,
    ResolvedField,
    ScopeKey,
    get_base_config_type,
    mark_global_config_type,
    set_base_config_type,
)
from objectstate.lazy_factory import bind_lazy_resolution_to_class
from objectstate.scope_state import ScopeState
from pydantic import JsonValue
from python_introspect import FieldLabel
from python_introspect.validation import validate_annotated_dataclass

from agent_comms.installer.active_route import read_active_route
from agent_comms.installer.cli_model_settings import (
    CliModelSettings,
    ReasoningPreference,
    ServiceTierPreference,
)
from agent_comms.installer.harness_install import InstalledHarness
from agent_comms.nominal.field_codec import FieldCodec, FieldPlan, ValueDirective
from agent_comms.registry.agent_settings_store import AgentSettingsStore
from agent_comms.registry.agent_settings_wire import (
    SCOPE_SEPARATOR,
    AgentSettingsAccess,
    AgentSettingsDocument,
    AgentSettingsScope,
    GlobalSettingsScope,
    ProjectSettingsScope,
    ResolvedSetting,
    ScopedSettingsProjection,
    ThreadSettingsScope,
)
from agent_comms.registry.catalog_store import ChannelCatalog
from agent_comms.registry.native_settings import NativeThreadDefaults
from agent_comms.registry.thread_settings import CliInboxSettings, ThreadConfig, ThreadSettings
from agent_comms.registry.workspace_settings import (
    ExecutionSettings,
    TeamBoardSettings,
    WorkspaceSettings,
)
from agent_comms.storage.locked_store import DocumentChange
from agent_comms.team.dealt_sources import BundledDealtSources, DealtSourceSelection
from agent_comms.team.prompt_reads import DealtSource
from agent_comms.team.rule_deal import DealMode, RuleGateSettings

assert ScopeKey.SEPARATOR == SCOPE_SEPARATOR


def _lazy_config_class(config_type: type) -> type:
    bind_lazy_resolution_to_class(config_type)
    return LazyDataclassFactory.make_lazy_simple(config_type)


LazyCliModelSettings = _lazy_config_class(CliModelSettings)
LazyReasoningPreference = _lazy_config_class(ReasoningPreference)
LazyServiceTierPreference = _lazy_config_class(ServiceTierPreference)
LazyThreadConfig = _lazy_config_class(ThreadConfig)
LazyThreadSettings = _lazy_config_class(ThreadSettings)
LazyCliInboxSettings = _lazy_config_class(CliInboxSettings)
LazyDealtSourceSelection = _lazy_config_class(DealtSourceSelection)
LazyRuleGateSettings = _lazy_config_class(RuleGateSettings)
LazyWorkspaceSettings = _lazy_config_class(WorkspaceSettings)
LazyExecutionSettings = _lazy_config_class(ExecutionSettings)
LazyTeamBoardSettings = _lazy_config_class(TeamBoardSettings)
# Each harness's settings class and every configuration class it inherits.
for _settings in dict.fromkeys(
    base for harness in InstalledHarness.members_with(InstalledHarness)
    for base in harness.settings.__mro__ if is_dataclass(base)
):
    _lazy_config_class(_settings)


def _default_thread_settings() -> ThreadSettings:
    """Thread defaults with lattice-inherited ``service_tier`` left ``None`` so
    ``ServiceTierPreference`` cascades through MRO (OpenHCS ``inherit_as_none=True``)."""
    return LazyThreadSettings(
        model=NativeThreadDefaults.model,
        thinking_level=NativeThreadDefaults.thinking_level,
        context_edit_policy=ThreadSettings.context_edit_policy,
    )


def _lazy_harness_default(settings_type: type):
    """Derived harness settings leave fields inherited from ``CliModelSettings``,
    ``ReasoningPreference``, and ``ServiceTierPreference`` as ``None`` so MRO walks up."""
    return LazyDataclassFactory.make_lazy_simple(settings_type)


class ReadAt(ValueDirective[tuple[type[AgentSettingsScope], ...]]):
    """The scopes whose overrides Core reads for one ``GlobalAgentSettings`` group, as classes
    of the scope family. A value stored at any other scope is never read: Core leaves it out of
    resolution and asks a writer for a scope that reads it."""

    def reads(self, scope: AgentSettingsScope) -> bool:
        return isinstance(scope, self.value)

    def scope_names(self) -> str:
        """The declared scopes, worded for a writer: ``Global, Project, Thread``."""
        names = (kind.__name__.removesuffix("SettingsScope") for kind in self.value)
        return ", ".join(names) or "none"


@dataclass(frozen=True)
class DeclaredAgentSettings(GlobalConfigBase):
    """The groups declared here; ``GlobalAgentSettings`` adds one per installed-CLI harness.

    Base lattice nodes (``cli_models``, ``reasoning``, ``service_tier``) hold shared defaults
    that derived groups (``thread``, per-harness ``*ModelSettings``) inherit via pure Python
    MRO through ``objectstate`` dual-axis resolution — matching OpenHCS's configuration lattice.
    """

    cli_models: Annotated[
        CliModelSettings, FieldLabel("CLI model defaults"),
        ReadAt((GlobalSettingsScope, ProjectSettingsScope, ThreadSettingsScope)),
    ] = field(default_factory=CliModelSettings)
    """Shared CLI preferred-model defaults inherited by every installed harness via MRO."""
    reasoning: Annotated[
        ReasoningPreference, FieldLabel("Reasoning defaults"),
        ReadAt((GlobalSettingsScope, ProjectSettingsScope, ThreadSettingsScope)),
    ] = field(default_factory=ReasoningPreference)
    """Shared reasoning-level default inherited by every reasoning-capable harness via MRO."""
    service_tier: Annotated[
        ServiceTierPreference, FieldLabel("Service tier defaults"),
        ReadAt((GlobalSettingsScope, ProjectSettingsScope, ThreadSettingsScope)),
    ] = field(default_factory=ServiceTierPreference)
    """Shared service-tier default inherited by native threads and tier-capable harnesses via MRO."""
    thread: Annotated[
        ThreadSettings, FieldLabel("Native thread settings"),
        ReadAt((GlobalSettingsScope, ProjectSettingsScope)),
    ] = field(default_factory=_default_thread_settings)
    """The defaults for a new thread in a project (``AgentSettings.thread_defaults_for``)."""
    cli_inbox: Annotated[
        CliInboxSettings, FieldLabel("CLI inbox settings"), ReadAt(()),
    ] = field(default_factory=CliInboxSettings)
    """Read nowhere yet; stored files may hold values, which still load."""
    rule_gate: Annotated[
        RuleGateSettings, FieldLabel("Rules and required reads"),
        ReadAt((GlobalSettingsScope, ProjectSettingsScope, ThreadSettingsScope)),
    ] = field(default_factory=RuleGateSettings)
    """Rules, documents, required reads and refresh settings for this scope.
    Threads inherit project and global settings."""
    workspace: Annotated[
        WorkspaceSettings, FieldLabel("Workspace settings"),
        ReadAt((GlobalSettingsScope, ProjectSettingsScope)),
    ] = field(default_factory=WorkspaceSettings)
    """Owner display name and managed worktree/scratch roots for this workspace."""
    execution: Annotated[
        ExecutionSettings, FieldLabel("Execution & timeout settings"),
        ReadAt((GlobalSettingsScope, ProjectSettingsScope, ThreadSettingsScope)),
    ] = field(default_factory=ExecutionSettings)
    """Turn watchdog, background-run, and harness RPC timeout settings."""
    team_board: Annotated[
        TeamBoardSettings, FieldLabel("Team board settings"),
        ReadAt((GlobalSettingsScope, ProjectSettingsScope)),
    ] = field(default_factory=TeamBoardSettings)
    """Anti-sandbagging and enforcement policy for the comms team board."""


# One group per installed-CLI harness, read where the model catalogue reads it: the thread a
# picker opens on, its project, and global. A thread sits in several channels, so no channel's
# value is its own.
GlobalAgentSettings = make_dataclass(
    "GlobalAgentSettings",
    [
        (harness.declared_name,
         Annotated[harness.settings, FieldLabel(f"{harness.title} models"),
                   ReadAt((GlobalSettingsScope, ProjectSettingsScope, ThreadSettingsScope))],
         field(default_factory=_lazy_harness_default(harness.settings)))
        for harness in InstalledHarness.members_with(InstalledHarness)
    ],
    bases=(DeclaredAgentSettings,),
    frozen=True,
    module=__name__,
)
GlobalAgentSettings.__doc__ = (
    "Single declared root for all agent settings groups and their global defaults.")
mark_global_config_type(GlobalAgentSettings)

AgentSettingsConfig = LazyDataclassFactory.make_lazy_simple(
    GlobalAgentSettings,
    lazy_class_name="AgentSettingsConfig",
)


@dataclass(frozen=True, slots=True)
class SettingGroupSchema:
    """Introspected schema for one settings group attribute on ``GlobalAgentSettings``."""

    name: str
    concrete_type: type
    lazy_type: type
    plans: dict[str, FieldPlan]
    read_at: ReadAt


@cache
def setting_groups() -> tuple[SettingGroupSchema, ...]:
    """Every group declared on ``GlobalAgentSettings``, in declaration order."""
    schemas: list[SettingGroupSchema] = []
    for item in FieldCodec.field_plans(GlobalAgentSettings):
        concrete_type = item.annotation
        while hasattr(concrete_type, "__origin__"):
            concrete_type = concrete_type.__origin__
        lazy_type = LazyDataclassFactory.make_lazy_simple(concrete_type)
        plans = {plan.name: plan for plan in FieldCodec.field_plans(concrete_type)}
        read_at, = ReadAt.single(item.annotation)
        schemas.append(SettingGroupSchema(item.name, concrete_type, lazy_type, plans, read_at))
    return tuple(schemas)


def setting_group(config_type: type) -> SettingGroupSchema:
    """The ``GlobalAgentSettings`` group holding ``config_type``."""
    return next(group for group in setting_groups() if group.concrete_type is config_type)


@cache
def setting_paths() -> dict[str, tuple[SettingGroupSchema, FieldPlan]]:
    """Each dotted ``group.field`` path on ``GlobalAgentSettings`` with its group and field."""
    return {
        f"{group.name}.{plan.name}": (group, plan)
        for group in setting_groups()
        for plan in group.plans.values()
    }


def setting_at(dotted_path: str) -> tuple[SettingGroupSchema, FieldPlan]:
    """The group and field ``dotted_path`` names; an unknown path fails loud."""
    try:
        return setting_paths()[dotted_path]
    except KeyError:
        raise ValueError(f"Unknown agent setting path: {dotted_path!r}") from None


def _read_at(
    scope: AgentSettingsScope, overrides: Mapping[str, JsonValue]
) -> dict[str, JsonValue]:
    """The overrides stored at ``scope`` that Core reads there (each group's ``ReadAt``)."""
    return {
        dotted_path: raw_value
        for dotted_path, raw_value in overrides.items()
        if setting_at(dotted_path)[0].read_at.reads(scope)
    }


def _ensure_base_config_registered() -> None:
    """Register ``GlobalAgentSettings`` only when no host root (e.g. ``ToadSettings``) is set."""
    try:
        get_base_config_type()
    except RuntimeError:
        set_base_config_type(GlobalAgentSettings)


@cache
def _lattice_group_types() -> frozenset[type]:
    return frozenset(group.concrete_type for group in setting_groups())


def _is_lattice_inherited(group: SettingGroupSchema, field_name: str) -> bool:
    """Whether ``field_name`` on ``group`` is inherited from another group in the MRO lattice.

    Inherited fields stay ``None`` on derived classes in the built-in defaults floor
    (OpenHCS's ``inherit_as_none=True`` contract) so ``objectstate``'s class-first MRO
    resolver walks up to the base lattice node unless a derived class authored an override.
    """
    lattice_types = _lattice_group_types()
    return any(
        base in lattice_types and field_name in getattr(base, "__dataclass_fields__", ())
        for base in group.concrete_type.__mro__[1:]
    )


def builtin_default_values() -> dict[str, object]:
    """Built-in defaults per dotted path, with lattice-inherited fields left ``None``."""
    defaults = GlobalAgentSettings()
    values: dict[str, object] = {}
    for group in setting_groups():
        group_value = getattr(defaults, group.name)
        for field_name in group.plans:
            values[f"{group.name}.{field_name}"] = (
                None
                if _is_lattice_inherited(group, field_name)
                else getattr(group_value, field_name)
            )
    return values


def _builtin_defaults_objects() -> tuple[object, ...]:
    defaults = GlobalAgentSettings()
    return tuple(
        group.lazy_type(
            **{
                field_name: (
                    None
                    if _is_lattice_inherited(group, field_name)
                    else getattr(getattr(defaults, group.name), field_name)
                )
                for field_name in group.plans
            }
        )
        for group in setting_groups()
    )


def _decode_layer(
    scope: AgentSettingsScope,
    overrides: Mapping[str, JsonValue],
) -> tuple[object, ...]:
    """Decode one scope's authored overrides into ``objectstate`` lazy context layer objects."""
    del scope
    grouped: dict[str, dict[str, object]] = {group.name: {} for group in setting_groups()}
    for dotted_path, raw_value in overrides.items():
        group, plan = setting_at(dotted_path)
        if raw_value is None:
            continue
        grouped[group.name][plan.name] = FieldCodec.decode(plan.annotation, raw_value)

    return tuple(
        group.lazy_type(**grouped[group.name])
        for group in setting_groups()
    )


def _canonicalize_updates(
    scope: AgentSettingsScope,
    existing: Mapping[str, JsonValue],
    updates: Mapping[str, JsonValue],
) -> dict[str, JsonValue]:
    """Validate and merge authored override updates; ``None`` clears a field back to inherit.

    A value needs a scope Core reads its group at; clearing is accepted anywhere."""
    merged = dict(existing)
    base = GlobalAgentSettings()
    grouped_decoded: dict[str, dict[str, object]] = {}
    for dotted_path, raw_value in updates.items():
        group, plan = setting_at(dotted_path)
        if raw_value is None:
            merged.pop(dotted_path, None)
            continue
        if not group.read_at.reads(scope):
            raise ValueError(
                f"{dotted_path} needs a scope Core reads {group.name} settings at "
                f"({group.read_at.scope_names()}); it does not read them at {scope.label}"
            )
        decoded = FieldCodec.decode(plan.annotation, raw_value)
        grouped_decoded.setdefault(group.name, {})[plan.name] = decoded
        merged[dotted_path] = FieldCodec.encode(decoded, plan.annotation)
    for group_name, values in grouped_decoded.items():
        group = next(item for item in setting_groups() if item.name == group_name)
        validate_annotated_dataclass(replace(group.concrete_type(), **values))
    return merged


@dataclass(frozen=True)
class ResolvedAgentSettings:
    """Effective typed agent settings at one scope together with ``objectstate`` provenance."""

    scope: AgentSettingsScope
    ancestry: tuple[AgentSettingsScope, ...]
    parents: dict[str, tuple[str, ...]]
    layers: dict[str, dict[str, JsonValue]]
    resolved_fields: dict[str, ResolvedField]
    values: DeclaredAgentSettings

    def groups(self) -> dict[type, object]:
        """Each resolved group by its class, for a reader that asks by settings class."""
        return {group.concrete_type: getattr(self.values, group.name) for group in setting_groups()}

    def authored(self, group: SettingGroupSchema) -> dict[str, object]:
        """``group``'s fields some scope of this chain authored, by field name, at their
        resolved values; ``layers`` holds only what each scope's ``ReadAt`` reads."""
        by_path = setting_paths()
        return {
            by_path[dotted_path][1].name: self.resolved_fields[dotted_path].value
            for overrides in self.layers.values()
            for dotted_path in overrides
            if by_path[dotted_path][0] is group
        }

    def to_projection(self) -> ScopedSettingsProjection:
        by_path = setting_paths()
        target_scope = self.scope.scope_id
        resolved_wire: dict[str, ResolvedSetting] = {}
        for dotted_path, resolved in self.resolved_fields.items():
            group, plan = by_path[dotted_path]
            source_scope = resolved.source_scope or ""
            source_type = (resolved.source_type or group.concrete_type).__name__
            resolved_wire[dotted_path] = ResolvedSetting(
                value=FieldCodec.encode(resolved.value, plan.annotation),
                source_scope=source_scope,
                source_type=source_type,
                authored=source_scope == target_scope,
            )
        return ScopedSettingsProjection(
            scope=target_scope,
            ancestry=tuple(layer.scope_id for layer in self.ancestry),
            parents=self.parents,
            layers={scope_id: dict(values) for scope_id, values in self.layers.items()},
            resolved=resolved_wire,
            rule_sources=tuple(
                DealtSource.of(path) for path in BundledDealtSources.sources_for(self.values.rule_gate)
            ),
        )


def default_bus_root(home: Path | None = None) -> Path:
    """The bus root holding ``agent_settings.json`` for ``home``.

    Uses the active published route for the current user's home directory, and
    ``home / ".agent-comms"`` for an isolated home (e.g. tests or another host).
    """
    current_home = Path.home().resolve()
    if home is None or home.expanduser().resolve() == current_home:
        return read_active_route().or_default().root
    return home.expanduser() / ".agent-comms"


_RESOLVED_SETTINGS_CACHE: dict[
    tuple[Path, AgentSettingsScope, str],
    tuple[AgentSettingsDocument, object, ResolvedAgentSettings],
] = {}
_RESOLVED_SETTINGS_CACHE_LIMIT = 512


@dataclass(frozen=True, slots=True)
class AgentSettings:
    """Resolves and persists hierarchical agent settings over ``AgentSettingsStore``."""

    store: AgentSettingsStore

    @property
    def catalog(self) -> ChannelCatalog:
        return ChannelCatalog.at(self.store.path.parent)

    @classmethod
    def at(cls, root: Path) -> AgentSettings:
        return cls(AgentSettingsStore.at(root))

    def resolve(
        self,
        scope: AgentSettingsScope,
        *,
        channel: str = "",
        document: AgentSettingsDocument | None = None,
    ) -> ResolvedAgentSettings:
        """Resolve the declared scope graph through ObjectState's native C3 and snapshots."""
        _ensure_base_config_registered()
        use_cache = document is None
        saved: AgentSettingsDocument = self.store.read_shared() if document is None else document
        context = self.catalog.read_shared().settings_context(channel)
        cache_key = (self.store.path, scope, channel)
        if use_cache:
            try:
                cached_saved, cached_context, cached_resolved = _RESOLVED_SETTINGS_CACHE[cache_key]
            except KeyError:
                pass
            else:
                if (cached_saved is saved or cached_saved == saved) and cached_context == context:
                    return cached_resolved
        groups = setting_groups()

        def record(objects: tuple[object, ...]) -> AgentSettingsConfig:
            return AgentSettingsConfig(**{
                group.name: value for group, value in zip(groups, objects, strict=True)
            })

        floor = ScopeState(record(_builtin_defaults_objects()), scope_id="")
        created = [floor]
        layers_wire: dict[str, dict[str, JsonValue]] = {}
        parent_scopes: dict[str, tuple[str, ...]] = {}

        @cache
        def state_for(member: AgentSettingsScope) -> ScopeState:
            direct = member.parent_scopes(context)
            parents = tuple(state_for(parent) for parent in direct) or (floor,)
            overrides = _read_at(member, saved.overrides_at(member.scope_id))
            state = ScopeState(
                record(_decode_layer(member, overrides)), scope_id=member.scope_id, parents=parents,
            )
            created.append(state)
            layers_wire[member.scope_id] = overrides
            parent_scopes[member.scope_id] = tuple(parent.scope_id for parent in direct)
            return state

        try:
            target = state_for(scope)
            resolved_fields = target.get_resolved_fields()
            chain = tuple(
                AgentSettingsScope.parse(state.scope_id)
                for state in reversed(target.scope_mro) if state is not floor
            )
            resolved_groups = {
                group.name: group.concrete_type(**{
                    name: resolved_fields[f"{group.name}.{name}"].value for name in group.plans
                })
                for group in groups
            }
            resolved = ResolvedAgentSettings(
                scope=scope,
                ancestry=chain,
                parents=parent_scopes,
                layers=layers_wire,
                resolved_fields=resolved_fields,
                values=GlobalAgentSettings(**resolved_groups),
            )
            if use_cache:
                if len(_RESOLVED_SETTINGS_CACHE) >= _RESOLVED_SETTINGS_CACHE_LIMIT:
                    _RESOLVED_SETTINGS_CACHE.clear()
                _RESOLVED_SETTINGS_CACHE[cache_key] = (saved, context, resolved)
            return resolved
        finally:
            for state in reversed(created):
                state.close()

    def projection(self, scope: AgentSettingsScope, *, channel: str = "") -> ScopedSettingsProjection:
        return self.resolve(scope, channel=channel).to_projection()

    def thread_defaults_for(self, project: Path) -> ThreadSettings:
        """Effective thread creation defaults for ``project`` (Global -> Project)."""
        return self.resolve(ProjectSettingsScope(project.name)).values.thread

    def workspace_for(
        self, scope: AgentSettingsScope = GlobalSettingsScope()
    ) -> WorkspaceSettings:
        """Effective workspace settings at ``scope`` (Global -> Project)."""
        return self.resolve(scope).values.workspace

    def execution_for(
        self, scope: AgentSettingsScope = GlobalSettingsScope()
    ) -> ExecutionSettings:
        """Effective execution and timeout settings at ``scope`` (Global -> Project -> Thread)."""
        return self.resolve(scope).values.execution

    def team_board_for(
        self, scope: AgentSettingsScope = GlobalSettingsScope()
    ) -> TeamBoardSettings:
        """Effective team-board enforcement settings at ``scope`` (Global -> Project)."""
        return self.resolve(scope).values.team_board

    def cli_model_for[Settings: CliModelSettings](
        self,
        settings_type: type[Settings],
        scope: AgentSettingsScope = GlobalSettingsScope(),
    ) -> Settings:
        """Effective per-harness CLI model/account settings at ``scope`` (Global -> Project -> Thread)."""
        group = self.resolve(scope).groups().get(settings_type)
        if group is not None:
            return cast(Settings, group)
        return settings_type()

    def model_settings_for(self, project: Path, thread: str) -> dict[type, object]:
        """Each group as the model catalogue reads it for a picker on ``thread``: resolved at
        the thread's scope, without a channel (``GlobalAgentSettings``' CLI groups)."""
        return self.resolve(ThreadSettingsScope(project.name, thread)).groups()

    def apply_rule_gate_overrides[Record: RuleGateSettings](
        self,
        record: Record,
        scope: AgentSettingsScope,
    ) -> Record:
        """Apply the rule gate fields a scope of ``scope``'s ancestry authored, where Core
        reads them (``GlobalAgentSettings.rule_gate``'s ``ReadAt``).

        Un-overridden fields stay untouched so model-specific defaults (such as CLM's
        ``OffDealMode``) remain intact unless explicitly overridden.
        """
        resolved = self.resolve(scope)
        return replace(record, **resolved.authored(setting_group(RuleGateSettings)))

    def set_global_rule_gate_mode(self, mode: type[DealMode]) -> ScopedSettingsProjection:
        """Set the global ``rule_gate.mode`` override in the one UI-exposed store."""
        return self.update_scope(GlobalSettingsScope(), {"rule_gate.mode": mode.declared_name})

    def clear_global_rule_gate_mode(self) -> ScopedSettingsProjection:
        """Clear the global ``rule_gate.mode`` override in the one UI-exposed store."""
        return self.update_scope(GlobalSettingsScope(), {"rule_gate.mode": None})

    def clear_global_rule_gate_off(self) -> bool:
        """Clear a global ``rule_gate.mode = off`` override, leaving other modes intact."""
        authored = self.resolve(GlobalSettingsScope()).authored(setting_group(RuleGateSettings))
        return authored.get("mode", DealMode).clear_if_off(self)

    def update_scope(
        self,
        scope: AgentSettingsScope,
        values: Mapping[str, JsonValue],
        *,
        channel: str = "",
    ) -> ScopedSettingsProjection:
        """Persist validated authored overrides at ``scope`` and return the updated projection."""
        def change(
            document: AgentSettingsDocument,
        ) -> DocumentChange[AgentSettingsDocument, AgentSettingsDocument]:
            merged = _canonicalize_updates(scope, document.overrides_at(scope.scope_id), values)
            updated = document.with_scope_overrides(scope.scope_id, merged)
            return DocumentChange(updated, updated)

        updated_document = self.store.update(change)
        return self.resolve(scope, channel=channel, document=updated_document).to_projection()


class CoreAgentSettingsAccess(AgentSettingsAccess):
    @classmethod
    def at(cls, root: Path) -> AgentSettings:
        return AgentSettings.at(root)
