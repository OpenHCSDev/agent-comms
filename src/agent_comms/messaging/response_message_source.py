"""Original message facts read by response-policy implementations."""

from abc import ABC, abstractmethod

from agent_comms.messaging.mentions import ThreadMention


class SenderReplyRole[Policy](ABC):
    """Reply-routing capabilities owned by a message's sender role."""

    __slots__ = ()

    @classmethod
    @abstractmethod
    def channel_policy(cls) -> Policy: ...

    @classmethod
    def allows_automatic_reply(cls) -> bool:
        return False

    @classmethod
    def live_reply_targets(cls, origin) -> tuple[str, ...]:
        """The targets sent everything a session says in the turn their message is in, as it is said.
        An agent is sent the turn's last words only: each message wakes it, and what a session says
        between its calls is not an answer to act on."""
        return ()

    @classmethod
    def steered_guidance(cls, auto_guidance: str, explicit_guidance: str) -> str:
        """Steered agent messages never hijack an active turn's plain text; answer via comms_send."""
        return explicit_guidance


class ResponseMessageSource[Policy](ABC):
    __slots__ = ()

    seq: int
    mentions: tuple[ThreadMention, ...]
    sender_role: type[SenderReplyRole[Policy]]

    def allows_automatic_reply_task(self) -> bool:
        return True

    def task_wake_guidance(self, default: str) -> str:
        return default
