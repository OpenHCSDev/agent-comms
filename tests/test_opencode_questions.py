"""OpenCode's permission and question requests reach the person on the bus, and the person's
answer is posted back; one OpenCode settles itself withdraws ours. Payloads are shaped as
@opencode-ai/sdk 1.19.6 types them (EventPermissionAsked, EventQuestionAsked, ...)."""

from __future__ import annotations

import asyncio
import json
import threading

import aiohttp
import pytest

from agent_comms.cli_bridges.opencode import QuestionsOnBus
from agent_comms.cli_bridges.opencode_protocol import OpenCodeEvent, OpenCodeReply, OpenCodeStream
from agent_comms.comms import Comms
from agent_comms.execution.questions import FilledAnswer, PermissionOptionId, SelectedAnswer
from agent_comms.transport.asked_questions import AskedQuestions
from agent_comms.transport.served_tools.served import ServedCommsAnswerQuestionTool
from agent_comms.transport.tool_caller import HumanCaller

SESSION = "ses_1"


class Connection:
    """The OpenCode server as the bridge sees it: its session and what was posted to it."""

    session = SESSION

    def __init__(self) -> None:
        self.posted: list[tuple[str, object]] = []

    async def post(self, reply: OpenCodeReply) -> None:
        if (posted := reply.posted()) is not None:
            self.posted.append(posted)


class GoneConnection(Connection):
    """An OpenCode server that no longer knows the request: its reply is a 404."""

    async def post(self, reply: OpenCodeReply) -> None:
        raise aiohttp.ClientResponseError(None, (), status=404)


class Bridge:
    """The bridge's side of an answer that could not be posted: what it reported."""

    def __init__(self) -> None:
        self.failures: list[str] = []

    async def report_failure(self, text: str) -> None:
        self.failures.append(text)


def questions_on_bus(wired: Comms, connection: Connection, bridge: Bridge | None = None) -> QuestionsOnBus:
    return QuestionsOnBus(connection, AskedQuestions(wired),
                          lambda: wired.registry.require("PR111").incarnation,
                          (bridge or Bridge()).report_failure)


async def until_asked(wired: Comms) -> None:
    thread = wired.registry.require("PR111").incarnation
    for _ in range(200):
        if AskedQuestions(wired).open_for(thread):
            return
        await asyncio.sleep(0.02)


def event(kind: str, **properties) -> str:
    return json.dumps({"id": "evt", "type": kind, "properties": {"sessionID": SESSION, **properties}})


def answer_when_asked(wired: Comms, answer) -> None:
    """The person, answering the first open question as soon as it is on the bus."""
    def answer_it() -> None:
        thread = wired.registry.require("PR111").incarnation
        for _ in range(200):
            if open_ := AskedQuestions(wired).open_for(thread):
                ServedCommsAnswerQuestionTool(
                    question_id=open_[0].question_id, answer=answer).apply(wired, HumanCaller())
                return
            threading.Event().wait(0.02)
    threading.Thread(target=answer_it, daemon=True).start()


async def asked(wired: Comms, payload: str) -> Connection:
    connection = Connection()
    owner = questions_on_bus(wired, connection)
    await OpenCodeEvent.decode(payload).receive(OpenCodeStream(connection, owner))
    await asyncio.wait_for(asyncio.gather(*owner.waiting.values()), 10)
    return connection


PERMISSION = event("permission.asked", id="per_1", permission="bash",
                   patterns=["git push --force"], metadata={"command": "git push --force"},
                   always=["git push *"], tool={"messageID": "m", "callID": "c"})


@pytest.mark.asyncio
async def test_a_permission_allowed_from_toad_is_allowed_once_never_always(wired: Comms) -> None:
    answer_when_asked(wired, SelectedAnswer(option_id=PermissionOptionId("allow-once")))
    connection = await asked(wired, PERMISSION)
    assert connection.posted == [("/permission/per_1/reply", {"reply": "once"})]


