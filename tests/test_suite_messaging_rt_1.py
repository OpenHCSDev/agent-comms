"""Consolidated messaging behavioral regression suite (18 modules, 55 tests)."""

from dataclasses import replace
import pytest
from agent_comms.messaging.audience_manifest import (
    MAX_RECIPIENTS,
    MAX_WIRE_ENVELOPE_BYTES,
    freeze_audience,
)
from agent_comms.messaging.frozen_recipient import FrozenRecipient
from agent_comms.messaging.mentions import ThreadMention
from agent_comms.messaging.messages import AlertKind, InfoKind, Message
from agent_comms.registry.thread_identity import (
    AgentThreadRole,
    UserThreadRole,
)
from bus_record_fixture import RECIPIENT_LOOKUP, SENDER_LOOKUP, UNRELATED_LOOKUP
from agent_comms.coordination.coordinator import Coordination
from agent_comms.coordination.errors import StaleFence
from agent_comms.messaging.activity_clocks import ChannelActivity
from agent_comms.messaging.bus import PublicRecord
from agent_comms.messaging.messages import InfoKind, Message, NoticeRole
from agent_comms.messaging.read_basis import (
    AllChannelDisplayScope,
    ChannelDisplayScope,
    ListedDeliveries,
    MemberActivityDisplayScope,
)
from agent_comms.registry.thread_identity import UserThreadRole
from agent_comms.storage.store_files import RegistryLocking
from agent_comms.errors import UnclaimedError
from agent_comms.messaging.bus import Bus, ClaimRecord, PublicRecord
from agent_comms.messaging.envelope_claim_transitions import UnscopedClaims
from agent_comms.messaging.messages import BusRow, Claimed, InfoKind, Message
from agent_comms.nominal.field_codec import ClaimId
from agent_comms.comms import Comms
from agent_comms.messaging.activity_clocks import ActivityClocks
from agent_comms.messaging.display_references import ReferenceNames
from python_introspect.nominal.field_codec import FieldCodec
from agent_comms.projects.checkouts import Checkout
from agent_comms.transport.tool_caller import ThreadCaller
from agent_comms.transport.served_tools.ui_reads import ServedCommsReferenceNamesTool
from concurrent.futures import ThreadPoolExecutor
from agent_comms.comms import wire
from agent_comms.messaging.bus import Bus
from agent_comms.messaging.messages import InfoKind, Message
import json
from contextlib import AsyncExitStack
from agent_comms.comms import AwarenessSegment
from agent_comms.execution.acp import CommsAgent
from agent_comms.execution.owned_turn import OwnedTurn
from agent_comms.execution.turn_input_source import NoTurnAcceptance
from agent_comms.messaging.channel_targets import CommandTarget
from agent_comms.messaging.message_reference import MessageReference
from agent_comms.messaging.notification_evidence import AllOutcomes
from agent_comms.messaging.notification_progress import SentProgress
from agent_comms.nominal.field_codec import AcpSessionId
from agent_comms.waking.wake_policy import BoundedTriageWake
from bus_history import read_history
from conftest import accept_initial
from test_coordinated_runtime import _root, tmp_path  # noqa: F401
from agent_comms.messaging.messages import NoticeRole
from agent_comms.messaging.retained_task_facts import RetainedTaskFacts
from bus_record_fixture import context_comms
from agent_comms.messaging.read_basis import ChannelConversation, ConversationCursor, ReadCursor
from agent_comms.messaging.read_ledger import ReadDocument
from agent_comms.messaging.recorded_bus import RecordedBusIdentity
from agent_comms.registry.thread_identity import RecordedThreadIncarnation
from agent_comms.registry.threads import NativeThread
from conftest import installed_comms
from agent_comms.messaging.historical_views import ChannelDisplayHistory, DMDisplayHistory
from agent_comms.messaging.historical_wire import UnobservedConversation
from agent_comms.storage.file_observation import FileRevision
from bus_record_fixture import prepare_native_comms
from collections import Counter
from agent_comms.messaging.bus_publication import AgentOrigin
from agent_comms.messaging.page_traversal import LiveCursor
from agent_comms.messaging.read_basis import ConversationCursor, NamedViewer, ReadCursor
from agent_comms.messaging.read_ledger import ReadLedger
from agent_comms.messaging.routing import DeliveryScope
from agent_comms.errors import UnregisteredThreadError
from agent_comms.messaging.message_page import PageBounds
from agent_comms.messaging.page_traversal import HistoryCursor
from agent_comms.messaging.read_basis import NamedViewer
from agent_comms.messaging.historical_views import HistoryView
from agent_comms.messaging.read_basis import ChannelDisplayScope, NoDisplaySelection
from agent_comms.nominal.field_codec import TurnId
from agent_comms.storage.typed_table import TypedRow
from test_coordinated_runtime import _root
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from agent_comms.messaging.agent_inbox import SecondsWait
import os
from agent_comms.cli_bridges.claude import ClaudeBridge
from agent_comms.cli_bridges.delivery_outcome import DeliveredOutcome
from agent_comms.cli_bridges.harness_delivery_states import ObservedMonitor
from agent_comms.coordination.database import CoordinationStore
from agent_comms.coordination.tables.harness_deliveries import HarnessDelivery
from agent_comms.execution.process_platform import ProcessIdentity
from agent_comms.messaging.human_read_cut import HumanReadCut
from agent_comms.messaging.message_notification import MessageNotification
from agent_comms.messaging.notification_assignment import (
    NotificationAssignment,
    NotificationSelection,
)
from agent_comms.messaging.notification_reads import LiveNotificationRead
from agent_comms.planning.goal_actions import SetGoalAction
from agent_comms.registry.activity import ActivityState
from agent_comms.registry.thread_status import (
    ConnectedThreadStatus,
    NoBridgeThreadStatus,
    StoppedThreadStatus,
)
from agent_comms.registry.threads import ExternalThread, NativeThread
from transcript_record_fixture import transcript_record
from dataclasses import dataclass
from agent_comms.messaging.message_page import (
    MessagePageRequest,
    PageBounds,
)
from agent_comms.messaging.page_traversal import LiveCursor, NewerTraversal
from agent_comms.messaging.read_basis import MessageDisplayScope, NamedViewer
from agent_comms.messaging.notification_reads import RecordedNotificationRead
from agent_comms.ui_model.observation import ReadNotifications
from test_notification_display_viewer import ArchivedReaders, archived_readers  # noqa: F401


# --- test_audience_manifest.py ---

def message(**changes):
    fields = dict(
        sender="sender",
        target="#team",
        body="@alpha please review",
        type=InfoKind,
        sender_role=UserThreadRole,
        timestamp=1234.5,
        seq=11,
        mentions=(ThreadMention("alpha", 0, 6),),
    )
    fields.update(changes)
    return Message(**fields)


def freeze(msg=None, members=None, **changes):
    return freeze_audience(
        message() if msg is None else msg,
        (
            [FrozenRecipient(RECIPIENT_LOOKUP, "beta"), FrozenRecipient(SENDER_LOOKUP, "alpha")]
            if members is None
            else members
        ),
        "registry+catalog:7",
        sender_lookup=UNRELATED_LOOKUP,
        sender_name="sender",
        **changes,
    )


def test_full_ordered_membership_ignores_mentions_and_has_two_unique_identities():
    result = freeze()
    assert result.recipients == (
        FrozenRecipient(SENDER_LOOKUP, "alpha"),
        FrozenRecipient(RECIPIENT_LOOKUP, "beta"),
    )
    assert result.canonical_members == frozenset({"alpha", "beta"})
    assert freeze(members=list(reversed(result.recipients))).digest == result.digest
    assert freeze(members=[FrozenRecipient(SENDER_LOOKUP, "renamed")]).digest != result.digest
    assert replace(result, source_revision="changed").digest != result.digest


