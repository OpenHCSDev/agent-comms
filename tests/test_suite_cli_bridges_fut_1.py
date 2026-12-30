"""Consolidated cli_bridges behavioral regression suite (4 modules, 24 tests)."""

from __future__ import annotations

import asyncio
import json
import sys
from contextlib import closing
import pytest
from pydantic import ValidationError
from agent_comms.cli_bridges.cli_protocol import FailedCoreError, UnavailableCoreError, WatchLine
from agent_comms.cli_bridges.wire_models import WireModel
from agent_comms.cli_bridges.shared import Binding, GivenBinding, StoredBinding
from agent_comms.cli_support.cli_runtime import CliInvocation
from agent_comms.coordination.errors import CoordinationReadUnavailable
from python_introspect.nominal.field_codec import RecordProblems
from agent_comms.projects.checkouts import Checkout
from agent_comms.registry.thread_identity import RecordedThreadIncarnation
from agent_comms.registry.threads import NativeThread
from agent_comms.storage.locked_store import SQLiteFile
from journal_binding_cases import concurrent_bindings
from agent_comms.cli_bridges.codex_protocol import RPC_RESPONSE, CodexReply, ItemStream
from agent_comms.cli_bridges.harness_questions import QuestionsOnBus
from agent_comms.comms import Comms
from agent_comms.execution.questions import FilledAnswer, PermissionOptionId, SelectedAnswer
from agent_comms.transport.asked_questions import AskedQuestions
from asked_person_fixture import answer_when_asked, until_asked
from pathlib import Path
from agent_comms.cli_bridges.antigravity_rule_gate import AntigravityRuleGate
from agent_comms.cli_bridges.hook_requests import ReminderCall
from agent_comms.cli_bridges.shared import Binding, BridgeBeginning
from agent_comms.messaging.channel_targets import ChannelTarget, ThreadTarget
from agent_comms.registry.threads import ExternalThread
from agent_comms_hooks.skill import DeckStart, LightPrime, SessionSource
import aiohttp
from agent_comms.cli_bridges.opencode_protocol import OpenCodeEvent, OpenCodeReply, OpenCodeStream


# --- test_cli_error_family.py ---

WATCH_LINE = WireModel.adapter(WatchLine.declared_union())


def test_unknown_error_kind_is_not_a_retry():
    with pytest.raises(ValidationError):
        WATCH_LINE.validate_python({'type': 'new-unknown', 'error': 'database is locked'})


def test_an_unknown_command_names_the_family_it_looked_in(capsys):
    """argparse rewrites its `type=` callable's exception into `invalid <function> value`.

    So an unknown verb was reported as a bad caller name -- `order` is a command, not a
    caller -- and UnknownFamilyMember survived only as the fifth clause of the line. The
    verb is resolved from the CliCommand family after parsing, so the family's own error
    reaches the wire unchanged.
    """
    assert CliInvocation().invoke(['order', '--help'], sys.stdout) == 1
    decoded = WATCH_LINE.validate_json(capsys.readouterr().out)
    assert isinstance(decoded, FailedCoreError)
    assert "Unknown CliCommand name: 'order'" in decoded.error
    assert 'from_name' not in decoded.error


@pytest.mark.parametrize('arguments', [[], ['not-a-command'], ['watch']])
def test_argument_errors_use_the_same_single_line(arguments, capsys):
    assert CliInvocation().invoke(arguments, sys.stdout) == 1
    output = capsys.readouterr().out
    assert len(output.splitlines()) == 1
    assert isinstance(WATCH_LINE.validate_json(output), FailedCoreError)


