"""Reader-local output progress over the run store's retained execution and log."""

from collections.abc import Generator
from dataclasses import dataclass, field

from agent_comms.presentation import WireRevision
from agent_comms.storage.file_append import AppendedBytes, FileAppendCursor, FileAppendStart
from agent_comms.transport.background_runs import AbsentRun, BackgroundRunStore, StoredBackgroundRun
from agent_comms.ui_model.surface_observation import (
    RunOutputInterest, RunOutputObserved, RunOutputUnreadable,
)


@dataclass
class RunOutputCursor:
    """A byte cut and last publication; neither owns or settles the execution."""

    interest: RunOutputInterest
    cut: FileAppendCursor = field(default_factory=FileAppendStart)
    published: StoredBackgroundRun = field(default_factory=AbsentRun)

    def read_round(
        self, store: BackgroundRunStore, revision: WireRevision, limit: int,
    ) -> Generator[RunOutputObserved | RunOutputUnreadable]:
        """Finish a finite captured prefix; ongoing appends belong to the next round."""
        try:
            chunk = yield from self.read_next(store, revision, limit)
            stop = chunk.revision.size
            while chunk.stop < stop:
                chunk = yield from self.read_next(store, revision, min(limit, stop - chunk.stop))
        except (OSError, ValueError) as error:
            yield RunOutputUnreadable(revision, self.interest, error)

    def read_next(
        self, store: BackgroundRunStore, revision: WireRevision, limit: int,
    ) -> Generator[RunOutputObserved, None, AppendedBytes]:
        run = self.interest.current(store)
        chunk = run.read_output(self.cut, limit=limit)
        self.cut = chunk
        if chunk.content or run != self.published:
            self.published = run
            yield RunOutputObserved(revision, self.interest, run, chunk)
        return chunk
