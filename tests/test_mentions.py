
import pytest

from agent_comms.comms import wire
from agent_comms.messaging.channel_targets import CommandTarget
from agent_comms.messaging.mentions import MentionCandidate, MentionQuery, ThreadMention
from agent_comms.messaging.messages import AlertKind, InfoKind, Message, NoticeRole
from agent_comms.messaging.response_policy import (
    CollectivePolicy,
    InformationalPolicy,
    MentionedPolicy,
)
from agent_comms.messaging.routing import ScheduledTurn
from agent_comms.nominal.field_codec import FieldCodec
from agent_comms.projects.checkouts import Checkout
from agent_comms.registry.thread_identity import (
    AgentThreadRole,
    UserThreadRole,
)
from agent_comms.registry.thread_model import DeclaredModel
from agent_comms.registry.threads import NativeThread
from agent_comms.transport.tool_caller import NoThreadCaller, ThreadCaller
from agent_comms.transport.served_tools.served import invoke_tool
from bus_history import read_history
from conftest import installed_comms


def test_mentions_are_addressees_without_changing_channel_delivery(tmp_path):
    comms = installed_comms(tmp_path)
    for name in ("alpha", "beta"):
        comms.registry.declare(NativeThread(name, frozenset({'team'}), Checkout(tmp_path)))
    message = comms.messaging.send_user_message(
        CommandTarget.named('#team'), "@alpha please review; @beta FYI", worktree=Checkout(tmp_path)
    )
    assert message.target == "#team"
    assert [item.thread for item in message.mentions] == ["alpha", "beta"]
    assert [message.body[item.start : item.end] for item in message.mentions] == ["@alpha", "@beta"]
    assert [item.message_id for item in comms.bus.inbox("alpha").page.messages] == [message.message_id]
    assert [item.message_id for item in comms.bus.inbox("beta").page.messages] == [message.message_id]
    assert read_history(wire(tmp_path), "#team")[0].mentions == message.mentions
    assert Message.from_wire(message.to_wire()) == message.envelope
    scheduled = ScheduledTurn.incoming(message)
    assert scheduled.origin.exact_reply_target == "#team"
    assert "Response policy: mentioned" in scheduled.prompt
    assert "addressed to @alpha, @beta;" in scheduled.prompt
    assert "reply if you are answering, or say IGNORE if you are not answering" in scheduled.prompt
    assert "delivery and history remain #team" in scheduled.prompt


def test_aliases_resolve_but_emails_paths_and_unknown_names_are_plain_text(tmp_path):
    comms = installed_comms(tmp_path)
    comms.registry.declare(NativeThread('alpha', frozenset({'team'}), Checkout(tmp_path)))
    comms.registry.rename("alpha", "renamed")
    message = comms.messaging.send_user_message(
        CommandTarget.named('#team'),
        "mail@alpha /tmp/@alpha \\dir\\@alpha @@alpha @unknown (@alpha).",
        worktree=Checkout(tmp_path),
    )
    assert len(message.mentions) == 1
    assert message.mentions[0].thread == "renamed"
    assert message.body[message.mentions[0].start : message.mentions[0].end] == "@alpha"


def test_a_channel_post_naming_a_live_thread_outside_the_channel_keeps_mention_without_delivering(tmp_path):
    """Syntactic @mentions of non-members stay recorded in the channel post without expanding delivery."""
    comms = installed_comms(tmp_path)
    comms.registry.declare(NativeThread("member", frozenset({"team"}), Checkout(tmp_path)))
    comms.registry.declare(NativeThread("teammate", frozenset({"team"}), Checkout(tmp_path)))
    comms.registry.declare(NativeThread("outsider", frozenset(), Checkout(tmp_path)))
    sent = comms.messaging.send("member", "#team", "@outsider your PR is back").message
    assert [item.thread for item in sent.mentions] == ["outsider"]
    assert [item.message_id for item in comms.bus.inbox("teammate").page.messages] == [sent.message_id]
    assert not comms.bus.inbox("outsider").page.messages
    comms.channels.update_tags("outsider", add=frozenset({"team"}), remove=frozenset())
    delivered = comms.messaging.send("member", "#team", "@outsider your PR is back").message
    assert [item.message_id for item in comms.bus.inbox("outsider").page.messages] == [delivered.message_id]


