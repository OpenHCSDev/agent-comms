"""Claude Monitor wire frames, routes, and delivered-frame rendering."""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Callable
from functools import cached_property
from pathlib import Path

from metaclass_registry.declared_family import UnknownFamilyMember

from agent_comms.cli_bridges.harness_delivery_states import MonitorEvidence, TakingLedger
from agent_comms.cli_bridges.shared import (
    MONITOR_FRAME,
    DeliveredMonitorFrame,
    ForeignMonitorFrame,
    MonitorAttachment,
    MonitorFrame,
    MonitorIncomingFrame,
    MonitorPart,
    MonitorProtocolFrame,
    MonitorReadFile,
    MonitorRoute,
    ObservedMonitor,
    TranscriptConfirmsDelivery,
)
from agent_comms.cli_bridges.wire_models import WireReference
from agent_comms.messaging.message_reference import MessageReference
from agent_comms.nominal.field_codec import MalformedRecord


class ClaudeMonitorFrame(MonitorIncomingFrame):
    """Claude Monitor caps lines at 500 and joined batches at 3000 UTF-16 units, trims every
    line and drops one left empty. A message is shown as written across the lines of one
    batch when the batch holds it, wrapped under the line cap; any other goes to a file."""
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

    @classmethod
    def file_saved_notice(cls, position: int, message: MessageReference, path: Path,
                          mime_type: str, size: int) -> str:
        return (f'File {position} of {message.name} is on your disk: {path} '
                f'({mime_type}, {size} bytes). Read that path to see it.')

    @classmethod
    def file_corrupt_notice(cls, position: int, message: MessageReference, name: str) -> str:
        return (f'File {position} of {message.name} ({name}) did not arrive '
                'whole and was not kept; comms_message_file still reads it.')

    @staticmethod
    def units(line: str) -> int:
        return len(line.encode('utf-16-le')) // 2

    @cached_property
    def shown_lines(self) -> tuple[str, ...]:
        """The header and body lines, with any line Monitor would cut wrapped after its last
        space inside the cap, or at the cap when there is none, and blank lines guarded."""
        return tuple(self.guarded(piece) for line in self.text.split('\n')
                     for piece in self.wrapped(line))

    @classmethod
    def guarded(cls, line: str) -> str:
        return line if line.strip() else cls.GUARD

    @classmethod
    def wrapped(cls, line: str) -> tuple[str, ...]:
        pieces: list[str] = []
        while cls.units(line) > cls.EVENT_CHARS:
            end = cls.EVENT_CHARS
            while cls.units(line[:end]) > cls.EVENT_CHARS:
                end -= 1
            space = line.rfind(' ', 0, end)
            cut = space + 1 if space > 0 else end
            pieces.append(line[:cut])
            line = line[cut:]
        return (*pieces, line)

    @cached_property
    def whole_part(self) -> MonitorPart:
        """The one part an inline event shows: the whole message."""
        return MonitorPart.model_validate(dict(
            id=self.message.message_id, sender=self.message.sender, number=1, total=1,
            body=self.message.body))

    @cached_property
    def observed(self) -> tuple[str, ...]:
        """The event as a transcript records it: Monitor trims each line's end."""
        return tuple(line.rstrip() for line in self.shown_lines)

    def shown_evidence(self, ledger: TakingLedger) -> MonitorEvidence:
        """An inline event waits for its one part and records what it was shown as; a message
        sent as a file waits for each slice a Read of it shows."""
        if self.fits_one_event:
            return ledger.shown(self.observed)
        return super().shown_evidence(ledger)

    def shown_inline(self) -> str:
        return '\n'.join(self.shown_lines)

    @cached_property
    def fits_one_event(self) -> bool:
        return self.units(self.shown_inline()) <= self.BATCH_CHARS and self.shows_safely_inline

    @property
    def shows_safely_inline(self) -> bool:
        """Each shown line is a line of the event, and the transcript decoder reads every line:
        a body line that would read as a header or one of our frames goes to the file, where
        nothing decodes it. Monitor trims a line's indent, so an indented body goes there too,
        where a reader copies it byte for byte. The transcript records every other character
        verbatim inside an XML envelope, which cannot hold a control character raw and reads a
        CR as a line break, so a body with one of those goes to the file as well."""
        return not any(self.claims(line) or line[:1].isspace() or self.XML_UNSAFE.search(line)
                       for line in self.shown_lines[1:])

    @cached_property
    def slices(self) -> tuple[str, ...]:
        """The body as file lines: each keeps its own LF, so joined they are the body. Only a
        line longer than Read can show is cut, because Read cannot page within one line."""
        return tuple(
            line[start:start + self.READ_LINE_CHARS]
            for line in re.findall(r'[^\n]*\n|[^\n]+', self.message.body)
            for start in range(0, len(line), self.READ_LINE_CHARS)
        )

    @cached_property
    def parts(self) -> tuple[str, ...]:
        return (self.text,) if self.fits_one_event else self.slices

    @cached_property
    def export_lines(self) -> tuple[str, ...]:
        """The readable message: who sent it, its lines as written, then what every shown
        message carries under its body (`tail`). The export once listed the header and body
        on its own, so a long message named none of its files."""
        return (self.header.removesuffix('\n'), *(part.removesuffix('\n') for part in self.slices),
                *self.tail.split('\n')[1:])

    def read_parts(self, rows: tuple[tuple[int, str], ...]) -> tuple[MonitorPart, ...]:
        """The parts a Read showed, judged against the bus message and never decoded from the
        file. Any shown row that is not this message's line at that number confirms nothing.
        Only one empty row right after the final LF is Read's terminator. The header above
        the body and the tail under it are shown, and are no part of the body."""
        lines = self.export_lines
        shown = rows[:-1] if rows and rows[-1] == (len(lines) + 1, '') else rows
        if any(not 1 <= number <= len(lines) or lines[number - 1] != text for number, text in shown):
            return ()
        return tuple(MonitorPart.model_validate(dict(
                         id=self.message.message_id, sender=self.message.sender,
                         number=number - 1, total=len(self.slices),
                         body=self.slices[number - 2]))
                     for number, _ in shown if 1 < number <= len(self.slices) + 1)

    def event(self, exports: Path) -> tuple[int, str]:
        """The message's one Monitor event and the reservation it fills. A body one batch holds
        goes inline. Any larger body is the private file the one notice names, whole and
        readable, so no piece reaches the model on its own."""
        if self.fits_one_event:
            return 1, self.shown_inline()
        notice = MonitorReadFile.naming(exports, self.message.reference)
        line = notice.model_dump_json()
        if self.units(line) > self.EVENT_CHARS:
            raise ValueError(f'The read notice for {self.message.message_id} exceeds one '
                             f'Monitor event: {notice.path}')
        notice.export(self.export_lines)
        return notice.reservation, line

    async def emit_to(self, attachment: MonitorAttachment, window_bytes: int, exports: Path) -> None:
        number, line = await asyncio.to_thread(self.event, exports)
        await attachment.emit(self.message.message_id, number, line, window_bytes)

    @classmethod
    def claims(cls, line: str) -> bool:
        """Whether the transcript decoder reads this line as one of ours rather than body text."""
        return (line.startswith((MonitorProtocolFrame.wire_prefix, cls.HEADER_PREFIX, *cls.WATCH_NOTICE_PREFIXES))
                or cls.FILE_NOTICE.match(line) is not None)

    @classmethod
    def decode_line(cls, line: str) -> MonitorFrame:
        """One line read alone: a header starts a shown message; old or unrelated monitor text,
        including truncated text, is a named foreign frame, and so is a frame of a kind this
        runtime does not declare (a newer writer's, such as a branch's monitor in a subagent's
        transcript the bridge follows): it is shown, never fatal to the bridge reading it."""
        if line.startswith(cls.HEADER_PREFIX):
            return cls.decode_header(line)
        if not line.startswith(MonitorProtocolFrame.wire_prefix):
            return ForeignMonitorFrame(text=line)
        try:
            value = json.loads(line)
        except json.JSONDecodeError:
            return ForeignMonitorFrame(text=line)
        try:
            MonitorFrame.member_named(MonitorFrame.tag_of(value))
        except UnknownFamilyMember:
            return ForeignMonitorFrame(text=line)
        return MONITOR_FRAME.validate_json(line)

    @classmethod
    def decode_header(cls, line: str) -> MonitorFrame:
        try:
            reference = MessageReference.named(line.rpartition(' · ')[2])
        except MalformedRecord:
            return ForeignMonitorFrame(text=line)
        return MonitorShown.model_validate(dict(reference=reference, lines=(line,)))

    @classmethod
    def decode_event(cls, event: str) -> tuple[MonitorFrame, ...]:
        """Monitor joins the lines of one batch with LF, and one batch can hold several of our
        messages: each line continues the frame before it, which a shown message does by taking
        it as body."""
        first, *rest = event.split('\n')
        frames: tuple[MonitorFrame, ...] = (cls.decode_line(first),)
        for line in rest:
            frames = (*frames[:-1], *frames[-1].continued(line, cls.decode_line))
        return frames


