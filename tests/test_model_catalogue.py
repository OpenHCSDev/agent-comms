"""The model catalogue: every installed CLI asked for its own models, grouped by CLI, each
model with the options a pick on it carries, configured on the agent-settings scope chain;
a pick on another CLI's model applies through Core's one model pick and forks as any pick
across providers does."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path

from python_introspect.nominal.field_codec import FieldCodec

import agent_comms
from agent_comms.comms import wire
from agent_comms.execution.config_options import MODEL_LISTINGS
from agent_comms.installer.harness_install import (
    AntigravityHarness,
    CodexHarness,
    InstalledHarness,
    OpenCodeHarness,
)
from agent_comms.installer.model_listing import CliModels, ListingModels, UnlistedModels
from agent_comms.projects.checkouts import Checkout
from agent_comms.registry.agent_settings import AgentSettings
from agent_comms.registry.agent_settings_wire import (
    GlobalSettingsScope,
    ModelSetting,
    ProjectSettingsScope,
)
from agent_comms.registry.thread_model import DeclaredModel
from agent_comms.registry.thread_status import StoppedThreadStatus
from agent_comms.registry.threads import NativeThread
from agent_comms.transport.tool_caller import HumanCaller
from agent_comms.transport.tool_invocation import invoke_tool
from agent_comms.transport.tool_request import ServedRequest
from agent_comms.transport.tools.model_tools import CommsModelCatalogTool
from conftest import installed_comms

# A minimal ACP agent: `session/new` answers its models and its session options, as `agy acp`
# does; it records each session it opens, and nothing ever prompts one.
ACP_AGENT = """
import json, sys
answers = {
    "initialize": {"protocolVersion": 1, "agentCapabilities": {}},
    "session/new": {
        "sessionId": "listing",
        "models": {"availableModels": [{"modelId": "gem-a-high", "name": "Gem A (High)"}],
                   "currentModelId": "gem-a-high"},
        "configOptions": [
            {"id": "model", "category": "model", "type": "select", "currentValue": "gem-a",
             "options": [{"value": "gem-a", "name": "Gem A"}, {"value": "gem-b", "name": "Gem B"}]},
            {"id": "thought_level", "category": "thought_level", "type": "select",
             "currentValue": "high",
             "options": [{"value": "low", "name": "Low"}, {"value": "high", "name": "High"},
                         {"value": "unheard-of", "name": "Unheard of"}]},
            {"id": "mode", "category": "mode", "type": "select", "currentValue": "default",
             "options": [{"value": "default", "name": "Default"}]},
        ],
    },
}
for line in sys.stdin:
    request = json.loads(line)
    if request.get("method") == "session/prompt":
        raise SystemExit("listing prompted a session")
    if "id" in request:
        print(json.dumps({"jsonrpc": "2.0", "id": request["id"],
                          "result": answers[request["method"]]}), flush=True)
"""

# The Codex app-server's own listing: `model/list`, one page, a hidden model left out.
CODEX_APP_SERVER = """
import json, sys
model = lambda id, name, hidden=False: {
    "id": id, "model": id, "displayName": name, "description": name + " model", "hidden": hidden,
    "supportedReasoningEfforts": [{"reasoningEffort": "low"}, {"reasoningEffort": "high"},
                                  {"reasoningEffort": "ultra"}],
    "defaultReasoningEffort": "low",
    "serviceTiers": [{"id": "priority", "name": "Fast"}], "defaultServiceTier": None}
answers = {
    "initialize": {"userAgent": "fake"},
    "model/list": {"data": [model("sol-2", "Sol 2"), model("terra-1", "Terra 1"),
                            model("secret", "Secret", hidden=True)], "nextCursor": None},
}
for line in sys.stdin:
    request = json.loads(line)
    if "id" in request:
        print(json.dumps({"id": request["id"], "result": answers[request["method"]]}), flush=True)
