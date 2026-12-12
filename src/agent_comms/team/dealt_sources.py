from __future__ import annotations

import inspect
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated

from agent_comms.nominal.configuration_record import ConfigurationRecord
from agent_comms.nominal.field_codec import Description
from agent_comms.projects.slop import Slop
from agent_comms.team.package import TeamPackage
from agent_comms.team.pattern_sources import PostmortemFailure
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
            "Additional files or directories containing rules or documents, added after enabled bundled sources. "
            "Paths are dealt in order; directories expand sorted .md/.txt files."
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
    """The file-selection contract a backend's deck supplies."""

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


class BundledDealtSources(DealtSources):
    """The common bundled decks and configured additional sources, shared by Settings and prompts."""

    @classmethod
    def proofs(cls) -> tuple[Path, ...]:
        """The papers every rule is a consequence of, read before any rule."""
        return TeamPackage.paper()

    @classmethod
    def patterns(cls) -> tuple[Path, ...]:
        """The worked examples dealt with the shared pattern catalog."""
        return (TeamPackage.patterns(),)

    @classmethod
    def rules(cls) -> tuple[RuleFile, ...]:
        return RuleFile.packaged()

    @classmethod
    def catalog_rungs(cls) -> tuple[Path, ...]:
        """The NRA catalog's worked cases after its index."""
        return tuple(sorted(path for path in Slop.catalog().glob("*.md") if path.name != "README.md"))

    @classmethod
    def sources(cls) -> tuple[Path, ...]:
        """One source order for every collaborator and every backend."""
        return cls.sources_for(DealtSourceSelection())

    @classmethod
    def sources_for(cls, selection: DealtSourceSelection) -> tuple[Path, ...]:
        """Compose only the enabled bundled decks plus user-configured local sources."""
        items: list[Path] = []
        if selection.include_papers:
            items.extend(cls.proofs())
        if selection.include_rules:
            items.extend(rule.path for rule in cls.rules())
        if selection.include_voice:
            items.append(TeamPackage.voice())
            items.append(Path(inspect.getfile(PostmortemFailure)))
        if selection.include_team_skill:
            items.append(TeamPackage.skill())
        if selection.include_patterns:
            items.append(Slop.catalog() / "README.md")
            items.extend(cls.catalog_rungs())
            items.extend(cls.patterns())
        items.extend(selection.expand_custom_sources())
        return tuple(dict.fromkeys(items))
