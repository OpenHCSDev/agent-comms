"""The inbox read: one oldest-first page of untaken messages plus unresolved inputs.

`StandbyRequest`/`NoStandby` belong here because the standby review is an argument of this read
and has no other caller; the page it returns is `InboxPageRead`.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated

from python_introspect.nominal.field_codec import NullMember, WireOmitDefault

from agent_comms.cli_bridges.harness_delivery_states import (
    DeliveryReceiptChoice,
    ExplicitReceiptChoice,
    ReadReceiptChoice,
)
from agent_comms.cli_bridges.history import RemoteWatchHistory
from agent_comms.execution.input_attempt import UnresolvedInputReference
from agent_comms.messaging.agent_inbox import InboxWait, NoWait, TakenInputPosition, TakenInputStart
from agent_comms.messaging.channel_targets import CommandTarget
from agent_comms.messaging.channels import AnyChannel
from agent_comms.messaging.message_page import DisplayedMessagePage, InboxPage, PageBounds
from agent_comms.messaging.message_reference import MessageReference, NamedMessageReference
from agent_comms.messaging.messages import Message
from agent_comms.nominal.compact_text import compact_format
from agent_comms.nominal.field_codec import GoalId
from agent_comms.planning.goal_wait_recovery import NoStandbyReview, StandbyReview
from agent_comms.transport.bus_context import BusContext
from agent_comms.transport.request import tool_field
from agent_comms.transport.tool_caller import ThreadCaller, ToolCaller
from agent_comms.transport.tool_request import (
    MessagesArea,
    NativeToolRequest,
    ShortListed,
    ThreadToolRequest,
)
from agent_comms.transport.tool_result import ToolResult
from agent_comms_hooks import ToolRefusedError


@dataclass(frozen=True)
class InboxPageRead(ToolResult):
    """One page of messages nothing took yet; reading it records nothing. A reader on the
    other side of the connector decodes it, so its messages are declared as messages, like a
    MessagePage's."""

    messages: tuple[Message, ...]
    remaining: int
    unresolved_inputs: tuple[UnresolvedInputReference, ...]
    standby_review: Annotated[StandbyReview | NoStandbyReview, WireOmitDefault()] = (
        NoStandbyReview()
    )

    def compact_text(self) -> str:
        parts: list[str] = []
        if self.messages:
            more = f", {self.remaining} more" if self.remaining else ""
            parts.append(f"Inbox ({len(self.messages)} msgs{more})")
            parts.extend(m.compact_text() for m in self.messages)
        else:
            parts.append("Inbox empty")
        if self.unresolved_inputs:
            parts.append(
                f"Unresolved inputs: {len(self.unresolved_inputs)} "
                "(use comms_input_delivery to inspect)"
            )
        rendered = compact_format(self.standby_review)
        if rendered:
            parts.append(rendered)
        return "\n\n".join(parts)


@dataclass(frozen=True)
class StandbyRequest:
    goal_id: Annotated[GoalId, *tool_field("Current goal for scoped standby review")]
    wait_for: Annotated[
        tuple[str, ...], *tool_field("Declared dependencies for standby review")
    ]

    def review(self, comms: BusContext, thread: str) -> StandbyReview:
        return comms.goals.goal_input_review(thread, self.goal_id, self.wait_for)


@dataclass(frozen=True)
class NoStandby(NullMember):
    """The inbox read asked for no standby review."""

    def review(self, comms: BusContext, thread: str) -> NoStandbyReview:
        return NoStandbyReview()