def test_mentions_inside_backticks_and_fenced_code_blocks_are_plain_text(tmp_path):
    comms = installed_comms(tmp_path)
    comms.registry.declare(NativeThread("member", frozenset({"team"}), Checkout(tmp_path)))
    comms.registry.declare(NativeThread("outsider", frozenset(), Checkout(tmp_path)))
    comms.registry.declare(NativeThread("teammate", frozenset({"team"}), Checkout(tmp_path)))
    body = (
        "Quoting `@outsider` in inline code and\n"
        "```python\n@outsider\n@teammate\n```\n"
        "leaves only @teammate as a real mention."
    )
    sent = comms.messaging.send("member", "#team", body).message
    assert [item.thread for item in sent.mentions] == ["teammate"]
    assert body[sent.mentions[0].start : sent.mentions[0].end] == "@teammate"


def test_channel_response_eligibility_is_typed_and_unknown_mentions_are_collective(tmp_path):
    comms = installed_comms(tmp_path)
    for name in ("alpha", "beta"):
        comms.registry.declare(NativeThread(name, frozenset({'team'}), Checkout(tmp_path)))

    collective = comms.messaging.send_user_message(
        CommandTarget.named('#team'), "@unknown can anyone answer?", worktree=Checkout(tmp_path)
    )
    assert not collective.mentions
    assert collective.role.response_policy(collective) is CollectivePolicy.instance()
    assert collective.response_eligibility(("alpha", "beta")).recipients == (
        "alpha",
        "beta",
    )
    assert collective.role.response_policy(collective).starts_turn_for(collective, "alpha")
    assert collective.role.response_policy(collective).starts_turn_for(collective, "beta")
    collective_prompt = ScheduledTurn.incoming(collective).prompt
    assert "Response policy: collective; reply if you are answering, or say IGNORE if you are not answering" in collective_prompt
    assert "delivery and history remain #team" in collective_prompt

    mentioned = comms.messaging.send_user_message(CommandTarget.named('#team'), "@beta please answer", worktree=Checkout(tmp_path))
    eligibility = mentioned.response_eligibility(("alpha", "beta"))
    assert eligibility.policy is MentionedPolicy.instance()
    assert eligibility.recipients == ("alpha", "beta")
    assert mentioned.role.response_policy(mentioned).starts_turn_for(mentioned, "alpha")
    assert mentioned.role.response_policy(mentioned).starts_turn_for(mentioned, "beta")
    assert mentioned.target == "#team"
    mentioned_prompt = ScheduledTurn.incoming(mentioned).prompt
    assert "mentioned; addressed to @beta;" in mentioned_prompt
    assert "reply if you are answering, or say IGNORE if you are not answering" in mentioned_prompt

    agent_chatter = comms.messaging.send("alpha", "#team", "status only").message
    assert agent_chatter.role.response_policy(agent_chatter) is InformationalPolicy.instance()
    assert not agent_chatter.response_eligibility(("beta",)).recipients
    assert not agent_chatter.role.response_policy(agent_chatter).starts_turn_for(agent_chatter, "beta")
    agent_prompt = ScheduledTurn.incoming(agent_chatter).prompt
    assert "Response policy: informational; observe and dismiss without replying" in agent_prompt
    assert "delivery and history remain #team" in agent_prompt

    informational = comms.messaging.send("alpha", "#team", "notice only", role=NoticeRole()).message
    assert informational.role.response_policy(informational) is InformationalPolicy.instance()
    assert not informational.response_eligibility(("alpha", "beta")).recipients
    assert not informational.role.response_policy(informational).starts_turn_for(informational, "beta")
    assert "Response policy: informational; observe and dismiss without replying" in (
        ScheduledTurn.incoming(informational).prompt
    )