@pytest.mark.asyncio
async def test_a_rejected_permission_is_rejected(wired: Comms) -> None:
    answer_when_asked(wired, SelectedAnswer(option_id=PermissionOptionId("reject")))
    connection = await asked(wired, PERMISSION)
    assert connection.posted == [("/permission/per_1/reply", {"reply": "reject"})]


@pytest.mark.asyncio
async def test_a_question_form_posts_its_answers_in_order(wired: Comms) -> None:
    payload = event("question.asked", id="que_1", questions=[
        {"question": "Which database?", "header": "DB",
         "options": [{"label": "Postgres", "description": ""}, {"label": "SQLite", "description": ""}]},
        {"question": "Which checks?", "header": "CI", "multiple": True,
         "options": [{"label": "lint", "description": ""}, {"label": "tests", "description": ""}]},
    ])
    answer_when_asked(wired, FilledAnswer(content={"q0": "SQLite", "q1": ["lint", "tests"]}))
    connection = await asked(wired, payload)
    assert connection.posted == [("/question/que_1/reply", {"answers": [["SQLite"], ["lint", "tests"]]})]


SETTLED = event("permission.replied", requestID="per_1", reply="once")


@pytest.mark.asyncio
async def test_answered_in_opencode_itself_withdraws_ours_and_posts_nothing(wired: Comms) -> None:
    connection = Connection()
    owner = questions_on_bus(wired, connection)
    stream = OpenCodeStream(connection, owner)
    await OpenCodeEvent.decode(PERMISSION).receive(stream)
    await until_asked(wired)
    await OpenCodeEvent.decode(SETTLED).receive(stream)
    await asyncio.wait_for(asyncio.gather(*owner.waiting.values(), return_exceptions=True), 10)
    assert connection.posted == []
    assert AskedQuestions(wired).open_for(wired.registry.require("PR111").incarnation) == ()


@pytest.mark.asyncio
async def test_settled_before_ours_is_stored_still_withdraws_it(wired: Comms) -> None:
    connection = Connection()
    owner = questions_on_bus(wired, connection)
    stream = OpenCodeStream(connection, owner)
    await OpenCodeEvent.decode(PERMISSION).receive(stream)
    await OpenCodeEvent.decode(SETTLED).receive(stream)
    await asyncio.wait_for(asyncio.gather(*owner.waiting.values(), return_exceptions=True), 10)
    assert connection.posted == []
    assert AskedQuestions(wired).open_for(wired.registry.require("PR111").incarnation) == ()


@pytest.mark.asyncio
async def test_an_answer_opencode_refuses_is_reported_not_taken_as_sent(wired: Comms) -> None:
    bridge = Bridge()
    owner = questions_on_bus(wired, GoneConnection(), bridge)
    answer_when_asked(wired, SelectedAnswer(option_id=PermissionOptionId("allow-once")))
    await OpenCodeEvent.decode(PERMISSION).receive(OpenCodeStream(GoneConnection(), owner))
    await asyncio.wait_for(asyncio.gather(*owner.waiting.values()), 10)
    assert len(bridge.failures) == 1 and "per_1" in bridge.failures[0] and "404" in bridge.failures[0]


@pytest.mark.asyncio
async def test_the_stream_ending_withdraws_what_it_still_waits_on(wired: Comms) -> None:
    connection = Connection()
    async with questions_on_bus(wired, connection) as owner:
        await OpenCodeEvent.decode(PERMISSION).receive(OpenCodeStream(connection, owner))
        await until_asked(wired)
    assert owner.waiting == {}
    assert AskedQuestions(wired).open_for(wired.registry.require("PR111").incarnation) == ()


@pytest.mark.asyncio
async def test_another_sessions_request_is_not_ours(wired: Comms) -> None:
    connection = Connection()
    owner = questions_on_bus(wired, connection)
    other = PERMISSION.replace(SESSION, "ses_other")
    await OpenCodeEvent.decode(other).receive(OpenCodeStream(connection, owner))
    assert owner.waiting == {}
