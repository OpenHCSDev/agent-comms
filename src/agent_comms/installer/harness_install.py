"""The coding harnesses on this machine: what `agent-comms install` writes for each, and the
models each one runs.

Each harness declares where it reads skills and what it needs to reach the bus;
runtime publication links and configures it, and install registers its bus threads.
Each harness also lists its models by asking its CLI (`model_listing`), and turns each
listed model into the pick Core applies (``catalog_model``).
"""

from __future__ import annotations

import json
import os
import pkgutil
import shutil
import subprocess
import sys
import tempfile
from abc import abstractmethod
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, replace
from importlib import import_module
from importlib.metadata import EntryPoints, entry_points
from importlib.resources import files
from pathlib import Path
from typing import cast, ClassVar, Self

from metaclass_registry.declared_family import DeclaredFamily
from pydantic import JsonValue

import agent_comms.cli_bridges
import agent_comms_hooks
from agent_comms.errors import RelationViolationError
from agent_comms.execution.child_process import Platform, ResidentManager
from agent_comms.registry.model_access import ModelPickAccess
from agent_comms.execution.launch_runtime import LaunchRuntime
from agent_comms.execution.provider_account import (
    AntigravityAccountStorage,
    ClaudeCodeAccountStorage,
    CodexAccountStorage,
    OpenCodeAccountStorage,
    PiAccountStorage,
    ProviderAccount,
    ProviderAccountStorage,
)
from agent_comms.execution.native_arguments import (
    AntigravityProvider,
    ModelProvider,
    OpenAICodexProvider,
    SelectedModel,
)
from agent_comms.host_services import SystemdUserService
from agent_comms.host_services.codex_inbox import CodexInboxService
from agent_comms.installer import session_environment
from agent_comms.installer.cli_model_settings import (
    AntigravityModelSettings,
    ClaudeCodeModelSettings,
    CliModelSettings,
    CodexModelSettings,
    OpenCodeModelSettings,
)
from agent_comms.installer.model_listing import (
    AcpModelListing,
    CatalogModel,
    ChildLines,
    ClaudeControlRequestWire,
    ClaudeControlResponseWire,
    CliModelId,
    CliModels,
    CodexModelPageWire,
    CodexModelWire,
    JsonRpcChild,
    ListedModels,
    ModelListing,
    ModelListingFailed,
    ModelListingMechanism,
    ModelOption,
    NativeModels,
    UnlistedModels,
)
from agent_comms.nominal.field_codec import ScratchName
from agent_comms_hooks import ClaudeHookProgram, HookFamily
from agent_comms_hooks.antigravity import (
    ANTIGRAVITY_HOOK_NAME,
)
from agent_comms_hooks.antigravity import (
    hook_entry as antigravity_hook_entry,
)


def replace_link(link: Path, target: Path) -> None:
    """Point `link` at `target` atomically; a regular file there is someone's own and is refused."""
    if link.exists() and not link.is_symlink():
        raise FileExistsError(f"Install cannot replace a regular file: {link}")
    link.parent.mkdir(parents=True, exist_ok=True)
    temporary = link.with_name(f".{link.name}.{ScratchName.mint()}")
    temporary.symlink_to(target)
    try:
        os.replace(temporary, link)
        Platform.current().sync_directory(link.parent)
    finally:
        temporary.unlink(missing_ok=True)


def json_config(path: Path) -> dict:
    """A harness's config file decoded once; an empty file holds no settings, while non-empty
    invalid JSON is refused by name and left untouched."""
    if not path.exists():
        return {}
    raw = path.read_text()
    if not raw.strip():
        return {}
    try:
        document = json.loads(raw)
    except json.JSONDecodeError as error:
        raise ValueError(f"{path} isn't valid JSON ({error}): fix or move it; nothing changed") from error
    if not isinstance(document, dict):
        raise ValueError(f"{path} isn't a JSON object: fix or move it; nothing changed")
    return document


def merge_json(path: Path, merge) -> None:
    """Rewrite a harness's JSON config through its owner, keeping unrelated settings."""
    document = json_config(path)
    merge(document)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document, indent=2) + "\n")


