"""Consolidated general behavioral regression suite (4 modules, 5 tests)."""

from __future__ import annotations

import json
from pathlib import Path
from agent_comms_hooks.antigravity import _MAX_EXPLORATORY_READ_STREAK, _fast_path
import subprocess
import sys
import pytest
from cli_command import core
import os
import shutil
from importlib.resources import files


# --- test_antigravity_anti_spin_gate.py ---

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


# --- test_bus_import_path.py ---

@pytest.mark.parametrize("module", ["agent_comms.comms", "agent_comms.planning.orders"])
def test_bus_client_never_imports_the_advisor(module: str) -> None:
    loaded = subprocess.run(
        [sys.executable, "-c",
         f"import sys, {module}; print(' '.join(m for m in sys.modules"
         " if m.partition('.')[0] == 'nominal_refactor_advisor'))"],
        capture_output=True, text=True, check=True,
    ).stdout.split()
    assert loaded == []


# --- test_cli_install_refusal.py ---

def test_install_from_non_git_directory_reports_one_json_refusal(tmp_path, monkeypatch):
    outside = tmp_path / "non-git"
    outside.mkdir()
    monkeypatch.chdir(outside)
    completed = core("--root", str(tmp_path / "bus"), "install")
    assert completed.returncode == 1, (completed.stdout, completed.stderr)
    lines = completed.stdout.splitlines()
    assert len(lines) == 1, (completed.stdout, completed.stderr)
    error = json.loads(lines[0])
    assert error["type"] == "failed"
    assert error["error"].startswith("install: refused:")
    assert "Traceback" not in completed.stdout + completed.stderr


# --- test_pi_project_bootstrap.py ---

@pytest.mark.skipif(shutil.which("node") is None, reason="Node is needed for the Pi bootstrap")
def test_managed_pi_bootstrap_overrides_only_implicit_cli_session_cwd(tmp_path: Path) -> None:
    package = tmp_path / "pi-coding-agent"
    dist = package / "dist"
    core = dist / "core"
    core.mkdir(parents=True)
    (package / "package.json").write_text('{"type":"module"}', encoding="utf-8")
    (core / "session-manager.js").write_text(
        "export class SessionManager { static open(path, dir, cwd) "
        '{ return cwd ?? "header-cwd"; } }',
        encoding="utf-8",
    )
    cli = dist / "cli.js"
    cli.write_text(
        'import {SessionManager} from "./core/session-manager.js"; '
        'console.log(JSON.stringify([SessionManager.open("saved"), '
        'SessionManager.open("saved", null, "explicit")]));',
        encoding="utf-8",
    )
    bootstrap = files("agent_comms").joinpath("pi_project_bootstrap.mjs")
    assert bootstrap.is_file()
    env = {
        **os.environ,
        "AGENT_COMMS_MANAGED": "1",
        "PI_WORKTREE": str(tmp_path),
        "NODE_OPTIONS": f"--import={bootstrap.as_uri()}",
        "PI_OFFLINE": "1",
    }
    node = shutil.which("node")
    assert node is not None
    result = subprocess.check_output([node, str(cli)], env=env, text=True)
    assert json.loads(result) == [str(tmp_path), "explicit"]

    (dist / "cli").mkdir()
    (dist / "cli" / "setup.js").write_text("export function setupCli() {}", encoding="utf-8")
    (dist / "main.js").write_text(
        'import {SessionManager} from "./core/session-manager.js"; '
        'export async function main() { console.log(JSON.stringify([SessionManager.open("saved"), '
        'SessionManager.open("saved", null, "explicit")])); }',
        encoding="utf-8",
    )
    (dist / "bundle").mkdir()
    bundled = dist / "bundle" / "cli.js"
    bundled.write_text('throw new Error("Bundled entry must not run twice");', encoding="utf-8")
    result = subprocess.check_output([node, str(bundled)], env=env, text=True)
    assert json.loads(result) == [str(tmp_path), "explicit"]

    env["AGENT_COMMS_MANAGED"] = "0"
    assert json.loads(subprocess.check_output([node, str(cli)], env=env, text=True)) == [
        "header-cwd",
        "explicit",
    ]
    env["AGENT_COMMS_MANAGED"] = "1"
    assert (
        subprocess.check_output(
            [node, "-"], input='console.log("stdin works")', env=env, text=True
        ).strip()
        == "stdin works"
    )


