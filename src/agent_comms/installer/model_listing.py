"""How each installed coding CLI lists the models it runs, and the records the model catalogue
carries to every picker.

A CLI is asked, never described: over ACP where it speaks it (``session/new`` answers its
models and its session options), otherwise through its own listing (the Codex app-server's
``model/list``, Claude Code's ``initialize`` control request). Asking opens no turn and sends
no prompt, so it spends nothing. Each `Harness` member inherits the one mechanism its CLI
speaks; the harness turns each reported model into a pick (``catalog_model``).
"""

from __future__ import annotations

import asyncio
import itertools
import json
from abc import ABC, abstractmethod
from asyncio.subprocess import DEVNULL, PIPE, Process
from collections.abc import AsyncIterator, Iterable, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from typing import ClassVar, Self

from pydantic import ConfigDict, Field, JsonValue, ValidationError

from agent_comms.cli_bridges.wire_models import WireModel
from agent_comms.execution.pi_vocabulary import ServiceTier, ThinkingLevel
from agent_comms.nominal.field_codec import (
    Catalog,
    FieldCodec,
    FieldPlan,
    NominalText,
    TaggedRecordMember,
    TaggedUnion,
)
from agent_comms.registry.setting_roles import ModelSetting, ServiceTierSetting, ThinkingSetting


@dataclass(frozen=True, slots=True)
class CatalogChoice:
    """A catalog value; only the ACP view needs a string for an unset value."""
    name: str
    value: str | None
    description: str | None = None

    @property
    def editor_value(self) -> str:
        return self.value if self.value is not None else ""


class ModelListingFailed(RuntimeError):
    """A CLI gave no model list: it failed, refused, or did not answer in time."""


# ---- The options a pick carries ----


@dataclass(frozen=True)
class OptionValues:
    """The values an option takes, as its CLI reports them, and the one a pick starts on."""

    choices: tuple[CatalogChoice, ...]
    default: str | None = None


class ModelOption(TaggedUnion, affix="Option"):
    """One setting a pick on a model carries. A member inherits the setting role it fills, so
    the request field it sets and the configuration field that prefers a value for it are
    both found by that role (`Catalog`), never by a name."""

    choices: tuple[CatalogChoice, ...]
    default: str | None

    # The values Core can apply for this role; a reported value outside them is left out.
    @classmethod
    @abstractmethod
    def applicable(cls) -> frozenset[str]: ...

    @classmethod
    def reported(cls, values: Iterable[CatalogChoice], default: str | None) -> tuple[Self, ...]:
        """The option a CLI reported, holding the values Core can apply; none when none are."""
        choices = tuple(choice for choice in values if choice.value in cls.applicable())
        if not choices:
            return ()
        kept = default if any(choice.value == default for choice in choices) else None
        return (cls(choices=choices, default=kept),)

    def plans_in(self, record: type) -> tuple[FieldPlan, ...]:
        """The field of ``record`` that plays this option's role; none when it has none."""
        return tuple(plan for plan in FieldCodec.field_plans(record)
                     if isinstance(self, Catalog.read(plan.annotation, NotARole)))

    def preferred_by(self, settings: object) -> Self:
        """This option starting on the value ``settings`` configures for its role, when that
        value is one it takes; otherwise on the CLI's own default."""
        values = {choice.value for choice in self.choices}
        for plan in self.plans_in(type(settings)):
            configured = FieldCodec.encode(plan.current(settings), plan.annotation)
            if configured in values:
                return replace(self, default=configured)
        return self


class NotARole:
    """What a field that names no catalog role reads as: no option fills it."""


@dataclass(frozen=True)
class ReasoningOption(OptionValues, TaggedRecordMember, ModelOption, ThinkingSetting):
    """How hard the model thinks: the request's thinking level."""

    @classmethod
    def applicable(cls) -> frozenset[str]:
        return frozenset(level.declared_name for level in ThinkingLevel.members_with(ThinkingLevel))


@dataclass(frozen=True)
class ServiceTierOption(OptionValues, TaggedRecordMember, ModelOption, ServiceTierSetting):
    """Which provider service the request runs on: the request's service tier."""

    @classmethod
    def applicable(cls) -> frozenset[str]:
        return frozenset(tier.value for tier in ServiceTier)


# ---- The catalogue's records ----


@dataclass(frozen=True)
class CatalogModel:
    """One model a picker offers: its CLI's name and description for it, the pick's spelling
    (a `ModelChoice` on the wire), and the options a pick on it carries."""

    name: str
    value: str
    description: str | None = None
    options: tuple[ModelOption, ...] = ()

    def preferred_by(self, settings: object) -> CatalogModel:
        return replace(self, options=tuple(option.preferred_by(settings) for option in self.options))


