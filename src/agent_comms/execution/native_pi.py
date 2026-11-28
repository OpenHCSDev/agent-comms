"""Pinned Pi RPC execution with durable attempt-bound context evidence.

Native proof records the model context; the coordinator owns disposition and
publication. Verified package and send authority remain required for every turn.
"""

from __future__ import annotations

import os
import shutil
import sys
from abc import ABC
from dataclasses import dataclass, field
from pathlib import Path

from agent_comms.coordination.errors import IdentityConflict
from agent_comms.execution.launch_root import LaunchRoot, started
from agent_comms.execution.launch_runtime import LaunchRuntime, RestartEnvironment
from agent_comms.execution.thread_launch import ThreadLaunch
from agent_comms.execution.native_arguments import NativeArguments, SelectedModel
from agent_comms.execution.native_entries import (
    NO_EVIDENCE_READ,
    NativeEvidenceRead,
    NoEvidenceRead,
)
from agent_comms.execution.native_evidence_read import NativeInputUncommitted
from agent_comms.execution.native_failure_reads import (
    NativeOperationFailureRead,
    NativeResponseFailureRead,
)
from agent_comms.execution.native_failures import NativePiUnavailable, NativeRequestFailure
from agent_comms.execution.native_input_proof import NativeContextProof
from agent_comms.execution.native_session_files import NativeAgentSettings, NativeSessionFiles
from agent_comms.execution.participant_identity import ParticipantIdentity
from agent_comms.execution.pi_vocabulary import NoThinkingOverride, ThinkingChoice
from agent_comms.execution.private_nk_entrypoint import RootLaunch
from agent_comms.execution.selected.session import SelectedSession
from agent_comms.installer.active_route import ActiveRoute, resolve_comms_route
from agent_comms.installer.native_package import MANIFEST, SYSTEM_PROMPT, VerifiedNativePackage
from agent_comms.nominal.field_codec import InputId
from agent_comms.team.deal_delivery import DealDelivery, EmptyDealDelivery, SystemPromptDelivery
from agent_comms.transport.native_tool_mode import NativeToolMode


class NativeEmptyAnswer(NativeRequestFailure):  # noqa: N818 - nominal model outcome
    """The model completed, but supplied no answer text; the runtime is available."""

    def __init__(self) -> None:
        super().__init__("The model finished with no text")


class InputCommitment:
    """What the observed session durably committed for one input, asked for a prompt digest."""

    def matches(self, digest: str) -> bool:
        return False


@dataclass(frozen=True)
class CommittedInput(InputCommitment):
    digest: str

    def matches(self, digest: str) -> bool:
        return self.digest == digest


class NativePiInputNotSent(NativePiUnavailable):
    """The input never entered its prompt writer; this does not permit replay."""

    def __init__(self, error, attestation):
        self.attestation = attestation
        super().__init__(f"Native Pi failed before prompt claim_scope; input not sent: {error}")

    def diagnostic_evidence(self):
        return {
            **super().diagnostic_evidence(),
            "input_disposition": "not_sent",
            "initialization": self.attestation.diagnostic_evidence,
        }

    @property
    def public_failure(self):
        return str(self)


class NativePiPromptRejected(NativePiUnavailable):
    """A refusal matched to its RPC request; it permits neither retry nor new input."""

    def __init__(self, response: NativeResponseFailureRead):
        self.response = response
        # Pi's own words reach the failure, not just the diagnostic file: on 2026-11-07 a
        # thread could not resume because summarisation hit "The usage limit has been
        # reached", and the turn reported only that something had been rejected.
        reason = response.error.text_or("")
        super().__init__(
            f"Native Pi rejected the tracked prompt: {reason}" if reason
            else "Native Pi rejected the tracked prompt (see diagnostic)")

    def publish(self, publisher):
        return publisher(self.public_failure, native_response=self.response, source_error=self)


