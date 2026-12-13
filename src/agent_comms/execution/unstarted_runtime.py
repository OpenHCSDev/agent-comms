"""The runtime location before a backend has acquired saved state."""

from __future__ import annotations

from dataclasses import dataclass

from agent_comms.execution.agent_backend import (
    AgentBackend,
    FailedCompaction,
    RuntimeLocation,
    TurnPublicationRecorder,
)
from agent_comms.execution.history_view import ForkOwnHistory
from agent_comms.execution.transcript_sources import ExternalTranscript
from agent_comms.transcript.no_native_transcript_cursor import NoNativeTranscriptCursor


class ExternalTranscriptLocation(RuntimeLocation):
    """Runtime location whose conversation history is paged from `ExternalTranscript`."""

    def read_keys(self) -> tuple[str, ...]:
        """External-transcript runtimes have no Pi JSONL transcript files to index."""
        return ()

    def history_locations(self, thread, registry, visited):
        yield self, thread.parent.own_history
        yield from thread.inherited_history(registry, visited)

    def view_from_fork(self, view, fork_birth):
        """history_source reads the asking thread's own records, whichever thread this location
        came from. A fork's own work is all after its birth, so no date can filter it."""
        return ForkOwnHistory()

    def transcript_cursor(self, frontier, cut, *, source):
        return NoNativeTranscriptCursor(
            source=source, offset=cut.offset, wire=frontier, file=cut.file_identity(),
        )

    def record_turn_publication(
        self,
        transcripts: TurnPublicationRecorder,
        *,
        lease: object,
        checkpoint: object,
        routing: object,
        published: tuple[object, ...],
        incarnation: object,
        thread: object,
    ) -> None:
        del transcripts, lease, checkpoint, routing, published, incarnation, thread

    def external_records(self, root, incarnation):
        return self.history_source(root, incarnation)

    def history_source(self, root, incarnation):
        return ExternalTranscript(root, incarnation)


class UnwrittenRuntimeLocation(ExternalTranscriptLocation, declared_name=None):
    """A runtime location with no recorded transcript write timestamp."""

    def history_locations(self, thread, registry, visited):
        yield from thread.inherited_history(registry, visited)
        yield self, thread.parent.own_history

    def is_resumable(self) -> bool:
        return False

    def last_written(self) -> float:
        return 0.0

    def arguments(self):
        return {}

    @property
    def read_key(self) -> str | None:
        return None


@dataclass(frozen=True)
class UnstartedRuntime(UnwrittenRuntimeLocation):
    owner: type[AgentBackend]

    @property
    def backend(self):
        return self.owner

    @property
    def path(self) -> str:
        raise ValueError("Canonical saved session required")

    def require_forkable(self):
        raise ValueError("Canonical saved session required")

    async def compact(self, operation):
        return FailedCompaction("This thread has no saved session to compact.")

    def new_location(self, root, worktree):
        return self.owner.new_location(root, worktree)

    def select_session(self, directory, execution, source_reads, *, participant):
        location = participant.comms.registry.claim_fresh_session(participant)
        return location.select_session(
            directory, execution, source_reads, participant=participant,
        )

    def storage_files(self):
        return ()
