"""The selected interpreter's observed native build, not its repository ancestry."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar, Self

from pydantic import BaseModel, ConfigDict, model_validator

from agent_comms.execution import build_observation
from agent_comms.execution.build_observation import (
    ArtifactObservation,
    InterpreterObservation,
    ProjectBuildObservation,
    ProjectProviderFile,
)
from agent_comms.installer.build_artifact import BuildArtifact
from agent_comms.installer.interpreter_operation import ProbeProgram, TargetProbe


class InterpreterBuild(BaseModel, frozen=True):
    """An existing build record without an interpreter observation is unqualified."""

    model_config = ConfigDict(extra="forbid")

    def __str__(self) -> str:
        return "unrecorded interpreter"

    def matches(self, actual: RecordedInterpreterBuild) -> bool:
        """Absent evidence cannot make a cached runtime eligible for reuse."""
        return False

    def require_recorded(self) -> RecordedInterpreterBuild:
        raise ValueError("The runtime has no recorded interpreter build")


class RecordedInterpreterBuild(InterpreterBuild, InterpreterObservation, frozen=True):
    """Native artifact identity, with the invoked environment kept separately."""

    artifacts: tuple[BuildArtifact, ...]
    artifact_type: ClassVar[type[ArtifactObservation]] = BuildArtifact

    @model_validator(mode="after")
    def valid_observation(self) -> Self:
        InterpreterObservation.__post_init__(self)
        return self

    def __str__(self) -> str:
        images = ", ".join(f"{artifact.path} sha256={artifact.sha256}"
                           for artifact in self.artifacts)
        return f"interpreter {self.invoked} [{self.abi}]: {images}"

    def matches(self, actual: RecordedInterpreterBuild) -> bool:
        return self == actual

    def require_recorded(self) -> RecordedInterpreterBuild:
        return self


class RecordedProjectBuild(BaseModel, ProjectBuildObservation, frozen=True):
    """Validate portable project and native interpreter evidence at the Core boundary."""

    model_config = ConfigDict(extra="forbid")
    interpreter: RecordedInterpreterBuild
    interpreter_type: ClassVar[type[InterpreterObservation]] = RecordedInterpreterBuild


class InterpreterBuildProbe(TargetProbe[RecordedInterpreterBuild]):
    def run(self) -> RecordedInterpreterBuild:
        return RecordedInterpreterBuild.capture()


class InterpreterBuildProgram(ProbeProgram):
    """Observe a foreign interpreter through the shared stdlib-only entry file."""

    def entry(self) -> tuple[str | Path, ...]:
        return "-I", "-B", Path(build_observation.__file__)


@dataclass(frozen=True)
class ProjectBuildProgram(InterpreterBuildProgram):
    """The provider's qualified module name is resolved inside the target prefix."""

    provider: str

    def entry(self) -> tuple[str | Path, ...]:
        return *super().entry(), self.provider


@dataclass(frozen=True)
class ProjectFileBuildProgram(InterpreterBuildProgram, ProjectProviderFile):
    """Use an explicit standalone provider against an unchanged target prefix."""

    def entry(self) -> tuple[str | Path, ...]:
        return *super().entry(), self.argument, self.path
