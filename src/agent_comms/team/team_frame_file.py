from __future__ import annotations

from agent_comms.storage.locked_store import RuntimePatternFile


class TeamBoardFile(RuntimePatternFile):
    """The heartbeat's one atomic board publication file."""

    __slots__ = ()

    filename = "team_frames.json"
