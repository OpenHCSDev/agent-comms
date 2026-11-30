"""Original identity and tags consumed by namespace delivery selection."""

from agent_comms.registry.thread_identity_source import ThreadIdentitySource


class TaggedThreadSource(ThreadIdentitySource):
    __slots__ = ()

    tags: frozenset[str]

    def channel_tags(self) -> frozenset[str]:
        """What makes this source a channel member: its tags, unless it has more."""
        return self.tags
