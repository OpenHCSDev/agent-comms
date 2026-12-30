"""Full captured values, recipient identity, partial publication and atomic replacement."""

import json
from dataclasses import dataclass, replace
from typing import Annotated

import pytest
from cutover.carry_shared_team_frames import FlatTeamFrameFile, SharedTeamFrames

from agent_comms.coordination.service_passes import ServicePassStore
from python_introspect.nominal.field_codec import (
    FieldCodec,
    FrozenRecordMember,
    MalformedRecord,
    RecordMember,
    WireInline,
)
from agent_comms.nominal.field_codec import OrderId
from python_introspect.nominal.field_codec import (
    JsonArray,
    JsonCapture,
    JsonLiteral,
    SharedJson,
)
from agent_comms.registry.thread_identity import RecordedThreadIncarnation
from agent_comms.storage.locked_store import LiveFilesRequest
from agent_comms.storage.recorded_time import RecordedEventTime
from agent_comms.task_attachments.team_pings import (
    Ping,
    RulePing,
    TeamDecisions,
    TeamUpdate,
    TeamUpdateNotice,
    TeamUpdateStore,
)
from agent_comms.team.standing_rules import ReviewTimerUp
from agent_comms.team.team_board_selection import (
    AllTeamBoards,
    NamedTeamBoards,
    TeamBoardSelection,
)
from agent_comms.team.team_hud import (
    CodexUsage,
    TeamBoardPublication,
    TeamBoardPublicationStore,
    TeamHud,
    TeamPlan,
    UnreadableUsage,
)
from agent_comms.team.team_hud import OverloadDegradation


def huds():
    owners = tuple(RecordedThreadIncarnation(name, float(i + 1))
                   for i, name in enumerate(("first", "second", "third")))
    ping = RulePing.capture(ReviewTimerUp(problem="P1", holder=owners[0],
        order=OrderId("123456789abc"), since=RecordedEventTime(10.0)))
    changed = replace(ping, text="A different original text", since=RecordedEventTime(11.0))
    assert ping == changed  # Logical alarm identity deliberately ignores these fields.
    pings = (ping, changed, ping)
    packets = (TeamDecisions(owners[0], pings, (changed,), (ping,)),
               TeamUpdateNotice(owners[1], pings),
               TeamDecisions(owners[2], pings, (ping,), (changed,), not_applied=("kept",)))
    first = TeamHud(teammate=owners[0], units=(), forks=(),
        usage=CodexUsage(UnreadableUsage("not requested")),
        load=OverloadDegradation.from_orders((), 0, 0), packets=(packets[0],), open_pings=pings)
    return tuple(replace(first, teammate=owner, packets=(packet,))
                 for owner, packet in zip(owners, packets, strict=True))


def values(items):
    # Full typed wire data, never TeamHud/Ping logical equality.
    return FieldCodec.encode(items, tuple[TeamHud, ...])


def test_retained_packet_copies_use_frozen_occurrences_without_losing_evidence(tmp_path, monkeypatch):
    packet = huds()[0].packets[0]
    expected = FieldCodec.encode((packet,), tuple[TeamUpdate, ...])
    TeamUpdateStore.record(tmp_path, packet)
    store = TeamUpdateStore.for_team(tmp_path, packet.teammate)
    calls = []
    native_copy = FrozenRecordMember.__deepcopy__
    def counted(self, memo):
        calls.append(id(self))
        return native_copy(self, memo)
    monkeypatch.setattr(FrozenRecordMember, '__deepcopy__', counted)
    first = store.read()
    copied = len(calls)
    assert copied > 0
    second = store.read()
    assert len(calls) == 2 * copied
    assert first[0].handled[0] is not second[0].handled[0]
    assert first[0].handled[0] is not first[0].handled[2]
    assert first[0].handled[0].text != first[0].handled[1].text
    encoded = FieldCodec.encode(first, tuple[TeamUpdate, ...])
    encoded[0]['handled'][0]['text'] = 'An edit to returned JSON.'
    assert FieldCodec.encode(second, tuple[TeamUpdate, ...]) == expected
    assert FieldCodec.encode(store.read(), tuple[TeamUpdate, ...]) == expected


