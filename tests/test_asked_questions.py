"""A harness's question waits on the bus until the person answers it from their own UI, and
never outlives what asked it."""

from __future__ import annotations

import subprocess
import threading
import time

import pytest

from agent_comms.comms import Comms
from agent_comms.execution.process_platform import ProcessIdentity
from agent_comms.execution.questions import (
    AllowOnceOption,
    CancelledAnswer,
    ChoiceField,
    FilledAnswer,
    FormQuestion,
    PermissionOptionId,
    PermissionQuestion,
    QuestionOption,
    SelectedAnswer,
)
from agent_comms.nominal.field_codec import FieldCodec
from agent_comms.transport.asked_questions import (
    AskedQuestionRecord,
    AskedQuestions,
    AskingCall,
    QuestionSettledError,
)
from agent_comms.transport.served_tools.served import ServedCommsAnswerQuestionTool
from agent_comms.transport.served_tools.ui_reads import ServedCommsThreadBranchTool
from agent_comms.transport.tool_caller import HumanCaller, ThreadCaller
from agent_comms.transport.tools.sidebar import ThreadBranch
from agent_comms_hooks import ToolRefusedError

ALLOW = PermissionOptionId("allow-once")
PERMISSION = PermissionQuestion(
    title="Bash", body='{"command": "rm -rf build"}', call_id="c",
    options=(QuestionOption(id=ALLOW, label="Allow once", kind=AllowOnceOption()),))
CALL = AskingCall(tool="Bash", tool_input={"command": "rm -rf build"})


def answering(wired: Comms, question_id: str, answer, caller=HumanCaller()):
    return ServedCommsAnswerQuestionTool(question_id=question_id, answer=answer).apply(wired, caller)


def test_an_open_question_is_on_its_threads_branch_and_the_persons_answer_reaches_the_asker(
    wired: Comms,
) -> None:
    thread = wired.registry.require("PR111").incarnation
    questions = AskedQuestions(wired)
    asked = questions.ask(thread, CALL, PERMISSION, ProcessIdentity.current())

    branch = FieldCodec.decode(ThreadBranch, FieldCodec.encode(
        ServedCommsThreadBranchTool(thread="PR111").apply(wired, None)))
    assert [(shown.question_id, shown.question) for shown in branch.questions] == [
        (asked.question_id, PERMISSION)]
    assert ServedCommsThreadBranchTool(thread="fixer").apply(wired, None).questions == ()

    threading.Timer(0.2, answering, (wired, asked.question_id, SelectedAnswer(option_id=ALLOW))).start()
    assert questions.await_answer(asked) == SelectedAnswer(option_id=ALLOW)
    assert ServedCommsThreadBranchTool(thread="PR111").apply(wired, None).questions == ()
    assert not AskedQuestionRecord.all_in(wired.root)


def test_only_the_person_answers_and_the_first_answer_wins(wired: Comms) -> None:
    asked = AskedQuestions(wired).ask(
        wired.registry.require("PR111").incarnation, CALL, PERMISSION, ProcessIdentity.current())
    with pytest.raises(ToolRefusedError):
        answering(wired, asked.question_id, SelectedAnswer(option_id=ALLOW), ThreadCaller("fixer"))
    answering(wired, asked.question_id, CancelledAnswer())
    with pytest.raises(QuestionSettledError):
        answering(wired, asked.question_id, SelectedAnswer(option_id=ALLOW))
    assert AskedQuestions(wired).await_answer(asked) == CancelledAnswer()


def test_a_question_nobody_answers_in_time_is_withdrawn_and_approves_nothing(
    wired: Comms, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(PermissionQuestion, "answer_within", 0.2)
    questions = AskedQuestions(wired)
    asked = questions.ask(wired.registry.require("PR111").incarnation, CALL, PERMISSION, ProcessIdentity.current())
    started = time.monotonic()
    assert questions.await_answer(asked) == CancelledAnswer()
    assert time.monotonic() - started < 5
    with pytest.raises(QuestionSettledError):
        answering(wired, asked.question_id, SelectedAnswer(option_id=ALLOW))


def test_a_question_whose_waiter_died_leaves_the_branch(wired: Comms) -> None:
    thread = wired.registry.require("PR111").incarnation
    process = subprocess.Popen(["sleep", "30"])
    waiter = ProcessIdentity.capture(process.pid)
    process.kill()
    process.wait()
    questions = AskedQuestions(wired)
    asked = questions.ask(thread, CALL, PERMISSION, waiter)
    assert questions.open_for(thread) == ()
    with pytest.raises(QuestionSettledError):
        answering(wired, asked.question_id, SelectedAnswer(option_id=ALLOW))


def test_an_ended_call_withdraws_one_matching_question_and_an_ended_turn_withdraws_all(
    wired: Comms,
) -> None:
    thread = wired.registry.require("PR111").incarnation
    questions = AskedQuestions(wired)
    first = questions.ask(thread, CALL, PERMISSION, ProcessIdentity.current())
    second = questions.ask(thread, CALL, PERMISSION, ProcessIdentity.current())
    form = questions.ask(thread, AskingCall(tool="AskUserQuestion", tool_input={}),
                         FormQuestion(message="Which?", fields=(
                             ChoiceField(name="Which?", title="Which?", options=("a", "b")),)),
                         ProcessIdentity.current())
    questions.withdraw_call(lambda: thread, CALL)
    assert [asked.question_id for asked in questions.open_for(thread)] == [
        second.question_id, form.question_id]
    questions.withdraw_thread(lambda: thread)
    assert questions.open_for(thread) == ()
    assert questions.await_answer(first) == CancelledAnswer()
    assert questions.await_answer(form) == CancelledAnswer()


def test_a_filled_form_reaches_the_asker(wired: Comms) -> None:
    questions = AskedQuestions(wired)
    asked = questions.ask(
        wired.registry.require("PR111").incarnation,
        AskingCall(tool="AskUserQuestion", tool_input={}),
        FormQuestion(message="Which?", fields=(ChoiceField(name="q", title="Which?", options=("a", "b")),)),
        ProcessIdentity.current())
    answering(wired, asked.question_id, FilledAnswer(content={"q": "b"}))
    assert questions.await_answer(asked) == FilledAnswer(content={"q": "b"})


def test_the_hook_process_dying_while_the_person_decides_withdraws_its_question(
    wired: Comms,
) -> None:
    process = subprocess.Popen(["sleep", "30"])
    questions = AskedQuestions(wired)
    asked = questions.ask(wired.registry.require("PR111").incarnation, CALL, PERMISSION,
                          ProcessIdentity.capture(process.pid))
    threading.Timer(0.2, process.kill).start()
    started = time.monotonic()
    assert questions.await_answer(asked) == CancelledAnswer()
    process.wait()
    assert time.monotonic() - started < 5
