"""Each installed CLI's model defaults on the agent-settings scope chain.

A CLI's settings class is what its picks are configured by: every CLI has preferred models,
and a CLI whose picks carry a reasoning level or a service tier also inherits that
preference. A settings class that is several of these inherits each, and the MRO resolves
the diamond at `ConfigurationRecord`. A preference left at its default leaves a pick where
the CLI itself starts it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Annotated

from python_introspect import FieldLabel

from agent_comms.execution.pi_vocabulary import NoThinkingOverride, ServiceTier, ThinkingLevelField
from agent_comms.execution.provider_account import DEFAULT_PROVIDER_ACCOUNT, ProviderAccount
from agent_comms.installer.model_listing import CliModelId
from python_introspect.nominal.configuration_record import ConfigurationRecord
from python_introspect.nominal.field_codec import Catalog, Description
from agent_comms.registry.agent_settings_wire import ServiceTierSetting, ThinkingSetting


@dataclass(frozen=True)
class CliModelSettings(ConfigurationRecord):
    """What every installed CLI's picks are configured by."""

    preferred_models: Annotated[
        tuple[CliModelId, ...],
        FieldLabel("Preferred models"),
        Description("The models this CLI's picker lists first, in this order, by its own ids"),
    ] = ()
    account: Annotated[
        ProviderAccount,
        FieldLabel("Account"),
        Description("Named credential profile for this CLI/provider (`default` uses the standard home)"),
    ] = DEFAULT_PROVIDER_ACCOUNT


@dataclass(frozen=True)
class ReasoningPreference(ConfigurationRecord):
    """The reasoning level a pick starts on, for a CLI whose picks carry one."""

    reasoning: Annotated[
        ThinkingLevelField,
        Catalog(ThinkingSetting),
        FieldLabel("Reasoning level"),
        Description("The reasoning level a pick on this CLI starts on, when its model takes it"),
    ] = NoThinkingOverride


@dataclass(frozen=True)
class ServiceTierPreference(ConfigurationRecord):
    """The provider service a pick starts on, for a CLI whose picks carry one."""

    service_tier: Annotated[
        ServiceTier,
        Catalog(ServiceTierSetting),
        FieldLabel("Service tier"),
        Description("The provider service a pick on this CLI starts on, when its model offers it"),
    ] = field(default_factory=ServiceTier.default)


@dataclass(frozen=True)
class ClaudeCodeModelSettings(CliModelSettings):
    """Claude Code picks its own reasoning level, so its picks carry none."""


@dataclass(frozen=True)
class OpenCodeModelSettings(CliModelSettings):
    """OpenCode picks its own reasoning level, so its picks carry none."""


@dataclass(frozen=True)
class AntigravityModelSettings(CliModelSettings, ReasoningPreference):
    """Antigravity's models run on multiplexed native `agy acp`, which takes the reasoning level."""


@dataclass(frozen=True)
class CodexModelSettings(CliModelSettings, ReasoningPreference, ServiceTierPreference):
    """Codex's models run on native Pi, which takes the reasoning level and the service tier."""
