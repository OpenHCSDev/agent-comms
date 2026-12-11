"""The compact team board borrows its retained observation, never its stores."""

import time

from rich.console import Group, RenderableType

from live_surfaces.rich_surface import RecordSurface

from agent_comms.team.team_hud import TeamHud


class TeamBoardSurface(RecordSurface[TeamHud]):
    def renderable(self) -> RenderableType:
        return Group(*self.record.hud_lines(time.time()))
