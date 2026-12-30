from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated

from agent_comms.cli_verbs.archive_channel import ChannelArchiveToggleCommand
from python_introspect.nominal.field_codec import Argument, TargetBound


@dataclass(frozen=True, kw_only=True)
class RestoreChannelCliCommand(ChannelArchiveToggleCommand, declared_name="restore-channel"):
    help = "Restore archived channel"
    menu_label = "Restore"
    archived: Annotated[
        bool, TargetBound(), Argument(flags=("--archived",))
    ] = False
