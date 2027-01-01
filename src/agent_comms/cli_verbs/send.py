from __future__ import annotations

from dataclasses import dataclass, field
from typing import Annotated

from python_introspect.nominal.field_codec import Argument

from agent_comms.cli_support.command_mixins import PublishingCliCommand
from agent_comms.cli_verbs.cli_verb import CliBus
from agent_comms.cli_verbs.send_request import SendRequest
from agent_comms.messaging.send_result import MessageSentResult


@dataclass(frozen=True, kw_only=True)
class SendCliCommand(SendRequest, PublishingCliCommand):
    # A bare annotation would inherit SendRequest's default; field() keeps --from required.
    sender: Annotated[str, Argument(flags=("--from",))] = field()

    def publish(self, ctx: CliBus) -> MessageSentResult:
        return MessageSentResult(self.sent(ctx))
