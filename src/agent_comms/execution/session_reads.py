"""Session lookup and observation contracts below their lifetime owners."""

from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable

from agent_comms.nominal.field_codec import AcpSessionId
from agent_comms.registry.registry_document import RegistryEntry


class SessionConfigurationSource[Proxy](ABC):
    """The existing session identities and proxy bindings a configuration reads."""

    proxies: dict[AcpSessionId, Proxy]

    @abstractmethod
    def require(self, session_id: AcpSessionId) -> str: ...

    @abstractmethod
    async def sync_identity(self, session_id: AcpSessionId) -> str: ...

    @abstractmethod
    def binds(self, session_id: AcpSessionId, name: object) -> bool: ...

    @abstractmethod
    def require_owned_session(self, entry: RegistryEntry) -> AcpSessionId: ...


class SessionIdentity(ABC):
    """The original ACP identity retained by a session capability."""

    identifier: AcpSessionId


class OwnedObservation(SessionIdentity):
    """An original owner admits and joins observations until its stop begins."""

    @abstractmethod
    async def observe_live(self, observe: Callable[[], Awaitable[object]]) -> None: ...
