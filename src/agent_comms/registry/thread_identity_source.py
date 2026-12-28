"""Identity reads shared by the original recorded and live thread declarations."""


from agent_comms.registry.thread_creation import ThreadCreationSource
from agent_comms.registry.thread_identity import ThreadIncarnation
from abc import abstractmethod


class ThreadIdentitySource(ThreadCreationSource):
    __slots__ = ()

    name: str

    @property
    @abstractmethod
    def incarnation(self) -> ThreadIncarnation: ...

