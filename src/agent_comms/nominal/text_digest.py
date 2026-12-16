"""One identity and encoding for exact UTF-8 text content."""

import hashlib
from dataclasses import dataclass
from typing import Self

from agent_comms.nominal.field_codec import Sha256Text


@dataclass(frozen=True, slots=True)
class TextDigest:
    value: str

    def __post_init__(self) -> None:
        Sha256Text.decode(self.value)

    @classmethod
    def hex_of(cls, content: str | bytes) -> str:
        raw = content.encode("utf-8") if isinstance(content, str) else content
        return hashlib.sha256(raw).hexdigest()

    @classmethod
    def of(cls, text: str) -> Self:
        return cls(cls.hex_of(text))

    def matches(self, text: str) -> bool:
        return self == self.of(text)
