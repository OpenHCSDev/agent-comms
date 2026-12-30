"""Consolidated transport behavioral regression suite (8 modules, 39 tests)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
import pytest
from agent_comms.cli_bridges.antigravity_subagents import (
    AntigravityActivityObserver,
    AntigravitySubagentId,
    harness_run_id,
    parse_background_task_end,
    parse_background_task_start,
    parse_subagent_reply_sender,
    parse_subagent_start,
)
from agent_comms.comms import Comms
from agent_comms.execution.process_platform import ProcessIdentity
from agent_comms.projects.checkouts import Checkout
from agent_comms.registry.threads import ForkThread, NativeThread
from agent_comms.transport.background_runs import (
    BackgroundRunStore,
    ExitedOutcome,
    HarnessTaskRun,
    KilledOutcome,
    ReturnedOutcome,
    ToldState,
)
from agent_comms.transport.served_tools.ui_reads import ServedCommsThreadBranchTool
from agent_comms.transport.tool_caller import PeerCaller
import subprocess
import threading
import time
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
from python_introspect.nominal.field_codec import FieldCodec
from agent_comms.transport.asked_questions import (
    AskedQuestionRecord,
    AskedQuestions,
    AskingCall,
    QuestionSettledError,
)
from agent_comms.transport.served_tools.served import ServedCommsAnswerQuestionTool
from agent_comms.transport.tool_caller import HumanCaller, ThreadCaller
from agent_comms.transport.tools.sidebar import ThreadBranch
from agent_comms_hooks import ToolRefusedError
import io
import sys
from agent_comms.cli_bridges.hook_requests import (
    AskedUserQuestions,
    PermissionPromptRequest,
    PromptedCall,
    ResidentHookOutput,
)
from agent_comms.execution.questions import (
    CancelledAnswer,
    FilledAnswer,
    FormQuestion,
    PermissionOptionId,
    PermissionQuestion,
    SelectedAnswer,
)
from agent_comms.transport.asked_questions import AskedQuestions
from agent_comms.transport.tool_caller import HumanCaller
from agent_comms_hooks.permission_prompt import PermissionPrompt
from dataclasses import dataclass
import gzip
from types import SimpleNamespace
from typing import Annotated
from agent_comms.coordination.service_passes import ServicePassStore
from agent_comms.messaging.message_reference import MessageReference
from agent_comms.messaging.messages import InfoKind, Message
from python_introspect.nominal.field_codec import FieldCodec, NullMember, WireExclude
from agent_comms.nominal.field_codec import MessageId, UiGrantId
from agent_comms.registry.threads import ExternalThread, NativeThread
from agent_comms.team.team_hud import RecipientHud, TeamHud, TeamLoad
from agent_comms.team.team_hud import ChokeholdReleased
from agent_comms.transport.connector_caller import UiReadCaller
from agent_comms.transport.mcp import McpMessage
from agent_comms.transport.mcp_wire import AnsweredCall, StructuredAnsweredCall
from agent_comms.transport.tool_caller import ThreadCaller
from agent_comms.transport.tool_request import ServedRequest
from agent_comms.transport.tool_result import ToolResult
from yarl import URL
from agent_comms.registry.service_sender import ServiceSender
from agent_comms.transport.connector_caller import CALLER
from agent_comms.transport.connector_server import (
    ApprovalAudience,
    ApprovalSender,
    PublicAudience,
    TailnetAudience,
)
from agent_comms.transport.connector_store import (
    AuthorizationQuery,
    ConnectorGrants,
    OAuthClientId,
    OAuthRedirectUri,
    digest,
)
import base64
import os
import sqlite3
from contextlib import closing
from aiohttp.test_utils import TestClient, TestServer
from agent_comms.messaging.channel_targets import CommandTarget
from agent_comms.messaging.message_files import (
    MAX_MESSAGE_FILE_BYTES,
    FileUpload,
    MessageFileContent,
    MessageFiles,
    MessageFilesRead,
)
from agent_comms.messaging.message_page import MessagePage
from agent_comms.messaging.published_message import MessagePublished
from agent_comms.registry.threads import NativeThread
from agent_comms.storage.locked_store import DurableFile, SQLiteFile
from agent_comms.storage.typed_table import ReconciledFile
from agent_comms.transport.connector_server import Connector
from agent_comms.transport.connector_store import ConnectorStore, UiAccess
from agent_comms.transport.mcp_wire import ToolsCallMessage, ToolsCallReply
from agent_comms.transport.request import ToolCall, ToolRequest
from agent_comms.transport.tools.send import CommsSendTool
from agent_comms.transport.served_tools.served import ServedCommsUserSendTool
from agent_comms.transport.served_tools.ui_reads import (
    ServedCommsConversationPageTool,
    ServedCommsMessageFilesTool,
    ServedCommsMessageFileTool,
)
from agent_comms.transport.tools.sidebar import (
    CommsMessageFilesTool,
    CommsMessageFileTool,
    CommsUserSendTool,
)
from bus_record_fixture import prepare_native_comms
from agent_comms.transport.tailnet_buses import (
    PeerHoldsBus,
    PeerOffline,
    PeerUnreachable,
    PeerWithoutBus,
    TailnetBuses,
    TailnetPeer,
    TailnetSelf,
)
import socket
from formbridge.services.zmq_server_scan_service import ZMQServerScanService
from zmqruntime import EndpointStartupStatus, TransportMode, resolve_transport_mode
from agent_comms.registry.agent_settings_wire import ScopedSettingsProjection
from agent_comms.registry.thread_settings import CliTransportMode
from agent_comms.transport.tools.settings_tools import (
    CommsAgentSettingsTool,
    CommsSetAgentSettingsTool,
)
from agent_comms.transport.zmq_comms_server import (
    CliAttachedEvent,
    CliDetachedEvent,
    CommsPongResponse,
    CommsZMQClient,
    CommsZMQConfig,
    CommsZMQServer,
    ToolExecutedEvent,
)


# --- test_antigravity_tasks_and_subagents.py ---

def test_parse_background_task_start_and_end(tmp_path: Path) -> None:
    log_file = tmp_path / "task-971.log"
    start_text = (
        "Tool is running as a background task with task id: "
        "fe8b1649-98a5-451d-b488-baa889ab0ecc/task-971\n"
        f"Task logs are available at: file://{log_file}\n"
        "Task Description: pytest tests/qt/test_menu_float.py"
    )
    started = parse_background_task_start(start_text)
    assert started is not None
    assert started.task_id == "fe8b1649-98a5-451d-b488-baa889ab0ecc/task-971"
    assert started.log == log_file
    assert started.description == "pytest tests/qt/test_menu_float.py"
    assert started.run_id == harness_run_id(started.task_id)

    finished = parse_background_task_end(
        'Task id "fe8b1649-98a5-451d-b488-baa889ab0ecc/task-971" finished with result:\n'
        "Command exited with code 0.\n",
        at=100.0,
    )
    assert finished is not None
    assert finished.task_id == started.task_id
    assert isinstance(finished.outcome, ExitedOutcome)
    assert finished.outcome.code == 0

    returned = parse_background_task_end(
        'Task id "fe8b1649-98a5-451d-b488-baa889ab0ecc/task-971" finished with result:\ndone',
        at=101.0,
    )
    assert returned is not None
    assert isinstance(returned.outcome, ReturnedOutcome)

    canceled = parse_background_task_end(
        'Task id "fe8b1649-98a5-451d-b488-baa889ab0ecc/task-860" was canceled with result:',
        at=102.0,
    )
    assert canceled is not None
    assert isinstance(canceled.outcome, KilledOutcome)


def test_parse_subagent_start_and_reply_sender(tmp_path: Path) -> None:
    sub_transcript = tmp_path / "52633280-3dee-492c-9ed3-6d5f99387472" / ".system_generated" / "logs" / "transcript.jsonl"
    text = (
        "Created the following subagent:\n"
        "{\n"
        '  "conversationId": "52633280-3dee-492c-9ed3-6d5f99387472",\n'
        f'  "logAbsoluteUri": "file://{sub_transcript}",\n'
        '  "workspaceUris": ["file:///tmp/repo"]\n'
        "}\n"
    )
    started = parse_subagent_start(text)
    assert started is not None
    assert started.subagent_id == AntigravitySubagentId("52633280-3dee-492c-9ed3-6d5f99387472")
    assert started.subagent_id.fork == "agy-526332803dee"
    assert started.transcript == sub_transcript

    sender = parse_subagent_reply_sender(
        "[Message] timestamp=2026-12-04T16:30:32Z sender=52633280-3dee-492c-9ed3-6d5f99387472 priority=MESSAGE_PRIORITY_HIGH content=Done"
    )
    assert sender == started.subagent_id
    assert parse_subagent_reply_sender("[Message] timestamp=2026-12-04T16:30:32Z sender=system content=hi") is None


@pytest.mark.asyncio
async def test_antigravity_activity_observer_tracks_background_tasks_in_thread_branch(
    comms: Comms, tmp_path: Path,
) -> None:
    worktree = Checkout(tmp_path)
    parent = comms.threads.claim_thread("agy-parent", tags=frozenset({"comms"}), worktree=worktree)

    parent_transcript = (
        tmp_path
        / "brain"
        / "parent-conv"
        / ".system_generated"
        / "logs"
        / "transcript.jsonl"
    )
    parent_transcript.parent.mkdir(parents=True)
    parent_transcript.write_text("", encoding="utf-8")
    task_log = tmp_path / "brain" / "parent-conv" / ".system_generated" / "tasks" / "task-7.log"
    task_log.parent.mkdir(parents=True)
    task_log.write_text("running...\n", encoding="utf-8")

    observer = AntigravityActivityObserver(
        comms=comms,
        parent_thread=parent.name,
        incarnation=parent.incarnation,
        parent_transcript=parent_transcript,
        host_process=ProcessIdentity.current(),
    )
    observer.observe_tool_output(
        "run_command",
        "Run pytest suite",
        (
            "Tool is running as a background task with task id: parent-conv/task-7\n"
            f"Task logs are available at: file://{task_log}\n"
        ),
    )

    branch = ServedCommsThreadBranchTool(thread=parent.name).apply(comms, PeerCaller(parent.name))
    assert len(branch.background_runs.live) == 1
    run = branch.background_runs.live[0]
    assert isinstance(run, HarnessTaskRun)
    assert run.work == "Run pytest suite"
    assert run.log == task_log

    # Simulate task completion arriving in parent transcript SYSTEM_MESSAGE.
    observer._apply_text(
        '[Message] timestamp=2026-12-04T18:00:00Z sender=parent-conv/task-7 '
        'priority=MESSAGE_PRIORITY_HIGH content=Task id "parent-conv/task-7" finished with result:\n'
        "Command exited with code 0.",
        default_description="",
        at=200.0,
    )

    branch_after = ServedCommsThreadBranchTool(thread=parent.name).apply(
        comms, PeerCaller(parent.name)
    )
    assert branch_after.background_runs.live == ()
    stored = BackgroundRunStore.of(comms).run(run.run_id).require_present()
    assert isinstance(stored.state, ToldState)
    assert isinstance(stored.state.outcome, ExitedOutcome)
    assert stored.state.outcome.code == 0
    # Harness owns its own log file; Core must never unlink it.
    assert task_log.is_file()
    await observer.close()


@pytest.mark.asyncio
async def test_antigravity_activity_observer_registers_and_archives_subagent_fork(
    comms: Comms, tmp_path: Path,
) -> None:
    worktree = Checkout(tmp_path)
    parent = comms.threads.claim_thread("openhcs", tags=frozenset({"openhcs"}), worktree=worktree)

    parent_transcript = (
        tmp_path
        / "brain"
        / "a8c7b9d7-b45d-4eb7-ae78-2a58a026c804"
        / ".system_generated"
        / "logs"
        / "transcript.jsonl"
    )
    parent_transcript.parent.mkdir(parents=True)
    parent_transcript.write_text("", encoding="utf-8")

    sub_id = "2049a1bb-690c-4975-94aa-c27ee34c3f3a"
    sub_transcript = (
        tmp_path
        / "brain"
        / sub_id
        / ".system_generated"
        / "logs"
        / "transcript.jsonl"
    )
    sub_transcript.parent.mkdir(parents=True)
    sub_transcript.write_text(
        json.dumps(
            {
                "step_index": 0,
                "source": "MODEL",
                "type": "PLANNER_RESPONSE",
                "status": "DONE",
                "created_at": "2026-12-04T16:18:55Z",
                "thinking": "Inspecting failure",
                "tool_calls": [{"name": "read_file", "args": {"Path": '"/tmp/foo.py"'}}],
            }
        )
        + "\n",
        encoding="utf-8",
    )

    observer = AntigravityActivityObserver(
        comms=comms,
        parent_thread=parent.name,
        incarnation=parent.incarnation,
        parent_transcript=parent_transcript,
        host_process=ProcessIdentity.current(),
    )
    observer.observe_tool_output(
        "invoke_subagent",
        "Research subagent",
        (
            "Created the following subagent:\n"
            "{\n"
            f'  "conversationId": "{sub_id}",\n'
            f'  "logAbsoluteUri": "file://{sub_transcript}"\n'
            "}\n"
        ),
    )

    fork_name = AntigravitySubagentId(sub_id).fork
    for _ in range(40):
        if fork_name in comms.registry and not comms.registry.status(fork_name).is_archived():
            break
        await asyncio.sleep(0.05)

    assert fork_name in comms.registry
    child = comms.registry.require(fork_name)
    assert isinstance(child, ForkThread)
    assert child.teammate() == parent.name
    assert not comms.registry.status(fork_name).is_archived()

    # Subagent finishes its turn with a reply and no tool_calls.
    with sub_transcript.open("a", encoding="utf-8") as fh:
        fh.write(
            json.dumps(
                {
                    "step_index": 1,
                    "source": "MODEL",
                    "type": "PLANNER_RESPONSE",
                    "status": "DONE",
                    "created_at": "2026-12-04T16:19:00Z",
                    "content": "Found the root cause.",
                    "tool_calls": [],
                }
            )
            + "\n"
        )

    for _ in range(60):
        if comms.registry.status(fork_name).is_archived():
            break
        await asyncio.sleep(0.05)

    assert comms.registry.status(fork_name).is_archived()
    await observer.close()


# --- test_asked_questions.py ---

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


# --- test_claude_permission_prompt.py ---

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


# --- test_compact_tool_replies.py ---

@dataclass(frozen=True)
class _AbsentMarker(NullMember):
    pass


@dataclass(frozen=True)
class _SampleToolResult(ToolResult):
    title: str
    ref: MessageReference
    notes: tuple[str, ...] = ()
    empty: str = ""
    absent: _AbsentMarker = _AbsentMarker()
    hidden: Annotated[str, WireExclude()] = "secret"
    agent_comms_kind: str = "noise"


def test_inherited_compact_text_strips_noise_and_formats_nested_domain_values() -> None:
    ref = MessageReference(42, FieldCodec.decode(MessageId, "abcdef012345"))
    reply = _SampleToolResult(title="Ready", ref=ref, notes=("one", "two"))
    text = reply.compact_text()
    assert "title: Ready" in text
    assert "ref: 42-abcdef012345" in text
    assert "notes: one, two" in text
    assert "agentCommsKind" not in text and "agent_comms_kind" not in text
    assert "hidden" not in text and "secret" not in text
    assert "absent" not in text and "empty" not in text
    assert "{" not in text


def test_answered_call_keeps_structured_content_and_renders_compact_text(comms: Comms) -> None:
    comms.registry.declare(NativeThread("alpha", frozenset({"comms"}), Checkout(comms.root)))
    comms.registry.declare(ExternalThread("beta", frozenset({"comms"}), Checkout(comms.root)))
    comms.channels.create_tag("comms")
    caller = ThreadCaller("alpha")

    send_req = ServedRequest.member_named("comms_send").decoded(
        comms, {"to": "#comms", "body": "line one\nline two — detailed body"},
    )
    reply, board, text = send_req.answered_parts(comms, caller)
    mcp_result = AnsweredCall(reply, board, text).result()
    assert mcp_result.structured_content == reply
    assert mcp_result.content[0].text.startswith("Sent ")
    assert "#comms" in mcp_result.content[0].text
    assert "detailed body" not in mcp_result.content[0].text
    assert "agentCommsKind" not in mcp_result.content[0].text

    hist_req = ServedRequest.member_named("comms_history").decoded(
        comms, {"peer": "#comms", "limit": 10},
    )
    h_reply, h_board, h_text = hist_req.answered_parts(comms, caller)
    h_mcp = AnsweredCall(h_reply, h_board, h_text).result()
    assert h_mcp.structured_content == h_reply
    assert "#comms (1 msgs)" in h_mcp.content[0].text
    assert "line one\nline two — detailed body" in h_mcp.content[0].text
    assert '\\n' not in h_mcp.content[0].text

    threads_req = ServedRequest.member_named("comms_threads").decoded(comms, {})
    t_reply, t_board, t_text = threads_req.answered_parts(comms, caller)
    assert len(t_text) < len(FieldCodec.compact(t_reply))
    assert "alpha" in t_text and "beta" in t_text

    channels_req = ServedRequest.member_named("comms_channels").decoded(comms, {})
    c_reply, c_board, c_text = channels_req.answered_parts(comms, caller)
    assert "#comms (2:" in c_text and "alpha" in c_text and "beta" in c_text

    inbox_req = ServedRequest.member_named("comms_inbox").decoded(comms, {"thread": "beta"})
    i_reply, i_board, i_text = inbox_req.answered_parts(comms, caller)
    assert "Inbox (1 msgs)" in i_text
    assert "line one\nline two — detailed body" in i_text


def test_comms_board_renders_live_board_when_no_heartbeat_frame_exists(comms: Comms) -> None:
    """External-watch fleets have no native Pi heartbeat writing team_frames.json;
    comms_board must still return an accurate live board instead of BoardUnavailable."""
    comms.registry.declare(NativeThread("alpha", frozenset({"comms"}), Checkout(comms.root)))
    caller = ThreadCaller("alpha")
    goal_req = ServedRequest.member_named("comms_set_goal").decoded(
        comms, {"text": "Keep the board always live"},
    )
    goal_req.answered_parts(comms, caller)

    board_req = ServedRequest.member_named("comms_board").decoded(comms, {})
    b_reply, _, b_text = board_req.answered_parts(comms, caller)
    assert "Installed:" in b_text
    assert "Active teammates" in b_text
    assert "Open problems: none" in b_text
    assert "last completed" not in b_text
    assert b_reply["lines"] == list(b_text.splitlines())

    num_req = ServedRequest.member_named("comms_problem_number").decoded(comms, {})
    _, _, n_text = num_req.answered_parts(comms, caller)
    assert n_text.startswith("Reserved problem P")

    list_req = ServedRequest.member_named("comms_todo_list").decoded(comms, {})
    _, _, l_text = list_req.answered_parts(comms, caller)
    assert l_text == "No open problems"

    hud_req = ServedRequest.member_named("comms_hud").decoded(comms, {})
    h_reply, _, h_text = hud_req.answered_parts(comms, caller)
    assert "Live bus snapshot:" in h_text
    assert "Nothing is refreshing these rows" not in h_text
    assert "last completed" not in h_text
    assert "Codex usage unreadable" not in h_text
    assert "Team load 0" in h_text
    assert "alpha: no pending order" in h_text
    assert h_reply["teammate"]["name"] == "alpha"
    assert FieldCodec.decode(RecipientHud, h_reply).teammate.name == "alpha"

    load_req = ServedRequest.member_named("comms_team_load").decoded(comms, {})
    load_reply, _, load_text = load_req.answered_parts(comms, caller)
    assert "Live bus snapshot:" in load_text
    assert "Nothing is refreshing these rows" not in load_text
    assert "last completed" not in load_text
    assert "load 0" in load_text
    assert load_reply["load"]["owed"] == 0
    assert FieldCodec.decode(TeamLoad, FieldCodec.encode(TeamLoad.live(comms))).load.owed == 0

    rules_req = ServedRequest.member_named("comms_standing_rules").decoded(comms, {})
    _, _, rules_text = rules_req.answered_parts(comms, caller)
    assert "Load: 0" in rules_text

    # Real service failures still surface loud on live board, HUD, and load reads.
    ServicePassStore.at(comms.root).failed("TeamHeartbeat", RuntimeError("boom"))
    _, _, failed_board = board_req.answered_parts(comms, caller)
    _, _, failed_hud = hud_req.answered_parts(comms, caller)
    _, _, failed_load = load_req.answered_parts(comms, caller)
    for rendered in (failed_board, failed_hud, failed_load):
        assert "RuntimeError: boom" in rendered


def test_chokehold_released_without_pattern_catalog_recitation(comms: Comms) -> None:
    thread = comms.registry.declare(NativeThread("alpha", frozenset({"comms"}), Checkout(comms.root)))
    reply = Message("alpha", "user", "Fixed the stuck build directly.", InfoKind, timestamp=100.0, seq=1)
    assert len(ChokeholdReleased.judged(thread.incarnation, reply, ())) == 1


def test_scoped_ui_caller_omits_unused_text_copy_and_mcp_gzips_large_replies(comms: Comms) -> None:
    namespace = comms.registry.store.prepare_native_root().namespace
    ui_caller = UiReadCaller(UiGrantId.mint(), namespace)
    req = ServedRequest.member_named("comms_channels").decoded(comms, {})
    answered = ui_caller.answered_call(req, comms, ui_caller)
    assert isinstance(answered, StructuredAnsweredCall)
    result = answered.result()
    assert result.content == ()
    assert result.structured_content == req.replied(comms, ui_caller)

    large_payload = {"data": "x" * 2048}
    gz_request = SimpleNamespace(headers={"Accept-Encoding": "gzip, deflate"})
    gz_response = McpMessage.json_response(gz_request, large_payload)
    assert gz_response.headers["Content-Encoding"] == "gzip"
    assert json.loads(gzip.decompress(gz_response.body)) == large_payload

    plain_request = SimpleNamespace(headers={})
    plain_response = McpMessage.json_response(plain_request, large_payload)
    assert "Content-Encoding" not in plain_response.headers
    assert json.loads(plain_response.body) == large_payload


# --- test_connector_approval_audience.py ---

LINK = "https://laptop.example.ts.net/approve/some-request/some-secret"


class Arrived:
    """Only the headers decide the audience, so a test states them and nothing else."""

    def __init__(self, **headers: str) -> None:
        self.headers = headers


def query() -> AuthorizationQuery:
    return AuthorizationQuery(
        response_type="code",
        client_id=OAuthClientId("client"),
        redirect_uri=OAuthRedirectUri(URL("https://claude.ai/api/mcp/auth_callback")),
        code_challenge="challenge",
        code_challenge_method="S256",
    )


def test_tailscale_marks_the_public_arrivals() -> None:
    """Tailscale sets this header on the way in from the internet and on nothing else, so a
    missing header is a caller tailscale admitted first (transport/served_endpoints.py)."""
    assert isinstance(ApprovalAudience.of(Arrived()), TailnetAudience)
    assert isinstance(
        ApprovalAudience.of(Arrived(**{ApprovalAudience.funnel_header: "?1"})), PublicAudience
    )


def test_a_tailnet_browser_is_shown_its_own_link() -> None:
    """The person at that browser is the owner; sending them elsewhere for their own link
    protects nobody and strands them whenever comms cannot deliver."""
    page = TailnetAudience().deliver(None, "claude.ai", LINK)
    assert LINK in page


def test_a_public_browser_is_never_shown_the_link() -> None:
    """Anyone who knows the hostname reaches /authorize through Funnel, so printing the link
    would let a stranger approve their own browser."""
    sent: list[tuple[str, str]] = []

    class Connector:
        def request_approval(self, client: str, link: str) -> None:
            sent.append((client, link))

    page = PublicAudience().deliver(Connector(), "claude.ai", LINK)
    assert LINK not in page
    assert sent == [("claude.ai", LINK)]


def test_the_connector_speaks_as_itself_not_as_an_agent() -> None:
    """A sign-in on this bus answered 500 with `UnregisteredThreadError: Sender 'claude-ai'`,
    because the connector borrowed a granted token's authority to speak as itself. The suite
    stayed green because tests/test_connector.py declares a claude-ai thread of their own;
    the one case that deletes it exercises reads, never the approval notice.

    `CALLER` is still right for what a granted token acts as. The connector is a service and
    declares its own identity before publishing, as `installer (service)` already does.
    """

    assert issubclass(ApprovalSender, ServiceSender)
    assert ApprovalSender.sender == "connector" != CALLER.name


def test_every_authorize_issues_the_secret_it_minted() -> None:
    """A second call used to keep the first record and drop the secret it had just minted, so
    the browser held one this store had never kept and require_approval could only refuse it:
    one fact, the live secret, split between the caller and the store."""
    asked, now = query(), time.time()
    first = ConnectorGrants().waiting(asked, digest("first"), now)
    second = first.waiting(asked, digest("second"), now)

    assert second.require_approval(asked.request_id, "second", now).approval_digest == digest(
        "second"
    )
    with pytest.raises(Exception):
        second.require_approval(asked.request_id, "first", now)


def test_re_issuing_one_request_does_not_consume_the_queue() -> None:
    """Replacing a waiting request keeps one entry, so a retrying browser cannot fill the
    owner's approval queue by itself."""
    asked, now = query(), time.time()
    grants = ConnectorGrants()
    for attempt in range(ConnectorGrants.waiting_limit + 3):
        grants = grants.waiting(asked, digest(f"secret-{attempt}"), now)
    assert len(grants.requests) == 1


