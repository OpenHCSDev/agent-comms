"""Named start rules: each check's type selects the rules to apply."""

from __future__ import annotations

from abc import abstractmethod
from dataclasses import dataclass
from typing import ClassVar

from metaclass_registry.declared_family import DeclaredFamily

from agent_comms.registry.threads import Thread


@dataclass(frozen=True, kw_only=True)
class ClaimedThreadCheck:
    """Rule check carrying the current thread and claim generation."""

    current: Thread
    claim_generation: int



class ReservationViolationError(ValueError):
    def __init__(self, rule: ReservationRule, check: RuleCheck | None = None):
        self.rule = rule
        super().__init__(f"{rule.declared_name}: {rule.explanation_for(check)}")


class RuleCheck:
    """A check selects applicable declarations from the one reservation rule family."""

    def require_valid(self) -> None:
        for cls in type(self).__mro__:
            for declaration in ReservationRule.rules_for(cls):
                rule = declaration()
                if rule.violated(self):
                    raise ReservationViolationError(rule, self)


class ReservationRule(DeclaredFamily, affix="Rule"):
    check_type: ClassVar[type[RuleCheck]]
    explanation: ClassVar[str]
    _rules_by_check: ClassVar[dict[type[RuleCheck], tuple[type[ReservationRule], ...]]] = {}

    def __init_subclass__(cls, **kwargs: object) -> None:
        super().__init_subclass__(**kwargs)
        if 'check_type' in vars(cls):
            own = ReservationRule._rules_by_check.get(cls.check_type, ())
            ReservationRule._rules_by_check[cls.check_type] = own + (cls,)

    @classmethod
    def rules_for(cls, check_type: type) -> tuple[type[ReservationRule], ...]:
        return cls._rules_by_check.get(check_type, ())

    def explanation_for(self, check: RuleCheck | None) -> str:
        """The declared sentence, unless this rule reads the check to say what changed."""
        return self.explanation

    def refusing(self, check: RuleCheck) -> None:
        """Tell whoever the refused check was for. Most refusals leave it as it was."""

    @abstractmethod
    def violated(self, check: RuleCheck) -> bool: ...


class WorktreeMatchesRule(ReservationRule, declared_name=None):
    """Violated when a check's captured owner worktree no longer matches."""

    def violated(self, check: RuleCheck) -> bool:
        return not check.worktree_matches()
