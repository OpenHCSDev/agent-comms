"""The existing stream and harness capabilities consumed by portable import."""

from __future__ import annotations

from abc import abstractmethod
from collections.abc import AsyncIterator

from agent_comms.cli_bridges.runtime_updates import RuntimeUpdate
from agent_comms.execution.harness_session import HarnessSession


class ImportHistorySource(HarnessSession, declared_name=None):
    """An original harness session that can supply its retained transcript updates."""

    @abstractmethod
    def history(self) -> AsyncIterator[RuntimeUpdate]:
        """Read a session's past, oldest first."""
