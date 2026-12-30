"""Consolidated messaging behavioral regression suite (18 modules, 39 tests)."""

import json
from dataclasses import replace
import pytest
from agent_comms.comms import wire
from agent_comms.messaging.bus import Bus, PublicRecord
from agent_comms.messaging.channel_targets import CommandTarget
from agent_comms.messaging.channels import ActivityView, AnyOfMatch, ParticipantsView, ViewPredicate
from agent_comms.messaging.display_order import LastActivityThreadSort, LastUserInputChannelSort
from agent_comms.messaging.message_page import PageBounds
from agent_comms.messaging.messages import InfoKind, Membership, Message
from agent_comms.messaging.page_traversal import LiveCursor
from python_introspect.nominal.field_codec import FieldCodec
from agent_comms.projects.checkouts import Checkout
from agent_comms.registry.catalog_document import CatalogDocument, ChannelPreferences
from agent_comms.registry.catalog_store import ChannelCatalog
from agent_comms.registry.threads import NativeThread
from bus_history import read_history
from test_private_human_ingress import _root
from agent_comms.errors import HumanSendRefusedError, UnregisteredThreadError
from agent_comms.messaging.channel_targets import (
    CommandTarget,
    ContentChange,
    IncarnationThreadTarget,
    NamedTarget,
)
from agent_comms.messaging.historical_views import DMDisplayHistory
from agent_comms.messaging.historical_wire import UnobservedConversation
from agent_comms.messaging.read_basis import NamedViewer
from agent_comms.registry.threads import ExternalThread, NativeThread
from bus_record_fixture import context_comms
from collections.abc import Iterator
from contextlib import contextmanager
from multiprocessing import Pipe
from multiprocessing.connection import Connection
from pathlib import Path
from agent_comms.comms import Comms
from agent_comms.coordination.database import CoordinationStore
from agent_comms.messaging.bus_publication import Delivered
from agent_comms.messaging.message_reference import MessageReference
from agent_comms.messaging.notification_evidence import RecipientLimit
from agent_comms.messaging.notification_progress import AnsweredResponse, UnansweredResponse
from agent_comms.messaging.notification_reads import LiveNotificationRead
from agent_comms.storage.file_observation import FileObservation, FileRevision
from agent_comms.ui_model.observation import (
    NotificationsObserved,
    ObserveNotifications,
    ReadNotifications,
    RevisionObserved,
)
from agent_comms.ui_model.observation_service import ObservationService
from observation_pass_fixture import watched_pass
from test_coordinated_runtime import tmp_path  # noqa: F401
from test_following_context_notifications import following_input, following_session
from test_notification_recipient_window import frozen_window  # noqa: F401
from agent_comms.messaging.frozen_recipient import FrozenRecipient
from agent_comms.messaging.message_notification import MessageNotification
from agent_comms.messaging.notification_progress import (
    AnsweredProgress, AnsweredResponse, CompletedProgress, ConsumedDelivery, ConsumingProgress,
    FailedProgress, HarnessConsumedProgress, HumanReadProgress, IgnoredProgress,
    InterruptedProgress, PassiveProgress, PendingProgress, QueuedProgress,
    SelectedConsumedProgress, SendingProgress, SentProgress, ShownToModelProgress,
    TakenProgress, UnrecordedProgress, WorkingTakenProgress,
)
from agent_comms.nominal.field_codec import MessageId, ThreadLookup
from agent_comms.messaging.mentions import ThreadMention
from agent_comms.messaging.messages import InfoKind, Message, MessageKind
from agent_comms.registry.thread_identity import UserThreadRole
import sqlite3
from agent_comms.messaging.read_basis import ReadCursor
from agent_comms.coordination.errors import PublicationActivationBlocked
from agent_comms.errors import RelationViolationError
from agent_comms.messaging.human_read_cut import HumanReadCut
from agent_comms.messaging.messages import InfoKind, Message
from agent_comms.messaging.notification_assignment import (
    NotificationAssignment,
    NotificationSelection,
)
from agent_comms.messaging.notification_evidence import AllOutcomes, OwnerOutcomes
from agent_comms.messaging.read_basis import ConversationCursor, ReadCursor
from agent_comms.messaging.read_ledger import (
    ReadDocument,
    ReadLedger,
)
from agent_comms.registry.registry_document import RegistrySnapshot
from agent_comms.registry.registry_provenance import RegistryProvenance
from agent_comms.registry.thread_identity import UnrecordedThreadIncarnation
from agent_comms.registry.registry_document import ThreadRows
from goal_owner_fixture import canonical_goal_wire
from agent_comms.messaging.routing import MessageRoute
from agent_comms.execution.input_key import BusInputKey
from agent_comms.execution.input_key import OwnedBusInputKey
from agent_comms.messaging.messages import ConversationRole, InfoKind, Message
from agent_comms.messaging.response_policy import ResponseEligibility, ResponsePolicy
from agent_comms.messaging.routing import ScheduledTurn
from agent_comms.nominal.field_codec import GoalId
from agent_comms.planning.goal_scope import OneGoal
from collections.abc import Callable, Iterator
from functools import partial
from agent_comms.messaging.audience_manifest import freeze_audience
from agent_comms.messaging.bus import Bus, PrivateRecord
from agent_comms.messaging.wake import OrdinaryControl, resolve_wake_cohort
from agent_comms.nominal.field_codec import ThreadLookup
from agent_comms.registry.thread_identity import (
    AgentThreadRole,
    UserThreadRole,
)
from agent_comms.messaging.page_traversal import OlderTraversal
from agent_comms.messaging.routing import DeliveryScope
from agent_comms.messaging.channels import ActivityView, AnyOfMatch, SavedView, ViewPredicate
from agent_comms.coordination.errors import DMScopeChanged
from agent_comms.messaging.read_ledger import ReadLedger
from conftest import installed_comms
from agent_comms.messaging.channels import (
    AllOfMatch,
    AnyOfMatch,
    ViewMatch,
    ViewPredicate,
)
from agent_comms.transport.tool_declaration import NativeRequestTools
from agent_comms.messaging.bus import Bus
from agent_comms.messaging.bus_publication import AgentOrigin
from agent_comms.registry.activity import Activity, ActivityState
from agent_comms.transport.tool_caller import ThreadCaller
from agent_comms.execution.session_file import RegistrySessionLocation
from agent_comms.ui_model.unread import ReplyUnread
from native_unread_fixture import completed_snapshot


# --- test_channel_retirement.py ---

def saved_catalog(root):

    document = CatalogDocument(
        tags=frozenset({"api", "ui"}),
        preferences={
            "#engineering": ChannelPreferences(
                created_at=17,
                pinned=True,
                order=LastActivityThreadSort,
                pinned_threads=frozenset({"a"}),
                parent="#ui",
            ),
            "#api": ChannelPreferences(created_at=17, parent="#engineering", any_mode=True),
            "#ui": ChannelPreferences(created_at=17),
        },
        saved_views={
            "engineering": ActivityView('engineering', ViewPredicate(AnyOfMatch, frozenset({'api', 'ui'})), 17, frozenset({'#engineering'}))
        },
        list_order=LastUserInputChannelSort,
    )
    ChannelCatalog(root / "catalog.json").replace(document)
    return FieldCodec.encode(document)