def test_one_snapshot_preserves_every_recipient_and_encodes_each_ping_once(tmp_path, monkeypatch):
    original = huds()
    expected = values(original)
    calls = []
    encode = Ping.encode_shared.__func__
    def counted(cls, value, encoding):
        calls.append(id(value))
        return encode(cls, value, encoding)
    monkeypatch.setattr(Ping, "encode_shared", classmethod(counted))
    TeamBoardPublicationStore.replace_all(tmp_path, TeamPlan(), original)
    assert len(calls) == len(set(calls)) == 2
    assert len(TeamBoardPublicationStore.matching_in(tmp_path)) == 1
    assert values(TeamBoardPublicationStore.read_all(tmp_path)) == expected
    for item in original:
        assert values((TeamBoardPublicationStore.read_cut(tmp_path, NamedTeamBoards(frozenset((item.teammate.name,)))).huds[0],)) == values((item,))
    assert original[0].open_pings[0].text != original[0].open_pings[1].text
    # Public encoding is still detached from the Ping's private cached representation.
    public = Ping.encode(original[0].open_pings[0])
    public["text"] = "caller edit"
    assert Ping.encode(original[0].open_pings[0])["text"] != "caller edit"
    captured = FieldCodec.encode_shared(original, tuple[TeamHud, ...])
    captured[0]["open_pings"][0]["subjects"].clear()
    captured[0]["open_pings"][0]["text"] = "another caller edit"
    assert Ping.encode(original[0].open_pings[0])["text"] != "another caller edit"
    assert values(TeamBoardPublicationStore.read_all(tmp_path)) == expected


def test_packet_projection_does_not_decode_whole_huds(tmp_path, monkeypatch):
    original = huds()
    TeamBoardPublicationStore.replace_all(tmp_path, TeamPlan(), original)
    store = TeamBoardPublicationStore.at(tmp_path)
    monkeypatch.setattr(TeamBoardPublicationStore, "huds", lambda *args, **kwargs: (_ for _ in ()).throw(
        AssertionError("packet projection decoded whole HUDs")
    ))
    assert store.packet_map() == {
        hud.teammate: hud.packets for hud in original
    }


def test_unchanged_heartbeat_does_not_replace_retained_packet_or_board(tmp_path):
    original = huds()
    packet = original[0].packets[0]
    TeamUpdateStore.record(tmp_path, packet)
    packet_path = TeamUpdateStore.for_team(tmp_path, packet.teammate).path
    packet_inode = packet_path.stat().st_ino
    TeamUpdateStore.record(tmp_path, packet)
    assert packet_path.stat().st_ino == packet_inode

    changed_ping = replace(packet.handled[0], text="changed wire evidence")
    TeamUpdateStore.record(tmp_path, replace(
        packet, handled=(changed_ping, *packet.handled[1:])
    ))
    assert packet_path.stat().st_ino != packet_inode

    TeamBoardPublicationStore.replace_all(tmp_path, TeamPlan(), original)
    # The following pass clears the previous pass's changed-recipient notice.
    TeamBoardPublicationStore.replace_all(tmp_path, TeamPlan(), original)
    board_path = TeamBoardPublicationStore.path_in(tmp_path)
    board_inode = board_path.stat().st_ino
    TeamBoardPublicationStore.replace_all(tmp_path, TeamPlan(), original)
    assert board_path.stat().st_ino == board_inode

    # Decoding and rebuilding the same values may choose a different SharedJson reference
    # layout.  The semantic HUDs, not that storage layout, own change identity.
    store = TeamBoardPublicationStore.at(tmp_path)
    publication = store.read()
    rebuilt = tuple(
        hud.with_plan(publication.plan)
        for hud in store.huds(publication=publication)
    )
    TeamBoardPublicationStore.replace_all(tmp_path, publication.plan, rebuilt)
    assert TeamBoardPublicationStore.path_in(tmp_path).stat().st_ino == board_inode

    changed = (replace(original[0], packets=(), open_pings=()), *original[1:])
    TeamBoardPublicationStore.replace_all(tmp_path, TeamPlan(), changed)
    assert board_path.stat().st_ino != board_inode


