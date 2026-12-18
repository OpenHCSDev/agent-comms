"""Tool requests as the wire declares them: fields, names, schemas, results and how a remote
caller posts them. Nothing here serves a request; agent_comms.transport.tool_request composes this
declaration with ServedRequest for the Core that runs it, so a client imports no Core."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field, replace
from types import get_original_bases
from typing import Annotated, ClassVar, ParamSpec, Self, TypeVar, cast, get_args, get_origin

from metaclass_registry.core import import_module_preserving_root_logging
from metaclass_registry.declared_family import DeclaredFamily, UnknownFamilyMember
from metaclass_registry.mro_dispatch import MroDispatch
from pydantic import JsonValue
from typing_extensions import TypeVarTuple

from agent_comms.coordination.errors import CoordinationReadUnavailable
from agent_comms.errors import UnexposedToolError
from agent_comms.nominal.field_codec import (
    ArgumentsExclude,
    ContextSource,
    DefaultNonNull,
    Description,
    FieldCodec,
    FieldDirective,
    NullMember,
    SingleFieldValue,
    WireName,
    WireTransient,
)
from agent_comms.storage.maintenance_barrier import FreshIngress
from agent_comms.transport import served_tools
from agent_comms.transport.progress import WireExportObserver
from agent_comms.transport.tool_declaration import ToolDeclaration
from agent_comms.transport.tool_result import ToolResult
from agent_comms_hooks import CoreCallFailed


class ServedToolDiscovery:
    """Acquires served tool modules when a serving capability family resolves a request.

    Kept off `_member_declarations` so client-side `FieldCodec` encode/decode on
    `BusRead`, `UiRead`, `NotificationRead`, or `ReadTool` never imports server-side
    `served_tools` (and its `installer`/`packaging` graph) into client/Android runtimes.
    """

    __slots__ = ()

    @classmethod
    def serving(cls, request: DeclaredFamily) -> Self:
        for acquire in (
            lambda: None,
            lambda: import_module_preserving_root_logging("agent_comms.transport.served_tools.ui_reads"),
            lambda: cls.discover_package(served_tools),
        ):
            acquire()
            try:
                return super().serving(request)
            except UnknownFamilyMember:
                continue
        raise UnknownFamilyMember(f"Unknown {cls.__name__} name: {request.selection_key()!r}")


class ArgumentTool:
    """One declared execution record supplies validation and native serialization."""

    family_discriminator: ClassVar[str]
    """The host family's record tag, which the native argument object leaves out."""

    @property
    def arguments(self) -> dict[str, object]:
        # The native argument object has no family envelope. Its contents come
        # entirely from the record codec, never a retained raw dictionary.
        match FieldCodec.project(self, ArgumentsExclude):
            case dict() as encoded:
                return {key: value for key, value in encoded.items() if key != self.family_discriminator}
            case encoded:
                raise TypeError(f"{type(self).__name__} projects to {encoded!r}, not a record")


class ContextBinding(DeclaredFamily, affix="Binding"):
    """A field the UI fills from its selected context; the schema publishes the binding's name."""


class SubjectBinding(ContextBinding):
    """The field is the selected subject thread."""


def tool_field(description: str, *directives: FieldDirective) -> tuple[FieldDirective, ...]:
    """A tool argument's directives: its description, a non-null default, and whatever else the
    field declares (WireName, ContextSource, WireChoices)."""
    return (Description(description), DefaultNonNull(), *directives)


@dataclass(frozen=True)
class ListedNames(SingleFieldValue):
    """Names a tool call listed for an optional argument."""

    names: tuple[str, ...]


@dataclass(frozen=True)
class OmittedNames(NullMember):
    """A tool call left an optional list of names out, or sent null."""

    names: ClassVar[tuple[str, ...]] = ()


@dataclass(frozen=True)
class ToolCall:
    """The MCP tools/call parameters: a tool by the name the connector exposes it under."""

    name: str
    arguments: dict[str, object] = field(default_factory=dict)
    meta: Annotated[dict[str, object], WireName("_meta")] = field(default_factory=dict)


