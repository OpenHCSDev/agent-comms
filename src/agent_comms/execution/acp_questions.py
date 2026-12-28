"""ACP puts a permission question as `session/request_permission` and a form as
`elicitation/create`; this module is the only place questions meet ACP's models."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from acp.schema import (
    AcceptElicitationResponse,
    CancelElicitationResponse,
    DeclineElicitationResponse,
    ContentToolCallContent,
    ElicitationFormSessionMode,
    ElicitationSchema,
    PermissionOption,
    RequestPermissionResponse,
    TextContentBlock,
    ToolCallUpdate,
)
from pydantic import JsonValue, TypeAdapter

from agent_comms.execution.questions import (
    Answer,
    CancelledAnswer,
    FilledAnswer,
    FormQuestion,
    PermissionQuestion,
    QuestionAsker,
)


class AcpQuestionClient(Protocol):
    """The ACP client side a question is put to: the SDK connection, or a client that
    cancels everything."""

    async def request_permission(
        self, session_id: str, tool_call: ToolCallUpdate,
        options: list[PermissionOption], **metadata: JsonValue,
    ) -> object: ...

    async def create_elicitation(
        self, message: str, mode: ElicitationFormSessionMode, **metadata: JsonValue,
    ) -> object: ...


_ELICITATION_RESPONSE: TypeAdapter[
    AcceptElicitationResponse | DeclineElicitationResponse | CancelElicitationResponse
] = TypeAdapter(AcceptElicitationResponse | DeclineElicitationResponse | CancelElicitationResponse)


@dataclass(frozen=True)
class AcpQuestionAsker(QuestionAsker):
    client: AcpQuestionClient
    session_id: str

    async def permission(self, question: PermissionQuestion) -> Answer:
        response = await self.client.request_permission(
            session_id=self.session_id,
            tool_call=ToolCallUpdate(
                tool_call_id=question.call_id,
                kind="other",
                title=question.title,
                content=[ContentToolCallContent(
                    type="content", content=TextContentBlock(type="text", text=question.body),
                )],
            ),
            options=[
                PermissionOption(
                    option_id=option.id, name=option.label, kind=option.kind.declared_name,
                )
                for option in question.options
            ],
        )
        return Answer.from_acp(RequestPermissionResponse.model_validate(response).outcome)

    async def form(self, question: FormQuestion) -> Answer:
        response = await self.client.create_elicitation(
            message=question.message,
            mode=ElicitationFormSessionMode(
                session_id=self.session_id,
                requested_schema=ElicitationSchema.model_validate(question.schema()),
            ),
        )
        match _ELICITATION_RESPONSE.validate_python(response):
            case AcceptElicitationResponse(content=dict() as content):
                return FilledAnswer(content=content)
        return CancelledAnswer()