@dataclass(frozen=True)
class Harness(DeclaredFamily, ModelListingMechanism, affix="Harness"):
    """A coding agent whose stored sessions a thread can be imported from; install finds, links
    and configures the ones present on this machine, and the model catalogue lists the models
    of each one installed here."""

    home: Path

    # How pickers name this harness.
    title: ClassVar[str]

    # External threads install registers for this harness; a harness that registers itself has none.
    bus_threads: ClassVar[tuple[str, ...]] = ()

    @classmethod
    def admitted_by(cls, access: ModelPickAccess) -> bool:
        """External CLI harnesses are admitted only when the selection's live bridge supports them."""
        return access.admits_live_cli(cls)

    @classmethod
    def catalog_backend(
        cls,
        default_native_backend: str,
        for_provider: Callable[[type[ModelProvider]], str],
    ) -> str:
        """Declared AgentBackend name that runs models from this harness, or '' for external CLIs."""
        del default_native_backend, for_provider
        return ""

    @classmethod
    def found(cls) -> bool:
        """Whether install finds this harness on this machine."""
        return False

    @classmethod
    @abstractmethod
    def installed(cls) -> bool:
        """Whether this harness runs on this machine, so its models are listed."""

    @classmethod
    @abstractmethod
    def listing_key(cls, models: NativeModels, worktree: Path) -> tuple[object, ...]:
        """What this harness's model list follows: a listing is read again when it changes."""

    @classmethod
    async def listed(cls, models: NativeModels, worktree: Path) -> ModelListing:
        """What this harness's CLI lists now, or why it listed nothing."""
        try:
            return ListedModels(await cls.reported_models(models, worktree))
        except ModelListingFailed as failure:
            return UnlistedModels(str(failure))

    account_storage: ClassVar[type[ProviderAccountStorage]] = PiAccountStorage

    @classmethod
    def login_provider(cls) -> str:
        """The provider identifier passed to Core's `/provider-login` endpoint."""
        return cls.declared_name

    @classmethod
    def list_accounts(cls) -> tuple[ProviderAccount, ...]:
        """Known credential profiles for this harness/provider."""
        return cls.account_storage.list_accounts()

    @classmethod
    @abstractmethod
    def login_command(cls) -> tuple[str, ...]:
        """The program that signs in to the provider this harness's picks run on, on the bus
        host."""

    @classmethod
    def catalogued(cls, listing: ModelListing, settings: Mapping[type, object]) -> CliModels:
        """This harness in the catalogue, as ``settings`` (each settings group by its class)
        configure its picks."""
        accounts = cls.list_accounts()
        return CliModels(
            cls.title,
            listing,
            cls.login_command(),
            provider=cls.login_provider(),
            accounts=accounts,
            account_labels=cls.account_storage.account_labels(accounts),
        )

    @classmethod
    def present(cls, home: Path) -> tuple[Self, ...]:
        return tuple(member(home) for member in cls.members_with(cls) if member.found())

    @classmethod
    def retire_session(cls, session: str) -> SystemdUserService:
        """Stop the bridge delivering to ``session`` before its thread moves to native Pi."""
        raise RelationViolationError(
            f"{cls.declared_name} sessions have no declared bridge to retire; re-home refused.")

    @staticmethod
    def commands(home: Path) -> Path:
        """Where publication links every command of the installation."""
        return LaunchRuntime.commands_directory(home)

    def links(self) -> dict[Path, Path]:
        """Every packaged skill, linked where this harness looks for skills."""
        return {}

    def configure(self) -> tuple[Path, ...]:
        """Write this harness's own config in its own format; returns the files written."""
        return ()

    @classmethod
    def published_links(cls, home: Path) -> dict[Path, Path]:
        """Refresh present harnesses and retain links of previously installed harnesses."""
        available = {type(harness) for harness in cls.present(home)}
        return {
            link: target
            for member in cls.members_with(cls)
            for link, target in member(home).links().items()
            if member in available or link.is_symlink()
        }


