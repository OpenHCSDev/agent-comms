"""Claude Code's stored session: one JSON entry per line at
`~/.claude/projects/<project folder>/<session id>.jsonl`, each entry naming the entry before it.
`claude --resume <session id>`, started in the project, continues it."""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from agent_comms.execution.imported_messages import ImportedMessage


class ClaudeProjects:
    """Where Claude Code keeps its sessions, one folder per project directory."""

    @staticmethod
    def root() -> Path:
        return Path.home() / ".claude/projects"

    @classmethod
    def folder(cls, project: Path) -> Path:
        """Claude Code names a project's folder by its path, every character that is not a
        letter or digit replaced by `-` (`/home/ts/.cache` -> `-home-ts--cache`)."""
        return cls.root() / re.sub(r"[^A-Za-z0-9]", "-", str(project))


@dataclass(frozen=True, slots=True)
class ClaudeSessionFile:
    """One Claude Code session of a project, named by its session id."""

    project: Path
    session_id: str

    @classmethod
    def fresh(cls, project: Path) -> ClaudeSessionFile:
        return cls(project, str(uuid.uuid4()))

    @property
    def path(self) -> Path:
        return ClaudeProjects.folder(self.project) / f"{self.session_id}.jsonl"

    def entries(self, messages: Iterable[ImportedMessage], at: datetime) -> Iterator[dict[str, object]]:
        timestamp = at.isoformat(timespec="milliseconds").replace("+00:00", "Z")
        parent: str | None = None
        for message in messages:
            entry_id = str(uuid.uuid4())
            yield {
                "parentUuid": parent, "isSidechain": False, "userType": "external",
                "cwd": str(self.project), "sessionId": self.session_id, "timestamp": timestamp,
                "type": message.claude_code_entry_type, "uuid": entry_id,
                "message": message.claude_code_message(),
            }
            parent = entry_id

    def write(self, messages: Iterable[ImportedMessage], at: datetime) -> Path:
        """Create the session; an existing one under this id is never overwritten."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("x", encoding="utf-8") as stream:
            for entry in self.entries(messages, at):
                stream.write(json.dumps(entry, ensure_ascii=False) + "\n")
        return self.path