# --- test_message_files.py ---

def upload(name: str, content: bytes, mime_type: str = "application/octet-stream") -> FileUpload:
    return FileUpload(name, mime_type, base64.b64encode(content).decode("ascii"))


@pytest.fixture
def threads(comms: Comms) -> Comms:
    prepare_native_comms(comms)
    for name, tags in (("recipient", {"general"}), ("outsider", set())):
        comms.registry.declare(NativeThread(name, frozenset(tags), Checkout(comms.root)))
    return comms


def user(comms: Comms) -> str:
    return comms.messaging.user_identity(Checkout(comms.root)).name


def send_human(comms: Comms, target: str, body: str, *files: FileUpload) -> MessagePublished:
    return HumanCaller().invoke(ServedCommsUserSendTool(target=target, body=body, files=files), comms)


async def post[R](client: TestClient, token: str, request: ToolRequest[R], number: int) -> R:
    call = ToolsCallMessage(jsonrpc="2.0", id=number, params=ToolCall(
        request.declared_name, FieldCodec.encode_fields(request)))
    response = await client.post("/mcp", json=FieldCodec.encode(call),
                                 headers={"Authorization": f"Bearer {token}"})
    assert response.status == 200
    reply = FieldCodec.decode(ToolsCallReply, await response.json()).result
    assert reply.is_error is False, reply.content
    return FieldCodec.decode(request.result_type(), reply.structured_content)


