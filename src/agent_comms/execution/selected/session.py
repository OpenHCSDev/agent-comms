from __future__ import annotations

import os
from dataclasses import (
    dataclass,
    field,
)
from pathlib import Path
from typing import TYPE_CHECKING

from python_introspect.nominal.field_codec import boundary_decoder

from agent_comms.coordination.errors import IdentityConflict
from agent_comms.coordination.work import CoordinationWork
from agent_comms.execution.fresh_private_session import create_fresh_private_session
from agent_comms.execution.launch_runtime import RestartEnvironment
from agent_comms.execution.native_arguments import (
    NativeArguments,
    NativeInputProofArgument,
)
from agent_comms.execution.native_entries import NativeEvidenceScope
from agent_comms.execution.native_evidence_read import session_location
from agent_comms.execution.native_failures import NativePiUnavailable
from agent_comms.execution.native_session_files import NativeSessionFiles
from agent_comms.execution.native_session_reopen import NativeSessionIdentity
from agent_comms.execution.participant_identity import ParticipantIdentity
from agent_comms.execution.pi_vocabulary import ThinkingChoice
from agent_comms.execution.thread_launch import ThreadLaunch
from agent_comms.storage.private_path import PrivateFileRole

if TYPE_CHECKING:
    from agent_comms.execution.selected.participant import SelectedParticipant


@dataclass(frozen=True)
class SelectedSession:
    """Hold the chosen native session before writing its first input.

    The directory is reserved for launch files and tools. A previously selected
    saved journal may live elsewhere.
    """
    directory: Path

    @property
    def path(self) -> Path | None:
        return None

    @property
    def session_file(self) -> str | None:
        """Wire projection of the original selected source, not another field."""
        return None

    def attestation(self):
        from agent_comms.execution.native_attestation import PendingAttestation

        return PendingAttestation()

    def tracked_attestation(self, current):
        return current

    def launch_arguments(self, thinking_level: type[ThinkingChoice]) -> tuple[str, ...]:
        return NativeArguments(()).with_thinking(thinking_level).argv

    def launch_environment(self, agent_dir: Path, original) -> tuple[dict[str, str], RestartEnvironment]:
        environment = ThreadLaunch.strip(dict(os.environ))
        environment.update(original or {})
        configuration = RestartEnvironment.inherit(environment).for_agent(agent_dir)
        environment["PI_OFFLINE"] = "1"
        return environment, configuration

    def attest(self, identity: NativeSessionIdentity) -> Path:
        # Only an unselected new session uses the originally allocated directory.
        return session_location(self.directory, identity.session_file)

    def verify_start(self, actual: NativeSessionIdentity) -> Path:
        return self.attest(actual)

    def require_context(self, context) -> None:
        self.attest(context.session_identity())

    def continued(self, context) -> SelectedSession:
        raise NativePiUnavailable("An unselected session cannot own a tracked native continuation")

    def files(self, root: Path) -> NativeSessionFiles:
        raise NativePiUnavailable("An unselected session has no bus-owned proof")

    def proof_arguments(self, root: Path) -> tuple[str, ...]:
        return ()

    def session_arguments(self) -> tuple[str, ...]:
        return ()

    @classmethod
    @boundary_decoder
    def for_launch(
        cls, directory: Path, path: Path | None, *, root: Path,
        worktree: Path, owner: ParticipantIdentity,
    ) -> SelectedSession:
        identity = (create_fresh_private_session(root, worktree=worktree) if path is None
                    else NativeEvidenceScope.locate_session(str(path)))
        return SavedSelectedSession(directory, owner=owner, identity=identity)

    @classmethod
    async def prepare(
        cls,
        participant: SelectedParticipant,
        path: Path | None,
        execution,
    ) -> SelectedSession:
        """Borrow the original execution's acquired artifact for its header read.

        SelectedExecution validates before selecting this participant. This
        joined preparation shares that immutable acquisition; standalone
        for_launch remains a separate verified lookup.
        """
        def acquire() -> SelectedSession:
            directory = execution.session_directory
            thread = participant.owner.thread
            runtime = thread.runtime if path is None else thread.backend.location_type(str(path))
            return runtime.select_session(directory, execution, source_reads,
                                          participant=participant)

        with participant.cursor_delivery.measurements.operation("session_reopen"):
            async with participant.cursor_delivery.reading() as source_reads:
                return await CoordinationWork.run_worker(acquire)


@dataclass(frozen=True)
class SavedSelectedSession(SelectedSession):
    """Continue the exact captured native identity, irrespective of storage parent."""
    identity: NativeSessionIdentity = field(kw_only=True)
    owner: ParticipantIdentity = field(kw_only=True)

    def files(self, root: Path) -> NativeSessionFiles:
        return NativeSessionFiles.for_identity(self.identity, root=root, owner=self.owner)

    def proof_arguments(self, root: Path) -> tuple[str, ...]:
        proof = self.files(root).input_proof
        self.files(root).prepare_private_directory(proof.parent)
        return NativeInputProofArgument(str(proof)).argv

    def session_arguments(self) -> tuple[str, ...]:
        return ("--session", str(self.identity.path))

    def continued(self, context) -> SelectedSession:
        self.require_context(context)
        return SavedSelectedSession(self.directory, owner=self.owner,
            identity=context.session_identity())

    @property
    def path(self) -> Path:
        return self.identity.path

    @property
    def session_file(self) -> str:
        return self.identity.session_file

    def attestation(self):
        from agent_comms.execution.native_attestation import PendingAttestation

        return PendingAttestation(self.identity)

    def tracked_attestation(self, current):
        from agent_comms.execution.native_attestation import KnownSessionAttestation

        return KnownSessionAttestation(self.identity)

    def attest(self, identity: NativeSessionIdentity) -> Path:
        self.identity.require_same_session(identity)
        return self.path

    def launch_arguments(self, thinking_level: type[ThinkingChoice]) -> tuple[str, ...]:
        try:
            self.verify_start(self.identity)
        except IdentityConflict as error:
            raise NativePiUnavailable(str(error)) from error
        return super().launch_arguments(thinking_level)

    def verify_start(self, actual: NativeSessionIdentity) -> Path:
        self.identity.require_same_session(actual)
        refusal = IdentityConflict("native start requires the exact saved session")
        try:
            if self.path.resolve(strict=True) != self.path:
                raise ValueError("redirected saved session")
            info = self.path.lstat()
        except (OSError, ValueError) as error:
            raise refusal from error
        PrivateFileRole.require(info, refusal)
        return self.path

    def require_context(self, context) -> None:
        self.identity.require_context(context)
