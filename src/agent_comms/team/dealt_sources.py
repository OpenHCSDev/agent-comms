from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated

from agent_comms.nominal.configuration_record import ConfigurationRecord
from agent_comms.nominal.field_codec import Description
from agent_comms.team.rule_file import RuleFile

_CUSTOM_DIR_SUFFIXES = frozenset({".md", ".txt"})


@dataclass(frozen=True, kw_only=True)
class DealtSourceSelection(ConfigurationRecord):
    """Which bundled decks and custom local files/directories a rule deal supplies."""

    include_papers: Annotated[
        bool,
        Description("Deal the bundled foundational papers (TOSEM and JAIR)"),
    ] = True
    include_rules: Annotated[
        bool,
        Description("Deal the bundled standing rule files"),
    ] = True
    include_voice: Annotated[
        bool,
        Description("Deal the bundled voice guide and recorded failure catalog"),
    ] = True
    include_patterns: Annotated[
        bool,
        Description("Deal the bundled refactoring pattern catalog and worked examples"),
    ] = True
    include_team_skill: Annotated[
        bool,
        Description("Deal the bundled multi-agent team collaboration skill"),
    ] = True
    custom_sources: Annotated[
        tuple[str, ...],
        Description(
            "Additional user rule/document files or directories dealt in order "
            "(directories expand sorted .md/.txt files)"
        ),
    ] = ()

    def expand_custom_sources(self) -> tuple[Path, ...]:
        """Resolve each configured local path, failing loud when a configured source is missing."""
        resolved: list[Path] = []
        for entry in self.custom_sources:
            raw = entry.strip()
            if not raw:
                continue
            target = Path(raw).expanduser().resolve()
            if not target.exists():
                raise FileNotFoundError(f"Configured rule_gate.custom_sources path does not exist: {target}")
            if target.is_dir():
                matched = sorted(
                    child for child in target.rglob("*")
                    if child.is_file() and child.suffix.lower() in _CUSTOM_DIR_SUFFIXES
                )
                resolved.extend(matched)
            else:
                resolved.append(target)
        return tuple(dict.fromkeys(resolved))


class DealtSources(ABC):
    """Which files a session is dealt and which rules its audit answers. The deck
    readers (agent_comms_hooks.skill.DeckReader) are the one list, for every backend."""

    @classmethod
    @abstractmethod
    def rules(cls) -> tuple[RuleFile, ...]: ...

    @classmethod
    @abstractmethod
    def sources(cls) -> tuple[Path, ...]:
        """The default files ordered read in full: the rules themselves, never a copy."""

    @classmethod
    def sources_for(cls, selection: DealtSourceSelection) -> tuple[Path, ...]:
        """The files dealt under ``selection`` (bundled toggles + custom local sources)."""
        return tuple(dict.fromkeys((*cls.sources(), *selection.expand_custom_sources())))