async def test_a_file_sent_from_a_remote_ui_is_the_file_its_recipient_reads(
    threads: Comms, tmp_path: Path,
) -> None:
    """Over the connector, as the phone sends: a file over the transport's default 1 MiB body
    rides the human send, the UI lists it beside its page, and the agent it went to reads the
    same bytes back through the message."""
    comms = threads
    content = os.urandom(2 * 1024 * 1024 + 3)
    sent = upload("trace.bin", content)
    store = ConnectorStore.at(tmp_path / "auth")
    namespace = comms.registry.store.privacy().namespace
    token = store.update(lambda grants: grants.ui_issued(namespace, 60, UiAccess)).token
    async with TestServer(Connector(store, "http://127.0.0.1:18766", comms.root).application()) as server:
        async with TestClient(server) as client:
            published = await post(client, token, CommsUserSendTool(
                target="recipient", body="the trace", files=(sent,)), 1)
            me = user(comms)
            listed = await post(client, token, CommsMessageFilesTool(
                conversation="recipient", participant=me, messages=(published.message.source,)), 2)
            (file,) = listed.files
            assert (file.message, file.position, file.name, file.size) == (
                published.message.source, 0, "trace.bin", len(content))
            read = await post(client, token, CommsMessageFileTool(
                conversation="recipient", participant=me, message=file.message, position=0), 3)
    assert base64.b64decode(read.data) == content
    assert read.file == file
    fetched = ThreadCaller("recipient").invoke(ServedCommsMessageFileTool(
        conversation=me, message=published.message.source, position=0), comms)
    assert isinstance(fetched, MessageFileContent)
    assert base64.b64decode(fetched.data) == content
    (stored,) = comms.bus.inbox("recipient").page.messages
    assert stored.body == "the trace"