def test_full_envelope_hash_binds_body_type_role_mentions_sequence_and_target():
    base = freeze()
    alternatives = (
        message(body="@alpha please retry"),
        message(type=AlertKind),
        message(sender_role=AgentThreadRole),
        message(mentions=()),
        message(seq=12),
        message(target="#other"),
        message(timestamp=1234.6),
    )
    for changed in alternatives:
        other = freeze(changed)
        assert other.wire_envelope_digest != base.wire_envelope_digest
        assert other.digest != base.digest
    assert freeze(message(body="@alpha please review", mentions=())).recipients == base.recipients


def test_exact_stored_all_target_and_no_wildcard_inference():
    all_members = freeze(message(target="#all"))
    assert all_members.target == "#all"
    assert len(all_members.recipients) == 2
    with pytest.raises(ValueError):
        freeze(message(target="#any"))
    # The pure value cannot classify a saved view. Stage3 must attest routability.
    assert freeze(message(target="#saved-view")).target == "#saved-view"


@pytest.mark.parametrize(
    "members",
    [
        [FrozenRecipient(SENDER_LOOKUP, "alpha"), FrozenRecipient(SENDER_LOOKUP, "beta")],
        [FrozenRecipient(SENDER_LOOKUP, "alpha"), FrozenRecipient(RECIPIENT_LOOKUP, "alpha")],
        [FrozenRecipient(UNRELATED_LOOKUP, "alpha")],
        [FrozenRecipient(SENDER_LOOKUP, "sender")],
    ],
)
def test_duplicate_or_sender_identities_fail_closed(members):
    with pytest.raises(ValueError):
        freeze(members=members)


def test_wrong_sender_or_unassigned_message_cannot_be_a_frozen_value():
    with pytest.raises(ValueError):
        freeze_audience(message(), (), "rev", sender_lookup=UNRELATED_LOOKUP, sender_name="another")
    with pytest.raises(ValueError):
        freeze(message(seq=0))


def test_bounded_id_count_and_envelope_bytes_fail_closed():
    with pytest.raises(ValueError):
        FrozenRecipient("id", "bad name")
    with pytest.raises(ValueError):
        FrozenRecipient("x" * 257, "alpha")
    with pytest.raises(ValueError):
        freeze(
            members=[
                FrozenRecipient(f"id-{index}", f"member-{index}")
                for index in range(MAX_RECIPIENTS + 1)
            ]
        )
    with pytest.raises(ValueError):
        freeze(message(body="x" * (MAX_WIRE_ENVELOPE_BYTES + 1), mentions=()))
    with pytest.raises(ValueError):
        freeze_audience(message(), (), " ", sender_lookup=UNRELATED_LOOKUP, sender_name="sender")


def test_nonfinite_wire_timestamp_cannot_be_hashed():
    with pytest.raises(ValueError):
        freeze(message(timestamp=float("nan")))


def test_empty_audience_is_a_distinct_structural_value_not_a_delivery_receipt():
    empty = freeze(members=[])
    assert empty.recipients == ()
    assert empty.canonical_members == frozenset()
    assert empty.digest != freeze().digest


# --- test_bus_activity.py ---

def append(bus, message):
    return bus.append(lambda seq, db: PublicRecord.from_message(replace(message, seq=seq)))


def test_activity_family_tracks_original_roles_targets_and_member_scope(bus):
    append(bus, Message("author", "#team", "newest", InfoKind, timestamp=30.0))
    direct = "@mentioned direct"
    append(bus, Message("human", "worker", direct, InfoKind, timestamp=20.0,
                        sender_role=UserThreadRole,
                        mentions=ThreadMention.find(direct, lambda name: name)))
    append(bus, Message("author", "#team", "older notice", InfoKind, timestamp=10.0,
                        role=NoticeRole()))
    clocks = bus.activity_clocks()
    assert clocks.channels == {"#team": ChannelActivity(30.0, 0.0),
                               "worker": ChannelActivity(20.0, 20.0)}
    assert clocks.sent == {"author": 0.0, "human": 20.0, "mentioned": 20.0, "worker": 20.0}
    scopes = (
        (ChannelDisplayScope("#team", frozenset({"#team"})), ChannelActivity(30.0, 0.0)),
        (AllChannelDisplayScope("#any"), ChannelActivity(30.0, 20.0)),
        (MemberActivityDisplayScope("#member", participant_names=frozenset({"mentioned"})),
         ChannelActivity(20.0, 20.0)),
        (MemberActivityDisplayScope("#member", participant_names=frozenset({"worker"})),
         ChannelActivity(20.0, 20.0)),
        (MemberActivityDisplayScope("#member", frozenset({"#team"}),
                                   participant_names=frozenset({"human"})),
         ChannelActivity(30.0, 20.0)),
    )
    with bus.reading() as captured, captured.observing() as db:
        changes = db.total_changes
        for scope, expected in scopes:
            assert scope.activity(clocks) == expected
        assert db.total_changes == changes


def test_activity_rolls_back_with_its_original_append(bus):
    append(bus, Message("author", "#team", "committed", InfoKind, timestamp=10.0))
    before = bus.activity_clocks()
    with pytest.raises(ValueError, match="rollback"):
        with bus.writing() as db:
            PublicRecord.from_message(
                Message("author", "#team", "uncommitted", InfoKind, seq=2, timestamp=100.0),
            ).append_to(db, 2)
            raise ValueError("rollback")
    assert bus.activity_clocks() == before
    assert bus.revision() == 1


def test_open_boundary_never_holds_the_registry_against_its_writers(private_comms):
    """An open native boundary keeps only its registry copy; a writer acquires at
    once, and a write from the stale copy refuses instead of publishing over it."""
    import threading


    registry = private_comms.bus._registry.store
    acquired = []

    def write():
        with RegistryLocking.write_guard(registry.path):
            registry.save_unlocked(registry.read_revision_unlocked().document.copy())
            acquired.append(True)

    with Coordination(str(private_comms.root / "coordination.sqlite3")) as store, \
            store.session.capture(store.session.bus) as boundary:
        writer = threading.Thread(target=write, daemon=True)
        writer.start()
        writer.join(1)
        assert acquired == [True]
        with pytest.raises(StaleFence, match="registry revision changed"), boundary.registry_cut.current():
            pass


def test_equal_scopes_bind_equal_conditions_however_their_sets_were_built():
    # Small ints hash to themselves, so these two equal sets iterate in their build order in
    # every process: (0, 8) and (8, 0).
    built_up, built_down = frozenset((0, 8)), frozenset((8, 0))
    assert built_up == built_down and tuple(built_up) != tuple(built_down)
    scope = AllChannelDisplayScope("#any")
    assert (ListedDeliveries(scope, built_up, frozenset()).condition
            == ListedDeliveries(scope, built_down, frozenset()).condition)


# --- test_bus_claimed.py ---

def claim_record(seq):
    message = Message("author", "worker", f"claim {seq}", InfoKind, seq=seq)
    transition = UnscopedClaims(
        owner=message.sender, incarnation="1", seq=seq, message_id=message.message_id,
        claims=("/owned/resource",), generation=ClaimId("f" * 32),
    )
    return ClaimRecord.of(message, transition)


