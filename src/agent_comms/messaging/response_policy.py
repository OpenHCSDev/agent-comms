"""Response semantics belong to policy store_files, independently of delivery."""

from __future__ import annotations

from abc import abstractmethod
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from functools import cache
from types import MappingProxyType

from metaclass_registry.declared_family import DeclaredFamily

from agent_comms.execution.input_key import BusInputKey, InputKey, OwnedBusInputKey
from agent_comms.messaging.projection_source import AwaitingAnswerOutputs, ProjectionSource
from agent_comms.messaging.response_message_source import ResponseMessageSource
from agent_comms.registry.thread_creation import ThreadCreationSource

NO_ALIASES: Mapping[str, str] = MappingProxyType({})
"""No thread has been renamed: every mention keeps its committed name."""


@dataclass(frozen=True)
class ResponsePolicy(DeclaredFamily, AwaitingAnswerOutputs, ProjectionSource, affix="Policy"):
    starts_turn = False
    separate_turn = False

    @property
    def starts_direct_turn(self) -> bool:
        return self.starts_turn and self.separate_turn

    @classmethod
    @cache
    def instance(cls) -> ResponsePolicy:
        return cls()

    def validate_recipients(self, recipients: tuple[str, ...]) -> None:
        """Channel policies allow the recipients their declaration selects."""

    @abstractmethod
    def recipients(
        self, message: ResponseMessageSource, audience: Sequence[str], *, aliases: Mapping[str, str] = NO_ALIASES
    ) -> tuple[str, ...]:
        """Resolve the channel members who may contribute a response."""

    def required_responders(
        self, message: ResponseMessageSource, audience: Sequence[str], *, aliases: Mapping[str, str] = NO_ALIASES
    ) -> tuple[str, ...]:
        """Resolve the channel members who owe a reply; a contributor need not owe one."""
        return self.recipients(message, audience, aliases=aliases)

    @abstractmethod
    def guidance(self, message: ResponseMessageSource, *, aliases: Mapping[str, str] = NO_ALIASES) -> str:
        """Instructions included in a queued input."""

    def starts_turn_for(self, message: ResponseMessageSource, name: str, aliases: Mapping[str, str] = NO_ALIASES) -> bool:
        return name in self.recipients(message, (name,), aliases=aliases)

    def awaits_answer_for(self, message: ResponseMessageSource[ResponsePolicy], name: str) -> bool:
        """Whether ``name`` owes an answer when checked without a frozen channel audience."""
        return name in self.required_responders(message, (name,))

    def is_directed_to(
        self,
        message: ResponseMessageSource[ResponsePolicy],
        name: str,
        aliases: Mapping[str, str] = NO_ALIASES,
    ) -> bool:
        """Whether this message directly addresses ``name`` (DM or explicit @mention)."""
        del message, name, aliases
        return False

    def direct_wake_for(
        self,
        message: ResponseMessageSource[ResponsePolicy],
        name: str,
        aliases: Mapping[str, str] = NO_ALIASES,
        *,
        audience: Sequence[str] = (),
    ) -> bool:
        """Whether a direct-inbox backend without a hidden triage phase wakes on this message."""
        return name in self.required_responders(message, audience or (name,), aliases=aliases)

    def claims_live_reply_target_for(
        self, message: ResponseMessageSource, name: str, aliases: Mapping[str, str] = NO_ALIASES
    ) -> bool:
        """Whether steering this message into a running turn adds its route to auto-published
        reply targets.

        Unmentioned collective channel posts still steer a busy turn so the recipient reads
        them immediately, but they never hijack an active goal turn's plain-text output into
        the channel; the recipient replies explicitly via ``comms_send`` if answering.
        """
        del message, name, aliases
        return False

    def steered_guidance(
        self, message: ResponseMessageSource, *, aliases: Mapping[str, str] = NO_ALIASES
    ) -> str:
        """Instructions included when this message steers an already-running turn."""
        return self.guidance(message, aliases=aliases)

    def context_peer(self, owner: str, sender: str, target: str) -> str | None:
        return None

    def disposition_key(self, message: ResponseMessageSource, owner: ThreadCreationSource) -> InputKey:
        return OwnedBusInputKey(message.seq, float(owner.created_at))