def test_unchanged_heartbeat_reuses_the_decoded_board_until_its_source_changes(
    tmp_path, monkeypatch
):
    original = huds()
    retained = TeamBoardPublicationStore.replace_all(
        tmp_path, TeamPlan(), original
    )
    store = TeamBoardPublicationStore.at(tmp_path)
    decoded = []
    decode = TeamBoardPublicationStore.huds

    def counted(self, *args, **kwargs):
        decoded.append(self.read())
        return decode(self, *args, **kwargs)

    monkeypatch.setattr(TeamBoardPublicationStore, "huds", counted)
    retained = TeamBoardPublicationStore.replace_all(
        tmp_path, TeamPlan(), original, retained
    )
    assert decoded == []
    assert retained.packet_map() == {
        hud.teammate: hud.packets for hud in original
    }

    changed = replace(original[0], packets=(), open_pings=())
    TeamBoardPublicationStore.write_all(tmp_path, (changed,), retained)
    assert decoded == []
    decoded.clear()
    TeamBoardPublicationStore.write_all(tmp_path, (original[1],), retained)
    assert len(decoded) == 1


@pytest.mark.parametrize("selection, names", [
    (AllTeamBoards(), ("first", "second", "third")),
    (NamedTeamBoards(frozenset(("second",))), ("second",)),
    (NamedTeamBoards(frozenset(("first", "third"))), ("first", "third")),
    (NamedTeamBoards(frozenset(("missing",))), ()),
    (NamedTeamBoards(frozenset()), ()),
])
def test_selected_frames_decode_only_requested_recipients(tmp_path, monkeypatch, selection, names):
    original = huds()
    TeamBoardPublicationStore.replace_all(tmp_path, TeamPlan(), original)
    selection = FieldCodec.decode(TeamBoardSelection, FieldCodec.encode(selection, TeamBoardSelection))
    decoded = []
    construct = FieldCodec.construct

    def counted(annotation, raw):
        if annotation is TeamHud:
            decoded.append(raw)
        return construct(annotation, raw)

    monkeypatch.setattr(FieldCodec, "construct", counted)
    selected = TeamBoardPublicationStore.read_all(tmp_path, selection)
    assert tuple(hud.teammate.name for hud in selected) == names
    assert len(decoded) == len(names)
    assert values(selected) == values(tuple(hud for hud in original if hud.teammate.name in names))


def test_atomic_publication_names_only_the_changed_recipient(tmp_path):
    original = huds()
    TeamBoardPublicationStore.replace_all(tmp_path, TeamPlan(), original)
    first = TeamBoardPublicationStore.read_cut(tmp_path)
    assert first.changed == frozenset(hud.teammate for hud in original)
    publication = TeamBoardPublicationStore.at(tmp_path).read()
    rebuilt = tuple(
        hud.with_plan(publication.plan)
        for hud in TeamBoardPublicationStore.at(tmp_path).huds(publication=publication)
    )
    changed = replace(rebuilt[0], packets=(), open_pings=())
    TeamBoardPublicationStore.replace_all(
        tmp_path, publication.plan, (changed, *rebuilt[1:])
    )
    second = TeamBoardPublicationStore.read_cut(tmp_path)
    assert second.changed == frozenset((changed.teammate,))
    assert values(second.huds) == values((changed, *original[1:]))

    partial = replace(original[1], packets=(), open_pings=())
    TeamBoardPublicationStore.write_all(tmp_path, (partial,))
    third = TeamBoardPublicationStore.read_cut(tmp_path)
    assert third.changed == frozenset((partial.teammate,))
    assert values(third.huds) == values((changed, partial, original[2]))