def test_claimed_capability_lookup_and_rollback(tmp_path):
    bus = Bus.install(Bus.path_in(tmp_path))
    history = PublicRecord.from_message(Message("author", "worker", "history", InfoKind))
    plain = bus.append(lambda seq, db: replace(history, seq=seq))
    with pytest.raises(UnclaimedError) as missing:
        bus.claim(plain.seq)
    assert missing.value.seq == plain.seq

    claimed = bus.append(lambda seq, db: claim_record(seq))
    assert bus.claim(claimed.seq) == claimed.claim_transition
    assert Bus(bus.path).claim(claimed.seq) == claimed.claim_transition
    with bus.observing() as db:
        (row,) = Claimed.table.select(db)
        assert row.seq == claimed.seq
        assert row.claim_transition == claimed.claim_transition

    aborted_seq = claimed.seq + 1
    with pytest.raises(RuntimeError):
        with bus.writing() as db:
            claim_record(aborted_seq).append_to(db, aborted_seq)
            raise RuntimeError("abort after both header and claim insertion")
    with bus.observing() as db:
        assert tuple(row.seq for row in BusRow.select(db, order_by=("seq",))) == (
            plain.seq, claimed.seq,
        )
        assert tuple(row.seq for row in Claimed.table.select(db)) == (claimed.seq,)
    with pytest.raises(UnclaimedError):
        bus.claim(aborted_seq)


# --- test_catalog_channel_names.py ---

def test_channel_names_are_exactly_the_channels_views_builds(comms: Comms) -> None:
    catalog = comms.channels.catalog.read()
    names = catalog.channel_names()
    assert names == tuple(catalog.views(ActivityClocks()))
    assert len(names) == len(set(names))


def test_reference_names_cross_the_wire_unchanged(comms: Comms) -> None:

    comms.threads.claim_thread("viewer", tags=frozenset(), worktree=Checkout(comms.root))
    read = ServedCommsReferenceNamesTool().apply(comms, ThreadCaller("viewer"))
    assert FieldCodec.decode(ReferenceNames, FieldCodec.encode(read)) == read
    assert "viewer" in read.members


# --- test_catalog_document.py ---

def test_independent_writers_merge_under_wire_then_document_lock(tmp_path):
    Bus.install(Bus.path_in(tmp_path))

    def create(index):
        client = wire(tmp_path)
        name = f"tag-{index}"
        client.channels.create_tag(name)
        client.channels.set_channel_pinned(name, True)
        client.channels.set_channel_any_mode(name, True)

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(create, range(8)))
    comms = wire(tmp_path)
    document = comms.channels.catalog.read()
    with comms.bus.opened_activity() as activity:
        pass
    assert document.tags == {f"tag-{i}" for i in range(8)}
    assert all(
        document.require_channel(f"#tag-{i}", activity).pinned and document.require_channel(f"#tag-{i}", activity).any_mode
        for i in range(8)
    )


def test_message_decode_fields_are_declared_not_a_second_roster():
    original = Message("alpha", "#api", "hello", InfoKind)
    assert Message.from_wire(original.to_wire()) == original
    with pytest.raises(ValueError):
        Message.from_wire({**original.to_wire(), "extension": "not supported"})
    with pytest.raises(ValueError):
        Message.from_wire(
            {**Message("alpha", "#api", "hello", InfoKind).to_wire(), "notice": "false"}
        )
    historical = Message.from_wire({"from": "alpha", "to": "#api", "text": "old", "type": "info"})
    assert historical.timestamp == 0.0
    assert historical.display_metadata == {}


def test_message_integer_timestamp_keeps_original_identity():
    original = Message("alpha", "#api", "old", InfoKind, timestamp=123, seq=7)
    encoded = original.to_wire()
    restored = Message.from_wire(encoded)
    assert restored.to_wire() == encoded
    assert type(restored.timestamp) is int
    assert restored.message_id == original.message_id


# --- test_channel_bus_ownership.py ---

def test_membership_changes_keep_canonical_notification_and_history(tmp_path):  # noqa: F811
    root, root_id, comms, original, _people = _root(tmp_path)
    # The initial agent-authored ordinary message addresses both channel peers.
    receipts = comms.views.message_notifications_for_references(AllOutcomes(), (original.message.reference,))
    assert {
        row.recipient for row in receipts.outcomes[(original.message.seq, original.message.message_id)]
    } == {"alpha", "beta"}
    comms.channels.update_tags("alpha", remove=frozenset({"team"}))
    comms.registry.declare(
        replace(comms.registry.require("beta"), tags=frozenset({"team", "extra"}))
    )
    message = comms.messaging.send_user_message(CommandTarget.named('#team'), "current membership", worktree=Checkout(root))
    initial = comms.bus.bus.delivery(message.seq)
    assert [row.canonical_thread for row in initial.recipients] == ["beta"]
    assert all(isinstance(decision.wake_mode, BoundedTriageWake) for decision in initial.decisions)
    with Coordination(str(root / "coordination.sqlite3")) as store:
        accepted = accept_initial(comms.bus, root_id, message.seq, store)
    assert [assignment.recipient for assignment in accepted] == ["beta"]
    current = comms.views.message_notifications_for_references(AllOutcomes(), (message.reference,)).outcomes[(message.seq, message.message_id)]
    assert [(row.recipient, type(row.state)) for row in current] == [("beta", SentProgress)]
    assert not comms.registry.require("beta").executing
    assert original.message in read_history(comms, "#team")
    assert message in read_history(comms, "#team")


def test_channel_observer_keeps_bounded_pointers_after_ui_ack(tmp_path):  # noqa: F811
    root, root_id, comms, initial, _people = _root(tmp_path, mentioned=True)
    observer = comms.registry.require("alpha")
    assert any(isinstance(decision.wake_policy(), BoundedTriageWake)
               for decision in initial.decisions)
    sent = tuple(comms.messaging.send("sender", "#team", f"@beta review {number}").message
                 for number in range(6))
    assert not comms.registry.require("alpha").executing
    shown = comms.bus.inbox("alpha", CommandTarget.named("#team")).page.messages
    comms.bus.mark_read_through("alpha", shown[-1].seq, target=CommandTarget.named("#team"))
    ledger = comms.bus.reads.path.read_bytes()
    revision = comms.bus.bus.revision()
    segments = AwarenessSegment.for_owner(comms.bus.bus, observer, ())
    frame = "".join(segment.text() for segment in segments)
    (awareness,) = segments
    pointers = awareness.sources
    assert set(pointers) == {initial.message.reference, *(message.reference for message in sent)}
    names = json.loads(frame.splitlines()[-1])["sources"]
    assert names == [pointer.name for pointer in pointers]
    assert tuple(MessageReference.named(name) for name in names) == pointers
    pointed = comms.bus.bus.messages_for_references(pointers)
    assert all(record.target == "#team" for record in pointed)
    assert comms.bus.reads.path.read_bytes() == ledger
    assert comms.bus.bus.revision() == revision
    assert AwarenessSegment.for_owner(comms.bus.bus, replace(observer, created_at=observer.created_at + 1), ()) == ()


