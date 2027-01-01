"""Shared tool request declarations and caller capabilities."""

from __future__ import annotations

from abc import ABC, abstractmethod
from annotationlib import Format, ForwardRef, get_annotations
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from functools import partial
from pathlib import Path
from typing import Annotated, ClassVar, NoReturn, Self, cast

from pydantic import JsonValue
from python_introspect.nominal.field_codec import FieldCodec, MalformedRecord, WireTransient
from python_introspect.nominal.served_declaration import ServesDeclaration

from agent_comms.coordination.tables.board_delivery import NoObservedBoard, ObservedBoard
from agent_comms.execution.async_retirement import AsyncWork
from agent_comms.execution.child_process import ReadWork
from agent_comms.nominal.field_codec import ToolCallId, UiGrantId
from agent_comms.registry.threads import ThreadCommandAvailability
from agent_comms.transport import served_tools
from agent_comms.transport.background_runs import (
    BackgroundRunStarted,
    BackgroundRunStore,
    ToolCallRun,
)
from agent_comms.transport.bus_context import BusContext
from agent_comms.transport.bus_contracts import TeamBusContext
from agent_comms.transport.native_tools import CoordinationCall, NativeToolDeclaration
from agent_comms.transport.progress import WireExportObserver
from agent_comms.transport.request import (
    ObservedRequest,
    ReadRequest,
    ServedToolDiscovery,
    ThreadReadRequest,
    ToolRequest,
    declared_result,
)
from agent_comms.transport.tool_caller import NoThreadCaller, ThreadCaller, ToolCaller
from agent_comms.transport.tool_declaration import NativeRequestTools
from agent_comms.transport.tool_result import ToolResult
from agent_comms.transport.tools.ui_grant import UiGrantRenewed
from agent_comms.transport.watch_url import InboxWatchUrl
from agent_comms_hooks import ToolRefusedError


class ToolArgumentsRefusedError(MalformedRecord, ToolRefusedError):
    """Bad external tool arguments, not malformed stored state or a broken implementation."""


@dataclass(frozen=True, kw_only=True)
class ConnectorService(ABC):
    """What a tool can ask of the connector serving it; only a connector call has one."""

    @abstractmethod
    def watch_url(self, thread: str, root: Path) -> InboxWatchUrl: ...

    @abstractmethod
    def ui_renewed(self, grant_id: UiGrantId) -> UiGrantRenewed: ...


class NoConnectorService(ConnectorService):
    def watch_url(self, thread: str, root: Path) -> InboxWatchUrl:
        raise ToolRefusedError("Only a connector call can open an inbox watch.")

    def ui_renewed(self, grant_id: UiGrantId) -> UiGrantRenewed:
        raise ToolRefusedError("Only a connector call can renew a UI grant.")


@dataclass(frozen=True, kw_only=True)
class ServedByConnector:
    """A tool that asks the connector serving it; outside a connector call nothing answers."""

    service: Annotated[ConnectorService, WireTransient()] = field(
        default_factory=NoConnectorService, compare=False)

    def served_by(self, service: ConnectorService) -> Self:
        return replace(self, service=service)


class ShortListed:
    """A tool the connector's short list names itself. Every other tool is found and called
    by name through that list, so a client that takes few tools still reaches all of them."""

    __slots__ = ()


class ToolArea:
    """What a tool is about. The connector's short list names one tool for each area, which
    shows the area's tools and runs any of them by name; a new tool joins its area's menu
    by inheriting the area."""

    __slots__ = ()


class MessagesArea(ToolArea):
    __slots__ = ()


class ThreadsArea(ToolArea):
    __slots__ = ()


class ChannelsArea(ToolArea):
    __slots__ = ()


class GoalsArea(ToolArea):
    __slots__ = ()


class WorkArea(ToolArea):
    """The board: problems, orders, reviews and how the team is doing."""

    __slots__ = ()


class HostArea(ToolArea):
    """The machine the bus runs on: installs, restarts, logs, other buses."""

    __slots__ = ()


class ScreensArea(ToolArea):
    """What the app's own screens read and write. A chat's grant could run some of these
    and would not want to, so no menu offers the area."""

    __slots__ = ()


