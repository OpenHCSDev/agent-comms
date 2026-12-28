"""Files shipped with the teammate, independent of any machine's configuration."""

from importlib.resources import files
from pathlib import Path
from typing import ClassVar


class TeamPackage:
    """The installed package owns its instructions and their declared locations."""

    @classmethod
    def rules(cls) -> Path:
        return Path(str(files(__package__) / "rules"))

    reading_order: ClassVar[tuple[str, ...]] = (
        "spine",
        "slop",
        "trace",
        "team",
        "no-waiting",
        "evidence",
        "talk",
    )
    """The one declaration of the order every deal and unit prompt presents the rules in. The
    papers are dealt before all of them; the spine comes next and kills the hedge on what they
    proved; slop is what they define and its theorem index; then the team the work belongs to,
    the stall it must not wait in, the evidence a claim needs and how it is said. A rule this
    tuple does not name still loads, after the named ones in name order; the package test holds
    the tuple to exactly the packaged rules."""

    @classmethod
    def rules_files(cls) -> tuple[Path, ...]:
        """All package rule files in the reading order, shared by review, every deal and the
        Claude hook (.claude/hooks/rule_gate.py), which imports this dependency-free module."""
        rules = tuple(sorted(
            (path for path in cls.rules().iterdir() if path.is_file()),
            key=lambda path: (cls.reading_order.index(path.stem)
                              if path.stem in cls.reading_order else len(cls.reading_order),
                              path.name),
        ))
        if not rules:
            raise ValueError("The packaged teammate rules directory is empty.")
        return rules

    papers: ClassVar[tuple[str, ...]] = ("semantic-completeness", "less-is-harder")
    """The dealt papers in reading order, by their directory under `paper/`: the hierarchy every
    rule is a consequence of, then the price of proving anything unnecessary."""

    @classmethod
    def paper(cls) -> tuple[Path, ...]:
        """Every dealt paper's parts in reading order, each part one default read. Figures sit in
        each paper's `figures/`; paper1's supplement in `semantic-completeness/supplement` is
        optional and never dealt."""
        root = Path(str(files(__package__) / "paper"))
        return tuple(part for name in cls.papers for part in sorted((root / name).glob("*.md")))

    @classmethod
    def skill(cls) -> Path:
        return Path(str(files("agent_comms.skills") / "comms-team/SKILL.md"))

    @classmethod
    def watcher_skill(cls) -> Path:
        """The assigned watcher's role; work-event notices do not carry it."""
        return Path(str(files("agent_comms.skills") / "backseat-coding/SKILL.md"))

    @classmethod
    def watcher_cue(cls) -> str:
        """The wake section of that same role for existing context refreshes."""
        return cls.instruction_section(cls.watcher_skill(), "When you wake")

    @classmethod
    def recovery_cue(cls) -> str:
        """The spine owns recovery guidance, including stale proposed next steps."""
        return cls.instruction_section(cls.rules() / "spine.md", "After context replacement")

    @staticmethod
    def instruction_section(path: Path, title: str) -> str:
        """Read one declared Markdown section; missing or empty instructions fail loudly."""
        _before, heading, body = path.read_text(encoding="utf-8").partition(f"\n## {title}\n")
        if not heading:
            raise ValueError(f"Packaged instructions {path} have no section {title!r}.")
        cue = body.partition("\n## ")[0].strip()
        if not cue:
            raise ValueError(f"Packaged instructions {path} have an empty section {title!r}.")
        return f"## {title}\n\n{cue}"

    @classmethod
    def counter_dogma(cls) -> Path:
        return Path(str(files(__package__) / "counter_dogma.md"))

    @classmethod
    def patterns(cls) -> Path:
        return Path(str(files(__package__) / "patterns.md"))

    @classmethod
    def voice(cls) -> Path:
        return Path(str(files(__package__) / "voice.md"))
