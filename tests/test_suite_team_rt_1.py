"""Consolidated team behavioral regression suite (4 modules, 11 tests)."""

import sys
from contextlib import nullcontext
from dataclasses import replace

import pytest

from agent_comms.cli_verbs.cli_command import PreparedTargetAction, TargetAction
from agent_comms.cli_verbs.configure_rule_gate import ThreadRuleGateCliCommand
from agent_comms.comms import wire
from agent_comms.coordination.service_passes import BoardUnavailable
from agent_comms.execution import agent_events as events
from agent_comms.execution.context_reading import ContextUsage
from agent_comms.execution.pi_counts import ReportedCount
from agent_comms.nominal.compact_text import FieldCodec
from agent_comms.nominal.field_codec import ToolCallId
from agent_comms.projects.checkouts import Checkout
from agent_comms.projects.rule_probes import (
    HuntProbe,
    NoEditsHuntProbe,
    Probe,
    ProbeContext,
)
from agent_comms.registry.thread_identity import RecordedThreadIncarnation
from agent_comms.registry.threads import NativeThread
from agent_comms.storage.recorded_time import RecordedEventTime
from agent_comms.task_attachments.team_pings import (
    RetainedPingCuts,
    RulePing,
    TeamPings,
    TeamUpdateNotice,
)
from agent_comms.team.deal_delivery import EmptyDealDelivery
from agent_comms.team.heartbeat_subjects import TeamHistory
from agent_comms.team.pi_rule_gate import PiRedeal, RulesUnread
from agent_comms.team.rule_deal import (
    FullDealMode,
    OffDealMode,
    OffRuleCheckPolicy,
    RequiredRuleCheckPolicy,
    RuleGateSettings,
)
from agent_comms.team.standing import TeamDeaf
from agent_comms.team.team_board_selection import NamedTeamBoards
from agent_comms.team.team_hud import TeamBoardPublicationStore
from agent_comms.team.team_service import OwedHeartbeat, UnownedHeartbeat
from agent_comms.transport.native_tools import NativeToolDeclaration, ReadTool
from agent_comms.transport.served_tools.orders import ServedCommsEmergencyReleaseTool
from agent_comms.transport.tool_caller import ThreadCaller
from conftest import answer_deal

# --- test_board_ages.py ---

def test_a_teammate_with_no_packet_inherits_the_boards_earliest_start(tmp_path):
    comms = wire(tmp_path)
    for name, born in (("colleague", 1.0), ("peer", 2.0), ("newcomer", 3.0)):
        comms.registry.declare(NativeThread(name, frozenset(), Checkout(tmp_path), created_at=born))
    colleague, peer, newcomer = (comms.registry.require(name).incarnation
                            for name in ("colleague", "peer", "newcomer"))
    rule = TeamDeaf(900.0, colleague.require_recorded())
    line = RulePing.capture(rule)
    retained = (TeamUpdateNotice(colleague, (replace(line, since=RecordedEventTime(100.0)),)),
                TeamUpdateNotice(peer, (replace(line, since=RecordedEventTime(500.0)),)))
    captures = 0

    def count_captures(frame, event, argument):
        nonlocal captures
        if event == "call" and frame.f_code is RulePing.capture.__func__.__code__:
            captures += 1

    prior = sys.getprofile()
    sys.setprofile(count_captures)
    try:
        pings = TeamPings(
            (), (rule,), RetainedPingCuts.from_packets((retained,)), now=1000.0,
            history=TeamHistory.read(comms, frozenset()),
            not_applied=("An unapplied rule still needs a visible decision.",),
        )
        delivery = pings.delivery(newcomer, published=())
        announced = pings.delivery(colleague, published=(retained[0],))
    finally:
        sys.setprofile(prior)
    assert captures == 1
    assert delivery.packet.handled is announced.packet.handled
    assert delivery.packet.new_pings()
    assert announced.packet.new_pings() == ()
    handled, = delivery.packet.handled
    assert handled.since == RecordedEventTime(100.0)


