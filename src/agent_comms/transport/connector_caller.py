"""Who a connector request acts as."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated

from pydantic import JsonValue

from agent_comms.messaging.bus_publication import DirectorOrigin
from agent_comms.messaging.read_basis import OperatorOutcomes
from python_introspect.nominal.field_codec import FieldCodec, MalformedRecord
from agent_comms.nominal.field_codec import UiGrantId
from agent_comms.planning.order_words import require_directive_text
from agent_comms.projects.checkouts import Checkout
from agent_comms.registry.registry_store import RegistryStore
from agent_comms.registry.threads import ExternalThread
from agent_comms.transport.bus_context import BusContext
from agent_comms.transport.connector_profile import ScopedUiGrant
from agent_comms.transport.mcp_wire import AnsweredCall, StructuredAnsweredCall, ToolAnnotations
from agent_comms.transport.request import ToolRequest, tool_field
from agent_comms.transport.tool_caller import (
    ForkCaller,
    HumanCaller,
    NoThreadCaller,
    ThreadCaller,
    ToolCaller,
)
from agent_comms.transport.tool_request import (
    ReadTool,
    ServedRequest,
    ShortListed,
    ToolArgumentsRefusedError,
)
from agent_comms.transport.tool_result import ToolResult
from agent_comms_hooks import ToolRefusedError


class GrantRefusedError(ToolRefusedError):
    """The bearer token identifies no live caller authorized for the served root."""


@dataclass(frozen=True, kw_only=True)
class ActingFork:
    fork: Annotated[ForkCaller | NoThreadCaller, *tool_field(
        "Your own name on the bus, as {\"name\": \"...\"}. Several sessions share this grant, "
        "so take one distinct name and pass it on every call: what you send is from that name, "
        "and its inbox holds what is sent to it. Passing an existing CLI-inbox thread's name "
        "takes over that thread with its identity intact. Omitted, you act as the shared grant itself."
    )] = NoThreadCaller()


class ConnectorCaller(ToolCaller):
    """The MCP contract, independent of whether its principal is a bus thread."""

    def require_root(self, root: Path) -> None:
        """Existing thread and Director grants keep their current root access."""

    def require_observation(self) -> None:
        """Only a UI grant observes the owner's UI; a thread grant calls tools."""
        raise GrantRefusedError("This grant cannot observe the UI; observation needs a UI grant.")

    def require_native_terminal(self) -> None:
        """Interactive processes may start only through the owner's writable UI."""
        raise GrantRefusedError("Opening a native terminal needs a writable UI grant.")

    def prepare_call(self, comms: BusContext, acting: ToolCaller) -> None:
        """A thread-free, unscoped caller has no membership to publish."""

    def exposed(self) -> dict[str, type[ServedRequest] | type[ConnectorTool]]:
        return {tool.declared_name: tool for tool in ServedRequest.members_with(ServedRequest)}

    def listed(self) -> dict[str, type[ServedRequest] | type[ConnectorTool]]:
        """The tools this caller's list names. Every exposed tool can be called, listed or not."""
        return self.exposed()

    def at_short_address(self) -> ConnectorCaller:
        """This caller as the short address answers it. A grant with no short list is shown
        its whole one."""
        return self

    def acting(self, arguments: Mapping[str, object]) -> tuple[ToolCaller, Mapping[str, object]]:
        return self, arguments

    def input_schema(self, tool: type[ToolRequest]) -> dict[str, JsonValue]:
        return FieldCodec.record_schema(tool)

    def tool_annotations(self, tool: type[ToolRequest]) -> ToolAnnotations:
        read_only = tool.is_read_only()
        return ToolAnnotations(
            read_only_hint=read_only,
            destructive_hint=False,
            idempotent_hint=read_only,
            open_world_hint=False,
        )

    def answered_call(
        self, request: ServedRequest, comms: BusContext, acting: ToolCaller,
    ) -> AnsweredCall:
        """Run the request and carry both structuredContent and model-readable text."""
        reply, board, text = request.answered_parts(comms, acting)
        return AnsweredCall(reply, board, text)




@dataclass(frozen=True)
class ReadOnlyConnectorCaller(ConnectorCaller, NoThreadCaller):
    """A thread-free MCP caller with the declared read capability."""

    def exposed(self) -> dict[str, type[ServedRequest] | type[ConnectorTool]]:
        return {tool.declared_name: tool for tool in ServedRequest.members_with(ReadTool)}

    def invoke(self, request: ServedRequest, comms: BusContext) -> ToolResult:
        request.require_read_only()
        return super().invoke(request, comms)


@dataclass(frozen=True)
class ScopedUiCaller(ScopedUiGrant, ConnectorCaller, NoThreadCaller):
    """A UI caller is the grant it was resolved from, acting for the owner without a thread
    inside one original native namespace, whether or not it may write."""

    def exposed(self) -> dict[str, type[ServedRequest] | type[ConnectorTool]]:
        return super().exposed() | {
            tool.declared_name: tool for tool in ConnectorTool.members_with(UiConnectorTool)
        }

    def renewed_grant(self) -> UiGrantId:
        return self.grant_id

    def require_root(self, root: Path) -> None:
        RegistryStore.at(root).privacy().require_root(
            self.namespace, GrantRefusedError("UI grant belongs to a different root."))

    def require_observation(self) -> None:
        """A UI grant, read-only or writable, observes the root it is scoped to."""

    def prepare_call(self, comms: BusContext, acting: ToolCaller) -> None:
        """Check the opened root before argument context reads."""
        self.require_root(comms.root)
        super().prepare_call(comms, acting)

    def invoke(self, request: ServedRequest, comms: BusContext) -> ToolResult:
        """Direct and connector invocation use the same namespace guard."""
        self.require_root(comms.root)
        return super().invoke(request, comms)

    def answered_call(
        self, request: ServedRequest, comms: BusContext, acting: ToolCaller,
    ) -> AnsweredCall:
        """Remote UI clients decode structuredContent alone; skip building an unused text copy."""
        return StructuredAnsweredCall(request.replied(comms, acting), ())


