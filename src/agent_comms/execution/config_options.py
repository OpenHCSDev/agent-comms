"""Configuration owns its model and thinking catalogs."""

import asyncio
import os
from abc import ABC, abstractmethod
from concurrent.futures import Future, ThreadPoolExecutor
from collections.abc import Awaitable, Callable, Mapping
from contextlib import aclosing
from dataclasses import dataclass, field, replace
from functools import cached_property
from pathlib import Path
from threading import Lock
from typing import ClassVar

from metaclass_registry.declared_family import DeclaredFamily

from agent_comms.coordination.errors import Refused
from agent_comms.execution.agent_backend import AgentBackend, NewThreadBackend
from agent_comms.execution.config_option import (
    CatalogConfigOption,
    CatalogOffer,
    ConfigCatalogSource,
    ConfigOption,
    InvalidConfigChoice,
)
from agent_comms.execution.launch_root import LaunchRoot
from agent_comms.execution.launch_runtime import LaunchRuntime
from agent_comms.execution.thread_launch import ThreadLaunch
from agent_comms.execution.native_arguments import NativeArguments
from agent_comms.execution.pi_commands import (
    GetAvailableModels,
    SetThinkingLevel,
)
from agent_comms.execution.pi_vocabulary import ServiceTier
from agent_comms.execution.private_nk_entrypoint import RootLaunch
from agent_comms.installer.active_route import CommsRoute, resolve_comms_route
from agent_comms.installer.harness_install import Harness
from agent_comms.installer.model_listing import (
    ListedModels,
    CatalogChoice,
    CatalogModel,
    CliModels,
    ListingModels,
    ModelListing,
    NativeModels,
    ReasoningOption,
    SavedListing,
    UnlistedModels,
    UnsavedListingError,
)
from agent_comms.installer.native_package import VerifiedNativePackage
from agent_comms.messaging.bus import Bus
from agent_comms.messaging.watched import FileSource
from python_introspect.nominal.field_codec import FieldCodec
from agent_comms.nominal.field_codec import AcpSessionId
from agent_comms.registry.agent_settings_wire import (
    ContextEditSetting,
    ModelSetting,
    ServiceTierSetting,
    ThinkingSetting,
)
from agent_comms.registry.registry_document import RegistrySnapshot
from agent_comms.registry.thread_model import ThreadModel, CatalogSelection, CliInboxSelection
from agent_comms.registry.agent_settings import AgentSettings
from agent_comms.registry.thread_settings import ContextEditPolicy
from agent_comms.registry.threads import (
    ChosenContextEdit,
    ChosenServiceTier,
    ModelChoice,
    NextTurnConfiguration,
    Thread,
)
from agent_comms.transport.owner_requests import RetainedOwnerLaunch
from agent_comms.transport.project_request import ProjectRuntimeRequest


class ConfigurationChanges[Configuration](ABC):
    """The configuration writes an option asks its executing session to make."""

    @abstractmethod
    async def configure_thread(
        self, configuration: Configuration, thread: Thread, command: SetThinkingLevel,
    ) -> None: ...

    @abstractmethod
    async def store_configuration(
        self, thread: Thread, change: NextTurnConfiguration,
    ) -> None: ...

    @abstractmethod
    async def pick_model(self, thread: Thread, choice: ModelChoice) -> None:
        """Apply ``choice`` to ``thread`` through Core's one model pick (``ModelChoice.apply_for``)."""


class SessionConfigOption(CatalogConfigOption, declared_name=None):
    """A catalog-backed session option that also applies changes to a Thread."""

    owner: ConfigOptions

    @abstractmethod
    async def apply(
        self, owner: ConfigurationChanges[ConfigOptions], thread: Thread, value: str
    ) -> None: ...

    async def change(
        self, owner: ConfigurationChanges[ConfigOptions], thread: Thread, value: str
    ) -> None:
        try:
            await self.validate(thread, value)
        except InvalidConfigChoice as error:
            raise Refused.invalid_params({"reason": str(error)}) from error
        await self.apply(owner, thread, value)

    @staticmethod
    async def _store_decoded(
        owner: ConfigurationChanges[ConfigOptions], thread: Thread,
        field_name: str, wrapper: type, enum_type: type, value: str,
    ) -> None:
        await owner.store_configuration(
            thread, NextTurnConfiguration(**{field_name: wrapper(FieldCodec.decode(enum_type, value))}),
        )