@pytest.mark.parametrize(
    ("sender_role", "unmentioned_policy"),
    (
        (UserThreadRole, CollectivePolicy.instance()),
        (AgentThreadRole, InformationalPolicy.instance()),
    ),
)
def test_unmentioned_channel_policy_uses_typed_sender_role(sender_role, unmentioned_policy):
    unmentioned = Message(
        "sender",
        "#team",
        "status for the team",
        InfoKind,
        sender_role=sender_role,
    )
    assert unmentioned.role.response_policy(unmentioned) is unmentioned_policy
    assert unmentioned.role.response_policy(unmentioned).starts_turn is (unmentioned_policy is CollectivePolicy.instance())
    assert unmentioned.role.response_policy(unmentioned).starts_turn_for(unmentioned, "alpha") is (
        unmentioned_policy is CollectivePolicy.instance()
    )
    assert unmentioned.target == "#team"

    mentioned = Message(
        "sender",
        "#team",
        "@beta investigate",
        InfoKind,
        sender_role=sender_role,
        mentions=(ThreadMention("beta", 0, 5),),
    )
    assert mentioned.role.response_policy(mentioned) is MentionedPolicy.instance()
    assert mentioned.role.response_policy(mentioned).starts_turn
    assert mentioned.role.response_policy(mentioned).starts_turn_for(mentioned, "alpha")
    assert mentioned.role.response_policy(mentioned).starts_turn_for(mentioned, "beta")
    assert mentioned.target == "#team"

    notice = Message(
        "sender",
        "#team",
        "delivery failed",
        AlertKind,
        sender_role=sender_role,
        role=NoticeRole(),
    )
    assert notice.role.response_policy(notice) is InformationalPolicy.instance()
    assert not notice.role.response_policy(notice).starts_turn_for(notice, "alpha")


def test_completion_uses_the_model_syntax_at_the_cursor():
    choices = (MentionCandidate("alpha", "Alpha"), MentionCandidate("beta", "Beta"))
    query = MentionQuery.at_cursor("ask @al now", 7)
    assert query is not None and (query.start, query.end) == (4, 7)
    assert query.candidates(choices) == choices[:1]
    assert MentionQuery.at_cursor("mail@al", 7) is None
    assert MentionQuery.at_cursor("ask @", 5).candidates(choices) == choices
    middle = MentionQuery.at_cursor("@alphax", 3)
    assert middle is not None and middle.end == 7


def test_failed_delivery_posts_a_non_waking_notice_to_the_origin(tmp_path):

    comms = installed_comms(tmp_path)
    for name in ("sender", "owner"):
        comms.registry.declare(NativeThread(name, frozenset({'team'}), Checkout(tmp_path)))
    # A notice never wakes its recipient, so failure feedback cannot loop.
    comms.messaging.send("owner", "#team", "Delivery failed: usage limit", AlertKind, role=NoticeRole()).message.message_id
    notice = read_history(comms, "#team")[-1]
    assert isinstance(notice.role, NoticeRole) and not notice.role.response_policy(notice).starts_turn
    with comms.bus.opened_activity() as clocks:
        assert "sender" not in comms.views.last_sent_timestamps(clocks.sent.items(), registry=comms.registry.snapshot())
    assert Message.from_wire(notice.to_wire()) == notice.envelope