class NativeHarness:
    """Native backends run inside Core and are always valid model-picker targets."""

    __slots__ = ()

    @classmethod
    def admitted_by(cls, access: ModelPickAccess) -> bool:
        del access
        return True


class PiHarness(NativeHarness, Harness, declared_name="pi"):
    @classmethod
    def catalog_backend(
        cls,
        default_native_backend: str,
        for_provider: Callable[[type[ModelProvider]], str],
    ) -> str:
        del for_provider
        return default_native_backend

    """agent-comms' own native Pi: its sessions are already the format every thread runs, so an
    import keeps one byte for byte. Install builds Pi as the native package and never finds,
    links or configures it as a harness. Its models are what Pi's model registry lists, less
    the providers an installed harness lists for itself (`NativeProviderHarness`)."""

    title: ClassVar[str] = "Pi"
    account_storage: ClassVar[type[ProviderAccountStorage]] = PiAccountStorage

    @classmethod
    def login_provider(cls) -> str:
        return ""

    @classmethod
    def installed(cls) -> bool:
        return True

    @classmethod
    def listing_key(cls, models: NativeModels, worktree: Path) -> tuple[object, ...]:
        listed_elsewhere = frozenset(
            member.native_provider for member in NativeProviderHarness.installed_members()
        )
        return (*models.native_listing_key(worktree), listed_elsewhere)

    @classmethod
    def login_command(cls) -> tuple[str, ...]:
        return cls.provider_login("")

    @staticmethod
    def provider_login(provider: str) -> tuple[str, ...]:
        """Pi's own sign-in, for ``provider``, or for the provider the user chooses when it is
        empty (``agent-comms-acp --login``, the command ACP clients run for Pi's login)."""
        return (str(InstalledHarness.bin("agent-comms-acp")), "--login", provider)

    @classmethod
    def catalog_model(cls, model: CliModelId, name: str, description: str,
                      options: tuple[ModelOption, ...]) -> CatalogModel:
        """Pi's model ids are already the `provider/model` a native pick spells."""
        return CatalogModel(name, str(model), description, options)

    @classmethod
    async def reported_models(
        cls, models: NativeModels, worktree: Path,
    ) -> tuple[CatalogModel, ...]:
        listed_elsewhere = {member.native_provider
                            for member in NativeProviderHarness.installed_members()}
        return tuple(
            model for model in await models.native_choices(worktree)
            if SelectedModel.decode(model.value).provider_type not in listed_elsewhere)


@dataclass(frozen=True)
class InstalledHarness(Harness):
    """A harness CLI install finds on PATH, links skills into and configures."""

    skills_dir: ClassVar[str]
    # The settings its picks are configured by, one group of the agent-settings root each.
    settings: ClassVar[type[CliModelSettings]]
    # After the executable, the command that signs this CLI in.
    login_arguments: ClassVar[tuple[str, ...]]

    @classmethod
    def login_command(cls) -> tuple[str, ...]:
        return (cls.executable, *cls.login_arguments)

    @classmethod
    def installed(cls) -> bool:
        return bool(shutil.which(cls.executable))

    @classmethod
    def found(cls) -> bool:
        return cls.installed()

    @classmethod
    def listing_key(cls, models: NativeModels, worktree: Path) -> tuple[object, ...]:
        """The installed program itself: installing or updating the CLI replaces it, and its
        model list is read again. A project can configure its CLI, so each worktree has its own."""
        program = Path(shutil.which(cls.executable) or cls.executable).resolve()
        state = program.stat()
        return (program, state.st_mtime_ns, state.st_size, worktree)

    @classmethod
    def catalogued(cls, listing: ModelListing, settings: Mapping[type, object]) -> CliModels:
        """Each option starts on the value this harness's settings group prefers, and the
        group's preferred model is listed first."""
        group = cast(CliModelSettings, settings[cls.settings])
        first = tuple(cls.catalog_model(model, model, "", ()).value
                      for model in group.preferred_models)
        return replace(
            super().catalogued(listing.preferred_by(group, first), settings),
            active_account=group.account,
            account_setting_path=f"{cls.declared_name}.account",
        )

    @staticmethod
    def bin(name: str) -> Path:
        return Path(sys.executable).parent / name

    def installed_command(self, name: str) -> str:
        """A command published into this home's bin directory, falling back to PATH."""
        installed = self.commands(self.home) / name
        if installed.exists():
            return str(installed)
        return shutil.which(name) or str(installed)

    @classmethod
    def skill_directories(cls, home: Path) -> tuple[Path, ...]:
        """Installed or already configured clients receive independently published skills."""
        return tuple(
            directory
            for member in cls.members_with(cls)
            for directory in (home / member.skills_dir,)
            if member.found() or directory.is_dir()
        )

    def links(self) -> dict[Path, Path]:
        skill_roots = (Path(str(files(agent_comms) / "skills")),)
        return {
            self.home / self.skills_dir / skill.name: skill
            for root in skill_roots
            if root.is_dir()
            for skill in root.iterdir()
            if skill.is_dir()
        }

    @abstractmethod
    def configure(self) -> tuple[Path, ...]: ...


