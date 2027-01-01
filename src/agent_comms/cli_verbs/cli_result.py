"""A CLI command's result owns its exit code, reconnected targets and JSON."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import cast

from pydantic import JsonValue
from python_introspect.nominal.field_codec import FieldCodec, RecordMember, SubclassUnion

from agent_comms.cli_verbs.reply_output import ReplyOutput
from agent_comms.nominal.field_codec import PresenceExclude
from agent_comms.transport.tool_result import DeclaredReply, ToolResult


class TargetReport:
    """Own the open_targets, reconnect_targets declarations."""

    __slots__ = ()

    def reconnect_targets(self) -> tuple[str, ...]:
        return ()

    def open_targets(self) -> tuple[str, ...]:
        return ()


class ResultShower(ABC):
    """A front end that displays successful and failed command outcomes."""

    @abstractmethod
    def show_done(self, text: str, title: str) -> None: ...

    @abstractmethod
    def show_error(self, error: Exception | str, title: str) -> None: ...


class CliResult(TargetReport, DeclaredReply):
    """Every result a command returns; a result kind overrides what it decides."""

    __slots__ = ()

    def show(self, shower: ResultShower, label: str, title: str) -> None:
        shower.show_done(label, title)

    def exit_code(self) -> int:
        return 0

    def write(self, output: ReplyOutput) -> int:
        """Write this result in the form the caller asked for; its exit code."""
        output.reply(self)
        return self.exit_code()


class PresenceExcludedReply(CliResult):
    """A declared reply whose wire projection excludes presence-only fields."""

    def to_wire(self) -> object:
        return FieldCodec.project(self, PresenceExclude)


@dataclass(frozen=True)
class RegisteredResult(CliResult):
    registered: str


@dataclass(frozen=True)
class ToolCatalogResult(CliResult):
    tools: tuple[dict[str, object], ...]


class ToolCliResult(CliResult, ToolResult):
    """A result returned by both CLI commands and Core tool calls."""

    __slots__ = ()


class TargetEditResult(ToolCliResult, SubclassUnion, affix="TargetEditResult"):
    """What a thread or channel action answers. A remote UI receives it from Core and decodes
    it by shape: each member is also the CLI result it already was, with its CLI form."""

    def to_wire(self) -> dict[str, JsonValue]:
        """Where its reply and record parents meet, it answers as its declared reply record."""
        return cast(dict[str, JsonValue], ToolResult.to_wire(self))


class TargetEditRecord(RecordMember, TargetEditResult, declared_name=None):
    """A dataclass record member of TargetEditResult."""
