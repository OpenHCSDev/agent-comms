"""Where active background runs, told runs and asked questions live under a bus root.

Record stores inherit these declarations; WireRevision imports them without pulling in
the transport modules."""

from __future__ import annotations

from typing import ClassVar

from agent_comms.storage.locked_store import RuntimePatternFile, WatchedDirectoryFile


class BackgroundRunFile(WatchedDirectoryFile):
    """Active (non-terminal) detached run records under one bus root."""

    __slots__ = ()

    filename: ClassVar[str] = "background_runs/{run_id}.json"


class BackgroundRunLogFile(RuntimePatternFile):
    """Output from a detached run, rewritten while maintenance is open."""

    __slots__ = ()

    filename: ClassVar[str] = "logs/{run_id}.log"


class BackgroundRunExitFile(RuntimePatternFile):
    """Exit status from a detached run, written while maintenance is open."""

    __slots__ = ()

    filename: ClassVar[str] = "logs/{run_id}.exit"


class AskedQuestionFile(WatchedDirectoryFile):
    """Open and settled question records under one bus root."""

    __slots__ = ()

    filename: ClassVar[str] = "questions/{question_id}.json"
