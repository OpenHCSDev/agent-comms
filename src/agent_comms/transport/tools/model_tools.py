"""Wire declarations for thread model selection and catalog reads.

Separated from ``transport/tools/commands.py`` and ``transport/tools/sidebar.py`` so client
model-selection UI loads only model tool declarations without pulling standalone CLI tools.
"""

from __future__ import annotations

from abc import abstractmethod
from dataclasses import dataclass
from typing import Annotated

from agent_comms.execution.pi_vocabulary import ServiceTier, ThinkingLevelField
from agent_comms.installer.model_listing import CliModels
from agent_comms.nominal.field_codec import (
    ContextSource,
    NullMember,
    SingleFieldValue,
    SubclassUnion,
    WireOmitDefault,
)
from agent_comms.registry.thread_model import ThreadModel
from agent_comms.registry.threads import NextTurnConfiguration, OwnerAuthority
from agent_comms.transport.request import (
    ReadRequest,
    SubjectBinding,
    ToolRequest,
    tool_field,
)
from agent_comms.transport.tool_result import ToolResult


@dataclass(frozen=True)
class ModelChanged(ToolResult):
    thread: str
    model: ThreadModel
    thinking_level: ThinkingLevelField
    service_tier: ServiceTier
    forked_from: Annotated[str | None, WireOmitDefault()] = None


class ToolSubject(SubclassUnion, affix="Subject"):
    """The thread a tool call acts on: one it names, or the calling thread."""

    @abstractmethod
    def name(self, caller: OwnerAuthority) -> str: ...


@dataclass(frozen=True, slots=True)
class NamedSubject(SingleFieldValue, ToolSubject):
    thread: str

    def name(self, caller: OwnerAuthority) -> str:
        return self.thread


@dataclass(frozen=True, slots=True)
class CallerSubject(NullMember, ToolSubject):
    def name(self, caller: OwnerAuthority) -> str:
        return caller.own_thread()


@dataclass(frozen=True, kw_only=True)
class CommsModelTool(NextTurnConfiguration, ToolRequest[ModelChanged]):
    label = "Change Thread Model"
    description = (
        "Change this thread's model, or another thread's model, for its future turns, "
        "or switch between a native Pi model and CLI inbox (`cli-inbox`). "
        "Optionally change its thinking level and provider service tier too. Applies "
        "from that thread's next turn."
    )
    thread: Annotated[
        ToolSubject,
        *tool_field("Thread to change (defaults to the executing thread)", ContextSource(SubjectBinding)),
    ] = CallerSubject()


@dataclass(frozen=True)
class ModelCatalog(ToolResult):
    """The models one thread can be picked onto, grouped by the installed CLI that lists them,
    in the order a picker shows them; each model carries the options a pick on it takes."""

    instances: tuple[CliModels, ...]


@dataclass(frozen=True, kw_only=True)
class CommsModelCatalogTool(ReadRequest[ModelCatalog]):
    """A UI's model picker lists Core's one model catalog for a thread, as its ACP session
    and Configure do."""

    label = "Model catalog"
    description = (
        "The models one thread can be switched to, grouped by installed CLI, with each "
        "model's options; CLI inbox picks included."
    )
    thread: Annotated[str, *tool_field("Thread name")]
    refresh: Annotated[bool, *tool_field("Ask every CLI for its models again")] = False
