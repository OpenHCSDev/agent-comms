"""Behavioral tests for Antigravity fast-path read-spin circuit breaker and Python grep -> nra_query gate."""

from __future__ import annotations

import json
from pathlib import Path

from agent_comms_hooks.antigravity import _MAX_EXPLORATORY_READ_STREAK, _fast_path


def _setup_open_gate(tmp_path: Path) -> tuple[Path, Path]:
    ws = tmp_path / "repo"
    ws.mkdir()
    (ws / "pyproject.toml").write_text('[project]\nname = "demo"\n', encoding="utf-8")
    pkg = ws / "demo"
    pkg.mkdir()
    (pkg / "mod.py").write_text("def helper() -> int:\n    return 1\n", encoding="utf-8")

    transcript = tmp_path / "transcript.jsonl"
    transcript.write_text('{"type": "START"}\n', encoding="utf-8")
    deal = tmp_path / "transcript.deal.json"
    deal.write_text("{}", encoding="utf-8")
    cursor = tmp_path / "transcript.agy-checkpoint.json"
    cursor.write_text(
        json.dumps({
            "gate_open": True,
            "deal_mtime_ns": deal.stat().st_mtime_ns,
            "transcript_size": transcript.stat().st_size,
            "workspace_key": [str(ws)],
        }),
        encoding="utf-8",
    )
    return (ws, transcript)


def test_read_spin_circuit_breaker_trips_at_12_and_resets_on_nra_or_edit(tmp_path: Path) -> None:
    ws, transcript = _setup_open_gate(tmp_path)
    target_py = str(ws / "demo" / "mod.py")

    for step in range(_MAX_EXPLORATORY_READ_STREAK):
        pre = _fast_path({
            "hookEventName": "PreToolUse",
            "cwd": str(ws),
            "transcriptPath": str(transcript),
            "toolCall": {"name": "read_file", "args": {"Path": target_py, "StartLine": 1, "EndLine": 20}},
        })
        assert pre == {"decision": "allow"}, f"unexpected deny at step {step}: {pre}"
        _fast_path({
            "hookEventName": "PostToolUse",
            "cwd": str(ws),
            "transcriptPath": str(transcript),
            "toolCall": {"name": "read_file", "args": {"Path": target_py, "StartLine": 1, "EndLine": 20}},
        })

    tripped = _fast_path({
        "hookEventName": "PreToolUse",
        "cwd": str(ws),
        "transcriptPath": str(transcript),
        "toolCall": {"name": "read_file", "args": {"Path": target_py, "StartLine": 1, "EndLine": 20}},
    })
    assert tripped and tripped["decision"] == "deny"
    assert "Read-spin circuit breaker" in str(tripped["reason"])

    # Calling nra_query via MCP or editing a file resets the exploratory streak
    _fast_path({
        "hookEventName": "PostToolUse",
        "cwd": str(ws),
        "transcriptPath": str(transcript),
        "toolCall": {"name": "call_mcp_tool", "args": {"ServerName": "nra", "ToolName": "nra_query"}},
    })
    resumed = _fast_path({
        "hookEventName": "PreToolUse",
        "cwd": str(ws),
        "transcriptPath": str(transcript),
        "toolCall": {"name": "read_file", "args": {"Path": target_py, "StartLine": 1, "EndLine": 20}},
    })
    assert resumed == {"decision": "allow"}


def test_python_grep_search_and_rg_redirect_to_nra_query(tmp_path: Path) -> None:
    ws, transcript = _setup_open_gate(tmp_path)
    blocked_grep = _fast_path({
        "hookEventName": "PreToolUse",
        "cwd": str(ws),
        "transcriptPath": str(transcript),
        "toolCall": {"name": "grep_search", "args": {"Query": "helper", "SearchPath": str(ws)}},
    })
    if Path("/home/ts/.local/bin/nra").exists():
        assert blocked_grep and blocked_grep["decision"] == "deny"
        assert "nra_query" in str(blocked_grep["reason"])

        blocked_rg = _fast_path({
            "hookEventName": "PreToolUse",
            "cwd": str(ws),
            "transcriptPath": str(transcript),
            "toolCall": {"name": "run_command", "args": {"CommandLine": "rg -n helper demo/"}},
        })
        assert blocked_rg and blocked_rg["decision"] == "deny"

        allowed_log_rg = _fast_path({
            "hookEventName": "PreToolUse",
            "cwd": str(ws),
            "transcriptPath": str(transcript),
            "toolCall": {"name": "run_command", "args": {"CommandLine": "rg -n ERROR /tmp/run.log"}},
        })
        assert allowed_log_rg == {"decision": "allow"}
