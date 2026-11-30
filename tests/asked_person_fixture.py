"""The person on the bus, for a harness's requests: waiting for one to open, and answering it."""

from __future__ import annotations

import asyncio
import threading

from agent_comms.comms import Comms
from agent_comms.execution.questions import Answer
from agent_comms.transport.asked_questions import AskedQuestions
from agent_comms.transport.served_tools.served import ServedCommsAnswerQuestionTool
from agent_comms.transport.tool_caller import HumanCaller

ASKED_THREAD = "PR111"


async def until_asked(wired: Comms) -> None:
    thread = wired.registry.require(ASKED_THREAD).incarnation
    for _ in range(200):
        if AskedQuestions(wired).open_for(thread):
            return
        await asyncio.sleep(0.02)


def answer_when_asked(wired: Comms, answer: Answer) -> None:
    """The person, answering the first open question as soon as it is on the bus."""
    def answer_it() -> None:
        thread = wired.registry.require(ASKED_THREAD).incarnation
        for _ in range(200):
            if open_ := AskedQuestions(wired).open_for(thread):
                ServedCommsAnswerQuestionTool(
                    question_id=open_[0].question_id, answer=answer).apply(wired, HumanCaller())
                return
            threading.Event().wait(0.02)
    threading.Thread(target=answer_it, daemon=True).start()
