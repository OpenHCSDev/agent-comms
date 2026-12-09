from __future__ import annotations

from dataclasses import dataclass

from agent_comms.cli_verbs.cli_verb import RootCliCommand
from agent_comms.cli_verbs.cli_result import CliResult


@dataclass(frozen=True, kw_only=True)
class StoreReconcileCliCommand[Answer: CliResult](RootCliCommand[Answer]):
    """Every declared store whose schema differs from this runtime's declarations; each
    member says what it does with one."""
