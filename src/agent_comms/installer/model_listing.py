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
import hashlib
import itertools
import json
import os
import re
import threading
from abc import ABC, abstractmethod
from asyncio import StreamReader, StreamWriter
from asyncio.subprocess import DEVNULL, PIPE, Process
from collections.abc import AsyncIterator, Iterable, Mapping, Sequence
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass, replace
from pathlib import Path
from typing import ClassVar, Literal, Self

from pydantic import ConfigDict, Field, JsonValue, ValidationError

from agent_comms.cli_bridges.wire_models import WireModel
from agent_comms.execution.pi_vocabulary import ServiceTier, ThinkingLevel
from agent_comms.execution.provider_account import AccountLabel, DEFAULT_PROVIDER_ACCOUNT, ProviderAccount
from agent_comms.nominal.field_codec import (
    Catalog,
    FieldCodec,
    FieldPlan,
    NominalSpelling,
    NominalText,
    TaggedRecordMember,
    TaggedUnion,
)
from agent_comms.registry.setting_roles import (
    ModelSetting,
    ServiceTierSetting,
    SettingRole,
    ThinkingSetting,
)


@dataclass(frozen=True, slots=True)
class CatalogChoice:
    """A catalog value; only the ACP view needs a string for an unset value."""

    name: str
    value: str | None
    description: str | None = None

    @property
    def editor_value(self) -> str:
        return self.value if self.value is not None else ""

    @classmethod
    def titled(cls, value: str) -> CatalogChoice:
        return cls(name=value.title(), value=value)


class ModelListingFailed(RuntimeError):
    """A CLI gave no model list: it failed, refused, or did not answer in time."""


class CliModelId(NominalText):
    """A model as its own CLI names it (`opus`, `gpt-6.2-sol`, `openai/gpt-5.4`)."""


class CliModelIdText(NominalSpelling[CliModelId]):
    spelling = re.compile(r"\S{1,512}")


# ---- The options a pick carries ----


@dataclass(frozen=True)
class OptionValues(TaggedRecordMember):
    """The values an option takes, as its CLI reports them, and the one a pick starts on."""

    choices: tuple[CatalogChoice, ...]
    default: str


class ModelOption(TaggedUnion, affix="Option"):
    """One setting a pick on a model carries. A member inherits the setting role it fills, so
    the request field it sets and the configuration field that prefers a value for it are
    both found by that role (`Catalog`), never by a name."""

    choices: tuple[CatalogChoice, ...]
    default: str

    # The values Core can apply for this role; a reported value outside them is left out.
    @classmethod
    @abstractmethod
    def applicable(cls) -> frozenset[str]: ...

    @classmethod
    def reported(cls, values: Iterable[CatalogChoice], default: str) -> tuple[Self, ...]:
        """The option a CLI reported, holding the values Core can apply. It is offered only
        when Core can start a pick where the CLI starts one, on ``default``."""
        choices = tuple(choice for choice in values if choice.value in cls.applicable())
        return tuple(
            cls(choices=choices, default=default) for choice in choices if choice.value == default
        )

    def reported_with_native(self) -> tuple[ModelOption, ...]:
        """Options this CLI contributes on top of Pi's native model listing."""
        return ()

    def plans_in(self, record: type) -> tuple[FieldPlan, ...]:
        """The field of ``record`` that plays this option's role; none when it has none."""
        return tuple(
            plan
            for plan in FieldCodec.field_plans(record)
            if isinstance(self, Catalog.read(plan.annotation, NotARole))
        )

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
class ReasoningOption(OptionValues, ModelOption, ThinkingSetting):
    """How hard the model thinks: the request's thinking level."""

    @classmethod
    def applicable(cls) -> frozenset[str]:
        return frozenset(ThinkingLevel.names())


