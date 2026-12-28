"""Authenticated native owner messages; private context is not a model tool call."""

from __future__ import annotations

from abc import abstractmethod
from dataclasses import dataclass, field

from metaclass_registry.declared_family import DeclaredFamily

from agent_comms.team.pi_rule_gate import PiRuleGate
from agent_comms.transport.tool_declaration import SelectedToolDenied


@dataclass(frozen=True)
class AuthenticatedOwnerRequest:
    token: str = field(repr=False)

    def require_token(self, expected_token: str) -> None:
        if self.token != expected_token:
            raise SelectedToolDenied("Native owner request is not authenticated")


class OwnerContext(DeclaredFamily, affix="Context"):
    @abstractmethod
    async def reply(self, gate: PiRuleGate) -> dict[str, object]: ...


@dataclass(frozen=True)
class CompactionContext(OwnerContext):
    async def reply(self, gate: PiRuleGate) -> dict[str, object]:
        return {"ok": True, "recovery": await gate.private_recovery()}


@dataclass(frozen=True)
class OwnerContextRequest(AuthenticatedOwnerRequest):
    context: OwnerContext