class ModelListings:
    """Every model listing this process has asked for, shared by every read it serves.

    A served read gets whatever Comms its host builds for it: the connector builds one per
    request and the command line one per call, so a listing kept by a Comms would be dropped
    with it, finished or not, and the next read would ask every CLI again and answer that it
    is still listing. Each CLI is asked once per process instead, on a worker of its own that
    outlives the read that started it. The list it gives is kept under the bus root
    (`SavedListing`), so another process serving the bus, a one-shot command-line read among
    them, reads it without asking; it is kept until what it follows changes
    (`Harness.listing_key`: an installed or updated CLI, native Pi's login) or a picker asks
    for a fresh read. A failure is not kept: the next read asks again."""

    def __init__(self) -> None:
        self._lock = Lock()
        self.asked: dict[tuple[type[Harness], tuple[object, ...]], Future[ModelListing]] = {}
        self.native: dict[tuple[object, ...], Future[list[CatalogModel]]] = {}
        self.workers = ThreadPoolExecutor(
            max_workers=len(Harness.members_with(Harness)), thread_name_prefix="model-listing")

    def refresh_native(self, owner: ConfigOptions, worktree: Path) -> None:
        with self._lock:
            self.native.pop(owner.native_listing_key(worktree), None)
            self.native.pop(
                owner.native_listing_key_for(worktree, owner.models.reasoning_source()), None,
            )

    async def native_choices(
        self, owner: ConfigOptions, worktree: Path, source: NativeModelSource,
    ) -> list[CatalogModel]:
        """Pi and provider tabs share one observation, including concurrent event loops."""
        key = owner.native_listing_key_for(worktree, source)
        with self._lock:
            pending = self.native.get(key)
            produce = pending is None or (pending.done() and pending.exception() is not None)
            if produce:
                pending = Future()
                self.native[key] = pending
        if produce:
            try:
                pending.set_result(await source.choices(owner, worktree))
            except BaseException as error:
                pending.set_exception(error)
                raise
        return await asyncio.shield(asyncio.wrap_future(pending))

    def listing(
        self, harness: type[Harness], models: NativeModels, root: Path, worktree: Path,
        *, refresh: bool = False,
    ) -> Future[ModelListing]:
        """``harness``'s listing for ``worktree``: running or kept in this process, kept on
        the bus, or asked now; ``refresh`` asks it now whatever is kept."""
        key = harness.listing_key(models, worktree)
        with self._lock:
            if refresh or not self.answering((harness, key)):
                saved = SavedListing.of(root, harness, worktree, key)
                self.asked[harness, key] = self.kept_or_asked(
                    harness, models, worktree, saved, refresh)
            return self.asked[harness, key]

    def answering(self, key: tuple[type[Harness], tuple[object, ...]]) -> bool:
        """Whether a listing for ``key`` is kept or running here; a failed one is not."""
        return key in self.asked and not (self.asked[key].done() and self.asked[key].exception())

    def kept_or_asked(
        self, harness: type[Harness], models: NativeModels, worktree: Path, saved: SavedListing,
        refresh: bool,
    ) -> Future[ModelListing]:
        if not refresh:
            try:
                listing = saved.read()
            except UnsavedListingError:
                pass
            else:
                kept: Future[ModelListing] = Future()
                kept.set_result(listing)
                return kept
        return self.workers.submit(self.asked_now, harness, models, worktree, saved)

    @staticmethod
    def asked_now(
        harness: type[Harness], models: NativeModels, worktree: Path, saved: SavedListing,
    ) -> ModelListing:
        listing = asyncio.run(harness.listed(models, worktree))
        listing.keep(saved)
        return listing


MODEL_LISTINGS = ModelListings()