async def test_natural_owned_turn_prepares_observer_pointer_without_native_start(
    tmp_path, native_runtime_package,
):  # noqa: F811
    
    root, root_id, comms, initial, _people = _root(tmp_path, mentioned=True)
    agent = CommsAgent(comms, auto_wake=False)
    turn = OwnedTurn(
        agent.turns, "alpha", "alpha", "Independently authorized task",
        acceptance=NoTurnAcceptance(),
    )
    try:
        # Binding acquires real session authority; context preparation sends no model input.
        await agent.sessions.bind_owned(comms.registry.require("alpha"), AcpSessionId("alpha"))
        async with AsyncExitStack() as resources:
            async with AsyncExitStack() as permits:
                assert await turn.acquire(resources, permits)
                await turn.prepare_native()
                assert turn.task == "Independently authorized task"
                rendered = turn.context.render().text
                (awareness,) = [segment for segment in turn.context.segments
                                if isinstance(segment, AwarenessSegment)]
                assert initial.message.reference in awareness.sources
                rendered_names = json.loads(rendered.splitlines()[-1])["sources"]
                assert tuple(MessageReference.named(name) for name in rendered_names) == awareness.sources
                assert set(agent.turns.persistent_backends) == {"alpha"}
                assert not agent.turns.persistent_backends["alpha"].available
    finally:
        await agent.shutdown()


# --- test_compaction_recipient_scope.py ---

def facts_for(comms, owner):
    return RetainedTaskFacts.capture(comms.bus.bus, owner.incarnation).facts


def test_ordinary_peer_reply_preserves_facts_but_new_user_instruction_changes_them(tmp_path):
    comms = context_comms(tmp_path)
    owner = comms.registry.require("Alice")
    original = comms.messaging.send_user_message(CommandTarget.named('#team'), "Preserve this original constraint", worktree=Checkout(tmp_path))
    before = facts_for(comms, owner)
    assert [fact.source.reference for fact in before] == [original.reference]
    comms.messaging.send("Bob", "#team", "Ordinary peer acknowledgement", role=NoticeRole()).message
    assert facts_for(comms, owner) == before
    changed = comms.messaging.send_user_message(CommandTarget.named('#team'), "A distinct new original instruction", worktree=Checkout(tmp_path))
    after = facts_for(comms, owner)
    assert after != before
    assert [fact.source.reference for fact in after] == [original.reference, changed.reference]


def test_original_channel_recipient_reuse_and_new_member_do_not_inherit_old_facts(tmp_path):
    comms = context_comms(tmp_path)
    original = comms.registry.require("Alice")
    first = comms.messaging.send_user_message(CommandTarget.named('#team'), "Original exact user constraint", worktree=Checkout(tmp_path))
    assert [fact.source.reference for fact in facts_for(comms, original)] == [first.reference]

    outsider = replace(comms.registry.require("outsider"), tags=frozenset({"team"}))
    comms.registry.register(outsider)
    assert facts_for(comms, outsider) == ()
    comms.registry.remove("Alice")
    replacement = replace(original, created_at=17005.0)
    comms.registry.register(replacement)
    assert facts_for(comms, replacement) == ()

    second = comms.messaging.send_user_message(CommandTarget.named('#team'), "New exact user constraint", worktree=Checkout(tmp_path))
    reopened = wire(comms.root)
    assert [fact.source.reference for fact in facts_for(reopened, replacement)] == [second.reference]
    assert [fact.source.reference for fact in facts_for(reopened, outsider)] == [second.reference]
    assert [fact.source.reference for fact in facts_for(reopened, original)] == [first.reference]


# --- test_conversation_read_cursor.py ---

def test_prefixes_and_alias_union_stay_in_their_conversation():
    a, b = ChannelConversation(target="#a"), ChannelConversation(target="#b")
    first = ReadCursor({a: ConversationCursor(100)})
    second = ReadCursor({b: ConversationCursor(10, (50,))})
    joined = ReadCursor.union((first, second))
    assert 50 in joined.for_conversation(a)
    assert 40 not in joined.for_conversation(b)
    assert 50 in joined.for_conversation(b)
    assert joined.for_conversation(b).high_water == 10


def test_sparse_prefix_drops_only_its_covered_exceptions():
    cursor = ConversationCursor(3, (20, 40, 60))
    assert cursor.through(40) == ConversationCursor(40, (60,))
    assert cursor.add((30, 20, 5)) == ConversationCursor(3, (5, 20, 30, 40, 60))


def test_in_order_additions_become_one_prefix():
    cursor = ConversationCursor()
    for sequence in range(1, 10_001):
        cursor = cursor.add((sequence,))
    assert cursor.high_water == 10_000
    assert cursor.exceptions == ()


def test_add_closes_gaps_without_losing_sparse_reads_or_mutating_the_source():
    original = ConversationCursor(3, (7, 9, 12))
    cursor = original.add((6, 4, 11, 5, 11, 2))
    assert cursor == ConversationCursor(7, (9, 11, 12))
    assert cursor.add((8, 10)) == ConversationCursor(12)
    assert original == ConversationCursor(3, (7, 9, 12))
    assert cursor.through(8) == ConversationCursor(8, (9, 11, 12))
    assert ConversationCursor.union((ConversationCursor(3, (5, 7)),
                                     ConversationCursor(4, (6, 9)))) == ConversationCursor(
                                         4, (5, 6, 7, 9))


def setup_conversations(root):
    comms = installed_comms(root)
    for name in ("sender", "reader"):
        comms.registry.declare(NativeThread(
            name, frozenset({"a", "b"}), Checkout(root)))
    messages = [comms.messaging.send("sender", target, target).message
                for target in ("#a", "#b", "#a", "#b")]
    return comms, messages


def seed_prefix(comms, viewer, through):
    snapshot = comms.registry.snapshot()
    owner = snapshot.threads[viewer].incarnation
    comms.bus.reads.replace(replace(
        comms.bus.reads.read(),
        messages={owner: ReadCursor({ChannelConversation(target="#a"): ConversationCursor(through)})},
        bus_identity=RecordedBusIdentity.capture(comms.bus.bus.path),
    ))


def test_real_route_counts_and_inbox_use_each_conversation(tmp_path):
    comms, messages = setup_conversations(tmp_path)
    seed_prefix(comms, "reader", messages[2].seq)
    assert comms.bus.pending_count("reader", CommandTarget.named("#a")) == 0
    assert comms.bus.pending_count("reader", CommandTarget.named("#b")) == 2
    assert [m.seq for m in comms.bus.inbox("reader").page.messages] == [messages[1].seq, messages[3].seq]


def test_durable_cursor_map_round_trip():
    owner = RecordedThreadIncarnation("reader", 1.0)
    doc = ReadDocument(messages={owner: ReadCursor({
        ChannelConversation(target="#a"): ConversationCursor(100),
        ChannelConversation(target="#b"): ConversationCursor(0, (50,)),
    })})
    assert FieldCodec.decode(ReadDocument, FieldCodec.encode(doc)) == doc


# --- test_conversation_revision.py ---

def declared_wire(root):
    comms = prepare_native_comms(wire(root))
    comms.registry.declare(NativeThread(name='peer', tags=frozenset({'comms'}), worktree=Checkout(root)))
    return comms


@pytest.mark.parametrize("view,target", [(DMDisplayHistory, CommandTarget.named("peer")), (ChannelDisplayHistory, CommandTarget.named("#comms"))])
@pytest.mark.parametrize("archived", [False, True])
def test_revision_keeps_the_typed_history_catalogue_observation(tmp_path, view, target, archived):
    comms = declared_wire(tmp_path / "live")
    if archived:
        source = declared_wire(tmp_path / "original")
        comms.views.attach_history(source.root)
    observed = view.revision(
        comms.views, target, UnobservedConversation(), worktree=Checkout(comms.root),
    )
    assert observed.selection.history_revision == FileRevision.capture(comms.bus.history.path)
    assert FieldCodec.decode(type(observed.selection), FieldCodec.encode(observed.selection)) == observed.selection


