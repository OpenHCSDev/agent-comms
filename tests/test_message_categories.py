from agent_comms.messaging.channels import JoinedMembership

"""Wire message roles, not their senders, decide which toggle hides them."""

from types import SimpleNamespace

import pytest
from python_introspect.nominal.field_codec import FieldCodec

from agent_comms.execution.transcript_sources import AssignedTranscriptSource
from agent_comms.messaging.bus_publication import Delivered
from agent_comms.messaging.messages import (
    ConversationRole,
    HistoricalConversationRole,
    HistoricalNoticeRole,
    InfoKind,
    MembershipConversationRole,
    MembershipNoticeRole,
    Message,
    MessageRole,
    NoticeRole,
)
from agent_comms.registry.thread_identity import (
    AgentThreadRole,
    UserThreadRole,
)
from agent_comms.transcript.transcript_events import IncomingTranscript
from agent_comms.ui_model.message_category import (
    AgentActivityBoundary,
    AgentCategory,
    InboundCategory,
    OtherCategory,
    ThinkingCategory,
    ToolCategory,
    UserCategory,
    all_categories,
)
from bus_record_fixture import record_from


@pytest.mark.parametrize("role,category", [
    (ConversationRole(), InboundCategory),
    (NoticeRole(), OtherCategory),
    (HistoricalConversationRole(), InboundCategory),
    (HistoricalNoticeRole(), OtherCategory),
    (MembershipConversationRole(JoinedMembership), InboundCategory),
    (MembershipNoticeRole(JoinedMembership), OtherCategory),
])
@pytest.mark.parametrize("sender_role", [AgentThreadRole, UserThreadRole])
def test_role_owns_wire_filter_category(role, category, sender_role):
    message = Message(sender="alice", target="#comms", body="Visible text", type=InfoKind,
                      sender_role=sender_role, role=role)
    event = IncomingTranscript.of(message, reader="bob")
    selected = all_categories() - {OtherCategory}
    assert event.category is category
    assert (event.category in selected) == (category is InboundCategory)


@pytest.mark.parametrize("data,category", [({}, InboundCategory), ({"notice": True}, OtherCategory)])
def test_wire_notice_field_decodes_to_its_category(data, category):
    assert FieldCodec.decode(MessageRole, data).category is category


def test_activity_grouping_uses_the_same_category_declarations():
    boundary = AgentActivityBoundary()
    assert boundary.observe(ThinkingCategory)
    assert not boundary.observe(ToolCategory)
    assert not boundary.observe(UserCategory)
    assert boundary.observe(ToolCategory)
    boundary.reset()
    assert not boundary.observe(AgentCategory)
    assert not boundary.observe(ThinkingCategory)


@pytest.mark.parametrize("declaration", Delivered.members_with(Delivered))
def test_incoming_history_carries_the_public_envelope(declaration):
    message = Message("alice", "bob", "hello", InfoKind, seq=7)
    original = record_from(declaration, message)
    source = SimpleNamespace(recipient=SimpleNamespace(lookup="b" * 32, name="bob"))
    event, = AssignedTranscriptSource.events(source, original)
    assert Message.from_wire(FieldCodec.encode(event)["message"]) == original.envelope
    assert IncomingTranscript.of(original, reader="bob") == event
    assert IncomingTranscript.of(message, reader="bob").message is message
    with pytest.raises(TypeError):
        IncomingTranscript(message=original, reader="bob")