def test_retained_ping_cuts_share_exact_recipient_histories_without_erasing_an_empty_reader(tmp_path):
    comms = wire(tmp_path)
    comms.registry.declare(NativeThread("colleague", frozenset(), Checkout(tmp_path)))
    colleague = comms.registry.require("colleague").incarnation
    line = RulePing.capture(TeamDeaf(900.0, colleague.require_recorded()))
    early = replace(line, since=RecordedEventTime(100.0))
    late = replace(line, since=RecordedEventTime(500.0))
    early_packet = TeamUpdateNotice(colleague, (early,))
    late_packet = TeamUpdateNotice(colleague, (late,))

    shared = RetainedPingCuts.from_packets(((early_packet,),) * 20 + ((late_packet,),))
    assert len(shared.cuts) == 2
    assert shared.enforced() == frozenset({line})
    assert shared.began()[line] == RecordedEventTime(100.0)

    with_empty_reader = RetainedPingCuts.from_packets(((early_packet,), ()))
    assert len(with_empty_reader.cuts) == 2
    assert with_empty_reader.enforced() == frozenset({line})


# --- test_heartbeat_duty.py ---

class _Packet:
    def __init__(self, sent: list[str]) -> None:
        self._sent = sent

    def send(self, comms, text, **kwargs) -> None:
        self._sent.append(text)


def test_an_owed_team_is_enforced_and_sent_its_packets():
    sent = []
    OwedHeartbeat().send_packet(_Packet(sent), None, "packet")
    assert OwedHeartbeat().actionable(("rule", "state")) == ("rule", "state")
    assert sent == ["packet"]


def test_a_team_owed_nothing_gets_no_enforcement_and_no_packet():
    """2026-11-02: gating the whole pass on an open request left every HUD 'frame missing' for
    13 hours; now the pass still writes the frame and only these two acts are withheld."""
    sent = []
    UnownedHeartbeat().send_packet(_Packet(sent), None, "packet")
    assert UnownedHeartbeat().actionable(("rule", "state")) == ()
    assert sent == []


# --- test_rule_gate_controls.py ---

def test_a_read_only_task_can_answer_without_inventing_a_source_finding(tmp_path):
    answer = FieldCodec.decode(Probe, {
        "probe": "no_edits_hunt", "reason": "Find and clone personal-model; inspect its brief only.",
    })
    assert isinstance(answer, NoEditsHuntProbe)
    assert not answer.fault(ProbeContext((), tmp_path))
    assert HuntProbe not in Probe.missing((answer,), ())
    assert NoEditsHuntProbe not in Probe.owed(())


@pytest.mark.asyncio
async def test_rule_settings_prepare_both_choices_and_apply_through_the_command(team_bus):
    gate = PiRedeal.of(team_bus, team_bus.registry.require("unit-x"))
    gate.start()
    command = ThreadRuleGateCliCommand(name="unit-x")
    action = TargetAction((command,), ("unit-x",), ThreadRuleGateCliCommand)
    prepared = await action.prepared(team_bus.configuration_catalogs)
    received = FieldCodec.decode(PreparedTargetAction, FieldCodec.encode(prepared))
    choices = {field.name: {choice.name: choice.value for choice in field.offer.options}
               for field in received.fields}
    assert set(choices["audit"]) == {"off", "required"}
    assert set(choices["confirmation"]) == {"off", "required"}
    assert not received.confirmation
    edited = received.edited({"audit": choices["audit"]["off"],
                              "confirmation": choices["confirmation"]["off"]}).with_confirmation(False)
    edited.bound[0].apply(team_bus)
    assert gate.current().audit is OffRuleCheckPolicy
    assert gate.current().audit_confirmation is OffRuleCheckPolicy
    assert FieldCodec.encode(gate.current())["confirmation"] == "off"


