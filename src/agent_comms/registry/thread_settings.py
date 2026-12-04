"""The actual stored session fields and their configuration roles."""
from abc import ABC
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Annotated

from python_introspect import FieldLabel

from agent_comms.execution.pi_vocabulary import NoThinkingOverride, ServiceTier, ThinkingLevelField
from agent_comms.installer.cli_model_settings import ServiceTierPreference
from agent_comms.nominal.configuration_record import ConfigurationRecord
from agent_comms.nominal.field_codec import Catalog, Description, RegistrationPolicy
from agent_comms.nominal.registration_inheritance import InheritApplied, InheritPrevious
from agent_comms.registry.setting_roles import (
    ContextEditSetting,
    ModelSetting,
    ServiceTierSetting,
    ThinkingSetting,
)
from agent_comms.registry.thread_model import ThreadModelField, UndeclaredModel


class ConfigurationSlot(Catalog):
    """The role whose catalog and writer compose this stored field."""


class SettingRequest(ABC):
    """Runtime setting command implemented by Pi RPC SettingCommand."""


class ContextEditPolicy(StrEnum):
    """Whether an agent run may finish without updating its live context."""

    OPTIONAL = "optional"
    REQUIRED_EACH_TURN = "required_each_turn"

    def environment(self) -> dict[str, str]:
        return {"CLM_CONTEXT_EDIT_POLICY": self.value}


class CliWakePolicy(StrEnum):
    """How incoming bus messages wake an external CLI-inbox session."""

    IMMEDIATE = "immediate"
    COALESCED = "coalesced"
    MANUAL = "manual"


class CliTransportMode(StrEnum):
    """Shared transport layer used between an external CLI bridge and the comms server."""

    ZMQ_IPC = "zmq_ipc"
    ZMQ_TCP = "zmq_tcp"
    DIRECT_SOCKET = "direct_socket"

    def zmq_transport_name(self) -> str:
        """Return the ``zmqruntime.TransportMode`` value string for this CLI transport."""
        return "tcp" if self is CliTransportMode.ZMQ_TCP else "ipc"


@dataclass(frozen=True)
class ThreadConfig(ConfigurationRecord):
    """Shared base configuration inherited by every thread execution kind."""

    model: Annotated[
        ThreadModelField, ConfigurationSlot(ModelSetting), FieldLabel("Model"),
        Description("Model for this thread; a running turn switches at its next model call"),
        RegistrationPolicy(InheritApplied),
    ] = field(default_factory=UndeclaredModel)
    context_edit_policy: Annotated[
        ContextEditPolicy,
        ConfigurationSlot(ContextEditSetting),
        FieldLabel("Context edits"),
        Description("Whether every agent turn must apply an accepted live-context edit"),
        RegistrationPolicy(InheritPrevious),
    ] = field(default=ContextEditPolicy.OPTIONAL, kw_only=True)


@dataclass(frozen=True)
class ThreadSettings(ThreadConfig, ServiceTierPreference):
    """Native Pi / managed-runtime thread configuration inheriting ``ThreadConfig`` and
    ``ServiceTierPreference`` so service-tier defaults cascade via MRO."""

    thinking_level: Annotated[
        ThinkingLevelField, ConfigurationSlot(ThinkingSetting), FieldLabel("Thinking level"),
        Description("Thinking level for this thread; a running turn switches at its next model call"),
        RegistrationPolicy(InheritApplied),
    ] = NoThinkingOverride
    service_tier: Annotated[
        ServiceTier, ConfigurationSlot(ServiceTierSetting), FieldLabel("Service tier"),
        Description("Provider request service tier, applied from this thread's next turn"),
        RegistrationPolicy(InheritPrevious),
    ] = field(default_factory=ServiceTier.default, kw_only=True)


@dataclass(frozen=True)
class CliInboxSettings(ThreadConfig):
    """External CLI-inbox thread configuration (Claude, Codex, OpenCode) inheriting ``ThreadConfig``."""

    wake_policy: Annotated[
        CliWakePolicy,
        FieldLabel("Wake policy"),
        Description("How incoming bus messages wake this external CLI session"),
        RegistrationPolicy(InheritPrevious),
    ] = field(default=CliWakePolicy.IMMEDIATE, kw_only=True)
    transport: Annotated[
        CliTransportMode,
        FieldLabel("CLI transport"),
        Description("Transport layer connecting this CLI session to the comms server"),
        RegistrationPolicy(InheritPrevious),
    ] = field(default=CliTransportMode.ZMQ_IPC, kw_only=True)