@dataclass(frozen=True)
class ServiceTierOption(OptionValues, ModelOption, ServiceTierSetting):
    """Which provider service the request runs on: the request's service tier."""

    @classmethod
    def applicable(cls) -> frozenset[str]:
        return frozenset(tier.value for tier in ServiceTier)

    def reported_with_native(self) -> tuple[ModelOption, ...]:
        return (self,)


# ---- The catalogue's records ----


@dataclass(frozen=True)
class CatalogModel:
    """One model a picker offers: its CLI's name and description for it, the pick's spelling
    (a `ModelChoice` on the wire), and the options a pick on it carries."""

    name: str
    value: str
    description: str = ""
    options: tuple[ModelOption, ...] = ()

    def preferred_by(self, settings: object) -> CatalogModel:
        return replace(
            self, options=tuple(option.preferred_by(settings) for option in self.options)
        )


class ModelListing(TaggedUnion, affix="Models"):
    """What one installed CLI answered when asked for its models."""

    def offered(self) -> tuple[CatalogModel, ...]:
        return ()

    @abstractmethod
    def notes(self) -> tuple[str, ...]:
        """What a picker says beside the CLI's name when it lists nothing: why, or that its
        list is still coming."""

    def pending(self) -> bool:
        """Whether the CLI has not answered yet, so a reader reads again for its models."""
        return False

    def preferred_by(self, settings: object, first: tuple[str, ...]) -> Self:
        """Each option starting where ``settings`` prefer, and the picks in ``first`` listed
        before the others, in that order."""
        return self

    def keep(self, saved: SavedListing) -> None:
        """Keep this answer for every later read, in any process: only a list is kept, so a
        CLI that gave none is asked again."""


@dataclass(frozen=True)
class ListedModels(TaggedRecordMember, ModelListing):
    models: tuple[CatalogModel, ...]

    def keep(self, saved: SavedListing) -> None:
        saved.write(self)

    def offered(self) -> tuple[CatalogModel, ...]:
        return self.models

    def notes(self) -> tuple[str, ...]:
        return ()

    def preferred_by(self, settings: object, first: tuple[str, ...]) -> ListedModels:
        configured = (model.preferred_by(settings) for model in self.models)
        rank = {value: index for index, value in enumerate(first)}
        return ListedModels(tuple(sorted(configured, key=lambda model: rank.get(model.value, len(rank)))))


@dataclass(frozen=True)
class UnlistedModels(TaggedRecordMember, ModelListing):
    """The CLI is installed and gave no list; ``reason`` says why. Nothing is invented for it."""

    reason: str

    def notes(self) -> tuple[str, ...]:
        return (self.reason,)


@dataclass(frozen=True)
class ListingModels(TaggedRecordMember, ModelListing):
    """The CLI was asked and has not answered yet; every other CLI's list does not wait."""

    def notes(self) -> tuple[str, ...]:
        return ("listing its models",)

    def pending(self) -> bool:
        return True


@dataclass(frozen=True)
class CliModels:
    """One installed CLI in the catalogue: its name, what it listed (its configuration's
    preferred models first), its typed provider identity + known accounts, and its legacy
    login command."""

    name: str
    listing: ModelListing
    login: tuple[str, ...]
    provider: str = ""
    accounts: tuple[ProviderAccount, ...] = (DEFAULT_PROVIDER_ACCOUNT,)
    account_labels: tuple[AccountLabel, ...] = ()
    active_account: ProviderAccount = DEFAULT_PROVIDER_ACCOUNT
    account_setting_path: str = ""

    def account_label(self, account: ProviderAccount) -> str:
        for entry in self.account_labels:
            if entry.account == account and entry.label:
                return entry.label
        return str(account)


class NativeModels(ABC):
    """The launch that native Pi lists its models through."""

    @abstractmethod
    async def native_choices(self, worktree: Path) -> list[CatalogModel]: ...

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
    model: CliModelId = Field(alias="modelId")
    name: str = ""
    description: str = ""


class AcpModelStateWire(AcpWireModel):
    available_models: list[AcpModelInfoWire] = Field(default_factory=list, alias="availableModels")


