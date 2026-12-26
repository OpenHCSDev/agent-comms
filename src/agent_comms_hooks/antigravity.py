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
import shutil
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

ANTIGRAVITY_HOOK_NAME = "agent-comms-rule-gate"
_CHECKPOINT_MARKER = b'"CHECKPOINT"'
_TOOL_FAST_EVENTS = frozenset({"PreToolUse", "PostToolUse"})
_FAST_EVENTS = frozenset({"PreInvocation", "PreToolUse", "PostToolUse"})
_MAX_EXPLORATORY_READ_STREAK = 12
_EXPLORATORY_SHELL_PREFIXES = ("rg ", "grep ", "git grep ", "sed -n ", "head ", "tail ", "cat ", "ls ")
_NON_PY_TARGET_MARKERS = (
    ".log",
    ".json",
    ".md",
    ".toml",
    ".yaml",
    ".yml",
    ".txt",
    ".system_generated/",
    "output.txt",
    "tasks/task-",
)
_RESET_COMMAND_TOKENS = ("nra ", "/nra ", "pytest", "git commit", "gh pr ")
_DEAL_PATH_MARKERS = (".agent-comms", ".deal", "audit.md")
_DEFAULT_ALLOW_BY_EVENT: Mapping[str, dict[str, object]] = {
    "PreToolUse": {"decision": "allow"},
    "PostToolUse": {},
}


@dataclass(frozen=True, slots=True)
class _FastCheckpointCursor:
    raw: Mapping[str, Any]
    bypass: bool
    gate_open: bool
    deal_mtime_ns: int
    transcript_size: int
    exploratory_streak: int
    workspace_key: object

    @classmethod
    def decode(cls, data: Mapping[str, Any]) -> _FastCheckpointCursor:
        return cls(
            raw=data,
            bypass=bool(data.get("bypass") is True),
            gate_open=bool(data.get("gate_open")),
            deal_mtime_ns=int(data.get("deal_mtime_ns") or 0),
            transcript_size=int(data.get("transcript_size") or 0),
            exploratory_streak=int(data.get("exploratory_streak") or 0),
            workspace_key=data.get("workspace_key"),
        )

    def to_json_dict(self) -> dict[str, object]:
        merged = dict(self.raw)
        merged["transcript_size"] = self.transcript_size
        merged["exploratory_streak"] = self.exploratory_streak
        return merged


@dataclass(frozen=True, slots=True)
class _FastToolDecision:
    allow: bool = True
    reason: str = ""
    streak_delta: int = 0
    reset_streak: bool = False

    def pre_reply(self, cursor: _FastCheckpointCursor) -> tuple[dict[str, object] | None, _FastCheckpointCursor]:
        if not self.allow:
            return ({"decision": "deny", "reason": self.reason}, cursor)
        if self.streak_delta > 0 and cursor.exploratory_streak >= _MAX_EXPLORATORY_READ_STREAK:
            return (
                {
                    "decision": "deny",
                    "reason": (
                        f"Read-spin circuit breaker ({cursor.exploratory_streak} consecutive file-slice/search calls without an edit or NRA query): "
                        "stop paging slices and query the structural graph via `nra_query` / `nra query` or apply your edit / `nra codemod` / `nra fix` batch."
                    ),
                },
                cursor,
            )
        return (None, cursor)

    def post_reply(self, cursor: _FastCheckpointCursor) -> tuple[dict[str, object] | None, _FastCheckpointCursor]:
        next_streak = 0 if self.reset_streak else cursor.exploratory_streak + self.streak_delta
        if next_streak == cursor.exploratory_streak:
            return (None, cursor)
        return (None, replace(cursor, exploratory_streak=next_streak))


_NEUTRAL_DECISION = _FastToolDecision()
_EXPLORATORY_DECISION = _FastToolDecision(streak_delta=1)
_RESET_DECISION = _FastToolDecision(reset_streak=True)

_EVENT_DECISION_APPLIERS: Mapping[
    str,
    Callable[[_FastToolDecision, _FastCheckpointCursor], tuple[dict[str, object] | None, _FastCheckpointCursor]],
] = {
    "PreToolUse": _FastToolDecision.pre_reply,
    "PostToolUse": _FastToolDecision.post_reply,
}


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


def _workspace_has_python_and_nra(payload: Mapping[str, object]) -> bool:
    if not shutil.which("nra") and not Path("/home/ts/.local/bin/nra").exists():
        return False
    for raw in _workspace_key(payload):
        root = Path(raw)
        if (root / "pyproject.toml").exists() or any(root.glob("*/*.py")):
            return True
    return False


def _targets_non_python_artifact(text: str) -> bool:
    return any(marker in text for marker in _NON_PY_TARGET_MARKERS)


def _is_blocked_python_rg(cmd: str) -> bool:
    if not cmd.startswith(("rg ", "git grep ")) or "# nra-exempt" in cmd:
        return False
    if "|" in cmd or "&&" in cmd:
        return False
    return not _targets_non_python_artifact(cmd)


def _judge_read_path_tool(args: Mapping[str, Any], _payload: Mapping[str, Any]) -> _FastToolDecision:
    target = str(args.get("Path") or "")
    if any(tok in target for tok in _DEAL_PATH_MARKERS):
        return _NEUTRAL_DECISION
    return _EXPLORATORY_DECISION


