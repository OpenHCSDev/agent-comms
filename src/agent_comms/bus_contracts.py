"""Zero-dependency nominal bus subsystem contracts.

Concrete server owners (``Registration``, ``AgentActivity``, ``MessageBus``,
``Goals``, ``Messaging``, ``Transcripts``) inherit these ABCs so client-side
context contracts accept them without importing concrete server modules or
forming import cycles through registry/notification modules.
"""

from __future__ import annotations

from abc import ABC
from pathlib import Path


class BusRoot(ABC):
    """A bus attachment exposing its root path."""

    __slots__ = ()
    root: Path


class BusRegistry(ABC):
    """Thread registry owner contract, implemented by Registration."""

    __slots__ = ()


class RegistryBus(BusRoot):
    """A bus attachment exposing its root path and thread registry."""

    __slots__ = ()
    registry: BusRegistry


class BusAgents(ABC):
    """Thread activity owner contract, implemented by AgentActivity."""

    __slots__ = ()


class BusMessages(ABC):
    """Message store owner contract, implemented by MessageBus."""

    __slots__ = ()


class BusGoals(ABC):
    """Goal and order owner contract, implemented by Goals."""

    __slots__ = ()


class BusMessaging(ABC):
    """Message sending owner contract, implemented by Messaging."""

    __slots__ = ()


class BusTranscripts(ABC):
    """Transcript store owner contract, implemented by Transcripts."""

    __slots__ = ()