@dataclass(frozen=True, kw_only=True)
class CommsInboxTool(MessagesArea, ShortListed, NativeToolRequest):
    label = "Comms Inbox"
    description = (
        "Fetch one oldest-first page of messages no harness attempted and no native input took, "
        "and the unresolved input attempts, for a thread. Optional target limits the conversation. "
        "Reading records nothing: a message leaves the page when its harness takes it, never "
        "because a page showed it, and human read markers are never touched. remaining counts "
        "the untaken messages after this page. One oversized message is returned alone for "
        "progress. Unresolved inputs remain UNKNOWN and are not paged; each is listed by its "
        "target, input ID and status. A bus input's ID names its bus sequence, where its body "
        "stays; a direct input has no bus row, and comms_input_delivery shows every "
        "unresolved input with its text. For standby, supply standby "
        "(goal_id and wait_for) to get standby_review: exact eligible keys and messages, "
        "already reviewed entries, and excluded owner/other-dependency inputs."
    )
    thread: Annotated[str, *tool_field("Thread name")]
    target: Annotated[str, *tool_field("Channel or peer conversation")] = AnyChannel.address()
    limit: Annotated[int, *tool_field("Maximum messages in this page; must be positive")] = (
        100
    )
    standby: Annotated[
        StandbyRequest | NoStandby, *tool_field("Goal and dependencies to review")
    ] = NoStandby()
    after: Annotated[
        TakenInputPosition,
        *tool_field("Continue after this taken message; default oldest, or {after_seq: 0} for newest first"),
    ] = TakenInputStart()
    wait: Annotated[
        InboxWait, *tool_field("Seconds to wait for a first message; default answer now")
    ] = NoWait()

    def apply(self, comms: BusContext, caller: ToolCaller) -> InboxPageRead:
        thread = self.thread
        review = self.standby.review(comms, thread)
        page = self.page(comms)
        return InboxPageRead(
            page.page.messages, page.remaining, tuple(comms.goals.unresolved_inputs(thread)),
            standby_review=review,
        )

    def page(self, comms: BusContext) -> InboxPage:
        return self.waited(comms, comms.bus.inbox_at)

    def messages(self, comms: BusContext) -> tuple[Message, ...]:
        """The messages alone: a reader that shows no unresolved inputs and no remainder need
        not project them."""
        return self.waited(comms, comms.bus.untaken_at).page.messages

    def waited[Page: DisplayedMessagePage](self, comms: BusContext, read: Callable[..., Page]) -> Page:
        if not (target := self.target.strip()):
            raise ToolRefusedError("An inbox target cannot be empty.")
        return self.wait.read(comms.bus.bus, lambda: read(
            self.thread, comms.registry.snapshot(), CommandTarget.named(target),
            after=self.after, bounds=PageBounds(limit=self.limit),
        ))


@dataclass(frozen=True)
class DeliveryAcknowledged(ToolResult):
    """The received messages whose receipt state this thread recorded."""

    thread: str
    acknowledged: tuple[MessageReference, ...]
    status: type[DeliveryReceiptChoice] = ReadReceiptChoice

    def compact_text(self) -> str:
        if not self.acknowledged:
            return f"Acked {self.thread} ({self.status.declared_name}): none"
        tail = f" (through {self.acknowledged[-1].name})"
        return f"Acked {self.thread} ({self.status.declared_name}): {len(self.acknowledged)} msgs{tail}"


@dataclass(frozen=True, kw_only=True)
class CommsAckTool(MessagesArea, ThreadToolRequest, declared_name="comms_ack"):
    label = "Acknowledge Delivery"
    description = (
        "Say what you will do with messages you received: answering (it becomes Answered when "
        "your reply lands) or not_answering. Reading a message is not an answer; the sender "
        "sees which you chose."
    )
    messages: Annotated[
        tuple[NamedMessageReference, ...],
        *tool_field("Received message references (seq-message_id) to acknowledge"),
    ]
    status: Annotated[
        type[ExplicitReceiptChoice],
        *tool_field("answering or not_answering"),
    ]

    def apply(self, comms: BusContext, caller: ThreadCaller) -> DeliveryAcknowledged:
        thread = caller.own_thread()
        acknowledged = comms.messaging.acknowledge_deliveries(
            thread, self.messages, bridge=RemoteWatchHistory, status=self.status,
        )
        return DeliveryAcknowledged(thread, acknowledged, status=self.status)
