"""Send decisions dispatch effects; their awaitables only control forwarding."""

from __future__ import annotations

import asyncio
from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from typing import TYPE_CHECKING

from agent_comms.nominal.field_codec import InputId

if TYPE_CHECKING:
    from agent_comms.execution.agent_backend import InputStartListener
    from agent_comms.execution.agent_event import AgentEvent
    from agent_comms.execution.backend import NativeSession
    from agent_comms.execution.turn_inbox import InputRequest, TurnInbox, TurnInboxItem
    from agent_comms.execution.turn_inputs import InputForwarding


class SendOutcome(ABC):
    @property
    def denial_reason(self) -> str:
        return "Input send was not granted."

    def run_direct[Result](
        self,
        on_granted: Callable[[], Result],
        on_denied: Callable[[str], Result],
    ) -> Result:
        del on_granted
        return on_denied(self.denial_reason)

    def apply_to_acp(
        self,
        request: InputRequest,
        *,
        inbox: TurnInbox,
        steer: Callable[[list[dict[str, object]]], None],
        input_start: InputStartListener,
        native_id: InputId,
    ) -> Iterator[AgentEvent]:
        del inbox, steer, input_start, native_id
        return request.acp_refused()

    def resume(self, inbox: TurnInbox) -> None:
        pass

    def dispatch(self, inputs: InputForwarding, session: NativeSession,
                 item: TurnInboxItem, write: Callable[[], None]) -> Awaitable[bool]:
        completion = self.apply(inputs, session, item, write)
        # Transfer ownership before the first await: cancellation during drain
        # must not put an already-written input back in the inbox.
        inputs.release_current()
        return completion

    @abstractmethod
    def apply(self, inputs: InputForwarding, session: NativeSession,
              item: TurnInboxItem, write: Callable[[], None]) -> Awaitable[bool]: ...


class GrantedSend(SendOutcome):
    def run_direct[Result](
        self,
        on_granted: Callable[[], Result],
        on_denied: Callable[[str], Result],
    ) -> Result:
        del on_denied
        return on_granted()

    def apply_to_acp(
        self,
        request: InputRequest,
        *,
        inbox: TurnInbox,
        steer: Callable[[list[dict[str, object]]], None],
        input_start: InputStartListener,
        native_id: InputId,
    ) -> Iterator[AgentEvent]:
        del inbox
        return request.acp_granted(steer=steer, input_start=input_start, native_id=native_id)

    def resume(self, inbox: TurnInbox) -> None:
        inbox.ready.set()

    def apply(self, inputs: InputForwarding, session: NativeSession,
              item: TurnInboxItem, write: Callable[[], None]) -> Awaitable[bool]:
        write()
        return self._drain(session)

    async def _drain(self, session: NativeSession) -> bool:
        await session.native.drain()
        return True


class HeldSend(SendOutcome):
    def apply_to_acp(
        self,
        request: InputRequest,
        *,
        inbox: TurnInbox,
        steer: Callable[[list[dict[str, object]]], None],
        input_start: InputStartListener,
        native_id: InputId,
    ) -> Iterator[AgentEvent]:
        del steer, input_start, native_id
        return request.acp_held(inbox=inbox)

    def apply(self, inputs: InputForwarding, session: NativeSession,
              item: TurnInboxItem, write: Callable[[], None]) -> Awaitable[bool]:
        inputs.queue.hold(item)
        return asyncio.sleep(0, result=True)


class DeferredSend(SendOutcome):
    """Leave an unwritten input with its live acceptance, outside this native turn."""

    def apply_to_acp(
        self,
        request: InputRequest,
        *,
        inbox: TurnInbox,
        steer: Callable[[list[dict[str, object]]], None],
        input_start: InputStartListener,
        native_id: InputId,
    ) -> Iterator[AgentEvent]:
        del inbox, steer, input_start, native_id
        return request.acp_deferred()

    def apply(self, inputs: InputForwarding, session: NativeSession,
              item: TurnInboxItem, write: Callable[[], None]) -> Awaitable[bool]:
        return asyncio.sleep(0, result=True)


class RefusedSend(SendOutcome):
    def apply(self, inputs: InputForwarding, session: NativeSession,
              item: TurnInboxItem, write: Callable[[], None]) -> Awaitable[bool]:
        session.refuse(item)
        return asyncio.sleep(0, result=True)


class SendBoundary(ABC):
    """Permission to write original, following and interrupt commands."""

    @abstractmethod
    def send_original(
        self, native_id: InputId, text: str
    ) -> AbstractContextManager[SendOutcome]: ...

    @abstractmethod
    def send_following(
        self, public_id: InputId, native_id: InputId, text: str,
    ) -> AbstractContextManager[SendOutcome]: ...

    @abstractmethod
    def send_interrupt(
        self, public_id: InputId, native_id: InputId, text: str,
    ) -> AbstractContextManager[SendOutcome]: ...


class NoSendBoundary(SendBoundary):
    """A direct native session has no ordinary-owner permission to check."""

    @contextmanager
    def _granted(self) -> Iterator[SendOutcome]:
        yield GrantedSend()

    def send_original(self, native_id: InputId, text: str) -> AbstractContextManager[SendOutcome]:
        return self._granted()

    def send_following(
        self, public_id: InputId, native_id: InputId, text: str,
    ) -> AbstractContextManager[SendOutcome]:
        return self._granted()

    def send_interrupt(
        self, public_id: InputId, native_id: InputId, text: str,
    ) -> AbstractContextManager[SendOutcome]:
        return self._granted()


NO_SEND_BOUNDARY = NoSendBoundary()
