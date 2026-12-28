"""Model-pick access belongs to the connection, not to an observed model name."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Never

from agent_comms.errors import RelationViolationError


class ModelPickAccess:
    """Model-pick access belongs to the connection, not to an observed model name."""

    __slots__ = ()

    def admits_live_cli(self, harness: object) -> bool:
        """Whether this connection is a live CLI inbox running ``harness``."""
        del harness
        return False

    def available_model_picks[Pick](self, picks: Iterable[Pick]) -> tuple[Pick, ...]:
        return tuple(picks)

    def require_model_pick(self) -> None:
        """Require a model-changing control on this connection."""

    def model_pick_notice(self) -> str:
        return ""


class UnsupportedCliModelAccess(ModelPickAccess):
    """A CLI inbox has no live remote model-switch control, but can still fork onto a native backend."""

    __slots__ = ()

    def require_model_pick(self) -> Never:
        raise RelationViolationError(self.model_pick_notice())

    def model_pick_notice(self) -> str:
        return (
            "This CLI inbox has no live model-switch control. "
            "Pick a native model to fork onto a native backend."
        )
