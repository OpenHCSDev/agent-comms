"""A Claude Code prompt as a question for the person, and the person's answer as Claude
Code's decision.

The person allows once or denies; this never grants "always" and never rewrites what the
tool runs. AskUserQuestion is a form with one field per question, and its answers go back
as the tool's `answers`. Nothing answered prints nothing, so the terminal decides.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import ClassVar

from pydantic import JsonValue

from agent_comms.execution.process_identity import ProcessIdentity
from agent_comms.execution.questions import (
    AllowOnceOption,
    ChoiceField,
    ChoiceRequest,
    FormField,
    FormQuestion,
    MultiChoiceField,
    PermissionOptionId,
    PermissionQuestion,
    Question,
    QuestionOption,
    RejectOnceOption,
)
from agent_comms.transport.asked_questions import AskingCall
from agent_comms_hooks import ClaudeToolHook


@dataclass(frozen=True)
class PromptedCall(ClaudeToolHook, ChoiceRequest[None]):
    """A tool call Claude Code would prompt the person for."""

    tool: ClassVar[str | None] = None
    allow: ClassVar[PermissionOptionId] = PermissionOptionId("allow-once")
    deny: ClassVar[PermissionOptionId] = PermissionOptionId("deny")
    waiter: ProcessIdentity = field(kw_only=True, compare=False)

    @classmethod
    def of(cls, record, **context: object) -> PromptedCall:
        """The tool picks the member: AskUserQuestion is a form, every other tool a permission."""
        return next(
            (member for member in cls.__subclasses__() if member.tool == record.get("tool_name")),
            cls,
        ).decode(record, **context)

    def call(self) -> AskingCall:
        return AskingCall(tool=self.tool_name, tool_input=self.tool_input)

    def question(self) -> Question:
        """The whole input the tool would run with, so the person sees what they allow."""
        return PermissionQuestion(
            title=self.tool_name,
            body=json.dumps(self.tool_input, indent=2, ensure_ascii=False),
            call_id=f"claude-{self.session_id}",
            options=(
                QuestionOption(id=self.allow, label="Allow once", kind=AllowOnceOption()),
                QuestionOption(id=self.deny, label="Deny", kind=RejectOnceOption()),
            ),
        )

    def decide(self, decision: dict[str, JsonValue]) -> None:
        self.respond(decision=decision)  # type: ignore[arg-type]

    def choice(self, option_id: PermissionOptionId) -> None:
        if option_id == self.allow:
            self.decide({"behavior": "allow"})
        else:
            self.decide({"behavior": "deny", "message": "The person denied this from Toad."})

    def cancelled(self) -> None:
        """Nothing answered: print nothing and the terminal's own prompt decides."""


@dataclass(frozen=True)
class AskedUserQuestions(PromptedCall):
    """AskUserQuestion: each of its questions is one field of the form."""

    tool: ClassVar[str | None] = "AskUserQuestion"

    def fields(self) -> tuple[FormField, ...]:
        return tuple(
            (MultiChoiceField if asked.get("multiSelect") else ChoiceField)(
                name=asked["question"], title=asked["question"],
                options=tuple(option["label"] for option in asked.get("options", ())),
            )
            for asked in self.tool_input.get("questions", ())
        )

    def question(self) -> Question:
        return FormQuestion(message="Claude is asking", fields=self.fields())

    def filled(self, content: dict[str, JsonValue]) -> None:
        answers = {name: self.answer_text(value) for name, value in content.items()}
        self.decide({"behavior": "allow", "updatedInput": {**self.tool_input, "answers": answers}})

    @staticmethod
    def answer_text(value: JsonValue) -> JsonValue:
        """Claude Code reads a multi-select answer as its labels joined by commas."""
        match value:
            case list() as labels:
                return ", ".join(str(label) for label in labels)
        return value

    def choice(self, option_id: PermissionOptionId) -> None:
        """A form is answered by filling it, never by a permission option."""
