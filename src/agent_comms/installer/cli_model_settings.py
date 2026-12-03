"""Each installed CLI's model defaults on the agent-settings scope chain.

A CLI's settings class is what its picks are configured by: every CLI has a preferred model,
a CLI whose picks carry a reasoning level or a service tier also inherits that preference.
A settings class that is several of these inherits each, and the MRO resolves the diamond at
`ConfigurationRecord`. Resolution walks that MRO too (``objectstate``), so a field one CLI
leaves unset is read from `ReasoningPreference`'s own group, which holds every CLI's value.
Every field defaults to unset (None); an unset preference leaves the CLI's own default.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated

from python_introspect import FieldLabel

from agent_comms.execution.pi_vocabulary import ServiceTier, ThinkingLevel
from agent_comms.installer.model_listing import CliModelId
from agent_comms.nominal.configuration_record import ConfigurationRecord
from agent_comms.nominal.field_codec import Catalog, Description
from agent_comms.registry.setting_roles import ServiceTierSetting, ThinkingSetting


@dataclass(frozen=True)
class CliModelSettings(ConfigurationRecord):
    """What every installed CLI's picks are configured by."""

    preferred_model: Annotated[
        CliModelId | None,
        FieldLabel("Preferred model"),
        Description("The model this CLI's picker lists first, by the CLI's own model id"),
    ] = None

    def preferred_models(self) -> tuple[CliModelId, ...]:
        """The preferred model, when one is configured here or on a scope above."""
        return tuple(model for model in (self.preferred_model,) if model is not None)


@dataclass(frozen=True)
class ReasoningPreference(ConfigurationRecord):
    """The reasoning level a pick starts on, for a CLI whose picks carry one."""

    reasoning: Annotated[
        type[ThinkingLevel] | None,
        Catalog(ThinkingSetting),
        FieldLabel("Reasoning level"),
        Description("The reasoning level a pick on this CLI starts on, when its model takes it"),
    ] = None


@dataclass(frozen=True)
class ServiceTierPreference(ConfigurationRecord):
    """The provider service a pick starts on, for a CLI whose picks carry one."""

    service_tier: Annotated[
        ServiceTier | None,
        Catalog(ServiceTierSetting),
        FieldLabel("Service tier"),
        Description("The provider service a pick on this CLI starts on, when its model offers it"),
    ] = None


@dataclass(frozen=True)
class ClaudeCodeModelSettings(CliModelSettings):
    """Claude Code picks its own reasoning level, so its picks carry none."""


@dataclass(frozen=True)
class OpenCodeModelSettings(CliModelSettings):
    """OpenCode picks its own reasoning level, so its picks carry none."""


@dataclass(frozen=True)
class AntigravityModelSettings(CliModelSettings, ReasoningPreference):
    """Antigravity's models run on native Pi, which takes the reasoning level."""


@dataclass(frozen=True)
class CodexModelSettings(CliModelSettings, ReasoningPreference, ServiceTierPreference):
    """Codex's models run on native Pi, which takes the reasoning level and the service tier."""
