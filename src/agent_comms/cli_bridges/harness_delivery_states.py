"""What one harness delivery attempt established: its outcome family.

Kept below the coordinator tables in the import graph so the table that records
attempts can declare these families without importing the bridge transport.
"""

from __future__ import annotations

import sqlite3
from abc import abstractmethod
from dataclasses import dataclass, replace
from functools import partial
from typing import TYPE_CHECKING, ClassVar

from metaclass_registry.declared_family import DeclaredFamily

from agent_comms.cli_bridges.delivery_outcome import (
    DeliveredOutcome,
    FilteredOutcome,
    Outcome,
)
from agent_comms.coordination.assignment_states import AssignmentState
from agent_comms.execution.turn_item import NativeItemId, NativeTurnId
from agent_comms.messaging.message_reference import MessageReference
from agent_comms.messaging.notification_progress import (
    ConsumingProgress,
    DeliveryProgress,
    HarnessConsumedProgress,
    PassthroughConsumptionEvidence,
)
from agent_comms.nominal.field_codec import TranscriptRecordId
from agent_comms.storage.recorded_time import Timestamped
from agent_comms.nominal.text_digest import TextDigest

if TYPE_CHECKING:
    from agent_comms.cli_bridges.shared import (
        MonitorPart,
        MonitorReadFile,
        TranscriptBridge,
        TranscriptConfirmsDelivery,
    )
    from agent_comms.coordination.tables.harness_deliveries import HarnessDelivery


@dataclass(frozen=True)
class MonitorEvidence(PassthroughConsumptionEvidence, DeclaredFamily):
    """Unsent and terminal observations cannot accept another delivery."""

    async def confirm(self, bridge: TranscriptConfirmsDelivery, delivery: HarnessDelivery,
                      notification: MonitorPart, record: ObservedMonitor) -> tuple[MessageReference, ...]:
        return ()

    async def confirm_shown(self, bridge: TranscriptConfirmsDelivery, delivery: HarnessDelivery,
                            lines: tuple[str, ...], whole: MonitorPart,
                            record: ObservedMonitor) -> tuple[MessageReference, ...]:
        """An attempt already settled is never judged again: a transcript read again after a
        restart shows what this attempt already proved or refused."""
        return ()

    async def confirm_input(self, bridge: TranscriptBridge, delivery: HarnessDelivery,
                            text: str, record: ObservedBridgeInput) -> tuple[MessageReference, ...]:
        """A harness echoing input to an attempt already settled changes nothing."""
        return ()

    def evidence(self, recorded: type[Outcome]) -> tuple[type[Outcome], MonitorEvidence]:
        """The outcome this observation proves, with the observation that proves it; one that
        proves nothing leaves the recorded outcome."""
        return recorded, self

    def claim_handoff(self, state: AssignmentState) -> tuple[type[AssignmentState], ...]:
        return state.harness_handoff()

    def claim_steps(self, state: AssignmentState) -> tuple[type[AssignmentState], ...]:
        return ()

    def finished_with(self, export: MonitorReadFile) -> None:
        """A body without a complete original transcript proof keeps its export."""

    def taken_under(self, ledger: TakingLedger) -> bool:
        """Only a cloud watch's attempt names the ledger that took it; nothing else is replayed."""
        return False

    def ignored_references(self, reference: MessageReference) -> tuple[MessageReference, ...]:
        """Return ``reference`` only when this receipt explicitly settled Not answering."""
        del reference
        return ()


@dataclass(frozen=True)
class UnrecordedMonitor(MonitorEvidence):

    async def confirm_input(self, bridge: TranscriptBridge, delivery: HarnessDelivery,
                            text: str, record: ObservedBridgeInput) -> tuple[MessageReference, ...]:
        """Input a bridge sent before it recorded what it sent: the echo can neither prove nor
        refute it, so it settles once, with that reason, and is never judged again."""
        await bridge.record_mismatch(delivery, 'Sent before its bridge recorded what it sent')
        return ()


@dataclass(frozen=True)
class IgnoredMonitor(MonitorEvidence):
    """This recipient's direct-inbox backend dismissed a non-waking message without running a turn."""

    def consumed_progress(self, progress: DeliveryProgress) -> DeliveryProgress:
        return progress.ignored()

    def claim_handoff(self, state: AssignmentState) -> tuple[type[AssignmentState], ...]:
        return ()

    def claim_steps(self, state: AssignmentState) -> tuple[type[AssignmentState], ...]:
        return state.harness_ignore()

    def ignored_references(self, reference: MessageReference) -> tuple[MessageReference, ...]:
        return (reference,)


