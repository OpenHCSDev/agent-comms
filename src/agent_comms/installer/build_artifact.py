"""Validated native artifacts, sharing capture with isolated interpreter observation."""

from typing import Annotated, ClassVar

from pydantic import BaseModel, ConfigDict, field_validator

from agent_comms.execution.build_observation import ArtifactObservation, FileRevisionFields
from python_introspect.nominal.field_codec import Sha256Text
from agent_comms.storage.file_observation import FileRevision


class BuildArtifact(BaseModel, ArtifactObservation, frozen=True):
    """A captured native artifact validated at the Core boundary."""

    model_config = ConfigDict(extra="forbid")
    revision: FileRevision
    sha256: Annotated[str, Sha256Text]
    revision_type: ClassVar[type[FileRevisionFields]] = FileRevision

    @field_validator("sha256")
    @classmethod
    def valid_digest(cls, value: str) -> str:
        return Sha256Text.decode(value)
