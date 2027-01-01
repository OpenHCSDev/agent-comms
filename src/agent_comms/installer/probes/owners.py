from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from io import StringIO
from pathlib import Path
from typing import Annotated

from python_introspect.nominal.field_codec import FieldCodec, PathText

from agent_comms.cli_verbs.cli_command import TargetBatchResult
from agent_comms.cli_verbs.reply_output import JsonReplyOutput, ReplyOutput
from agent_comms.comms import wire
from agent_comms.execution.owner_restart import OwnerRestartRequest
from agent_comms.installer.interpreter_operation import RuntimeProbe
from agent_comms.installer.owner_starts import OwnerStart
from agent_comms.installer.probes.commands import CliCommandProbe


class OwnerActionsProbe(CliCommandProbe):
    """The selected runtime decodes its own batch before emitting owner reports."""

    def execute(self, arguments: Sequence[str], output: ReplyOutput) -> int:
        command_output = StringIO()
        super().execute(arguments, JsonReplyOutput(command_output))
        batch = FieldCodec.decode(TargetBatchResult, FieldCodec.parse(command_output.getvalue()))
        owners = tuple(outcome.owner_start() for outcome in batch.outcomes)
        output.line(FieldCodec.compact(FieldCodec.encode(owners, tuple[OwnerStart, ...])))
        return 0


@dataclass(frozen=True)
class RunningOwnersProbe(RuntimeProbe[list[str]]):
    root: Annotated[Path, PathText]

    def run(self) -> list[str]:
        snapshot = wire(self.root).registry.snapshot()
        return [thread.name for thread in OwnerRestartRequest().scope.threads(snapshot)]