class ConnectorClientHarness(InstalledHarness):
    """A harness whose MCP client can reach the connector as its bus threads."""

    nra_mcp_server: ClassVar[str] = "nra"
    nra_mcp_command: ClassVar[str] = "nra-mcp"

    @property
    @abstractmethod
    def mcp_config(self) -> Path: ...

    def nra_mcp_entry(self) -> dict[str, object]:
        return {"command": self.installed_command(self.nra_mcp_command)}

    def register_nra_mcp(self) -> Path:
        """Register the warm `nra-mcp` stdio server beside `comms` in this harness's MCP config."""
        entry = self.nra_mcp_entry()

        def add_nra(document: dict) -> None:
            servers = document.setdefault("mcpServers", {})
            servers[self.nra_mcp_server] = entry

        merge_json(self.mcp_config, add_nra)
        return self.mcp_config

    @abstractmethod
    def connector_registered(self) -> bool: ...

    @abstractmethod
    def register_connector(self, url: str, token: str) -> None: ...


class NativeProviderHarness(NativeHarness, InstalledHarness):
    @classmethod
    def catalog_backend(
        cls,
        default_native_backend: str,
        for_provider: Callable[[type[ModelProvider]], str],
    ) -> str:
        del default_native_backend
        return for_provider(cls.native_provider)

    """A harness whose models a native provider runs: a pick on one is that provider's
    `provider/model`, which Core applies as any native pick, forking a thread on another
    provider, and the thread runs on the backend declared for the provider
    (`AgentBackend.for_provider`): Pi for `openai-codex`, the `agy acp` backend for
    `antigravity`. A further native backend is one more member here, with its provider and
    its listing mechanism. Pi's own listing leaves the provider to this harness."""

    native_provider: ClassVar[type[ModelProvider]]

    @classmethod
    def installed_members(cls) -> tuple[type[NativeProviderHarness], ...]:
        return tuple(member for member in cls.members_with(cls) if member.installed())

    @classmethod
    def catalog_model(cls, model: CliModelId, name: str, description: str,
                      options: tuple[ModelOption, ...]) -> CatalogModel:
        return CatalogModel(name, cls.native_provider.qualified(str(model)), description, options)


