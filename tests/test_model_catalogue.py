"""The model catalogue: every installed CLI asked for its own models, grouped by CLI, each
model with the options a pick on it carries, configured on the agent-settings scope chain;
a pick on another CLI's model applies through Core's one model pick and forks as any pick
across providers does."""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

from agent_comms.installer.harness_install import (
    AntigravityHarness,
    CodexHarness,
    InstalledHarness,
    OpenCodeHarness,
)
from agent_comms.installer.model_listing import CliModels, ListingModels, UnlistedModels
from agent_comms.projects.checkouts import Checkout
from agent_comms.registry.agent_settings import AgentSettings
from agent_comms.registry.agent_settings_wire import GlobalSettingsScope, ProjectSettingsScope
from agent_comms.registry.setting_roles import ModelSetting
from agent_comms.registry.thread_model import DeclaredModel
from agent_comms.registry.thread_status import StoppedThreadStatus
from agent_comms.registry.threads import NativeThread
from agent_comms.transport.served_tools.served import ServedRequest, invoke_tool
from agent_comms.transport.tool_caller import HumanCaller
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
    monkeypatch.setenv("AGENT_COMMS_AGENT_MODELS", "anthropic/claude-opus-4-6,openai-codex/old-sol")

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
    assert {name: cli.listing for name, cli in read().items()}["OpenCode"] == ListingModels()
    option = comms.configuration_catalogs.catalog_for(ModelSetting)
    for (harness, _key), listing in tuple(option.listings.items()):
        if harness in (AntigravityHarness, CodexHarness):
            listing.result(timeout=10)
    answered = read()
    assert answered["OpenCode"].listing == ListingModels()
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
            ("Terra 1", "openai-codex/terra-1", [reasoning_codex, tier]),
            ("Sol 2", "openai-codex/sol-2", [reasoning_codex, tier]),
        ],
        "OpenCode": [],
    }
    assert catalogue["OpenCode"].listing == UnlistedModels("gave no answer within 3s")

    # The pick a picker sends for Antigravity's Gem B at its reasoning option: Core's one pick,
    # which forks a thread on another provider, carrying the option.
    forked = invoke_tool(
        comms,
        "comms_model",
        {"thread": "architect", "model": "antigravity/gem-b", "thinking_level": "low"},
        caller=HumanCaller(),
    )
    assert forked["forked_from"] == "architect"
    child = comms.registry.require(forked["thread"])
    assert child.model == DeclaredModel("antigravity/gem-b")
    assert child.thinking_level.declared_name == "low"
    assert comms.registry.require("architect").model == DeclaredModel("anthropic/claude-opus-4-6")