@pytest.mark.parametrize("view,target", [(DMDisplayHistory, CommandTarget.named("peer")), (ChannelDisplayHistory, CommandTarget.named("#comms"))])
def test_unrelated_registration_does_not_replace_display(tmp_path, view, target):
    comms = declared_wire(tmp_path)
    before = view.revision(comms.views, target, UnobservedConversation(), worktree=Checkout(tmp_path))
    comms.registry.declare(NativeThread(name='unrelated', tags=frozenset({'other'}), worktree=Checkout(tmp_path)))
    after = view.revision(comms.views, target, before, worktree=Checkout(tmp_path))

    assert before.stores.registry != after.stores.registry
    assert not after.display_changed_since(before)


def test_peer_rename_replaces_display_once(tmp_path):
    comms = declared_wire(tmp_path)
    target = CommandTarget.named("peer")
    before = DMDisplayHistory.revision(comms.views, target, UnobservedConversation(), worktree=Checkout(tmp_path))
    comms.registry.rename("peer", "renamed")
    after = DMDisplayHistory.revision(comms.views, target, before, worktree=Checkout(tmp_path))
    settled = DMDisplayHistory.revision(comms.views, target, after, worktree=Checkout(tmp_path))

    assert after.selection.peer.name == "renamed"
    assert after.selection.scope.second_names == frozenset({"peer", "renamed"})
    assert after.display_changed_since(before)
    assert not settled.display_changed_since(after)
    assert settled.selection is after.selection


# --- test_current_delivery.py ---

@pytest.fixture
def routed(comms, tmp_path):
    comms.channels.create_tag("team")
    for name in ("sender", "recipient"):
        comms.registry.declare(NativeThread(name, frozenset({"team"}), Checkout(tmp_path)))
    return comms


def consistent(comms, *names):
    bulk = comms.bus.pending_counts_all(names)
    for name in names:
        inbox = comms.bus.inbox(name).page.messages
        assert bulk[name] == comms.bus.pending_count(name) == len(inbox)
        with comms.bus.snapshot(viewer=NamedViewer(name)) as (basis, source):
            scope = DeliveryScope.capture(name, basis.registry, basis.catalog)
            assert comms.bus.pending_counts_opened(source, basis) == Counter(
                scope.conversation(row.sender, row.target) for row in inbox
            )


def mark_read(comms, viewer, messages, registry):
    """The viewer's display marks these messages read, as Toad's paint does."""
    displayed = comms.bus.reads.capture(
        viewer, messages, registry, comms.bus.bus, document=comms.bus.reads.read(),
    )
    comms.bus.reads.mark_displayed(viewer, displayed)


@pytest.mark.parametrize("rebound", ["sender", "recipient"])
def test_current_inbox_bulk_and_index_exclude_rebound_history(routed, rebound):
    comms = routed
    old = comms.messaging.send("sender", "recipient", "retained history").message
    comms.messaging.send("sender", "#team", "old channel row")
    original = comms.registry.require(rebound)
    comms.registry.unregister(rebound)
    comms.registry.remove(rebound)
    comms.registry.declare(NativeThread(
        rebound, original.tags, original.worktree))
    new = comms.messaging.send("sender", "recipient", "current input").message
    comms.messaging.send("sender", "#team", "current channel input")
    current = wire(comms.root)
    consistent(current, "sender", "recipient")
    with current.bus.snapshot(viewer=NamedViewer("recipient")) as (basis, source):
        assert current.bus.pending_counts_opened(source, basis) == {"sender": 1, "#team": 1}
    assert [row.seq for row in current.bus.inbox("recipient", CommandTarget.named("sender")).page.messages] == [new.seq]
    assert old in current.views.channel_display_page("#any").messages
    assert [row.body for row in current.views.history_page(
        CommandTarget.named("recipient"), viewer=NamedViewer("sender"),
    ).messages] == ["retained history", "current input"]


def test_unordered_times_and_sparse_seen_rows(routed):
    comms = routed
    birth = comms.registry.require("recipient").created_at
    messages = [
        comms.bus.publisher.publish_ordinary(
            Message("sender", "recipient", f"row {index}", InfoKind, timestamp=timestamp),
            destination=CommandTarget.named("recipient"), origin=AgentOrigin(),
        )
        for index, timestamp in enumerate((birth + 2, birth - 1, birth + 1, birth - 2))
    ]
    mark_read(comms, "recipient", messages[:2], comms.registry.snapshot())
    consistent(comms, "sender", "recipient")
    assert [row.seq for row in comms.bus.inbox("recipient").page.messages] == [messages[2].seq]


@pytest.mark.parametrize("birth_crossing", [False, True])
def test_retained_cut_clips_future_paint_in_counts_and_listings(routed, tmp_path, birth_crossing):
    comms = routed
    viewer = comms.messaging.user_identity(Checkout(tmp_path)).name
    birth = comms.registry.require(viewer).created_at
    first = comms.bus.publisher.publish_ordinary(
        Message("sender", viewer, "inside cut", InfoKind, timestamp=birth + 2), destination=CommandTarget.named(viewer), origin=AgentOrigin(),
    )
    with comms.bus.snapshot(viewer=NamedViewer(viewer)) as (basis, source):
        later = comms.bus.publisher.publish_ordinary(Message(
            "sender", viewer, "outside cut", InfoKind,
            timestamp=birth - 1 if birth_crossing else birth + 3,
        ), destination=CommandTarget.named(viewer), origin=AgentOrigin())
        mark_read(comms, viewer, (later,), basis.registry)
        with comms.bus.snapshot(viewer=NamedViewer(viewer)) as (pending_basis, pending_source):
            assert comms.bus.pending_counts_opened(pending_source, pending_basis) == {"sender": 1}
        later_reads = comms.bus.reads.read().cursor(viewer, basis.registry, source)
        assert later_reads == ReadCursor({
            ReadLedger.conversation(later, basis.registry): ConversationCursor().add((later.seq,)),
        })
        delivery = DeliveryScope.capture(viewer, basis.registry, basis.catalog)
        assert source.unseen_counts(basis.registry, {viewer: delivery}, {viewer: later_reads}) == {
            viewer: {"sender": 1},
        }
        assert [row.seq for row in source.unseen_deliveries(
            basis.registry, delivery, later_reads, traversal=LiveCursor(0).newer(),
        )] == [first.seq]


def test_retained_source_uses_its_ledger_identity_after_path_replacement(routed, tmp_path):
    comms = routed
    viewer = comms.messaging.user_identity(Checkout(tmp_path)).name
    message = comms.messaging.send("sender", viewer, "already read").message
    mark_read(comms, viewer, (message,), comms.registry.snapshot())
    with comms.bus.snapshot(viewer=NamedViewer(viewer)) as (pending_basis, pending_source):
        assert comms.bus.pending_counts_opened(pending_source, pending_basis) == {}
    with comms.bus.snapshot(viewer=NamedViewer(viewer)) as (basis, source):
        replacement = tmp_path / "replacement.sqlite3"
        comms.bus.bus.backup(replacement)
        replacement.replace(comms.bus.bus.path)
        assert comms.bus.pending_counts_opened(source, basis) == {}


# --- test_current_global_channel.py ---

def test_all_is_the_only_global_target(tmp_path):
    comms = installed_comms(tmp_path)
    for name in ("sender", "first", "second"):
        comms.registry.declare(NativeThread(name, frozenset(), Checkout(tmp_path)))
    with pytest.raises(UnregisteredThreadError):
        comms.messaging.send("sender", "broadcast", "must not become a global message")
    assert not list(comms.views.history_page(CommandTarget.named("#any")).messages)

    global_message = comms.messaging.send("sender", "#all", "global").message
    assert global_message.target == "#all"
    assert comms.bus.pending_count("first") == comms.bus.pending_count("second") == 1

    comms.registry.declare(NativeThread('broadcast', frozenset(), Checkout(tmp_path)))
    direct = comms.messaging.send("sender", "broadcast", "ordinary named recipient").message
    assert direct.target == "broadcast"
    assert comms.bus.pending_count("first") == comms.bus.pending_count("second") == 1
    # Membership begins at registration; the earlier global message is not replayed.
    assert comms.bus.pending_count("broadcast", CommandTarget.named("sender")) == 1


