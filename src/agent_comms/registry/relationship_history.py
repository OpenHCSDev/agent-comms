from __future__ import annotations

from dataclasses import dataclass

from agent_comms.messaging.bus import BusSnapshot
from agent_comms.messaging.bus_publication import Delivered
from agent_comms.messaging.messages import BusRecord, Message, MessageInput, MessageRole
from agent_comms.registry.relationship_source import RelationshipSource


@dataclass(frozen=True, slots=True)
class RelationshipHistoryWindow:
    """Two projections of the same bounded, committed bus snapshot.

    The caller holds the source's reading context for this window's lifetime.
    Thread groups need only the newest sender/target pair; channel recipients
    can differ between messages of that pair and require the original records.
    """

    source: BusSnapshot
    after: int
    through: int

    @classmethod
    def capture(cls, source: BusSnapshot, size: int) -> RelationshipHistoryWindow:
        through = source.revision()
        return cls(source, through - size, through)

    @property
    def limited(self) -> bool:
        return self.after > 0

    def thread_messages(self) -> tuple[Message, ...]:
        return self.source.newest_per_conversation(
            MessageInput.render(MessageRole.stored_conversations()), (),
            after=self.after, through=self.through,
        )

    def records(self) -> tuple[BusRecord, ...]:
        selected = self.source.scoped_page(
            MessageRole.stored_conversations(), (),
            lower=self.after, upper=self.through + 1,
            limit=self.through - self.after,
        )
        return self.source.records(message.seq for message in selected)

    def deliveries(self) -> tuple[Delivered, ...]:
        """Only frozen audiences count; public-only records supply no recipients."""
        return tuple(delivery for record in self.records() for delivery in record.deliveries())


class RecentRelationshipHistory:
    """Read recent committed relationship history."""

    RECENT_MESSAGES = 512
    views: RelationshipSource

    def _recent_messages(self) -> tuple[tuple[Message, ...], bool]:
        """Keep the thread projection's sender/target fast path."""
        with self.views.bus.bus.reading() as source:
            history = RelationshipHistoryWindow.capture(source, self.RECENT_MESSAGES)
            return history.thread_messages(), history.limited
