"""Coordinator identity bounds and boundary validation."""

from __future__ import annotations

from abc import ABC
from dataclasses import dataclass
from typing import Final

RESOLVER_VERSION: Final = "resolver-v1"


POLICY_VERSION: Final = "policy-v1"


MAX_PUBLICATION_PAYLOAD_BYTES: Final = 120_000


MAX_REASON_CODE_CHARS: Final = 64


MAX_SANITIZED_DETAIL_CHARS: Final = 512


MAX_IDENTIFIER_CHARS: Final = 256


def require_nonempty(value: str, field: str) -> None:
    if not value:
        raise ValueError(f"{field} cannot be empty")


def require_bounded(value: str, field: str, maximum: int) -> None:
    if len(value) > maximum:
        raise ValueError(f"{field} exceeds {maximum} characters")


class OptionalBoundedText(ABC):
    """An optional non-empty bounded text value validated at a coordination contract."""

    def require_optional_nonempty(self, field: str, maximum: int) -> None:
        pass

    @classmethod
    def from_optional(cls, value: str | None) -> OptionalBoundedText:
        return AbsentOptionalBoundedText() if value is None else HeldOptionalBoundedText(value)


@dataclass(frozen=True)
class AbsentOptionalBoundedText(OptionalBoundedText):
    """Absent `OptionalBoundedText` carrying no value."""


@dataclass(frozen=True)
class HeldOptionalBoundedText(OptionalBoundedText):
    """Held `OptionalBoundedText` carrying its present value."""

    value: str

    def require_optional_nonempty(self, field: str, maximum: int) -> None:
        require_nonempty(self.value, field)
        require_bounded(self.value, field, maximum)


def require_optional_nonempty(value: OptionalBoundedText, field: str, maximum: int) -> None:
    value.require_optional_nonempty(field, maximum)


def validate_execution_id(execution_id: str) -> None:
    require_nonempty(execution_id, "execution_id")
    require_bounded(execution_id, "execution_id", MAX_IDENTIFIER_CHARS)
    if ":" in execution_id:
        raise ValueError("execution_id cannot contain ':'")