def test_emergency_release_runs_while_locked_and_preserves_evidence(team_bus, monkeypatch):
    monkeypatch.setattr(PiRedeal, "delivery", lambda self: EmptyDealDelivery())
    gate = PiRedeal.of(team_bus, team_bus.registry.require("unit-x"))
    gate.start()
    audit = gate.audit.read_bytes()
    sources = gate.current().dealt
    bash = NativeToolDeclaration.decode("bash", "bash", {"command": "true"})
    with pytest.raises(RulesUnread):
        bash.judge_under(gate)

    release = ServedCommsEmergencyReleaseTool()
    release.create_call(ToolCallId("emergency"), {}).judge_under(gate)
    result = release.apply(team_bus, ThreadCaller("unit-x"))

    assert result.notice
    assert gate.current().mode is OffDealMode
    assert gate.current().dealt == sources
    assert gate.audit.read_bytes() == audit
    bash.judge_under(gate)


@pytest.mark.parametrize("reads, after_compaction", (
    (OffRuleCheckPolicy, nullcontext()),
    (RequiredRuleCheckPolicy, pytest.raises(RulesUnread)),
))
def test_audit_off_keeps_read_policy_and_compaction_refresh(
    team_bus, monkeypatch, reads, after_compaction
):
    monkeypatch.setattr(PiRedeal, "delivery", lambda self: EmptyDealDelivery())
    gate = PiRedeal.of(team_bus, team_bus.registry.require("unit-x"))
    gate.start()
    gate.configure(RuleGateSettings(mode=FullDealMode, required_reads=reads, audit=OffRuleCheckPolicy))
    sources = gate.current().dealt
    for source in sources:
        source.read_text()
        gate.record_read(source, ReadTool.default_span())
    gate.audit.write_text("not an audit")
    gate.judge_tool("bash")
    gate.audit_written()
    assert not gate.meant.read().open

    events.CompactionEnd(context_used=ReportedCount(0)).deal_rules(gate)

    assert gate.current().mode is FullDealMode
    assert gate.current().audit is OffRuleCheckPolicy
    assert gate.current().required_reads is reads
    assert gate.current().dealt == sources
    assert not gate.current().read_by(gate)
    with after_compaction:
        gate.judge_tool("bash")
    for source in sources:
        source.read_text()
        gate.record_read(source, ReadTool.default_span())
    gate.judge_tool("bash")
    gate.observe_context(ContextUsage(70, 100))
    assert gate.current().audit is OffRuleCheckPolicy
    assert gate.current().trigger.used == 70


def test_confirmation_can_be_disabled_without_disabling_audit(team_bus):
    gate = PiRedeal.of(team_bus, team_bus.registry.require("unit-x"))
    gate.start()
    gate.configure(RuleGateSettings(audit_confirmation=OffRuleCheckPolicy))
    answer_deal(gate)
    gate.audit_written()
    assert not gate.meant.read().open
    gate.judge_tool("bash")
    assert FieldCodec.encode(RuleGateSettings.capture(gate.current()))["confirmation"] == "off"
    gate.configure(replace(RuleGateSettings.capture(gate.current()), audit=OffRuleCheckPolicy))
    assert gate.current().audit_confirmation is OffRuleCheckPolicy


# --- test_team_plan_absent.py ---

def test_a_missing_team_plan_reads_as_no_ready_phase(tmp_path):
    """The plan is the heartbeat's publication of readiness. Before the first beat nobody has
    counted main, so nothing is ready; refusing here stopped every order verb on a bus whose
    heartbeat had never run, which is the bus that needs an order most."""
    plan = TeamBoardPublicationStore.at(tmp_path).read().plan
    assert plan.phases == ()
    assert plan.ready() == ()


def test_a_missing_frame_still_refuses_the_board_display(tmp_path):
    """A teammate's frame has no empty value: a card that says nothing is not a card."""
    owner = RecordedThreadIncarnation("colleague", 3.0)
    with pytest.raises(IndexError):
        TeamBoardPublicationStore.read_cut(tmp_path, NamedTeamBoards(frozenset((owner.name,)))).huds[0]


