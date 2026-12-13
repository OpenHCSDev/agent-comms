"""Stdlib-only fast-path entry point for Antigravity lifecycle hooks (`hooks.json`).

Antigravity runs hooks synchronously on every invocation and tool call. When the session's
rule deal is already open and no `CHECKPOINT` compaction line was appended to `transcriptPath`
since the last check, this module answers immediately with standard-library I/O alone (~15 ms)
without importing Core. On startup, while a deal is open, or whenever `CHECKPOINT` appears in
the transcript tail, it hands off to `agent_comms.cli_bridges.antigravity_rule_gate`.
"""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Mapping
from pathlib import Path

ANTIGRAVITY_HOOK_NAME = "agent-comms-rule-gate"
_CHECKPOINT_MARKER = b'"CHECKPOINT"'
_TOOL_FAST_EVENTS = frozenset({"PreToolUse", "PostToolUse"})
_FAST_EVENTS = frozenset({"PreInvocation", "PreToolUse", "PostToolUse"})


def hook_entry(command: str) -> dict[str, object]:
    """The named `hooks.json` entry for session, invocation, tool, and stop events."""
    handler = {"type": "command", "command": command}
    return {
        "SessionStart": [handler],
        "Stop": [handler],
        "PreInvocation": [handler],
        "PreToolUse": [{"matcher": "*", "hooks": [handler]}],
        "PostToolUse": [{"matcher": "*", "hooks": [handler]}],
    }


def _stem(payload: Mapping[str, object]) -> Path | None:
    transcript = payload.get("transcriptPath")
    if isinstance(transcript, str) and transcript:
        return Path(transcript).expanduser().with_suffix("")
    artifact = payload.get("artifactDirectoryPath")
    if isinstance(artifact, str) and artifact:
        return Path(artifact).expanduser() / "rule-deal"
    return None


def _workspace_key(payload: Mapping[str, object]) -> list[str]:
    raw_cwd = payload.get("cwd")
    cwd = str(Path(raw_cwd).expanduser()) if isinstance(raw_cwd, str) and raw_cwd else str(Path.cwd())
    raw_ws = payload.get("workspacePaths")
    workspaces = (
        [str(Path(item).expanduser()) for item in raw_ws if isinstance(item, str) and item]
        if isinstance(raw_ws, list | tuple)
        else []
    )
    return [cwd, *workspaces]


def _has_checkpoint_record(chunk: bytes) -> bool:
    """Only an actual Antigravity CHECKPOINT record busts the fast path, not tool output text."""
    if _CHECKPOINT_MARKER not in chunk:
        return False
    for line in chunk.splitlines():
        if _CHECKPOINT_MARKER not in line:
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            return True
        if isinstance(record, Mapping) and record.get("type") == "CHECKPOINT":
            return True
    return False


def _atomic_write_json(path: Path, payload: Mapping[str, object]) -> None:
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(payload), encoding="utf-8")
    os.replace(tmp, path)


def _fast_path(payload: Mapping[str, object]) -> dict[str, object] | None:
    event = payload.get("hookEventName")
    if not isinstance(event, str) or event not in _FAST_EVENTS:
        return None
    stem = _stem(payload)
    if stem is None:
        return None
    cursor_path = stem.with_suffix(".agy-checkpoint.json")
    deal_path = stem.with_suffix(".deal.json")
    try:
        cursor = json.loads(cursor_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(cursor, dict):
        return None
    if cursor.get("bypass") is True and not deal_path.exists():
        if cursor.get("workspace_key") == _workspace_key(payload):
            return {"decision": "allow"} if event == "PreToolUse" else {}
        return None
    # Team workspaces always hand non-tool events (PreInvocation) to Core so compaction
    # recovery, mid-turn context-threshold rule refreshes (Redeals), watcher assignments,
    # owner bus steering, and goal updates can return injectSteps before each model call.
    if event not in _TOOL_FAST_EVENTS:
        return None
    try:
        deal_mtime_ns = deal_path.stat().st_mtime_ns
    except OSError:
        return None
    if not cursor.get("gate_open"):
        return None
    if cursor.get("deal_mtime_ns") != deal_mtime_ns:
        return None
    transcript_raw = payload.get("transcriptPath")
    if isinstance(transcript_raw, str) and transcript_raw:
        transcript = Path(transcript_raw).expanduser()
        try:
            size = transcript.stat().st_size
            prev = int(cursor.get("transcript_size", 0))
            if size < prev:
                return None
            if size > prev:
                with transcript.open("rb") as fh:
                    fh.seek(prev)
                    chunk = fh.read(size - prev)
                last_nl = chunk.rfind(b"\n")
                if last_nl < 0:
                    if _CHECKPOINT_MARKER in chunk:
                        return None
                    return {"decision": "allow"} if event == "PreToolUse" else {}
                complete = chunk[: last_nl + 1]
                trailing = chunk[last_nl + 1 :]
                if _CHECKPOINT_MARKER in trailing or _has_checkpoint_record(complete):
                    return None
                cursor["transcript_size"] = prev + last_nl + 1
                _atomic_write_json(cursor_path, cursor)
        except (OSError, ValueError):
            return None
    return {"decision": "allow"} if event == "PreToolUse" else {}


def main() -> int:
    try:
        raw = sys.stdin.read()
        payload = json.loads(raw) if raw.strip() else {}
    except json.JSONDecodeError:
        payload = {}
    if not isinstance(payload, dict):
        payload = {}
    answer = _fast_path(payload)
    if answer is None:
        from agent_comms.cli_bridges.antigravity_rule_gate import handle_hook
        from agent_comms.execution.launch_root import LaunchRoot
        from agent_comms.installer.active_route import ActiveRoute

        try:
            LaunchRoot.startup([], ActiveRoute.published_launch)
        except (OSError, ValueError, RuntimeError):
            pass
        answer = handle_hook(payload)
    sys.stdout.write(json.dumps(answer) + "\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
