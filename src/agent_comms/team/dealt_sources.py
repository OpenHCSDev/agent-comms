from __future__ import annotations

import inspect
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated

from python_introspect.nominal.configuration_record import ConfigurationRecord
from python_introspect.nominal.field_codec import Description

from agent_comms.projects.slop import Slop
from agent_comms.team.package import TeamPackage
from agent_comms.team.pattern_sources import PostmortemFailure
from agent_comms.team.rule_file import RuleFile

_CUSTOM_DIR_SUFFIXES = frozenset({".md", ".txt"})


@dataclass(frozen=True, kw_only=True)
class DealtSourceSelection(ConfigurationRecord):
    """Which bundled decks and custom local files/directories a rule deal supplies."""

    include_counter_dogma: Annotated[
        bool,
        Description("Deal the compact Counter-Dogma Brief (key theorems and counterexamples from TOSEM and JAIR)"),
    ] = True
    include_papers: Annotated[
        bool,
        Description("Deal the full bundled foundational papers (TOSEM and JAIR; ~410 KB, opt-in)"),
    ] = False
    include_rules: Annotated[
        bool,
        Description("Deal the bundled standing rule files"),
    ] = True
    include_voice: Annotated[
        bool,
        Description("Deal the bundled voice guide and recorded failure catalog (opt-in)"),
    ] = False
    include_patterns: Annotated[
        bool,
        Description("Deal the bundled refactoring pattern table and worked examples (patterns.md)"),
    ] = True
    include_catalog_rungs: Annotated[
        bool,
        Description("Deal the full NRA pattern catalog rung files (~76 KB; read on demand when a verdict cites a pattern ID)"),
    ] = False
    include_team_skill: Annotated[
        bool,
        Description("Deal the bundled multi-agent team collaboration skill (opt-in)"),
    ] = False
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


class BundledDealtSources:
    """The common bundled decks and configured additional sources, shared by Settings and prompts."""

    @classmethod
    def counter_dogma(cls) -> tuple[Path, ...]:
        """The compact theorem and counterexample brief dealt ahead of every rule."""
        return (TeamPackage.counter_dogma(),)

    @classmethod
    def proofs(cls) -> tuple[Path, ...]:
        """The full papers every rule is a consequence of (opt-in via include_papers)."""
        return TeamPackage.paper()

    @classmethod
    def patterns(cls) -> tuple[Path, ...]:
        """The worked examples dealt with the shared pattern table."""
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
        if selection.include_counter_dogma:
            items.extend(cls.counter_dogma())
        if selection.include_papers:
            items.extend(cls.proofs())
        if selection.include_rules:
            items.extend(rule.path for rule in cls.rules())
        if selection.include_voice:
            items.append(TeamPackage.voice())
            items.append(Path(inspect.getfile(PostmortemFailure)))
        if selection.include_team_skill:
            items.append(TeamPackage.skill())
        if selection.include_catalog_rungs:
            items.append(Slop.catalog() / "README.md")
            items.extend(cls.catalog_rungs())
        if selection.include_patterns:
            items.extend(cls.patterns())
        items.extend(selection.expand_custom_sources())
        return tuple(dict.fromkeys(items))
