"""External CLI-inbox execution as a real AgentBackend.

CLI-inbox threads are driven by external CLI/MCP sessions (Claude Code, Codex,
Antigravity, etc.) through Core's inbox watch and external transcript store rather
than a Core-launched Pi RPC child. Declaring ``CliInboxBackend`` here puts CLI
inboxes under the same ``AgentBackend`` capability hierarchy (``Forks``,
``RuntimeLocation``) as ``PiNativeBackend`` and ``PiDurableBackend``.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Self

from agent_comms.execution.agent_backend import (
    AgentBackend,
    BackendDeclarationError,
    ExplicitlyRegisteredBackend,
    FailedCompaction,
    Forks,
    NewThreadBackend,
    OwnedInboxReader,
    RuntimeLocation,
)
from agent_comms.execution.launch_runtime import LaunchRuntime
from agent_comms.execution.unstarted_runtime import UnwrittenRuntimeLocation
from agent_comms.nominal.field_codec import AcpSessionId


@dataclass(frozen=True)
class CliInboxRuntime(UnwrittenRuntimeLocation):
    """Runtime location for a CLI-inbox thread.

    ``path`` is empty for a pure CLI inbox, or holds a preserved native Pi session
    path retained across a ``NativeThread`` -> ``ExternalThread`` switch so delete
    still frees the file and switching back can resume it. External transcript items
    always remain the thread's active history source while on this backend.
    """

    path: str = ""

    async def compact(self, operation):
        return FailedCompaction("A CLI-inbox thread compacts in its own CLI session.")

    def new_location(self, root, worktree) -> CliInboxRuntime:
        return CliInboxRuntime()

    def fork_session_path(self, root: Path, worktree: Path) -> tuple[type[AgentBackend], str]:
        native = NewThreadBackend.selected()
        return (native, native.new_location(root, worktree).read_key)

    def storage_files(self):
        if not self.path:
            return ()
        return NewThreadBackend.selected().location_type(self.path).storage_files()


class CliInboxBackend(Forks, ExplicitlyRegisteredBackend):
    """External CLI/MCP inbox backend: reads/publishes external transcripts and forks directly."""

    location_type = CliInboxRuntime
    event_kinds = frozenset()

    @classmethod
    def untaken_owned_inbox[Snapshot, After, Bounds, Message](
        cls,
        bus: OwnedInboxReader[Snapshot, After, Bounds, Message],
        thread,
        snapshot: Snapshot,
        *,
        after: After,
        bounds: Bounds,
    ) -> tuple[Message, ...]:
        """External CLI-inbox sessions poll their own inbox rather than a Core worker drain."""
        del bus, thread, snapshot, after, bounds
        return ()

    @classmethod
    def for_worker(cls, runner, session_id: AcpSessionId) -> Self:
        raise BackendDeclarationError(
            "CliInboxBackend runs in an external CLI session, not inside a native turn worker."
        )

    @classmethod
    def new_location(cls, root, worktree) -> CliInboxRuntime:
        return CliInboxRuntime()

    @classmethod
    def unstarted_location(
        cls, fallback: Callable[[type[AgentBackend]], RuntimeLocation],
    ) -> RuntimeLocation:
        return CliInboxRuntime()

    @classmethod
    def configured_for(cls, provider) -> type[AgentBackend]:
        del provider
        return cls

    @classmethod
    async def fork(
        cls, parent, launcher: str, runtime: LaunchRuntime, root: Path,
    ) -> RuntimeLocation:
        """A CLI-inbox fork inherits its parent's transcript history through ForkedParent."""
        return CliInboxRuntime()