class AcpSessionModelsWire(AcpWireModel):
    """What ``session/new`` answers about models: its ``models`` state and ``configOptions``."""

    models: AcpModelStateWire = Field(default_factory=AcpModelStateWire)
    config_options: list[AcpConfigOptionWire] = Field(default_factory=list, alias="configOptions")

    def option(self, category: type[SettingRole]) -> tuple[AcpConfigOptionWire, ...]:
        """The session option of ``category``'s ACP category, if the agent offers one."""
        return tuple(
            option for option in self.config_options if option.category == category.category
        )[:1]

    def model_choices(self) -> tuple[CatalogChoice, ...]:
        """The model option's values when the agent offers one: one row per model, its
        options beside it. Otherwise each model the agent reports."""
        for option in self.option(ModelSetting):
            return option.choices()
        return tuple(
            CatalogChoice(
                name=model.name or model.model, value=model.model, description=model.description
            )
            for model in self.models.available_models
        )

    def model_options(self) -> tuple[ModelOption, ...]:
        """The session's reasoning option, which applies to the model it runs."""
        return tuple(
            reasoning
            for option in self.option(ThinkingSetting)
            for reasoning in ReasoningOption.reported(option.choices(), option.current_value)
        )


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

    id: CliModelId
    display_name: str = Field(default="", alias="displayName")
    description: str = ""
    hidden: bool = False
    supported_reasoning_efforts: list[CodexReasoningWire] = Field(
        default_factory=list, alias="supportedReasoningEfforts"
    )
    default_reasoning_effort: str = Field(default="", alias="defaultReasoningEffort")
    service_tiers: list[CodexServiceTierWire] = Field(default_factory=list, alias="serviceTiers")

    def options(self) -> tuple[ModelOption, ...]:
        """Its reasoning levels, and its service tiers beside Core's standard one, which a
        pick starts on: Codex lists only the tiers it adds."""
        efforts = (
            CatalogChoice(
                name=effort.reasoning_effort.title(),
                value=effort.reasoning_effort,
                description=effort.description,
            )
            for effort in self.supported_reasoning_efforts
        )
        standard = ServiceTier.default()
        tiers = (
            CatalogChoice.titled(standard.value),
            *(
                CatalogChoice(
                    name=tier.name or tier.id, value=tier.id, description=tier.description
                )
                for tier in self.service_tiers
            ),
        )
        return (
            *ReasoningOption.reported(efforts, self.default_reasoning_effort),
            *ServiceTierOption.reported(tiers, standard.value),
        )


class CodexModelPageWire(AcpWireModel):
    data: list[CodexModelWire] = Field(default_factory=list)
    next_cursor: str | None = Field(default=None, alias="nextCursor")


class ClaudeModelWire(AcpWireModel):
    """One model Claude Code's ``initialize`` answer lists."""

    value: CliModelId
    display_name: str = Field(default="", alias="displayName")
    description: str = ""


class ClaudeInitializeWire(AcpWireModel):
    models: list[ClaudeModelWire] = Field(default_factory=list)


class ClaudeInitializeRequestWire(AcpWireModel):
    subtype: Literal["initialize"] = "initialize"


class ClaudeControlRequestWire(AcpWireModel):
    """The one control request a listing sends: ``initialize``, which no user message follows."""

    type: Literal["control_request"] = "control_request"
    request_id: Literal["models"] = "models"
    request: ClaudeInitializeRequestWire = Field(default_factory=ClaudeInitializeRequestWire)


class ClaudeInitializedWire(AcpWireModel):
    """A successful answer; an error answer does not decode, and says why."""

    subtype: Literal["success"]
    response: ClaudeInitializeWire


class ClaudeControlResponseWire(AcpWireModel):
    response: ClaudeInitializedWire


class JsonRpcFaultWire(AcpWireModel):
    message: str = ""


