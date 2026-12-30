"""Lightweight nominal rule-deal contracts safe for cold execution and sidebar imports."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Self

from agent_comms.execution.pi_counts import PiCount


class UndealtContract(ABC):
    """Nominal contract for an undealt session record configured by a model provider."""

    @abstractmethod
    def disabled(self) -> Self: ...


class RedealsContract(ABC):
    """Nominal contract for a rule deal that renews across starts, compactions, and crossings."""

    @abstractmethod
    def redeal_compacted(self, compacted_at: str, retained: PiCount) -> None: ...
