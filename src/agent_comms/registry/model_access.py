"""Model-pick access belongs to the connection, not to an observed model name."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Never

from agent_comms.errors import RelationViolationError


class ModelPickAccess:
    """Native threads may pick models and launch another harness."""

    __slots__ = ()

    def available_model_picks[Pick](self, picks: Iterable[Pick]) -> tuple[Pick, ...]:
        return tuple(picks)

    def require_model_pick(self) -> None:
        """Require a model-changing control on this connection."""

    def model_pick_notice(self) -> str:
        return ""


class UnsupportedCliModelAccess(ModelPickAccess):
    """The current CLI bridges deliver input, but expose no live model-switch control."""

    __slots__ = ()

    def available_model_picks[Pick](self, picks: Iterable[Pick]) -> tuple[Pick, ...]:
        return ()

    def require_model_pick(self) -> Never:
        raise RelationViolationError(self.model_pick_notice())

    def model_pick_notice(self) -> str:
        return (
            "This CLI inbox has no live model-switch control. "
            "Change the model in the CLI itself."
        )
