"""Consolidated nominal behavioral regression suite (4 modules, 17 tests)."""

import subprocess
import pytest
from python_introspect.nominal.field_codec import FieldCodec
from agent_comms.planning.orders import (
    PullRequests,
    UnmergedListedPullRequest,
)
from agent_comms.projects.repository_name import READ_ATTEMPTS, READ_TIMEOUT_SECONDS, RepositoryName
from github_fixture import GitHubFixture
from collections.abc import MutableMapping
from dataclasses import dataclass
from python_introspect.nominal.field_codec import FieldCodec, MalformedRecord
from agent_comms.storage.row_mapping import RowMapping
from agent_comms.team.team_hud import OverloadDegradation
import asyncio
from copy import deepcopy
from dataclasses import dataclass, field, fields, replace
from pickle import dumps, loads
from agent_comms.cli_bridges.delivery_outcome import DeliveredOutcome
from agent_comms.execution.input_root_authority import DeliversInput
from agent_comms.installer.build_identity import (
    InstalledCommitInstallation,
    MissingCommitInstallation,
    RecordedBuildIdentity,
)
from agent_comms.messaging.messages import InfoKind, Message
from python_introspect.nominal.text_digest import TextDigest
from agent_comms.planning.order_runs import ApplicationOrderRun, MechanicalOrderRun
from agent_comms.registry.thread_identity import RecordedThreadIncarnation
from agent_comms.storage.recorded_time import RecordedEventTime
from agent_comms.task_attachments import team_pings
from agent_comms.task_attachments.team_pings import (
    Ping,
    RulePing,
    TeamDecisions,
    TeammatePing,
    TeamUpdateNotice,
)
from agent_comms.team.heartbeat_subjects import TeamHistory, TeammateSubject
from agent_comms.team.standing_rules import OrderlessUnreviewedHead
from agent_comms.ui_model.teammate_state import (
    AwaitingApplicationRun,
    DeliveredUnclosed,
    TeammateState,
)


# --- test_repository_name.py ---

def test_repository_identity_hash_and_existing_wire_form():
    first = RepositoryName("OpenHCSDev", "Agent-Comms")
    second = RepositoryName.from_wire("OPENHCSDEV/agent-comms")
    assert first == second
    assert len({first, second}) == 1
    assert FieldCodec.encode(first) == "openhcsdev/agent-comms"
    assert FieldCodec.decode(RepositoryName, FieldCodec.encode(first)) == first


@pytest.mark.parametrize("owner", ["ß" * 100, "İ"])
def test_repository_rejects_names_whose_canonical_wire_cannot_be_decoded(owner):
    with pytest.raises(ValueError):
        RepositoryName(owner, "repo")


@pytest.mark.parametrize("count", (1, 300))
def test_complete_pull_request_query_crosses_real_process_boundary(
    github_cli: GitHubFixture, count: int,
):
    repository = RepositoryName("example", "review")
    github_cli.configure(repository)
    expected = tuple(UnmergedListedPullRequest(
        number=number, branch=f"fix/{number}", head=f"{number:040x}", base="main",
        updated="2099-01-01T00:00:00Z", reviewable_times=(),
    ) for number in range(1, count + 1))
    for row in expected:
        github_cli.put(repository, row)

    # The 300-row query exceeds Linux's single exec argument limit. The real
    # foreign process must receive every selection and return every typed row.
    actual = PullRequests().query(repository, tuple(row.number for row in expected))
    assert actual == expected


def test_graphql_variables_cross_the_foreign_boundary(github_cli: GitHubFixture):
    repository = RepositoryName("example", "variables")
    github_cli.configure(repository)
    row = UnmergedListedPullRequest(
        number=7, branch="fix/seven", head="a" * 40, base="main",
        updated="2099-01-01T00:00:00Z", reviewable_times=(),
    )
    github_cli.put(repository, row)
    query = """query($owner: String!, $name: String!, $after: String) {
      repository(owner: $owner, name: $name) {
        pullRequests(first: 100, after: $after) { nodes { number headRefName } }
      }
    }"""
    result = repository.graphql(query, owner=repository.owner, name=repository.name,
                                after="cursor-with-=+&-characters")
    assert result.returncode == 0, result.stderr
    response = FieldCodec.parse(result.stdout)
    assert response == {"data": {"repository": {"pullRequests": {
        "nodes": [{"number": 7, "headRefName": "fix/seven", "isCrossRepository": False}],
        "pageInfo": {"hasNextPage": False, "endCursor": None},
    }}}}


