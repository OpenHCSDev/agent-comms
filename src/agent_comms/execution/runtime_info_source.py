"""The original metadata writer supplied by an attached activity client."""

from abc import ABC, abstractmethod


class RuntimeInfoProjection[Info](ABC):
    __slots__ = ()

    @abstractmethod
    def project_runtime_info(self, current: Info) -> Info: ...


class RuntimeInfoWrites[Observation](ABC):
    __slots__ = ()

    @abstractmethod
    def observe_runtime_info(self, thread: str, observation: Observation) -> None: ...


class RuntimeInfoSource[Observation](ABC):
    """A client exposes its existing activity writer, not a second store."""

    @property
    @abstractmethod
    def agents(self) -> RuntimeInfoWrites[Observation]: ...