@pytest.mark.asyncio
async def test_journal_concurrent_initialization_and_reopen_preserve_rows(tmp_path, bus):
    worker = r'''
import sqlite3
import sys
from pathlib import Path
from unittest.mock import patch
from agent_comms.cli_bridges.shared import Binding
from agent_comms.storage.store_files import LendingConnection

connect = sqlite3.connect
class PausedConnection(LendingConnection):
    first_create = True
    def execute(self, statement, *args, **kwargs):
        if self.first_create and statement.startswith('CREATE TABLE '):
            self.first_create = False
            print('ready', flush=True)
            assert sys.stdin.readline() == 'go\n'
        return super().execute(statement, *args, **kwargs)

with patch('sqlite3.connect', side_effect=lambda *a, **k: connect(*a, **{**k, 'factory': PausedConnection})):
    with Binding.open(Path(sys.argv[1])):
        pass
print('opened', flush=True)
'''

    async def open_together(*, fresh):
        children = []
        try:
            for _ in range(2):
                children.append(await asyncio.create_subprocess_exec(
                    sys.executable, '-c', worker, str(tmp_path),
                    stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE))
                if fresh and len(children) == 1:
                    # The first opener holds its write transaction at CREATE TABLE
                    # while the second opens; the second waits, then finds the schema.
                    ready = await asyncio.wait_for(children[0].stdout.readline(), 20)
                    assert ready == b'ready\n'
            results = await asyncio.wait_for(asyncio.gather(
                *(child.communicate(b'go\n') for child in children)), 20)
            assert [(child.returncode, out, err) for child, (out, err)
                    in zip(children, results)] == [(0, b'opened\n', b'')] * 2
        finally:
            for child in children:
                if child.returncode is None:
                    child.kill()
                await child.wait()

    await open_together(fresh=True)
    binding = Binding(root=str(tmp_path), owner=RecordedThreadIncarnation('viewer', 1.0),
                      thread='external-session', start=Binding.bus_head(str(tmp_path)))
    with Binding.open(tmp_path) as db:
        assert binding.bind(db) == binding
    await open_together(fresh=False)
    with Binding.open(tmp_path) as db:
        assert StoredBinding().bind(db) == binding


@pytest.mark.parametrize('conflicting', [False, True])
def test_concurrent_initial_binding_preserves_one_identity(
        tmp_path, conflicting, bus):

    first = Binding(root=str(tmp_path), owner=RecordedThreadIncarnation('viewer', 1.0),
                    thread='external-session', start=Binding.bus_head(str(tmp_path)))
    other = Binding(root=str(tmp_path), owner=RecordedThreadIncarnation('other-viewer', 2.0),
                    thread='external-session', start=Binding.bus_head(str(tmp_path)))
    results = concurrent_bindings(tmp_path, (first, other if conflicting else first))
    assert sum(kind == 'bound' for kind, _ in results) == (1 if conflicting else 2)
    assert sum(kind == 'rejected' for kind, _ in results) == int(conflicting)
    with Binding.open(tmp_path) as db:
        winner, = Binding.select(db)
        assert winner in (first, other)
        assert StoredBinding().bind(db) == winner
        assert winner.bind(db) == winner
        loser = other if winner == first else first
        with pytest.raises(ValueError):
            loser.bind(db)
        assert Binding.select(db) == [winner]


def test_existing_binding_lookup_does_not_acquire_a_writer(tmp_path, bus):
    binding = Binding(root=str(tmp_path), owner=RecordedThreadIncarnation('viewer', 1.0),
                      thread='external-session', start=Binding.bus_head(str(tmp_path)))
    with Binding.open(tmp_path) as db:
        assert binding.bind(db) == binding
        statements = []
        db.set_trace_callback(statements.append)
        with closing(SQLiteFile.writer(tmp_path / 'delivery.sqlite3')) as writer:
            writer.execute('BEGIN IMMEDIATE')
            assert StoredBinding().bind(db) == binding
            assert writer.in_transaction
        assert not any(sql.startswith(('BEGIN', 'COMMIT', 'ROLLBACK')) for sql in statements)


def test_given_binding_fields_override_the_stored_binding(tmp_path, comms):
    """A partial binding takes each missing field from the stored one; a field absent from
    both is refused by name, and a changed field still claims another conversation."""
    for name in ('viewer', 'other-viewer'):
        comms.registry.declare(NativeThread(name, frozenset(), Checkout(tmp_path)))
    with Binding.open(tmp_path) as db:
        with pytest.raises(RecordProblems, match='bus_thread'):
            GivenBinding({'root': str(comms.root)}).bind(db)
        stored = Binding(
            root=str(comms.root), owner=comms.registry.require('viewer').incarnation,
            thread='external-session', start=Binding.bus_head(str(comms.root)),
        ).bind(db)
        address = GivenBinding({'root': str(comms.root)}).bind(db)
        assert address == stored.address()
        assert address.registered(comms).bind(db) == stored
        other = GivenBinding({'bus_thread': 'other-viewer'}).bind(db)
        with pytest.raises(ValueError, match='another Core/CLI conversation'):
            other.registered(comms).bind(db)


# --- test_codex_questions.py ---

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


# --- test_compaction_owner_bus_messages.py ---