def test_shared_board_decodes_each_original_ping_once_and_detaches_every_membership(tmp_path, monkeypatch):
    original = huds()
    expected = values(original)
    TeamBoardPublicationStore.replace_all(tmp_path, TeamPlan(), original)
    calls = []
    decode = Ping.from_wire.__func__

    def counted(cls, raw):
        calls.append(raw)
        return decode(cls, raw)

    monkeypatch.setattr(Ping, "from_wire", classmethod(counted))
    restored = TeamBoardPublicationStore.read_all(tmp_path)
    assert len(calls) == 2
    first = restored[0].open_pings[0]
    assert first is not restored[0].packets[0].handled[0]
    assert first is not restored[1].open_pings[0]
    assert first is not restored[0].open_pings[2]
    # Every public occurrence retains its own derived encoding cache.
    assert "_encoded_text" not in first.__dict__
    Ping.encode(first)
    assert "_encoded_text" not in restored[1].open_pings[0].__dict__
    assert values(restored) == expected


def test_combined_board_selection_keeps_every_visible_page_and_full_board():
    first, second = (TeamBoardSelection.named(name) for name in ("first", "second"))
    combined = first.combined(second)
    assert combined == NamedTeamBoards(frozenset(("first", "second")))
    assert combined.combined(first) == combined
    assert combined.combined(AllTeamBoards()) == AllTeamBoards()
    assert AllTeamBoards().combined(combined) == AllTeamBoards()
    assert TeamBoardSelection.named("") == AllTeamBoards()


def test_partial_and_full_passes_keep_their_actual_membership_and_old_cuts(tmp_path):
    original = huds()
    TeamBoardPublicationStore.replace_all(tmp_path, TeamPlan(), original)
    path = TeamBoardPublicationStore.path_in(tmp_path)
    before = path.read_bytes()
    assert TeamBoardPublicationStore.write_all(tmp_path, ()) == frozenset()
    assert path.read_bytes() == before
    changed = replace(original[0], packets=(), open_pings=())
    TeamBoardPublicationStore.write_all(tmp_path, (changed,))
    assert values(TeamBoardPublicationStore.read_all(tmp_path)) == values((changed, *original[1:]))
    TeamBoardPublicationStore.replace_all(tmp_path, TeamPlan(), (changed,))
    assert values(TeamBoardPublicationStore.read_all(tmp_path)) == values((changed,))
    with pytest.raises(IndexError):
        TeamBoardPublicationStore.read_cut(tmp_path, NamedTeamBoards(frozenset((original[1].teammate.name,)))).huds[0]
    replacement = replace(changed, teammate=replace(changed.teammate, created_at=9.0))
    TeamBoardPublicationStore.replace_all(tmp_path, TeamPlan(), (replacement,))
    selected = TeamBoardPublicationStore.read_cut(
        tmp_path, NamedTeamBoards(frozenset((changed.teammate.name,)))
    ).huds[0]
    assert selected.teammate == replacement.teammate


def test_a_failed_atomic_publication_keeps_the_previous_complete_snapshot(tmp_path, monkeypatch):
    original = huds()
    TeamBoardPublicationStore.replace_all(tmp_path, TeamPlan(), original)
    before = TeamBoardPublicationStore.path_in(tmp_path).read_bytes()
    def failed(self, text):
        raise OSError("staging failed")
    monkeypatch.setattr(TeamBoardPublicationStore, "_publish_unlocked", failed)
    with pytest.raises(OSError, match="staging failed"):
        TeamBoardPublicationStore.replace_all(tmp_path, TeamPlan(), original[:1])
    assert TeamBoardPublicationStore.path_in(tmp_path).read_bytes() == before
    assert values(TeamBoardPublicationStore.read_all(tmp_path)) == values(original)


