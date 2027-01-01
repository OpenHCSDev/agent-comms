from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from typing import Annotated

from python_introspect.nominal.field_codec import Argument, FieldCodec, Normalize

from agent_comms.cli_verbs.cli_commands import NamedTargetCliCommand
from agent_comms.cli_verbs.cli_result import CliResult
from agent_comms.cli_verbs.cli_verb import CliBus
from agent_comms.registry.thread_views import CountedRead, InboxRead, UncountedRead
from agent_comms.transport.owner_requests import NativeChildProcessReply


@dataclass(frozen=True, kw_only=True)
class ThreadCliCommand(NamedTargetCliCommand):
    help = "Detail for one thread"
    read: Annotated[
        InboxRead,
        Normalize(dict),
        Argument(
            flags=("--no-pending",),
            options={
                "help": "Skip the inbox count for fast metadata reads",
                "action": "store_const",
                "const": FieldCodec.encode(UncountedRead()),
            },
        ),
    ] = dataclasses.field(default_factory=CountedRead)

    def apply(self, ctx: CliBus) -> CliResult:
        record = ctx.views.thread_detail(self.name, self.read)
        return dataclasses.replace(
            record,
            native_process_identity=NativeChildProcessReply.read(ctx.root, record.thread).process,
        )
