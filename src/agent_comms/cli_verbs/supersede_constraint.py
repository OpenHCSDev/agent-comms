from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated

from python_introspect.nominal.field_codec import Argument, Normalize

from agent_comms.cli_support.command_mixins import ConstraintSupersededResult
from agent_comms.cli_verbs.cli_commands import (
    WorktreeArgument,
    _message_reference,
)
from agent_comms.cli_verbs.cli_result import CliResult
from agent_comms.cli_verbs.cli_verb import CliBus, CliCommand
from agent_comms.messaging.channel_targets import CommandTarget
from agent_comms.messaging.message_reference import MessageReference
from agent_comms.task_attachments.task_sources import CorrectionTaskChange, UserTaskSupersession


@dataclass(frozen=True, kw_only=True)
class SupersedeConstraintCliCommand(
    WorktreeArgument, CliCommand, declared_name="supersede-constraint"
):
    help = "Publish a human's exact replacement for an authored constraint"
    thread: Annotated[str, Argument(flags=("thread",))]
    source: Annotated[
        MessageReference,
        Normalize(_message_reference),
        Argument(flags=("--source",)),
    ]
    body: Annotated[str, Argument(flags=("--body",))]

    def apply(self, ctx: CliBus) -> CliResult:
        message = ctx.messaging.send_user_message(CommandTarget.named(self.thread), self.body, worktree=self.worktree,
            task=UserTaskSupersession(CorrectionTaskChange(self.source)))
        return ConstraintSupersededResult(message.reference)
