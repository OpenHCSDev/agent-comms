"""Append Pi v3 ``session_info`` entries when a thread is renamed."""

from __future__ import annotations

from pathlib import Path

from agent_comms.execution.native_entries import NativeEntry
from agent_comms.nominal.field_codec import MalformedRecord


def sync_pi_session_name(path: Path, name: str) -> None:
    """Append a Pi v3 ``session_info`` entry when ``path`` is a Pi session file."""
    if not name:
        return
    if path.suffix != ".jsonl" or not path.is_file():
        return
    try:
        raw_lines = [line for line in path.read_bytes().splitlines() if line.strip()]
    except OSError:
        return
    if not raw_lines:
        return
    try:
        entries = [NativeEntry.read(raw) for raw in raw_lines]
    except (MalformedRecord, ValueError):
        return
    entries[0].sync_session_name(path, name, entries[1:])