def test_flat_frames_carry_once_without_advancing_an_existing_recipient(tmp_path):
    original = huds()
    for item in original:
        path = FlatTeamFrameFile.path_in(tmp_path, lookup=str(item.teammate.require_recorded().lookup))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(FieldCodec.encode(item, TeamHud)))
    step = SharedTeamFrames(LiveFilesRequest(tmp_path), tmp_path / "spill")
    assert TeamBoardPublicationStore.path_in(tmp_path) in step.input_files()
    assert step.carry(apply=False).changed == 3
    assert not TeamBoardPublicationStore.path_in(tmp_path).exists()
    changed = replace(original[0], packets=(), open_pings=())
    TeamBoardPublicationStore.replace_all(tmp_path, TeamPlan(), (changed,))
    assert step.carry(apply=True).changed == 3
    assert values(TeamBoardPublicationStore.read_all(tmp_path)) == values((changed, *original[1:]))
    assert not FlatTeamFrameFile.matching_in(tmp_path)
    assert step.carry(apply=False).changed == 0


@pytest.mark.parametrize("document", [SharedJson((JsonArray((0,)),), (0,)),
    SharedJson((JsonLiteral(1),), (-1,)), SharedJson((JsonLiteral(1),), (1,))])
def test_invalid_graph_references_fail_at_the_typed_boundary(document):
    with pytest.raises(MalformedRecord):
        document.decode(tuple[int, ...])


def test_last_recipient_cut_and_duplicate_stored_roots(tmp_path):
    original = huds()
    latest = replace(original[0], packets=(), open_pings=())
    TeamBoardPublicationStore.replace_all(tmp_path, TeamPlan(), (*original, latest))
    assert values(TeamBoardPublicationStore.read_all(tmp_path)) == values((latest, *original[1:]))
    invalid = SharedJson.of((original[0], latest), tuple[TeamHud, ...])
    TeamBoardPublicationStore.path_in(tmp_path).write_text(FieldCodec.compact(FieldCodec.encode(TeamBoardPublication(TeamPlan(), invalid), TeamBoardPublication)))
    with pytest.raises(MalformedRecord, match="repeats a recipient"):
        TeamBoardPublicationStore.read_all(tmp_path)


def test_shared_capture_retains_inline_fields_fixed_tuples_sets_and_custom_values():
    @dataclass(frozen=True)
    class Inline(RecordMember):
        label: str
        count: int

    @dataclass(frozen=True)
    class Record:
        detail: Annotated[Inline, WireInline()]
        pair: tuple[int, str]
        members: frozenset[int]
        mapping: dict[str, Inline]

    detail = Inline("kept", 4)
    records = (Record(detail, (2, "tail"), frozenset((3, 1)), {"original": detail}),) * 3
    encoded = FieldCodec.encode(records, tuple[Record, ...])
    document = SharedJson.of(records, tuple[Record, ...])
    decoded = document.decode(tuple[Record, ...])
    assert FieldCodec.encode(decoded, tuple[Record, ...]) == encoded
    # Both the raw snapshot and its native records are owned by this read.
    decoded[0].mapping.clear()
    assert document.decode(tuple[Record, ...])[0].mapping


def test_shared_json_keeps_scalar_types_signed_zero_and_inline_custom_shapes():
    data = (True, 1, 1.0, -0.0, 0.0, [True, 1])
    document = SharedJson.of(data, tuple[object, ...])
    assert FieldCodec.compact(document.decode(tuple[object, ...])) == FieldCodec.compact(data)
    cycle = []
    cycle.append(cycle)
    with pytest.raises(MalformedRecord, match="cycle"):
        JsonCapture().capture(cycle)