def test_an_agent_send_carries_files_after_its_sender_retires(threads: Comms) -> None:
    comms = threads
    sent = CommsSendTool(target="recipient", body="the log", files=(upload("log.txt", b"line\n", "text/plain"),))
    published = ThreadCaller("outsider").invoke(sent, comms)
    assert "files" not in FieldCodec.encode(CommsSendTool(target="recipient", body="none"))
    request = ServedCommsMessageFilesTool(
        conversation="outsider", messages=(published.message.source,)
    )
    listed = ThreadCaller("recipient").invoke(request, comms)
    comms.registry.remove("outsider")
    retained = ThreadCaller("recipient").invoke(request, comms)
    assert isinstance(listed, MessageFilesRead)
    assert retained == listed
    assert [(file.name, file.mime_type, file.size) for file in listed.files] == [
        ("log.txt", "text/plain", 5)
    ]


def test_files_over_the_message_limit_are_refused_before_anything_is_written(threads: Comms) -> None:
    comms = threads
    with pytest.raises(ValueError):
        upload("big.bin", b"x" * (MAX_MESSAGE_FILE_BYTES + 1))
    with pytest.raises(ValueError):
        FieldCodec.decode(CommsUserSendTool, {
            "to": "recipient", "body": "big",
            "files": [{"name": "big.bin", "mimeType": "application/octet-stream",
                       "data": base64.b64encode(b"x" * (MAX_MESSAGE_FILE_BYTES + 1)).decode()}],
        })
    before = comms.bus.bus.revision()
    half = MAX_MESSAGE_FILE_BYTES // 2 + 1
    with pytest.raises(ValueError):
        send_human(comms, "recipient", "two halves", upload("a.bin", b"a" * half), upload("b.bin", b"b" * half))
    assert comms.bus.bus.revision() == before
    assert not MessageFiles(comms.root).path.exists()
    for name, mime_type, data in (("../escape", "text/plain", "aGk="), ("..", "text/plain", "aGk="),
                                  (".", "text/plain", "aGk="), ("a\\b", "text/plain", "aGk="),
                                  ("note.txt", "not a type", "aGk="),
                                  ("note.txt", "text/plain", "not base64!"), ("empty.txt", "text/plain", "")):
        with pytest.raises(ValueError):
            FileUpload(name, mime_type, data)


