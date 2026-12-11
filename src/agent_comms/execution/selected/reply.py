"""A selected conversation owns whether its final text is published."""

from abc import ABC, abstractmethod
from dataclasses import dataclass

from metaclass_registry.mro_dispatch import MroDispatch, handles

from agent_comms.context_segments.selected import BroadcastReplySegment
from agent_comms.coordination.snapshot import RecoverySnapshot
from agent_comms.execution.native_pi import NativeTurnResult
from agent_comms.execution.private_send_stage import FullNativeSend
from agent_comms.execution.selected.participant import SelectedParticipant
from agent_comms.execution.turn_context import InstructionSegment
from agent_comms.messaging.channel_targets import ChannelTarget, CommandTarget, NamedTarget
from agent_comms.messaging.channels import Channel
from agent_comms.messaging.explicit_reply_channel import ExplicitReplyChannel
from agent_comms.messaging.message_bus import MessageBus


class SelectedReply(ABC):
    @abstractmethod
    def segment(self, participant: SelectedParticipant) -> InstructionSegment: ...

    @abstractmethod
    async def complete(
        self, participant: SelectedParticipant, stage: FullNativeSend, result: NativeTurnResult,
    ) -> RecoverySnapshot: ...


class PublishedSelectedReply(SelectedReply):
    def segment(self, participant: SelectedParticipant) -> InstructionSegment:
        return participant.batch.response_segment()

    async def complete(
        self, participant: SelectedParticipant, stage: FullNativeSend, result: NativeTurnResult,
    ) -> RecoverySnapshot:
        result.require_publishable()
        reply = participant.batch.response_message(result.text, participant.owner.thread.name)
        return await participant.response_owner.publish_responses(
            participant.store.session.path, participant.bus, stage.fence, (reply,),
        )


class ExplicitSelectedReply(SelectedReply):
    def segment(self, participant: SelectedParticipant) -> InstructionSegment:
        return BroadcastReplySegment.capture(participant.batch.provenance)

    async def complete(
        self, participant: SelectedParticipant, stage: FullNativeSend, result: NativeTurnResult,
    ) -> RecoverySnapshot:
        completed = await participant.response_owner.finish_without_response(
            participant.store.session.path, participant.bus, stage.fence,
        )
        participant.consume_reply_wait()
        return completed


@dataclass(frozen=True)
class SelectedReplyFor(MroDispatch):
    bus: MessageBus

    def capture(self, target: str) -> SelectedReply:
        return self.for_value(CommandTarget.named(target))

    def for_value(self, target: NamedTarget | Channel) -> SelectedReply:
        return self.handler_for(type(target))(self, target)

    @handles(NamedTarget, Channel)
    def published(self, target: NamedTarget | Channel) -> SelectedReply:
        return PublishedSelectedReply()

    @handles(ChannelTarget)
    def channel(self, target: ChannelTarget) -> SelectedReply:
        return self.for_value(self.bus.require_channel(target.name))

    @handles(ExplicitReplyChannel)
    def explicit(self, channel: ExplicitReplyChannel) -> SelectedReply:
        return ExplicitSelectedReply()
