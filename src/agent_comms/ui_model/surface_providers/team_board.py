"""The retained board publication is the source for message-carried board views."""

from dataclasses import dataclass
from pathlib import Path

from agent_comms.messaging.surface_provider import CommsRecordProvider
from agent_comms.registry.thread_identity import RecordedThreadIncarnation
from agent_comms.team.team_board_selection import RecipientTeamBoards
from agent_comms.team.team_hud import TeamBoardPublicationStore, TeamHud
from agent_comms.ui_model.team_board_surface import TeamBoardSurface


@dataclass(frozen=True)
class TeamBoardProvider(CommsRecordProvider[TeamHud]):
    recipient: RecordedThreadIncarnation
    surface_type = TeamBoardSurface

    @property
    def selection(self) -> RecipientTeamBoards:
        return RecipientTeamBoards(self.recipient)

    def read(self, context: Path) -> TeamHud:
        store = TeamBoardPublicationStore.at(context)
        publication = store.read()
        hud, = store.huds(self.selection, publication)
        return hud.with_plan(publication.plan)
