from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from typing import Annotated

from python_introspect.nominal.field_codec import Argument, Normalize

from agent_comms.cli_verbs.cli_commands import NamedTargetCliCommand, _tags
from agent_comms.cli_verbs.cli_result import CliResult, RegisteredResult
from agent_comms.cli_verbs.cli_verb import CliBus
from agent_comms.execution.process_identity import NoProcess
from agent_comms.execution.process_platform import ProcessIdentity, ProcessState
from agent_comms.projects.checkouts import Checkout
from agent_comms.registry.thread_text import NoParent, NoThreadText, ThreadParent, ThreadText
from agent_comms.registry.threads import ExternalThread, Thread


@dataclass(frozen=True, kw_only=True)
class RegisterCliCommand(NamedTargetCliCommand):
    help = "Register a thread"
    worktree: Annotated[Checkout, Argument(flags=("--worktree",))]
    tags: Annotated[
        frozenset[str],
        Normalize(_tags),
        Argument(flags=("--tags",)),
    ] = dataclasses.field(default_factory=frozenset)
    parent: Annotated[ThreadParent, Argument(flags=("--parent",))] = NoParent()
    task: Annotated[ThreadText, Argument(flags=("--task",))] = NoThreadText()
    process: Annotated[
        ProcessState,
        Argument(
            flags=("--pid",),
            options={"type": ProcessIdentity.pid_argument},
        ),
    ] = dataclasses.field(default_factory=NoProcess)
    execution: Annotated[
        type[Thread],
        Argument(
            flags=("--execution",),
        ),
    ] = ExternalThread

    def apply(self, ctx: CliBus) -> CliResult:

        thread = self.execution(
            name=self.name,
            tags=self.tags,
            worktree=self.worktree,
            parent=self.parent,
            task=self.task,
            process_identity=self.process,
        )
        ctx.registry.declare(thread)
        return RegisteredResult(self.name)