# --- test_historical_page_scope.py ---

@pytest.fixture
def history(tmp_path):
    old = wire(tmp_path / "old")
    old.registry.declare(NativeThread('alice-old', frozenset({'api'}), Checkout(old.root), created_at=10))
    for created, name in enumerate(("bob", "carol"), start=11):
        old.registry.declare(NativeThread(name, frozenset({'ops'}), Checkout(old.root), created_at=created))
    old.registry.rename("alice-old", "alice")
    rows = []
    for seq in range(1, 241):
        message = Message(
            "bob", "#noise", f"unrelated {seq}", InfoKind, seq=seq, timestamp=100 + seq
        )
        if seq % 50 == 0:
            message = replace(message, target="#api")
        elif seq == 105:
            message = replace(message, sender="alice-old", target="carol")
        elif seq == 180:
            message = replace(message, sender="carol", target="alice-old")
        elif seq == 210:
            message = replace(
                message,
                sender="carol",
                target="#ops",
                body="@alice-old ping",
                mentions=(ThreadMention("alice-old", 0, 10),),
            )
        elif seq == 235:
            message = replace(message, target="#all")
        published = old.bus.bus.append(
            lambda seq, db: PublicRecord.from_message(replace(message, seq=seq))
        )
        rows.append(Message.from_message(published))
    live = wire(tmp_path / "live")
    # Deliberately different membership: source scope must not use live tags.
    live.registry.declare(NativeThread('alice', frozenset({'ops'}), Checkout(live.root), created_at=500))
    live.registry.declare(NativeThread('alice-old', frozenset({'api'}), Checkout(live.root), created_at=501))
    live.registry.rename("alice-old", "carol")
    source = live.views.attach_history(old.root)
    return live, source, rows


def selected(kind, message):
    if kind == "any":
        return True
    if kind == "all":
        return message.target == "#all"
    if kind == "none":
        return message.target == "#none"
    if kind in ("dm", "dm-alias"):
        pair = {
            ("alice" if name == "alice-old" else name) for name in (message.sender, message.target)
        }
        return pair == {"alice", "carol"}
    if kind == "channel":
        return message.target == "#api"
    assert kind == "any-mode"
    return (
        message.target == "#api"
        or message.sender in {"alice", "alice-old"}
        or message.target in {"alice", "alice-old"}
        or any(mention.thread in {"alice", "alice-old"} for mention in message.mentions)
    )


def reader(live, kind):
    if kind in ("dm", "dm-alias"):
        name = "alice-old" if kind == "dm-alias" else "alice"
        return lambda bounds: live.views.history_page(CommandTarget.named("carol"), bounds, viewer=NamedViewer(name))
    if kind == "any-mode":
        live.channels.set_channel_any_mode("#api", True)
        return lambda bounds: live.views.channel_display_page("#api", bounds=bounds)
    target = {
        "channel": "#api",
        "any": "#any",
        "all": "#all",
        "none": "#none",
    }[kind]
    return lambda bounds: live.views.history_page(CommandTarget.named(target), bounds)


@pytest.mark.parametrize(
    "kind", ["channel", "any-mode", "any", "all", "none", "dm", "dm-alias"]
)
def test_complete_forward_and_reverse_traversal_preserves_membership(history, kind):
    live, source, rows = history
    read = reader(live, kind)
    expected = [message.to_wire() for message in rows if selected(kind, message)]
    page = read(PageBounds(limit=2))
    backward = [message.to_wire() for message in page.messages]
    for _ in range(len(rows) + 1):
        if not page.has_older:
            break
        page = read(PageBounds(page.oldest_cursor.older(), 2))
        backward[0:0] = [message.to_wire() for message in page.messages]
    else:
        raise AssertionError("reverse history cursor did not terminate")
    assert backward == expected
    cursor = HistoryCursor(source=source.key, sequence=0)
    forward = []
    for _ in range(len(rows) + 1):
        page = read(PageBounds(cursor.newer(), 2))
        forward.extend(message.to_wire() for message in page.messages)
        if not page.has_newer:
            break
        cursor = page.newest_cursor
    else:
        raise AssertionError("forward history cursor did not terminate")
    assert forward == expected


# --- test_history_view_declaration.py ---

class ReviewHistory(HistoryView):
    def capture(self, snapshot):
        return ChannelDisplayScope("#review", frozenset({"#review"}))


def test_new_history_case_owns_both_source_interpretations_without_reader_dispatch(tmp_path, *, thread_registration):
    roots = [installed_comms(tmp_path / name) for name in ("prior", "current")]
    for comms in roots:
        comms.registry.declare(NativeThread('writer', frozenset({'review', 'other'}), Checkout(comms.root)))
        for number in range(3):
            comms.messaging.send("writer", "#review", f"{comms.root.name} {number}")
            comms.messaging.send("writer", "#other", f"excluded {number}")
    prior, current = roots
    original = prior.bus.bus.revision()
    current.views.attach_history(prior.root)
    view = ReviewHistory()
    page = view.page(current.views.presentation, PageBounds(limit=2))
    assert [m.body for m in page.messages] == ["current 1", "current 2"]
    backwards = list(page.messages)
    while page.has_older:
        page = view.page(current.views.presentation, PageBounds(page.oldest_cursor.older(), 2))
        backwards[0:0] = page.messages
    assert len(backwards) == 6
    forward = []
    cursor = backwards[0].view_cursor
    while True:
        page = view.page(current.views.presentation, PageBounds(cursor.newer(), 2))
        forward.extend(page.messages)
        if not page.has_newer:
            break
        cursor = page.newest_cursor
    assert [m.view_key for m in forward] == [m.view_key for m in backwards[1:]]
    assert isinstance(page.selection, NoDisplaySelection)
    assert prior.bus.bus.revision() == original
    assert current.bus.bus.revision() == 6
    assert not (prior.root / "read_ledger.json").exists()


def test_viewer_snapshot_exposes_actual_active_channel_participant(tmp_path):

    _path, _root_id, comms, _initial, _people = _root(tmp_path)
    lease = comms.agents.begin_turn("beta", TurnId('2863939642c6213365179d5204d162ce')).turn_lease
    try:
        snapshot = comms.views.viewer_snapshot(Checkout(comms.root))
        assert [person.thread.name for person in snapshot.participants("#team")] == ["beta"]
        assert snapshot.participants("#team")[0].presentation.status.is_working()
    finally:
        comms.agents.finish_turn(lease)
    assert comms.views.viewer_snapshot(Checkout(comms.root)).participants("#team") == ()


def test_joined_declarations_decode_one_sql_snapshot_and_reject_foreign_columns():
    import sqlite3
    from dataclasses import dataclass

    import pytest


    @dataclass(frozen=True)
    class Label(TypedRow):
        label: str

    @dataclass(frozen=True)
    class Ready(TypedRow):
        ready: bool

    with sqlite3.connect(":memory:") as connection:
        assert Label.joined(connection.execute("SELECT 'saved' AS label,1 AS ready"), Ready) == [
            (Label("saved"), Ready(True))
        ]
        for query in (
            "SELECT 'saved' AS label,1 AS label",
            "SELECT 'saved' AS label",
            "SELECT 'saved' AS label,1 AS ready,4 AS foreign_field",
            "SELECT 'saved' AS label,2 AS ready",
        ):
            with pytest.raises((TypeError, ValueError)):
                Label.joined(connection.execute(query), Ready)