class TmuxStartedHarness(InstalledHarness):
    """A harness the owner's model pick starts: a detached tmux session named for its thread,
    in the thread's worktree. Only the owner's pick starts one, because a session spends the
    owner's usage; a decode, a probe or a restart never does."""

    # Between the harness's name and its model in a pick (`HarnessSelection`).
    pick_separator: ClassVar[str] = ":"

    # The tmux command its sessions run under; a test points it at a private server.
    tmux: ClassVar[tuple[str, ...]] = ("tmux",)

    # What a session needs from its picker: where its programs, configuration and bus are.
    # Nothing else crosses: the picker is an owner or a client, whose thread, sockets and
    # credentials are its own.
    session_variables: ClassVar[tuple[str, ...]] = (
        "PATH", "HOME", "USER", "LOGNAME", "LANG", "LC_ALL", "XDG_CONFIG_HOME", "XDG_DATA_HOME",
        "XDG_STATE_HOME", "XDG_CACHE_HOME", "XDG_RUNTIME_DIR", "AGENT_COMMS_ROOT",
    )

    @classmethod
    def pick_text(cls, model: str) -> str:
        return f"{cls.declared_name}{cls.pick_separator}{model}"

    @classmethod
    def catalog_model(cls, model: CliModelId, name: str, description: str,
                      options: tuple[ModelOption, ...]) -> CatalogModel:
        """A pick on a started harness carries no options: the CLI picks its own reasoning
        level and service tier (`NextTurnConfiguration.require_cli_inbox`)."""
        return CatalogModel(name, cls.pick_text(model), description)

    @classmethod
    @abstractmethod
    def launch(cls, thread: str, model: str) -> tuple[str, ...]:
        """The command a session for ``thread`` runs on ``model``."""

    @staticmethod
    def session(thread: str) -> str:
        return f"comms-{thread}"

    @classmethod
    def target(cls, thread: str) -> str:
        """``thread``'s session and no other: a bare tmux target matches by prefix, so
        `comms-a` would find `comms-ab`."""
        return f"={cls.session(thread)}"

    @classmethod
    def require_startable(cls) -> None:
        """Refuse, before a pick changes anything, a start this machine cannot make."""
        program = cls.launch("thread", "model")[0]
        if not shutil.which(cls.tmux[0]):
            raise RelationViolationError(f"Starting {cls.title} from the picker needs tmux on the bus host.")
        if not shutil.which(program):
            raise RelationViolationError(f"{program} is missing; reinstall agent-comms.")
        if not cls.installed():
            raise RelationViolationError(
                f"{cls.title} (`{cls.executable}`) is not on the bus host's PATH, so a started "
                "session would exit at once; install it or add it to the agent-comms service's PATH.")

    @classmethod
    def running(cls, thread: str) -> bool:
        return bool(shutil.which(cls.tmux[0])) and subprocess.run(
            (*cls.tmux, "has-session", "-t", cls.target(thread)), capture_output=True).returncode == 0

    @classmethod
    def runs_process(cls, thread: str, pid: int) -> bool:
        """Whether process ``pid`` runs in ``thread``'s tmux session: one of its panes, or a
        child of one, as a harness installed behind a wrapper that does not exec is. Which of
        those processes is the thread's is the reader's to decide (``takes_session``)."""
        panes = subprocess.run((*cls.tmux, "list-panes", "-s", "-t", cls.target(thread), "-F", "#{pane_pid}"),
                               capture_output=True, text=True)
        return not panes.returncode and not set(panes.stdout.split()).isdisjoint(map(str, cls.lineage(pid)))

    @staticmethod
    def lineage(pid: int) -> Iterator[int]:
        """``pid`` and each of its parents, as /proc on the bus host shows them."""
        while pid > 1:
            yield pid
            try:
                stat = Path(f"/proc/{pid}/stat").read_text()
            except FileNotFoundError:
                return
            pid = int(stat.rpartition(")")[2].split()[1])

    @classmethod
    def environment(cls) -> dict[str, str]:
        """The picker's values of the variables a session runs with. The installation's commands
        are on its PATH whatever the picker's is: a service's own PATH lacks them, and then the
        harness's bridge, which its plugin starts by name, never starts."""
        picked = {name: os.environ[name] for name in cls.session_variables if name in os.environ}
        return {**picked, "PATH": LaunchRuntime.service_path()}

    @classmethod
    def environment_file(cls) -> Path:
        """`environment`, in a file only this user can read; the session reads and deletes it
        (`session_environment`). A name the picker lacks is absent there too, so the tmux
        server's value cannot stand in for it."""
        descriptor, path = tempfile.mkstemp(prefix="comms-session-", suffix=".json")
        with os.fdopen(descriptor, "w") as declared:
            json.dump(cls.environment(), declared)
        return Path(path)

    @classmethod
    def start(cls, thread: str, model: str, worktree: Path) -> None:
        """A session already running for ``thread`` is kept: picking twice starts one."""
        cls.require_startable()
        if cls.running(thread):
            return
        declared = cls.environment_file()
        launched = subprocess.run(
            (*cls.tmux, "new-session", "-d", "-s", cls.session(thread), "-c", str(worktree),
             sys.executable, "-I", session_environment.__file__, str(declared),
             *cls.launch(thread, model)),
            capture_output=True, text=True, env=cls.environment(),
        )
        if launched.returncode:
            declared.unlink(missing_ok=True)
            raise RelationViolationError(
                f"{thread} is on {cls.title} {model}, but its session did not start "
                f"({launched.stderr.strip()}); pick it again to retry.")

    @classmethod
    def stop(cls, thread: str) -> None:
        if cls.running(thread):
            subprocess.run((*cls.tmux, "kill-session", "-t", cls.target(thread)), check=True)


