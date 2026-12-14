"""Lightweight event-driven watcher for persistent inbox-watch log files.

Uses `ChangedSources` (`agent_comms.storage.native_changes`) directly without importing Core's
`Bus`, `aiohttp`, or full `inbox_watch_client` stack, cutting `--wait-log` startup from ~3.2s
and ~123 MB RSS down to ~0.2s and ~32 MB RSS.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from agent_comms.cli_bridges.antigravity_cloud import CloudAntigravityJournal
from agent_comms.cli_bridges.watch_lines import MonitorLines
from agent_comms.storage.native_changes import ChangedSources, FileSource

_PTY_CRLF_RE = re.compile(r"\r+\n")


def _log_cursor_path(target: Path) -> Path:
    return target.with_name(f"{target.name}.cursor")


def _read_log_cursor(cursor_path: Path) -> tuple[int, int] | None:
    try:
        raw = json.loads(cursor_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(raw, dict):
        return None
    inode = raw.get("inode")
    offset = raw.get("offset")
    if isinstance(inode, int) and isinstance(offset, int) and offset >= 0:
        return (inode, offset)
    return None


def _write_log_cursor(cursor_path: Path, inode: int, offset: int) -> None:
    tmp = cursor_path.with_name(f".{cursor_path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps({"inode": inode, "offset": offset}), encoding="utf-8")
    os.replace(tmp, cursor_path)


@dataclass
class LogGrowthState(MonitorLines):
    """Tracks one watch log's `(inode, offset)` cursor and reads newly appended text."""

    target: Path
    offset: int | None = None
    cur_inode: int | None = None
    pos: int = 0

    @property
    def cursor_path(self) -> Path:
        return _log_cursor_path(self.target)

    def poll(self) -> str | None:
        try:
            source = self.target.open('rb')
        except FileNotFoundError:
            return None
        with source:
            stat = os.fstat(source.fileno())
            self.position(stat)
            source.seek(self.pos)
            chunk, end = self.batch(source)
        if end == self.pos:
            return None
        _write_log_cursor(self.cursor_path, stat.st_ino, end)
        self.pos = end
        return chunk

    def position(self, stat: os.stat_result) -> None:
        if self.cur_inode is None:
            self.cur_inode = stat.st_ino
            saved = _read_log_cursor(self.cursor_path)
            if saved is not None:
                if saved[0] == self.cur_inode and saved[1] <= stat.st_size:
                    self.pos = saved[1] if self.offset is None else min(self.offset, saved[1])
                else:
                    self.pos = 0
            elif self.offset is not None:
                self.pos = min(self.offset, stat.st_size)
                _write_log_cursor(self.cursor_path, self.cur_inode, self.pos)
            else:
                self.pos = 0
        cur = stat.st_size
        if stat.st_ino != self.cur_inode or cur < self.pos:
            self.cur_inode = stat.st_ino
            self.pos = 0

    @classmethod
    def batch(cls, source: BinaryIO) -> tuple[str, int]:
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


def wait_for_log_growth_sync(
    path: Path,
    *,
    offset: int | None = None,
    journal: CloudAntigravityJournal | None = None,
) -> str:
    """Block on native inotify until `path` grows, then return normalized appended text."""
    target = path.expanduser()
    state = LogGrowthState(target, offset=offset)
    active_journal = journal if journal is not None else CloudAntigravityJournal.active()
    if active_journal is not None:
        active_journal.record_turn_idle()
    with ChangedSources(FileSource(target)) as changes:
        while True:
            changes.changes()
            if (chunk := state.poll()) is not None:
                if active_journal is not None:
                    active_journal.record_wake(chunk)
                return chunk
            changes.block_until_change(60.0)


async def wait_for_log_growth(
    path: Path,
    *,
    offset: int | None = None,
    journal: CloudAntigravityJournal | None = None,
) -> str:
    """Async event-driven wrapper over `ChangedSources` for waiting on a watch log."""
    target = path.expanduser()
    state = LogGrowthState(target, offset=offset)
    active_journal = journal if journal is not None else CloudAntigravityJournal.active()
    if active_journal is not None:
        active_journal.record_turn_idle()
    loop = asyncio.get_running_loop()
    ready = asyncio.Event()
    with ChangedSources(FileSource(target)) as changes:
        loop.add_reader(changes.fd, ready.set)
        try:
            while True:
                ready.clear()
                changes.changes()
                if (chunk := state.poll()) is not None:
                    if active_journal is not None:
                        active_journal.record_wake(chunk)
                    return chunk
                await ready.wait()
        finally:
            loop.remove_reader(changes.fd)
