from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Protocol, Self, cast

from agent_comms.cli_support.named import NamedCliCommand
from agent_comms.cli_verbs.cli_command import ConfigurationCommand, TargetActionCommand
from agent_comms.cli_verbs.cli_commands import ThreadRenamedResult
from agent_comms.cli_verbs.cli_verb import CliBus
from agent_comms.messaging.channel_targets import SurroundingChannel
from agent_comms.nominal.field_codec import Argument
from agent_comms.registry.catalog_document import CatalogAccess
from agent_comms.registry.thread_management import ThreadManagement
from agent_comms.registry.thread_status import ThreadStatus
from agent_comms.registry.threads import Thread


class _ThreadsBus(Protocol):
    threads: ThreadManagement


@dataclass(frozen=True, kw_only=True)
class RenameThreadCliCommand(
    ConfigurationCommand,
    NamedCliCommand,
    TargetActionCommand[ThreadRenamedResult],
    declared_name="rename-thread",
):
    help = "Rename thread"
    menu_label = "Rename"
    display_name: Annotated[
        str, Argument(flags=("--to",), options={"help": "New thread name"})
    ]

    @classmethod
    def thread_bindings(
        cls,
        comms: CliBus,
        thread: Thread,
        status: ThreadStatus,
        channel: SurroundingChannel,
        *,
        catalog: CatalogAccess,
    ) -> tuple[Self, ...]:
        del comms, status, channel, catalog
        return (cls(name=thread.name, display_name=thread.title.otherwise(thread.name)),)

    def apply(self, ctx: CliBus) -> ThreadRenamedResult:
        result = cast(_ThreadsBus, ctx).threads.rename_thread(self.name, self.display_name)
        return ThreadRenamedResult(result.previous, result.current, result.changed)
