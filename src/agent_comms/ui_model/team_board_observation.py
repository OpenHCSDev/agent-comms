"""Team-board observation results, discovered lazily by ``ServiceResult`` on first use."""

from __future__ import annotations

from dataclasses import dataclass

from agent_comms.team.team_hud import TeamBoardCut
from agent_comms.team.team_hud_records import TeammateDetail
from agent_comms.ui_model.observation import Observed, ReadAnswered


@dataclass(frozen=True)
class TeammateAnswered(ReadAnswered):
    value: TeammateDetail


@dataclass(frozen=True)
class TeamHudObserved(Observed):
    """The selected atomic board cut and its publication-owned changes."""

    cut: TeamBoardCut
