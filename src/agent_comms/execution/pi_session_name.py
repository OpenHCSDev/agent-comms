"""Append Pi v3 ``session_info`` entries when a thread is renamed."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, ValidationError

_HEADER_KIND = "session"
_INFO_KIND = "session_info"


class _PiJournalEntry(BaseModel):
    model_config = ConfigDict(extra="ignore")

    kind: str = Field(alias="type")
    id: str | None = None
    version: int | None = None
    name: str | None = None

    def is_v3_header(self) -> bool:
        return self.kind == _HEADER_KIND and self.version == 3

    def next_parent_id(self, current: str | None) -> str | None:
        return self.id if self.id is not None else current

    def next_name(self, current: str | None) -> str | None:
        if self.kind == _INFO_KIND and self.name is not None:
            return self.name
        return current


def sync_pi_session_name(path: Path, name: str) -> None:
    """Append a Pi v3 ``session_info`` entry when ``path`` is a Pi session file."""
    if not name or not path.is_file():
        return
    if path.suffix != ".jsonl":
        return
    try:
        raw_lines = [line for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    except (OSError, UnicodeDecodeError):
        return
    if not raw_lines:
        return
    try:
        entries = [_PiJournalEntry.model_validate_json(raw) for raw in raw_lines]
    except ValidationError:
        return
    if not entries[0].is_v3_header():
        return
    last_id: str | None = None
    last_name: str | None = None
    for entry in entries[1:]:
        last_id = entry.next_parent_id(last_id)
        last_name = entry.next_name(last_name)
    if last_name == name:
        return
    record = {
        "type": _INFO_KIND,
        "id": uuid.uuid4().hex[:8],
        "parentId": last_id,
        "timestamp": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "name": name,
    }
    try:
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
    except OSError:
        return