"""


def install_cli(bin_dir: Path, name: str, program: str) -> None:
    script = bin_dir / name
    script.write_text(f"#!{sys.executable}\n{program}")
    script.chmod(0o755)


def summary(instances: tuple[CliModels, ...]) -> dict[str, object]:
    """Each CLI's models as a picker shows them: name, pick, and each option's values and the
    value it starts on."""
    return {
        cli.name: [
            (
                model.name,
                model.value,
                [
                    (
                        type(option).__name__,
                        [choice.value for choice in option.choices],
                        option.default,
                    )
                    for option in model.options
                ],
            )
            for model in cli.listing.offered()
        ]
        for cli in instances
    }


def test_the_catalogue_lists_each_installed_cli_by_its_own_listing_and_a_pick_on_another_forks(
    tmp_path: Path,
    monkeypatch,
) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    install_cli(bin_dir, "agy", ACP_AGENT)
    install_cli(bin_dir, "codex", CODEX_APP_SERVER)
    install_cli(bin_dir, "opencode", "import time\ntime.sleep(30)\n")
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    # Only these three are installed: the host's own CLIs stay out of the test.
    monkeypatch.setattr(
        InstalledHarness,
        "installed",
        classmethod(lambda cls: cls in (AntigravityHarness, CodexHarness, OpenCodeHarness)),
    )
    monkeypatch.setattr(OpenCodeHarness, "listing_timeout", 3.0)
    # Native Pi's registry: its openai-codex models are Codex's to list while Codex is installed.
    monkeypatch.setenv("AGENT_COMMS_AGENT_MODELS", "anthropic/claude-opus-4-6,openai-codex/terra-1,openai-codex/sol-2")

    comms = installed_comms(tmp_path / "wire")
    project = tmp_path / "alpha"
    project.mkdir()
    comms.registry.declare(
        NativeThread(
            "architect",
            frozenset({"comms"}),
            Checkout(project),
            model=DeclaredModel("anthropic/claude-opus-4-6"),
        ),
        StoppedThreadStatus(),
    )
    settings = AgentSettings.at(comms.root)
    settings.update_scope(GlobalSettingsScope(), {"codex.reasoning": "high"})
    settings.update_scope(
        ProjectSettingsScope("alpha"),
        {"codex.preferred_models": ["terra-1"], "codex.service_tier": "priority"},
    )

    from agent_comms.comms import Comms

    def read() -> dict[str, CliModels]:
        # Each connector HTTP read opens a fresh Comms wire; the listings cache must outlive it.
        catalogue = ServedRequest.serving(
            CommsModelCatalogTool(thread="architect")
        ).apply_without_thread(Comms(comms.route), HumanCaller())
        return {cli.name: cli for cli in catalogue.instances}

    # A read never waits on a CLI: each one still answering reads as listing.
    assert "OpenCode" not in read()  # External CLIs are not cross-backend picks for native threads (#5635)
    option = comms.configuration_catalogs.catalog_for(ModelSetting)
    for harness, listing in option.listings_for(comms.threads.running_selection("architect")):
        if harness in (AntigravityHarness, CodexHarness):
            listing.result(timeout=10)
    answered = read()
    assert answered["Codex"].listing.offered()
    # Once every CLI has answered (or given up), the catalogue holds them all.
    asyncio.run(option.choices(comms.threads.running_selection("architect")))
    catalogue = read()

    reasoning_ag = ("ReasoningOption", ["low", "high"], "high")
    # Codex's own default is low; Codex's reasoning level (global) says high.
    reasoning_codex = ("ReasoningOption", ["low", "high"], "high")
    tier = ("ServiceTierOption", ["standard", "priority"], "priority")
    assert summary(tuple(catalogue.values())) == {
        "Pi": [("anthropic/claude-opus-4-6", "anthropic/claude-opus-4-6", [])],
        "Antigravity": [
            ("Gem A", "antigravity/gem-a", [reasoning_ag]),
            ("Gem B", "antigravity/gem-b", [reasoning_ag]),
        ],
        # The project's preferred Codex model is listed first.
        "Codex": [
            ("openai-codex/terra-1", "openai-codex/terra-1", [("ServiceTierOption", ["standard", "priority"], "standard")]),
            ("openai-codex/sol-2", "openai-codex/sol-2", [("ServiceTierOption", ["standard", "priority"], "standard")]),
        ],
    }

    # The pick a picker sends for Antigravity's Gem B at its reasoning option: Core's one pick,
    # which forks a thread on another provider, carrying the option.
    forked = invoke_tool(
        comms,
        "comms_model",
        {"owner": FieldCodec.encode(comms.threads.connection("architect").owner),
         "thread": "architect", "model": "antigravity/gem-b", "thinking_level": "low"},
        caller=HumanCaller(),
    )
    assert forked["forked_from"] == "architect"
    child = comms.registry.require(forked["thread"])
    assert child.model == DeclaredModel("antigravity/gem-b")
    assert child.thinking_level.declared_name == "low"
    assert comms.registry.require("architect").model == DeclaredModel("anthropic/claude-opus-4-6")


# Each read in another interpreter: a one-shot command-line read, as `agent-comms tool` makes.
ONE_SHOT_READ = """
import json, sys
from agent_comms.comms import wire
from agent_comms.installer.harness_install import CodexHarness, InstalledHarness
from agent_comms.transport.tool_invocation import invoke_tool
from agent_comms.transport.tool_caller import HumanCaller
import os; os.environ["AGENT_COMMS_AGENT_MODELS"] = "openai-codex/sol-2,openai-codex/terra-1"
InstalledHarness.installed = classmethod(lambda cls: cls is CodexHarness)
answer = invoke_tool(wire(sys.argv[1]), "comms_model_catalog", {"thread": "architect"}, caller=HumanCaller())
print(json.dumps(answer))
"""


def test_every_read_on_the_bus_shares_a_cli_listing_whichever_comms_or_process_serves_it(
    tmp_path: Path,
    monkeypatch,
) -> None:
    """The connector serves each request on a new Comms and the command line each call in a new
    process: a CLI asked by one read is not asked again by the next, which reads its list."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    launches = tmp_path / "launches"
    install_cli(bin_dir, "codex", f"open({str(launches)!r}, 'a').write('started\\n')\n{CODEX_APP_SERVER}")
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setattr(InstalledHarness, "installed", classmethod(lambda cls: cls is CodexHarness))
    monkeypatch.setenv("AGENT_COMMS_AGENT_MODELS", "openai-codex/sol-2,openai-codex/terra-1")
    comms = installed_comms(tmp_path / "wire")
    project = tmp_path / "alpha"
    project.mkdir()
    comms.registry.declare(
        NativeThread("architect", frozenset({"comms"}), Checkout(project),
                     model=DeclaredModel("anthropic/claude-opus-4-6")),
        StoppedThreadStatus(),
    )

    def codex() -> CliModels:
        """Codex, as one request read on a Comms of its own."""
        catalogue = ServedRequest.serving(
            CommsModelCatalogTool(thread="architect")
        ).apply_without_thread(wire(comms.root), HumanCaller())
        return next(cli for cli in catalogue.instances if cli.name == "Codex")

    assert codex().listing == ListingModels()
    for (harness, _key), asked in tuple(MODEL_LISTINGS.asked.items()):
        if harness is CodexHarness:
            asked.result(timeout=10)
    assert [model.value for model in codex().listing.offered()] == [
        "openai-codex/sol-2", "openai-codex/terra-1"]
    # A one-shot read in another process reads the kept list without asking Codex.
    one_shot = subprocess.run(
        (sys.executable, "-c", ONE_SHOT_READ, str(comms.root)),
        capture_output=True, text=True, timeout=60, check=True,
        env={**os.environ, "PYTHONPATH": str(Path(agent_comms.__file__).parents[1])},
    )
    codex_cli, = (FieldCodec.decode(CliModels, cli) for cli in json.loads(one_shot.stdout)["instances"]
                  if cli["name"] == "Codex")
    assert [model.value for model in codex_cli.listing.offered()] == [
        "openai-codex/sol-2", "openai-codex/terra-1"]
    assert launches.read_text() == "started\n"