class ServedRequest[
    Caller: ToolCaller = ToolCaller,
    Result: ToolResult = ToolResult,
    Context: TeamBusContext = BusContext,
](
    AsyncWork, ThreadCommandAvailability, ServedToolDiscovery, ToolRequest[Result],
    metaclass=ServesDeclaration, declared_name=None,
):
    """A tool request as the Core that runs it sees it: the declaration plus decoding a call,
    applying it under a caller and replying. Only the server imports this."""

    @classmethod
    def _member_declarations(cls):
        cls.discover_package(served_tools)
        return super()._member_declarations()

    @classmethod
    def result_type(cls) -> type[Result]:
        """The result the declaration binds in its header; while a member still declares it
        only on apply, what apply returns. A generic apply names its owner's own type parameter
        (OwnerScopedRead's Result, not necessarily ToolRequest's), so that parameter is the one
        followed through the headers."""
        declared = super().result_type()
        if declared is not ToolRequest.__type_params__[0].__default__:
            return declared
        apply = cls.apply
        owner = next(declaration for declaration in cls.__mro__ if "apply" in vars(declaration))
        annotation = get_annotations(apply, format=Format.STRING)["return"]
        parameters = {parameter.__name__: parameter for parameter in owner.__type_params__}
        if annotation in parameters:
            return cast(type[Result], declared_result(cls, parameters[annotation]))
        return cast(type[Result], ForwardRef(annotation, module=apply.__module__).evaluate())

    @classmethod
    def invoke(
        cls, comms: BusContext, arguments: Mapping[str, object], *, caller: ToolCaller
    ) -> dict[str, JsonValue]:
        """The reply every adapter receives: the encoding of the tool's declared result."""
        return cls.decoded(comms, arguments).replied(comms, caller)

    handshake: ClassVar[str] = ""
    """What a client is told at the handshake when its list names this tool."""

    @classmethod
    def listed_description(cls, grant: ToolCaller) -> str:
        """What `grant`'s tool list says this tool does."""
        return f"{cls.description} {cls.bus_effect}"

    @classmethod
    def offered_to(cls, grant: ToolCaller) -> bool:
        """Whether a menu asked under `grant` offers this tool: not one the grant could
        never run, nor one it has no use for."""
        return True

    @classmethod
    def reached(
        cls, arguments: Mapping[str, object], grant: ToolCaller,
    ) -> tuple[type[ServedRequest], Mapping[str, object]]:
        """The tool a call of this one under `grant` runs, and what that tool is given: this
        one, as given. Only a tool that calls another by name answers as the other."""
        return cls, arguments

    @classmethod
    def decoded(cls, comms: BusContext, arguments: Mapping[str, object]) -> Self:
        """This tool's request as the wire's arguments declare it."""
        if cls.family_discriminator in arguments:
            raise ToolArgumentsRefusedError(f"Unknown tool argument: {cls.family_discriminator}")
        try:
            return FieldCodec.decode_record(
                cls, dict(arguments), field_types=cls.context_types(comms, arguments))
        except MalformedRecord as error:
            raise ToolArgumentsRefusedError(
                f"Invalid {cls.declared_name} arguments: {error}"
            ) from error

    def bound(self, observer: WireExportObserver) -> Self:
        """A request that reports no progress runs the same whatever observes it."""
        return self

    def served_by(self, service: ConnectorService) -> Self:
        """A request that asks nothing of its connector runs the same under any of them."""
        return self

    def asked_by(self, grant: ToolCaller) -> Self:
        """A request that asks nothing of the grant it arrived under runs the same under any."""
        return self

    def _applied(self, comms: BusContext, caller: ToolCaller) -> ToolResult:
        if self.background:
            return self.started_in_background(comms, caller)
        return caller.invoke(cast(ServedRequest, self), comms)

    def replied(self, comms: BusContext, caller: ToolCaller) -> dict[str, JsonValue]:
        # A request decoded from the wire meets whichever caller arrived; the caller's own
        # invoke checks at runtime that it may apply this request (thread-only refusals).
        applied = self._applied(comms, caller)
        return self.reply(applied.to_wire(), caller)

    def answered_parts(
        self, comms: BusContext, caller: ToolCaller,
    ) -> tuple[dict[str, JsonValue], tuple[str, ...], str]:
        """Execute once and return (structured_reply, board_lines, compact_text)."""
        board = self.board(comms, caller)
        applied = self._applied(comms, caller)
        reply = self.reply(applied.to_wire(), caller)
        return reply, board.lines(), applied.compact_text()

    def started_in_background(self, comms: BusContext, caller: ToolCaller) -> BackgroundRunStarted:
        """Detach the apply as a background run: its result is the run's output, and the
        caller hears how it ended like any other run. The capability is the base's; a leaf
        adds nothing to be backgroundable."""
        owner = caller.background_owner(comms, self.declared_name)
        store = BackgroundRunStore.of(comms)
        store.recover()
        return store.start(ToolCallRun.hosted(
            store.log_directory, owner, self.declared_name,
            partial(caller.invoke, cast(ServedRequest, self), comms)))

    def board(self, comms: BusContext, caller: ToolCaller) -> ObservedBoard:
        """The board naming the caller of this verb, whose new rows its reply carries: the
        reply itself stays the tool's declared result, which remote readers decode."""
        return caller.board(comms)

    def require_read_only(self) -> None:
        """Mutating declarations cannot run under a read-only connector principal."""
        raise ToolRefusedError("This connector grant permits declared reads only.")

    def reply(self, read: dict[str, JsonValue], caller: ToolCaller) -> dict[str, JsonValue]:
        """The encoded result as every adapter receives it; a tool whose reply must name
        what it read overrides this."""
        return read

    @classmethod
    def context_types(cls, comms: Context, arguments: Mapping[str, object]) -> Mapping[str, type[object]]:
        """Ordinary tools need no contextual narrowing of their declared field types."""
        return {}

    @abstractmethod
    def apply(self, comms: Context, caller: Caller) -> Result:
        """Each tool declares its own result record; invoke alone encodes it."""

    def apply_without_thread[R: ToolResult](
        self: ServedRequest[ToolCaller, R, Context], comms: Context, caller: NoThreadCaller
    ) -> R:
        return self.apply(comms, caller)