@dataclass(frozen=True)
class ReceivingMonitor(MonitorEvidence):
    total: int

    async def confirm(self, bridge: TranscriptConfirmsDelivery, delivery: HarnessDelivery,
                      notification: MonitorPart, record: ObservedMonitor) -> tuple[MessageReference, ...]:
        if notification.total != self.total:
            return ()
        parts = await bridge.observe_part(delivery, notification, record)
        if len(parts) != self.total:
            return ()
        message = await bridge.message(delivery.reference)
        if message is None:
            return ()
        if (''.join(part.body for part in parts) != message.body
                or any(part.sender != message.sender for part in parts)):
            await bridge.record_mismatch(delivery, 'Observed parts do not equal the original message')
            return ()
        await bridge.finish(delivery, partial(replace, outcome=DeliveredOutcome, monitor=record))
        return message.opening_references(bridge.transcript_thread)

    async def confirm_shown(self, bridge: TranscriptConfirmsDelivery, delivery: HarnessDelivery,
                            lines: tuple[str, ...], whole: MonitorPart,
                            record: ObservedMonitor) -> tuple[MessageReference, ...]:
        """An inline event a bridge showed before it recorded what it showed: nothing says what
        it emitted, so the event can neither prove nor refute it. It is settled once, with that
        reason, and never judged again."""
        await bridge.record_mismatch(delivery, 'Shown before its bridge recorded what it showed')
        return ()


@dataclass(frozen=True)
class EmittedRecord(MonitorEvidence, declared_name=None):
    """An attempt holding a digest of what its bridge put in front of the harness. What the
    harness shows back is judged against what was emitted, never against a rendering made
    later: the reply line names the bridge's runtime and its wording changes, so a later
    rendering drifts from what the session was given."""

    shown: str

    @staticmethod
    def digest(lines: tuple[str, ...]) -> str:
        return TextDigest.hex_of('\n'.join(lines))

    def emitted(self, lines: tuple[str, ...]) -> bool:
        return self.digest(lines) == self.shown


@dataclass(frozen=True)
class ShownMonitor(EmittedRecord, ReceivingMonitor):
    """An inline Monitor event awaiting the transcript, with what it was emitted as."""

    async def confirm_shown(self, bridge: TranscriptConfirmsDelivery, delivery: HarnessDelivery,
                            lines: tuple[str, ...], whole: MonitorPart,
                            record: ObservedMonitor) -> tuple[MessageReference, ...]:
        if not self.emitted(lines):
            await bridge.record_mismatch(delivery, 'Shown lines do not equal what was emitted')
            return ()
        return await self.confirm(bridge, delivery, whole, record)


@dataclass(frozen=True)
class SentInputMonitor(EmittedRecord):
    """Input sent to a harness that echoes it in its own transcript, with what was sent."""

    def remember_received(self, bridge: TranscriptBridge) -> None:
        """An instruction-bearing input retains its sources after the matching echo."""
        return

    async def confirm_input(self, bridge: TranscriptBridge, delivery: HarnessDelivery,
                            text: str, record: ObservedBridgeInput) -> tuple[MessageReference, ...]:
        if not self.emitted((text,)):
            await bridge.record_mismatch(delivery, 'Echoed input does not equal what was sent')
            return ()
        message = await bridge.message(delivery.reference)
        if message is None:
            return ()
        await bridge.finish(delivery, partial(replace, outcome=DeliveredOutcome, monitor=record))
        self.remember_received(bridge)
        return message.opening_references(bridge.transcript_thread)


class TakingLedger:
    """No ledger took this attempt: an old client's, or one taken before its ledger arrived.
    Its evidence names nothing, so nothing can prove it unshown and it is never sent again."""

    def receiving(self, total: int) -> MonitorEvidence:
        return ReceivingMonitor(total)

    def shown(self, lines: tuple[str, ...]) -> MonitorEvidence:
        """An inline event emitted as ``lines``: its one part, and what it was shown as."""
        return ShownMonitor(1, ShownMonitor.digest(lines))


@dataclass(frozen=True)
class PrintLedgerId(TakingLedger):
    """One client's printed ledger, born with its file: a ledger in a fresh container is
    another ledger, so its silence proves nothing about what the old one took."""

    token: str

    def receiving(self, total: int) -> MonitorEvidence:
        return LedgerReceivingMonitor(total, self)

    def shown(self, lines: tuple[str, ...]) -> MonitorEvidence:
        return LedgerShownMonitor(total=1, shown=ShownMonitor.digest(lines), ledger=self)


