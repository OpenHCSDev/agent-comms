"""Declared harness-session identity root, decoupled from installer machinery."""

from __future__ import annotations

from typing import ClassVar

from metaclass_registry.declared_family import DeclaredFamily



class HarnessSession(DeclaredFamily, affix="History", discovery_package="agent_comms.cli_bridges"):
    """A harness session's declared readers and bridges, selected by their capabilities.

    The root sits below the coordinator tables so a coordinator row or input origin can name
    the bridge that made a delivery attempt without importing harness installer or process
    management machinery.
    """

    harness: ClassVar[type]
