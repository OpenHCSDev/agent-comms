"""Validated wire models compile their schemas when their boundary first needs them."""

from __future__ import annotations

from functools import partial
from typing import Annotated, ClassVar

from metaclass_registry.declared_family import DeclaredFamily, FamilyMeta
from pydantic import (
    BaseModel,
    ConfigDict,
    InstanceOf,
    PlainSerializer,
    PlainValidator,
    TypeAdapter,
)
from pydantic._internal._model_construction import ModelMetaclass
from python_introspect.nominal.field_codec import FieldCodec
from typing_extensions import TypeForm

from agent_comms.messaging.message_reference import MessageReference


class WireModel(BaseModel):
    """Strict fields at an external protocol boundary."""

    model_config = ConfigDict(strict=True, defer_build=True)

    @staticmethod
    def adapter[Value](declaration: TypeForm[Value]) -> TypeAdapter[Value]:
        """Construct a deferred wire adapter in its declaration's namespace."""
        return TypeAdapter[Value](
            declaration,
            config=ConfigDict(defer_build=True),
            _parent_depth=3,
        )


class _WireFamilyMeta(FamilyMeta, ModelMetaclass):
    """Compose the family's existing metaclass with Pydantic model construction."""


class DeclaredModel(BaseModel):
    """A validated model whose declaration name is metadata, never a wire field."""

    declared_name: ClassVar[str]


class DeclaredWireFamily(DeclaredFamily, DeclaredModel, metaclass=_WireFamilyMeta):
    """A validated wire model whose family owns declaration discovery."""


WireReference = InstanceOf[
    Annotated[
        MessageReference,
        PlainValidator(partial(FieldCodec.decode, MessageReference)),
        PlainSerializer(FieldCodec.encode),
    ]
]
