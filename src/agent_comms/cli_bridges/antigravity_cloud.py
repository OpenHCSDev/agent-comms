"""Local journal for Antigravity cloud VMs that write no native `transcript.jsonl`.

Antigravity Remote Agent cloud sandboxes expose a brain directory under
`~/.gemini/jetski/brain/*/*/*/<conversation_id>/.system_generated/` and/or
`JULES_SESSION_ID`, but do not write `.system_generated/logs/transcript.jsonl`
inside the VM. `CloudAntigravityJournal` owns the single stdlib-only local
JSONL journal (in the exact `AntigravityRecord` wire shape) so `wait_log`,
`comms_mcp`, and `AntigravityFollowedTranscript` share one path, one persistent
`SessionLedger` identity, and zero heavy imports.
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import ClassVar


@dataclass(frozen=True, slots=True)
class CloudAntigravityJournal:
    """Append-only `AntigravityRecord` JSONL journal for a cloud Antigravity session."""

    path: Path
    session_id: str

    CLOUD_FILENAME: ClassVar[str] = "cloud_transcript.jsonl"
    NATIVE_GLOBS: ClassVar[tuple[str, ...]] = (
        ".gemini/antigravity-cli/brain/*/.system_generated/logs/transcript.jsonl",
        ".gemini/antigravity/brain/*/.system_generated/logs/transcript.jsonl",
        ".gemini/antigravity-ide/brain/*/.system_generated/logs/transcript.jsonl",
        ".gemini/jetski/brain/*/*/*/*/.system_generated/logs/transcript.jsonl",
    )
    CLOUD_BRAIN_GLOB: ClassVar[str] = ".gemini/jetski/brain/*/*/*/*/.system_generated"
    COMMAND_OUTPUT_MARKER: ClassVar[str] = "Command output:\n"

    @classmethod
    def _has_native_transcript(cls, base: Path) -> bool:
        return any(
            candidate.is_file()
            for pattern in cls.NATIVE_GLOBS
            for candidate in base.glob(pattern)
        )

    @classmethod
    def active(
        cls,
        *,
        home: Path | None = None,
        session_id: str | None = None,
    ) -> CloudAntigravityJournal | None:
        """Return the active cloud journal when no native `transcript.jsonl` exists.

        Returns `None` on local Antigravity installations (which write a real
        `transcript.jsonl`) and on non-Antigravity hosts.
        """
        base = home or Path.home()
        if cls._has_native_transcript(base):
            return None

        brain_dirs = tuple(
            path for path in base.glob(cls.CLOUD_BRAIN_GLOB) if path.is_dir()
        )
        if brain_dirs:
            newest = max(brain_dirs, key=lambda path: path.stat().st_mtime)
            conv_id = newest.parent.name
            return cls(
                path=newest / "logs" / cls.CLOUD_FILENAME,
                session_id=conv_id,
            )

        resolved_session = (
            session_id
            if session_id is not None
            else (os.environ.get("JULES_SESSION_ID", "").strip() if home is None else "")
        )
        if resolved_session:
            return cls(
                path=(
                    base
                    / ".local"
                    / "state"
                    / "agent-comms"
                    / "cloud-transcripts"
                    / f"{resolved_session}.jsonl"
                ),
                session_id=resolved_session,
            )
        return None

    def ensure_exists(self) -> Path:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.exists():
            self.path.touch()
        return self.path

    @staticmethod
    def _stamp() -> tuple[int, str]:
        return time.time_ns(), datetime.now(UTC).isoformat()

    def _append(self, record: dict[str, object]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        line = (json.dumps(record, separators=(",", ":")) + "\n").encode("utf-8")
        fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        try:
            os.write(fd, line)
        finally:
            os.close(fd)

    def record_wake(self, chunk: str) -> None:
        """Record a delivered bus wake chunk as a `SYSTEM_MESSAGE` so the watch confirms
        delivery (`sent -> received`) and opens the active turn on the bus."""
        if not chunk.strip():
            return
        step_index, created_at = self._stamp()
        self._append({
            "type": "SYSTEM_MESSAGE",
            "step_index": step_index,
            "created_at": created_at,
            "content": f"{self.COMMAND_OUTPUT_MARKER}{chunk}",
        })

    def record_tool_start(self, name: str, args: dict[str, object]) -> None:
        """Record an outgoing tool call so the bus shows live `working: <tool>` activity."""
        step_index, created_at = self._stamp()
        self._append({
            "type": "PLANNER_RESPONSE",
            "step_index": step_index,
            "created_at": created_at,
            "tool_calls": [{"name": name, "args": args}],
        })

    def record_tool_end(self, ok: bool, content: str) -> None:
        """Record a completed tool call so the bus transitions cleanly to `thinking`."""
        step_index, created_at = self._stamp()
        record: dict[str, object] = {
            "type": "GENERIC",
            "step_index": step_index,
            "created_at": created_at,
            "status": "DONE" if ok else "ERROR",
        }
        snippet = content[:4000]
        if ok:
            record["content"] = snippet
        else:
            record["error"] = snippet
        self._append(record)

    def record_turn_idle(self) -> None:
        """Record that the cloud session has finished its turn and is waiting for input."""
        step_index, created_at = self._stamp()
        self._append({
            "type": "TURN_IDLE",
            "step_index": step_index,
            "created_at": created_at,
        })

    WATCH_LOG_MARKER: ClassVar[str] = "Watching your inbox;"

    @property
    def tasks_dir(self) -> Path | None:
        """Sibling `.system_generated/tasks` directory on cloud Antigravity VMs, if present."""
        if self.path.name != self.CLOUD_FILENAME:
            return None
        candidate = self.path.parent.parent / "tasks"
        return candidate if candidate.is_dir() else None

    @classmethod
    def for_journal_path(cls, path: Path) -> CloudAntigravityJournal | None:
        """Return a journal handle when `path` is a cloud journal file, else `None`."""
        if path.name != cls.CLOUD_FILENAME:
            return None
        parts = path.parts
        conv_id = path.stem
        if ".system_generated" in parts:
            idx = parts.index(".system_generated")
            if idx > 0:
                conv_id = parts[idx - 1]
        return cls(path=path, session_id=conv_id)

    def record_task_output(self, task_name: str, output: str) -> bool:
        """Mirror one completed cloud `run_command` task log into the journal as a tool call.

        Skips empty logs and `inbox-watch` daemon logs so watch chatter is never echoed back.
        """
        cleaned = output.strip()
        if not cleaned or self.WATCH_LOG_MARKER in cleaned:
            return False
        self.record_tool_start("run_command", {"task": task_name})
        self.record_tool_end(True, cleaned)
        return True
