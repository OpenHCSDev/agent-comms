"""The original session resources and owner lifetime consumed during retirement."""

import asyncio
from abc import abstractmethod
from contextlib import AbstractAsyncContextManager

from agent_comms.execution.config_options import ConfigOptions
from python_introspect.nominal.async_types import UnitFuture
from agent_comms.execution.session_reads import SessionIdentity
from agent_comms.execution.session_tasks import TurnTask
from agent_comms.registry.thread_identity import OwnerIdentity
from collections.abc import Awaitable
from collections.abc import Callable


class SessionTaskOwner(SessionIdentity):
    """An existing session exposes and retires its own tasks."""

    @abstractmethod
    def producers(self) -> tuple[asyncio.Task[object], ...]: ...

    @abstractmethod
    def retire_producers(self) -> None: ...

    def producers_retired(self) -> None:
        """Reset wake signals once every retired producer task has joined."""

    @abstractmethod
    def retire_turn_task(self) -> TurnTask: ...


class OwnedSessionLifetime(SessionTaskOwner):
    """An original execution owner admits work and joins it before release."""

    configuration: ConfigOptions
    owner: OwnerIdentity
    turn_lock: asyncio.Lock
    retirement_lock: asyncio.Lock
    retired: UnitFuture

    @abstractmethod
    def own_turn_task(self) -> AbstractAsyncContextManager[None]: ...

    @abstractmethod
    def request_stop(self) -> None: ...

    @abstractmethod
    async def join_observations(self) -> None: ...

    @abstractmethod
    async def observe_live(self, observe: Callable[[], Awaitable[object]]) -> None: ...