def test_a_stalled_read_is_attempted_again_and_a_named_method_is_not(monkeypatch):
    """One stalled GitHub read must not fail the run that made it.

    A request that names its method may already have been applied, so a timeout there
    is the answer rather than a reason to send it again.
    """
    calls: list[tuple[str, ...]] = []

    def stalled_then_answered(arguments, **kwargs):
        calls.append(arguments)
        if len(calls) < READ_ATTEMPTS:
            raise subprocess.TimeoutExpired(arguments, READ_TIMEOUT_SECONDS)
        return subprocess.CompletedProcess(arguments, 0, "{}", "")

    monkeypatch.setattr(subprocess, "run", stalled_then_answered)
    assert RepositoryName("OpenHCSDev", "agent-comms").api("user").stdout == "{}"
    assert len(calls) == READ_ATTEMPTS

    def always_stalled(arguments, **kwargs):
        calls.append(arguments)
        raise subprocess.TimeoutExpired(arguments, READ_TIMEOUT_SECONDS)

    calls.clear()
    monkeypatch.setattr(subprocess, "run", always_stalled)
    with pytest.raises(subprocess.TimeoutExpired):
        RepositoryName("OpenHCSDev", "agent-comms").api("user")
    assert len(calls) == READ_ATTEMPTS

    calls.clear()
    with pytest.raises(subprocess.TimeoutExpired):
        RepositoryName("OpenHCSDev", "agent-comms").rest("pulls/1", "--method", "POST")
    assert len(calls) == 1


# --- test_row_mapping.py ---

@dataclass(frozen=True)
class ObservedValue:
    number: int
    comparisons: list[tuple[int, int]]

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, ObservedValue):
            return NotImplemented
        self.comparisons.append((self.number, other.number))
        return self.number == other.number


@pytest.mark.parametrize('size', (400, 3000))
def test_copy_and_freeze_compare_only_the_changed_row(size):
    comparisons: list[tuple[int, int]] = []
    original = RowMapping({str(i): ObservedValue(i, comparisons) for i in range(size)})
    frozen = original.freeze()
    edit = original.copy()
    edit['20'] = ObservedValue(-1, comparisons)
    comparisons.clear()
    assert edit.differing(frozen) == frozenset({'20'})
    assert comparisons == [(-1, 20)]
    assert frozen['20'].number == 20
    assert original['20'].number == 20
    assert len(edit) == size


def test_related_edits_include_additions_removals_and_sibling_changes():
    original = RowMapping({'a': 1, 'b': 2})
    first, second = original.copy(), original.copy()
    first['a'] = 3
    second['c'] = 4
    del second['b']
    assert first.differing(second) == frozenset({'a', 'b', 'c'})
    assert second.freeze().differing(original.freeze()) == frozenset({'b', 'c'})
    assert first.differing(RowMapping({'a': 3, 'b': 2})) == frozenset()


def test_iteration_keeps_insertion_order_across_edits():
    rows = RowMapping({'a': 1, 'b': 2})
    rows['a'] = 3
    assert list(rows) == ['a', 'b']
    del rows['a']
    rows['a'] = 4
    assert list(rows) == ['b', 'a']
    rows.clear()
    assert not rows
    with pytest.raises(KeyError):
        rows.popitem()
    rows.update({'x': 5})
    assert rows.popitem() == ('x', 5)


def test_changed_keys_keep_new_rows_in_insertion_order():
    original = RowMapping({'kept': 0})
    edit = original.copy()
    edit.update({'z': 1, 'a': 2, 'm': 3})
    assert edit.changed_in_order(original) == ('z', 'a', 'm')


def test_frozen_roots_reject_mutation_but_can_start_a_new_edit():
    frozen = RowMapping({'a': 1}).freeze()
    with pytest.raises(TypeError, match='read-only'):
        frozen['a'] = 2
    with pytest.raises(TypeError, match='read-only'):
        del frozen['a']
    with pytest.raises(TypeError, match='read-only'):
        frozen.clear()
    edit = frozen.copy()
    edit['a'] = 2
    assert frozen == {'a': 1}
    assert edit == {'a': 2}


@dataclass
class MappingRecord:
    rows: MutableMapping[str, int]


def test_the_existing_codec_handles_owned_mapping_values_without_a_second_wire_format():
    value = MappingRecord(RowMapping({'a': 1}))
    assert FieldCodec.encode(value) == {'rows': {'a': 1}}
    assert FieldCodec.encode(value.rows, MutableMapping[str, int]) == {'a': 1}
    assert FieldCodec.decode(MappingRecord, {'rows': {'a': 1}}) == value
    with pytest.raises(MalformedRecord):
        FieldCodec.decode(MutableMapping[str, int], value.rows)


# --- test_team_capacity.py ---

def test_capacity_reports_load():
    load = OverloadDegradation(24, 14, 395)
    assert load.total == 24 + 2 * 14 + 395
    assert FieldCodec.encode(load)["total"] == load.total


# --- test_team_gate_lines.py ---

RUN = "The real application shows the merged fix working after a restart."


TEAMMATE = RecordedThreadIncarnation("teammate", 1.0)


def teammate_line(state: type[TeammateState], since: float) -> TeammatePing:
    return TeammatePing(TEAMMATE, state, (), (), TextDigest.of(state.question), text=state.question,
                    subjects=(TeammateSubject(TEAMMATE),), since=RecordedEventTime(since))