def test_saved_projection_preserves_preferences_history_and_has_no_writable_alias(tmp_path):
    Bus.install(Bus.path_in(tmp_path))
    comms = wire(tmp_path)
    for name, tags in (("a", {"api"}), ("b", {"ui"}), ("other", set())):
        comms.registry.declare(NativeThread(name, frozenset(tags), Checkout(tmp_path)))
    original = saved_catalog(tmp_path)
    rows = [
        Message("other", target, str(i), InfoKind, timestamp=i, seq=i)
        for i, target in enumerate(("#engineering", "#api", "#ui", "#engineering"), 1)
    ]
    for row in rows:
        comms.bus.bus.append(lambda seq, db: PublicRecord.from_message(replace(row, seq=seq)))
    before = comms.bus.bus.revision()
    catalog = comms.channels.catalog
    imported = catalog.read()
    assert json.loads(catalog.path.read_text()) == original  # read is not activation
    with comms.bus.opened_activity() as activity:
        pass
    projection = imported.require_channel("#engineering", activity)
    assert projection.view.original_targets == {"#engineering"}
    assert projection.pinned and projection.parent == "#ui"
    assert projection.created_at == 17 and imported.pinned_threads("#engineering") == {"a"}
    assert imported.require_channel("#api", activity).exact_bindings(True) and imported.require_channel("#api", activity).any_mode
    assert "#engineering" not in imported.targets_for(frozenset({"api"}))
    assert set(
        next(v.members for v in comms.views.channel_views() if v.channel.name == "#engineering")
    ) == {"a", "b"}
    tail = comms.views.channel_display_page("#engineering", bounds=PageBounds(limit=2))
    assert [m.seq for m in tail.messages] == [3, 4]
    older = comms.views.channel_display_page("#engineering", bounds=PageBounds(LiveCursor(3).older(), 2))
    assert [m.seq for m in older.messages] == [1, 2]
    assert [m.target for m in read_history(comms, "#engineering")] == [
        m.target for m in rows
    ]
    for send in (
        lambda: comms.messaging.send("other", "#engineering", "blocked").message.message_id,
        lambda: comms.messaging.send_user_message(
            CommandTarget.named('#engineering'), "blocked", worktree=Checkout(tmp_path)
        ),
    ):
        with pytest.raises(ValueError):
            send()
    assert comms.bus.bus.revision() == before
    assert catalog.read() == imported
    assert FieldCodec.decode(type(imported), json.loads(catalog.path.read_text())) == imported
    with pytest.raises(ValueError):
        comms.channels.delete_saved_view("engineering")
    with pytest.raises(ValueError):
        comms.channels.create_tag("engineering")
    comms.channels.set_channel_metadata("engineering", parent="#ui", archived=True)
    assert comms.bus.require_channel("#engineering").archived
    comms.channels.set_saved_view(
        replace(imported.saved_views["engineering"], original_targets=frozenset())
    )
    assert catalog.read().saved_views["engineering"].original_targets == {"#engineering"}
    assert comms.bus.bus.revision() == before


def test_private_initial_rejects_view_but_routes_exact_tags_and_membership(tmp_path):
    comms, _store, _identity, _lookups = _root(tmp_path)
    comms.channels.set_saved_view(
        ActivityView('team-view', ViewPredicate(AnyOfMatch, frozenset({'team'})))
    )
    before = comms.bus.bus.revision()
    with pytest.raises(ValueError):
        comms.messaging.send_user_message(CommandTarget.named('#team-view'), "blocked", worktree=Checkout(comms.root))
    assert comms.bus.bus.revision() == before
    comms.messaging.send_user_message(CommandTarget.named('#team'), "exact", worktree=Checkout(comms.root))
    comms.channels.update_tags("bob", remove=frozenset({"team"}))
    rows = read_history(comms, "#team")
    assert [row.body for row in rows if not isinstance(row.role, Membership)] == ["exact"]
    assert any(isinstance(row.role, Membership) for row in rows)
    assert not any(row.target == "#team-view" for row in rows)


def test_restoring_same_named_view_keeps_current_predicate_and_original_target_history(tmp_path):
    source_root = tmp_path / "source"
    source_root.mkdir()
    saved_catalog(source_root)
    source = ChannelCatalog(source_root / "catalog.json").read()
    Bus.install(Bus.path_in(tmp_path / "destination"))
    comms = wire(tmp_path / "destination")
    comms.channels.create_tag("api")
    current = ParticipantsView('engineering', ViewPredicate(AnyOfMatch, ('api',)), created_at=19)
    comms.channels.set_saved_view(current)
    with comms.bus.opened_activity() as activity:
        comms.channels.catalog.restore_missing(source, activity)
    restored = comms.channels.catalog.read().saved_views["engineering"]
    assert restored.predicate == current.predicate
    assert restored.created_at == 19
    assert restored.original_targets == {"#engineering"}


# --- test_named_target_contracts.py ---

@pytest.fixture
def named_target_journey(tmp_path):
    comms = context_comms(tmp_path)
    worktree = Checkout(tmp_path)
    comms.registry.declare(ExternalThread(
        "cli", frozenset({"team"}), worktree))
    viewer = comms.messaging.user_identity(worktree).name
    comms.messaging.send("cli", "Alice", "Agent direct message")
    comms.messaging.send("cli", viewer, "Human direct message")
    comms.messaging.send("cli", "#team", "Channel message")
    return comms


def test_named_targets_share_count_changes_and_human_read_contracts(named_target_journey):
    comms = named_target_journey
    worktree = comms.registry.require("cli").worktree
    direct: NamedTarget = CommandTarget.named("cli")
    channel: NamedTarget = CommandTarget.named("#team")
    for target in (direct, channel):
        assert comms.bus.pending_count("Alice", target) == 1

    snapshot = comms.registry.snapshot()
    catalog = comms.channels.catalog.read()
    activity = comms.bus.bus.activity_clocks()
    assert direct.changed_threads(snapshot.threads, snapshot, catalog, activity) == (ContentChange("cli"),)
    assert {change.name for change in channel.changed_threads(snapshot.threads, snapshot, catalog, activity)} == {
        "sender", "Alice", "Bob", "cli",
    }

    before = comms.views.viewer_snapshot(worktree)
    assert before.unread["cli"].count == 1
    assert before.channel_unread["#team"].count == 1
    comms.views.mark_user_view_read(direct.name, worktree=worktree)
    after_direct = comms.views.viewer_snapshot(worktree)
    assert after_direct.unread["cli"].count == 0
    assert after_direct.channel_unread["#team"].count == 1
    comms.views.mark_user_view_read(channel.name, worktree=worktree)
    after_channel = comms.views.viewer_snapshot(worktree)
    assert after_channel.unread["cli"].count == 0
    assert after_channel.channel_unread["#team"].count == 0
    for target in (direct, channel):
        assert comms.bus.pending_count("Alice", target) == 1


