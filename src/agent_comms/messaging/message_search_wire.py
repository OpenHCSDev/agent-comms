"""Lightweight wire types for full-text message search across the bus."""

from __future__ import annotations

from dataclasses import dataclass

from agent_comms.nominal.field_codec import FrozenRecordMember
from agent_comms.transport.tool_result import ToolResult


@dataclass(frozen=True)
class MessageSearchHit(FrozenRecordMember):
    """One matching message returned by ``CommsSearchMessagesTool``."""

    seq: int
    message_id: str
    sender: str
    target: str
    timestamp: str
    snippet: str


@dataclass(frozen=True)
class MessageSearchResult(ToolResult):
    """Bounded newest-first search hits over bus history."""

    query: str
    target: str
    hits: tuple[MessageSearchHit, ...] = ()
    scanned: int = 0
