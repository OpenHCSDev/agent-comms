from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass, replace

from python_introspect.nominal.field_codec import NullMember, PresentMember


@dataclass(frozen=True, slots=True)
class ImportLimits:
    messages: int = 200
    characters: int = 120_000
    per_message: int = 12_000

    def __post_init__(self) -> None:
        if min(self.messages, self.characters, self.per_message) <= 0:
            raise ValueError("Import budgets must be positive.")


TRUNCATED = "\n[Import excerpt truncated]"
HISTORICAL_MODEL = "historical-context"
"""The model an imported reply claims, in every format: no model produced it in this session."""


@dataclass(frozen=True, slots=True)
class NoRetainedRequest(NullMember):
    def matches(self, latest_request: str) -> bool:
        return False


@dataclass(frozen=True, slots=True)
class ImportedMessage(ABC):
    """One transcript event as portable text in the imported Pi session."""

    body: str
    truncated: bool = False

    def import_to(self, accept: Callable[[ImportedMessage], None]) -> None:
        if self.body.strip():
            accept(self)

    def bounded(self, limits: ImportLimits) -> ImportedMessage:
        cap = min(limits.per_message, limits.characters)
        if len(self.body) <= cap:
            return self
        return replace(self, body=self.body[: max(0, cap - len(TRUNCATED))] + TRUNCATED[:cap], truncated=True)

    def retained_request(self) -> ImportedRequest | NoRetainedRequest:
        return NoRetainedRequest()

    @property
    def text_content(self) -> list[dict[str, str]]:
        return [{"type": "text", "text": self.body}]

    @abstractmethod
    def pi_message(self, timestamp: int) -> dict[str, object]: ...

    @abstractmethod
    def claude_code_message(self) -> dict[str, object]:
        """The `message` field of this event's Claude Code session entry."""


class ImportedInput(ImportedMessage):
    """Text the source session's model received: tool calls, results and context."""

    claude_code_entry_type = "user"

    def pi_message(self, timestamp: int) -> dict[str, object]:
        return {"role": "user", "content": self.text_content, "timestamp": timestamp}

    def claude_code_message(self) -> dict[str, object]:
        return {"role": "user", "content": self.text_content}


class ImportedRequest(PresentMember, ImportedInput):
    """A person's or a directing agent's prompt."""

    def retained_request(self) -> ImportedRequest:
        return self

    def matches(self, latest_request: str) -> bool:
        return self.body == latest_request or (
            self.truncated and latest_request.startswith(self.body.removesuffix(TRUNCATED))
        )


class ImportedReply(ImportedMessage):
    claude_code_entry_type = "assistant"

    def pi_message(self, timestamp: int) -> dict[str, object]:
        zero = {"input": 0, "output": 0, "cacheRead": 0, "cacheWrite": 0}
        return {
            "role": "assistant", "content": self.text_content, "timestamp": timestamp,
            "api": "openai-responses", "provider": "imported", "model": HISTORICAL_MODEL, "stopReason": "stop",
            "usage": {**zero, "totalTokens": 0, "cost": {**zero, "total": 0}},
        }

    def claude_code_message(self) -> dict[str, object]:
        return {
            "type": "message", "role": "assistant", "model": HISTORICAL_MODEL,
            "content": self.text_content, "stop_reason": "end_turn", "stop_sequence": None,
            "usage": {"input_tokens": 0, "output_tokens": 0},
        }
