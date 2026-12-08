"""Thread archiving over the live registry and activity stores, independent of lifecycle."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from functools import partial

from agent_comms.registry.agent_activity import AgentActivity
from agent_comms.registry.registration import Registration
from agent_comms.registry.registry_store import RegistryEdit
from agent_comms.registry.threads import Thread
from agent_comms.transport.bus_contracts import BusThreads


class ThreadArchiver(BusThreads):
    """Shared thread-archiving owner inherited by ThreadManagement and team clients."""

    registry: Registration
    agents: AgentActivity

    def archive(self, name: str) -> None:
        """Hide a stopped participant from presence while retaining messages."""
        with self.registry.store.editing() as edit:
            self._archive_in(edit, (edit.document.require(name),))

    def _archive_in(self, edit: RegistryEdit, originals: Sequence[Thread]) -> None:
        edit.document.archive_originals(originals)
        edit.commit()
        edit.released.append(partial(self.agents.runtime_info.remove_threads, originals))


@dataclass(frozen=True, slots=True)
class RegisteredThreadArchiver(ThreadArchiver):
    """Standalone thread archiver bound to one registry and activity store."""

    registry: Registration
    agents: AgentActivity