@dataclass(frozen=True, kw_only=True)
class ObservedToolRequest[Caller: ToolCaller = ToolCaller, Result: ToolResult = ToolResult](
    ObservedRequest[Result], ServedRequest[Caller, Result], declared_name=None,
):
    """A served request whose run reports progress (ObservedRequest) and stops when cancelled."""


class HumanToolRequest[Result: ToolResult = ToolResult](
    ServedRequest[ToolCaller, Result], declared_name=None,
):
    """A request only the owner's UI may make: Core checks the human caller here, once,
    and the member answers from comms alone."""

    @classmethod
    def offered_to(cls, grant: ToolCaller) -> bool:
        """Only to a grant the human check below would let through."""
        try:
            grant.require_human()
        except ToolRefusedError:
            return False
        return True

    def apply(self, comms: BusContext, caller: ToolCaller) -> Result:
        caller.require_human()
        return self.answered(comms)

    @abstractmethod
    def answered(self, comms: BusContext) -> Result: ...


class ScreenHumanToolRequest[Result: ToolResult = ToolResult](
    ScreensArea, HumanToolRequest[Result], declared_name=None,
):
    """A human-only screen mutation tool."""


class NativeToolRequest[
    Caller: ToolCaller = ToolCaller,
    Result: ToolResult = ToolResult,
    Context: TeamBusContext = BusContext,
](
    ServedRequest[Caller, Result, Context], NativeRequestTools, NativeToolDeclaration, declared_name=None,
):
    """A model command supplies both its native schema and its executing call."""

    native_call: ClassVar[type[CoordinationCall]] = CoordinationCall

    @classmethod
    def schema(cls) -> dict[str, object]:
        return {**super().schema(), "loads_tools": cls.loads_tools()}

    @classmethod
    def create_call(
        cls, call_id: ToolCallId, arguments: dict[str, object]
    ) -> CoordinationCall:
        return cls.native_call(
            call_id=call_id, declared_name=cls.declared_name, arguments=arguments)


class PublishingTool[Caller: ToolCaller = ToolCaller, Result: ToolResult = ToolResult]:
    """A publication refuses at its store's write guard during maintenance; waiting here
    would hold the connector's stop."""

    def apply(self, comms: BusContext, caller: Caller) -> Result:
        return self.publish(comms, caller)

    @abstractmethod
    def publish(self, comms: BusContext, caller: Caller) -> Result: ...


class PublishingToolRequest[Caller: ToolCaller = ToolCaller, Result: ToolResult = ToolResult](
    PublishingTool[Caller, Result], ServedRequest[Caller, Result], declared_name=None,
):
    """Requests using the shared publication capability. Each binds the result its publication
    returns once, here in its base list; a remote caller decodes the reply into it."""