class JsonRpcResultWire(AcpWireModel):
    result: dict[str, JsonValue]

    def returned(self, method: str) -> dict[str, JsonValue]:
        return self.result


class JsonRpcErrorWire(AcpWireModel):
    error: JsonRpcFaultWire

    def returned(self, method: str) -> dict[str, JsonValue]:
        raise ModelListingFailed(f"{method} failed: {self.error.message}")


JSON_RPC_ANSWER = WireModel.adapter(JsonRpcErrorWire | JsonRpcResultWire)


# ---- The child process a listing asks ----


class ChildLines:
    """A CLI started for one listing, spoken to in JSON lines over its stdio; it is stopped
    when the listing ends, whatever it answered."""

    def __init__(
        self, process: Process, stdin: StreamWriter, stdout: StreamReader, timeout: float
    ) -> None:
        self.process = process
        self.stdin = stdin
        self.stdout = stdout
        self.timeout = timeout

    @classmethod
    @asynccontextmanager
    async def started(
        cls, command: Sequence[str], cwd: Path, timeout: float
    ) -> AsyncIterator[Self]:
        try:
            process = await asyncio.create_subprocess_exec(
                *command, cwd=cwd, stdin=PIPE, stdout=PIPE, stderr=DEVNULL, limit=16 * 1024 * 1024
            )
        except OSError as error:
            raise ModelListingFailed(f"`{command[0]}` did not start: {error}") from error
        try:
            if not isinstance(process.stdin, StreamWriter) or not isinstance(
                process.stdout, StreamReader
            ):
                raise ModelListingFailed(f"`{command[0]}` started without its stdio pipes")
            yield cls(process, process.stdin, process.stdout, timeout)
        finally:
            with suppress(ProcessLookupError):
                process.kill()
            await process.wait()

    async def send(self, frame: Mapping[str, JsonValue]) -> None:
        self.stdin.write(json.dumps(frame).encode() + b"\n")
        await self.stdin.drain()

    async def frame(self) -> dict[str, JsonValue]:
        try:
            line = await asyncio.wait_for(self.stdout.readline(), self.timeout)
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
        try:
            answer = JSON_RPC_ANSWER.validate_python(await self.answer("id", request))
        except ValidationError as error:
            raise ModelListingFailed(
                f"answered {method} in a shape Core cannot read: {error}"
            ) from error
        return answer.returned(method)

    async def notify(self, method: str, params: Mapping[str, JsonValue]) -> None:
        await self.send({"jsonrpc": "2.0", "method": method, "params": dict(params)})


class UnsavedListingError(LookupError):
    """No process on this bus has kept a list for this CLI, worktree and listing key."""


@dataclass(frozen=True)
class KeptListing:
    """A saved listing's file: the list and the listing key it followed."""

    key: str
    listing: ModelListing


@dataclass(frozen=True)
class SavedListing:
    """The list one CLI last gave for one worktree, kept under the bus root with the listing
    key it followed (`Harness.listing_key`), so every process serving this bus reads it: the
    connector, each UI's observation, a one-shot command-line read and the worker. A list is
    read only while its key still holds; a changed key, a fresh read or a file this version
    cannot read asks the CLI again and writes over it."""

    path: Path
    key: str

    @classmethod
    def of(cls, root: Path, harness: type, worktree: Path, key: tuple[object, ...]) -> SavedListing:
        place = hashlib.sha256(repr((harness, worktree)).encode()).hexdigest()[:24]
        return cls(root / "model-listings" / f"{place}.json", repr(key))

    def read(self) -> ModelListing:
        try:
            kept = FieldCodec.decode(KeptListing, json.loads(self.path.read_text()))
        except (OSError, ValueError, TypeError) as error:
            raise UnsavedListingError(self.path) from error
        if kept.key != self.key:
            raise UnsavedListingError(self.path)
        return kept.listing

    def write(self, listing: ModelListing) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        staged = self.path.with_name(f".{self.path.name}.{os.getpid()}.{threading.get_ident()}")
        staged.write_text(json.dumps(FieldCodec.encode(KeptListing(self.key, listing))))
        os.replace(staged, self.path)