def test_model_tool_changes_own_and_another_thread(comms, tmp_path, monkeypatch):
    from functools import partial

    from agent_comms.transport.served_tools.served import invoke_tool

    invoke_tool = partial(invoke_tool, caller=ThreadCaller("owner"))

    owner = comms.registry.declare(NativeThread('owner', frozenset(), Checkout(tmp_path)))
    comms.registry.declare(NativeThread('peer', frozenset(), Checkout(tmp_path)))
    monkeypatch.setenv("AGENT_COMMS_THREAD", "owner")
    captured_owner = FieldCodec.encode(comms.threads.connection("owner").owner)
    result = invoke_tool(comms, "comms_model", {"owner": captured_owner, "model": "openrouter/own"})
    assert result == {
        "thread": "owner",
        "model": "openrouter/own",
        "thinking_level": None,
        "service_tier": owner.service_tier.value,
    }
    peer_configuration = {
        "owner": FieldCodec.encode(comms.threads.connection("peer").owner),
        "thread": "peer",
        "model": "openai-codex/gpt-5.6-sol",
        "thinking_level": "high",
        "service_tier": "standard",
    }
    result = invoke_tool(comms, "comms_model", peer_configuration)
    assert result["thread"] == "peer" and result["thinking_level"] == "high"
    configured = comms.registry.require("peer")
    assert configured.model == DeclaredModel("openai-codex/gpt-5.6-sol")
    assert configured.service_tier.value == "standard"
    with pytest.raises(ValueError):
        invoke_tool(comms, "comms_model", {
            "owner": captured_owner, "model": "openrouter/own", "service_tier": "fast"})


def test_targeted_inbox_returns_mentions_and_advances_only_own_cursor(comms, tmp_path):

    for name in ("alpha", "beta"):
        comms.registry.declare(NativeThread(name, frozenset({'team'}), Checkout(tmp_path)))
    comms.messaging.send_user_message(CommandTarget.named('#team'), "@alpha please review", worktree=Checkout(tmp_path))
    assert comms.bus.pending_count("alpha", CommandTarget.named("#team")) == 1
    assert comms.bus.pending_count("beta", CommandTarget.named("#team")) == 1
    result = invoke_tool(
        comms, "comms_inbox", {"thread": "beta", "target": "#team"}, caller=NoThreadCaller()
    )
    assert [message["text"] for message in result["messages"]] == ["@alpha please review"]
    assert result["messages"][0]["mentions"][0]["thread"] == "alpha"
    # An agent reading its inbox records nothing; both deliveries stay unread.
    assert comms.bus.pending_count("beta", CommandTarget.named("#team")) == 1
    assert comms.bus.pending_count("alpha", CommandTarget.named("#team")) == 1


def test_inbox_rejects_an_empty_target(tmp_path):
    import pytest


    comms = wire(tmp_path)
    comms.registry.declare(NativeThread('beta', frozenset({'team'}), Checkout(tmp_path)))
    with pytest.raises(ValueError):
        invoke_tool(comms, "comms_inbox", {"thread": "beta", "target": ""}, caller=NoThreadCaller())


def test_committed_channel_mention_follows_recipient_renames_without_expanding_audience(tmp_path):
    comms = installed_comms(tmp_path)
    for name, tags in [("alpha", {"team"}), ("observer", {"team"}), ("outsider", set())]:
        comms.registry.declare(NativeThread(name, frozenset(tags), Checkout(tmp_path)))
    message = comms.messaging.send_user_message(CommandTarget.named('#team'), "@alpha please review", worktree=Checkout(tmp_path))
    comms.registry.rename("alpha", "renamed")
    comms.registry.rename("renamed", "final")
    aliases = comms.registry.snapshot().aliases
    assert message in comms.bus.inbox("final").page.messages
    assert message.role.response_policy(message).starts_turn_for(message, "final", aliases=aliases)
    assert message.role.response_policy(message).starts_turn_for(message, "observer", aliases=aliases)
    assert message.response_eligibility(("final", "observer"), aliases=aliases).recipients == (
        "final", "observer",
    )
    assert (
        "addressed to @final;"
        in ScheduledTurn.incoming(message, aliases=aliases).prompt
    )
    assert message.mentions[0].thread == "alpha"  # Original wire record is unchanged.
    outside = comms.messaging.send_user_message(CommandTarget.named('#team'), "@outsider review", worktree=Checkout(tmp_path))
    assert [item.thread for item in outside.mentions] == ["outsider"]
    assert not comms.bus.inbox("outsider").page.messages
    assert outside.response_eligibility(("final", "observer"), aliases=aliases).required_responders == (
        "final", "observer",
    )