_AUTH_LOGIN_ARGUMENTS: tuple[str, ...] = ("auth", "login")


@dataclass(frozen=True)
class ClaudeCodeHarness(TmuxStartedHarness, ConnectorClientHarness):
    """Claude Code reads the bus through a Monitor on `agent-comms-claude-bridge watch`;
    no config holds it."""

    executable: ClassVar[str] = "claude"
    skills_dir: ClassVar[str] = ".claude/skills"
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
    bus_threads: ClassVar[tuple[str, ...]] = ("claude-code",)
    title: ClassVar[str] = "Claude Code"
    account_storage: ClassVar[type[ProviderAccountStorage]] = ClaudeCodeAccountStorage
    settings: ClassVar[type[CliModelSettings]] = ClaudeCodeModelSettings
    login_arguments: ClassVar[tuple[str, ...]] = _AUTH_LOGIN_ARGUMENTS

    @classmethod
    def launch(cls, thread: str, model: str) -> tuple[str, ...]:
        """`claude-comms` carries the deal in its system prompt; the first prompt connects it
        to the bus as ``thread``."""
        return (str(cls.bin("claude-comms")), "--model", model, f"connect as {thread}")

    def connector_registered(self) -> bool:
        return subprocess.run(
            (self.executable, "mcp", "get", "comms"), capture_output=True,
        ).returncode == 0

    def register_connector(self, url: str, token: str) -> None:
        if self.connector_registered():
            subprocess.run(
                (self.executable, "mcp", "remove", "--scope", "user", "comms"), check=True,
            )
        subprocess.run(
            (self.executable, "mcp", "add-json", "--scope", "user", "comms", json.dumps({
                "type": "http", "url": url,
                "headers": {"Authorization": f"Bearer {token}"},
            })),
            check=True,
        )

    @staticmethod
    def hook_programs() -> tuple[type[ClaudeHookProgram], ...]:
        """Discover installation declarations here, never inside a running hook."""
        for module in pkgutil.iter_modules(agent_comms_hooks.__path__):
            import_module(f"{agent_comms_hooks.__name__}.{module.name}")
        return tuple(
            installed
            for program in ClaudeHookProgram.descendants()
            if not program.__abstractmethods__
            for installed in program.installation_members()
        )

    @staticmethod
    def command(program: type[ClaudeHookProgram], scripts: EntryPoints) -> str:
        """Installed metadata owns the shell command, not the program's RPC identity."""
        (name,) = {point.name for point in scripts if point.value == program.entrypoint()}
        return name

    @property
    def mcp_config(self) -> Path:
        return self.home / ".claude.json"

    def nra_mcp_entry(self) -> dict[str, object]:
        return {"type": "stdio", **super().nra_mcp_entry(), "args": []}

    def configure(self) -> tuple[Path, ...]:
        settings = self.home / ".claude/settings.json"
        scripts = entry_points(group="console_scripts")
        programs = self.hook_programs()
        installed_hooks = tuple(program.hook(self.command(program, scripts)) for program in programs)
        stopped = HookFamily.stopped(self.home)
        running = tuple(program for program in programs if program.family not in stopped)

        def reconcile_hooks(document: dict) -> None:
            events = document.setdefault("hooks", {})
            for event, entries in events.items():
                events[event] = [
                    entry for entry in entries
                    if not ClaudeHookProgram.owns_entry(entry, installed_hooks)
                ]
            for program in running:
                for event in program.events:
                    events.setdefault(event, []).append(program.entry(self.command(program, scripts)))

        merge_json(settings, reconcile_hooks)
        return (settings, self.register_nra_mcp())


