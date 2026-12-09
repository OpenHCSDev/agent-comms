from __future__ import annotations

import os
from pathlib import Path

from agent_comms.execution.acp_extension import CoordinationChangedUpdate
from agent_comms.execution.process_identity import ProcessIdentity
from agent_comms.registry.agent_activity import AgentActivity
from agent_comms.registry.registration import Registration
from agent_comms.registry.thread_management import ThreadManagement


class ThreadConfiguration:
    """Joins a declared thread, its resolved model and its observed context usage."""

    def __init__(self, root: Path, registry: Registration, threads: ThreadManagement,
                 agents: AgentActivity) -> None:
        self.root, self.registry, self.threads, self.agents = root, registry, threads, agents

    def answer(self, name: str) -> CoordinationChangedUpdate:
        """The pick a picker marks current is the model the thread runs: a CLI inbox thread's
        is the model its CLI reported (that CLI's provider), not plain CLI inbox."""
        thread = self.registry.require(name)
        info = self.agents.agent_info_of(thread.name)
        connection = self.threads.connection(thread.name)
        return CoordinationChangedUpdate(
            thread.incarnation.require_recorded(),
            str(self.root.resolve()),
            ProcessIdentity.capture(os.getpid()),
            thread.worktree,
            str(connection.running_model),
            thread.thinking_level.wire_value(),
            thread.display_title,
            info.context_reading(),
            thread.model,
            connection,
        )
