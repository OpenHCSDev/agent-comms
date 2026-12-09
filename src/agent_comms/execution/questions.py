"""What an agent asks the person, and the person's answer, whatever harness asked it.

A question is answered only by the person over their own connection: never by an agent,
never by a default, and a question nobody answers in time is cancelled, never approved.
The first answer wins; each transport sets its reply once.

The family is plain data. `QuestionAsker` owns how one transport puts a question, so ACP's
models stay out of every module that only carries questions.
"""

from __future__ import annotations

import asyncio
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Annotated, ClassVar

from pydantic import BaseModel, JsonValue

from agent_comms.nominal.declared_family import DeclaredFamily
from agent_comms.nominal.field_codec import FieldCodec, NominalSpelling, NominalText, WireName


class PermissionOptionId(NominalText):
    """The identity of one option of a permission question, spelled as the question offered it."""


class PermissionOptionIdText(NominalSpelling[PermissionOptionId]):
    spelling = re.compile(r"\S{1,256}")


class ChoiceRequest[Choice](ABC):
    """What an answer answers: the asker's own result for each kind of answer, so the
    answer's reader never inspects it."""

    @abstractmethod
    def choice(self, option_id: PermissionOptionId) -> Choice: ...

    def filled(self, content: dict[str, JsonValue]) -> Choice:
        """A filled form; a request that never asked one treats it as cancelled."""
        return self.cancelled()

    @abstractmethod
    def cancelled(self) -> Choice: ...


@dataclass(frozen=True)
class Answer(DeclaredFamily, affix="Answer"):
    """The person's answer to one question."""

    family_discriminator: ClassVar[str] = "outcome"

    @classmethod
    def from_acp(cls, outcome: BaseModel) -> Answer:
        """An ACP permission outcome, without the _meta extension this answer never reads."""
        return FieldCodec.decode(cls, outcome.model_dump(
            by_alias=True, exclude_none=True, exclude={"field_meta"}))

    @abstractmethod
    def answer[Choice](self, request: ChoiceRequest[Choice]) -> Choice: ...


@dataclass(frozen=True)
class CancelledAnswer(Answer):
    """Nothing chosen: what every question gets that the person did not answer."""

    def answer[Choice](self, request: ChoiceRequest[Choice]) -> Choice:
        return request.cancelled()


@dataclass(frozen=True)
class SelectedAnswer(Answer):
    option_id: Annotated[PermissionOptionId, WireName("optionId")]

    def answer[Choice](self, request: ChoiceRequest[Choice]) -> Choice:
        return request.choice(self.option_id)


@dataclass(frozen=True)
class FilledAnswer(Answer):
    """A submitted form: each field's value under the field's name."""

    content: dict[str, JsonValue]

    def answer[Choice](self, request: ChoiceRequest[Choice]) -> Choice:
        return request.filled(self.content)


@dataclass(frozen=True)
class OptionKind(DeclaredFamily, affix="Option"):
    """What choosing an option grants, in the names ACP and the harnesses share."""


@dataclass(frozen=True)
class AllowOnceOption(OptionKind): ...


@dataclass(frozen=True)
class AllowAlwaysOption(OptionKind): ...


@dataclass(frozen=True)
class RejectOnceOption(OptionKind): ...


@dataclass(frozen=True)
class RejectAlwaysOption(OptionKind): ...


@dataclass(frozen=True)
class QuestionOption:
    id: PermissionOptionId
    label: str
    kind: OptionKind

    @classmethod
    def allow_once(cls, option_id: PermissionOptionId, label: str = "Allow once") -> QuestionOption:
        return cls(id=option_id, label=label, kind=AllowOnceOption())

    @classmethod
    def reject_once(cls, option_id: PermissionOptionId, label: str = "Deny") -> QuestionOption:
        return cls(id=option_id, label=label, kind=RejectOnceOption())


class FormField(DeclaredFamily, affix="Field"):
    """One field of a form, rendered as the JSON Schema property elicitation carries."""

    name: str
    title: str
    required: bool

    @abstractmethod
    def schema(self) -> dict[str, JsonValue]: ...


@dataclass(frozen=True)
class TextField(FormField):
    name: str
    title: str
    default: str | None = None
    required: bool = True

    def schema(self) -> dict[str, JsonValue]:
        written: dict[str, JsonValue] = {"type": "string", "title": self.title}
        return written if self.default is None else {**written, "default": self.default}


@dataclass(frozen=True)
class ChoiceField(FormField):
    """Pick one of the offered options."""

    name: str
    title: str
    options: tuple[str, ...]
    required: bool = True

    def schema(self) -> dict[str, JsonValue]:
        return {"type": "string", "title": self.title,
                "oneOf": [{"const": option, "title": option} for option in self.options]}


@dataclass(frozen=True)
class MultiChoiceField(ChoiceField):
    """Pick any of the offered options."""

    def schema(self) -> dict[str, JsonValue]:
        return {"type": "array", "title": self.title,
                "items": {"anyOf": [{"const": option, "title": option} for option in self.options]}}


class Question(DeclaredFamily, affix="Question"):
    """Something an agent asks the person, and how long the person gets to answer."""

    answer_within: ClassVar[float]

    @classmethod
    def deadline(cls) -> float:
        """How long a relay waits for the answer to come back from the transport that asks."""
        return cls.answer_within + 1.0

    async def ask(self, asker: QuestionAsker) -> Answer:
        """The person's answer; a question unanswered in time is cancelled."""
        limit = asyncio.timeout(self.answer_within)
        try:
            async with limit:
                return await self.put(asker)
        except TimeoutError:
            if not limit.expired():
                raise
            return CancelledAnswer()

    @abstractmethod
    async def put(self, asker: QuestionAsker) -> Answer: ...


@dataclass(frozen=True)
class PermissionQuestion(Question):
    """May the agent do this? One option grants it; the rest refuse."""

    answer_within: ClassVar[float] = 120.0
    title: str
    body: str
    call_id: str
    options: tuple[QuestionOption, ...]

    async def put(self, asker: QuestionAsker) -> Answer:
        return await asker.permission(self)


@dataclass(frozen=True)
class FormQuestion(Question):
    """A question the person answers by filling in fields."""

    answer_within: ClassVar[float] = 300.0
    message: str
    fields: tuple[FormField, ...]

    def schema(self) -> dict[str, JsonValue]:
        return {
            "type": "object",
            "properties": {field.name: field.schema() for field in self.fields},
            "required": [field.name for field in self.fields if field.required],
        }

    async def put(self, asker: QuestionAsker) -> Answer:
        return await asker.form(self)


class QuestionAsker(ABC):
    """One transport's way of putting each kind of question to the person."""

    @abstractmethod
    async def permission(self, question: PermissionQuestion) -> Answer: ...

    @abstractmethod
    async def form(self, question: FormQuestion) -> Answer: ...
