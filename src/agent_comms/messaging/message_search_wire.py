"""Lightweight wire types for full-text message search across the bus."""

from __future__ import annotations

from dataclasses import dataclass

from python_introspect.nominal.field_codec import FrozenRecordMember

from agent_comms.messaging.message_reference import MessageReference
from agent_comms.transport.tool_result import ToolResult


@dataclass(frozen=True)
class MessageSearchHit(MessageReference, FrozenRecordMember):
    """One matching message returned by ``CommsSearchMessagesTool``."""

    sender: str
    target: str
    timestamp: str
    snippet: str

    def compact_text(self) -> str:
        return f"{self.name} · {self.sender} -> {self.target} · {self.timestamp}: {self.snippet}"


@dataclass(frozen=True)
class MessageSearchResult(ToolResult):
    """Bounded newest-first search hits over bus history."""

    query: str
    target: str
    hits: tuple[MessageSearchHit, ...] = ()
    scanned: int = 0