@dataclass(frozen=True)
class TakenUnderLedger(MonitorEvidence):
    ledger: PrintLedgerId

    def taken_under(self, ledger: TakingLedger) -> bool:
        return self.ledger == ledger


@dataclass(frozen=True)
class LedgerReceivingMonitor(TakenUnderLedger, ReceivingMonitor):
    """A message a cloud watch took under this ledger, awaiting every part: its one inline
    event, or each slice a Read of its export shows."""


@dataclass(frozen=True)
class LedgerShownMonitor(TakenUnderLedger, ShownMonitor):
    """An inline event a cloud watch took under this ledger, with what it was emitted as."""


@dataclass(frozen=True)
class MismatchedMonitor(MonitorEvidence):
    reason: str


class ObservedInputEvidence(MonitorEvidence, Timestamped, declared_name=None):
    """A complete original input observed in its harness, with its source retained."""

    def evidence(self, recorded: type[Outcome]) -> tuple[type[Outcome], MonitorEvidence]:
        """Only a complete, matching confirmation stores this, so the message entered context."""
        return DeliveredOutcome, self

    def consumed_progress(self, progress: DeliveryProgress) -> DeliveryProgress:
        return progress.model_consumed(HarnessConsumedProgress(self.at_ms))

    def claim_steps(self, state: AssignmentState) -> tuple[type[AssignmentState], ...]:
        return state.harness_delivery()

    def finished_with(self, export: MonitorReadFile) -> None:
        export.retire()

@dataclass(frozen=True)
class ObservedMonitor(ObservedInputEvidence):
    record_id: TranscriptRecordId
    timestamp: float


@dataclass(frozen=True)
class ObservedBridgeInput(ObservedInputEvidence):
    turn_id: NativeTurnId
    item_id: NativeItemId
    timestamp: float


@dataclass(frozen=True)
class AcknowledgedReceipt(ObservedInputEvidence):
    """The recipient model itself named this message on its own grant, proving the message
    entered its context when its harness writes no local transcript."""

    timestamp: float


@dataclass(frozen=True)
class AnsweringReceipt(ObservedInputEvidence):
    """The recipient explicitly chose to answer this message; sending a reply settles it to Answered."""

    timestamp: float

    def consumed_progress(self, progress: DeliveryProgress) -> DeliveryProgress:
        return progress.model_consumed(ConsumingProgress(self.at_ms))


class DeliveryReceiptChoice(DeclaredFamily, affix="ReceiptChoice"):
    """What receipt state a recipient records for a received message."""

    outcome: ClassVar[type[Outcome]]

    @classmethod
    @abstractmethod
    def monitor(cls, timestamp: float) -> MonitorEvidence: ...

    @classmethod
    def update_existing(
        cls,
        row: HarnessDelivery,
        timestamp: float,
        assignments: AssignmentStore,
        db: sqlite3.Connection,
    ) -> None:
        row.apply(
            partial(replace, outcome=cls.outcome, monitor=cls.monitor(timestamp)),
            assignments,
            db,
        )


class ReadReceiptChoice(DeliveryReceiptChoice):
    """Record that the message entered context without promising a reply."""

    outcome = DeliveredOutcome

    @classmethod
    def monitor(cls, timestamp: float) -> MonitorEvidence:
        return AcknowledgedReceipt(timestamp)


class ExplicitReceiptChoice(DeliveryReceiptChoice, declared_name=None):
    """An explicit answering/not-answering decision supersedes a plain Read receipt."""

    @classmethod
    def update_existing(
        cls,
        row: HarnessDelivery,
        timestamp: float,
        assignments: AssignmentStore,
        db: sqlite3.Connection,
    ) -> None:
        replace(
            row, outcome=cls.outcome, monitor=cls.monitor(timestamp),
        ).record(assignments, db)


class AnsweringReceiptChoice(ExplicitReceiptChoice):
    """Record that this recipient chose to answer; its committed reply flips this to Answered."""

    outcome = DeliveredOutcome

    @classmethod
    def monitor(cls, timestamp: float) -> MonitorEvidence:
        return AnsweringReceipt(timestamp)


class NotAnsweringReceiptChoice(ExplicitReceiptChoice):
    """Record that this recipient read the message and chose not to answer."""

    outcome = FilteredOutcome

    @classmethod
    def monitor(cls, timestamp: float) -> MonitorEvidence:
        del timestamp
        return IgnoredMonitor()