def test_one_recipient_decodes_only_its_board_and_checks_every_identity(tmp_path):
    original = huds()
    TeamBoardPublicationStore.replace_all(tmp_path, TeamPlan(), original)
    selected = TeamBoardPublicationStore.read_cut(
        tmp_path, NamedTeamBoards(frozenset((original[1].teammate.name,)))
    ).huds[0]
    assert values((selected,)) == values((original[1],))
    invalid = SharedJson.of(
        (original[0], original[0]), tuple[TeamHud, ...]
    )
    TeamBoardPublicationStore.path_in(tmp_path).write_text(FieldCodec.compact(
        FieldCodec.encode(
            TeamBoardPublication(TeamPlan(), invalid), TeamBoardPublication
        )
    ))
    with pytest.raises(MalformedRecord, match="repeats a recipient"):
        TeamBoardPublicationStore.read_cut(
            tmp_path, NamedTeamBoards(frozenset((original[0].teammate.name,)))
        )


def test_packet_map_caches_by_file_revision_and_invalidates_on_write_or_unlink(
    tmp_path, monkeypatch
):
    original = huds()
    TeamBoardPublicationStore.replace_all(tmp_path, TeamPlan(), original)
    store = TeamBoardPublicationStore.at(tmp_path)
    reads = 0
    real_read = TeamBoardPublicationStore._read_unlocked

    def counted_read(self):
        nonlocal reads
        reads += 1
        return real_read(self)

    monkeypatch.setattr(TeamBoardPublicationStore, "_read_unlocked", counted_read)
    first = store.packet_map()
    second = store.packet_map()
    assert first == second == {hud.teammate: hud.packets for hud in original}
    assert reads == 1

    changed = (replace(original[0], packets=(), open_pings=()), *original[1:])
    TeamBoardPublicationStore.replace_all(tmp_path, TeamPlan(), changed)
    third = store.packet_map()
    assert third[original[0].teammate] == ()
    assert reads == 2

    store.path.unlink()
    assert store.packet_map() == {}


def test_read_cut_and_read_for_cache_huds_by_file_revision_and_refresh_services(
    tmp_path, monkeypatch
):
    original = tuple(
        replace(
            hud,
            open_pings=tuple(replace(ping, since=RecordedEventTime(10.0)) for ping in hud.open_pings),
        )
        for hud in huds()
    )
    TeamBoardPublicationStore.replace_all(tmp_path, TeamPlan(), original)
    ping_decodes = 0
    real_from_wire = Ping.from_wire.__func__

    def counted_ping(cls, raw):
        nonlocal ping_decodes
        ping_decodes += 1
        return real_from_wire(cls, raw)

    monkeypatch.setattr(Ping, "from_wire", classmethod(counted_ping))

    first = TeamBoardPublicationStore.read_cut(tmp_path)
    first_decodes = ping_decodes
    assert first_decodes > 0
    first_board = first.huds[0].board
    first_text = first.huds[0].group_lines

    second = TeamBoardPublicationStore.read_cut(tmp_path)
    assert ping_decodes == first_decodes
    assert second.huds[0] is first.huds[0]
    assert second.huds[0].board is first_board
    assert second.huds[0].group_lines is first_text

    ServicePassStore.at(tmp_path).failed("watch", OSError("service down"))
    refreshed = TeamBoardPublicationStore.read_cut(tmp_path)
    assert ping_decodes == first_decodes
    assert "watch" in refreshed.huds[0].services.failing
    assert refreshed.huds[0].board is first_board
    assert refreshed.huds[0].group_lines is first_text

    changed = (replace(original[0], packets=(), open_pings=()), *original[1:])
    TeamBoardPublicationStore.replace_all(tmp_path, TeamPlan(), changed)
    reloaded = TeamBoardPublicationStore.read_cut(tmp_path)
    assert ping_decodes > first_decodes
    assert reloaded.huds[0].open_pings == ()
