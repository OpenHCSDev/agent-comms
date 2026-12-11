"""Writer-owned declarations of the projection tables their code produces."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import ClassVar

from metaclass_registry.class_fact import ClassFact



class ProducedRow(ABC):
    """Rows rebuilt when the source of a class producing them changes."""

    @classmethod
    @abstractmethod
    def producer_digest(cls) -> str: ...


class ProjectionOutputs:
    """Output declarations can be shared without registering their capability as a writer."""

    __slots__ = ()
    writes: ClassVar[tuple[type[ProducedRow], ...]]

    @classmethod
    def shares_outputs_with(cls, writer: type[ProjectionOutputs]) -> bool:
        return True

    @classmethod
    def produces_whole(cls) -> bool:
        """An output capability is production code throughout."""
        return True

    @classmethod
    def writer_declarations(cls) -> tuple[type[ProjectionOutputs], ...]:
        """Derive output owners from the class hierarchy, including shared capabilities."""
        return tuple(parent for parent in cls.__mro__ if "writes" in vars(parent))


class ProjectionSource(ProjectionOutputs):
    """Actual writers register the output declarations inherited by their members.

    ClassFact defers table references until imports finish. A table may inherit
    another writer's fields without becoming a second writer of its outputs.
    """

    __slots__ = ()
    _declarations: ClassVar[dict[type[ProjectionOutputs], set[type[ProjectionSource]]]] = {}

    @classmethod
    def shares_outputs_with(cls, writer: type[ProjectionOutputs]) -> bool:
        return cls is writer

    @classmethod
    def produces_whole(cls) -> bool:
        """A writer's other mechanisms produce nothing unless it declares the outputs itself."""
        return "writes" in vars(cls)

    def __init_subclass__(cls, **kwargs: object) -> None:
        super().__init_subclass__(**kwargs)
        for parent in cls.writer_declarations():
            ProjectionSource._declarations.setdefault(parent, set()).add(cls)

    @staticmethod
    def writers_for(table: type[ProducedRow]) -> set[type[ProjectionSource]]:
        """Reverse the writers' declarations over the complete family.

        Resolving an owner's lazy ``writes`` can import the module declaring another writer,
        which registers new owners. Owners are resolved until none registers, then every
        writing owner's writers are read, including those registered during resolution; so
        the reverse is one answer whichever writer modules a process imported first."""
        writing: list[type[ProjectionOutputs]] = []
        resolved: set[type[ProjectionOutputs]] = set()
        while unresolved := ProjectionSource._declarations.keys() - resolved:
            resolved |= unresolved
            writing += [owner for owner in unresolved if table in owner.writes]
        return {writer for owner in writing for writer in ProjectionSource._declarations[owner]}


class DeclaredProjectionOutputs(ProjectionOutputs):
    """An output capability whose direct subclasses count as whole writers of its outputs."""

    __slots__ = ()

    @classmethod
    def shares_outputs_with(cls, writer: type[ProjectionOutputs]) -> bool:
        return cls in writer.__bases__

    @classmethod
    def produces_whole(cls) -> bool:
        return "writes" in vars(cls) or any("writes" in vars(base) for base in cls.__bases__)


class AwaitingAnswerOutputs(DeclaredProjectionOutputs):
    """Shared output declaration for writers of ``AwaitingAnswerSource``."""

    __slots__ = ()

    @ClassFact
    def writes(cls) -> tuple[type[ProducedRow], ...]:
        from agent_comms.messaging.bus_tables import AwaitingAnswerSource
        return (AwaitingAnswerSource,)


class ActivityDisplayOutputs(DeclaredProjectionOutputs):
    """Shared output declaration for writers of bus activity and display indices."""

    __slots__ = ()

    @ClassFact
    def writes(cls) -> tuple[type[ProducedRow], ...]:
        from agent_comms.messaging.bus_activity_index import BusActivityIndex
        from agent_comms.messaging.bus_display_index import BusDisplayIndex
        return (BusActivityIndex, BusDisplayIndex)
