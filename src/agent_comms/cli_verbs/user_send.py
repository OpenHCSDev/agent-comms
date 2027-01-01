from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated

from python_introspect.nominal.field_codec import Argument

from agent_comms.cli_support.command_mixins import PublishingCliCommand
from agent_comms.cli_verbs.cli_commands import UserMessageSentResult, WorktreeArgument
from agent_comms.cli_verbs.cli_result import CliResult
from agent_comms.cli_verbs.cli_verb import CliBus
from agent_comms.messaging.channel_targets import CommandTarget


@dataclass(frozen=True, kw_only=True)
class UserSendCliCommand(WorktreeArgument, PublishingCliCommand, declared_name="user-send"):
    help = "Send as the human user to a thread (DM), #channel, or #all"
    target: Annotated[str, Argument(flags=("--to",))]
    body: Annotated[str, Argument(flags=("--body",))]

    def publish(self, ctx: CliBus) -> CliResult:
        message = ctx.messaging.send_user_message(CommandTarget.named(self.target), self.body, worktree=self.worktree)
        return UserMessageSentResult(message.reference)
