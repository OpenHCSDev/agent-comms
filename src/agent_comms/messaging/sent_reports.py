"""Publication answers captured on their source before crossing a process boundary."""

from abc import ABC, abstractmethod
from collections.abc import Iterable
from dataclasses import dataclass

from agent_comms.messaging.sent_message import PublishedSentMessage
from agent_comms.transcript.transcript_events import SentTranscript


@dataclass(frozen=True)
class SentReportResolution:
    report: SentTranscript
    answer: SentTranscript | PublishedSentMessage


class ResolvesSentReports(ABC):
    """A Send report is qualified against one owner's publication evidence."""

    __slots__ = ()

    @abstractmethod
    def resolve_sent(
        self, messages: tuple[SentTranscript, ...],
    ) -> tuple[SentTranscript | PublishedSentMessage, ...]: ...

    def resolve_sent_messages(
        self, reports: Iterable[SentTranscript],
    ) -> dict[SentTranscript, SentTranscript | PublishedSentMessage]:
        reports = tuple(reports)
        return dict(zip(reports, self.resolve_sent(reports), strict=True))

    def capture_sent_reports(self, reports: Iterable[SentTranscript]) -> tuple[SentReportResolution, ...]:
        return tuple(SentReportResolution(report, answer)
                     for report, answer in self.resolve_sent_messages(reports).items())