class ModelConfigOption(ModelSetting, SessionConfigOption):
    """The models this connection allows Core to pick. Native threads ask installed
    harnesses (`Harness.listed`, kept by `ModelListings`); current CLI bridges expose no
    live switching control and offer nothing. A picker reads the admitted lists grouped
    by CLI without waiting; ACP sessions, Configure and validation wait for those lists.
    Plain CLI inbox is offered only where Core may make that change.
    """

    def listings_for(
        self, thread: CatalogSelection, *, refresh: bool = False,
    ) -> tuple[tuple[type[Harness], Future[ModelListing]], ...]:
        root, worktree = self.owner.route.root, thread.project_path
        if refresh:
            MODEL_LISTINGS.refresh_native(self.owner, worktree)
        return thread.available_model_picks(
            (harness, MODEL_LISTINGS.listing(
                harness, self.owner, root, worktree, refresh=refresh))
            for harness in Harness.members_with(Harness)
            if harness.installed() and harness.admitted_by(thread))

    @staticmethod
    def answered(listing: Future[ModelListing]) -> ModelListing:
        """What a listing says now: its answer, why it failed, or that it is still coming."""
        if not listing.done():
            return ListingModels()
        if (failure := listing.exception()) is not None:
            return UnlistedModels(f"failed: {failure}")
        return listing.result()

    # Plain CLI inbox: no harness's model, the thread's own inbox for any session to read.
    # The selection owns whether its picker also offers the inbox itself.
    cli_inbox: ClassVar[CatalogModel] = CatalogModel(
        CliInboxSelection.choice_label, CliInboxSelection.wire_value,
        CliInboxSelection.choice_description)

    def catalogue(
        self, thread: CatalogSelection, settings: Mapping[type, object], *, refresh: bool = False,
    ) -> tuple[CliModels, ...]:
        """The connection's admitted lists, configured by settings at the picker's scope,
        ordered with the selection's active backend first."""
        return self.grouped(thread, settings, self.listings_for(thread, refresh=refresh))

    def grouped(
        self, thread: CatalogSelection, settings: Mapping[type, object],
        listings: tuple[tuple[type[Harness], Future[ModelListing]], ...],
    ) -> tuple[CliModels, ...]:
        default_backend = NewThreadBackend.selected().declared_name
        instances = []
        for harness, listing in listings:
            group = harness.catalogued(self.answered(listing), settings)
            instances.append(replace(
                group,
                listing=group.listing.preferred_by(thread.model_preferences, ()),
                backend=harness.catalog_backend(default_backend, AgentBackend.name_for_provider),
            ))
        extra: tuple[CatalogModel, ...] = thread.cli_inbox_picks((self.cli_inbox,))
        if extra:
            instances.append(CliModels(
                name=CliInboxSelection.choice_label, listing=ListedModels(extra), login=(),
            ))
        preferred = thread.preferred_backend_name(AgentBackend.name_for_provider)
        if preferred:
            instances.sort(key=lambda item: item.backend != preferred)
        return tuple(instances)

    async def field_offer(self, thread: CatalogSelection) -> CatalogOffer:
        listings = self.listings_for(thread)
        # Await the very futures whose answers the picker will show. A failed
        # listing is a group with a reason, not a failure of every other group.
        await asyncio.gather(
            *(asyncio.shield(asyncio.wrap_future(future)) for _, future in listings),
            return_exceptions=True,
        )
        settings = AgentSettings.at(self.owner.route.root).model_settings_for_project(
            thread.project_path
        )
        return CatalogOffer(groups=self.grouped(thread, settings, listings))

    async def choices(self, thread: CatalogSelection) -> list[CatalogChoice]:
        """Read on every ask: the listings it is made from are the only cache."""
        return await self.discover(thread)

    async def discover(self, thread: CatalogSelection) -> list[CatalogChoice]:
        """The catalogue as one list, once every CLI has answered."""
        listings = [await asyncio.wrap_future(listing)
                    for _harness, listing in self.listings_for(thread)]
        models = thread.available_model_picks(
            (*(model for listing in listings for model in listing.offered()), self.cli_inbox))
        return [CatalogChoice(name=model.name, value=model.value,
                              description=model.description or None)
                for model in models]

    async def apply(
        self, owner: ConfigurationChanges[ConfigOptions], thread: Thread, value: str
    ) -> None:
        await owner.pick_model(thread, FieldCodec.decode(ModelChoice, value))