def test_alarm_encoding_preserves_occurrence_evidence_and_json_ownership():
    alarms = (
        teammate_line(DeliveredUnclosed, 10.0),
        RulePing(OrderlessUnreviewedHead, TextDigest.of("review"), text="Read the exact head",
                 subjects=(TeammateSubject(TEAMMATE),), since=RecordedEventTime(10.0)),
    )
    for alarm in alarms:
        process_packet = dumps(alarm)
        original = FieldCodec.encode_record(alarm)
        first = FieldCodec.encode(alarm)
        assert first == original
        assert dumps(alarm) == process_packet
        assert FieldCodec.encode(FieldCodec.decode(Ping, first)) == original
        assert FieldCodec.encode(FieldCodec.decode(type(alarm), first)) == original
        first["subjects"].clear()
        first.clear()
        assert FieldCodec.encode(alarm) == original
        changed = replace(alarm, text="Different evidence", since=RecordedEventTime(22.0))
        assert changed == alarm
        assert FieldCodec.encode(changed) == FieldCodec.encode_record(changed)
        assert FieldCodec.encode(changed) != original
        assert FieldCodec.encode(alarm) == original


def test_process_copies_share_only_class_fields_and_keep_occurrence_data(monkeypatch):
    alarm = RulePing(OrderlessUnreviewedHead, TextDigest.of("original"), text="Original evidence",
                     subjects=(TeammateSubject(TEAMMATE),), since=RecordedEventTime(10.0))
    before = FieldCodec.encode_record(alarm)
    FieldCodec.encode(alarm)
    acquired = []
    declared_fields = team_pings.fields

    def reading(value):
        acquired.append(value)
        return declared_fields(value)

    monkeypatch.setattr(team_pings, "fields", reading)
    first = deepcopy(alarm)
    reads = len(acquired)
    for _ in range(10):
        in_process = deepcopy(alarm)
        unpickled = loads(dumps(alarm))
        for copied in (in_process, unpickled):
            assert FieldCodec.encode_record(copied) == before
            assert copied is not alarm
            assert "_encoded_text" not in copied.__dict__
        assert in_process.subjects is alarm.subjects
        assert unpickled.subjects[0] is not alarm.subjects[0]
    assert len(acquired) == reads
    assert FieldCodec.encode_record(first) == before

    @dataclass(frozen=True)
    class DetailedRulePing(RulePing):
        details: tuple[str, ...] = ("keep",)
        internal: str = field(default="init-false field", init=False)

    try:
        detail = DetailedRulePing(OrderlessUnreviewedHead, TextDigest.of("detail"), text="detail")
        FieldCodec.encode(detail)
        copied = deepcopy(detail)
        assert copied is not detail
        assert "_encoded_text" not in copied.__dict__
        assert copied.__getstate__().keys() == {item.name for item in fields(detail)}
        assert copied.internal == detail.internal
        assert copied.details is detail.details
        assert FieldCodec.encode_record(alarm) == before
    finally:
        DetailedRulePing.withdraw()


def test_packet_wake_choice_uses_the_shared_delivery_contract():
    class Recipient(DeliversInput[Message]):
        def __init__(self):
            self.received = []

        async def deliver(self, message):
            self.received.append(message)
            return DeliveredOutcome

    recipient = Recipient()
    message = Message("sender", "teammate", "original", InfoKind)
    for packet, expected in ((TeamUpdateNotice(TEAMMATE, ()), []),
                             (TeamDecisions(TEAMMATE, (), (), ()), [message])):
        assert asyncio.run(packet.delivered_by(recipient, message)) is DeliveredOutcome
        assert recipient.received == expected


def test_only_team_disposable_stale_lines_lock_the_verbs(comms):
    """2026-10-25: AWAIT RUN lines, the holder's to dispose of, were restated as UNDISPOSED and
    printed on every verb refusal beside the lines that actually locked. A line locks when it
    is open (on_board) and has waited on the team past the cut (TeamUpdate, team_pings.py)."""
    cut = 1000.0
    history = TeamHistory.read(comms, frozenset())
    judge = RulePing(OrderlessUnreviewedHead, TextDigest.of("JUDGE"), text="JUDGE", subjects=(TeammateSubject(TEAMMATE),),
                     since=RecordedEventTime(10.0))
    stale = teammate_line(DeliveredUnclosed, 10.0)
    assert stale.on_board(history) and stale.waits_on_team(cut)
    assert judge.on_board(history) and judge.waits_on_team(cut)
    assert not teammate_line(DeliveredUnclosed, 2000.0).waits_on_team(cut)
    awaiting_run = teammate_line(AwaitingApplicationRun, 10.0)
    assert not awaiting_run.on_board(history) and not awaiting_run.waits_on_team(cut)


def test_an_installed_application_order_waits_on_its_holder_not_the_team():
    installed, missing = InstalledCommitInstallation(), MissingCommitInstallation("a" * 40, RecordedBuildIdentity(()))
    assert installed.awaits_holder(ApplicationOrderRun(RUN))
    assert not installed.awaits_holder(MechanicalOrderRun())
    assert not missing.awaits_holder(ApplicationOrderRun(RUN))