def test_a_reader_outside_the_conversation_is_refused_its_files(threads: Comms) -> None:
    """Files are read by the rule that reads their message: a DM's files only by its
    participants, a channel's by whoever reads the channel."""
    comms = threads
    published = send_human(comms, "recipient", "for you", upload("secret.txt", b"secret", "text/plain"))
    me = user(comms)
    for request in (
        ServedCommsMessageFileTool(conversation=me, message=published.message.source, position=0),
        ServedCommsMessageFilesTool(conversation=me, messages=(published.message.source,)),
        ServedCommsMessageFileTool(conversation="#general", message=published.message.source, position=0),
    ):
        with pytest.raises(ToolRefusedError):
            ThreadCaller("outsider").invoke(request, comms)
    with pytest.raises(ToolRefusedError):
        ThreadCaller("recipient").invoke(ServedCommsMessageFileTool(
            conversation=me, message=published.message.source, position=1), comms)
    posted = ThreadCaller("recipient").invoke(CommsSendTool(
        target="#general", body="for all", files=(upload("notes.txt", b"notes", "text/plain"),)), comms)
    read = ThreadCaller("outsider").invoke(ServedCommsMessageFileTool(
        conversation="#general", message=posted.message.source, position=0), comms)
    assert base64.b64decode(read.data) == b"notes"


