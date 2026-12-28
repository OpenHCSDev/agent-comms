"""The thread's coding child, and the prompts that run on it."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from agent_comms.comms import Comms
from agent_comms.registry.threads import Thread
from agent_comms.registry.thread_catalog import ThreadCatalog
from agent_comms.team.pi_rule_gate import PiRuleGate
from agent_comms.transport.native_tool_mode import NativeToolMode
from agent_comms.transport.native_tool_transport import (
    GatedToolTransport,
    UnboundToolTransport,
)
from agent_comms.transport.native_tools import NativeToolDeclaration


@dataclass(frozen=True, kw_only=True)
class CodingChild:
    """The thread whose coding child runs a prompt."""

    comms: Comms
    thread: Thread


@dataclass(frozen=True)
class CodingChildMode(NativeToolMode):
    """A prompt on the thread's coding child. The child loads every declared tool once and
    each prompt allows what its member names, so a tool-less ask and the coding answer after
    it share the child. Launching one child per member cost two Pi starts per channel
    message, about 2 CPU-seconds each."""

    owner: CodingChild

    def launch_arguments(self, package: Path) -> tuple[str, ...]:
        return (
            *NativeToolDeclaration.extension_arguments(package),
            *ThreadCatalog.launch_flags(self.owner.thread, self.owner.comms.root),
        )


class ToollessMode(CodingChildMode):
    """No model tools; authenticated private context still belongs to the Core thread."""

    def allowed_tools(self) -> tuple[str, ...]:
        return ()

    async def open_transport(self, turn, ownership) -> UnboundToolTransport:
        return await GatedToolTransport.open(
            turn, ownership, PiRuleGate.of(self.owner.comms, self.owner.thread))

    def or_else(self, factory: Callable[[], NativeToolMode]) -> NativeToolMode:
        return factory()
