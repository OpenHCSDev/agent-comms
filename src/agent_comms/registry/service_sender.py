"""Registration shared by service-owned message senders."""

from __future__ import annotations

from typing import ClassVar

from agent_comms.messaging.bus_publication import ServiceOrigin
from agent_comms.projects.checkouts import Checkout
from agent_comms.registry.registration import Registration
from agent_comms.registry.thread_identity import ServiceThreadRole
from agent_comms.registry.threads import ServiceThread

class ServiceSender:
    sender: ClassVar[str]
    origin: ClassVar[ServiceOrigin] = ServiceOrigin()

    @classmethod
    def register(cls, registry: Registration) -> None:
        """Declare this publisher's actual lifetime before every publication.

        Operational declaration preserves the original identity/history. Presence alone
        does not prove a retained sender is still admitted or executable.
        """
        registry.declare(
            ServiceThread(
                cls.sender,
                frozenset(),
                Checkout(registry.store.path.parent),
                role=ServiceThreadRole,
            )
        )


class BusSystemSender(ServiceSender):
    """Bus-system publisher for notices, wakes, and escalations, separate from the human user."""

    sender: ClassVar[str] = "system"
