"""Structured surface references use the existing codec and lazy family discovery."""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated

from live_surfaces.providers import RecordProvider, SurfaceProvider

from agent_comms.nominal.field_codec import (
    Description,
    TaggedRecordMember,
    TaggedUnion,
    WireOmitDefault,
    WireOrder,
)


class CommsSurfaceProvider(
    SurfaceProvider[Path],
    TaggedUnion,
    affix="Provider",
    discovery_package="agent_comms.ui_model.surface_providers",
):
    """A message carries a provider, never a flattened terminal or dashboard buffer."""


class CommsSurfaceMember(TaggedRecordMember, CommsSurfaceProvider, declared_name=None):
    """Every provider member encodes its declared record before union dispatch."""


class CommsRecordProvider[Record](
    RecordProvider[Path, Record], CommsSurfaceMember, declared_name=None,
):
    """Immutable record-backed providers share their native projection capability."""


@dataclass(frozen=True)
class SurfaceReferences:
    """An author's live displays, shared by requests and retained messages."""

    __slots__ = ()

    surfaces: Annotated[
        tuple[CommsSurfaceProvider, ...],
        Description("Live displays attached to this message"),
        WireOmitDefault(),
        WireOrder(15),
    ] = field(default=(), kw_only=True)