def test_retained_dm_target_follows_rename_through_send_page_and_revision(tmp_path):
    comms = context_comms(tmp_path)
    worktree = Checkout(tmp_path)
    target = IncarnationThreadTarget(comms.registry.require("Alice").incarnation)
    original = comms.messaging.send_user_message(target, "before rename", worktree=worktree)
    comms.registry.rename("Alice", "renamed")
    sent = comms.messaging.send_user_message(target, "after rename", worktree=worktree)
    assert sent.target == "renamed"
    delivery = comms.bus.bus.delivery(sent.seq)
    assert [(row.canonical_thread, row.recipient_lookup) for row in delivery.recipients] == [
        ("renamed", target.incarnation.require_recorded().lookup)]
    page = comms.views.dm_display_page(target, worktree=worktree)
    assert page.messages == (original, sent)
    assert page.selection.basis.peer_identity == target.incarnation
    generic_page = comms.views.history_page(target, viewer=NamedViewer(sent.sender))
    assert generic_page.messages == page.messages
    observed = DMDisplayHistory.revision(
        comms.views, target, UnobservedConversation(), worktree=worktree)
    assert observed.selection.peer == target.incarnation
    assert observed.selection.peer.name == "renamed"


@pytest.mark.parametrize("recreate", [False, True])
def test_retained_dm_refuses_a_removed_birth_at_every_selection_boundary(tmp_path, recreate):
    comms = context_comms(tmp_path)
    worktree = Checkout(tmp_path)
    target = IncarnationThreadTarget(comms.registry.require("Alice").incarnation)
    viewer = comms.messaging.user_identity(worktree)
    comms.registry.unregister("Alice")
    comms.registry.remove("Alice")
    if recreate:
        comms.registry.declare(NativeThread("Alice", frozenset({"team"}), worktree))
    before = comms.bus.bus.revision()
    with pytest.raises(HumanSendRefusedError):
        comms.messaging.send_user_message(target, "must not reach successor", worktree=worktree)
    assert comms.bus.bus.revision() == before
    with pytest.raises(UnregisteredThreadError):
        comms.views.dm_display_page(target, worktree=worktree)
    with pytest.raises(UnregisteredThreadError):
        DMDisplayHistory.revision(comms.views, target, UnobservedConversation(), worktree=worktree)
    with pytest.raises(UnregisteredThreadError):
        comms.views.history_page(target, viewer=NamedViewer(viewer.name))


# --- test_notification_observation_sources.py ---

@contextmanager
def observing_notifications(
    comms: Comms, references: tuple[MessageReference, ...],
) -> Iterator[tuple[ObservationService, Connection]]:
    client, server = Pipe()
    with client, server:
        service = ObservationService(comms, server)
        request = ReadNotifications(
            str(comms.root), LiveNotificationRead(references, limit=RecipientLimit(1)),
        )
        service.accept(ObserveNotifications(frozenset((request,))))
        try:
            yield service, client
        finally:
            service.retire()
            comms.views.transcript_reads.close()


async def notification_reply(service: ObservationService, client: Connection) -> NotificationsObserved:
    """Both real pipe frames must arrive; a missed wake fails without a blocking recv."""
    assert client.poll()
    revision: object = client.recv()
    assert isinstance(revision, RevisionObserved)
    assert client.poll()
    result: object = client.recv()
    assert isinstance(result, NotificationsObserved)
    assert result.revision == revision.revision
    assert not client.poll()
    # Finish this answered read only after draining its pipe. A subsequent
    # source wake must not still be finishing this read's generator.
    while service.stepping:
        await service.pass_once()
    return result


def coordinator_revision(comms: Comms) -> tuple[FileObservation, ...]:
    return tuple(FileRevision.capture(path)
                 for path in CoordinationStore.source_paths(comms.root))


async def test_open_notification_interest_refreshes_after_input_only_context(tmp_path: Path) -> None:
    async with following_session(tmp_path) as claim:
        case = following_input(claim, generation=2)
        case.start()
        proof = await case.verify()
        comms = claim.selected.comms
        with observing_notifications(comms, case.references) as (service, client):
            await watched_pass(service)
            before = await notification_reply(service, client)
            old, = before.outcomes[case.references[0].seq, case.references[0].message_id]
            assert not old.state.is_consumed() and old.answer == UnansweredResponse()
            coordinator = coordinator_revision(comms)

            case.acknowledge(proof)

            await watched_pass(service)
            after = await notification_reply(service, client)
            assert coordinator_revision(comms) == coordinator
            assert after.revision.bus_changes == before.revision.bus_changes
            assert after.revision.bus_seq == before.revision.bus_seq
            assert after.revision.registry == before.revision.registry
            assert after.revision.activity == before.revision.activity
            assert after.revision.notifications != before.revision.notifications
            current, = after.outcomes[case.references[0].seq, case.references[0].message_id]
            assert current.state.is_consumed() and current.state.at_ms == proof.committed_at_ms
            assert current.answer == UnansweredResponse()
            await watched_pass(service)
            assert not client.poll()


async def test_open_notification_interest_refreshes_after_reply_only_commit(
    frozen_window: tuple[Comms, Delivered],
) -> None:
    comms, source = frozen_window
    reference = source.reference
    with observing_notifications(comms, (reference,)) as (service, client):
        await watched_pass(service)
        before = await notification_reply(service, client)
        old, = before.outcomes[reference.seq, reference.message_id]
        assert old.answer == UnansweredResponse() and not old.state.is_consumed()
        coordinator = coordinator_revision(comms)

        response = comms.messaging.send(
            old.recipient_identity.canonical_thread, source.message.sender,
            "Independent answer", answers=(reference,),
        ).message

        await watched_pass(service)
        after = await notification_reply(service, client)
        assert coordinator_revision(comms) == coordinator
        assert after.revision.registry == before.revision.registry
        assert after.revision.activity == before.revision.activity
        assert after.revision.notifications != before.revision.notifications
        current, = after.outcomes[reference.seq, reference.message_id]
        assert current.answer == AnsweredResponse(response.reference, response.at_ms)
        assert not current.state.is_consumed()
        await watched_pass(service)
        assert not client.poll()


# --- test_notification_outcome_labels.py ---

LOOKUP = ThreadLookup('0' * 32)


AT = 1000


def notice(progress):
    return MessageNotification(FrozenRecipient(LOOKUP, 'fixture'), LOOKUP, progress)


@pytest.mark.parametrize('wrapper', [FailedProgress, InterruptedProgress, CompletedProgress, PassiveProgress])
@pytest.mark.parametrize('read', [False, True])
def test_attempt_label_preserves_original_context_entry(wrapper, read):
    proof = ShownToModelProgress(AT) if read else SentProgress(AT)
    notification = notice(wrapper(proof))
    assert notification.state.is_consumed() is read
    assert notification.state.proof is proof
    if read:
        original_read = notification.timed_state(ConsumedDelivery.label, AT)
        assert notification.label == f'{original_read} · {wrapper.label.lower()}'
    else:
        assert notification.label == wrapper.label
    assert notification.answer.detail_texts() == ()


def test_nested_outcomes_keep_one_read_clock_without_claiming_live_work():
    proof = ConsumingProgress(AT)
    notification = notice(FailedProgress(FailedProgress(InterruptedProgress(proof))))
    original_read = notification.timed_state(ConsumedDelivery.label, AT)
    assert notification.label == f'{original_read} · failed'
    assert notification.state.is_consumed()
    assert 'Answering' not in notification.label
    assert notification.state.proof.proof.proof is proof


