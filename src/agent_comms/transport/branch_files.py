"""Where active background runs, told runs and asked questions live under a bus root.

Record stores inherit these declarations; WireRevision imports them without pulling in
the transport modules."""

from __future__ import annotations

from pathlib import Path
from typing import ClassVar

from agent_comms.storage.locked_store import PatternFile, RuntimeFile


class BackgroundRunFile(PatternFile, RuntimeFile):
    """Active (non-terminal) detached run records under one bus root."""

    __slots__ = ()

    filename: ClassVar[str] = "background_runs/{run_id}.json"

    @classmethod
    def source_paths(cls, root: Path) -> tuple[Path, ...]:
        return (cls.watch_directory(root),)


class ToldBackgroundRunFile(PatternFile, RuntimeFile):
    """Settled (told) detached run records retained for background_status."""

    __slots__ = ()

    filename: ClassVar[str] = "background_runs/told/{run_id}.json"


class BackgroundRunLogFile(PatternFile, RuntimeFile):
    """Output from a detached run, rewritten while maintenance is open."""

    __slots__ = ()

    filename: ClassVar[str] = "logs/{run_id}.log"


class BackgroundRunExitFile(PatternFile, RuntimeFile):
    """Exit status from a detached run, written while maintenance is open."""

    __slots__ = ()

    filename: ClassVar[str] = "logs/{run_id}.exit"


class AskedQuestionFile(PatternFile, RuntimeFile):
    """Open and settled question records under one bus root."""

    __slots__ = ()

    filename: ClassVar[str] = "questions/{question_id}.json"

    @classmethod
    def source_paths(cls, root: Path) -> tuple[Path, ...]:
        return (cls.watch_directory(root),)
