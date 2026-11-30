"""OpenCode's permission and question requests reach the person on the bus, and the person's
answer is posted back; one OpenCode settles itself withdraws ours. Payloads are shaped as
@opencode-ai/sdk 1.19.6 types them (EventPermissionAsked, EventQuestionAsked, ...)."""

from __future__ import annotations

import asyncio
import json
import threading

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
    owner = QuestionsOnBus(connection, AskedQuestions(wired),
                           lambda: wired.registry.require("PR111").incarnation)
    await OpenCodeEvent.decode(payload).receive(OpenCodeStream(connection, owner))
    await asyncio.wait_for(asyncio.gather(*owner.waiting), 10)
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


@pytest.mark.asyncio
async def test_answered_in_opencode_itself_withdraws_ours_and_posts_nothing(wired: Comms) -> None:
    connection = Connection()
    owner = QuestionsOnBus(connection, AskedQuestions(wired),
                           lambda: wired.registry.require("PR111").incarnation)
    stream = OpenCodeStream(connection, owner)
    await OpenCodeEvent.decode(PERMISSION).receive(stream)
    thread = wired.registry.require("PR111").incarnation
    for _ in range(200):
        if AskedQuestions(wired).open_for(thread):
            break
        await asyncio.sleep(0.02)
    await OpenCodeEvent.decode(event("permission.replied", requestID="per_1", reply="once")).receive(stream)
    await asyncio.wait_for(asyncio.gather(*owner.waiting), 10)
    assert connection.posted == []
    assert AskedQuestions(wired).open_for(thread) == ()


@pytest.mark.asyncio
async def test_another_sessions_request_is_not_ours(wired: Comms) -> None:
    connection = Connection()
    owner = QuestionsOnBus(connection, AskedQuestions(wired),
                           lambda: wired.registry.require("PR111").incarnation)
    other = PERMISSION.replace(SESSION, "ses_other")
    await OpenCodeEvent.decode(other).receive(OpenCodeStream(connection, owner))
    assert owner.waiting == set()
