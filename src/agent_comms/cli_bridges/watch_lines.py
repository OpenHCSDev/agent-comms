"""Inbox line boundaries shared by the writer, log reader and transcript decoder."""

from __future__ import annotations

import json
import re
from typing import BinaryIO, Final

_PTY_CRLF_RE = re.compile(r"\r+\n")


class IncomingHeader:
    """Where an inline message starts."""
    HEADER = 'Comms in'
    HEADER_PREFIX = HEADER + ' · '


class MonitorLines(IncomingHeader):
    """Claude Monitor caps lines at 500 and joined batches at 3000 UTF-16 units, trims every
    line and drops one left empty. A message is shown as written across the lines of one
    batch when the batch holds it, wrapped under the line cap; any other goes to a file."""
    PROTOCOL: Final = 'agent-comms-monitor'
    wire_prefix = '{"protocol":' + json.dumps(PROTOCOL) + ','
    EVENT_CHARS = 500
    BATCH_CHARS = 3000
    READ_LINE_CHARS = 2000
    GUARD = '\u200b'
    """A blank line would vanish; a zero-width space keeps it and reads as nothing. Nobody
    copies a blank line, so the guard goes nowhere else: an indent would carry it into whatever
    a reader pastes, so an indented body is the file instead."""
    XML_UNSAFE = re.compile('[^\t\x20-퟿-�\U00010000-\U0010ffff]')
    """What a transcript's XML envelope cannot carry as written: control characters, CR and
    the two noncharacters."""

    FILE_NOTICE = re.compile(r'^File \d+ of \d+-[0-9a-f]{12} ')
    """A watch client's per-file arrival notice printed after its message event."""

    WATCHING = "Watching your inbox; each message arrives as an event."
    RECONNECTS_ALONE = "This watch reconnects on its own after a network reset."
    WAITS_FOR_MAINTENANCE = (
        "The bus is under maintenance, as during an install; this watch waits for "
        "it and reconnects on its own."
    )
    RUNTIME_REPLACED = (
        "Core was reinstalled, and this watch was running the old runtime, so it has "
        "stopped. Call comms_watch and start this again to watch on the new one."
    )
    WATCH_STOPPED = (
        "This thread was stopped on the bus. Do not call comms_watch again now: tell the "
        "person in one line that you were stopped, then stop. This session stays; when "
        "someone wakes it, connect again."
    )
    WATCH_DROPPED_PREFIX = "Your inbox watch "
    WORK_UNFOUND_PREFIX = "Your work will not show on the bus: "
    WORK_STOPPED_PREFIX = "Your work stopped reaching the bus: "
    WATCH_NOTICE_PREFIXES = (
        WATCHING,
        RECONNECTS_ALONE,
        WAITS_FOR_MAINTENANCE,
        RUNTIME_REPLACED,
        WATCH_STOPPED,
        WATCH_DROPPED_PREFIX,
        WORK_UNFOUND_PREFIX,
        WORK_STOPPED_PREFIX,
    )
    """Watch client lifecycle lines printed to the same log stream as messages."""

    @staticmethod
    def units(line: str) -> int:
        return len(line.encode('utf-16-le')) // 2

    @classmethod
    def claims(cls, line: str) -> bool:
        """Whether the transcript decoder reads this line as one of ours rather than body text."""
        return (line.startswith((cls.wire_prefix, cls.HEADER_PREFIX, *cls.WATCH_NOTICE_PREFIXES))
                or cls.FILE_NOTICE.match(line) is not None)

    @classmethod
    def read_batch(cls, source: BinaryIO) -> tuple[str, int]:
        """Stop before the first event that won't fit. Count normalized UTF-16 units
        for the reader, but save a byte offset in the original PTY log."""
        lines: list[str] = []
        start = boundary = source.tell()
        keep = used = 0
        inline = False
        while raw := source.readline():
            if not raw.endswith(b'\n'):
                # A writer is still appending. Don't consume a partial UTF-8 line or body.
                return ''.join(lines[:keep]), boundary
            line = _PTY_CRLF_RE.sub('\n', raw.decode('utf-8')).replace('\r', '\n')
            if not inline or cls.claims(line):
                keep, boundary = len(lines), source.tell() - len(raw)
                inline = line.startswith(cls.HEADER_PREFIX)
            used += cls.units(line)
            # The final print newline is not part of the event.
            if used - 1 > cls.BATCH_CHARS:
                if boundary == start:
                    raise ValueError(f'Inbox event at byte {start} exceeds the monitor batch limit')
                return ''.join(lines[:keep]), boundary
            lines.append(line)
            if not inline:
                keep, boundary = len(lines), source.tell()
        return ''.join(lines), source.tell()