class NativePiOperationFailed(NativePiUnavailable):
    """Keep the native event private while reporting a fixed public failure."""

    def __init__(self, event: NativeOperationFailureRead) -> None:
        self.event = event
        super().__init__("Native Pi refused an operation (see diagnostic)")

    def diagnostic_evidence(self) -> dict[str, object]:
        return {**super().diagnostic_evidence(), "operation": self.event.error}


def main() -> int:
    """Run the active route's pinned Pi for ordinary ACP owner sessions."""
    root = LaunchRoot.startup(sys.argv, ActiveRoute.published_launch)
    started()
    package = RootLaunch.derive(resolve_comms_route(root.path)).require_private().validate()
    environment = dict(os.environ)
    argv, environment = NativePiRpcLaunch.bootstrap(
        package, tuple(sys.argv[1:]), Path.cwd(), environment,
        RestartEnvironment.inherit(environment),
        LaunchRuntime.running(), SystemPromptDelivery(SYSTEM_PROMPT),
    )
    os.execvpe(argv[0], list(argv), environment)
    return 0


@dataclass(frozen=True, slots=True)
class NativeTurnResult:
    def require_publishable(self) -> None:
        if not self.text:
            raise IdentityConflict("successful model produced no publishable response")

    text: str
    context: NativeContextProof


class RequestedSessionFile(ABC):
    """An optional requested session file path compared against a retained managed launch."""

    def resolved_path(self):
        pass

    @classmethod
    def from_optional(cls, value: str | None) -> RequestedSessionFile:
        return AbsentRequestedSessionFile() if value is None else HeldRequestedSessionFile(value)


@dataclass(frozen=True)
class AbsentRequestedSessionFile(RequestedSessionFile):
    """Absent `RequestedSessionFile` carrying no value."""


@dataclass(frozen=True)
class HeldRequestedSessionFile(RequestedSessionFile):
    """Held `RequestedSessionFile` carrying its present value."""

    value: str

    def resolved_path(self):
        return Path(self.value).absolute()