def test_independent_answer_keeps_its_own_identity_and_time():
    notification = notice(FailedProgress(ShownToModelProgress(AT)))
    response = AnsweredResponse(MessageReference(123, MessageId('1' * 12)), 2000)
    answered = response.answered(notification)
    assert answered.answer is response
    assert answered.label == answered.timed_state('Answered', response.received_at_ms)
    assert answered.state.proof is notification.state
    assert answered.state.is_consumed()


def test_only_queued_and_pending_queued_progress_report_is_queued():
    queued = QueuedProgress(AT)
    sent = SentProgress(AT)
    response = AnsweredResponse(MessageReference(123, MessageId('1' * 12)), 2000)

    assert queued.is_queued()
    assert PendingProgress(queued).is_queued()

    for state in (
        UnrecordedProgress(),
        HumanReadProgress(),
        sent,
        SendingProgress(AT),
        ShownToModelProgress(AT),
        HarnessConsumedProgress(AT),
        SelectedConsumedProgress(AT),
        ConsumingProgress(AT),
        PendingProgress(sent),
        PassiveProgress(sent),
        PassiveProgress(queued),
        IgnoredProgress(queued),
        TakenProgress(queued),
        WorkingTakenProgress(queued),
        InterruptedProgress(queued),
        FailedProgress(queued),
        CompletedProgress(queued),
        AnsweredProgress(queued, response),
    ):
        assert not state.is_queued(), f"{type(state).__name__} must not report is_queued()"


def test_summary_counts_read_across_all_opened_statuses():
    response = AnsweredResponse(MessageReference(123, MessageId('1' * 12)), 2000)

    def peer(name: str, progress) -> MessageNotification:
        return MessageNotification(FrozenRecipient(LOOKUP, name), LOOKUP, progress)

    assert MessageNotification.summary(()) == "Sent"
    assert MessageNotification.summary((peer("a", UnrecordedProgress()),)) == "Sent"
    assert MessageNotification.summary((peer("a", HumanReadProgress()),)) == "1 read"

    # Six Not answering -> all six read and not answering.
    six_ignored = tuple(peer(f"p{i}", IgnoredProgress(UnrecordedProgress())) for i in range(6))
    assert MessageNotification.summary(six_ignored) == "6 read · 6 not answering"

    # One plain Read + five Not answering -> 6 read · 5 not answering.
    one_read_five_ignored = (
        peer("reader", HarnessConsumedProgress(AT)),
        *(peer(f"p{i}", IgnoredProgress(UnrecordedProgress())) for i in range(5)),
    )
    assert MessageNotification.summary(one_read_five_ignored) == "6 read · 5 not answering"

    # Mixed read, answering, answered (even without harness proof), not answering, and unread Sent.
    mixed = (
        peer("plain-read", HarnessConsumedProgress(AT)),
        peer("busy", ConsumingProgress(AT)),
        peer("replied", AnsweredProgress(UnrecordedProgress(), response)),
        peer("skip-1", IgnoredProgress(UnrecordedProgress())),
        peer("skip-2", IgnoredProgress(ShownToModelProgress(AT))),
        peer("skip-3", IgnoredProgress(SentProgress(AT))),
        peer("still-sent", PendingProgress(UnrecordedProgress())),
    )
    assert (
        MessageNotification.summary(mixed)
        == "6 read · 1 answering · 1 answered · 3 not answering"
    )

    # Failed after ConsumingProgress counts as read, never live answering, and keeps its failure prefix.
    failed = peer("crashed", FailedProgress(ConsumingProgress(AT)))
    failed_summary = MessageNotification.summary((failed,))
    assert "1 read" in failed_summary
    assert "answering" not in failed_summary
    assert "failed" in failed_summary

    # Queued stays visible beside read counts.
    queued_and_read = (
        peer("q", QueuedProgress(AT)),
        peer("r1", HarnessConsumedProgress(AT)),
        peer("r2", IgnoredProgress(UnrecordedProgress())),
    )
    q_summary = MessageNotification.summary(queued_and_read)
    assert q_summary.startswith("Queued ")
    assert q_summary.endswith(" · 2 read · 1 not answering")


# --- test_publication_snapshot_identity.py ---

def test_publication_snapshot_is_frozen_content_not_delivery_enrichment():
    original = Message("owner", "#team", "answer @sender", InfoKind, timestamp=42.0)
    delivered = replace(
        original,
        seq=31,
        sender_role=UserThreadRole,
        mentions=ThreadMention.find(original.body, lambda name: name),
    )
    assert delivered.publication_snapshot == original
    assert delivered.publication_snapshot.message_id == original.message_id
    assert delivered.seq == 31 and delivered.sender_role == UserThreadRole
    assert delivered.mentions  # Capture does not mutate or strip the durable source.
    for kind in MessageKind.members_with(MessageKind):
        if kind is not original.type:
            changed = replace(delivered, type=kind)
            assert changed.message_id == original.message_id
            assert changed.publication_snapshot != original
    assert replace(delivered, role=delivered.role.as_notice()).publication_snapshot != original


# --- test_read_cursor_plan.py ---

def test_the_unread_join_searches_cursors_by_target():
    db = sqlite3.connect(":memory:")
    db.execute('CREATE TABLE addressed (seq INTEGER PRIMARY KEY, sender TEXT NOT NULL, target TEXT NOT NULL) STRICT')
    plan = " ".join(row[3] for row in db.execute(
        f"EXPLAIN QUERY PLAN WITH {ReadCursor.sql('?')}, "
        "requests AS (SELECT 'viewer' AS actor,* FROM addressed), "
        f"{ReadCursor.joined_sql} SELECT count(*) FROM cursors WHERE {ReadCursor.unread_sql}",
        ("[]",),
    ))
    assert "(actor=? AND target=?)" in plan, plan


def test_unread_exceptions_materialize_once_and_filter_exact_sequences():
    db = sqlite3.connect(":memory:")
    db.execute('CREATE TABLE addressed (seq INTEGER PRIMARY KEY, sender TEXT NOT NULL, target TEXT NOT NULL) STRICT')
    db.executemany(
        "INSERT INTO addressed (seq, sender, target) VALUES (?, ?, ?)",
        [(1, "alice", "#comms"), (2, "bob", "#comms"), (3, "alice", "#comms"),
         (4, "alice", "viewer"), (5, "alice", "viewer"), (6, "bob", "viewer")],
    )
    cursors_json = (
        '[["viewer","#comms","",1,[3]],'
        '["viewer","viewer","alice",4,[5]]]'
    )
    plan = " ".join(row[3] for row in db.execute(
        f"EXPLAIN QUERY PLAN WITH {ReadCursor.sql('?')}, "
        "requests AS (SELECT 'viewer' AS actor,* FROM addressed), "
        f"{ReadCursor.joined_sql} SELECT seq FROM cursors WHERE {ReadCursor.unread_sql}",
        (cursors_json,),
    ))
    assert "MATERIALIZE cursor_exceptions" in plan, plan
    assert "CORRELATED LIST SUBQUERY" not in plan, plan
    unread = [row[0] for row in db.execute(
        f"WITH {ReadCursor.sql('?')}, "
        "requests AS (SELECT 'viewer' AS actor,* FROM addressed), "
        f"{ReadCursor.joined_sql} SELECT seq FROM cursors WHERE {ReadCursor.unread_sql} ORDER BY seq",
        (cursors_json,),
    )]
    assert unread == [2, 6]