class ModelListing(TaggedUnion, affix="Models"):
    """What one installed CLI answered when asked for its models."""

    @abstractmethod
    def offered(self) -> tuple[CatalogModel, ...]: ...

    @abstractmethod
    def preferred_by(self, settings: object) -> ModelListing: ...


@dataclass(frozen=True)
class ListedModels(TaggedRecordMember, ModelListing):
    models: tuple[CatalogModel, ...]

    def offered(self) -> tuple[CatalogModel, ...]:
        return self.models

    def preferred_by(self, settings: object) -> ListedModels:
        return ListedModels(tuple(model.preferred_by(settings) for model in self.models))


@dataclass(frozen=True)
class UnlistedModels(TaggedRecordMember, ModelListing):
    """The CLI is installed and gave no list; ``reason`` says why. Nothing is invented for it."""

    reason: str

    def offered(self) -> tuple[CatalogModel, ...]:
        return ()

    def preferred_by(self, settings: object) -> UnlistedModels:
        return self


@dataclass(frozen=True)
class CliModels:
    """One installed CLI in the catalogue: its name, what it listed, and the model its
    configuration prefers (a pick's spelling, or none)."""

    name: str
    listing: ModelListing
    preferred: str | None = None


class NativeModels(ABC):
    """The launch that native Pi lists its models through."""

    @abstractmethod
    async def native_choices(self, worktree: Path) -> list[CatalogChoice]: ...

    @abstractmethod
    def native_listing_key(self, worktree: Path) -> tuple[object, ...]:
        """What native Pi's list follows: it is read again when this changes."""


# ---- ACP's session configuration, as ``session/new`` answers it ----


class AcpConfigKey(NominalText):
    """Nominal ACP configuration option key (`model`, `thought_level`, ...)."""


class AcpWireModel(WireModel):
    """Permissive-extras ACP wire record validated once at the JSON-RPC boundary."""

    model_config = ConfigDict(extra="ignore", populate_by_name=True, defer_build=True)


class AcpConfigChoiceWire(AcpWireModel):
    """One selectable option value advertised inside an ACP `configOptions` entry."""

    value: str = ""
    name: str = ""
    description: str = ""

    def to_catalog_choice(self) -> CatalogChoice:
        return CatalogChoice(
            name=self.name or self.value,
            value=self.value,
            description=self.description,
        )


class AcpConfigOptionWire(AcpWireModel):
    """One ACP session configuration option (`model`, `thought_level`, `mode`, ...)."""

    id: str = ""
    category: str = ""
    current_value: str = Field(default="", alias="currentValue")
    options: list[AcpConfigChoiceWire] = Field(default_factory=list)

    def choices(self) -> tuple[CatalogChoice, ...]:
        return tuple(choice.to_catalog_choice() for choice in self.options if choice.value)


class AcpModelInfoWire(AcpWireModel):
    model_id: str = Field(alias="modelId")
    name: str = ""
    description: str = ""


class AcpModelStateWire(AcpWireModel):
    available_models: list[AcpModelInfoWire] = Field(default_factory=list, alias="availableModels")


class AcpSessionModelsWire(AcpWireModel):
    """What ``session/new`` answers about models: its ``models`` state and ``configOptions``."""

    models: AcpModelStateWire = Field(default_factory=AcpModelStateWire)
    config_options: list[AcpConfigOptionWire] = Field(default_factory=list, alias="configOptions")

    def option(self, category: type) -> tuple[AcpConfigOptionWire, ...]:
        """The session option of ``category``'s ACP category, if the agent offers one."""
        return tuple(option for option in self.config_options
                     if option.category == category.category)[:1]

    def model_choices(self) -> tuple[CatalogChoice, ...]:
        """The model option's values when the agent offers one: one row per model, its
        options beside it. Otherwise each model the agent reports."""
        for option in self.option(ModelSetting):
            return option.choices()
        return tuple(CatalogChoice(name=model.name or model.model_id, value=model.model_id,
                                   description=model.description or None)
                     for model in self.models.available_models)

    def model_options(self) -> tuple[ModelOption, ...]:
        """The session's reasoning option, which applies to the model it runs."""
        return tuple(reasoning for option in self.option(ThinkingSetting)
                     for reasoning in ReasoningOption.reported(option.choices(), option.current_value))


# ---- A CLI's own answers ----


class CodexReasoningWire(AcpWireModel):
    reasoning_effort: str = Field(alias="reasoningEffort")
    description: str = ""


