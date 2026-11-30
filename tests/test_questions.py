"""A question reaches the person the same way from every harness, and only the person answers it."""

import asyncio

import pytest
from acp.schema import AcceptElicitationResponse, DeclineElicitationResponse

from agent_comms.execution.acp_questions import AcpQuestionAsker
from agent_comms.execution.pi_events import (
    CancelledUiChoice,
    ConfirmedUiChoice,
    PiEvent,
    ValueUiChoice,
)
from agent_comms.execution.owner_protocol import OwnerLine, OwnerQuestion
from agent_comms.execution.questions import (
    CancelledAnswer,
    FilledAnswer,
    FormQuestion,
    PermissionQuestion,
    SelectedAnswer,
)
from agent_comms.transport.runtime_server import ClientAnswer, SocketClient


class Person:
    """An ACP client that answers the way the person did, and records what it was shown."""

    def __init__(self, permission=None, form=None, delay=0.0):
        self.permission, self.form, self.delay = permission, form, delay
        self.shown = []

    async def request_permission(self, **request):
        self.shown.append(request)
        await asyncio.sleep(self.delay)
        return self.permission

    async def create_elicitation(self, **request):
        self.shown.append(request)
        await asyncio.sleep(self.delay)
        return self.form


def dialog(method, **fields):
    return PiEvent.from_wire(
        {"type": "extension_ui_request", "method": method, "id": "r1", **fields})


@pytest.mark.asyncio
async def test_a_pi_input_dialog_is_a_form_and_the_persons_text_reaches_pi():
    request = dialog("input", title="Branch name?")
    question = request.question("turn")
    assert isinstance(question, FormQuestion)
    person = Person(form=AcceptElicitationResponse(action="accept", content={"value": "fix-it"}))
    answer = await question.ask(AcpQuestionAsker(person, "s"))
    assert answer == FilledAnswer(content={"value": "fix-it"})
    assert answer.answer(request) == ValueUiChoice("fix-it")
    assert answer.answer(request).response(request).value == "fix-it"
    shown = person.shown[0]["mode"].requested_schema
    assert shown.properties["value"].title == "Branch name?"


@pytest.mark.asyncio
async def test_an_editor_dialog_offers_its_default_text():
    question = dialog("editor", title="Commit message", defaultValue="wip").question("turn")
    assert question.schema()["properties"]["value"]["default"] == "wip"


@pytest.mark.asyncio
async def test_a_declined_form_cancels_the_dialog():
    request = dialog("input", title="Branch name?")
    answer = await request.question("turn").ask(
        AcpQuestionAsker(Person(form=DeclineElicitationResponse(action="decline")), "s"))
    assert answer == CancelledAnswer()
    assert answer.answer(request) == CancelledUiChoice()


@pytest.mark.asyncio
async def test_a_confirm_dialog_is_a_permission_and_its_allow_option_confirms():
    request = dialog("confirm", title="Delete?", message="build/")
    question = request.question("turn")
    assert isinstance(question, PermissionQuestion)
    person = Person(permission={"outcome": {"outcome": "selected", "optionId": "allow-once"}})
    answer = await question.ask(AcpQuestionAsker(person, "s"))
    assert answer.answer(request) == ConfirmedUiChoice(True)
    assert [option.kind for option in person.shown[0]["options"]] == ["allow_once", "reject_once"]


@pytest.mark.asyncio
async def test_a_question_nobody_answers_in_time_is_cancelled_never_approved(monkeypatch):
    monkeypatch.setattr(PermissionQuestion, "answer_within", 0.01)
    person = Person(
        permission={"outcome": {"outcome": "selected", "optionId": "allow-once"}}, delay=1)
    question = dialog("confirm", title="Delete?", message="build/").question("turn")
    assert await question.ask(AcpQuestionAsker(person, "s")) == CancelledAnswer()


@pytest.mark.asyncio
async def test_the_first_answer_over_the_owner_socket_wins_and_a_late_one_means_nothing():
    attached = asyncio.get_running_loop().create_future()
    server = await asyncio.start_server(
        lambda reader, writer: attached.set_result(writer), "127.0.0.1", 0)
    reader, writer = await asyncio.open_connection(*server.sockets[0].getsockname())
    controller = SocketClient(await attached)
    try:
        asked = asyncio.create_task(controller.put(
            dialog("input", title="Branch name?").question("turn")))
        sent = OwnerLine.read(await reader.readline())
        assert isinstance(sent, OwnerQuestion) and isinstance(sent.question, FormQuestion)
        ClientAnswer(id=sent.id, answer=FilledAnswer(content={"value": "first"})).apply_to(controller)
        ClientAnswer(id=sent.id, answer=CancelledAnswer()).apply_to(controller)
        assert await asked == FilledAnswer(content={"value": "first"})
    finally:
        writer.close(); controller.writer.close()
        server.close(); await server.wait_closed()