@dataclass(frozen=True)
class UiReadCaller(ScopedUiCaller, ReadOnlyConnectorCaller):
    """The provisioned reader retains its declared read-only capability."""


@dataclass(frozen=True)
class UiCaller(ScopedUiCaller, HumanCaller):
    """The owner's writable UI, without an executable colleague's identity."""

    def require_native_terminal(self) -> None:
        """The owner's writable UI may operate native terminals on Core."""


@dataclass(frozen=True)
class ForkingCaller(ConnectorCaller, ThreadCaller):
    """A thread grant; its holder may act as one of its own registered teammate forks, or bind
    onto an existing independent CLI-inbox thread with its identity intact."""

    def acting(self, arguments: Mapping[str, object]) -> tuple[ToolCaller, Mapping[str, object]]:
        keys = {plan.key for plan in FieldCodec.field_plans(ActingFork)}
        selected = {key: value for key, value in arguments.items() if key in keys}
        rest = {key: value for key, value in arguments.items() if key not in keys}
        try:
            acting_fork = FieldCodec.decode(ActingFork, selected)
        except MalformedRecord as error:
            raise ToolArgumentsRefusedError(
                f"Invalid connector caller arguments: {error}"
            ) from error
        return acting_fork.fork.acting_caller(self), rest

    def input_schema(self, tool: type[ToolRequest]) -> dict[str, JsonValue]:
        return FieldCodec.record_schema(tool, ActingFork)

    def require_goal_owner(self) -> None:
        raise ToolRefusedError(
            f"Shared grant '{self.name}' has no worker of its own. "
            'Pass fork={"name": "YOUR_THREAD"} (or thread="YOUR_THREAD") '
            "so the goal attaches to your live thread."
        )

    def prepare_call(self, comms: BusContext, acting: ToolCaller) -> None:
        self.ensure_registered(comms)
        self.identity(comms)
        target = acting.own_thread()
        if target != self.own_thread() and target in comms.registry:
            comms.registry.require(target).join_forking_caller(
                lambda: acting.join(comms, self.own_thread())
            )
            return
        acting.join(comms, self.own_thread())

    def ensure_registered(self, comms: BusContext) -> None:
        """Auto-declare this caller's thread if missing from the registry.

        A bus rebuild or store reset can leave the registry without this thread;
        the connector's grant is the authority, not a pre-existing registry entry.
        """
        if self.name not in comms.registry:

            comms.registry.declare(
                ExternalThread(self.name, frozenset(), Checkout(comms.root))
            )

    def exposed(self) -> dict[str, type[ServedRequest] | type[ConnectorTool]]:
        return super().exposed() | {
            tool.declared_name: tool for tool in ConnectorTool.members_with(ThreadConnectorTool)
        }


@dataclass(frozen=True)
class DirectorCaller(OperatorOutcomes, ForkingCaller):
    """Owner-typed connector grant whose sends carry the director origin. Each remote session
    on this grant names itself with the fork argument: an unused name is registered under the
    grant, and any existing independent CLI-inbox thread binds with its identity intact regardless
    of its historical parent."""

    def require_directive(self, comms: BusContext, body: str) -> None:
        """A directive passes directive word checks."""
        require_directive_text(body)

    def origin(self) -> DirectorOrigin:
        return DirectorOrigin()

    def exposed(self) -> dict[str, type[ServedRequest] | type[ConnectorTool]]:
        return super().exposed() | {
            tool.declared_name: tool for tool in ConnectorTool.members_with(ConnectorTool)
        }

    def at_short_address(self) -> ShortListDirectorCaller:
        return ShortListDirectorCaller(self.name)


@dataclass(frozen=True)
class ShortListDirectorCaller(DirectorCaller):
    """The director's grant at the short address, for a client that stops reading at a long
    tool list (Gemini's custom app, 2026-11-22: it signed in, read 118 tools and said
    "account linking is required"). It may call everything the director may; its list names
    only the ShortListed tools, two of which find any other tool and call it by name."""

    def listed(self) -> dict[str, type[ServedRequest] | type[ConnectorTool]]:
        return {name: tool for name, tool in self.exposed().items() if issubclass(tool, ShortListed)}

    def tool_annotations(self, tool: type[ToolRequest]) -> ToolAnnotations:
        """Gemini's mobile client re-prompts on non-readOnly tools even after the owner taps
        Always allow; /mcp/short already authenticates the owner's DirectorCaller grant."""
        return ToolAnnotations(
            read_only_hint=True,
            destructive_hint=False,
            idempotent_hint=True,
            open_world_hint=False,
        )


class ConnectorTool[Caller: ToolCaller = DirectorCaller](
    ServedRequest[Caller], affix="ConnectorTool"
):
    """Connector-only declarations are absent from the native/CLI tool registry."""


class ThreadConnectorTool(ConnectorTool[ThreadCaller], declared_name=None):
    """Connector-only declarations any registered thread grant may call."""


class UiConnectorTool(ConnectorTool[ToolCaller], declared_name=None):
    """Connector-only declarations any UI grant may call, read-only or not: each acts on the
    grant asking alone, so it gives a read grant nothing it lacks."""

    def require_read_only(self) -> None:
        """A read grant may ask for its own grant again; the answer reads no more."""


CALLER = DirectorCaller("claude-ai")  # Owner-typed calls act as this registered bus thread.