def test_a_page_of_messages_with_files_is_the_page_a_reader_before_files_decodes(threads: Comms) -> None:
    """Files are rows beside the bus, so the page and every message on it encode exactly as
    they did before files existed: no key a decoder that rejects unknown fields could refuse.
    tools/old_reader_decodes_files.py runs the installed runtime's own decoder over the same
    page."""
    comms = threads
    send_human(comms, "recipient", "with a file", upload("a.png", b"\x89PNG", "image/png"))
    send_human(comms, "recipient", "without one")
    page = HumanCaller().invoke(ServedCommsConversationPageTool(
        conversation=CommandTarget.named("recipient"), project=Checkout(comms.root)), comms)
    encoded = json.dumps(FieldCodec.encode(page))
    messages_encoded = json.dumps(FieldCodec.encode(page.messages))
    assert '"files"' not in messages_encoded and "mimeType" not in messages_encoded
    decoded = FieldCodec.decode(MessagePage, json.loads(encoded))
    assert [message.body for message in decoded.messages] == ["with a file", "without one"]


def test_message_files_are_a_carried_bus_file_the_installer_reconciles(threads: Comms) -> None:
    comms = threads
    published = send_human(comms, "recipient", "kept", upload("kept.txt", b"kept", "text/plain"))
    path = MessageFiles(comms.root).path
    assert path in DurableFile.paths_in(comms.root)
    assert ReconciledFile.existing_in(comms.root)[path] is MessageFiles
    with closing(MessageFiles.writer(path, isolation_level=None)) as db:
        with SQLiteFile.write_transaction(db):
            MessageFiles.carry_schema(db)
        assert not MessageFiles.schema_differs(db)
    (file,) = MessageFiles(comms.root).of((published.message.source,))
    assert base64.b64decode(MessageFiles(comms.root).content(file).data) == b"kept"
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT count(*) FROM file_content").fetchone() == (1,)


