"""How the command line prints a reply: the declared wire record, or its compact text."""

from __future__ import annotations

import argparse
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import ClassVar, TextIO

from metaclass_registry.declared_family import DeclaredFamily

from agent_comms.nominal.compact_text import CompactText
from python_introspect.nominal.field_codec import FieldCodec


class PrintedReply(CompactText, ABC):
    """What a command prints, a result or a refusal: its wire record and its compact text."""

    __slots__ = ()

    @abstractmethod
    def to_wire(self) -> object: ...


@dataclass(frozen=True)
class ReplyOutput(DeclaredFamily, affix="ReplyOutput"):
    """The caller's stream and the form replies take on it. Every command hands its reply
    here, so no command knows which form was asked for. A member's name is its flag."""

    stream: TextIO
    help: ClassVar[str]

    def reply(self, reply: PrintedReply) -> None:
        self.line(self.form(reply))

    def line(self, text: str) -> None:
        print(text, file=self.stream, flush=True)

    @abstractmethod
    def form(self, reply: PrintedReply) -> str: ...

    @classmethod
    def add_flags(cls, parser: argparse.ArgumentParser) -> None:
        for member in cls.members_with(cls):
            parser.add_argument(
                f"--{member.declared_name}", dest="reply_output", action="store_const",
                const=member, default=argparse.SUPPRESS, help=member.help)


class JsonReplyOutput(ReplyOutput):
    """One line of JSON, which other programs decode."""

    help = "Print the declared result as one line of JSON, for a program to decode"

    def form(self, reply: PrintedReply) -> str:
        return FieldCodec.compact(reply.to_wire())


class TextReplyOutput(ReplyOutput):
    """The text a tool call's model reads."""

    help = "Print the result as compact text (the default at the command line)"

    def form(self, reply: PrintedReply) -> str:
        return reply.compact_text()
