"""Verify thread rename target action, Pi session_info sync, and ACP self-rename metadata."""

from __future__ import annotations

import json
from pathlib import Path

from agent_comms.cli_verbs.cli_command import TargetActionCommand
from agent_comms.cli_verbs.rename_thread import RenameThreadCliCommand
from agent_comms.execution.pi_native_backend import sync_pi_session_name


def test_rename_thread_verb_is_registered_target_action() -> None:
    assert issubclass(RenameThreadCliCommand, TargetActionCommand)
    assert RenameThreadCliCommand.menu_label == "Rename"


def test_sync_pi_session_name_appends_session_info_idempotently(tmp_path: Path) -> None:
    session_file = tmp_path / "session.jsonl"
    session_file.write_text(
        json.dumps({"type": "session", "version": 3, "id": "sess-1", "timestamp": "2026-12-15T00:00:00.000Z"}) + "\n"
        + json.dumps({
            "type": "model_change",
            "id": "entry-1",
            "parentId": None,
            "timestamp": "2026-12-15T00:00:01.000Z",
            "provider": "openai-codex",
            "modelId": "gpt-5.4",
        }) + "\n",
        encoding="utf-8",
    )

    sync_pi_session_name(session_file, "Release Prep")
    lines = [json.loads(line) for line in session_file.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(lines) == 3
    assert lines[-1]["type"] == "session_info"
    assert lines[-1]["parentId"] == "entry-1"
    assert lines[-1]["name"] == "Release Prep"

    # Calling again with the same name is a no-op
    sync_pi_session_name(session_file, "Release Prep")
    lines_after = [json.loads(line) for line in session_file.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(lines_after) == 3

    # Calling with a new name chains parentId to the previous session_info entry
    sync_pi_session_name(session_file, "Release Final")
    lines_final = [json.loads(line) for line in session_file.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(lines_final) == 4
    assert lines_final[-1]["parentId"] == lines[-1]["id"]
    assert lines_final[-1]["name"] == "Release Final"


def test_inbound_pi_and_antigravity_session_rename_events() -> None:
    """Pi session_info_changed and Antigravity session_info_update decode to SessionRenamed."""
    from agent_comms.execution.agent_events import SessionRenamed
    from agent_comms.execution.antigravity_acp_events import (
        AcpTurnStreamState,
        AntigravityAcpUpdate,
    )
    from agent_comms.execution.pi_events import PiEvent

    pi_event = PiEvent.from_wire({"type": "session_info_changed", "name": "  Alpha Rename  "})
    assert pi_event.convert() == (SessionRenamed(name="Alpha Rename"),)
    pi_blank = PiEvent.from_wire({"type": "session_info_changed"})
    assert pi_blank.convert() == ()

    state = AcpTurnStreamState()
    acp_events = AntigravityAcpUpdate.decode(
        {"sessionUpdate": "session_info_update", "title": "  Beta Rename  "},
        state,
    )
    assert acp_events == (SessionRenamed(name="Beta Rename", initial_only=True),)
    assert AntigravityAcpUpdate.decode({"sessionUpdate": "session_info_update"}, state) == ()


def test_sync_pi_session_name_skips_binary_session_files(tmp_path) -> None:
    """Binary Antigravity .pb or invalid-UTF-8 files must be ignored without raising."""
    from agent_comms.execution.pi_native_backend import sync_pi_session_name

    pb = tmp_path / "session.pb"
    pb_bytes = b"\x0a\x0e\x80\xffbinary-protobuf"
    pb.write_bytes(pb_bytes)
    sync_pi_session_name(pb, "agy-nra1")
    assert pb.read_bytes() == pb_bytes

    bad_jsonl = tmp_path / "corrupt.jsonl"
    bad_jsonl.write_bytes(pb_bytes)
    sync_pi_session_name(bad_jsonl, "agy-nra1")
    assert bad_jsonl.read_bytes() == pb_bytes
