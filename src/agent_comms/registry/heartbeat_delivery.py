"""Per-thread heartbeat publication, independent of membership and observation."""

from collections.abc import Callable

from agent_comms.nominal.declared_family import DeclaredFamily


class HeartbeatDelivery(DeclaredFamily, affix="HeartbeatDelivery"):
    """An observed board needs no bus publication by default."""

    @classmethod
    def publish[Publication](cls, operation: Callable[[], Publication]) -> tuple[Publication, ...]:
        return ()

    @classmethod
    def publishes(cls) -> bool:
        return False

    @classmethod
    def published_entries(cls, owner, announced):
        """Select newly changed team pings only when this delivery policy publishes updates."""
        return ()


class OnHeartbeatDelivery(HeartbeatDelivery):
    """Execute the packet owner's publication, retaining its notice or wake behavior."""

    @classmethod
    def publish[Publication](cls, operation: Callable[[], Publication]) -> tuple[Publication, ...]:
        return (operation(),)

    @classmethod
    def publishes(cls) -> bool:
        return True

    @classmethod
    def published_entries(cls, owner, announced):
        return tuple((ping for ping in owner.handled if announced.get(ping.key) != ping))


class OffHeartbeatDelivery(HeartbeatDelivery):
    """The observation and HUD remain current; no bus message is created."""