@dataclass(frozen=True)
class ToolRequest[Result: ToolResult = ToolResult](
    FreshIngress, ArgumentTool, ToolDeclaration, declared_name=None
):
    """A tool request as the wire declares it: its fields, name, schema and result. Serving it
    (decoding a call, running apply under a caller) is ServedRequest's, in agent_comms.transport.tool_request."""

    description: ClassVar[str]
    background: Annotated[bool, *tool_field(
        "Run detached: return a task handle immediately; output stays on its live surface "
        "and completion enters the owning session through its task input transport"
    )] = field(default=False, kw_only=True)
    @classmethod
    def is_read_only(cls) -> bool:
        return False
    bus_effect: ClassVar[str] = (
        "Changes the bus. Tristan has authorized calling this without asking him."
    )

    @classmethod
    def context_bindings(cls) -> dict[str, type[ContextBinding]]:
        return {
            plan.key: binding.value
            for plan in FieldCodec.field_plans(cls)
            for binding in ContextSource.single(plan.annotation)
        }

    def called(self) -> ToolCall:
        """This request as a connector call: its declared name and the arguments invoke
        decodes back into it."""
        return ToolCall(self.declared_name, self.arguments)

    @classmethod
    def schema(cls) -> dict[str, object]:
        return {
            "name": cls.declared_name,
            "label": cls.label,
            "description": cls.description,
            "parameters": FieldCodec.record_schema(cls),
        }

    def posted(self, remote: RequestPoster) -> dict[str, JsonValue]:
        """How a remote access sends this request: one posted call and its reply."""
        return remote.post(self)

    def dropped(self, remote: RequestPoster, dropped: ConnectionDropped) -> dict[str, JsonValue]:
        """A call that may change the bus is never sent twice: Core may already have run it, so
        the caller hears the connection failed."""
        raise dropped

    def unavailable(self, error: OSError) -> dict[str, JsonValue]:
        """A failed transport does not establish whether a write ran."""
        raise error

    @classmethod
    def result_type(cls) -> type[Result]:
        """The result this request declares in its class header, followed through every
        intermediate generic parent; a remote reply decodes into it. Every path's binding is
        collected and the most derived wins, so a result declared on one parent refines the
        default another parent inherited. Unrelated bindings conflict."""
        return cast(type[Result], declared_result(cls, ToolRequest.__type_params__[0]))


def declared_result(cls: type, declared: TypeVar | ParamSpec | TypeVarTuple) -> object:
    """The argument bound for `declared` in the class headers of `cls`, followed through
    every intermediate generic parent; the most derived of unrelated bindings wins."""
    bindings: dict[object, list[object]] = {}
    for declaration in cls.__mro__:
        for base in get_original_bases(declaration):
            match get_origin(base):
                case type() as origin:
                    for parameter, argument in zip(
                        origin.__type_params__, get_args(base), strict=False
                    ):
                        bindings.setdefault(parameter, []).append(argument)

    def declared_by(parameter: object, seen: frozenset[object]) -> list[object]:
        found: list[object] = []
        for argument in bindings.get(parameter, ()):
            if isinstance(argument, TypeVar):
                if argument not in seen:
                    found.extend(declared_by(argument, seen | {argument}))
            else:
                found.append(argument)
        return found

    default = declared.__default__
    candidates = list(dict.fromkeys(
        found for found in declared_by(declared, frozenset({declared})) if found is not default
    )) or [default]
    if len(candidates) == 1:
        return candidates[0]
    for result in candidates:
        if isinstance(result, type) and all(
                isinstance(other, type) and issubclass(result, other) for other in candidates):
            return result
    raise TypeError(f"{cls.__name__} declares unrelated results: {candidates}")


@dataclass(frozen=True, kw_only=True)
class ObservedRequest[Result: ToolResult = ToolResult](ToolRequest[Result], declared_name=None):
    """A tool whose run reports progress to an observer and stops when it is cancelled. The
    observer never crosses the wire: each end binds its own, and a remote call streams the
    progress between them and carries a cancel back."""

    observer: Annotated[WireExportObserver, WireTransient()] = field(
        default_factory=WireExportObserver, compare=False)

    def observed_by(self, observer: WireExportObserver) -> Self:
        return replace(self, observer=observer)

    def bound(self, observer: WireExportObserver) -> Self:
        return self.observed_by(observer)

    def posted(self, remote: RequestPoster) -> dict[str, JsonValue]:
        return remote.post_observed(self)