class ReadTool[Result: ToolResult = ToolResult](
    ReadWork, ServedToolDiscovery, ReadRequest[Result], declared_name=None,
):
    """Serving a read: its apply changes nothing, so it needs no board and no entry gate."""

    __slots__ = ()

    def require_read_only(self) -> None:
        """The declared read capability controls access, independently of MCP hints."""

    def board(self, comms: BusContext, caller: ToolCaller) -> ObservedBoard:
        """A read is not a verb: it carries what it read, and the board stays in comms_board."""
        return NoObservedBoard()

    @classmethod
    def require_entry_open(cls, root: Path) -> None:
        """Declared reads remain available to the installer's readiness checks."""


class CoreRead[Result: ToolResult = ToolResult](
    ReadTool[Result], ServedRequest[ToolCaller, Result], declared_name=None,
):
    """A read any caller may ask of Core, answering its declared result and changing nothing."""


class ScreenCoreRead[Result: ToolResult = ToolResult](
    ScreensArea, CoreRead[Result], declared_name=None,
):
    """A Core read owned by the Screens area."""


class NativeReadTool[
    Result: ToolResult = ToolResult,
    Context: TeamBusContext = BusContext,
](
    ReadTool[Result], NativeToolRequest[ToolCaller, Result, Context], declared_name=None,
):
    """A native read with its result and required bus capabilities declared once."""


class WorkReadTool(WorkArea, NativeReadTool, declared_name=None):
    """A native read tool in the work area."""


class HostReadTool(HostArea, NativeReadTool, declared_name=None):
    """A native read tool in the host area."""


class ShortListedReadTool(ShortListed, NativeReadTool, declared_name=None):
    """A short-listed native read tool."""


class ChannelsNativeTool(ChannelsArea, NativeToolRequest, declared_name=None):
    """A native tool request in the channels area."""


class ThreadsNativeTool(ThreadsArea, NativeToolRequest, declared_name=None):
    """A native tool request in the threads area."""


class HostNativeTool(HostArea, NativeToolRequest, declared_name=None):
    """A native tool request in the host area."""


class ThreadReadTool[
    Result: ToolResult = ToolResult,
    Context: TeamBusContext = BusContext,
](
    ReadTool[Result], ThreadReadRequest[Result], NativeToolRequest[ToolCaller, Result, Context],
    declared_name=None,
):
    """Serving a read about one thread."""


class WorkAreaThreadReadTool[
    Result: ToolResult = ToolResult,
    Context: TeamBusContext = BusContext,
](WorkArea, ThreadReadTool[Result, Context], declared_name=None):
    """A work-area thread read tool."""


class ThreadServedRequest[
    Result: ToolResult = ToolResult,
    Context: TeamBusContext = BusContext,
](ServedRequest[ThreadCaller, Result, Context], declared_name=None):
    """A served request whose caller must name a thread."""

    def apply_without_thread(self, comms: Context, caller: NoThreadCaller) -> NoReturn:
        caller.refuse_thread()


class ThreadToolRequest[
    Result: ToolResult = ToolResult,
    Context: TeamBusContext = BusContext,
](ThreadServedRequest[Result, Context], NativeToolRequest[ThreadCaller, Result, Context]):
    """Self-relative requests declare their required caller at the shared boundary."""


class WorkAreaThreadTool[
    Result: ToolResult = ToolResult,
    Context: TeamBusContext = BusContext,
](WorkArea, ThreadToolRequest[Result, Context], declared_name=None):
    """A work-area thread-scoped native tool."""


class ThreadsThreadTool(ThreadsArea, ThreadToolRequest, declared_name=None):
    """A threads-area thread-scoped native tool."""


class HostThreadTool[
    Result: ToolResult = ToolResult,
    Context: TeamBusContext = BusContext,
](HostArea, ThreadToolRequest[Result, Context], declared_name=None):
    """A host-area thread-scoped native tool with its declared result and context."""


class ThreadContextAction[Caller: ToolCaller = ToolCaller](
    NativeToolRequest[Caller], declared_name=None,
):
    """A tool the UI offers as an action in a thread's context menu, listed in its declared
    order with the arguments the selected thread binds."""


class LiveOwnerTool(ThreadContextAction, declared_name=None):
    """A tool whose reply needs a launched native owner or a running restart watcher."""

    __slots__ = ()

    context: ClassVar[str] = "thread"
    action_label: ClassVar[str]

    @classmethod
    def schema(cls) -> dict[str, object]:
        result = super().schema()
        result.update(
            context=cls.context,
            action_label=cls.action_label,
            action_order=cls.declared_position(),
            context_bindings={
                key: binding.declared_name
                for key, binding in cls.context_bindings().items()
            },
        )
        return result
