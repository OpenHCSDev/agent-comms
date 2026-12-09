"""A thread's history as the bus recorded it, whichever harness ran it: the source when the
harness kept no transcript of its own (an Antigravity ACP session keeps only its conversation
database)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from agent_comms.execution.importing import ImportBuffer, ImportSnapshot
from agent_comms.execution.imported_messages import ImportLimits
from agent_comms.execution.transcript_sources import LatestPage, PagePosition
from agent_comms.installer.harness_install import Harness
from agent_comms.transcript.transcripts import Transcripts


@dataclass(frozen=True, slots=True)
class BusTranscriptImport:
    """The newest bus transcript pages that fit the limits, read backwards from the latest."""

    transcripts: Transcripts
    thread: str

    def snapshot(self, harness: type[Harness], project: Path, limits: ImportLimits) -> ImportSnapshot:
        buffer = ImportBuffer(limits)
        position: PagePosition = LatestPage()
        while True:
            page = self.transcripts.capture_page_read(self.thread, position=position).read()
            if not buffer.add_older(page.events) or not page.has_older:
                break
            position = page.before.earlier_page()
        buffer.source_id, buffer.project = self.thread, str(project)
        return buffer.snapshot(harness)