# --- test_recipient_activity_index.py ---

def test_archived_duplicate_birth_keeps_names_without_selecting_an_arbitrary_owner(tmp_path):
    comms = wire(tmp_path / "bus")
    for name, birth in (("old", 1700.0), ("second", 1701.0)):
        comms.registry.declare(NativeThread(name, frozenset(), Checkout(tmp_path), created_at=birth))
    source = comms.registry.snapshot()
    with pytest.raises(RelationViolationError):
        RegistrySnapshot.capture(replace(comms.registry.store.read(), threads=ThreadRows.from_threads({
            **source.threads,
            "second": replace(source.threads["second"], created_at=1700.0),
        }))).lookup_names
    recorded = RegistryProvenance.capture(source)
    archived = replace(recorded, threads={
        **recorded.threads,
        "second": replace(recorded.threads["second"], created_at=1700.0),
    })
    lookup = source.threads["old"].incarnation.lookup
    ledger = ReadLedger(tmp_path / "archive-reads.json")
    message = Message('old', '#archive', 'seen', InfoKind, seq=7, timestamp=1700.0)
    conversation = ledger.conversation(message, archived)
    document = ReadDocument(messages={
        thread.incarnation: ReadCursor({conversation: ConversationCursor(exceptions=(7,))})
        for thread in archived.threads.values()
    })
    for name in ("old", "second"):
        assert ledger.historical_displayed_recipient(
            message, FrozenRecipient(lookup, name), archived, document=document
        ) == (archived.threads[name].incarnation,)
    assert ledger.historical_displayed_recipient(
        message, FrozenRecipient("wrong-lookup", "old"), archived, document=document
    ) == ()
    with pytest.raises(ValueError):
        replace(source.threads["second"], created_at=0.0)
    zero = replace(recorded.threads["second"], created_at=0.0)
    unrecorded = replace(recorded, threads={**recorded.threads, "second": zero})
    assert isinstance(unrecorded.threads["second"].incarnation, UnrecordedThreadIncarnation)


@pytest.mark.parametrize(("viewer_of", "seen"), [
    (lambda lookups: AllOutcomes(), {"peer-a", "peer-b"}),
    (lambda lookups: OwnerOutcomes(lookups["sender"]), {"peer-a", "peer-b"}),
    (lambda lookups: OwnerOutcomes(lookups["peer-a"]), {"peer-a"}),
])
def test_viewer_selects_the_outcomes_of_a_delivery_window(tmp_path, viewer_of, seen):
    comms = canonical_goal_wire(tmp_path / "bus")
    for name in ("sender", "peer-a", "peer-b"):
        comms.registry.declare(NativeThread(name, frozenset({"ci"}), Checkout(tmp_path)))
    sent = comms.messaging.send("sender", "#ci", "channel outcome").message
    original = comms.bus.bus.delivery(sent.seq)
    lookups = {name: thread.incarnation.lookup
               for name, thread in comms.registry.snapshot().threads.items()}
    viewer = viewer_of(lookups)
    window = MessageNotification.delivery_window(
        HumanReadCut(comms.root), comms.registry,
        NotificationAssignment.read(comms.root, NotificationSelection.of(viewer, (original,))),
    )
    assert {item.recipient for item in window.outcomes[(sent.seq, sent.message_id)]} == seen


def test_a_viewer_follows_frozen_lookups_through_rename_and_never_into_a_rebirth(tmp_path):
    comms = canonical_goal_wire(tmp_path / "bus")
    for name in ("sender", "peer-a", "peer-b"):
        comms.registry.declare(NativeThread(name, frozenset({"ci"}), Checkout(tmp_path)))
    sent = comms.messaging.send("sender", "#ci", "channel outcome").message
    original = comms.bus.bus.delivery(sent.seq)
    key = (sent.seq, sent.message_id)

    def seen_by(name: str) -> set[str]:
        viewer = OwnerOutcomes.of(comms.registry.require(name).incarnation)
        read = NotificationAssignment.read(comms.root, NotificationSelection.of(viewer, (original,)))
        assert read.selection.viewer == viewer
        window = MessageNotification.delivery_window(HumanReadCut(comms.root), comms.registry, read)
        return {item.recipient for item in window.outcomes[key]}

    assert seen_by("peer-a") == {"peer-a"}
    comms.registry.rename("peer-a", "renamed-a")
    assert seen_by("renamed-a") == {"peer-a"}
    comms.messaging.send("peer-b", "#ci", "answered before removal", answers=(sent.reference,))
    comms.registry.remove("peer-b")
    comms.registry.declare(NativeThread("peer-b", frozenset({"ci"}), Checkout(tmp_path)))
    assert seen_by("peer-b") == set()
    assert seen_by("sender") == {"peer-a", "peer-b"}


def test_a_public_root_without_a_coordinator_keeps_its_viewer_and_projects_visible_recipients(tmp_path):

    comms = wire(tmp_path / "bus")
    for name in ("sender", "peer-a", "peer-b"):
        comms.registry.declare(NativeThread(name, frozenset({"ci"}), Checkout(tmp_path)))
    sent = comms.messaging.send("sender", "#ci", "channel outcome").message
    original = comms.bus.bus.delivery(sent.seq)
    CoordinationStore.path_in(comms.root).unlink(missing_ok=True)
    viewer = OwnerOutcomes.of(comms.registry.require("peer-a").incarnation)
    read = NotificationAssignment.read(comms.root, NotificationSelection.of(viewer, (original,)))
    assert (read.sources, read.rows, read.consumption, read.selection.viewer) == ((original,), (), {}, viewer)
    window = MessageNotification.delivery_window(HumanReadCut(comms.root), comms.registry, read)
    assert {item.recipient for item in window.outcomes[(sent.seq, sent.message_id)]} == {"peer-a"}


def test_a_private_root_without_a_coordinator_still_refuses_notification_reads(private_comms):

    for name in ("sender", "peer-a"):
        private_comms.registry.declare(NativeThread(name, frozenset({"ci"}), Checkout(private_comms.root)))
    sent = private_comms.messaging.send("sender", "#ci", "channel outcome").message
    original = private_comms.bus.bus.delivery(sent.seq)
    CoordinationStore.path_in(private_comms.root).unlink()
    with pytest.raises(PublicationActivationBlocked):
        NotificationAssignment.read(private_comms.root, NotificationSelection.of(AllOutcomes(), (original,)))


# --- test_reply_routing.py ---

def test_incoming_route_distinguishes_channel_and_direct_delivery():
    assert MessageRoute("user", ("#experiment",)).incoming_scope == "#experiment"
    assert MessageRoute("user", ("worker",)).incoming_scope == "direct message"


# --- test_response_policy.py ---

def test_golden_policy_names():
    assert ResponsePolicy.names() == ("direct", "collective", "triage", "mentioned", "informational")


