"""Named ordinary-turn authority checks in the existing reservation rule family."""

from __future__ import annotations

from agent_comms.execution.reservation_rules import ReservationRule, RuleCheck


class UnconditionalViolationRule(ReservationRule, declared_name=None):
    """An ordinary-turn check whose presence itself records the authority violation."""

    def violated(self, check: RuleCheck) -> bool:
        return True


class MissingTurnOwnerCheck(RuleCheck):
    pass


class MissingTurnOwnerRule(UnconditionalViolationRule):
    check_type = MissingTurnOwnerCheck
    explanation = "The ordinary turn's registered owner no longer exists."


class MissingAcceptedInputCheck(RuleCheck):
    pass


class MissingAcceptedInputRule(UnconditionalViolationRule):
    check_type = MissingAcceptedInputCheck
    explanation = "The accepted live input acknowledgement is missing."


class UnboundOrdinaryInputCheck(RuleCheck):
    pass


class UnboundOrdinaryInputRule(UnconditionalViolationRule):
    check_type = UnboundOrdinaryInputCheck
    explanation = "The durable input binding refused the exact native input."


class UnconsumedDependencyCheck(RuleCheck):
    pass


class UnconsumedDependencyRule(UnconditionalViolationRule):
    check_type = UnconsumedDependencyCheck
    explanation = "The dependency wait changed before its durable consumption."
