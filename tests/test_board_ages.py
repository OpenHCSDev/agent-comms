"""One team board owns each line's age: every teammate's retained packet dates it."""

import sys
from dataclasses import replace

from agent_comms.comms import wire
from agent_comms.projects.checkouts import Checkout
from agent_comms.registry.threads import NativeThread
from agent_comms.storage.recorded_time import RecordedEventTime
from agent_comms.task_attachments.team_pings import (
    RetainedPingCuts,
    RulePing,
    TeamPings,
    TeamUpdateNotice,
)
from agent_comms.team.heartbeat_subjects import TeamHistory
from agent_comms.team.standing import TeamDeaf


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
