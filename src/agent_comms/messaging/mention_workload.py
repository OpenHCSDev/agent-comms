"""Recorded work and available peers returned with an ordinary send."""

from dataclasses import dataclass

from agent_comms.nominal.compact_text import CompactText
from agent_comms.registry.thread_identity import ThreadIncarnation


@dataclass(frozen=True)
class MentionedWork:
    holder: ThreadIncarnation
    active_items: int


@dataclass(frozen=True)
class MentionWorkload(CompactText):
    busy: tuple[MentionedWork, ...] = ()
    available: tuple[ThreadIncarnation, ...] = ()

    def notices(self) -> tuple[str, ...]:
        if not self.busy:
            return ()
        holders = ", ".join(f"{item.holder.name}: {item.active_items} active items" for item in self.busy)
        peers = ", ".join(peer.name for peer in self.available) or "none"
        return (f"Mentioned teammates already hold work: {holders}. "
                f"Available in this channel: {peers}. Take independent work or reroute it.",)

    def compact_text(self) -> str:
        return "\n".join(self.notices())