def test_new_policy_drives_eligibility_guidance_and_batching(tmp_path, thread_registration):
    class ReviewPolicy(ResponsePolicy):
        starts_turn = True
        separate_turn = True

        @staticmethod
        def selected(audience):
            return tuple(name for name in audience if name.startswith("reviewer"))

        def recipients(self, message, audience, *, aliases=None):
            return self.selected(audience)

        def guidance(self, message, *, aliases=None):
            return "review; only reviewers respond"

    try:
        policy = ReviewPolicy()

        class ReviewRole(ConversationRole):
            def response_policy(self, message):
                return policy

        message = Message("sender", "#review", "inspect", InfoKind, seq=17, role=ReviewRole())
        assert ResponseEligibility(policy, ("reviewer1",)).policy is policy
        assert message.response_eligibility(("reader", "reviewer1")).recipients == ("reviewer1",)
        assert message.role.response_policy(message).starts_turn and message.role.response_policy(message).starts_turn_for(message, "reviewer1")
        assert not message.role.response_policy(message).starts_turn_for(message, "reader")
        turn = ScheduledTurn.incoming(message)
        assert "review; only reviewers respond" in turn.prompt
        assert ScheduledTurn.take_batch([turn, turn]) == ([turn], [turn])
        owner = NativeThread("reviewer", frozenset(), Checkout(tmp_path))
        assert message.bus_key(owner) == OwnedBusInputKey(message.seq, float(owner.created_at))

    finally:
        ReviewPolicy.withdraw()


def test_autonomous_turns_keep_message_batches_and_delivery_keys_separate(tmp_path, thread_registration):
    goal_id = GoalId.mint()

    goal = ScheduledTurn("Continue the goal", goal_id=OneGoal(goal_id))
    resume = ScheduledTurn.resuming_in_project(Checkout(tmp_path))
    first = ScheduledTurn.incoming(Message("peer", "#team", "first", InfoKind, seq=1))
    second = ScheduledTurn.incoming(Message("peer", "#team", "second", InfoKind, seq=2))
    direct = ScheduledTurn.incoming(Message("peer", "owner", "direct", InfoKind, seq=3))

    assert goal.autonomous_goal and not resume.autonomous_goal
    assert ScheduledTurn.take_batch([goal, resume, first]) == ([goal, resume], [first])
    assert ScheduledTurn.take_batch([first, second, goal]) == ([first, second], [goal])
    assert ScheduledTurn.take_batch([direct, direct]) == ([direct], [direct])

    owner = NativeThread("owner", frozenset(), Checkout(tmp_path))
    assert goal.origin.messages() == ()
    assert goal.origin.bus_keys(owner) == ()
    assert first.origin.messages() == (first.origin,)
    assert first.origin.bus_keys(owner) == (OwnedBusInputKey(first.origin.seq, float(owner.created_at)),)
    assert direct.origin.bus_keys(owner) == (BusInputKey(direct.origin.seq),)


# --- test_route_counts.py ---

class NoPythonCallbacks(sqlite3.Connection):
    def create_function(
        self, name: str, narg: int, func: Callable[..., object] | None, *,
        deterministic: bool = False,
    ) -> None:
        raise AssertionError(f"Unread counting registered a Python callback: {name}")