# ---- How each CLI is asked: one mechanism per protocol, inherited by its harness ----


class ModelListingMechanism(ABC):
    """How a harness's CLI is asked for its models. The harness supplies its executable and
    turns each reported model into a pick (``catalog_model``)."""

    executable: ClassVar[str]
    # How long a CLI may take to answer before its listing is given up.
    listing_timeout: ClassVar[float] = 30.0

    @classmethod
    @abstractmethod
    def catalog_model(
        cls, model: CliModelId, name: str, description: str, options: tuple[ModelOption, ...]
    ) -> CatalogModel: ...

    @classmethod
    @abstractmethod
    async def reported_models(
        cls, models: NativeModels, worktree: Path
    ) -> tuple[CatalogModel, ...]:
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
    async def reported_models(
        cls, models: NativeModels, worktree: Path
    ) -> tuple[CatalogModel, ...]:
        async with JsonRpcChild.started(
            (cls.executable, *cls.acp_arguments), worktree, cls.listing_timeout
        ) as agent:
            await agent.call("initialize", {"protocolVersion": 1, "clientCapabilities": {}})
            session = cls.decoded(
                AcpSessionModelsWire,
                await agent.call("session/new", {"cwd": str(worktree), "mcpServers": []}),
            )
        options = session.model_options()
        return tuple(
            cls.catalog_model(
                FieldCodec.decode(CliModelId, choice.editor_value),
                choice.name,
                choice.description or "",
                options,
            )
            for choice in session.model_choices()
        )


class CodexModelListing(ModelListingMechanism):
    """Codex's app-server answers ``model/list`` with each model's reasoning levels and
    service tiers; listing starts no thread."""

    @classmethod
    async def reported_models(
        cls, models: NativeModels, worktree: Path
    ) -> tuple[CatalogModel, ...]:
        listed: list[CodexModelWire] = []
        async with JsonRpcChild.started(
            (cls.executable, "app-server"), worktree, cls.listing_timeout
        ) as server:
            await server.call(
                "initialize",
                {"clientInfo": {"name": "agent-comms", "version": "0"}, "capabilities": {}},
            )
            await server.notify("initialized", {})
            cursor: dict[str, JsonValue] = {}
            while True:
                page = cls.decoded(CodexModelPageWire, await server.call("model/list", cursor))
                listed.extend(page.data)
                if not page.next_cursor:
                    break
                cursor = {"cursor": page.next_cursor}
        return tuple(
            cls.catalog_model(
                model.id, model.display_name or model.id, model.description, model.options()
            )
            for model in listed
            if not model.hidden
        )


class ClaudeCodeModelListing(ModelListingMechanism):
    """Claude Code answers its ``initialize`` control request with the models its account
    offers. It starts with no settings, so no hook or MCP server runs, and no user message
    is ever sent."""

    listing_arguments: ClassVar[tuple[str, ...]] = (
        "-p",
        "--input-format",
        "stream-json",
        "--output-format",
        "stream-json",
        "--verbose",
        "--setting-sources",
        "",
        "--strict-mcp-config",
        "--no-session-persistence",
    )

    @classmethod
    async def reported_models(
        cls, models: NativeModels, worktree: Path
    ) -> tuple[CatalogModel, ...]:
        request = ClaudeControlRequestWire()
        async with ChildLines.started(
            (cls.executable, *cls.listing_arguments), worktree, cls.listing_timeout
        ) as claude:
            await claude.send(request.model_dump(mode="json", by_alias=True))
            # The only control request in flight is this one, so the first answer is its.
            frame = await claude.answer("type", "control_response")
        initialized = cls.decoded(ClaudeControlResponseWire, frame).response.response
        return tuple(
            cls.catalog_model(model.value, model.display_name or model.value, model.description, ())
            for model in initialized.models
        )
