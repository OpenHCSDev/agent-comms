"""Resident Claude reread hook behavior, behind the existing session socket."""
from __future__ import annotations

import json
import time
from collections.abc import Mapping
from dataclasses import dataclass
from typing import ClassVar

from agent_comms.cli_bridges.hook_read_gate import GatedCall
from agent_comms.comms import Comms
from agent_comms.coordination.tables.board_delivery import ReaderBoardDelivery
from agent_comms.registry.registry_document import RegistrySnapshot
from agent_comms_hooks import ClaudeSubagentHook
from agent_comms_hooks.skill import DeckReader, DeckStart


@dataclass(frozen=True)
class ReminderCall(DeckStart, GatedCall):
    """One completed event supplies both its read result and its inline reminder."""

    every: ClassVar[int] = 5

    @classmethod
    def of(cls, record: Mapping[str, object], **context: object) -> ReminderCall:
        return (SubagentReminderCall if cls.raised_by_subagent(record) else cls).decode(record, **context)

    def owner_bus_recall(
        self, comms: Comms, snapshot: RegistrySnapshot, thread_name: str,
    ) -> tuple[str, ...]:
        """Mid-turn reminder slices do not repeat the full owner bus history block."""
        return ()

    def take(self, number: int = 0) -> tuple[str, ...]:
        return (*super().take(number),
                *ReaderBoardDelivery.lines(self.comms, self.binding.owner, time.time()))

    def taken(self, reader: DeckReader, number: int, comms: Comms,
              snapshot: RegistrySnapshot) -> tuple[str, ...]:
        deck = self.deck(reader)
        if not deck.exists():
            taken = self.widened(reader, comms, snapshot)
        elif not number or number % self.every:
            taken = ()
        else:
            slices = json.loads(deck.read_text(encoding="utf-8"))
            taken = (slices[(number // self.every - 1) % len(slices)],)
        return taken + reader.deaf(self.session_id)


@dataclass(frozen=True)
class SubagentReminderCall(ClaudeSubagentHook, ReminderCall):
    """A completed subagent call updates only its own deal and counter."""