def test_pending_counts_need_no_python_callback(
    comms: Comms, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    comms.channels.create_tag("comms")
    names = tuple(f"actor-{index}" for index in range(500))
    # The declared roles' own rules: a user counts from its boundary, an agent only once
    # delivery was recorded. A test-only role would join ThreadRole in every process that
    # imports this file and change the bus schema that process writes.
    human = names[0]
    roles = (UserThreadRole,) + (AgentThreadRole,) * (len(names) - 1)
    for index, (name, role) in enumerate(zip(names, roles, strict=True)):
        comms.registry.declare(NativeThread(
            name, frozenset({"comms"}), Checkout(tmp_path / name),
            created_at=10000.0 + index,
            role=role))
    comms.registry.declare(NativeThread("old-sender", frozenset({"comms"}), Checkout(tmp_path / "sender"),
                                  created_at=20000.0, role=UserThreadRole))
    with comms.registry.store.editing() as edit:
        edit.document.rename("old-sender", "sender")
        edit.commit()
    snapshot = comms.registry.snapshot()
    sender = snapshot.require("sender").incarnation.require_recorded()
    retired = ThreadLookup("f" * 32)
    assert retired != sender.lookup
    assert snapshot.unread_since(names[1], 30000.0, False) is None
    recipients = {name: snapshot.require(name).incarnation.require_recorded().lookup
                  for name in names}
    expected = dict.fromkeys(names, 0)

    def history() -> Iterator[PrivateRecord]:
        for seq in range(1, 20001):
            recipient = names[(seq - 1) % len(names)]
            current = seq % 10 != 0
            recent = seq % 17 != 0
            message = Message(
                "old-sender" if seq % 2 else "sender", "#comms", f"retained {seq}", InfoKind,
                seq=seq, timestamp=30000.0 if recent else 9999.0,
            )
            if current and recent:
                expected[human] += 1
                if recipient != human:
                    expected[recipient] += 1
            audience = freeze_audience(
                message, (FrozenRecipient(recipients[recipient], recipient),), "c" * 64,
                sender_lookup=sender.lookup if current else retired, sender_name=message.sender,
            )
            yield PrivateRecord.from_message(
                audience, decisions=resolve_wake_cohort(audience, control=OrdinaryControl),
                control=OrdinaryControl.declared_name,
            )

    Bus.install(Bus.path_in(comms.root), history=history())
    assert comms.bus.bus.revision() == 20000
    monkeypatch.setattr(sqlite3, "connect", partial(sqlite3.connect, factory=NoPythonCallbacks))
    assert comms.bus.pending_counts_all((*names, sender.name)) == {**expected, sender.name: 0}


# --- test_route_current_sources.py ---

@pytest.mark.parametrize('rebound', [False, True])
def test_discovery_ignores_retired_source_history(tmp_path, rebound, comms):
    c = comms
    c.registry.declare(NativeThread('sender', frozenset(), Checkout(tmp_path)))
    viewer = c.messaging.user_identity(Checkout(tmp_path)).name
    original = c.messaging.send('sender', viewer, 'current source').message

    def measured():
        with c.bus.snapshot(viewer=NamedViewer(viewer)) as (basis, source):
            scope = DeliveryScope.capture(viewer, basis.registry, basis.catalog)
            with source.observing() as db:
                steps = []
                db.set_progress_handler(lambda: steps.append(1) and 0, 1)
                try:
                    assert source.unseen_counts(
                        basis.registry, {viewer: scope}, {viewer: basis.seen(source)},
                    ) == {viewer: {'sender': 1}}
                    listed = [r.seq for r in source.unseen_deliveries(
                        basis.registry, scope, basis.seen(source), traversal=OlderTraversal())]
                    assert listed == [original.seq]
                finally:
                    db.set_progress_handler(None, 0)
                return len(steps)

    initial = measured()
    for phase in range(2):
        for number in range(32):
            name = 'sender' if rebound else f'past-{phase}-{number}'
            if rebound:
                c.registry.unregister(name)
                c.registry.remove(name)
            c.registry.declare(NativeThread(name, frozenset(), Checkout(tmp_path)))
            published = c.messaging.send(name, viewer, 'current source').message
            if rebound:
                original = published
            else:
                c.registry.unregister(name)
                c.registry.remove(name)
        assert measured() <= initial + 32


# --- test_s4_ownership.py ---

def test_wire_formats_derive_field_names_optional_values_and_sorted_tags():
    view = ActivityView('work', ViewPredicate(AnyOfMatch, ('a', 'z')), created_at=7.0)
    expected = {
        "name": "work",
        "kind": "activity",
        "predicate": {"match": "any_of", "tags": ["a", "z"]},
        "created_at": 7.0,
        "original_targets": [],
    }
    assert FieldCodec.encode(view) == expected
    assert FieldCodec.decode(SavedView, expected) == view
    message = Message("sender", "peer", "body", InfoKind, timestamp=7.0, seq=1)
    assert message.to_wire() == {
        "from": "sender",
        "to": "peer",
        "text": "body",
        "type": "info",
        "ts": 7.0,
        "seq": 1,
        "sender_role": "agent",
        "id": message.message_id,
    }
    assert Message.from_wire(message.to_wire()) == message


# --- test_s4_read_characterization.py ---

def test_replaced_human_incarnation_rejects_painted_proof_and_prior_reads(tmp_path):
    comms = installed_comms(tmp_path)
    comms.registry.declare(NativeThread('worker', frozenset({'team'}), Checkout(tmp_path)))
    viewer = comms.messaging.user_identity(Checkout(tmp_path)).name
    message = comms.messaging.send("worker", "#team", "painted").message

    def read() -> bool:
        snapshot = comms.registry.snapshot()
        return message.seq in comms.bus.reads.cursor(viewer, snapshot).for_conversation(
            ReadLedger.conversation(message, snapshot))

    def page():
        return comms.views.channel_display_page("#team", viewer=NamedViewer(viewer))

    painted = page()
    comms.views.mark_page_read(painted, worktree=Checkout(tmp_path))
    assert read()
    original = comms.registry.require(viewer)
    comms.registry.unregister(viewer)
    comms.registry.remove(viewer)
    comms.registry.register(replace(original, created_at=original.created_at + 1))
    assert not read()
    with pytest.raises(DMScopeChanged):
        comms.views.mark_page_read(painted, worktree=Checkout(tmp_path))
    comms.views.mark_page_read(page(), worktree=Checkout(tmp_path))
    assert read()


# --- test_saved_view_boundary.py ---

@pytest.mark.parametrize(
    "required,observed,any_of,all_of",
    [
        ({"api", "ui"}, {"api"}, True, False),
        ({"api", "ui"}, {"api", "ui", "docs"}, True, True),
        ({"api", "ui"}, {"docs"}, False, False),
        ({"api"}, set(), False, False),
    ],
)
def test_predicate_relation_owns_matching(required, observed, any_of, all_of):
    assert ViewPredicate(AnyOfMatch, frozenset(required)).matches(frozenset(observed)) is any_of
    assert ViewPredicate(AllOfMatch, frozenset(required)).matches(frozenset(observed)) is all_of


def test_match_declarations_own_names_and_tool_choices():
    declaration = next(tool for tool in NativeRequestTools.catalog if tool["name"] == "comms_set_view")
    assert declaration["parameters"]["properties"]["match"]["enum"] == list(ViewMatch.names()) == [
        "any_of", "all_of"]


@pytest.mark.parametrize(
    "predicate",
    [
        {"match": "unknown", "tags": ["api"]},
        {"match": "any_of", "tags": []},
        {"match": "any_of", "tags": "api"},
        {"match": "any_of", "tags": [True]},
        {"match": "any_of", "tags": ["api"], "expression": "ignored?"},
    ],
)
def test_invalid_filters_fail_at_codec_boundary(predicate):
    with pytest.raises((TypeError, ValueError)):
        FieldCodec.decode(ViewPredicate, predicate)


# --- test_sidebar_read_keys.py ---

def test_empty_native_registration_has_no_changed_paths():
    with Bus.register_sources() as watcher:
        assert watcher.changed_paths() == frozenset()


# --- test_thread_order.py ---

def test_sort_metadata_survives_selection_heartbeat_and_rename(tmp_path):
    comms = installed_comms(tmp_path)
    comms.registry.declare(NativeThread(name='alpha', tags=frozenset(), worktree=Checkout(tmp_path), created_at=100))
    comms.registry.declare(NativeThread(name='beta', tags=frozenset(), worktree=Checkout(tmp_path), created_at=200))
    comms.agents.activity.emit(Activity(thread="alpha", state=ActivityState.WORKING, timestamp=300))
    from agent_comms.messaging.initial_origin import HumanOrigin
    from agent_comms.registry.thread_identity import UserThreadRole
    human = comms.messaging.user_identity(Checkout(tmp_path))
    comms.bus.publisher.publish_ordinary(
        Message(
            sender=human.name, target="alpha", body="to alpha", type=InfoKind, timestamp=400, sender_role=UserThreadRole
        ), destination=CommandTarget.named("alpha"), origin=HumanOrigin.of(human)
    )
    comms.bus.publisher.publish_ordinary(
        Message(
            sender=human.name, target="beta", body="to beta", type=InfoKind, timestamp=500, sender_role=UserThreadRole
        ), destination=CommandTarget.named("beta"), origin=HumanOrigin.of(human)
    )
    with comms.bus.opened_activity() as clocks:
        assert {k: v for k, v in comms.views.last_sent_timestamps(clocks.sent.items(), registry=comms.registry.snapshot()).items() if k in {"alpha", "beta"}} == {"alpha": 400, "beta": 500}
    comms.owners.acquire_thread("alpha")
    comms.threads.heartbeat("alpha")
    comms.registry.declare(NativeThread(name='alpha', tags=frozenset(), worktree=Checkout(tmp_path)))
    people = {person.thread.name: person.to_wire() for person in comms.views.presence()}
    assert people["alpha"]["created_at"] == 100
    assert people["alpha"]["last_activity"] == 300
    assert people["beta"]["last_activity"] == 0
    assert comms.agents.activity_of("alpha", snapshot=comms.registry.snapshot()).timestamp == 300
    comms.threads.rename_self("renamed", caller=ThreadCaller("alpha"))
    assert comms.registry.require("renamed").created_at == 100
    with comms.bus.opened_activity() as clocks:
        assert {k: v for k, v in comms.views.last_sent_timestamps(clocks.sent.items(), registry=comms.registry.snapshot()).items() if k in {"renamed", "beta"}} == {"renamed": 400, "beta": 500}
    assert wire(tmp_path).registry.require("alpha").created_at == 100


# --- test_threads_scaling.py ---

def test_rename_alias_and_real_thread_named_broadcast_match_existing_scope(wired):
    wired.registry.declare(NativeThread(
        name="broadcast", tags=frozenset(), worktree=Checkout(wired.root / "broadcast")))
    wired.messaging.send("PR111", "broadcast", "direct message to the named thread")
    wired.messaging.send("fixer", "broadcast", "second sender")
    wired.messaging.send("PR111", "fixer", "old direct")
    wired.registry.rename("PR111", "renamed")

    def consistent():
        selected = wired.registry.all_threads()
        expected = {name: wired.bus.pending_count(name) for name in selected}
        assert {row.thread.name: row.pending.value for row in wired.views.list_threads()} == expected

    consistent()
    shown = wired.bus.inbox("broadcast", CommandTarget.named("PR111")).page.messages
    wired.bus.mark_read_through("broadcast", shown[-1].seq, target=CommandTarget.named("PR111"))
    consistent()


def test_the_thread_list_is_the_default_roster_not_every_archived_inbox(wired):
    """An archived thread has its own readers. Listing every one counted thousands of retired
    inboxes on each call: 2,872 of 2,910 rows on the live bus on 2026-11-04."""
    wired.registry.declare(NativeThread(
        name="retired", tags=frozenset(), worktree=Checkout(wired.root / "retired")))
    wired.messaging.send("PR111", "retired", "a message it will never read")
    wired.registry.archive("retired")

    user = wired.registry.claim_user(Checkout(wired.root / "user"))

    listed = {row.thread.name for row in wired.views.list_threads()}

    assert "retired" not in listed
    assert {"PR111", user.name} <= listed, "the roster lists the human, who never executes a turn"


# --- test_user_view_mark_read.py ---

def answer(path, text):
    with path.open("a") as output:
        output.write(
            json.dumps({"type": "message", "timestamp": "2026-09-20T00:00:01Z", "message": {"role": "assistant", "content": [{"type": "text", "text": text}]}})
            + "\n"
        )


def test_mark_read_clears_thread_dm_and_channel_views_without_agent_delivery(tmp_path):
    comms = installed_comms(tmp_path)
    here = Checkout(tmp_path)
    source = tmp_path / "sender.jsonl"
    source.touch()
    answer(source, "Saved reply")
    comms.registry.declare(NativeThread('sender', frozenset({'ci'}), here, session_file=RegistrySessionLocation.from_path(str(source), comms.root)))
    comms.registry.declare(NativeThread('receiver', frozenset({'ci'}), here))
    viewer = comms.messaging.user_identity(here).name
    comms.messaging.send("sender", "receiver", "Agent inbox remains unread")
    comms.messaging.send("sender", viewer, "Human DM")
    comms.messaging.send("sender", "#ci", "Channel message")

    before = completed_snapshot(comms, here)
    assert before.thread_unread["sender"] == ReplyUnread(1)
    assert before.unread["sender"].count == 1
    assert before.channel_unread["#ci"].count == 1
    assert comms.bus.pending_count("receiver", CommandTarget.named("sender")) == 1
    assert comms.bus.pending_count("receiver", CommandTarget.named("#ci")) == 1

    comms.views.mark_user_view_read("sender", worktree=here)
    after_dm = wire(tmp_path).views.viewer_snapshot(here)
    assert after_dm.thread_unread["sender"] == ReplyUnread(0)
    assert after_dm.unread["sender"].count == 0
    assert after_dm.channel_unread["#ci"].count == 1
    assert comms.bus.pending_count("receiver", CommandTarget.named("sender")) == 1

    comms.views.mark_user_view_read("#ci", worktree=here)
    assert comms.views.viewer_snapshot(here).channel_unread["#ci"].count == 0
    assert comms.bus.pending_count("receiver", CommandTarget.named("#ci")) == 1

    comms.messaging.send("sender", "#ci", "One more channel message")
    assert comms.views.viewer_snapshot(here).channel_unread["#any"].count > 0
    comms.views.mark_user_view_read("#any", worktree=here)
    assert comms.views.viewer_snapshot(here).channel_unread["#any"].count == 0
    assert comms.views.viewer_snapshot(here).channel_unread["#ci"].count == 0
    assert comms.bus.pending_count("receiver", CommandTarget.named("#ci")) == 2

    comms.messaging.send("receiver", viewer, "Human DM from a peer with no transcript")
    assert comms.views.viewer_snapshot(here).unread["receiver"].count == 1
    comms.views.mark_user_view_read("receiver", worktree=here)
    assert comms.views.viewer_snapshot(here).unread["receiver"].count == 0

    answer(source, "New reply after manual read")
    assert completed_snapshot(comms, here).thread_unread["sender"] == ReplyUnread(1)
    with pytest.raises(ValueError):
        comms.views.mark_user_view_read("missing", worktree=here)


def test_sessionless_cli_painted_tail_and_explicit_inbox_read_share_bus_marks(tmp_path):
    comms = installed_comms(tmp_path)
    here = Checkout(tmp_path)
    comms.registry.declare(ExternalThread(
        'cli', frozenset(), here))
    viewer = comms.messaging.user_identity(here).name
    comms.messaging.send('cli', viewer, 'Painted CLI reply')
    assert comms.bus.pending_count(viewer, CommandTarget.named('cli')) == 1
    comms.views.mark_thread_view_read('cli', worktree=here,
        through=comms.transcripts.transcript_checkpoint('cli'))
    assert comms.bus.pending_count(viewer, CommandTarget.named('cli')) == 0
    comms.messaging.send('cli', viewer, 'Explicitly marked CLI reply')
    assert comms.bus.pending_count(viewer, CommandTarget.named('cli')) == 1
    comms.views.mark_user_view_read('cli', worktree=here)
    assert comms.bus.pending_count(viewer, CommandTarget.named('cli')) == 0


def bytes_read() -> int:
    """Bytes this process has asked the kernel to read so far."""
    with open("/proc/self/io") as counters:
        return int(next(line for line in counters if line.startswith("rchar:")).split()[1])


def test_mark_read_reads_the_marked_messages_not_the_whole_log(tmp_path):
    comms = installed_comms(tmp_path)
    here = Checkout(tmp_path)
    comms.registry.declare(NativeThread('sender', frozenset({'ci'}), here))
    comms.registry.declare(NativeThread('archivist', frozenset({'bulk'}), here))
    viewer = comms.messaging.user_identity(here).name
    for _ in range(20):
        comms.messaging.send("archivist", "#bulk", "x" * 200_000)
    comms.messaging.send("sender", viewer, "Human DM")
    comms.messaging.send("sender", "#ci", "Channel message")
    # An open UI has already counted unread messages and shown a page.
    comms.views.viewer_snapshot(here)
    comms.views.presentation.channel_page("#ci", viewer=NamedViewer(viewer))
    comms.messaging.send("sender", viewer, "Later human DM")
    comms.messaging.send("sender", "#ci", "Later channel message")
    bus = comms.bus.bus
    # The log is the bus file and its WAL: recent writes live in the WAL until a checkpoint.
    log_size = sum(path.stat().st_size for path in (bus.path, type(bus).wal_path(bus.path))
                   if path.exists())
    assert log_size > 4_000_000

    for target in ("sender", "#ci"):
        before = bytes_read()
        comms.views.mark_user_view_read(target, worktree=here)
        assert bytes_read() - before < log_size // 4, target

    after = comms.views.viewer_snapshot(here)
    assert after.unread["sender"].count == 0
    assert after.channel_unread["#ci"].count == 0
    assert after.channel_unread["#bulk"].count == 20