class CodexServiceTierWire(AcpWireModel):
    id: str
    name: str = ""
    description: str = ""


class CodexModelWire(AcpWireModel):
    """One model the Codex app-server's ``model/list`` reports."""

    id: str
    display_name: str = Field(default="", alias="displayName")
    description: str = ""
    hidden: bool = False
    supported_reasoning_efforts: list[CodexReasoningWire] = Field(
        default_factory=list, alias="supportedReasoningEfforts")
    default_reasoning_effort: str = Field(default="", alias="defaultReasoningEffort")
    service_tiers: list[CodexServiceTierWire] = Field(default_factory=list, alias="serviceTiers")
    default_service_tier: str | None = Field(default=None, alias="defaultServiceTier")

    def options(self) -> tuple[ModelOption, ...]:
        efforts = (CatalogChoice(name=effort.reasoning_effort.title(), value=effort.reasoning_effort,
                                 description=effort.description or None)
                   for effort in self.supported_reasoning_efforts)
        standard = ServiceTier.default()
        tiers = (CatalogChoice(name=standard.value.title(), value=standard.value),
                 *(CatalogChoice(name=tier.name or tier.id, value=tier.id,
                                 description=tier.description or None)
                   for tier in self.service_tiers))
        return (*ReasoningOption.reported(efforts, self.default_reasoning_effort),
                *ServiceTierOption.reported(tiers, self.default_service_tier or standard.value))


class CodexModelPageWire(AcpWireModel):
    data: list[CodexModelWire] = Field(default_factory=list)
    next_cursor: str | None = Field(default=None, alias="nextCursor")


class ClaudeModelWire(AcpWireModel):
    """One model Claude Code's ``initialize`` answer lists."""

    value: str
    display_name: str = Field(default="", alias="displayName")
    description: str = ""


class ClaudeInitializeWire(AcpWireModel):
    models: list[ClaudeModelWire] = Field(default_factory=list)


# ---- The child process a listing asks ----


class ChildLines:
    """A CLI started for one listing, spoken to in JSON lines over its stdio; it is stopped
    when the listing ends, whatever it answered."""

    def __init__(self, process: Process, timeout: float) -> None:
        self.process = process
        self.timeout = timeout

    @classmethod
    @asynccontextmanager
    async def started(cls, command: Sequence[str], cwd: Path, timeout: float) -> AsyncIterator[Self]:
        try:
            process = await asyncio.create_subprocess_exec(
                *command, cwd=cwd, stdin=PIPE, stdout=PIPE, stderr=DEVNULL, limit=16 * 1024 * 1024)
        except OSError as error:
            raise ModelListingFailed(f"`{command[0]}` did not start: {error}") from error
        try:
            yield cls(process, timeout)
        finally:
            if process.returncode is None:
                process.kill()
            await process.wait()

    async def send(self, frame: Mapping[str, JsonValue]) -> None:
        stdin = self.process.stdin
        if stdin is None:
            raise ModelListingFailed("The listing child has no stdin.")
        stdin.write(json.dumps(frame).encode() + b"\n")
        await stdin.drain()

    async def frame(self) -> dict[str, JsonValue]:
        stdout = self.process.stdout
        if stdout is None:
            raise ModelListingFailed("The listing child has no stdout.")
        try:
            line = await asyncio.wait_for(stdout.readline(), self.timeout)
        except TimeoutError:
            raise ModelListingFailed(f"gave no answer within {self.timeout:g}s") from None
        if not line:
            raise ModelListingFailed(f"exited ({await self.process.wait()}) before answering")
        try:
            decoded = json.loads(line)
        except json.JSONDecodeError:
            return {}
        return decoded if isinstance(decoded, dict) else {}

    async def answer(self, matches: str, value: JsonValue) -> dict[str, JsonValue]:
        """The next frame whose ``matches`` key is ``value``; notifications before it pass."""
        while (frame := await self.frame()).get(matches) != value:
            pass
        return frame


class JsonRpcChild(ChildLines):
    """JSON-RPC 2.0 over stdio, as ACP agents and the Codex app-server speak it."""

    ids = itertools.count(1)

    async def call(self, method: str, params: Mapping[str, JsonValue]) -> dict[str, JsonValue]:
        request = next(self.ids)
        await self.send({"jsonrpc": "2.0", "id": request, "method": method, "params": dict(params)})
        answer = await self.answer("id", request)
        error = answer.get("error")
        if isinstance(error, dict):
            raise ModelListingFailed(f"{method} failed: {error.get('message', error)}")
        result = answer.get("result")
        return result if isinstance(result, dict) else {}

    async def notify(self, method: str, params: Mapping[str, JsonValue]) -> None:
        await self.send({"jsonrpc": "2.0", "method": method, "params": dict(params)})


