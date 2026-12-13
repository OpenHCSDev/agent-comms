"""The one-use inbox watch URL returned by comms_watch across MCP and CLI."""

from __future__ import annotations

import time
from dataclasses import dataclass

from agent_comms.cli_verbs.cli_result import CliResult
from agent_comms.transport.tool_result import ToolResult


@dataclass(frozen=True)
class InboxWatchUrl(ToolResult, CliResult):
    """Where to open this thread's push; it opens once and only until it expires."""

    url: str
    expires_at: float

    def compact_text(self) -> str:
        remaining = max(0, int(self.expires_at - time.time()))
        return f"Watch URL: {self.url} (expires in {remaining}s)"
