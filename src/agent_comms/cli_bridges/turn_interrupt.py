"""Publish a turn-specific Stop target before publishing the activity it belongs to."""

from __future__ import annotations

from dataclasses import dataclass, replace

from agent_comms.cli_bridges.runtime_updates import ThreadOutput, TurnStarted
from agent_comms.execution.cli_turn import InterruptibleCliTurn
from agent_comms.execution.process_platform import ProcessIdentity
from agent_comms.execution.runtime_info import AgentRuntimeInfo
from agent_comms.execution.runtime_info_projection import RuntimeInfoProjection
from agent_comms.execution.turn_item import NativeTurnId
from agent_comms.nominal.field_codec import ThreadLookup


@dataclass(frozen=True)
class CliTurnObservation(RuntimeInfoProjection[AgentRuntimeInfo]):
    owner: ThreadLookup
    started: InterruptibleTurnStarted

    def project_runtime_info(self, current: AgentRuntimeInfo) -> AgentRuntimeInfo:
        if not current.cli_session:
            raise ValueError("The bridge reported a turn before identifying its session.")
        return replace(current, cli_turn=InterruptibleCliTurn(
            self.owner, ProcessIdentity.current(), current.cli_session, self.started.address,
            self.started.turn_id, current.timestamp,
        ))


@dataclass(frozen=True, kw_only=True)
class InterruptibleTurnStarted(TurnStarted):
    address: str
    turn_id: NativeTurnId

    def publish(self, output: ThreadOutput) -> None:
        output.agents.observe_runtime_info(
            output.activity_thread, CliTurnObservation(output.transcript.lookup, self),
        )
        super().publish(output)
