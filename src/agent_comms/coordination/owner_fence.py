"""Attempt authority bound to an owner generation and revision."""

from __future__ import annotations

import secrets
from dataclasses import dataclass

from python_introspect.nominal.text_digest import TextDigest

from agent_comms.coordination.contracts import (
    MAX_IDENTIFIER_CHARS,
    require_bounded,
    require_nonempty,
    validate_execution_id,
)
from agent_comms.nominal.field_codec import ThreadLookup


@dataclass(frozen=True, slots=True)
class AttemptScope:
    """Shared execution and owner-generation identity of an attempt."""

    execution_id: str
    owner_lookup: ThreadLookup
    owner_generation: int


@dataclass(frozen=True, slots=True)
class AttemptAuthority(AttemptScope):
    """Immutable authority of one attempt; revisions advance within it."""

    ordinal: int
    token_digest: str


@dataclass(frozen=True, slots=True)
class AttemptIdentity(AttemptScope):
    """The fields an attempt's fence and start share: one identity, declared once."""

    attempt_ordinal: int
    token: str


@dataclass(frozen=True, slots=True)
class OwnerFence(AttemptIdentity):
    revision: int

    @property
    def authority(self) -> AttemptAuthority:
        return AttemptAuthority(
            execution_id=self.execution_id,
            ordinal=self.attempt_ordinal,
            owner_lookup=self.owner_lookup,
            owner_generation=self.owner_generation,
            token_digest=_digest(self.token),
        )

    def __post_init__(self) -> None:
        validate_execution_id(self.execution_id)
        require_nonempty(self.token, "token")
        require_bounded(self.token, "token", MAX_IDENTIFIER_CHARS)
        if min(self.attempt_ordinal, self.owner_generation, self.revision) <= 0:
            raise ValueError("fence ordinal, generation and revision must be positive")


def prepare_fence_token() -> str:
    """Deliver the CSPRNG secret to its owner *before* any database transaction."""
    return secrets.token_hex(32)


def _digest(token: str) -> str:
    if not isinstance(token, str) or not 1 <= len(token) <= MAX_IDENTIFIER_CHARS:
        raise ValueError("invalid retained fence token")
    return TextDigest.hex_of(token)