@dataclass(frozen=True, slots=True)
class NativePiRpcLaunch:
    """Verified native Pi subprocess launch, not an authorization to send input."""

    argv: tuple[str, ...]
    cwd: Path
    env: dict[str, str]
    session: SelectedSession
    package: VerifiedNativePackage
    delivery: DealDelivery

    root: Path = field(kw_only=True)
    configuration: RestartEnvironment = field(kw_only=True)
    runtime: LaunchRuntime = field(kw_only=True)

    @classmethod
    def bootstrap(
        cls, package: VerifiedNativePackage, arguments, cwd, environment, configuration: RestartEnvironment,
        runtime: LaunchRuntime, delivery: DealDelivery,
    ):
        """Encode the held launch configuration and deal identity at the process boundary."""
        try:
            delivery_arguments = delivery.launch_arguments()
        except OSError as error:
            raise NativePiUnavailable("The selected system prompt is unavailable") from error
        env = package.node_environment(environment)
        env[ThreadLaunch.variable("worktree")] = str(cwd)
        env = runtime.environment(env)
        env.update(configuration.encode_native())
        argv = (*package.node("agent-comms-project-bootstrap.mjs"), *arguments, *delivery_arguments)
        return argv, env

    @classmethod
    def _build(cls, package, arguments, cwd, environment, session, configuration, runtime, root, delivery):
        argv, env = cls.bootstrap(
            package, arguments, cwd, environment, configuration, runtime, delivery,
        )
        return cls(argv, cwd, env, session, package, delivery,
                   root=root, configuration=configuration, runtime=runtime)

    @classmethod
    def _command_selection(
        cls, command: str, runtime: LaunchRuntime, package: VerifiedNativePackage,
    ):
        """Decode the original launcher selection without acquiring its package.

        Executable names never establish capability. Configured commands must
        name this installation's entrypoint, its pinned CLI, or the source stack
        launcher; execution always uses the verified native package.
        """
        package.require_command(command, Path(NativeArguments.owner_launcher(runtime)))

    @classmethod
    def package_for_command(
        cls, command: str, runtime: LaunchRuntime, root: Path | str | None = None,
    ) -> VerifiedNativePackage:
        """Acquire the original reviewed artifact before any new native execution.

        The launch is the caller's root's; without one, this process's selection.
        """
        return RootLaunch.package_for_command(resolve_comms_route(root), command, runtime)

    @classmethod
    def catalog(
        cls, command: str, arguments: tuple[str, ...], *, package: VerifiedNativePackage, worktree: Path,
        configuration: RestartEnvironment, root: Path,
    ) -> NativePiRpcLaunch:
        """Metadata-only RPC owns an in-memory session, never a saved selection.

        Validate the configured arguments as managed RPC first. Only this
        launch owner supplies the native no-persistence choice; callers cannot
        replace a managed participant's selected source through CLI options.
        """
        try:
            arguments = NativeArguments.parse(arguments).rpc()
        except ValueError as error:
            raise NativePiUnavailable(str(error)) from error
        runtime = LaunchRuntime.running()
        cls._command_selection(command, runtime, package)
        cwd = worktree.resolve(strict=True)
        environment = dict(os.environ)
        environment.update(configuration.encode())
        return cls._managed(package, (*arguments, "--no-extensions", "--no-skills",
            "--no-context-files", "--no-session"), cwd, environment,
            SelectedSession(cwd), configuration, runtime, root, EmptyDealDelivery())

    @classmethod
    def managed(
        cls,
        command: str,
        arguments: tuple[str, ...],
        *,
        package: VerifiedNativePackage,
        worktree: Path,
        root: Path,
        owner: ParticipantIdentity,
        directory: Path,
        delivery: DealDelivery,
        environment: dict[str, str] | None = None,
        session_file: str | None = None,
    ) -> NativePiRpcLaunch:
        """Prepare managed ACP/headless execution; native evidences remain separate."""
        try:
            native_arguments = NativeArguments.parse(arguments)
            environment = native_arguments.managed_environment(environment)
            arguments = native_arguments.managed_rpc(package.path)
        except ValueError as error:
            raise NativePiUnavailable(str(error)) from error
        runtime = LaunchRuntime.running()
        cls._command_selection(command, runtime, package)
        cwd = worktree.resolve(strict=True)
        saved = Path(session_file).absolute() if session_file is not None else None
        NativeSessionFiles.prepare_private_directory(directory)
        session = SelectedSession.for_launch(directory, saved, root=root, worktree=cwd, owner=owner)
        agent_dir = directory / NativeAgentSettings.directory_name
        NativeSessionFiles.prepare_private_directory(agent_dir)
        environment, configuration = session.launch_environment(agent_dir, environment)
        return cls._managed(
            package, arguments, cwd, environment, session, configuration, runtime, root, delivery
        )

    @classmethod
    def _managed(
        cls, package, arguments, cwd, environment, session, configuration, runtime, root, delivery,
    ):
        """Assemble the entire key from one acquired package and selected source."""
        cwd = Path(cwd).resolve(strict=True)
        if not cwd.is_dir():
            raise NativePiUnavailable("Native Pi worktree is unavailable")
        arguments += ("--session-dir", str(session.directory))
        arguments += session.launch_arguments(NoThinkingOverride)
        arguments += session.proof_arguments(root)
        if session.path is not None:
            arguments += ("--session", str(session.path))
        return cls._build(
            package, arguments, cwd, environment, session, configuration, runtime, root, delivery
        )

    def retained_managed(
        self, command: str, arguments: tuple[str, ...], *, worktree: Path, root: Path,
        directory: Path, owner: ParticipantIdentity, delivery: DealDelivery,
        environment: dict[str, str] | None, session_file: RequestedSessionFile,
    ) -> NativePiRpcLaunch | None:
        """Derive a candidate from this acquired immutable launch, not a path cache.

        Only the session that owns the child may reuse it after comparing the complete
        launch/auth key and checking its actual saved-source revision/liveness.
        A different package or selected file needs its own fresh acquisition.
        """
        self._command_selection(command, self.runtime, self.package)
        saved = session_file.resolved_path()
        if ((saved, directory) != (self.session.path, self.session.directory)
                or self.session.files(root).owner.lookup != owner.lookup):
            return None
        agent_dir = self.session.directory / NativeAgentSettings.directory_name
        NativeSessionFiles.prepare_private_directory(agent_dir)
        native_arguments = NativeArguments.parse(arguments)
        environment = native_arguments.managed_environment(environment)
        environment, configuration = self.session.launch_environment(agent_dir, environment)
        return self._managed(
            self.package, native_arguments.managed_rpc(self.package.path),
            worktree, environment, self.session, configuration, self.runtime, root, delivery
        )

    @classmethod
    def tracked(cls, package: VerifiedNativePackage, **options) -> NativePiRpcLaunch:
        """Construct a new source/auth launch from the process's acquired artifact."""
        return cls._tracked(package, LaunchRuntime.running(), **options)

    @classmethod
    def _tracked(
        cls,
        package: VerifiedNativePackage,
        runtime: LaunchRuntime,
        *,
        worktree: Path,
        root: Path,
        session: SelectedSession,
        model: SelectedModel,
        thinking_level: type[ThinkingChoice] = NoThinkingOverride,
        environment: dict[str, str] | None = None,
        selected_tool_mode: NativeToolMode,
        delivery: DealDelivery,
    ) -> NativePiRpcLaunch:
        """Construct a complete launch through its acquired immutable artifact.

        A backend must explicitly consume this launch, not guess Pi from a basename
        or trust an RPC capability response from an arbitrary executable. This
        only establishes the executable and its resources; native input, context,
        and model-delivery proofs remain separate per-attempt observations.
        """
        session_dir, session_file = session.directory, session.path
        worktree = Path(worktree).absolute()
        session_dir = Path(session_dir).absolute()
        NativeSessionFiles.prepare_private_directory(session_dir)
        if not worktree.is_dir():
            raise NativePiUnavailable("Native Pi worktree is unavailable")
        # Native SettingsManager and AgentSession own tracked retry/compaction
        # policy. This directory isolates writable resources, not policy copies.
        agent_dir = NativeAgentSettings.prepare_directory(session_dir, model)
        tool_arguments = selected_tool_mode.launch_arguments(package.path)
        arguments = [
            "--mode",
            "rpc",
            "--no-approve",
            *model.provider_type.extension_arguments(package.path),
            *tool_arguments,
            "--session-dir",
            str(session_dir),
            *model.argv,
        ]
        arguments.extend(session.launch_arguments(thinking_level))
        arguments.extend(session.proof_arguments(root))
        if session_file is not None:
            arguments.extend(("--session", str(session_file)))
        environment = {
            **(environment or {}),
            **model.provider_type.extension_environment(),
        }
        env, configuration = session.launch_environment(agent_dir, environment)
        return cls._build(package, tuple(arguments), worktree, env, session, configuration,
                          runtime, root, delivery)


def read_tracked_input_commitment(
    session_file: Path, input_id: InputId, *, evidence: NativeEvidenceRead | NoEvidenceRead = NO_EVIDENCE_READ
) -> InputCommitment:
    """Corroborating commitment only; this cannot authorize recovery or input replay.

    An unreadable or malformed journal is not an uncommitted input and raises.
    """
    session_file = Path(session_file).absolute()
    with evidence.borrowed(session_file) as evidence:
        evidence.observe()
        try:
            return CommittedInput(evidence.tracked(input_id).message.input_digest.require())
        except NativeInputUncommitted:
            return InputCommitment()