# --- test_tailnet_buses.py ---

STATUS = {
    "Self": {"HostName": "laptop", "DNSName": "laptop.tail553874.ts.net.",
             "TailscaleIPs": ["100.98.83.32"], "Online": True, "UserID": 12345},
    "User": {"12345": {"LoginName": "user@example.com"}},
    "Peer": {
        "nodekey:b": {"HostName": "desktop", "TailscaleIPs": ["100.124.133.120", "fd7a::1"],
                      "Online": True},
        "nodekey:a": {"HostName": "Pixel 8a", "TailscaleIPs": ["100.112.213.110"], "Online": True},
        "nodekey:c": {"HostName": "spare", "TailscaleIPs": ["100.1.1.1"], "Online": False},
    },
}


def test_the_peers_are_tailscales_own_list_without_this_machine():
    """Tailscale owns which machines exist; nothing here keeps a second list of them."""
    peers = TailnetPeer.listed(STATUS)
    assert [peer.name for peer in peers] == ["Pixel 8a", "desktop", "spare"]
    assert [peer.online for peer in peers] == [True, True, False]
    # The tailnet IPv4, which resolves without MagicDNS.
    assert [peer.address for peer in peers] == ["100.112.213.110", "100.124.133.120", "100.1.1.1"]
    assert "laptop" not in [peer.name for peer in peers], "this machine's bus is the local one"


def test_the_probe_asks_the_peers_own_cli_in_batch_mode():
    """A peer that wants a password is unreachable, not a prompt nobody is there to answer."""
    peer = TailnetPeer("desktop", "100.124.133.120", True)
    command = TailnetBuses.probe_command(peer)
    assert command[0] == "ssh"
    assert "BatchMode=yes" in command
    assert TailnetBuses.status_command() == ("tailscale", "status", "--json")


def test_every_peer_gets_the_member_that_says_what_it_answered():
    """A peer left out of the list reads as a peer without a bus; those need different answers."""
    peer = TailnetPeer("desktop", "100.124.133.120", True)
    registry = json.dumps({"threads": [{"name": "claude-a-toad"}, {"name": "claude-b"}]})

    held = TailnetBuses.found(peer, 0, registry)
    assert isinstance(held, PeerHoldsBus)
    assert held.threads == 2 and held.label() == "desktop · 2 threads"

    refused = TailnetBuses.found(peer, 255, "ssh: connect to host: Network is unreachable\n")
    assert isinstance(refused, PeerUnreachable)
    assert refused.refusal.endswith("Network is unreachable")
    assert refused.label() == "desktop · unreachable"

    silent = TailnetBuses.found(peer, 0, "bash: agent-comms: command not found\n")
    assert isinstance(silent, PeerWithoutBus)
    assert silent.label() == "desktop · no bus answered"

    down = TailnetBuses.found(TailnetPeer("spare", "100.1.1.1", False), 0, "")
    assert isinstance(down, PeerOffline)
    assert down.label() == "spare · offline"


def test_a_peer_with_no_address_is_named_rather_than_dropped():
    assert isinstance(TailnetBuses.found(TailnetPeer("ghost", "", True), 0, ""), PeerOffline)
    assert TailnetPeer.reached({"TailscaleIPs": ["fd7a::1"]}) == "", "no IPv4 to reach it on"


