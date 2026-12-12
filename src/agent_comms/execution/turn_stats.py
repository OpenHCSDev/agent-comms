from __future__ import annotations

from agent_comms.execution.finish_signal import FinishSignal
from agent_comms.execution.stats_callbacks import StatsWatchdogRead, StatsProgressRead, WatchdogSessionRead

from agent_comms.execution.native_session_callbacks import SessionStatsCallbacks

import asyncio
from collections.abc import (
    AsyncIterator,
    Collection,
)
from dataclasses import dataclass

from agent_comms.execution import agent_events as events
from agent_comms.execution.pending_requests import PendingRequest
from agent_comms.execution.pi_commands import GetState
from agent_comms.execution.turn_phase import ModelWaitPhase, TurnPhase



class StatsRequest(SessionStatsCallbacks):
    """No native settlement observation is waiting for its snapshot."""

    def wait_for[Wait](self, watchdog: StatsWatchdogRead[Wait], active: Wait) -> Wait:
        return active

    def finish_waiters(self, signal: FinishSignal) -> tuple[asyncio.Task[bool], ...]:
        return signal.waiters()

    def permits_live_status(self, session: WatchdogSessionRead[StatsProgressRead[TurnPhase], StatsRequest]) -> bool:
        return session.prompt_state.permits_extension_ui(session)

    @property
    def complete(self) -> bool:
        return False

    @property
    def tasks(self) -> tuple[asyncio.Task[ReadingStats], ...]:
        return ()

    async def request(self, session: WatchdogSessionRead[StatsProgressRead[TurnPhase], StatsRequest]) -> None:
        # A newer native settlement replaces an older in-flight snapshot. Its
        # reply, not a copied event counter, determines the current operation.
        await self.close()
        session.stats = RequestingStats(asyncio.create_task(self._request(session)))

    @staticmethod
    async def _request(session: WatchdogSessionRead[StatsProgressRead[TurnPhase], StatsRequest]) -> ReadingStats:
        # Forwarding has stopped. No get_state query may overtake an input still
        # in async prompt preflight; join its original RPC acknowledgement first.
        await session.native.reader.pending.before_settlement()
        pending = session.native.send(GetState())
        await session.native.drain()
        return ReadingStats(pending)

    def advance_if_done(self, session: WatchdogSessionRead[StatsProgressRead[TurnPhase], StatsRequest], completed: Collection[object]) -> bool:
        return False

    async def close(self) -> None:
        pass

    def expired(
        self, session: WatchdogSessionRead[StatsProgressRead[TurnPhase], StatsRequest]
    ) -> tuple[events.AgentEvent, ...]:
        """Finish a settled answer without claiming the child snapshot completed."""
        session.prompt_state.validate_terminal(session, transport_ok=True)
        return (events.StreamSettled(),)

    async def settle(self, session: WatchdogSessionRead[StatsProgressRead[TurnPhase], StatsRequest]) -> AsyncIterator[events.AgentEvent]:
        return
        yield


class RequestedStats(StatsRequest):
    """A native settlement snapshot is in flight or retained as its evidence."""

    def finish_waiters(self, signal: FinishSignal) -> tuple[asyncio.Task[bool], ...]:
        return ()

    def permits_live_status(self, session: WatchdogSessionRead[StatsProgressRead[TurnPhase], StatsRequest]) -> bool:
        return False


@dataclass(frozen=True)
class RequestingStats(RequestedStats):
    task: asyncio.Task[ReadingStats]

    @property
    def tasks(self) -> tuple[asyncio.Task[ReadingStats], ...]:
        return (self.task,)

    def advance_if_done(self, session: WatchdogSessionRead[StatsProgressRead[TurnPhase], StatsRequest], completed: Collection[object]) -> bool:
        if self.task not in completed:
            return False
        session.stats = self.task.result()
        return True

    async def close(self) -> None:
        self.task.cancel()
        await asyncio.gather(self.task, return_exceptions=True)


@dataclass(frozen=True)
class ReadingStats(RequestedStats):
    pending: PendingRequest[GetState]

    def wait_for[Wait](self, watchdog: StatsWatchdogRead[Wait], active: Wait) -> Wait:
        # Only the metadata replies use the short snapshot wait. A prompt still
        # in preflight keeps its active input/model/UI wait in RequestingStats.
        return watchdog.poll_wait

    @property
    def complete(self) -> bool:
        reply = self.pending.future
        return (reply.done() and not reply.cancelled()
                and reply.result().success.proves_idle(reply.result()))

    async def settle(self, session: WatchdogSessionRead[StatsProgressRead[TurnPhase], StatsRequest]) -> AsyncIterator[events.AgentEvent]:
        if not self.pending.future.done():
            return
        snapshot = self.pending.future.result().require_data().require_state()
        if snapshot.session_busy:
            # Already-written inputs can start another native run. The next
            # agent_settled observation owns its snapshot; do not poll the model.
            session.stats = StatsRequest()
            session.watchdog.phase = ModelWaitPhase()
            session.ensure_input_forwarding()
            return
        # A proved idle child cannot start an input it still owes Core.
        # Report that UNKNOWN immediately, rather than manufacture model wait.
        session.prompt_state.validate_terminal(session, transport_ok=True)
        yield events.StreamSettled()
        session.finish_request()