class ThinkingLevelConfigOption(ThinkingSetting, SessionConfigOption):
    """A thinking level means something only to a model that takes one; for any other model
    the thread's stored level is not a current value, so nothing checks it against an empty
    list of levels."""

    def current_value(self, thread: CatalogSelection) -> str | None:
        for _ in thread.model.thinking_level_models():
            return super().current_value(thread)
        return None

    async def discover(self, thread: CatalogSelection) -> list[CatalogChoice]:
        for model in thread.model.thinking_level_models():
            effective = model.native(self.owner.agent_args)
            declared_levels = effective.provider_type.thinking_levels()
            if declared_levels:
                return [CatalogChoice(value=level, name=level.title()) for level in declared_levels]
            selected = str(ThreadModel.selected_by(effective))
            for choice in await self.owner.reasoning_choices(thread.project_path):
                if choice.value == selected:
                    return [
                        item
                        for option in choice.options
                        for item in option.reasoning_choices()
                    ]
            return []
        return []

    async def apply(
        self, owner: ConfigurationChanges[ConfigOptions], thread: Thread, value: str
    ) -> None:
        await owner.configure_thread(
            self.owner, thread, SetThinkingLevel(level=value),
        )


class ServiceTierConfigOption(ServiceTierSetting, SessionConfigOption):
    # ACP carries only its declared categories and salvages any other to None.

    async def discover(self, thread: CatalogSelection) -> list[CatalogChoice]:
        return [CatalogChoice.titled(tier.value) for tier in ServiceTier]

    async def apply(
        self, owner: ConfigurationChanges[ConfigOptions], thread: Thread, value: str
    ) -> None:
        await self._store_decoded(owner, thread, "service_tier", ChosenServiceTier, ServiceTier, value)


class ContextEditConfigOption(ContextEditSetting, SessionConfigOption):
    async def discover(self, thread: CatalogSelection) -> list[CatalogChoice]:
        return [
            CatalogChoice(name=policy.value.replace("_", " ").title(), value=policy.value)
            for policy in ContextEditPolicy
        ]

    async def apply(
        self, owner: ConfigurationChanges[ConfigOptions], thread: Thread, value: str
    ) -> None:
        await self._store_decoded(
            owner, thread, "context_edit_policy", ChosenContextEdit, ContextEditPolicy, value,
        )


class NativeModelSource(DeclaredFamily, affix="Models"):
    """The launch's selected discovery source, decoded once at its environment boundary."""

    variable: ClassVar[str] = "AGENT_COMMS_AGENT_MODELS"

    @classmethod
    def configured(cls, environment: Mapping[str, str] = os.environ) -> NativeModelSource:
        values = tuple(value.strip() for value in environment.get(cls.variable, "").split(",")
                       if value.strip())
        return SpecifiedModels(values) if values else DiscoveredModels()

    def reasoning_source(self) -> NativeModelSource:
        return self

    async def choices(self, owner: ConfigOptions, worktree: Path) -> list[CatalogModel]:
        return [CatalogModel(value=value, name=value)
                for value in dict.fromkeys(await self.qualified(owner, worktree))]

    @abstractmethod
    async def qualified(self, owner: ConfigOptions, worktree: Path) -> tuple[str, ...]: ...


@dataclass(frozen=True)
class SpecifiedModels(NativeModelSource):
    values: tuple[str, ...]

    def reasoning_source(self) -> NativeModelSource:
        return DiscoveredModels()

    async def qualified(self, owner: ConfigOptions, worktree: Path) -> tuple[str, ...]:
        return self.values


@dataclass(frozen=True)
class DiscoveredModels(NativeModelSource):
    async def choices(self, owner: ConfigOptions, worktree: Path) -> list[CatalogModel]:
        data = await GetAvailableModels().discover(
            owner.launch.binary, owner.agent_args.argv, owner.route.root, package=owner.package,
            configuration=owner.launch.configuration, worktree=worktree,
        )
        seen: dict[str, CatalogModel] = {}
        for model in data.models:
            options = (
                *ReasoningOption.reported(
                    (CatalogChoice.titled(level) for level in model.thinking_levels),
                    model.default_thinking_level,
                ),
            )
            for text in model.catalog_texts():
                seen.setdefault(
                    text,
                    CatalogModel(
                        name=model.catalog_label(text),
                        value=text,
                        description=model.catalog_description() or "",
                        options=options,
                    ),
                )
        return list(seen.values())

    async def qualified(self, owner: ConfigOptions, worktree: Path) -> tuple[str, ...]:
        return tuple(choice.value for choice in await self.choices(owner, worktree))