class ReadRequest[Result: ToolResult = ToolResult](ToolRequest[Result], declared_name=None):
    """A request that changes nothing on the bus, as the wire declares it."""

    bus_effect: ClassVar[str] = "Reads only; changes nothing on the bus."
    @classmethod
    def is_read_only(cls) -> bool:
        return True

    def dropped(self, remote: RequestPoster, dropped: ConnectionDropped) -> dict[str, JsonValue]:
        """A read changes nothing, so it is asked once more on a fresh connection."""
        return remote.exchange(self)

    def unavailable(self, error: OSError) -> dict[str, JsonValue]:
        """The source answered no read; retain its last value until it recovers."""
        raise RemoteReadUnavailable(str(error)) from error


class ExternalReadRequest[Result: ToolResult = ToolResult](ReadRequest[Result], declared_name=None):
    """A read-only request performing slow external I/O (such as Tailscale/SSH probing) outside
    the local bus stores. Preserves full `ReadRequest` semantics while bypassing the single-threaded
    local `ObservationProcess` and bounded remote read slots so bus views never queue behind it."""


class RemoteReadUnavailable(CoordinationReadUnavailable, ConnectionError):
    """A remote read acquired no answer; its transport failure remains its cause."""

    def __new__(cls, *args: object) -> Self:
        # The ConnectionError role owns OSError's native allocation layout.
        # RuntimeError.__new__ rejects it when Python's unpickler calls it.
        return ConnectionError.__new__(cls, *args)


class OptionalRead[Result: ToolResult = ToolResult](ReadRequest[Result], declared_name=None):
    """A read its caller can do without. A Core that does not serve it (a bus older than the
    tool, or a grant that leaves it out) answers `absent()`, the read's declared nothing,
    never a refusal: a newer client on an older bus draws what that bus has."""

    @abstractmethod
    def absent(self) -> Result:
        """What this read answers from a Core that does not serve it."""

    def posted(self, remote: RequestPoster) -> dict[str, JsonValue]:
        if remote.serves(type(self)):
            try:
                return super().posted(remote)
            except UnexposedToolError:
                # The connector changed since its tools were listed: list them again next time.
                remote.forget_served()
        return cast(dict[str, JsonValue], FieldCodec.encode(self.absent()))


@dataclass(frozen=True, kw_only=True)
class ThreadReadRequest[Result: ToolResult = ToolResult](ReadRequest[Result], declared_name=None):
    """A read about one thread; empty names the caller's own."""

    thread: Annotated[str, *tool_field("Thread to read; omit to read your own")] = ""


class ConnectionDropped(ConnectionError, CoreCallFailed):
    """The connection to Core dropped during a call: whether Core ran it is unknown."""


class RequestPoster(ABC):
    """Who sends a request to a Core across the connector; each request picks which way it is
    sent, plainly or with its progress and cancel streamed."""

    @abstractmethod
    def post[R: ToolResult](self, request: ToolRequest[R]) -> dict[str, JsonValue]: ...

    @abstractmethod
    def exchange[R: ToolResult](
        self, request: ToolRequest[R],
    ) -> dict[str, JsonValue]:
        """One round trip on the kept connection; a drop raises ConnectionDropped."""

    @abstractmethod
    def post_observed[R: ToolResult](
        self, request: ObservedRequest[R],
    ) -> dict[str, JsonValue]: ...

    @abstractmethod
    def serves(self, request_type: type[ToolRequest]) -> bool:
        """Whether the Core across the connector serves this request to this caller."""

    @abstractmethod
    def forget_served(self) -> None:
        """What the connector serves is asked again on the next `serves`."""


class CoreAccess(ABC):
    """Where a UI's Core requests are answered: in this process or across the connector. The
    UI holds the declaration and gets its declared result, whichever side answers."""

    @abstractmethod
    def call[R: ToolResult](self, request: ToolRequest[R]) -> R:
        """The request's declared result, from whichever Core this access reaches."""

    def serves(self, request_type: type[ToolRequest]) -> bool:
        """Whether this Core answers `request_type`. A Core in this process serves every request
        it declares; a Core across a connector (`RemoteCoreAccess`) answers from the tools that
        connector exposes to this caller."""
        return True


class DispatchedCoreAccess(CoreAccess, MroDispatch):
    """A Core access whose ``call`` dispatches by the request's nominal declaration."""

    def call[R: ToolResult](self, request: ToolRequest[R]) -> R:
        return cast(R, type(self).handler_for(type(request))(self, request))
