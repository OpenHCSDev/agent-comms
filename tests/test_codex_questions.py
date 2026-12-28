"""Codex's approval and question requests reach the person on the bus, and the person's
answer goes back as the request's JSON-RPC result; Codex settling a request itself withdraws
ours. Frames are shaped as the app-server protocol v2 sends them."""

from __future__ import annotations

import asyncio
import json

import pytest

from agent_comms.cli_bridges.codex_protocol import RPC_RESPONSE, CodexReply, ItemStream
from agent_comms.cli_bridges.harness_questions import QuestionsOnBus
from agent_comms.comms import Comms
from agent_comms.execution.questions import FilledAnswer, PermissionOptionId, SelectedAnswer
from agent_comms.transport.asked_questions import AskedQuestions
from asked_person_fixture import answer_when_asked, until_asked

THREAD = "thr_1"


class Codex:
    """The app-server as the bridge sees it: the responses written back to it."""

    def __init__(self) -> None:
        self.sent: list[dict] = []

    async def respond(self, reply: CodexReply) -> None:
        if (sent := reply.sent()) is not None:
            self.sent.append(json.loads(sent))


def frame(method: str, **params) -> str:
    return json.dumps({"method": method, "params": {"threadId": THREAD, **params}})


def request(method: str, id: int | str, **params) -> str:
    return json.dumps({"method": method, "id": id,
                       "params": {"threadId": THREAD, "turnId": "turn_1", "itemId": "item_1", **params}})


COMMAND = request("item/commandExecution/requestApproval", 7, command="git push --force",
                  cwd="/repo", reason="push the branch", approvalId=None,
                  availableDecisions=["accept", "acceptForSession", "decline", "cancel"])
RESOLVED = frame("serverRequest/resolved", requestId=7)


def stream_for(wired: Comms, codex: Codex) -> tuple[QuestionsOnBus, ItemStream]:
    owner = QuestionsOnBus(AskedQuestions(wired), lambda: wired.registry.require("PR111").incarnation,
                           codex.respond, failed_never)
    return owner, ItemStream(THREAD, owner)


async def failed_never(text: str) -> None:
    raise AssertionError(text)


def received(payload: str, stream: ItemStream) -> object:
    return RPC_RESPONSE.validate_json(payload).received(stream)




async def answered(wired: Comms, payload: str, answer) -> Codex:
    codex = Codex()
    owner, stream = stream_for(wired, codex)
    answer_when_asked(wired, answer)
    assert received(payload, stream) is None
    await asyncio.wait_for(asyncio.gather(*owner.waiting.values()), 10)
    return codex


@pytest.mark.asyncio
async def test_a_command_allowed_from_toad_is_accepted_once_never_for_the_session(wired: Comms) -> None:
    codex = await answered(wired, COMMAND, SelectedAnswer(option_id=PermissionOptionId("allow-once")))
    assert codex.sent == [{"id": 7, "result": {"decision": "accept"}}]


@pytest.mark.asyncio
async def test_a_rejected_file_change_is_declined(wired: Comms) -> None:
    payload = request("item/fileChange/requestApproval", "req-2", reason="write the fix", grantRoot=None)
    codex = await answered(wired, payload, SelectedAnswer(option_id=PermissionOptionId("reject")))
    assert codex.sent == [{"id": "req-2", "result": {"decision": "decline"}}]


@pytest.mark.asyncio
async def test_a_question_form_answers_each_question_under_its_id(wired: Comms) -> None:
    payload = request("item/tool/requestUserInput", 9, questions=[
        {"id": "db", "header": "DB", "question": "Which database?", "isOther": False, "isSecret": False,
         "options": [{"label": "Postgres", "description": ""}, {"label": "SQLite", "description": ""}]},
        {"id": "why", "header": "Why", "question": "Why?", "isOther": False, "isSecret": False,
         "options": None},
    ])
    codex = await answered(wired, payload, FilledAnswer(content={"db": "SQLite", "why": "small"}))
    assert codex.sent == [{"id": 9, "result": {"answers": {"db": {"answers": ["SQLite"]},
                                                          "why": {"answers": ["small"]}}}}]


@pytest.mark.asyncio
async def test_resolved_in_codex_itself_withdraws_ours_and_sends_nothing(wired: Comms) -> None:
    codex = Codex()
    owner, stream = stream_for(wired, codex)
    received(COMMAND, stream)
    await until_asked(wired)
    assert received(RESOLVED, stream) is None
    await asyncio.wait_for(asyncio.gather(*owner.waiting.values(), return_exceptions=True), 10)
    assert codex.sent == []
    assert AskedQuestions(wired).open_for(wired.registry.require("PR111").incarnation) == ()


@pytest.mark.asyncio
async def test_a_request_codex_declares_for_no_person_is_left_alone(wired: Comms) -> None:
    owner, stream = stream_for(wired, Codex())
    received(json.dumps({"method": "account/chatgptAuthTokens/refresh", "id": 3,
                         "params": {"reason": "unauthorized"}}), stream)
    assert owner.waiting == {}


@pytest.mark.asyncio
async def test_another_threads_request_is_not_ours(wired: Comms) -> None:
    owner, stream = stream_for(wired, Codex())
    received(COMMAND.replace(THREAD, "thr_other"), stream)
    assert owner.waiting == {}