@dataclass(eq=False)
class ConfigOptions(ConfigCatalogSource, NativeModels):
    """Own one launch's settings and declared model and thinking catalogs; native Pi lists
    its models through this launch."""

    launch: RetainedOwnerLaunch
    route: CommsRoute
    catalogs: dict[type[SessionConfigOption], SessionConfigOption] = field(default_factory=dict, init=False)

    @cached_property
    def agent_args(self) -> NativeArguments:
        return NativeArguments.parse(self.launch.arguments)

    @cached_property
    def models(self) -> NativeModelSource:
        return NativeModelSource.configured(self.launch.environment)

    @cached_property
    def package(self) -> VerifiedNativePackage:
        """The verified artifact, acquired when a catalog or configuration first runs Pi."""
        return RootLaunch.package_for_command(self.route, self.launch.binary, LaunchRuntime.running())

    async def native_choices(self, worktree: Path) -> list[CatalogModel]:
        return await MODEL_LISTINGS.native_choices(self, worktree, self.models)

    async def reasoning_choices(self, worktree: Path) -> list[CatalogModel]:
        return await MODEL_LISTINGS.native_choices(
            self, worktree, self.models.reasoning_source(),
        )

    def native_listing_key(self, worktree: Path) -> tuple[object, ...]:
        return self.native_listing_key_for(worktree, self.models)

    def native_listing_key_for(
        self, worktree: Path, source: NativeModelSource,
    ) -> tuple[object, ...]:
        """Pi's list follows its project, its launch, its configured source and its logins."""
        return (
            worktree,
            self.launch.binary,
            self.package.path,
            self.agent_args.argv,
            source,
            self.launch.configuration.auth_revision(),
        )

    @classmethod
    def configured(cls) -> ConfigOptions:
        """The CLI ingress's catalog; hosted owners supply their original launch directly."""
        return cls.for_route(resolve_comms_route(LaunchRoot.current().path))

    @classmethod
    def for_route(cls, route: CommsRoute) -> ConfigOptions:
        """The catalogs of the Core serving this route, with the owner launch configured here."""
        return cls(RetainedOwnerLaunch.configured(), route)

    async def observe_authentication(
        self, session_id: AcpSessionId, publish: Callable[[AcpSessionId], Awaitable[object]],
    ) -> None:
        """The session retires this configuration's watch with its other producers."""
        revision = self.launch.configuration.auth_revision()
        async with aclosing(Bus.watch_sources(
            *(FileSource(path) for path in self.launch.configuration.catalog_files),
        )) as observations:
            async for _ in observations:
                current = self.launch.configuration.auth_revision()
                if current != revision:
                    revision = current
                    await publish(session_id)

    def native_environment(
        self, thread: Thread, snapshot: RegistrySnapshot,
    ) -> dict[str, str]:
        """Project this launch's configuration with the exact registered owner binding."""
        return {
            **ThreadLaunch.strip(dict(self.launch.environment)),
            **self.launch.configuration.encode(),
            **ProjectRuntimeRequest.native_environment(thread, self.route.root, snapshot),
        }

    def catalog_for(self, member: type[CatalogConfigOption]) -> SessionConfigOption:
        resolved = SessionConfigOption.implementing(member)
        if resolved not in self.catalogs:
            self.catalogs[resolved] = resolved(self)
        return self.catalogs[resolved]


    async def validate(self, thread: CatalogSelection) -> None:
        """Require every configured value through its owning catalog."""
        for member in CatalogConfigOption.members_with(CatalogConfigOption):
            option = self.catalog_for(member)
            value = option.current_value(thread)
            if value is not None:
                await option.validate(thread, value)


ConfigOption._catalog_owner = ConfigOptions
