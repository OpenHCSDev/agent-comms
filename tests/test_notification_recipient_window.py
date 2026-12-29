"""Bound real frozen recipient acquisition before assignment/harness/reply decoding.

No model, provider, product monkeypatch or hand-edited coordination row is used.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from agent_comms.cli_bridges.claude import ClaudeBridge
from agent_comms.cli_bridges.delivery_outcome import PersistedOutcome
from agent_comms.comms import Comms
from agent_comms.coordination.coordinator import Coordination
from agent_comms.coordination.tables.harness_deliveries import HarnessDelivery
from agent_comms.execution.input_disposition import InputDispositions
from agent_comms.messaging.bus import Bus
from agent_comms.messaging.bus_publication import Delivered
from agent_comms.messaging.human_read_cut import HumanReadCut
from agent_comms.messaging.message_notification import MessageNotification
from agent_comms.messaging.notification_assignment import (
    AssignmentSource,
    NotificationAssignment,
    NotificationAssignmentBatch,
    NotificationSelection,
)
from agent_comms.messaging.notification_evidence import (
    AfterRecipient,
    AllOutcomes,
    OwnerOutcomes,
    RecipientLimit,
)
from agent_comms.messaging.notification_progress import AnsweredResponse
from agent_comms.messaging.notification_reads import LiveNotificationRead
from agent_comms.messaging.read_ledger import ReadLedger
from agent_comms.projects.checkouts import Checkout
from agent_comms.registry.threads import NativeThread
from agent_comms.ui_model.observation import ReadNotifications
from conftest import accept_initial, publish_initial
from test_coordinated_runtime import _root, tmp_path  # noqa: F401


@pytest.fixture
def frozen_window(tmp_path: Path) -> tuple[Comms, Delivered]:
    root, root_id, comms, _initial, people = _root(tmp_path)
    for index in range(14):
        comms.registry.declare(NativeThread(
            f"window-{index}", frozenset({"team"}), Checkout(tmp_path),
            process_identity=people[1].process_identity))
    message = publish_initial(comms, "sender", "#team", "A frozen recipient window")
    source = comms.bus.bus.delivery(message.seq)
    with Coordination(root / "coordination.sqlite3") as store:
        for recipient in source.recipients:
            store.participants.register(recipient.recipient_lookup, committed=True)
        accept_initial(comms.bus, root_id, message.seq, store)
    return comms, source


def record_attempt(comms: Comms, source: Delivered, recipient_position: int) -> None:
    recipient = source.recipients[recipient_position]
    delivery = HarnessDelivery(ClaudeBridge, recipient.recipient_lookup,
                               source.message.message_id, source.message.seq, PersistedOutcome)
    with Coordination(comms.root / "coordination.sqlite3") as store:
        with store.session.writing() as connection:
            assert delivery.begin(store.assignments, connection)


def test_acquired_rows_and_proofs_are_exact_bounded_subset_without_rewriting_original(
    frozen_window: tuple[Comms, Delivered],
) -> None:
    comms, source = frozen_window
    frozen = source.recipients
    before_reads = ReadLedger.at(comms.root).read()
    before_wire = comms.bus.bus.revision()
    viewer = AllOutcomes()
    full = NotificationAssignment.read(comms.root, NotificationSelection.of(viewer, (source,)))
    selection = NotificationSelection.of(viewer, (source,), limit=RecipientLimit(3))
    bounded = NotificationAssignment.read(comms.root, selection)
    selected = {recipient.recipient_lookup for recipient in selection.pages[0].recipients}
    assert len(full.rows) == len(frozen) > len(bounded.rows) == 3
    assert {row.recipient_lookup for row, _activity in bounded.rows} == selected
    assert bounded.sources[0] is source
    assert source.recipients is frozen
    full_window = MessageNotification.delivery_window(HumanReadCut(comms.root), comms.registry, full)
    bounded_window = MessageNotification.delivery_window(HumanReadCut(comms.root), comms.registry, bounded)
    key = source.message.seq, source.message.message_id
    assert bounded_window.outcomes[key] == tuple(
        row for row in full_window.outcomes[key] if row.recipient_identity.recipient_lookup in selected)
    assert bounded_window.remaining(source.message.reference) == len(frozen) - 3
    assert ReadLedger.at(comms.root).read() == before_reads
    assert comms.bus.bus.revision() == before_wire


def test_retained_cut_ignores_other_recipient_change_but_observes_its_own_proof(
    frozen_window: tuple[Comms, Delivered],
) -> None:
    comms, source = frozen_window
    selection = NotificationSelection.of(AllOutcomes(), (source,), limit=RecipientLimit(3))
    before = NotificationAssignment.read(comms.root, selection)
    record_attempt(comms, source, len(source.recipients) - 1)
    assert NotificationAssignment.changed((before,), AssignmentSource(comms.root)) == ()
    record_attempt(comms, source, 0)
    assert NotificationAssignment.changed((before,), AssignmentSource(comms.root)) == (before,)
    changed = NotificationAssignment.read(comms.root, selection)
    assert tuple(changed.consumption) == ((source.recipients[0].recipient_lookup, source.reference),)


def test_one_source_batch_preserves_two_exact_recipient_cuts(
    frozen_window: tuple[Comms, Delivered], monkeypatch: pytest.MonkeyPatch,
) -> None:
    comms, source = frozen_window
    first = NotificationSelection.of(AllOutcomes(), (source,), limit=RecipientLimit(3))
    second = NotificationSelection.of(
        AllOutcomes(), (source,),
        after=AfterRecipient(first.pages[0].recipients[-1]), limit=RecipientLimit(3),
    )
    sender_view = NotificationSelection.of(
        OwnerOutcomes(source.sender_lookup), (source,), limit=RecipientLimit(3),
    )
    first_recipient = first.pages[0].recipients[0]
    second_recipient = second.pages[0].recipients[0]
    comms.messaging.send(
        first_recipient.canonical_thread,
        source.message.sender,
        "first cut answer",
        answers=(source.message.reference,),
    )
    comms.messaging.send(
        second_recipient.canonical_thread,
        source.message.sender,
        "second cut answer",
        answers=(source.message.reference,),
    )
    selections = (first, second, sender_view)
    expected = tuple(NotificationAssignment.read(comms.root, selection)
                     for selection in selections)
    AssignmentSource._held.pop(comms.root, None)
    calls = {"batch": 0, "replies": 0, "inputs": 0}
    input_batches = []

    batch_capture = NotificationAssignmentBatch.capture.__func__
    reply_read = Bus.recipient_replies
    input_read = InputDispositions.read

    def capture(cls, *args, **kwargs):
        calls["batch"] += 1
        return batch_capture(cls, *args, **kwargs)

    def replies(self, *args, **kwargs):
        calls["replies"] += 1
        return reply_read(self, *args, **kwargs)

    def inputs(self, *args, **kwargs):
        calls["inputs"] += 1
        input_batches.append(args[0])
        return input_read(self, *args, **kwargs)

    monkeypatch.setattr(NotificationAssignmentBatch, "capture", classmethod(capture))
    monkeypatch.setattr(Bus, "recipient_replies", replies)
    monkeypatch.setattr(InputDispositions, "read", inputs)
    held = AssignmentSource(comms.root).prepare(selections)

    assert tuple(held.reads[selection] for selection in selections) == expected
    assert len(input_batches[0]) == 6 < sum(len(selection.keys) for selection in selections)
    assert tuple(held.reads[first].responses) == (
        (first_recipient.recipient_lookup, source.message.reference),
    )
    assert held.reads[sender_view].responses == held.reads[first].responses
    assert tuple(held.reads[second].responses) == (
        (second_recipient.recipient_lookup, source.message.reference),
    )
    assert calls == {"batch": 1, "replies": 1, "inputs": 1}


def test_presence_heartbeat_keeps_assignment_cut_but_declaration_edit_invalidates(
    frozen_window: tuple[Comms, Delivered], monkeypatch: pytest.MonkeyPatch,
) -> None:
    comms, source = frozen_window
    selection = NotificationSelection.of(AllOutcomes(), (source,), limit=RecipientLimit(3))
    AssignmentSource._held.pop(comms.root, None)
    calls = 0
    batch_capture = NotificationAssignmentBatch.capture.__func__

    def capture(cls, *args, **kwargs):
        nonlocal calls
        calls += 1
        return batch_capture(cls, *args, **kwargs)

    monkeypatch.setattr(NotificationAssignmentBatch, "capture", classmethod(capture))
    first = AssignmentSource(comms.root).read_assignments(selection)
    held = AssignmentSource._held[comms.root]

    comms.registry.heartbeat(source.recipients[0].canonical_thread)
    assert AssignmentSource(comms.root).read_assignments(selection) is first
    assert AssignmentSource._held[comms.root] is held
    assert calls == 1

    comms.registry.register(NativeThread(
        "declared-later", frozenset(), Checkout(comms.root)))
    assert AssignmentSource(comms.root).read_assignments(selection) == first
    assert AssignmentSource._held[comms.root] is not held
    assert calls == 2


def test_cursor_and_owner_scope_are_applied_by_actual_read_request_before_acquisition(
    frozen_window: tuple[Comms, Delivered],
) -> None:
    comms, source = frozen_window
    reference = source.message.reference
    first = ReadNotifications(str(comms.root), LiveNotificationRead((reference,), limit=RecipientLimit(3))).read(comms)
    key = reference.seq, reference.message_id
    cursor = AfterRecipient(first.outcomes[key][-1].recipient_identity)
    second = ReadNotifications(
        str(comms.root), LiveNotificationRead((reference,), after=cursor, limit=RecipientLimit(3))).read(comms)
    assert len(first.outcomes[key]) == len(second.outcomes[key]) == 3
    assert {row.recipient_identity for row in first.outcomes[key]}.isdisjoint(
        row.recipient_identity for row in second.outcomes[key])
    assert second.remaining(reference) == len(source.recipients) - 6
    own = source.recipients[-1]
    recipient = comms.views.message_notifications_for_references(
        OwnerOutcomes(own.recipient_lookup), (reference,), limit=RecipientLimit(1))
    assert tuple(row.recipient_identity for row in recipient.outcomes[key]) == (own,)
    with pytest.raises(ValueError):
        RecipientLimit(RecipientLimit.maximum + 1)


def test_reply_acquisition_returns_only_first_reply_of_selected_frozen_author(
    frozen_window: tuple[Comms, Delivered],
) -> None:
    comms, source = frozen_window
    selected, other = source.recipients[0], source.recipients[-1]
    first = comms.messaging.send(selected.canonical_thread, source.message.sender, "first answer",
                                 answers=(source.message.reference,)).message
    comms.messaging.send(selected.canonical_thread, source.message.sender, "later answer",
                         answers=(source.message.reference,))
    comms.messaging.send(other.canonical_thread, source.message.sender, "other author's answer",
                         answers=(source.message.reference,))
    replies = comms.bus.bus.recipient_replies(((selected.recipient_lookup, source.message.reference),))
    assert tuple(reply.reference for reply in replies) == (first.reference,)


def test_answer_badges_read_indexed_evidence_without_decoding_message_bodies(
    frozen_window: tuple[Comms, Delivered], monkeypatch: pytest.MonkeyPatch,
) -> None:
    from agent_comms.messaging.messages import MessageInput

    comms, source = frozen_window
    selection = NotificationSelection.of(AllOutcomes(), (source,), limit=RecipientLimit(1))
    recipient = selection.pages[0].recipients[0]
    first = comms.messaging.send(
        recipient.canonical_thread, source.message.sender, "The original answer",
        answers=(source.reference,),
    ).message
    comms.messaging.send(
        recipient.canonical_thread, source.message.sender, "A later answer",
        answers=(source.reference,),
    )

    def decoded_body(*_args, **_kwargs):
        raise AssertionError("answer badge decoded a complete message body")

    monkeypatch.setattr(MessageInput.table, "_decode_row", decoded_body)
    captured = _capture_responses(
        comms.root, selection.read_without_assignments(),
    )
    assert captured.responses == {
        (recipient.recipient_lookup, source.reference):
            AnsweredResponse(first.reference, first.at_ms),
    }


def test_indexed_reply_evidence_corroborates_the_whole_original_reference(
    frozen_window: tuple[Comms, Delivered],
) -> None:
    from agent_comms.messaging.message_reference import MessageReference
    from agent_comms.nominal.field_codec import MessageId

    comms, source = frozen_window
    recipient = source.recipients[0]
    first = comms.messaging.send(recipient.canonical_thread, source.message.sender, "answer",
                                 answers=(source.reference,)).message
    wrong = MessageReference(source.reference.seq, MessageId.mint("another original"))
    assert comms.bus.bus.recipient_replies(((recipient.recipient_lookup, wrong),)) == ()
    replies = comms.bus.bus.recipient_replies((
        (recipient.recipient_lookup, wrong),
        (recipient.recipient_lookup, source.reference),
        (recipient.recipient_lookup, source.reference),
    ))
    assert tuple((reply.lookup, reply.original_reference, reply.reference, reply.at_ms)
                 for reply in replies) == (
        (recipient.recipient_lookup, source.reference, first.reference, first.at_ms),
    )


def test_independent_reply_changes_retained_evidence_without_claiming_context(
    frozen_window: tuple[Comms, Delivered],
) -> None:
    comms, source = frozen_window
    selection = NotificationSelection.of(AllOutcomes(), (source,), limit=RecipientLimit(1))
    recipient = selection.pages[0].recipients[0]
    record_attempt(comms, source, 0)
    before = NotificationAssignment.read(comms.root, selection)
    reads = ReadLedger.at(comms.root).read()
    response = comms.messaging.send(recipient.canonical_thread, source.message.sender,
                                    "An independent answer", answers=(source.message.reference,)).message
    assert NotificationAssignment.changed((before,), AssignmentSource(comms.root)) == (before,)
    after = NotificationAssignment.read(comms.root, selection)
    window = MessageNotification.delivery_window(HumanReadCut(comms.root), comms.registry, after)
    row, = window.outcomes[source.message.seq, source.message.message_id]
    assert row.answer == AnsweredResponse(response.reference, response.at_ms)
    assert not row.state.is_consumed()
    assert after.rows == before.rows and after.consumption == before.consumption
    assert ReadLedger.at(comms.root).read() == reads
    later = comms.messaging.send(recipient.canonical_thread, source.message.sender,
                                 "A later independent answer", answers=(source.message.reference,)).message
    assert NotificationAssignment.changed((after,), AssignmentSource(comms.root)) == ()
    assert AnsweredResponse(later.reference, later.at_ms).answered(row) is row


def test_independent_reply_without_any_claim_is_retained_without_context_or_read_mutation(
    frozen_window: tuple[Comms, Delivered],
) -> None:
    comms, _accepted_source = frozen_window
    message = publish_initial(comms, "sender", "#team", "An original without a handling claim")
    source = comms.bus.bus.delivery(message.seq)
    selection = NotificationSelection.of(AllOutcomes(), (source,), limit=RecipientLimit(1))
    recipient = selection.pages[0].recipients[0]
    reads = ReadLedger.at(comms.root).read()
    before = NotificationAssignment.read(comms.root, selection)
    assert before.rows == () and not before.consumption
    response = comms.messaging.send(recipient.canonical_thread, source.message.sender,
                                    "An answer without an input claim", answers=(message.reference,)).message
    assert NotificationAssignment.changed((before,), AssignmentSource(comms.root)) == (before,)
    after = NotificationAssignment.read(comms.root, selection)
    assert after.rows == () and not after.consumption
    assert after.responses[recipient.recipient_lookup, message.reference] == AnsweredResponse(
        response.reference, response.at_ms)
    window = MessageNotification.delivery_window(HumanReadCut(comms.root), comms.registry, after)
    row, = window.outcomes[message.seq, message.message_id]
    assert row.answer == AnsweredResponse(response.reference, response.at_ms) and row.changed
    assert not row.state.is_consumed() and not row.displayed_to
    assert ReadLedger.at(comms.root).read() == reads


def _capture_responses(root: Path, read):
    from dataclasses import replace as _replace
    from types import MappingProxyType as _MP
    from agent_comms.messaging.bus import Bus as _Bus
    from agent_comms.messaging.notification_assignment import UnansweredResponse as _UR
    if not read.selection.keys:
        return read
    captured = _Bus(_Bus.path_in(root)).recipient_replies(read.selection.keys)
    responses = {
        (reply.lookup, reply.original_reference): _UR().recorded(reply)
        for reply in captured
    }
    return _replace(read, responses=_MP(responses))
