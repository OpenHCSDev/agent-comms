"""Owner-scoped bus reads and their live-owner runtime request envelope.

Kept separate from ``agent_comms.messaging.bus_read`` so client observation wire modules
can declare ``BusRead``/``UiRead``/``CapturesTranscriptPage`` without importing Core's
server-side ``tool_request``, ``owner_connection``, or registry store graph.
"""

from __future__ import annotations

import asyncio
from abc import abstractmethod
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import cast

from python_introspect.nominal.field_codec import FieldCodec

from agent_comms.coordination.errors import StaleFence
from agent_comms.coordination.work import CoordinationWork
from agent_comms.errors import UnregisteredThreadError
from agent_comms.messaging.bus_read import BusRead
from agent_comms.messaging.read_basis import ReadAuthority
from agent_comms.registry.registry_document import RegistrySnapshot
from agent_comms.registry.registry_store import RegistryCut
from agent_comms.registry.thread_identity import ThreadIncarnation
from agent_comms.registry.threads import Thread
from agent_comms.storage.file_observation import FileRevision
from agent_comms.storage.private_path import ObservedPath
from agent_comms.transport.bus_context import BusContext
from agent_comms.transport.owner_connection import (
    OwnerConnection,
    OwnerIdentityChangedError,
    OwnerReading,
    OwnerReplyConnection,
)
from agent_comms.transport.runtime_request import AttachedResultRuntimeRequest
from agent_comms.transport.tool_request import ThreadReadTool
from agent_comms.transport.tool_result import ToolResult


class OwnerScopedRead[Result: ToolResult = ToolResult](
    BusRead[Result],
    ThreadReadTool[Result],
):
    """The captured registration selects live evidence or the declared unavailable answer."""

    def apply(self, comms: BusContext, caller: ReadAuthority) -> Result:
        cut = comms.registry.store.snapshot_with_authority()
        owner = cut.snapshot.require(caller.subject(self.thread)).incarnation
        return asyncio.run(self.answer(comms, owner, cut))

    async def answer(self, comms: BusContext, owner: ThreadIncarnation, cut: RegistryCut) -> Result:
        root = FileRevision.capture(comms.root).require(
            OwnerIdentityChangedError("Wire root disappeared before the read.")
        ).identity
        thread = self.require_recipient(cut.snapshot, owner)
        binding = thread.answering_binding(thread.owner_binding(cut.snapshot))
        result = await binding.answer(self, comms, owner, cut)
        current = await CoordinationWork.run_worker(comms.registry.snapshot)
        if not ObservedPath.at(comms.root).same_file(root):
            raise OwnerIdentityChangedError("Wire root changed during the read.")
        self.require_recipient(current, owner)
        return result

    def answer_unowned(
        self, comms: BusContext, owner: ThreadIncarnation, cut: RegistryCut,
    ) -> Awaitable[Result]:
        return self.retained_answer(self.unavailable, comms, owner, cut)

    def answer_native(
        self, comms: BusContext, owner: ThreadIncarnation, cut: RegistryCut,
    ) -> Awaitable[Result]:
        del cut
        return self.live_answer(comms, owner)

    def answer_held(
        self, comms: BusContext, owner: ThreadIncarnation, cut: RegistryCut,
    ) -> Awaitable[Result]:
        return self.retained_answer(self.held, comms, owner, cut)

    async def retained_answer(
        self, answer: Callable[[BusContext, ThreadIncarnation], Result], comms: BusContext,
        owner: ThreadIncarnation, cut: RegistryCut,
    ) -> Result:
        """Keep blocking retained reads inside the captured registry cut's worker."""
        def retained() -> Result:
            with cut.current():
                result = answer(comms, owner)
                if not cut.matches_current():
                    raise StaleFence("Registry changed during the retained read")
                return result

        return await CoordinationWork.run_worker(retained)

    async def live_answer(self, comms: BusContext, owner: ThreadIncarnation) -> Result:
        request = OwnerReadRuntimeRequest(thread=owner.name, operation=self)
        return self.decode_reply(await OwnerReplyConnection.answer(comms, owner, request))

    def require_recipient(self, snapshot: RegistrySnapshot, owner: ThreadIncarnation) -> Thread:
        try:
            thread = snapshot.require(owner.name)
        except UnregisteredThreadError as error:
            raise OwnerIdentityChangedError(
                "The read recipient is no longer registered."
            ) from error
        if (thread.name, thread.incarnation) != (owner.name, owner):
            raise OwnerIdentityChangedError("The read recipient name or incarnation changed.")
        return thread

    @abstractmethod
    def unavailable(self, comms: BusContext, owner: ThreadIncarnation) -> Result: ...

    def held(self, comms: BusContext, owner: ThreadIncarnation) -> Result:
        """The answer for an owner whose state the bus holds (an external CLI). A read with
        no bus-held answer of its own answers as it does for a native owner not running."""
        return self.unavailable(comms, owner)

    def decode_reply(self, raw: object) -> Result:
        """The owner's reply, decoded into the result the declaration binds."""
        return cast(Result, FieldCodec.decode(self.result_type(), raw))


@dataclass(frozen=True, kw_only=True)
class OwnerReadRuntimeRequest(OwnerReading[object], AttachedResultRuntimeRequest):
    operation: OwnerScopedRead

    async def read(self, owner: OwnerConnection) -> object:
        return await owner.request(self.declared_name, operation=self.operation)
