"""Portable conversation snapshots from the thread's retained transcript."""

from __future__ import annotations

from pathlib import Path

from agent_comms.execution.imported_messages import ImportLimits
from agent_comms.execution.importing import ImportBuffer, ImportSnapshot
from agent_comms.execution.transcript_sources import LatestPage, PagePosition
from agent_comms.installer.harness_install import Harness
from agent_comms.transcript.transcripts import Transcripts


def bus_transcript_import_snapshot(
    transcripts: Transcripts, thread: str, harness: type[Harness], project: Path,
    limits: ImportLimits,
) -> ImportSnapshot:
    buffer = ImportBuffer(limits)
    position: PagePosition = LatestPage()
    while True:
        page = transcripts.capture_page_read(thread, position=position).read()
        if not buffer.add_older(page.events) or not page.has_older:
            break
        position = page.before.earlier_page()
    buffer.source_id, buffer.project = thread, str(project)
    return buffer.snapshot(harness)