def _seed_bus_conversation(comms: Comms, tmp_path: Path) -> None:
    comms.channels.create_tag("comms")
    comms.channels.create_tag("other")
    worktree = Checkout(tmp_path)
    comms.registry.declare(
        ExternalThread("worker", frozenset({"comms"}), worktree, created_at=100.0)
    )
    comms.registry.declare(
        ExternalThread("peer", frozenset({"comms", "other"}), worktree, created_at=101.0)
    )
    comms.messaging.send_user_message(ChannelTarget("#comms"), "First channel directive", worktree=worktree)
    comms.messaging.send("peer", "#comms", "Agent chatter should be excluded")
    comms.messaging.send_user_message(ChannelTarget("#other"), "Unsubscribed channel directive", worktree=worktree)
    comms.messaging.send_user_message(ThreadTarget("worker"), "Direct DM directive for worker", worktree=worktree)
    comms.messaging.send_user_message(ChannelTarget("#comms"), "Latest channel directive", worktree=worktree)


def test_recent_owner_messages_filters_to_owner_dms_and_subscribed_channels(comms: Comms, tmp_path: Path) -> None:
    _seed_bus_conversation(comms, tmp_path)
    snapshot = comms.registry.snapshot()
    worker = snapshot.threads["worker"]

    messages = comms.bus.recent_owner_messages(worker, snapshot, limit=5)
    assert [m.body for m in messages] == [
        "First channel directive",
        "Direct DM directive for worker",
        "Latest channel directive",
    ]
    limited = comms.bus.recent_owner_messages(worker, snapshot, limit=2)
    assert [m.body for m in limited] == [
        "Direct DM directive for worker",
        "Latest channel directive",
    ]

    formatted = comms.bus.owner_bus_words(worker, snapshot, limit=5)
    assert "WHAT TRISTAN ACTUALLY SAID LAST ON THE BUS" in formatted
    assert "DM -> worker" in formatted
    assert "#comms" in formatted
    assert "Direct DM directive for worker" in formatted
    assert "Agent chatter" not in formatted
    assert "Unsubscribed channel" not in formatted


def test_deck_start_take_and_prime_inject_owner_bus_messages_while_slice_reminder_skips(
    comms: Comms, tmp_path: Path,
) -> None:
    _seed_bus_conversation(comms, tmp_path)
    snapshot = comms.registry.snapshot()
    worker = snapshot.threads["worker"]
    transcript = tmp_path / "transcript.jsonl"
    transcript.write_text("", encoding="utf-8")
    binding = Binding(
        root=str(comms.root),
        thread="sess-1",
        start=BridgeBeginning(),
        owner=worker.incarnation,
    )

    start = DeckStart(
        session_id="sess-1",
        transcript_path=str(transcript),
        hook_event_name="SessionStart",
        source=SessionSource("startup"),
        comms=comms,
        binding=binding,
    )
    taken = start.take()
    assert any("Direct DM directive for worker" in part for part in taken)
    assert any("Latest channel directive" in part for part in taken)

    primed = start.primed(LightPrime)
    assert any("Direct DM directive for worker" in part for part in primed)

    reminder = ReminderCall(
        session_id="sess-1",
        tool_name="Read",
        tool_input={},
        transcript_path=str(transcript),
        hook_event_name="PostToolUse",
        comms=comms,
        binding=binding,
    )
    assert reminder.owner_bus_recall(comms, snapshot, "worker") == ()


def test_antigravity_rule_gate_includes_owner_bus_words_in_order_text(
    comms: Comms, tmp_path: Path, monkeypatch,
) -> None:
    _seed_bus_conversation(comms, tmp_path)
    snapshot = comms.registry.snapshot()
    worker = snapshot.threads["worker"]
    bus_words = comms.bus.owner_bus_words(worker, snapshot)

    gate = AntigravityRuleGate(
        transcript_path=tmp_path / "transcript.jsonl",
        artifact_dir=tmp_path,
        cwd=tmp_path,
        workspace_paths=(tmp_path,),
    )
    monkeypatch.setattr(gate, "owner_bus_words", lambda: bus_words)

    sections = gate._owner_prompt_sections(("Local launcher prompt",))
    assert len(sections) == 2
    assert "Local launcher prompt" in sections[0]
    assert "Direct DM directive for worker" in sections[1]
    assert "Latest channel directive" in sections[1]


# --- test_opencode_questions.py ---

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
    return QuestionsOnBus(AskedQuestions(wired), lambda: wired.registry.require("PR111").incarnation,
                          connection.post, (bridge or Bridge()).report_failure)


def event(kind: str, **properties) -> str:
    return json.dumps({"id": "evt", "type": kind, "properties": {"sessionID": SESSION, **properties}})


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