# --- test_inbox_wait_sources.py ---

def waited(tmp_path: Path, touched: str) -> int:
    """How many times a 2 s inbox wait re-read its page while ``touched`` changed under it."""
    bus = Bus(Bus.path_in(tmp_path))
    for source in bus.wake_sources():
        source.path.parent.mkdir(parents=True, exist_ok=True)
        source.path.touch()
    reads = 0

    def page():
        nonlocal reads
        reads += 1
        return SimpleNamespace(page=SimpleNamespace(messages=()))

    def write() -> None:
        time.sleep(0.3)
        (tmp_path / touched).write_text(str(time.time()))

    writer = threading.Thread(target=write)
    writer.start()
    SecondsWait(2).read(bus, page)
    writer.join()
    return reads


def test_a_heartbeat_or_goal_write_does_not_rerun_a_waiting_inbox_read(tmp_path: Path) -> None:
    """Every cloud watch waits like this, so each such write used to cost one full read per socket."""
    assert waited(tmp_path, "service_passes.json") == 1
    assert waited(tmp_path, "changed/goal_waits.changed") == 1


def test_a_bus_commit_still_wakes_the_wait(tmp_path: Path) -> None:
    assert waited(tmp_path, "changed/bus.changed") >= 2


# --- test_message_notifications.py ---

def test_channel_assignments_are_visible_from_agent_view(tmp_path):  # noqa: F811
    _path, _root_id, comms, initial, _people = _root(tmp_path)
    message = initial.message
    per_message = comms.views.message_notifications_for_references(AllOutcomes(), (message.reference,))
    receipts = comms.views.thread_presentations(('beta',)).require('beta').notifications
    assert len(receipts) == 1
    acknowledgement = receipts[0]
    assert acknowledgement.message == initial.envelope
    assert acknowledgement.message.target == '#team'
    assert replace(acknowledgement, message=None) in per_message.outcomes[(message.seq, message.message_id)]
    assert not comms.registry.require('beta').executing


def test_new_reader_has_no_fabricated_receipts(tmp_path):  # noqa: F811

    root = tmp_path / 'new'
    comms = installed_comms(root)
    comms.registry.declare(NativeThread('reader', frozenset(), Checkout(tmp_path)))
    assert comms.views.thread_presentations(('reader',)).require('reader').notifications == ()


def test_human_display_stays_captured_until_the_next_notification_pass(tmp_path):  # noqa: F811
    root, _root_id, comms, _initial, _people = _root(tmp_path)
    human = comms.messaging.user_identity(Checkout(tmp_path))
    message = comms.messaging.send('beta', human.name, 'A direct human read').message
    source = comms.bus.bus.delivery(message.seq)
    assigned = NotificationAssignment.read(
        root, NotificationSelection.of(AllOutcomes(), (source,)))
    cut = HumanReadCut(root)
    key = message.seq, message.message_id
    before = MessageNotification.delivery_window(cut, comms.registry, assigned)
    assert before.outcomes[key] == ()

    comms.bus.mark_read_through(
        human.name, message.seq, target=CommandTarget.named('beta'))
    retained = MessageNotification.delivery_window(cut, comms.registry, assigned)
    assert retained == before
    refreshed = MessageNotification.delivery_window(HumanReadCut(root), comms.registry, assigned)
    row, = refreshed.outcomes[key]
    assert row.displayed_to and row.recipient_identity.recipient_lookup == human.incarnation.lookup


def test_live_turn_never_presents_ready_between_activity_events(tmp_path):  # noqa: F811

    _path, _root_id, comms, _initial, _people = _root(tmp_path)
    lease = comms.agents.begin_turn('beta', TurnId('3c5469ccca7ada4828e500d32e2025e7')).turn_lease
    comms.agents.set_activity('beta', ActivityState.IDLE)
    view = next(v for v in comms.views.thread_views() if v.thread.name == 'beta')
    assert view.presentation.status.is_working()
    state = comms.registry.require('beta').turn_state
    assert state.active.id == lease.turn_id
    assert state.active.phase.summary in view.presentation.summary
    comms.agents.finish_turn(lease)
    view = next(v for v in comms.views.thread_views() if v.thread.name == 'beta')
    assert not view.presentation.status.is_working()


def test_individual_view_keeps_alias_goal_and_active_owner_semantics(tmp_path):  # noqa: F811

    _path, _root_id, comms, _initial, _people = _root(tmp_path)
    comms.goals.update_goal('beta', SetGoalAction(text='Finish native delivery'))
    comms.registry.rename('beta', 'renamed')
    for name in ('beta', 'renamed'):
        individual = comms.views.thread_presentations((name,)).require(name)
        view = next(v for v in comms.views.thread_views() if v.thread.name == 'renamed')
        assert individual.title == view.presentation.title
        assert individual.summary == view.presentation.summary
        assert individual.read_identity.thread.name == view.thread.name
    lease = comms.agents.begin_turn(
        'renamed', TurnId('6d520fcb678df3e43b0fa663d3e618be')
    ).turn_lease
    comms.agents.set_activity('renamed', ActivityState.IDLE)
    assert comms.views.thread_presentations(('beta',)).require('beta').status.is_working()
    state = comms.registry.require('renamed').turn_state
    assert state.active.id == lease.turn_id
    assert state.active.phase.summary in comms.views.thread_presentations(('beta',)).require('beta').summary
    comms.agents.finish_turn(lease)
    assert not comms.views.thread_presentations(('beta',)).require('beta').status.is_working()


def test_a_live_batch_beyond_one_window_chunk_keeps_every_message(tmp_path):  # noqa: F811
    """The live operation reads every 120-reference chunk into one window; no batch cap."""

    _path, _root_id, comms, initial, _people = _root(tmp_path)
    messages = [initial.message, *(
        comms.messaging.send('sender', '#team', f'Batch {number}').message
        for number in range(NotificationSelection.window_limit + 5)
    )]
    window = LiveNotificationRead(tuple(message.reference for message in messages)).read(comms)
    assert set(window.outcomes) == {(message.seq, message.message_id) for message in messages}
    for message in (messages[0], messages[-1]):
        alone = LiveNotificationRead((message.reference,)).read(comms)
        key = (message.seq, message.message_id)
        assert window.outcomes[key] == alone.outcomes[key] and window.outcomes[key]


