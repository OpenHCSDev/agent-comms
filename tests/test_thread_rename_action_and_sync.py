"""Verify external Pi and ACP session-rename event decoding."""

from __future__ import annotations

from agent_comms.execution.agent_events import SessionRenamed
from agent_comms.execution.antigravity_acp_events import (
    AcpTurnStreamState,
    AntigravityAcpUpdate,
)
from agent_comms.execution.pi_events import PiEvent


def test_inbound_pi_and_antigravity_session_rename_events() -> None:
    """Pi session_info_changed and Antigravity session_info_update decode to SessionRenamed."""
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
