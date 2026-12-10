"""Configure the existing session deal without replacing its evidence."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Annotated

from agent_comms.cli_verbs.cli_verb import CliBus
from agent_comms.cli_verbs.cli_command import TargetCommand
from agent_comms.cli_verbs.cli_result import TargetEditResult
from agent_comms.nominal.field_codec import Argument, PathText, RecordMember
from agent_comms.team.rule_deal import RuleGateSettings, SessionRuleDeal


@dataclass(frozen=True)
class RuleGateConfiguredResult(RecordMember, TargetEditResult):
    stem: Annotated[Path, PathText]
    settings: RuleGateSettings


@dataclass(frozen=True)
class ThreadRuleGateConfiguredResult(RecordMember, TargetEditResult):
    """A thread's rule gate settings after an edit: what its Settings scope now resolves to."""

    thread: str
    settings: RuleGateSettings


@dataclass(frozen=True, kw_only=True)
class RuleGateCommand(RuleGateSettings, TargetCommand, declared_name=None):
    help = "Configure this session's rule reads and refreshes"


@dataclass(frozen=True, kw_only=True)
class RuleGateCliCommand(RuleGateCommand, declared_name="rule-gate"):
    """A session outside any bus thread: its record is the only place its settings live."""

    stem: Annotated[Path, PathText, Argument(flags=("stem",))]

    def apply(self, ctx: CliBus) -> RuleGateConfiguredResult:
        deal = SessionRuleDeal(self.stem.resolve())
        deal.configure(RuleGateSettings.capture(self))
        return RuleGateConfiguredResult(deal.stem, RuleGateSettings.capture(deal.current()))