class NoChannelRecipients(ProjectionSource):
    def recipients(
        self, message: ResponseMessageSource, audience: Sequence[str], *, aliases: Mapping[str, str] = NO_ALIASES
    ) -> tuple[str, ...]:
        return ()

    def validate_recipients(self, recipients: tuple[str, ...]) -> None:
        if recipients:
            raise ValueError("This eligibility cannot declare channel recipients.")


class DirectPolicy(NoChannelRecipients, ResponsePolicy):
    starts_turn = True
    separate_turn = True

    def starts_turn_for(self, message: ResponseMessageSource, name: str, aliases: Mapping[str, str] = NO_ALIASES) -> bool:
        return self.starts_turn

    def is_directed_to(
        self,
        message: ResponseMessageSource[ResponsePolicy],
        name: str,
        aliases: Mapping[str, str] = NO_ALIASES,
    ) -> bool:
        del message, name, aliases
        return self.starts_turn

    def direct_wake_for(
        self,
        message: ResponseMessageSource[ResponsePolicy],
        name: str,
        aliases: Mapping[str, str] = NO_ALIASES,
        *,
        audience: Sequence[str] = (),
    ) -> bool:
        return self.starts_turn

    def claims_live_reply_target_for(
        self, message: ResponseMessageSource, name: str, aliases: Mapping[str, str] = NO_ALIASES
    ) -> bool:
        del name, aliases
        return (
            self.starts_turn
            and message.allows_automatic_reply_task()
            and message.sender_role.allows_automatic_reply()
        )

    def steered_guidance(
        self, message: ResponseMessageSource, *, aliases: Mapping[str, str] = NO_ALIASES
    ) -> str:
        if not message.allows_automatic_reply_task():
            return self.guidance(message, aliases=aliases)
        return message.sender_role.steered_guidance(
            self.guidance(message, aliases=aliases),
            (
                "direct (steered into your active turn — plain turn text is NOT auto-sent to "
                "this sender; use comms_send with answers=[...] if you are answering)"
            ),
        )

    def guidance(self, message: ResponseMessageSource, *, aliases: Mapping[str, str] = NO_ALIASES) -> str:
        return message.task_wake_guidance("direct; reply to the sender")

    def context_peer(self, owner: str, sender: str, target: str) -> str | None:
        return target if sender == owner else sender if target == owner else None

    def disposition_key(self, message: ResponseMessageSource, owner: ThreadCreationSource) -> InputKey:
        return BusInputKey(message.seq)


class CollectivePolicy(ResponsePolicy):
    starts_turn = True

    def recipients(
        self, message: ResponseMessageSource, audience: Sequence[str], *, aliases: Mapping[str, str] = NO_ALIASES
    ) -> tuple[str, ...]:
        return tuple(dict.fromkeys(audience))

    def response_instructions(self) -> str:
        return (
            "answer questions and requested work that need you; passing information can stay quiet "
            "(comms_ack can record answering/not_answering)"
        )

    def guidance(self, message: ResponseMessageSource, *, aliases: Mapping[str, str] = NO_ALIASES) -> str:
        return "collective; " + self.response_instructions()

    def steered_guidance(
        self, message: ResponseMessageSource, *, aliases: Mapping[str, str] = NO_ALIASES
    ) -> str:
        del message, aliases
        return (
            "collective (steered into your active turn — plain turn text is NOT auto-sent to "
            "this channel; use comms_send with answers=[...] if you are answering, or continue "
            "your current work / call comms_ack to settle as Not answering)"
        )


