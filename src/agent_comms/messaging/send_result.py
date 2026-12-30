"""A committed send and its independent post-delivery wording correction."""

from __future__ import annotations


from abc import abstractmethod
from dataclasses import dataclass

from metaclass_registry.declared_family import DeclaredFamily

from agent_comms.cli_verbs.cli_result import CliResult
from agent_comms.messaging.message_send_reads import CommittedMessageRead
from agent_comms.messaging.messages import Message
from agent_comms.nominal.compact_text import CompactText
from python_introspect.nominal.field_codec import FieldCodec
from agent_comms.nominal.field_codec import MessageId
from agent_comms.registry.thread_identity import ThreadIncarnation


@dataclass(frozen=True)
class MentionedWork:
    holder: ThreadIncarnation
    active_items: int


@dataclass(frozen=True)
class MentionWorkload(CompactText):
    busy: tuple[MentionedWork, ...] = ()
    available: tuple[ThreadIncarnation, ...] = ()

    def notices(self) -> tuple[str, ...]:
        if not self.busy:
            return ()
        holders = ", ".join(f"{item.holder.name}: {item.active_items} active items" for item in self.busy)
        peers = ", ".join(peer.name for peer in self.available) or "none"
        return (f"Mentioned teammates already hold work: {holders}. "
                f"Available in this channel: {peers}. Take independent work or reroute it.",)

    def compact_text(self) -> str:
        return "\n".join(self.notices())


class CorrectionResult(DeclaredFamily):
    @abstractmethod
    def notices(self, message_id: MessageId) -> tuple[str, ...]: ...


class NoticeFreeCorrectionResult(CorrectionResult, declared_name=None):
    """A correction result carrying no notices."""

    def notices(self, message_id: MessageId) -> tuple[str, ...]:
        return ()


@dataclass(frozen=True)
class CorrectionComplete(NoticeFreeCorrectionResult, declared_name="complete"):
    pass


@dataclass(frozen=True)
class CorrectionFailed(CorrectionResult, declared_name="failed"):
    error: str

    def notices(self, message_id: MessageId) -> tuple[str, ...]:
        return (f"Message {message_id} was sent; wording correction failed: {self.error}",)


@dataclass(frozen=True)
class CorrectionUnreported(NoticeFreeCorrectionResult, declared_name="unreported"):
    """Older retained tool replies did not report their correction outcome."""


@dataclass(frozen=True)
class SendResult(CommittedMessageRead):
    message: Message
    correction: CorrectionResult
    workload: MentionWorkload = MentionWorkload()

    @property
    def notices(self) -> tuple[str, ...]:
        return (*self.correction.notices(self.message.message_id), *self.workload.notices())


@dataclass(frozen=True)
class MessageSentResult(CliResult):
    sent: SendResult

    def to_wire(self) -> object:
        message_id = self.sent.message.message_id
        return {'id': str(message_id), 'message': f'Message {message_id} was sent',
                'correction': FieldCodec.encode(self.sent.correction),
                'notices': list(self.sent.notices),
                'workload': FieldCodec.encode(self.sent.workload)}
