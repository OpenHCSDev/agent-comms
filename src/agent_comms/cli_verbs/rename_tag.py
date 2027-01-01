from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Self

from python_introspect.nominal.field_codec import Argument

from agent_comms.cli_support.command_mixins import ExactTagCliCommand
from agent_comms.cli_verbs.cli_command import TargetActionCommand
from agent_comms.cli_verbs.cli_commands import TagRenamedResult
from agent_comms.cli_verbs.cli_verb import CliBus


@dataclass(frozen=True, kw_only=True)
class RenameTagCliCommand(ExactTagCliCommand, TargetActionCommand[TagRenamedResult],
                          declared_name="rename-tag"):
    help = "Rename channel tag"
    menu_label = "Rename"
    new_name: Annotated[
        str, Argument(flags=("--to",), options={"help": "New tag name"})
    ]

    @classmethod
    def for_tag(cls, name: str) -> Self:
        return cls(name=name, new_name='')

    def apply(self, ctx: CliBus) -> TagRenamedResult:
        ctx.channels.rename_tag(self.name, self.new_name)
        return TagRenamedResult(self.name, self.new_name)