class TriagePolicy(CollectivePolicy):
    """An unmentioned colleague post in a channel: wakes members to triage without owing an answer."""

    def required_responders(
        self, message: ResponseMessageSource, audience: Sequence[str], *, aliases: Mapping[str, str] = NO_ALIASES
    ) -> tuple[str, ...]:
        del message, audience, aliases
        return ()

    def direct_wake_for(
        self,
        message: ResponseMessageSource[ResponsePolicy],
        name: str,
        aliases: Mapping[str, str] = NO_ALIASES,
        *,
        audience: Sequence[str] = (),
    ) -> bool:
        return self.starts_turn_for(message, name, aliases)


class MentionedPolicy(CollectivePolicy):
    def awaits_answer_for(self, message: ResponseMessageSource[ResponsePolicy], name: str) -> bool:
        return name in self.mentioned(message, NO_ALIASES)

    def is_directed_to(
        self,
        message: ResponseMessageSource[ResponsePolicy],
        name: str,
        aliases: Mapping[str, str] = NO_ALIASES,
    ) -> bool:
        return name in self.mentioned(message, aliases)

    def direct_wake_for(
        self,
        message: ResponseMessageSource[ResponsePolicy],
        name: str,
        aliases: Mapping[str, str] = NO_ALIASES,
        *,
        audience: Sequence[str] = (),
    ) -> bool:
        mentioned = self.mentioned(message, aliases)
        if name in mentioned:
            return True
        if not audience:
            return False
        if any(aliases.get(member, member) in mentioned for member in audience):
            return False
        return message.sender_role.channel_policy().direct_wake_for(
            message, name, aliases, audience=audience
        )

    def claims_live_reply_target_for(
        self, message: ResponseMessageSource[ResponsePolicy], name: str, aliases: Mapping[str, str] = NO_ALIASES
    ) -> bool:
        return (
            message.allows_automatic_reply_task()
            and message.sender_role.allows_automatic_reply()
            and name in self.mentioned(message, aliases)
        )

    def steered_guidance(
        self, message: ResponseMessageSource[ResponsePolicy], *, aliases: Mapping[str, str] = NO_ALIASES
    ) -> str:
        return message.sender_role.steered_guidance(
            self.guidance(message, aliases=aliases),
            super().steered_guidance(message, aliases=aliases),
        )

    def required_responders(
        self, message: ResponseMessageSource[ResponsePolicy], audience: Sequence[str], *, aliases: Mapping[str, str] = NO_ALIASES
    ) -> tuple[str, ...]:
        """Only addressed channel members owe a reply; outsider-only mentions keep the sender's channel policy."""
        members = tuple(dict.fromkeys(audience))
        mentioned = self.mentioned(message, aliases)
        addressed = tuple(name for name in members if aliases.get(name, name) in mentioned)
        if addressed:
            return addressed
        return message.sender_role.channel_policy().required_responders(
            message, members, aliases=aliases
        )

    @staticmethod
    def mentioned(message: ResponseMessageSource, aliases: Mapping[str, str]) -> tuple[str, ...]:
        """The committed canonical mentions, under their current names."""
        return tuple(dict.fromkeys(
            aliases.get(mention.thread, mention.thread) for mention in message.mentions
        ))

    def guidance(self, message: ResponseMessageSource, *, aliases: Mapping[str, str] = NO_ALIASES) -> str:
        names = ", ".join(f"@{name}" for name in self.mentioned(message, aliases))
        return (
            f"mentioned; addressed to {names}; "
            + self.response_instructions()
        )


class InformationalPolicy(NoChannelRecipients, ResponsePolicy):
    def guidance(self, message: ResponseMessageSource, *, aliases: Mapping[str, str] = NO_ALIASES) -> str:
        return "informational; observe and dismiss without replying"


@dataclass(frozen=True, slots=True)
class ResponseEligibility(AwaitingAnswerOutputs, ProjectionSource):
    policy: ResponsePolicy
    recipients: tuple[str, ...] = ()
    required_responders: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if len(self.recipients) != len(set(self.recipients)):
            raise ValueError("Response eligibility recipients must be unique.")
        if not set(self.required_responders) <= set(self.recipients):
            raise ValueError("A required responder must be an eligible recipient.")
        self.policy.validate_recipients(self.recipients)
