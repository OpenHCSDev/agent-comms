"""Shared tool names and presentation; execution capabilities select their own view."""

from __future__ import annotations

import json
import re
from abc import abstractmethod
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, ClassVar, Literal, Self

from metaclass_registry.class_fact import ClassFact
from metaclass_registry.declared_family import DeclaredFamily, UnknownFamilyMember
from python_introspect.nominal.field_codec import (
    FieldCodec,
    MalformedRecord,
    NullMember,
    WireName,
)

from agent_comms.execution.tool_results import NoToolDiff
from agent_comms.nominal.field_codec import ToolCallId
from agent_comms.storage.recorded_time import EventTime
from agent_comms.transport import served_tools
from agent_comms.transport import tools as tool_declarations
from agent_comms_hooks import ToolRefusedError


class SelectedToolDenied(ToolRefusedError):  # noqa: N818 - nominal fail-closed outcome
    """A rejected request, including duplicate or uncertain prior consumption."""


class StorageDenied(SelectedToolDenied):  # noqa: N818 - existing nominal refusal
    """The storage preflight refused an operation before it executed, or found no room for it."""


class GlobalCommsExtension:
    """Requests and their executing calls load the same packaged extension."""

    @classmethod
    def native_extension(cls, package: Path) -> Path:
        return package / "agent-comms-extensions/global-agent-comms/index.mjs"


def one_line(text: str, limit: int) -> str:
    return " ".join(text.split())[:limit]


@dataclass(frozen=True)
class ReplacementEdit:
    old_text: Annotated[str, WireName("oldText")]
    new_text: Annotated[str, WireName("newText")]


@dataclass(frozen=True)
class EditCall:
    id: ToolCallId
    at: EventTime
    thread: str
    path: str
    hunks: tuple[ReplacementEdit, ...]
    problem: str


class ToolAction:
    """A tool capability, composed beside its declaration family."""

    members: ClassVar[set[type[ToolAction]]] = set()
    acp_kind: ClassVar[Literal[
        "read", "edit", "delete", "move", "search", "execute", "think", "fetch", "switch_mode", "other"
    ]] = "other"

    def __init_subclass__(cls) -> None:
        super().__init_subclass__()
        if ToolAction in cls.__bases__:
            ToolAction.members.add(cls)


class SearchAction(ToolAction):
    """Find matching information."""

    acp_kind = "search"


class ReadAction(ToolAction):
    """Read existing content."""

    acp_kind = "read"


class ExecuteAction(ToolAction):
    """Execute a command."""

    acp_kind = "execute"


class EditAction(ToolAction):
    """Change content."""

    acp_kind = "edit"


class OtherAction(ToolAction):
    """A tool with no more specific action."""

    acp_kind = "other"


class ContextRows:
    """How a reading tool lays out a file in the model's context: Claude's Read shows each line
    as its number, a tab, then the line. The leading numbered block is the file; numbers that do
    not run consecutively make no line count. Records end only at a physical LF: a line may hold
    U+2028, U+0085 or other characters str.splitlines would split on."""

    def rows(self, text: str) -> tuple[tuple[int, str], ...]:
        rows: list[tuple[int, str]] = []
        for row in text.split('\n'):
            number, tab, line = row.partition('\t')
            if not (tab and number.isdecimal()):
                break
            rows.append((int(number), line))
        consecutive = all(later[0] == earlier[0] + 1
                          for earlier, later in zip(rows, rows[1:], strict=False))
        return tuple(rows) if consecutive else ()


class PlainContextRows(ContextRows):
    """A file printed as it is, as `cat` shows it: its lines in order, numbered by position."""

    def rows(self, text: str) -> tuple[tuple[int, str], ...]:
        return tuple(enumerate(text.split('\n'), start=1))


class AntigravityContextRows(ContextRows):
    """Antigravity's `read_file` prints `Showing lines a-b of c` followed by `N: line`."""

    showing_header: ClassVar[re.Pattern[str]] = re.compile(r"^Showing lines \d+-\d+ of \d+$")

    def rows(self, text: str) -> tuple[tuple[int, str], ...]:
        lines = text.split("\n")
        start = next(
            (index + 1 for index, line in enumerate(lines) if self.showing_header.match(line)),
            0,
        )
        rows: list[tuple[int, str]] = []
        for row in lines[start:]:
            number, colon, rest = row.partition(":")
            if not (colon and number.isdecimal() and (rest == "" or rest.startswith(" "))):
                if row in ("", "(no newline at end of file)"):
                    continue
                break
            rows.append((int(number), rest[1:] if rest.startswith(" ") else rest))
        consecutive = all(
            later[0] == earlier[0] + 1
            for earlier, later in zip(rows, rows[1:], strict=False)
        )
        return tuple(rows) if consecutive else ()


