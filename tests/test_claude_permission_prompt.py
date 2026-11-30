"""Claude Code's permission prompt and AskUserQuestion reach the person as questions, and the
person's answer goes back as Claude Code's decision: allow once, deny, or nothing at all."""

from __future__ import annotations

import io
import json
import sys
import threading

import pytest

from agent_comms.cli_bridges.hook_questions import AskedUserQuestions, PromptedCall
from agent_comms.cli_bridges.hook_requests import PermissionPromptRequest, ResidentHookOutput
from agent_comms.comms import Comms
from agent_comms.execution.process_identity import ProcessIdentity
from agent_comms.execution.questions import (
    CancelledAnswer,
    FilledAnswer,
    FormQuestion,
    PermissionOptionId,
    PermissionQuestion,
    SelectedAnswer,
)
from agent_comms.transport.asked_questions import AskedQuestions
from agent_comms.transport.served_tools.served import ServedCommsAnswerQuestionTool
from agent_comms.transport.tool_caller import HumanCaller
from agent_comms_hooks.permission_prompt import PermissionPrompt

SESSION = "11111111-2222-3333-4444-555555555555"


def prompted(tool: str, tool_input: dict) -> tuple[PromptedCall, ResidentHookOutput]:
    output = ResidentHookOutput()
    record = {"session_id": SESSION, "hook_event_name": "PermissionRequest",
              "transcript_path": "/dev/null", "tool_name": tool, "tool_input": tool_input,
              "permission_suggestions": [{"type": "addRules"}]}
    request = PermissionPromptRequest(payload=record)
    return request.decode_event(None, None, output), output


def answered(wired: Comms, event: PromptedCall, answer) -> dict | None:
    questions = AskedQuestions(wired)
    asked = questions.ask(wired.registry.require("PR111").incarnation, event.call(),
                          event.question(), ProcessIdentity.current())
    threading.Timer(0.1, ServedCommsAnswerQuestionTool(
        question_id=asked.question_id, answer=answer).apply, (wired, HumanCaller())).start()
    questions.await_answer(asked).answer(event)
    return None


def decision(output: ResidentHookOutput) -> dict | None:
    reply = output.answer().stdout
    return json.loads(reply)["hookSpecificOutput"]["decision"] if reply else None


def test_a_bash_prompt_shows_the_whole_command_and_allow_once_allows_only_this_call(
    wired: Comms,
) -> None:
    event, output = prompted("Bash", {"command": "rm -rf build", "description": "clean"})
    question = event.question()
    assert isinstance(question, PermissionQuestion)
    assert json.loads(question.body) == {"command": "rm -rf build", "description": "clean"}
    answered(wired, event, SelectedAnswer(option_id=PermissionOptionId("allow-once")))
    assert decision(output) == {"behavior": "allow"}


def test_deny_denies_and_nothing_answered_leaves_the_terminal_to_decide(wired: Comms) -> None:
    event, output = prompted("Bash", {"command": "git push --force"})
    answered(wired, event, SelectedAnswer(option_id=PermissionOptionId("deny")))
    assert decision(output)["behavior"] == "deny"
    event, output = prompted("Bash", {"command": "git push --force"})
    answered(wired, event, CancelledAnswer())
    assert decision(output) is None


def test_ask_user_question_is_a_form_and_its_answers_go_back_as_the_tools_answers(
    wired: Comms,
) -> None:
    tool_input = {"questions": [
        {"question": "Which database?", "header": "DB", "multiSelect": False,
         "options": [{"label": "Postgres", "description": "x"}, {"label": "SQLite", "description": "y"}]},
        {"question": "Which checks?", "header": "CI", "multiSelect": True,
         "options": [{"label": "lint", "description": ""}, {"label": "tests", "description": ""}]},
    ]}
    event, output = prompted("AskUserQuestion", tool_input)
    assert type(event) is AskedUserQuestions
    question = event.question()
    assert isinstance(question, FormQuestion)
    schema = question.schema()["properties"]
    assert [option["const"] for option in schema["Which database?"]["oneOf"]] == ["Postgres", "SQLite"]
    assert schema["Which checks?"]["type"] == "array"
    answered(wired, event, FilledAnswer(content={
        "Which database?": "SQLite", "Which checks?": ["lint", "tests"]}))
    assert decision(output) == {"behavior": "allow", "updatedInput": {
        **tool_input, "answers": {"Which database?": "SQLite", "Which checks?": "lint, tests"}}}


def test_a_prompt_never_grants_always() -> None:
    event, _output = prompted("Bash", {"command": "ls"})
    assert [option.kind.declared_name for option in event.question().options] == [
        "allow_once", "reject_once"]


def test_a_headless_session_never_asks(monkeypatch: pytest.MonkeyPatch, capsys) -> None:
    """-p and SDK sessions show no prompt: waiting would only block them."""
    monkeypatch.setenv("CLAUDE_CODE_ENTRYPOINT", "sdk-cli")
    monkeypatch.setattr(sys, "stdin", io.StringIO("not even json"))
    PermissionPrompt.main()
    assert capsys.readouterr() == ("", "")