def test_thinking_config_option_reads_reasoning_choices_from_native_models(
    tmp_path: Path, native_runtime_package,
) -> None:
    """ThinkingLevelConfigOption resolves non-hardcoded provider levels from reasoning_choices
    for both UndeclaredModel (--provider/--model launch args) and DeclaredModel, coalesced once."""
    from dataclasses import dataclass

    from agent_comms.comms import resolve_comms_route
    from agent_comms.execution.config_options import (
        ConfigOptions,
        NativeModelSource,
        ThinkingLevelConfigOption,
    )
    from agent_comms.execution.process_platform import ProcessIdentity
    from agent_comms.installer.model_listing import CatalogChoice, CatalogModel, ReasoningOption
    from agent_comms.registry.thread_model import DeclaredModel
    from agent_comms.registry.threads import NativeThread
    from agent_comms.transport.owner_requests import RetainedOwnerLaunch
    from bus_record_fixture import prepare_native_comms

    calls: list[Path] = []

    @dataclass(frozen=True)
    class _FixtureModels(NativeModelSource):
        async def choices(self, owner: ConfigOptions, worktree: Path) -> list[CatalogModel]:
            del owner
            calls.append(worktree)
            return [
                CatalogModel(
                    name="Local fixture",
                    value="response-local/fixture",
                    options=tuple(
                        ReasoningOption.reported(
                            (CatalogChoice.titled("low"), CatalogChoice.titled("high")),
                            "low",
                        )
                    ),
                ),
            ]

        async def qualified(self, owner: ConfigOptions, worktree: Path) -> tuple[str, ...]:
            return tuple(c.value for c in await self.choices(owner, worktree))

    async def run() -> None:
        comms = prepare_native_comms(wire(tmp_path / "wire"))
        wt = tmp_path / "wt"
        wt.mkdir()
        launch = RetainedOwnerLaunch(
            process=ProcessIdentity.capture(os.getpid()),
            interpreter=sys.executable,
            environment={"AGENT_COMMS_AGENT_BIN": "pi", "AGENT_COMMS_AGENT_ARGS": "--provider response-local --model fixture"},
        )
        source = _FixtureModels()
        cfg = ConfigOptions(launch, resolve_comms_route(comms.root))
        cfg.models = source
        cfg.package = native_runtime_package
        option = cfg.catalog_for(ThinkingLevelConfigOption)

        inherited_thread = NativeThread("inherited-worker", frozenset(), Checkout(wt))
        declared_thread = NativeThread(
            "declared-worker", frozenset(), Checkout(wt), model=DeclaredModel("response-local/fixture"),
        )
        assert [(c.value, c.name) for c in await option.choices(inherited_thread)] == [
            ("low", "Low"), ("high", "High"),
        ]
        assert [(c.value, c.name) for c in await option.choices(declared_thread)] == [
            ("low", "Low"), ("high", "High"),
        ]
        assert len(calls) == 1

    asyncio.run(run())