class ClaudeMonitorRoute(MonitorRoute):
    """A route whose reader is a Claude Code Monitor: its batch cap bounds the window."""

    frame_type = ClaudeMonitorFrame
    window_bytes = ClaudeMonitorFrame.BATCH_CHARS * 2


class MonitorShown(DeliveredMonitorFrame, declared_name='shown'):
    """A message shown inline: its lines as the transcript recorded them, header first. Wrapping
    and Monitor's trimming leave no body to decode, so the original is rendered again and
    compared, header and all; only an exact match proves the whole message reached the model."""

    reference: WireReference
    lines: tuple[str, ...]

    def continued(
        self, line: str, decode: Callable[[str], MonitorFrame],
    ) -> tuple[MonitorFrame, ...]:
        """A line that is none of ours is this message's next body line."""
        if ClaudeMonitorFrame.claims(line):
            return super().continued(line, decode)
        return (self.model_copy(update=dict(lines=(*self.lines, line))),)

    async def confirm(
        self, bridge: TranscriptConfirmsDelivery, record: ObservedMonitor,
    ) -> tuple[MessageReference, ...]:
        """The one whole part this event proves, confirmed as any other part; an event that is
        not exactly the original's rendering confirms nothing and says so. Only
        ClaudeMonitorFrame decodes a shown message, so it renders the original too."""
        identity = self.reference.message_id
        observed = tuple(line.rstrip() for line in self.lines)
        references: list[MessageReference] = []
        with bridge.uncertain_on_contention(identity):
            for delivery in await bridge.attempts(identity):
                message = await bridge.message(delivery.reference)
                if message is None:
                    continue
                whole = bridge.incoming_frame(message, await bridge.files_of(message)).whole_part
                references.extend(await delivery.monitor.confirm_shown(
                    bridge, delivery, observed, whole, record))
        return tuple(references)