def test_this_machine_reads_its_own_identity_from_the_same_status():
    me = TailnetSelf.from_status(STATUS)
    assert me.dns_name == "laptop.tail553874.ts.net"
    assert me.owner_login == "user@example.com"


# --- test_zmq_comms_server.py ---

def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    # Keep port + control_port_offset (1000) well inside TCP port range.
    return port if port < 60000 else 17790


def _start_server_thread(
    server: CommsZMQServer,
) -> tuple[threading.Thread, threading.Event]:
    stop = threading.Event()
    started = threading.Event()

    def _run() -> None:
        server.start()
        started.set()
        try:
            while server.is_running() and not stop.is_set():
                server.process_messages()
                time.sleep(0.005)
        finally:
            server.stop()

    thread = threading.Thread(target=_run, daemon=True)
    thread.start()
    assert started.wait(timeout=5.0)
    return thread, stop


@pytest.mark.parametrize(
    ("cli_mode", "expected_transport"),
    [
        (CliTransportMode.ZMQ_IPC, TransportMode.IPC),
        (CliTransportMode.ZMQ_TCP, TransportMode.TCP),
    ],
)
def test_zmq_comms_server_unified_cli_core_access_and_live_events(
    comms,
    cli_mode: CliTransportMode,
    expected_transport: TransportMode,
) -> None:
    transport = resolve_transport_mode(TransportMode(cli_mode.zmq_transport_name()))
    assert transport is expected_transport
    port = _free_port()
    config = CommsZMQConfig.for_root(comms.root, port=port)
    server = CommsZMQServer(
        comms,
        port=port,
        host="127.0.0.1",
        transport_mode=transport,
        config=config,
    )
    thread, stop = _start_server_thread(server)
    startup_statuses: list[EndpointStartupStatus] = []
    client = CommsZMQClient(
        comms.root,
        port=port,
        host="127.0.0.1",
        transport_mode=transport,
        config=config,
        connection_status_callback=startup_statuses.append,
        caller_thread="claude-cli-1",
    )
    try:
        # 1. ZMQServerScanService discovers the running comms server and returns PongResponse.
        scanner = ZMQServerScanService(
            config=config,
            host="127.0.0.1",
            transport_mode=transport,
            timeout_ms=1000,
        )
        snapshot = scanner.scan_ports((port,))
        assert len(snapshot.responses) == 1
        assert snapshot.responses[0].ready is True
        assert snapshot.responses[0].server == "CommsZMQServer"

        # 2. Client connects to existing server with live EndpointStartupStatus callbacks.
        assert client.connect_existing(timeout=3.0) is True
        assert client.is_connected() is True
        assert any(status.phase.value == "connected" for status in startup_statuses)

        # 3. Unified CLI attach / heartbeat updates live server state and broadcasts PUB event.
        attached = client.attach_cli("claude-cli-1", client_kind="claude", pid=4242)
        assert isinstance(attached, CommsPongResponse)
        assert attached.bus_root == str(comms.root)
        assert attached.connected_clis == ("claude-cli-1",)
        assert attached.active_executions == 1
        assert attached.workers is not None and attached.workers[0].status == "claude:claude-cli-1"

        heartbeated = client.heartbeat_cli("claude-cli-1", pid=4242)
        assert heartbeated.connected_clis == ("claude-cli-1",)

        # 4. The socket names its caller but proves nothing, so a CLI's call runs as its own
        # thread: an owner-only edit is refused, and a read sees what the owner set.
        settings = {"rule_gate.audit": "required", "thread.thinking_level": "low"}
        with pytest.raises(RuntimeError, match="human"):
            client.call(CommsSetAgentSettingsTool(scope="project::agent-comms", values=settings))
        ServedRequest.serving(
            CommsSetAgentSettingsTool(scope="project::agent-comms", values=settings)
        ).apply(comms, HumanCaller())

        read_back = client.call(
            CommsAgentSettingsTool(scope="project::agent-comms::thread::claude-cli-1")
        )
        assert isinstance(read_back, ScopedSettingsProjection)
        assert read_back.resolved["thread.thinking_level"].value == "low"
        assert read_back.resolved["rule_gate.audit"].value == "required"

        # 5. Detach clears connected CLI and emits CliDetachedEvent.
        detached = client.detach_cli("claude-cli-1", pid=4242)
        assert detached.connected_clis == ()
        assert detached.active_executions == 0

        # Drain live PUB/SUB events (give ZMQ socket a moment to deliver).
        events = []
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            events.extend(client.poll_events())
            if any(isinstance(ev, CliDetachedEvent) for ev in events):
                break
            time.sleep(0.02)
        assert any(
            isinstance(ev, CliAttachedEvent) and ev.thread_name == "claude-cli-1" for ev in events
        )
        assert any(
            isinstance(ev, ToolExecutedEvent)
            and ev.tool_name == "comms_set_agent_settings"
            and not ev.ok
            for ev in events
        )
        assert any(
            isinstance(ev, CliDetachedEvent) and ev.thread_name == "claude-cli-1" for ev in events
        )

        # 6. Graceful shutdown over control socket stops the server cleanly.
        shutdown = client.shutdown_server()
        assert shutdown.succeeded is True
        assert shutdown.acknowledged is True
        thread.join(timeout=3.0)
        assert not thread.is_alive()
    finally:
        client.disconnect()
        stop.set()
        thread.join(timeout=3.0)


