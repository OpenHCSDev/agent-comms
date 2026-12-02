"""Original identity and tags consumed by namespace delivery selection."""

from agent_comms.registry.thread_identity_source import ThreadIdentitySource


class TaggedThreadSource(ThreadIdentitySource):
    __slots__ = ()

    tags: frozenset[str]

    def personal_channels(self) -> frozenset[str]:
        """The ``##owner`` channels this source is a member of beside its tags."""
        return frozenset()

    def channel_tags(self) -> frozenset[str]:
        """What makes this source a channel member: its tags and its personal channels."""
        return self.tags | self.personal_channels()
