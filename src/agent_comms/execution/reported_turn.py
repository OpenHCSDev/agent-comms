"""The turn's reporting identity, shared by turn and goal owners."""

from __future__ import annotations

from abc import abstractmethod
from dataclasses import dataclass

from metaclass_registry.declared_family import DeclaredFamily
from python_introspect.nominal.field_codec import JsonShapeFamily, JsonShapeMember

from agent_comms.nominal.field_codec import TurnId


class ReportedTurnState(DeclaredFamily, JsonShapeFamily, JsonShapeMember, affix="ReportedTurnState"):
    """The reporting turn is a state; null/text remain the existing wire forms."""

    @abstractmethod
    def reports(self, turn: ReportedTurnState) -> bool: ...


@dataclass(frozen=True)
class NoReportedTurn(ReportedTurnState):
    value: None = None

    def reports(self, turn: ReportedTurnState) -> bool:
        return False


@dataclass(frozen=True)
class ReportedTurn(ReportedTurnState):
    value: TurnId

    def reports(self, turn: ReportedTurnState) -> bool:
        return turn == self