@dataclass(frozen=True)
class AntigravityHarness(AcpModelListing, NativeProviderHarness, ConnectorClientHarness,
                         declared_name="antigravity"):
    """Antigravity CLI (`agy`) connects to the local MCP connector through
    `~/.gemini/config/mcp_config.json` and writes JSONL session transcripts under
    `~/.gemini/antigravity-cli/brain/<conversation_id>/.system_generated/logs/transcript.jsonl`."""

    executable: ClassVar[str] = "agy"
    skills_dir: ClassVar[str] = ".gemini/config/skills"
    bus_threads: ClassVar[tuple[str, ...]] = ("antigravity",)
    title: ClassVar[str] = "Antigravity"
    account_storage: ClassVar[type[ProviderAccountStorage]] = AntigravityAccountStorage
    settings: ClassVar[type[CliModelSettings]] = AntigravityModelSettings
    native_provider: ClassVar[type[ModelProvider]] = AntigravityProvider
    acp_arguments: ClassVar[tuple[str, ...]] = ("acp", "--disable-telemetry")
    login_arguments: ClassVar[tuple[str, ...]] = ("acp", "--login")

    @property
    def mcp_config(self) -> Path:
        return self.home / ".gemini/config/mcp_config.json"

    @property
    def hooks_config(self) -> Path:
        return self.home / ".gemini/config/hooks.json"

    def connector_registered(self) -> bool:
        if not self.mcp_config.is_file():
            return False
        try:
            document = json.loads(self.mcp_config.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return False
        servers = document.get("mcpServers")
        return isinstance(servers, dict) and "comms" in servers

    def register_connector(self, url: str, token: str) -> None:
        def add_comms(document: dict) -> None:
            servers = document.setdefault("mcpServers", {})
            servers["comms"] = {
                "url": url,
                "headers": {"Authorization": f"Bearer {token}"},
            }

        merge_json(self.mcp_config, add_comms)

    def configure(self) -> tuple[Path, ...]:
        command = self.installed_command("agent-comms-antigravity-hook")

        def reconcile_hooks(document: dict) -> None:
            document[ANTIGRAVITY_HOOK_NAME] = antigravity_hook_entry(command)

        merge_json(self.hooks_config, reconcile_hooks)
        return (self.hooks_config, self.register_nra_mcp())


@dataclass(frozen=True)
class CodexHarness(NativeProviderHarness):
    """Codex is pushed to by a user service; the user starts it after binding a conversation.
    Core starts no Codex session, so a pick on a model Codex lists runs on native Pi's
    `openai-codex` provider, the same models over the same backend."""

    executable: ClassVar[str] = "codex"

    @classmethod
    async def _app_server_models(cls, worktree: Path) -> tuple[CatalogModel, ...]:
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
    skills_dir: ClassVar[str] = ".codex/skills"
    title: ClassVar[str] = "Codex"
    account_storage: ClassVar[type[ProviderAccountStorage]] = CodexAccountStorage
    settings: ClassVar[type[CliModelSettings]] = CodexModelSettings
    native_provider: ClassVar[type[ModelProvider]] = OpenAICodexProvider

    @classmethod
    def listing_key(cls, models: NativeModels, worktree: Path) -> tuple[object, ...]:
        return (*super().listing_key(models, worktree), *models.native_listing_key(worktree))

    @classmethod
    async def reported_models(
        cls, models: NativeModels, worktree: Path,
    ) -> tuple[CatalogModel, ...]:
        """Pi owns runnable models and effort; Codex reports optional plan service tiers."""
        native = tuple(
            model for model in await models.native_choices(worktree)
            if SelectedModel.decode(model.value).provider_type is cls.native_provider)
        try:
            reported = {model.value: model for model in await cls._app_server_models(worktree)}
        except ModelListingFailed as failure:
            return tuple(replace(model, description=(
                f"{model.description}; service-tier listing unavailable: {failure}")) for model in native)
        return tuple(
            replace(model, options=(*model.options, *(
                extra for option in reported[model.value].options
                for extra in option.reported_with_native())))
            if model.value in reported else model
            for model in native)

    @classmethod
    def login_command(cls) -> tuple[str, ...]:
        """A pick runs on Pi's `openai-codex` provider, so it needs Pi signed in to it."""
        return PiHarness.provider_login(cls.native_provider.declared_name)

    def register_nra_mcp(self) -> Path:
        """Ensure `[mcp_servers.nra]` points to `nra-mcp` in `~/.codex/config.toml`."""
        config_path = self.home / ".codex" / "config.toml"
        config_path.parent.mkdir(parents=True, exist_ok=True)
        existing = config_path.read_text(encoding="utf-8") if config_path.exists() else ""
        if "[mcp_servers.nra]" not in existing:
            cmd = self.installed_command(ConnectorClientHarness.nra_mcp_command)
            block = f'\n[mcp_servers.nra]\ncommand = "{cmd}"\n'
            config_path.write_text(existing.rstrip() + "\n" + block, encoding="utf-8")
        return config_path

    def configure(self) -> tuple[Path, ...]:
        ResidentManager.current().install(CodexInboxService, home=self.home)
        return (CodexInboxService.unit_file(self.home), self.register_nra_mcp())

    @classmethod
    def retire_session(cls, session: str) -> CodexInboxService:
        if not session:
            raise RelationViolationError("Codex reported no session id; cannot retire its inbox.")
        inbox = CodexInboxService(session)
        inbox.retire()
        return inbox


@dataclass(frozen=True)
class OpenCodeHarness(AcpModelListing, TmuxStartedHarness, declared_name="opencode"):
    """OpenCode loads the TUI plugin, which attaches its session to the bus itself;
    run `opencode-comms`."""

    executable: ClassVar[str] = "opencode"
    skills_dir: ClassVar[str] = ".config/opencode/skills"
    title: ClassVar[str] = "OpenCode"
    account_storage: ClassVar[type[ProviderAccountStorage]] = OpenCodeAccountStorage
    settings: ClassVar[type[CliModelSettings]] = OpenCodeModelSettings
    login_arguments: ClassVar[tuple[str, ...]] = _AUTH_LOGIN_ARGUMENTS

    @classmethod
    def launch(cls, thread: str, model: str) -> tuple[str, ...]:
        """The first prompt only opens a session, which the plugin's bridge attaches to
        ``thread`` because it runs in ``thread``'s tmux session (``AttachedBinding``). The
        bridge does the connecting, so the prompt asks the model to do nothing: told to
        connect, a model runs `agent-comms` itself and sends the bus's state to its provider."""
        return (str(cls.bin("opencode-comms")), "--model", model, "--prompt",
                f"You are bus thread {thread}. Its messages will arrive here; until one does, "
                "there is nothing to do and no command to run.")

    @property
    def plugin(self) -> Path:
        return self.home / ".local/share/agent-comms/opencode_tui.ts"

    def links(self) -> dict[Path, Path]:
        return super().links() | {
            self.plugin: Path(str(files(agent_comms.cli_bridges) / "opencode_tui.ts"))
        }

    def configure(self) -> tuple[Path, ...]:
        tui = self.home / ".config/opencode/tui.json"
        url = self.plugin.as_uri()

        def add_plugin(document: dict) -> None:
            plugins = document.setdefault("plugin", [])
            if url not in plugins:
                plugins.append(url)

        merge_json(tui, add_plugin)
        return (tui,)
