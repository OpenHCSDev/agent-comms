from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated

from python_introspect.nominal.field_codec import Argument, Normalize

from agent_comms.cli_support.command_mixins import ConstraintPinnedResult, OriginalConstraintPin
from agent_comms.cli_verbs.cli_commands import _message_reference
from agent_comms.cli_verbs.cli_result import CliResult
from agent_comms.cli_verbs.cli_verb import CliBus
from agent_comms.messaging.message_reference import MessageReference
from agent_comms.messaging.messages import Message


@dataclass(frozen=True, kw_only=True)
class PinConstraintCliCommand(OriginalConstraintPin, declared_name="pin-constraint"):
    help = "Pin a checked original human message for its recipient"
    source: Annotated[
        MessageReference,
        Normalize(_message_reference),
        Argument(flags=("--source",), options={"help": "Original sequence:message_id"}),
    ]

    def pin_original(self, ctx: CliBus, source: MessageReference) -> Message:
        return ctx.messaging.pin_user_constraint(self.thread, source, worktree=self.worktree)

    def apply(self, ctx: CliBus) -> CliResult:
        return ConstraintPinnedResult(self.pin_original(ctx, self.source).reference, self.source)