def _judge_exploratory_only(_args: Mapping[str, Any], _payload: Mapping[str, Any]) -> _FastToolDecision:
    return _EXPLORATORY_DECISION


def _judge_reset_only(_args: Mapping[str, Any], _payload: Mapping[str, Any]) -> _FastToolDecision:
    return _RESET_DECISION


def _judge_grep_search(args: Mapping[str, Any], payload: Mapping[str, Any]) -> _FastToolDecision:
    if not _workspace_has_python_and_nra(payload):
        return _EXPLORATORY_DECISION
    search_path = str(args.get("SearchPath") or "")
    includes = tuple(str(item) for item in (args.get("Includes") or ()))
    if _targets_non_python_artifact(search_path):
        return _EXPLORATORY_DECISION
    if includes and not any(".py" in pat for pat in includes):
        return _EXPLORATORY_DECISION
    return _FastToolDecision(
        allow=False,
        reason="Python symbol grep blocked: use `nra_query` MCP (or `nra query symbol|field|mro|reachers|owners`) instead of `grep_search` so dynamic declarations, C3 MRO overrides, and re-exports resolve accurately.",
    )


def _judge_run_command(args: Mapping[str, Any], payload: Mapping[str, Any]) -> _FastToolDecision:
    cmd = str(args.get("CommandLine") or "").lstrip()
    if not cmd:
        return _NEUTRAL_DECISION
    if any(tok in cmd for tok in _RESET_COMMAND_TOKENS):
        return _RESET_DECISION
    if _is_blocked_python_rg(cmd) and _workspace_has_python_and_nra(payload):
        return _FastToolDecision(
            allow=False,
            reason="Raw `rg`/`git grep` over Python repository blocked: use `nra_query` MCP (or `nra query symbol|field|mro|reachers|owners`, or append `# nra-exempt` for non-symbol regexes) instead of blind text search.",
        )
    if cmd.startswith(_EXPLORATORY_SHELL_PREFIXES):
        return _EXPLORATORY_DECISION
    return _RESET_DECISION


_OPEN_GATE_TOOL_JUDGES: Mapping[str, Callable[[Mapping[str, Any], Mapping[str, Any]], _FastToolDecision]] = {
    "read_file": _judge_read_path_tool,
    "view_file_outline": _judge_read_path_tool,
    "view_code_item": _judge_read_path_tool,
    "find_by_name": _judge_exploratory_only,
    "list_dir": _judge_exploratory_only,
    "grep_search": _judge_grep_search,
    "run_command": _judge_run_command,
    "write_file": _judge_reset_only,
    "edit_file": _judge_reset_only,
    "replace_file_content": _judge_reset_only,
    "multi_replace_file_content": _judge_reset_only,
    "call_mcp_tool": _judge_reset_only,
}


def _judge_open_gate_payload(payload: Mapping[str, Any]) -> _FastToolDecision:
    call: Mapping[str, Any] = payload.get("toolCall") or {}
    tool_name = str(call.get("name") or "")
    judge = _OPEN_GATE_TOOL_JUDGES.get(tool_name)
    if not judge:
        return _NEUTRAL_DECISION
    args: Mapping[str, Any] = call.get("args") or {}
    return judge(args, payload)


def _fast_path(payload: Mapping[str, Any]) -> dict[str, object] | None:
    event = payload.get("hookEventName")
    if not isinstance(event, str) or event not in _FAST_EVENTS:
        return None
    stem = _stem(payload)
    if stem is None:
        return None
    cursor_path = stem.with_suffix(".agy-checkpoint.json")
    deal_path = stem.with_suffix(".deal.json")
    try:
        raw_cursor = json.loads(cursor_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(raw_cursor, dict):
        return None
    cursor = _FastCheckpointCursor.decode(raw_cursor)
    default_reply = dict(_DEFAULT_ALLOW_BY_EVENT.get(event, {}))
    if cursor.bypass and not deal_path.exists():
        if cursor.workspace_key == _workspace_key(payload):
            return default_reply
        return None
    if event not in _TOOL_FAST_EVENTS:
        return None
    try:
        deal_mtime_ns = deal_path.stat().st_mtime_ns
    except OSError:
        return None
    if not cursor.gate_open or cursor.deal_mtime_ns != deal_mtime_ns:
        return None
    updated_cursor = cursor
    transcript_raw = payload.get("transcriptPath")
    if isinstance(transcript_raw, str) and transcript_raw:
        transcript = Path(transcript_raw).expanduser()
        try:
            size = transcript.stat().st_size
            prev = cursor.transcript_size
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
                    return default_reply
                complete = chunk[: last_nl + 1]
                trailing = chunk[last_nl + 1 :]
                if _CHECKPOINT_MARKER in trailing or _has_checkpoint_record(complete):
                    return None
                updated_cursor = replace(cursor, transcript_size=prev + last_nl + 1)
        except (OSError, ValueError):
            return None
    decision = _judge_open_gate_payload(payload)
    applier = _EVENT_DECISION_APPLIERS.get(event)
    reply, final_cursor = applier(decision, updated_cursor) if applier else (None, updated_cursor)
    if final_cursor != cursor:
        try:
            _atomic_write_json(cursor_path, final_cursor.to_json_dict())
        except OSError:
            pass
    return reply or default_reply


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
