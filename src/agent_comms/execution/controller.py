"""The attached transport owns controller validity and permission delivery."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import TYPE_CHECKING

from pydantic import BaseModel, JsonValue

from agent_comms.coordination.errors import IdentityConflict
from agent_comms.execution.session_updates import AgentCommsUpdate, encode_updates
from agent_comms.execution.questions import Answer, CancelledAnswer, Question
from agent_comms.nominal.field_codec import AcpSessionId, FieldCodec

if TYPE_CHECKING:
    from agent_comms.execution.acp import AcpSelectedWriteAuthority
    from agent_comms.execution.turn_runner import TurnRunner
    from agent_comms.transport.runtime_server import RuntimeServer


class SessionUpdateSink(ABC):
    async def publish_facts(
        self, *updates: AgentCommsUpdate, session_id: AcpSessionId,
    ) -> bool:
        """Encode the original facts once; the transport owns their envelope."""
        return await self.publish_metadata(
            session_id=session_id, metadata=encode_updates(*updates),
        )

    @abstractmethod
    async def publish_metadata(
        self, *, session_id: AcpSessionId, metadata: dict[str, JsonValue],
    ) -> bool:
        """Publish already encoded facts without encoding or observing them again."""

    @abstractmethod
    async def publish_update(self, *, session_id: AcpSessionId, update: BaseModel) -> bool:
        """True when someone accepted the update."""


class Controller(ABC):
    def attached(self, client: Controller) -> Controller:
        return self

    def require_present(self, refusal: Exception) -> Controller:
        """A turn that needs its attached controller has one."""
        return self

    @abstractmethod
    def require_current(self, authority: AcpSelectedWriteAuthority, session_id: AcpSessionId) -> None: ...

    @abstractmethod
    async def ask(
        self, runner: TurnRunner, session_id: AcpSessionId, question: Question,
    ) -> Answer:
        """The person's answer; a question nobody answers is cancelled."""

    @abstractmethod
    def departed(self, runtime: RuntimeServer, session_id: AcpSessionId) -> bool: ...


class UncontrolledController(Controller):
    """No transport answers for this turn, so every question is cancelled."""

    async def ask(
        self, runner: TurnRunner, session_id: AcpSessionId, question: Question,
    ) -> Answer:
        return CancelledAnswer()


class UnboundController(UncontrolledController):
    """No prompt has selected a transport; ingress may still bind its ACP client."""

    def attached(self, client: Controller) -> Controller:
        return client

    def require_current(self, authority: AcpSelectedWriteAuthority, session_id: AcpSessionId) -> None:
        raise IdentityConflict("Selected write ACP controller changed")

    def departed(self, runtime: RuntimeServer, session_id: AcpSessionId) -> bool:
        return False


class NoController(UncontrolledController, SessionUpdateSink):
    """No controller and no attached ACP client: autonomous, channel and goal turns,
    owner-socket prompts without a live subscriber, and a session before its client
    connects. Nobody accepts its updates or answers a permission for it."""

    def require_present(self, refusal: Exception) -> Controller:
        raise refusal

    def require_current(self, authority: AcpSelectedWriteAuthority, session_id: AcpSessionId) -> None:
        raise IdentityConflict("Selected write has no ACP controller")

    def departed(self, runtime: RuntimeServer, session_id: AcpSessionId) -> bool:
        return True

    async def publish_metadata(
        self, *, session_id: AcpSessionId, metadata: dict[str, JsonValue],
    ) -> bool:
        return False

    async def publish_update(self, *, session_id: AcpSessionId, update: BaseModel) -> bool:
        return False

    async def request_permission(self, **request: object) -> dict[str, object]:
        """With no client, every permission request is cancelled."""
        return {"outcome": FieldCodec.encode(CancelledAnswer())}

    async def create_elicitation(self, **request: object) -> dict[str, object]:
        """With no client, every form is cancelled."""
        return {"action": "cancel"}


UNBOUND_CONTROLLER = UnboundController()


NO_CONTROLLER = NoController()
