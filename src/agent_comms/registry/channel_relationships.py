"""Channel history relates recorded senders to their frozen recipients."""

from __future__ import annotations

from dataclasses import dataclass

from agent_comms.messaging.message_reference import MessageReference
from agent_comms.messaging.messages import Message
from agent_comms.messaging.read_basis import MessageDisplayScope
from agent_comms.nominal.field_codec import ThreadLookup
from agent_comms.registry.relationship_history import RelationshipHistoryWindow
from agent_comms.registry.relationship_store import (
    FrozenPersonEntry,
    FrozenUnavailableEntry,
    NamedEntry,
    RelationshipEntry,
)
from agent_comms.registry.thread_views import ThreadView


@dataclass(frozen=True, slots=True)
class ChannelRelationshipRows:
    inbound: dict[str, RelationshipEntry]
    outbound: dict[str, RelationshipEntry]
    unscored_recipient_history: tuple[MessageReference, ...]
    history_messages: int


@dataclass(frozen=True, slots=True)
class ChannelRelationshipHistory:
    people: dict[ThreadLookup, ThreadView]

    def entry(self, lookup: ThreadLookup, name: str, message: Message) -> RelationshipEntry:
        detail = f"{message.sender} → {message.target}\n{message.body[:240]}"
        if lookup in self.people:
            person = self.people[lookup]
            return FrozenPersonEntry(
                person.thread.name, message.seq, message.timestamp, detail,
                lookup=lookup, person=person,
            )
        return FrozenUnavailableEntry(
            name, message.seq, message.timestamp, detail, lookup=lookup,
        )

    def read(self, history: RelationshipHistoryWindow,
             scope: MessageDisplayScope) -> ChannelRelationshipRows:
        inbound: dict[str, RelationshipEntry] = {}
        outbound: dict[str, RelationshipEntry] = {}
        unscored: list[MessageReference] = []
        count = 0
        for record in reversed(history.records()):
            for message in record.messages():
                if not scope.includes(message):
                    continue
                count += 1
                frozen = record.deliveries()
                if not frozen:
                    # Public history supplies a sender name, never an audience or incarnation.
                    entry = NamedEntry(message.sender, message.seq, message.timestamp,
                                       f"{message.sender} → {message.target}\n{message.body[:240]}")
                    inbound.setdefault(entry.identity, entry)
                    unscored.append(message.reference)
                for delivery in frozen:
                    sender = self.entry(delivery.sender_lookup, message.sender, message)
                    inbound.setdefault(sender.identity, sender)
                    for recipient in delivery.recipients:
                        entry = self.entry(recipient.recipient_lookup,
                                           recipient.canonical_thread, message)
                        outbound.setdefault(entry.identity, entry)
        return ChannelRelationshipRows(inbound, outbound, tuple(unscored), count)
