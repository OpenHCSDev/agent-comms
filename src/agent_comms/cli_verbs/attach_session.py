from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from typing import Annotated

from python_introspect.nominal.field_codec import Argument, WireOmitDefault

from agent_comms.cli_verbs.cli_commands import NamedTargetCliCommand
from agent_comms.cli_verbs.cli_result import CliResult
from agent_comms.cli_verbs.cli_verb import CliBus
from agent_comms.execution.process_identity import NoProcess
from agent_comms.execution.process_platform import ProcessIdentity, ProcessState
from agent_comms.execution.session_file import SessionFile


@dataclass(frozen=True)
class SessionAttachedResult(CliResult):
    attached: str
    session_file: SessionFile
    process: Annotated[ProcessState, WireOmitDefault()] = dataclasses.field(
        default_factory=NoProcess
    )


@dataclass(frozen=True, kw_only=True)
class AttachSessionCliCommand(NamedTargetCliCommand, declared_name="attach-session"):
    help = "Attach a live Pi session to a registered thread"
    session_file: Annotated[str, Argument(flags=("--session-file",))]
    process: Annotated[
        ProcessState,
        Argument(
            flags=("--pid",),
            options={"type": ProcessIdentity.pid_argument},
        ),
    ] = dataclasses.field(default_factory=NoProcess)

    def apply(self, ctx: CliBus) -> CliResult:
        current = ctx.registry.require(self.name)
        attached = ctx.threads.attach_session(
            current, self.session_file,
            process=self.process.applied(current.process_identity),
        )
        return SessionAttachedResult(attached.name, attached.session_file, attached.process_identity)
