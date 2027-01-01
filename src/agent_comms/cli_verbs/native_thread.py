from __future__ import annotations

from dataclasses import dataclass

from python_introspect.nominal.field_codec import FieldCodec

from agent_comms.cli_support.command_mixins import NamedThreadCliCommand
from agent_comms.cli_verbs.cli_inbox import ThreadExecutionResult
from agent_comms.cli_verbs.cli_verb import CliBus, CliCommand
from agent_comms.registry.threads import ExternalOwnerCommand, OwnerLifecycleControl


@dataclass(frozen=True, kw_only=True)
class NativeThreadCliCommand(
    ExternalOwnerCommand,
    OwnerLifecycleControl,
    NamedThreadCliCommand,
    CliCommand[ThreadExecutionResult],
    declared_name="native-thread",
):
    help = "Switch an independent CLI-inbox thread onto native Pi without changing its identity"

    def apply(self, ctx: CliBus) -> ThreadExecutionResult:
        threads = ctx.threads
        prior_session = threads.registry.require(self.name).session_file
        switched = threads.switch_to_native(self.name)
        return ThreadExecutionResult(
            thread=switched.name,
            execution=FieldCodec.encode(type(switched)),
            session_preserved=(
                switched.session_file == prior_session and switched.runtime.is_resumable()
            ),
        )
