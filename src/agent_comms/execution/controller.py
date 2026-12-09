"""The attached transport owns controller validity and permission delivery."""

from __future__ import annotations

from abc import ABC, abstractmethod
from pydantic import BaseModel, JsonValue

from agent_comms.coordination.errors import IdentityConflict
from agent_comms.execution.session_updates import AgentCommsUpdate, encode_updates
from agent_comms.execution.questions import Answer, CancelledAnswer, Question
from agent_comms.nominal.field_codec import AcpSessionId, FieldCodec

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


class ControllerRuntime(ABC):
    """The runtime socket that knows which subscribers control a session and asks them."""

    @abstractmethod
    def is_controller(self, session_id: AcpSessionId, controller: Controller) -> bool: ...

    @abstractmethod
    async def ask(
        self, session_id: AcpSessionId, controller: Controller, question: Question,
    ) -> Answer: ...


class ControllerSeat(ABC):
    """Where a turn's controller sits: the session's current ACP client and the runtime
    socket. A controller checks itself against the seat before it writes or asks."""

    @property
    @abstractmethod
    def current_client(self) -> SessionController: ...

    @abstractmethod
    def binds(self, session_id: AcpSessionId, name: object) -> bool:
        """Whether the session is still bound to the named thread."""

    @property
    @abstractmethod
    def controller_runtime(self) -> ControllerRuntime: ...


class Controller(ABC):
    def attached(self, client: Controller) -> Controller:
        return self

    def require_present(self, refusal: Exception) -> Controller:
        """A turn that needs its attached controller has one."""
        return self

    @abstractmethod
    def require_current(self, seat: ControllerSeat, session_id: AcpSessionId) -> None: ...

    @abstractmethod
    async def ask(
        self, seat: ControllerSeat, session_id: AcpSessionId, question: Question,
    ) -> Answer:
        """The person's answer; a question nobody answers is cancelled."""

    def departed(self, runtime: ControllerRuntime, session_id: AcpSessionId) -> bool:
        return False


class UncontrolledController(Controller):
    """No transport answers for this turn, so every question is cancelled."""

    async def ask(
        self, seat: ControllerSeat, session_id: AcpSessionId, question: Question,
    ) -> Answer:
        return CancelledAnswer()


class UnboundController(UncontrolledController):
    """No prompt has selected a transport; ingress may still bind its ACP client."""

    def attached(self, client: Controller) -> Controller:
        return client

    def require_current(self, seat: ControllerSeat, session_id: AcpSessionId) -> None:
        raise IdentityConflict("Selected write ACP controller changed")


class SessionController(Controller, SessionUpdateSink):
    """What a session holds as its client: a controller that also takes the session's updates."""


class NoController(UncontrolledController, SessionController):
    """No controller and no attached ACP client: autonomous, channel and goal turns,
    owner-socket prompts without a live subscriber, and a session before its client
    connects. Nobody accepts its updates or answers a permission for it."""

    def require_present(self, refusal: Exception) -> Controller:
        raise refusal

    def require_current(self, seat: ControllerSeat, session_id: AcpSessionId) -> None:
        raise IdentityConflict("Selected write has no ACP controller")

    def departed(self, runtime: ControllerRuntime, session_id: AcpSessionId) -> bool:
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
