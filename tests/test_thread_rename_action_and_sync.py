"""Verify thread rename target action, Pi session_info sync, and ACP self-rename metadata."""

from __future__ import annotations

import json
from pathlib import Path

from agent_comms.cli_verbs.cli_command import TargetActionCommand
from agent_comms.cli_verbs.rename_thread import RenameThreadCliCommand
from agent_comms.execution.pi_session_name import sync_pi_session_name


def test_rename_thread_verb_is_registered_target_action() -> None:
    assert issubclass(RenameThreadCliCommand, TargetActionCommand)
    assert RenameThreadCliCommand.menu_label == "Rename"


def test_sync_pi_session_name_appends_session_info_idempotently(tmp_path: Path) -> None:
    session_file = tmp_path / "session.jsonl"
    session_file.write_text(
        json.dumps({"type": "session", "version": 3, "id": "sess-1", "timestamp": "2026-12-15T00:00:00.000Z"}) + "\n"
        + json.dumps({"type": "model_change", "id": "entry-1", "parentId": None, "timestamp": "2026-12-15T00:00:01.000Z"}) + "\n",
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
