"""The compact team board borrows its retained observation, never its stores."""

import time
from abc import abstractmethod

from rich.console import Group, RenderableType

from live_surfaces.rich_surface import RecordSurface

from agent_comms.team.team_hud import TeamBoardCut, TeamHud


class TeamBoardRendering:
    """One board rendering for a retained frame or a selected observation cut."""

    @property
    @abstractmethod
    def huds(self) -> tuple[TeamHud, ...]: ...

    def renderable(self) -> RenderableType:
        now = time.time()
        return Group(*(line for hud in self.huds for line in hud.hud_lines(now)))


class TeamBoardSurface(TeamBoardRendering, RecordSurface[TeamHud]):
    @property
    def huds(self) -> tuple[TeamHud, ...]:
        return (self.record,)


class TeamBoardCutSurface(TeamBoardRendering, RecordSurface[TeamBoardCut]):
    @property
    def huds(self) -> tuple[TeamHud, ...]:
        return self.record.huds