class AntigravityCommandContextRows(PlainContextRows):
    """Antigravity's `run_command` wraps stdout after `Command output:\\n` and before `Log: file://...`."""

    marker: ClassVar[str] = "Command output:\n"
    log_trailer: ClassVar[re.Pattern[str]] = re.compile(r"\nLog: file://.*$", re.DOTALL)
    crlf: ClassVar[re.Pattern[str]] = re.compile(r"\r+\n")

    @classmethod
    def extract_output(cls, text: str) -> str:
        """Return the normalized stdout body from an Antigravity command completion record."""
        normalized = cls.crlf.sub("\n", text).replace("\r", "\n")
        offset = normalized.find(cls.marker)
        if offset < 0:
            return ""
        body = normalized[offset + len(cls.marker):]
        body = cls.log_trailer.sub("", body)
        return body.removesuffix("</SYSTEM_MESSAGE>").rstrip("\n")

    def rows(self, text: str) -> tuple[tuple[int, str], ...]:
        output = self.extract_output(text)
        return super().rows(output) if output else ()


class ToolEditSummary:
    """Own the edit_calls, reads declarations."""

    def reads(self) -> str:
        return ""

    def edit_calls(
        self, call_id: ToolCallId, at: EventTime, thread: str, problem: str
    ) -> tuple[EditCall, ...]:
        return ()


@dataclass(frozen=True)
class ToolDeclaration(ToolEditSummary, DeclaredFamily, affix="Tool"):
    family_discriminator: ClassVar[str] = "tool"
    label: ClassVar[str]

    @classmethod
    def declared_action(cls) -> type[ToolAction]:
        """The first action capability in the tool's C3 MRO."""
        return next(
            (action for base in cls.__mro__ for action in ToolAction.members if base is action),
            OtherAction,
        )

    @classmethod
    def _member_declarations(cls):
        """Acquire every tool declaration owner: the transport/tools package's modules."""
        DeclaredFamily.discover_package(tool_declarations)
        return super()._member_declarations()

    @classmethod
    def for_name(cls, name: str) -> type[ToolDeclaration] | UndeclaredTool:
        try:
            return cls.member_named(name.lower())
        except UnknownFamilyMember:
            return UndeclaredTool(name)

    @classmethod
    def parse_arguments(cls, arguments: Mapping[str, object], *, call_id: ToolCallId) -> Self:
        if cls.family_discriminator in arguments:
            raise SelectedToolDenied("Native arguments cannot contain a family selector")
        selected = {cls.family_discriminator: cls.declared_name}
        return FieldCodec.decode_bound(cls, {**selected, **arguments}, call_id=call_id)

    @classmethod
    def record(
        cls, name: str, arguments: object, *, call_id: ToolCallId
    ) -> ToolDeclaration | NoToolRecord:
        """The call decoded once as Core's tool record, or no record when Core does not decode it."""
        try:
            decoded = FieldCodec.decode(dict[str, object], arguments)
            return cls.for_name(name).parse_arguments(
                decoded, call_id=FieldCodec.decode(ToolCallId, call_id))
        except MalformedRecord, SelectedToolDenied:
            return NoToolRecord()

    def recorded_call(self, shown):
        """The shown call, carrying this record."""
        return shown.recorded(self)

    def context_read_paths(self) -> tuple[str, ...]:
        """Files whose visible text the call puts in the model's context: none unless the tool
        reads one."""
        return ()

    context_rows: ClassVar[ContextRows] = ContextRows()
    """How those files' lines appear in the call's result."""

    def digest(self) -> str:
        """What the call does in one line, enough to judge it."""
        return f"{self.declared_name} {one_line(self.reads(), 260)}"

    def call_digest(self, name: str, arguments: object) -> str:
        """A call in one line: its record's digest."""
        return self.digest()

    @classmethod
    def caption(cls, name: str, tool: ToolDeclaration | NoToolRecord) -> str:
        """A call reads as its label, then what its record names; with no record, its label."""
        reads = one_line(text := tool.reads(), len(text))
        return cls.for_name(name).label + (" " + reads if reads else "")

    @classmethod
    def result_diff(cls, result, ok):
        """Opaque metadata cannot invent edit evidence."""
        return NoToolDiff()


class NativeRequestTools(GlobalCommsExtension, ToolDeclaration, declared_name=None):
    """Schema-bearing request declarations form the native catalog."""

    @classmethod
    def _member_declarations(cls):
        cls.discover_package(served_tools)
        return super()._member_declarations()

    @classmethod
    def loads_tools(cls) -> bool:
        return False

    @classmethod
    @abstractmethod
    def schema(cls) -> dict[str, object]:
        """The declaration supplies the schema exposed to native clients."""

    @ClassFact
    def catalog(cls) -> tuple[dict[str, object], ...]:
        """Every member's schema. A schema says only what its declaration says, so the catalog
        is derived once for the declarations that exist, never again for each launch."""
        return tuple(tool.schema() for tool in cls.members_with(cls))


@dataclass(frozen=True)
class NoToolRecord(ToolEditSummary, NullMember):
    """Core did not decode the call into a tool record; its raw arguments stand."""

    def call_digest(self, name: str, arguments: object) -> str:
        return f"{name} {one_line(json.dumps(arguments), 260)}"

    def recorded_call(self, shown):
        return shown


@dataclass(frozen=True)
class UndeclaredTool(ToolDeclaration, declared_name=None):
    """An external name is visible as supplied, without becoming a declaration."""

    name: str

    @property
    def label(self) -> str:
        return self.name