def test_offline_unseen_recipients_are_omitted_while_online_and_seen_or_answered_stay(tmp_path):  # noqa: F811
    comms = installed_comms(tmp_path / "wire")
    project = Checkout(tmp_path)
    comms.registry.declare(NativeThread("sender", frozenset({"team"}), project))
    comms.registry.declare(
        ExternalThread(
            "online-unread",
            frozenset({"team"}),
            project,
            process_identity=ProcessIdentity.capture(os.getpid()),
        ),
        ConnectedThreadStatus(),
    )
    comms.registry.declare(
        NativeThread("stopped-unread", frozenset({"team"}), project), StoppedThreadStatus(),
    )
    comms.registry.declare(
        ExternalThread("nobridge-unread", frozenset({"team"}), project), NoBridgeThreadStatus(),
    )
    comms.registry.declare(
        ExternalThread("offline-read", frozenset({"team"}), project), NoBridgeThreadStatus(),
    )
    comms.registry.declare(
        NativeThread("offline-answered", frozenset({"team"}), project), StoppedThreadStatus(),
    )
    sent = comms.messaging.send("sender", "#team", "Check receipts").message
    source = comms.bus.bus.delivery(sent.seq)
    by_name = {recipient.canonical_thread: recipient for recipient in source.recipients}

    with Coordination(str(CoordinationStore.path_in(comms.root))) as store, \
            store.session.writing() as db:
        attempt = HarnessDelivery(
            ClaudeBridge,
            by_name["offline-read"].recipient_lookup,
            sent.message_id,
            sent.seq,
            DeliveredOutcome,
            ObservedMonitor(transcript_record("complete-original"), sent.timestamp),
        )
        assert attempt.begin(store.assignments, db)
        attempt.record(store.assignments, db)

    comms.messaging.send("offline-answered", "#team", "Got it", answers=(sent.reference,))

    window = comms.views.message_notifications_for_references(AllOutcomes(), (sent.reference,))
    shown = {item.recipient: item for item in window.outcomes[(sent.seq, sent.message_id)]}
    assert set(shown) == {"online-unread", "offline-read", "offline-answered"}
    assert shown["online-unread"].label == "Sent"
    assert shown["offline-read"].state.is_consumed()
    assert shown["offline-answered"].label.startswith("Answered ")


# --- test_message_page_request.py ---

@pytest.fixture
def review_comms(tmp_path):
    comms = prepare_native_comms(wire(tmp_path))
    for name in ("sender", "recipient"):
        comms.registry.declare(NativeThread(name, frozenset({'review'}), Checkout(tmp_path)))
    return comms


@dataclass(frozen=True)
class ReviewScope(MessageDisplayScope):
    prefix: str
    index_targets = frozenset()

    @property
    def condition(self):
        return "substr({body},1,length(?))=?", (self.prefix, self.prefix)

    def includes(self, message):
        return message.body.startswith(self.prefix)


@pytest.mark.parametrize("traversal,first,has_older,has_newer", [
    (NewerTraversal(), 1, False, True), (LiveCursor(10).older(), 4, True, False),
])
def test_new_scope_preserves_sequence_progress_and_edges(
    review_comms, traversal, first, has_older, has_newer,
):
    comms = review_comms
    messages = [
        comms.messaging.send("sender", "recipient", body).message
        for body in ("noise", "review first", "review " + "x" * 3000,
                     "noise", "review last")
    ]
    # No consumer edit/roster entry: one declared scope is sufficient.
    request = MessagePageRequest(ReviewScope("review"), PageBounds(traversal, limit=1))
    indexed = request.read_opened(comms.bus.bus)
    assert len(indexed.messages) == 1
    assert indexed.messages[0] == messages[first]
    assert indexed.has_newer == has_newer
    assert indexed.has_older == has_older
    continuation = traversal.continuation(indexed)
    assert continuation is not None
    next_page = MessagePageRequest(
        request.scope, PageBounds(continuation, limit=1)
    ).read_opened(comms.bus.bus)
    assert next_page.messages == (messages[2],)
    assert next_page.has_older and next_page.has_newer


@pytest.mark.parametrize("conversation", ["dm", "channel"])
def test_dm_and_channel_pages_by_default_and_explicit_bounds(review_comms, conversation):
    comms = review_comms
    target = "recipient" if conversation == "dm" else "#review"
    sent = [comms.messaging.send("sender", target, f"{conversation} {n}").message for n in range(4)]

    def page(bounds=PageBounds()):
        if conversation == "dm":
            return comms.views.history_page(CommandTarget.named("recipient"), bounds, viewer=NamedViewer("sender"))
        return comms.views.history_page(CommandTarget.named("#review"), bounds)

    everything = page()
    assert everything.messages == tuple(sent) and not everything.has_older
    newest = page(PageBounds(limit=2))
    assert newest.messages == tuple(sent[2:]) and newest.has_older and not newest.has_newer
    older = page(PageBounds(LiveCursor(newest.oldest_seq).older(), 2))
    assert older.messages == tuple(sent[:2]) and older.has_newer and not older.has_older
    one = page(PageBounds(LiveCursor(sent[0].seq).newer(), limit=1))
    assert one.messages == (sent[1],) and one.has_older and one.has_newer


# --- test_message_text_size.py ---

@pytest.mark.parametrize("body", ["hello", "a\nb", "λ🙂", "e\u0301", "x" * 4096])
def test_text_size_is_derived_from_the_message_body(body):
    message = Message("sender", "target", body, InfoKind)
    assert message.text_size == len(body)
    changed = replace(message, body=body + "!")
    assert changed.text_size == len(body) + 1
    assert "text_size" not in FieldCodec.encode(message)


# --- test_notification_display_boundary.py ---

def test_notification_request_retains_viewer_source_and_full_operator_access(archived_readers: ArchivedReaders) -> None:
    fixture = archived_readers
    fixture.paint('self')
    fixture.paint('other')
    identity = fixture.selection('self').notification_identity
    other = fixture.selection('other').notification_identity
    operation = RecordedNotificationRead((fixture.message.reference,), fixture.source.key)
    request = ReadNotifications(str(fixture.live.root), operation, display=identity)
    another_viewer = replace(request, display=other)
    assert request != another_viewer
    assert len(frozenset((request, another_viewer))) == 2
    scoped = request.read(fixture.live)
    raw = fixture.notifications(AllOutcomes())
    assert scoped.outcomes == fixture.notifications(identity.outcome_viewer(fixture.live.registry)).outcomes
    assert scoped.read_marks == raw.read_marks
    assert {row.recipient_identity for rows in scoped.outcomes.values() for row in rows} == {
        row.recipient_identity for rows in raw.outcomes.values() for row in rows}
    assert {reader.name for rows in scoped.outcomes.values() for row in rows
            for reader in row.displayed_to} == {'other'}
    assert {reader.name for rows in another_viewer.read(fixture.live).outcomes.values() for row in rows
            for reader in row.displayed_to} == {'self'}
    # Anonymous/operator operations still expose the raw human evidence; display is UI envelope data.
    assert ReadNotifications(str(fixture.live.root), operation).read(fixture.live).outcomes == raw.outcomes
    fixture.live.registry.rename('self', 'renamed')
    renamed = fixture.selection('renamed').notification_identity
    # A rename retains the incarnation and must not manufacture a different view/cache identity.
    assert request == replace(request, display=renamed)
    assert replace(request, display=renamed).read(fixture.live).outcomes == scoped.outcomes


def test_same_viewer_in_a_foreign_source_is_a_distinct_notification_request(archived_readers: ArchivedReaders) -> None:
    fixture = archived_readers
    identity = fixture.selection('self').notification_identity
    live_page = fixture.live_page('self')
    assert not live_page.messages
    live_identity = live_page.selection.notification_identity
    assert identity.viewer == live_identity.viewer
    assert not identity.bus_identity.matches(live_identity.bus_identity)
    # Hold the rest of the captured fields fixed: source identity alone must distinguish cache keys.
    foreign = replace(identity, bus_identity=live_identity.bus_identity)
    operation = RecordedNotificationRead((fixture.message.reference,), fixture.source.key)
    request = ReadNotifications(str(fixture.live.root), operation, display=identity)
    another_source = replace(request, display=foreign)
    assert request != another_source
    assert len(frozenset((request, another_source))) == 2
    fixture.paint('self')
    raw = fixture.notifications(AllOutcomes())
    assert another_source.read(fixture.live).outcomes == raw.outcomes
    assert request.read(fixture.live).read_marks == raw.read_marks


