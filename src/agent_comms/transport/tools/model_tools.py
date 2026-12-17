"""Wire declarations for thread model selection and catalog reads.

Separated from ``transport/tools/commands.py`` and ``transport/tools/sidebar.py`` so client
model-selection UI loads only model tool declarations without pulling standalone CLI tools.
"""

from __future__ import annotations

from abc import abstractmethod
from dataclasses import dataclass, field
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
from agent_comms.registry.thread_connection import ThreadConnection
from agent_comms.registry.thread_identity import OwnerIdentity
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
        "Change a native thread's model for future turns, or move it to CLI inbox "
        "(`cli-inbox`). Existing CLI inboxes need a live model-switch control; current "
        "bridges do not expose one, so change their model in the CLI itself. Native "
        "threads can also change thinking level and provider service tier."
    )
    owner: Annotated[
        OwnerIdentity,
        *tool_field("Connection owner captured from the model catalog when the pick opened"),
    ]
    thread: Annotated[
        ToolSubject,
        *tool_field("Thread to change (defaults to the executing thread)", ContextSource(SubjectBinding)),
    ] = CallerSubject()


@dataclass(frozen=True)
class ModelCatalogBase(ToolResult):
    """Structured backend-aware model catalog shared across thread and pre-creation pickers."""

    instances: tuple[CliModels, ...]
    current_backend: str = field(default="", kw_only=True)


@dataclass(frozen=True)
class ModelCatalog(ModelCatalogBase):
    """The picks Core can apply, with the captured connection that supplies their authority.

    Native threads list installed harnesses. A CLI without a proven connected control has
    no picks, even when an installed copy of that CLI can list models.
    """

    connection: ThreadConnection


@dataclass(frozen=True)
class ProjectModelCatalog(ModelCatalogBase):
    """Backend-aware model catalog for creating a new thread in a project checkout."""

    default_model: str = ""


@dataclass(frozen=True, kw_only=True)
class CommsModelCatalogTool(ReadRequest[ModelCatalog]):
    """A UI's model picker lists Core's one model catalog for a thread, as its ACP session
    and Configure do."""

    label = "Model catalog"
    description = (
        "The models Core can switch this connection to, with its captured identity and "
        "each model's options. CLI inboxes without live model-switch control offer no picks."
    )
    thread: Annotated[str, *tool_field("Thread name")]
    refresh: Annotated[bool, *tool_field("Ask every CLI for its models again")] = False


@dataclass(frozen=True, kw_only=True)
class CommsProjectModelCatalogTool(ReadRequest[ProjectModelCatalog]):
    """A UI's model picker lists Core's structured model catalog when creating a new thread."""

    label = "Project model catalog"
    description = (
        "The models available when creating a new thread for a project, ordered with the "
        "active or default backend first."
    )
    project: Annotated[str, *tool_field("Project checkout path")] = ""
    backend: Annotated[str, *tool_field("Preferred backend name, if already selected")] = ""
    refresh: Annotated[bool, *tool_field("Ask every CLI for its models again")] = False
