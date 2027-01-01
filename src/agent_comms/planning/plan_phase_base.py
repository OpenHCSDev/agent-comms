from __future__ import annotations

from abc import ABC, abstractmethod
from typing import ClassVar

from metaclass_registry.declared_family import DeclaredFamily

from agent_comms.planning.order_phase import OrderPhase
from agent_comms.planning.orders import Todo
from agent_comms.planning.phase_evidence_declarations import PhaseEvidence, PlanReadingContract
from agent_comms.registry.threads import Thread


class PhaseReading(PlanReadingContract):
    """A plan reading carrying the repository's tracked problem orders."""

    __slots__ = ()
    todos: tuple[Todo, ...]


class PhaseTask[Context, Phase: OrderPhase](ABC):
    instruction: ClassVar[str]

    @abstractmethod
    def start(
        self,
        comms: Context,
        assigner: Thread,
        phase: type[Phase],
        reading: PhaseReading,
    ) -> None: ...


class UnspecifiedPhaseTask(PhaseTask[object, OrderPhase]):
    instruction = "no checked task declared; supply its source, check and brief"

    def start(
        self,
        comms: object,
        assigner: Thread,
        phase: type[OrderPhase],
        reading: PhaseReading,
    ) -> None:
        """Readiness alone cannot authorize a fabricated order."""


class Plan(DeclaredFamily, affix="Plan"):
    """A plan the owner directs; ``document`` is its prose, which points back here."""

    document: ClassVar[str]


class TeamNativePlan(Plan, declared_name="team_native"):
    document = "plans/team-native-plan.md"


class VirtualBusPlan(Plan):
    document = "plans/VIRTUAL-BUS-PLAN.md"


class MultipleInheritancePlan(Plan):
    document = "plans/MULTIPLE-INHERITANCE-PLAN.md"


class RemainingSlopPlan(Plan):
    document = "plans/REMAINING-SLOP-PLAN.md"


class Id128NominalPlan(Plan):
    document = "plans/ID128-NOMINAL-PLAN.md"


class StoreGuardsPlan(Plan):
    document = "plans/STORE-GUARDS-PLAN.md"


class OwnerAsksPlan(Plan):
    document = "plans/OWNER-ASKS-PLAN.md"


class PackageStructurePlan(Plan):
    document = "plans/PACKAGE-STRUCTURE-PLAN.md"


class ModuleOwnershipPlan(Plan):
    """The measured move: which package owns each flat module, proved by consumers, not paths."""

    document: ClassVar[str] = "plans/MODULE-OWNERSHIP-PLAN.md"
    evidence_manifest: ClassVar[str] = "docs/plan-evidence/module-map-manifest.json"


class PlanPhase(OrderPhase, declared_name=None):
    """Every named phase declares its plan and the evidence that proves it done; neither has
    a default, because a phase whose work could never clear it is not a phase."""

    plan: ClassVar[type[Plan]]
    after: ClassVar[tuple[type[PlanPhase], ...]] = ()
    evidence: ClassVar[PhaseEvidence]
    task: ClassVar[PhaseTask] = UnspecifiedPhaseTask()

    def __init_subclass__(cls, **kwargs: object) -> None:
        super().__init_subclass__(**kwargs)
        PhaseEvidence.declaration_modules.add(cls.__module__)

    @classmethod
    def phase_evidence(cls) -> PhaseEvidence:
        return cls.evidence

    @classmethod
    def serving(cls, todos: tuple[Todo, ...]) -> tuple[Todo, ...]:
        return tuple(todo for todo in todos if todo.order.phase is cls)

    @classmethod
    def done(cls, reading: PhaseReading) -> bool:
        return reading.holds(cls.phase_evidence())

    @classmethod
    def holding(cls, reading: PhaseReading) -> tuple[Todo, ...]:
        """The open orders serving this phase that a unit holds."""
        return tuple(
            held
            for todo in cls.serving(reading.todos)
            if todo.holder
            for held in todo.state.open_entries(todo)
        )

    @classmethod
    def ordered(cls, reading: PhaseReading) -> bool:
        return bool(cls.holding(reading))

    @classmethod
    def ordered_since(cls, reading: PhaseReading) -> float:
        """When the phase was first ordered to its current holders; a re-sent order keeps the
        time of the first, so re-sending never restarts the clock."""
        return min(todo.first_ordered_at for todo in cls.holding(reading))

    @classmethod
    def ready(cls, reading: PhaseReading) -> bool:
        return all(phase.done(reading) for phase in cls.after) and not cls.done(reading)


PhaseEvidence.declaration_modules.add(PlanPhase.__module__)
