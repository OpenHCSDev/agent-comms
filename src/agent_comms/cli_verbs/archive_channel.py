from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Self

from agent_comms.cli_verbs.cli_verb import NamedCliCommand
from agent_comms.cli_verbs.archive import ArchiveCliCommand
from agent_comms.cli_verbs.cli_command import MultiTargetActionCommand
from agent_comms.cli_verbs.cli_verb import CliBus, CliCommand
from agent_comms.messaging.channels import Channel
from python_introspect.nominal.field_codec import Argument, TargetBound
from agent_comms.projects.checkouts import Checkout
from agent_comms.registry.catalog_document import CatalogAccess
from agent_comms.registry.registry_document import RegistrySnapshot, ResolvedChannel


@dataclass(frozen=True, kw_only=True)
class ChannelArchiveToggleCommand(
    NamedCliCommand,
    MultiTargetActionCommand[Channel],
    declared_name=None,
):
    archived: Annotated[
        bool, TargetBound(), Argument(flags=("--archived",))
    ] = True

    @classmethod
    def channel_bindings(cls, comms: CliBus, resolved: ResolvedChannel, *, project: Checkout, snapshot: RegistrySnapshot, catalog: CatalogAccess) -> tuple[Self, ...]:
        return (cls(name=resolved.channel.name),) if resolved.channel.can_set_archived(cls.archived) else ()

    def confirmation(self) -> str:
        return (f"Archive {self.name}? Hide the channel without removing threads, tags or history. It can be restored."
                if self.archived else '')

    def apply(self, ctx: CliBus) -> Channel:
        return ctx.channels.set_channel_archived(self.name, self.archived)


@dataclass(frozen=True, kw_only=True)
class ArchiveChannelCliCommand(ChannelArchiveToggleCommand, declared_name="archive-channel"):
    help = "Archive channel"
    menu_label = "Archive"

    @classmethod
    def catalog_declaration(cls) -> type[CliCommand]:
        return ArchiveCliCommand
