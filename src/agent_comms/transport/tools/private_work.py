"""The private-work archive operation; ordinary file tools cannot rewrite archives."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Annotated

from python_introspect.nominal.field_codec import PathText

from agent_comms.transport.request import ToolRequest, tool_field
from agent_comms.transport.tool_result import ToolResult


@dataclass(frozen=True)
class PrivateWorkArchiveResult(ToolResult):
    archive: Annotated[Path, PathText]


@dataclass(frozen=True, kw_only=True)
class CommsArchivePrivateWorkTool(ToolRequest[PrivateWorkArchiveResult]):
    label = "Archive private work"
    description = (
        "Retain a file or directory as a fresh private .tar archive outside repository source. "
        "The source stays in place, symlinks are retained without following them, and existing "
        "archives are never replaced. Ordinary Write/Edit tools still cannot alter archives."
    )
    source: Annotated[Path, PathText, *tool_field("Absolute path of a file or directory to retain without moving")]