# ---- How each CLI is asked: one mechanism per protocol, inherited by its harness ----


class ModelListingMechanism(ABC):
    """How a harness's CLI is asked for its models. The harness supplies its executable and
    turns each reported model into a pick (``catalog_model``)."""

    executable: ClassVar[str]
    # How long a CLI may take to answer before its listing is given up.
    listing_timeout: ClassVar[float] = 30.0

    @classmethod
    @abstractmethod
    def catalog_model(cls, model_id: str, name: str, description: str | None,
                      options: tuple[ModelOption, ...]) -> CatalogModel: ...

    @classmethod
    @abstractmethod
    async def reported_models(cls, models: NativeModels, worktree: Path) -> tuple[CatalogModel, ...]:
        """Every model the CLI reports now, as picks."""

    @classmethod
    def decoded[Wire: AcpWireModel](cls, wire: type[Wire], answer: Mapping[str, JsonValue]) -> Wire:
        try:
            return wire.model_validate(answer)
        except ValidationError as error:
            raise ModelListingFailed(f"answered a model list Core cannot read: {error}") from error


class AcpModelListing(ModelListingMechanism):
    """A CLI that speaks ACP: a new session's answer holds its models and their options. The
    session is opened and never prompted."""

    # The ACP server subcommand, after the executable.
    acp_arguments: ClassVar[tuple[str, ...]] = ("acp",)

    @classmethod
    async def reported_models(cls, models: NativeModels, worktree: Path) -> tuple[CatalogModel, ...]:
        async with JsonRpcChild.started((cls.executable, *cls.acp_arguments), worktree,
                                        cls.listing_timeout) as agent:
            await agent.call("initialize", {"protocolVersion": 1, "clientCapabilities": {}})
            session = cls.decoded(AcpSessionModelsWire, await agent.call(
                "session/new", {"cwd": str(worktree), "mcpServers": []}))
        options = session.model_options()
        return tuple(cls.catalog_model(choice.editor_value, choice.name, choice.description, options)
                     for choice in session.model_choices())


class CodexModelListing(ModelListingMechanism):
    """Codex's app-server answers ``model/list`` with each model's reasoning levels and
    service tiers; listing starts no thread."""

    @classmethod
    async def reported_models(cls, models: NativeModels, worktree: Path) -> tuple[CatalogModel, ...]:
        listed: list[CodexModelWire] = []
        async with JsonRpcChild.started((cls.executable, "app-server"), worktree,
                                        cls.listing_timeout) as server:
            await server.call("initialize", {"clientInfo": {"name": "agent-comms", "version": "0"},
                                             "capabilities": {}})
            await server.notify("initialized", {})
            cursor: dict[str, JsonValue] = {}
            while True:
                page = cls.decoded(CodexModelPageWire, await server.call("model/list", cursor))
                listed.extend(page.data)
                if not page.next_cursor:
                    break
                cursor = {"cursor": page.next_cursor}
        return tuple(cls.catalog_model(model.id, model.display_name or model.id,
                                       model.description or None, model.options())
                     for model in listed if not model.hidden)


class ClaudeCodeModelListing(ModelListingMechanism):
    """Claude Code answers its ``initialize`` control request with the models its account
    offers. It starts with no settings, so no hook or MCP server runs, and no user message
    is ever sent."""

    listing_arguments: ClassVar[tuple[str, ...]] = (
        "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
        "--setting-sources", "", "--strict-mcp-config", "--no-session-persistence",
    )

    @classmethod
    async def reported_models(cls, models: NativeModels, worktree: Path) -> tuple[CatalogModel, ...]:
        async with ChildLines.started((cls.executable, *cls.listing_arguments), worktree,
                                      cls.listing_timeout) as claude:
            await claude.send({"type": "control_request", "request_id": "models",
                               "request": {"subtype": "initialize"}})
            while True:
                frame = await claude.answer("type", "control_response")
                response = frame.get("response")
                if isinstance(response, dict) and response.get("request_id") == "models":
                    break
        if response.get("subtype") != "success":
            raise ModelListingFailed(f"initialize failed: {response.get('error', response)}")
        answer = response.get("response")
        initialized = cls.decoded(ClaudeInitializeWire, answer if isinstance(answer, dict) else {})
        return tuple(cls.catalog_model(model.value, model.display_name or model.value,
                                       model.description or None, ())
                     for model in initialized.models)
