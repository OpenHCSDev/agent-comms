from agent_comms.messaging.channels import JoinedMembership, LeftMembership

import importlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated, ClassVar, Self

import pytest
from metaclass_registry.declared_family import DeclaredFamily, UnknownFamilyMember
from pydantic import BaseModel, JsonValue
from typing_extensions import TypeForm

import agent_comms
from agent_comms.execution.turn_item import NativeItemId
from agent_comms.messaging.bus_source_page import CoveragePage, SourcePage
from agent_comms.messaging.messages import (
    ConversationRole,
    InfoKind,
    MembershipConversationRole,
    MembershipNoticeRole,
    Message,
    MessageRole,
    NoticeRole,
)
from python_introspect.nominal.field_codec import (
    AcceptsNull,
    DeclaredFieldPlan,
    DeclaredWireType,
    FieldCodec,
    FieldPlan,
    FieldRepresentation,
    FlagDirective,
    GitCommitText,
    HexDigits,
    Id128,
    Id128Text,
    ExternalJsonShape,
    InlineFieldPlan,
    _member_decoders,
    JsonShapeFamily,
    JsonShapeMember,
    MalformedRecord,
    NullMember,
    PathText,
    RecordedTimestamp,
    RecordMember,
    RecordProblems,
    SnapshotExclude,
    SubclassUnion,
    TextRepresentation,
    TimestampText,
    UnsupportedFieldType,
    ValueDecoder,
    WireAbsentNone,
    WireContext,
    WireExclude,
    WireInline,
    WireName,
    DefaultNonNull,
    WireTransient,
    WireValue,
    compile_decoder,
    projected,
)
from agent_comms.nominal.field_codec import (
    InputId,
    MessageId,
    OrderId,
    OrderIdText,
    ReportExclude,
    RootId,
    StatusExclude,
    ThreadLookup,
    ToolCallId,
    TurnId,
)
from python_introspect.nominal.text_digest import TextDigest
from agent_comms.registry.registry_privacy import PrivateRegistry
from agent_comms.storage.locked_store import RegistryFile
from agent_comms.storage.typed_table import Column, TextStorage, TypedTable
from agent_comms.transcript.transcript_events import ToolStartTranscript
from agent_comms.transport.tool_declaration import ToolDeclaration
from conftest import transcript_records


@pytest.mark.parametrize("error,expected_type,expected_text", [
    (ValueError("rejected"), MalformedRecord, "Invalid Record: rejected"),
    (MalformedRecord("already located"), MalformedRecord, "already located"),
    (TypeError("broken declaration"), TypeError, "broken declaration"),
])
def test_construct_preserves_the_boundary_error_family(error, expected_type, expected_text) -> None:
    @dataclass
    class Record:
        def __post_init__(self) -> None:
            raise error

    with pytest.raises(expected_type) as failure:
        FieldCodec.construct(Record, {})
    assert str(failure.value) == expected_text
    assert failure.value is error or failure.value.__cause__ is error


def test_transcript_preserves_distinct_item_and_tool_call_identities() -> None:
    event = ToolStartTranscript(
        position=NativeItemId("item-1"), timestamp=1.0,
        tool_call_id=ToolCallId("call-1"), tool_name="read",
    )
    decoded = FieldCodec.decode(ToolStartTranscript, FieldCodec.encode(event))
    assert decoded == event
    assert type(decoded.position) is NativeItemId
    assert type(decoded.tool_call_id) is ToolCallId


def test_registered_value_decoders_own_their_json_schema() -> None:
    for annotation in (*ValueDecoder.registered_annotations(), Path):
        decoder = ValueDecoder.represented_class(annotation)
        assert FieldCodec.value_schema(annotation) == decoder.schema()

    assert FieldCodec.value_schema(Path) == FieldCodec.value_schema(Annotated[Path, PathText])

    class NoSchema:
        pass

    with pytest.raises(TypeError):
        FieldCodec.value_schema(NoSchema)


def test_external_model_schema_and_conversion_use_the_same_decoder() -> None:
    class Child(BaseModel):
        count: int

    class Model(BaseModel):
        child: Child

    @dataclass
    class Envelope:
        value: Model

    value = Envelope(Model(child=Child(count=3)))
    assert FieldCodec.decode(Envelope, FieldCodec.encode(value)) == value
    with pytest.raises(MalformedRecord):
        FieldCodec.decode(Envelope, {"value": {"child": {"count": "wrong"}}})
    schema = FieldCodec.value_schema(Model)
    assert schema["$id"]
    assert {key: item for key, item in schema.items() if key != "$id"} == Model.model_json_schema()
    assert FieldCodec.record_schema(Envelope)["properties"]["value"] == schema
    assert compile_decoder(Model).target is Model


def test_transient_plan_excludes_fields_before_decoder_or_value_access() -> None:
    class Opaque:
        pass

    @dataclass
    class Record:
        value: str
        local: Annotated[
            Opaque, WireTransient(), WireName("")
        ] = field(default_factory=Opaque, repr=False, compare=False)

        def __getattribute__(self, name: str) -> object:
            if name == "local":
                raise AssertionError("A wire operation read process-local state")
            return object.__getattribute__(self, name)

    record = Record("kept")
    assert [key for _, key in FieldCodec.record_fields(Record)] == ["value"]
    assert FieldCodec.encode(record) == {"value": "kept"}
    assert FieldCodec.project(record, StatusExclude) == {"value": "kept"}
    assert FieldCodec.decode(Record, {"value": "kept"}).value == "kept"
    properties = FieldCodec.value_schema(Record)["properties"]
    assert isinstance(properties, dict)
    assert set(properties) == {"value"}
    with pytest.raises(MalformedRecord):
        FieldCodec.decode(Record, {"value": "kept", "local": {}})


def test_record_encoding_uses_the_declared_fields_and_projections() -> None:
    @dataclass(frozen=True)
    class Key:
        value: str

        @projected(view=WireExclude)
        def uppercase(self) -> str:
            return self.value.upper()

    @dataclass(frozen=True)
    class ReadKey(Key):
        local: str

        @projected(view=WireExclude)
        def local_uppercase(self) -> str:
            return self.local.upper()

    key = Key("key")
    read = ReadKey(key.value, "runtime")
    assert FieldCodec.encode(read, Key) == FieldCodec.encode(key)
    assert FieldCodec.decode(Key, FieldCodec.encode(read, Key)) == key
    assert FieldCodec.encode(read) == FieldCodec.encode(read, ReadKey)
    assert FieldCodec.decode(ReadKey, FieldCodec.encode(read)) == read


def test_record_exclusion_uses_the_selected_plan_and_refuses_conflicting_claims() -> None:
    @dataclass
    class Record:
        value: Annotated[str, WireTransient(), WireContext()]

    with pytest.raises(TypeError):
        FieldCodec.record_fields(Record)


def test_field_plan_discovers_a_new_flag_without_changing_the_selector() -> None:

    class ProbeDirective(FlagDirective):
        pass

    class ProbePlan(DeclaredFieldPlan):
        directives = (ProbeDirective,)

        def omitted(self, value: object) -> bool:
            return value == "omit" or super().omitted(value)

    @dataclass
    class Record:
        value: Annotated[str, ProbeDirective()]

    assert isinstance(FieldCodec.field_plan(Record, "value"), ProbePlan)
    assert FieldCodec.encode(Record("omit")) == {}
    assert FieldCodec.encode(Record("kept")) == {"value": "kept"}
    assert FieldCodec.decode(Record, {"value": "kept"}) == Record("kept")


def test_field_plan_refuses_an_unclaimed_representation() -> None:

    class UnclaimedPath(PathText):
        field_plan = FieldPlan  # The base has no registered field claim.

    @dataclass
    class Record:
        value: Annotated[Path, UnclaimedPath]

    with pytest.raises(TypeError):
        FieldCodec.field_plan(Record, "value")


def test_field_plan_refuses_unrelated_claims_instead_of_ordering_flags() -> None:
    @dataclass
    class Record:
        value: Annotated[
            str | None, WireContext(), WireAbsentNone()
        ]

    with pytest.raises(TypeError):
        FieldCodec.field_plan(Record, "value")


def test_wire_absence_is_none_without_running_the_constructor_factory() -> None:
    created = []

    def fresh() -> str:
        created.append("created")
        return "constructed-id"

    @dataclass
    class Record:
        id: Annotated[str | None, WireAbsentNone()] = field(
            default_factory=fresh
        )

    record = Record()
    assert created == ["created"]
    assert FieldCodec.encode(record) == {"id": "constructed-id"}
    plan = FieldCodec.field_plan(Record, "id")
    for raw in ({}, {"id": None}):
        for decoded in (
            FieldCodec.decode(Record, raw),
            FieldCodec.decode_bound(Record, raw),
            FieldCodec.decode_selected(Record, raw, {}, fields=("id",)),
        ):
            assert decoded.id is None
            assert FieldCodec.encode(decoded) == {}
            assert FieldCodec.project(decoded, StatusExclude) == {}
        assert plan.read(raw) is None
    assert created == ["created"]
    with pytest.raises(MalformedRecord):
        FieldCodec.decode(Record, {"id": 3})
    assert created == ["created"]


@dataclass(frozen=True)
class NoAbsentLabel(NullMember):
    """No label was recorded."""


def test_wire_absent_null_member_is_omitted_and_none_bytes_are_unchanged() -> None:
    @dataclass(frozen=True)
    class Labelled:
        label: Annotated[str | NoAbsentLabel, WireAbsentNone()] = field(
            default_factory=NoAbsentLabel
        )

    @dataclass(frozen=True)
    class NoneLabelled:
        label: Annotated[str | None, WireAbsentNone()] = None

    assert FieldCodec.encode(Labelled()) == {}
    assert FieldCodec.encode(Labelled("named")) == {"label": "named"}
    for raw in ({}, {"label": None}):
        assert FieldCodec.decode(Labelled, raw) == Labelled()
    assert FieldCodec.decode(Labelled, {"label": "named"}) == Labelled("named")
    assert json.dumps(FieldCodec.encode(NoneLabelled())) == json.dumps(FieldCodec.encode(Labelled())) == "{}"
    assert FieldCodec.encode(NoneLabelled("named")) == {"label": "named"}


def test_json_shape_schema_uses_the_same_member_annotations_as_decode() -> None:
    class SchemaShape(DeclaredFamily, JsonShapeFamily, affix="SchemaShape"):
        pass

    assert FieldCodec.value_schema(SchemaShape) == {"not": {}}
    with pytest.raises(MalformedRecord):
        FieldCodec.decode(SchemaShape, None)

    @dataclass(frozen=True)
    class NullSchemaShape(SchemaShape, JsonShapeMember):
        value: None = None

    @dataclass(frozen=True)
    class TextSchemaShape(SchemaShape, JsonShapeMember):
        value: str

    @dataclass(frozen=True)
    class ArraySchemaShape(SchemaShape, JsonShapeMember):
        value: tuple[int, ...]

    assert FieldCodec.value_schema(SchemaShape) == {
        "anyOf": [
            {"type": "null"},
            {"type": "string"},
            {"type": "array", "items": {"type": "integer"}},
        ]
    }
    for value in (NullSchemaShape(), TextSchemaShape("text"), ArraySchemaShape((1, 2))):
        assert FieldCodec.decode(SchemaShape, FieldCodec.encode(value)) == value


def test_json_value_alias_uses_the_opaque_json_owner_everywhere() -> None:
    from pydantic import JsonValue

    payload = {"postimage": [None, True, 0, 0.0, "text", {"nested": [9007199254740993]}]}
    annotations: tuple[TypeForm[JsonValue], ...] = (JsonValue, TypeForm(Annotated[JsonValue, "documented postimage"]))
    for annotation in annotations:
        assert FieldCodec.encode(payload, annotation) == payload
        assert FieldCodec.decode(annotation, payload) == payload
        assert FieldCodec.project(payload, ReportExclude, annotation) == payload
        assert FieldCodec.value_schema(annotation) == {}
        for invalid in ({1: "non-text key"}, {"nested": float("nan")}, {"nested": object()}):
            for operation in (
                lambda: FieldCodec.encode(invalid, annotation),
                lambda: FieldCodec.project(invalid, ReportExclude, annotation),
            ):
                with pytest.raises(TypeError):
                    operation()
            with pytest.raises(MalformedRecord):
                FieldCodec.decode(annotation, invalid)
    assert FieldCodec.decode(dict[str, JsonValue], payload) == payload
    assert FieldCodec.decode(dict[str, object], payload) == payload
    with pytest.raises(MalformedRecord):
        FieldCodec.decode(dict[str, object], {"nested": object()})
    assert FieldCodec.value_schema(dict[str, JsonValue]) == {
        "type": "object",
        "additionalProperties": {},
    }


@dataclass(frozen=True)
class OwnedWireText(DeclaredWireType):
    wire_type = str
    value: str

    def to_wire(self) -> str:
        return self.value

    @classmethod
    def from_wire(cls, data: object) -> Self:
        return cls(FieldCodec.decode(str, data))


@dataclass(frozen=True)
class OwnedWireRecord:
    value: OwnedWireText | None
    nested: tuple[OwnedWireText, ...]


def test_new_value_owns_wire_form_everywhere_without_a_codec_adapter() -> None:
    value = OwnedWireRecord(OwnedWireText("retained"), (OwnedWireText("nested"),))
    encoded = {"value": "retained", "nested": ["nested"]}
    assert FieldCodec.encode(value) == encoded
    assert FieldCodec.decode(OwnedWireRecord, encoded) == value
    assert FieldCodec.project(value, StatusExclude) == encoded
    assert FieldCodec.value_schema(OwnedWireText) == {"type": "string"}
    assert FieldCodec.decode(OwnedWireRecord, {**encoded, "value": None}).value is None
    with pytest.raises(ValueError):
        FieldCodec.decode(OwnedWireRecord, {**encoded, "value": 42})
    with pytest.raises(MalformedRecord):
        FieldCodec.decode(OwnedWireText, object())


def test_subclass_union_slots_replacement_decodes_once_and_keeps_unions_independent() -> None:
    calls: list[type[Number]] = []

    class First(SubclassUnion, affix=""):
        pass

    class Second(SubclassUnion, affix=""):
        pass

    @dataclass(frozen=True, slots=True)
    class Number(DeclaredWireType):
        wire_type = int
        value: int

        def to_wire(self) -> int:
            return self.value

        @classmethod
        def from_wire(cls, data: object) -> Self:
            calls.append(cls)
            return cls(FieldCodec.decode(int, data))

    @dataclass(frozen=True, slots=True)
    class FirstNumber(Number, First, declared_name="number"):
        pass

    @dataclass(frozen=True, slots=True)
    class SecondNumber(Number, Second, declared_name="number"):
        pass

    first, second = FirstNumber, SecondNumber

    @dataclass(frozen=True, slots=True)
    class Text(OwnedWireText, First):
        wire_type = str

    @dataclass(frozen=True, slots=True)
    class Empty(NullMember, First):
        pass

    assert type(FieldCodec.decode(First, 7)) is first
    assert type(FieldCodec.decode(Second, 8)) is second
    assert calls == [first, second]
    assert First.members_with(First) == (first, Text, Empty)
    assert Second.members_with(Second) == (second,)
    assert First.member_named("number") is first
    assert FieldCodec.encode_document(Empty(), Empty) is None
    assert FieldCodec.decode_document(Empty, None) == Empty()
    assert FieldCodec.decode_document(dict[str, Empty], {"empty": None}) == {"empty": Empty()}
    assert FieldCodec.encode(first(7), First) == 7
    assert FieldCodec.decode(First, "text") == Text("text")
    assert FieldCodec.decode(First, None) == Empty()
    assert FieldCodec.value_schema(First)
    with pytest.raises(MalformedRecord):
        FieldCodec.decode(Second, "text")

    @dataclass(frozen=True, slots=True)
    class Later(RecordMember, First):
        entries: tuple[int, ...]

    encoded = {"entries": [1, 2]}
    assert FieldCodec.encode(Later((1, 2))) == encoded
    assert type(FieldCodec.decode(First, encoded)) is Later
    assert First.members_with(First) == (first, Text, Empty, Later)


def test_declared_scalar_capabilities_and_new_case_use_the_same_boundary() -> None:
    import sqlite3
    from pathlib import Path


    class HexInteger(TextRepresentation):
        @classmethod
        def encode(cls, value: object) -> str:
            if type(value) is not int:
                raise TypeError("Expected an integer")
            return hex(value)

        @classmethod
        def from_text(cls, value: str) -> int:
            return int(value, 16)

    @dataclass(frozen=True)
    class Scalars:
        path: Annotated[Path | None, PathText]
        timestamp: Annotated[RecordedTimestamp, TimestampText]
        count: Annotated[int, HexInteger]

    value = Scalars(Path("/saved/history"), RecordedTimestamp("2026-10-01T00:00:00.000Z"), 31)
    encoded = FieldCodec.encode(value)
    assert encoded == {
        "path": "/saved/history",
        "timestamp": "2026-10-01T00:00:00.000Z",
        "count": "0x1f",
    }
    assert FieldCodec.decode(Scalars, encoded) == value
    assert FieldCodec.project(value, StatusExclude) == encoded
    assert FieldCodec.value_schema(Annotated[Path | None, PathText]) == {
        "anyOf": [
            {"type": "string", "description": "python_introspect.nominal.field_codec.PathText text"},
            {"type": "null"},
        ]
    }
    assert FieldCodec.decode(Scalars, {**encoded, "path": None}).path is None
    for key in encoded:
        with pytest.raises((TypeError, ValueError)):
            FieldCodec.decode(Scalars, {**encoded, key: 7})
    assert FieldCodec.encode(value.path) == "/saved/history"

    @dataclass(frozen=True)
    class ScalarRow(TypedTable, declared_name="field_representation_rows"):
        amount: Annotated[int, HexInteger, Column(storage=TextStorage)]

    with sqlite3.connect(":memory:") as db:
        ScalarRow.create(db)
        ScalarRow(31).insert(db)
        assert db.execute("SELECT amount FROM field_representation_rows").fetchone() == ("0x1f",)
        assert ScalarRow.read(db.execute("SELECT amount FROM field_representation_rows")) == [
            ScalarRow(31)
        ]


class Choice(DeclaredFamily, affix="Choice"):
    pass


@dataclass(frozen=True, slots=True)
class CountChoice(Choice):
    value: int


@pytest.mark.parametrize(
    "annotation,data",
    [
        (type[Choice], "absent"),
        (Choice, {"kind": "absent"}),
    ],
)
def test_family_refusal_keeps_its_own_message_once(annotation: TypeForm[Choice | type[Choice]], data: JsonValue) -> None:
    with pytest.raises(MalformedRecord) as refused:
        FieldCodec.decode(annotation, data)
    assert type(refused.value.__cause__) is UnknownFamilyMember


@dataclass(frozen=True)
class Record:
    choice: Choice
    pair: tuple[str, str]
    aliases: dict[str, list[int]]
    label: Annotated[str, WireName("externalLabel")] = "default"
    optional: float | None = None
    ignored: ClassVar[str] = "not stored"


def test_golden_nested_family_record_round_trip() -> None:
    record = Record(CountChoice(4), ("alice", "bob"), {"a": [1, 2]})
    golden = {
        "choice": {"kind": "count", "value": 4},
        "pair": ["alice", "bob"],
        "aliases": {"a": [1, 2]},
        "externalLabel": "default",
        "optional": None,
    }
    assert FieldCodec.encode(record) == golden
    assert FieldCodec.decode(Record, golden) == record
    properties = FieldCodec.record_schema(Record)["properties"]
    assert isinstance(properties, dict)
    assert properties["aliases"] == {
        "type": "object",
        "additionalProperties": {"type": "array", "items": {"type": "integer"}},
    }
    assert FieldCodec.value_schema(dict[int, str]) == {
        "type": "array",
        "items": {
            "type": "array",
            "prefixItems": [{"type": "integer"}, {"type": "string"}],
            "minItems": 2,
            "maxItems": 2,
        },
    }
    assert FieldCodec.encode({1: "x"}, dict[int, str]) == [[1, "x"]]
    assert FieldCodec.decode(dict[int, str], [[1, "x"]]) == {1: "x"}
    del golden["externalLabel"]
    assert FieldCodec.decode(Record, golden) == record


@pytest.mark.parametrize(
    "data",
    [
        {"kind": "count", "value": True},
        {"kind": "count", "value": "1"},
        {"kind": "unknown", "value": 1},
        {"kind": "count", "value": 1, "extra": 2},
        {"kind": "count"},
        {},
        [],
    ],
)
def test_invalid_family_boundaries(data: JsonValue) -> None:
    with pytest.raises((ValueError, TypeError)):
        FieldCodec.decode(Choice, data)


def test_alias_collision_and_reserved_tag() -> None:
    @dataclass
    class Bad:
        first: str
        second: Annotated[str, WireName("first")]

    with pytest.raises(TypeError):
        FieldCodec.encode(Bad("a", "b"))


@pytest.mark.parametrize("value", [float("nan"), float("inf"), object(), {object(): "x"}])
def test_non_json_values_rejected(value: object) -> None:
    with pytest.raises(TypeError):
        FieldCodec.encode(value)


def test_tuple_shape_and_strict_bool() -> None:
    with pytest.raises(ValueError):
        FieldCodec.decode(tuple[str, str], ["one"])
    with pytest.raises(ValueError):
        FieldCodec.decode(bool, 1)


def test_union_success_releases_rejected_payload_and_failure_keeps_first_cause() -> None:
    from weakref import ref

    class Payload(list[int]):
        pass

    payload = Payload([1])
    original = ref(payload)
    assert FieldCodec.decode(tuple[str, ...] | list[int], payload) == [1]
    del payload
    assert original() is None

    with pytest.raises(ValueError) as failure:
        FieldCodec.decode(str | int, None)
    assert isinstance(failure.value.__cause__, ValueError)


def test_scalar_dispatch_keeps_representation_and_exact_type_contracts() -> None:
    import math
    from typing import Literal


    class NullableInteger(AcceptsNull, FieldRepresentation):

        @classmethod
        def encode(cls, value: object) -> object:
            return value

        @classmethod
        def decode(cls, value: object) -> int:
            return 17 if value is None else FieldCodec.decode(int, value)

    assert FieldCodec.decode(Annotated[int, NullableInteger], None) == 17
    assert FieldCodec.decode(Annotated[int, "non-representation"], 4) == 4
    with pytest.raises(TypeError):
        FieldCodec.decode(Annotated[int, NullableInteger, PathText], 4)
    for target, value in ((str, "text"), (int, 4), (bool, False), (type(None), None), (float, 4)):
        assert FieldCodec.decode(target, value) is value

    class DerivedInt(int):
        pass

    class DerivedStr(str):
        pass

    for invalid_target, invalid_value in (
        (int, True),
        (bool, 1),
        (str, DerivedStr("text")),
        (int, DerivedInt(4)),
        (float, True),
        (float, math.inf),
        (float, math.nan),
        (int, None),
    ):
        with pytest.raises(ValueError):
            FieldCodec.decode(invalid_target, invalid_value)
    # An unsupported declaration is a programming error, not malformed data.
    with pytest.raises(TypeError):
        FieldCodec.decode(DerivedInt, 4)
    assert FieldCodec.decode(int | None, None) is None
    assert FieldCodec.decode(Literal[True, 1], True) is True
    assert type(FieldCodec.decode(Literal[True, 1], 1)) is int
    with pytest.raises(ValueError):
        FieldCodec.decode(Literal[1], True)


def test_record_dispatch_precedes_dynamic_scalar_equality() -> None:
    class ScalarEqualMeta(type):
        def __eq__(cls, other: object) -> bool:
            return other is str or type.__eq__(cls, other)

        __hash__ = type.__hash__

    @dataclass
    class DynamicRecord(metaclass=ScalarEqualMeta):
        text: str

    # Arbitrary annotation equality must not run before record construction.
    assert FieldCodec.decode(DynamicRecord, {"text": "original"}) == DynamicRecord("original")
    assert FieldCodec.encode(DynamicRecord("original")) == {"text": "original"}


def test_reserved_family_tag_cannot_be_shadowed_by_a_field() -> None:
    class Local(DeclaredFamily):
        pass

    @dataclass
    class Invalid(Local):
        kind: str

    with pytest.raises(TypeError):
        FieldCodec.encode(Invalid("shadow"))


def test_defaults_nested_optional_and_nonfinite_decode() -> None:
    from dataclasses import replace

    record = Record(CountChoice(4), ("a", "b"), {}, optional=2.5)
    assert FieldCodec.decode(Record, FieldCodec.encode(record)) == record
    assert (
        FieldCodec.decode(Record, FieldCodec.encode(replace(record, optional=None))).optional
        is None
    )
    with pytest.raises(ValueError):
        FieldCodec.decode(float, float("nan"))


@dataclass(frozen=True)
class ChoiceReference:
    choice: type[Choice]


def test_nominal_class_reference_retains_owner_without_inventing_state_payload() -> None:
    record = ChoiceReference(CountChoice)
    assert FieldCodec.encode(record) == {"choice": "count"}
    assert FieldCodec.decode(ChoiceReference, {"choice": "count"}) == record
    # References do not fabricate CountChoice.value; instances still require it.
    with pytest.raises(MalformedRecord):
        FieldCodec.decode(Choice, {"kind": "count"})


@pytest.mark.parametrize("value", ["unknown", 1, True, None, {}, {"kind": "count"}])
def test_nominal_class_reference_rejects_unknown_names_and_wrong_shapes(value: JsonValue) -> None:
    with pytest.raises(ValueError):
        FieldCodec.decode(ChoiceReference, {"choice": value})


def test_request_schema_preserves_nullable_fields_and_owned_nonnull_constraint() -> None:
    @dataclass(frozen=True)
    class Request:
        nullable: str | None = None
        nonnull: Annotated[str | None, DefaultNonNull()] = "default"

    properties = FieldCodec.record_schema(Request)["properties"]
    assert isinstance(properties, dict)
    assert properties["nullable"] == {"anyOf": [{"type": "string"}, {"type": "null"}]}
    assert properties["nonnull"] == {"type": "string", "default": "default"}


def test_family_instance_schema_tracks_decode_members_and_custom_discriminator() -> None:
    class Scope(DeclaredFamily, affix="Scope"):
        family_discriminator = "selection"

    @dataclass(frozen=True)
    class CurrentScope(Scope):
        pass

    @dataclass(frozen=True)
    class ExplicitScope(Scope):
        project: Annotated[str, WireName("externalProject")]

    @dataclass(frozen=True)
    class Request:
        scope: Scope

    def alternatives() -> list[dict[str, JsonValue]]:
        properties = FieldCodec.record_schema(Request)["properties"]
        assert isinstance(properties, dict)
        scope = properties["scope"]
        assert isinstance(scope, dict)
        variants = scope["oneOf"]
        assert isinstance(variants, list)
        result: list[dict[str, JsonValue]] = []
        for item in variants:
            assert isinstance(item, dict)
            result.append(item)
        return result

    def selected_schema(encoded: dict[str, JsonValue]) -> dict[str, JsonValue]:
        matches: list[dict[str, JsonValue]] = []
        for item in alternatives():
            properties = item["properties"]
            assert isinstance(properties, dict)
            selection = properties["selection"]
            assert isinstance(selection, dict)
            if selection["const"] == encoded["selection"]:
                matches.append(item)
        (schema,) = matches
        return schema

    for value in (CurrentScope(), ExplicitScope("/project")):
        encoded = FieldCodec.encode(value)
        assert isinstance(encoded, dict)
        schema = selected_schema(encoded)
        required = schema["required"]
        properties = schema["properties"]
        assert isinstance(required, list)
        assert isinstance(properties, dict)
        assert set(required) <= encoded.keys()
        assert encoded.keys() <= properties.keys()
        assert schema["additionalProperties"] is False
        assert FieldCodec.decode(Scope, encoded) == value
        assert FieldCodec.decode(Request, {"scope": encoded}) == Request(value)

    assert FieldCodec.value_schema(type[Scope])["enum"] == list(Scope.names())
    assert FieldCodec.record_schema(ExplicitScope)["required"] == ["externalProject"]
    properties = FieldCodec.record_schema(ExplicitScope)["properties"]
    assert isinstance(properties, dict)
    assert "selection" not in properties

    @dataclass(frozen=True)
    class NewScope(ExplicitScope):
        reason: str

    new = NewScope("/project", "new declaration")
    encoded = FieldCodec.encode(new)
    assert isinstance(encoded, dict)
    schema = selected_schema(encoded)
    required = schema["required"]
    assert isinstance(required, list)
    assert set(required) == {"selection", "externalProject", "reason"}
    assert FieldCodec.decode(Scope, encoded) == new
    variants = FieldCodec.value_schema(ExplicitScope)["oneOf"]
    assert isinstance(variants, list)
    assert len(variants) == 2


def test_member_cannot_write_a_second_family_discriminator() -> None:
    class Scope(DeclaredFamily, affix="Scope"):
        family_discriminator = "selection"

    with pytest.raises(TypeError):

        class BrokenScope(Scope):
            family_discriminator = "another"


def test_saved_tool_start_decodes_its_own_tool_tag_and_nullable_arguments() -> None:

    arguments: dict[str, JsonValue] = {"to": "receiver", "body": "hello"}
    event = transcript_records.event(
        ToolStartTranscript,
        position=0,
        tool_call_id=ToolCallId("call-1"),
        tool_name="comms_send",
        raw_input=arguments,
        tool=ToolDeclaration.record("comms_send", arguments, call_id=ToolCallId("case")),
    )
    encoded = FieldCodec.encode(event)
    assert isinstance(encoded, dict)
    tool = encoded["tool"]
    assert isinstance(tool, dict)
    assert tool["tool"] == "comms_send"
    assert "kind" not in tool
    assert FieldCodec.decode(ToolStartTranscript, encoded) == event


def test_uninhabited_family_schema_rejects_every_value_without_a_manual_roster() -> None:
    class Empty(DeclaredFamily, affix="Empty"):
        pass

    assert FieldCodec.value_schema(Empty) == {"not": {}}
    with pytest.raises(ValueError):
        FieldCodec.decode(Empty, {"kind": "unregistered"})


@dataclass(frozen=True)
class InlinePair(WireValue, ExternalJsonShape):
    field_plan: ClassVar[type[FieldPlan]] = InlineFieldPlan
    number: int
    text: str

    @classmethod
    def wire_record(cls):
        return cls

    @classmethod
    def wire_structure(cls, structural):
        return _member_decoders[cls.wire_record()]

    @classmethod
    def schema(cls):
        return FieldCodec.record_schema(cls.wire_record())

    @classmethod
    def inlined_wire_type(cls) -> bool:
        return True

    def to_wire(self) -> dict[str, JsonValue]:
        return FieldCodec.encode_record(self)

    @classmethod
    def from_wire(cls, data: object) -> Self:
        return FieldCodec.decode_record(cls, data)


@dataclass(frozen=True)
class Pair:
    number: int
    text: str


@dataclass(frozen=True)
class InlineContainer:
    pair: InlinePair


@dataclass(frozen=True)
class FieldInlineContainer:
    pair: Annotated[Pair, WireInline()]


@pytest.mark.parametrize(
    "value", [InlineContainer(InlinePair(7, "seven")), FieldInlineContainer(Pair(7, "seven"))]
)
def test_inline_record_owns_keys_for_encode_decode_schema_and_projection(value: InlineContainer | FieldInlineContainer) -> None:
    container, wire = type(value), {"number": 7, "text": "seven"}
    assert FieldCodec.encode(value) == wire
    assert FieldCodec.decode(container, wire) == value
    assert FieldCodec.project(value, ReportExclude) == wire
    required = FieldCodec.record_schema(container)["required"]
    assert isinstance(required, list)
    assert set(required) == wire.keys()
    with pytest.raises(MalformedRecord):
        FieldCodec.decode(container, {"text": "seven"})
    with pytest.raises(ValueError):
        FieldCodec.decode(container, {**wire, "other": 1})


@dataclass(frozen=True)
class TypeInlineClash:
    pair: InlinePair
    number: int


@dataclass(frozen=True)
class FieldInlineClash:
    text: str
    pair: Annotated[Pair, WireInline()]


@dataclass(frozen=True)
class FamilyInlineClash:
    choice: Annotated[Choice, WireInline()]
    kind: str


@pytest.mark.parametrize("declaration", [TypeInlineClash, FieldInlineClash, FamilyInlineClash])
def test_inlined_key_clash_refuses_the_declaration(declaration: type[TypeInlineClash] | type[FieldInlineClash] | type[FamilyInlineClash]) -> None:
    with pytest.raises(TypeError):
        FieldCodec.record_schema(declaration)


@pytest.mark.parametrize(
    "wire,expected",
    [
        ({"notice": False}, ConversationRole()),
        ({"notice": False, "membership": None}, ConversationRole()),
        ({"notice": True}, NoticeRole()),
        ({"notice": True, "membership": None}, NoticeRole()),
    ],
)
def test_missing_and_null_membership_decode_to_the_same_role(wire: dict[str, JsonValue], expected: MessageRole) -> None:
    assert MessageRole.from_wire(wire) == expected


@pytest.mark.parametrize(
    "role,external",
    [
        (ConversationRole(), {}),
        (NoticeRole(), {"notice": True}),
        (MembershipConversationRole(JoinedMembership), {"membership": "joined"}),
        (MembershipNoticeRole(LeftMembership), {"membership": "left", "notice": True}),
    ],
)
def test_message_role_keeps_the_exact_external_envelope(role: MessageRole, external: dict[str, JsonValue]) -> None:
    message = Message("sender", "reader", "hello", InfoKind, timestamp=1.0, role=role)
    wire = {
        "seq": 0,
        "id": message.message_id,
        "from": "sender",
        "to": "reader",
        "ts": 1.0,
        "type": "info",
        "text": "hello",
        "sender_role": "agent",
        **external,
    }
    assert message.to_wire() == wire
    assert Message.from_wire(wire) == message
    properties = FieldCodec.record_schema(Message)["properties"]
    assert isinstance(properties, dict)
    assert "role" not in properties


@dataclass(frozen=True)
class _SavedRow:
    path: Annotated[Path, PathText]
    at: Annotated[RecordedTimestamp, TimestampText]
    count: int


@pytest.mark.parametrize(
    "wire,refusal",
    [
        ({"path": 7, "at": "2026-10-18T12:00:00+00:00", "count": 1}, "received int"),
        ({"path": "/saved", "at": 1.5, "count": 1}, "received float"),
        (
            {"path": "/saved", "at": "2026-10-18T12:00:00+00:00"},
            "Missing required fields for _SavedRow: count",
        ),
    ],
)
def test_refused_record_data_raises_the_declared_error(wire: dict[str, JsonValue], refusal: str) -> None:
    with pytest.raises(MalformedRecord) as raised:
        FieldCodec.decode(_SavedRow, wire)

    assert type(raised.value) is RecordProblems
    assert len(raised.value.problems) == 1


def test_record_reports_missing_unknown_and_malformed_siblings_together() -> None:

    with pytest.raises(RecordProblems) as raised:
        FieldCodec.decode(_SavedRow, {"path": 7, "at": 1.5, "extra": 0})
    assert set(raised.value.problems) == {"path", "at", "count", "extra"}


def test_declaration_bug_passes_through_a_data_boundary_as_type_error() -> None:

    @dataclass(frozen=True, kw_only=True)
    class TwoRepresentations(SourcePage):
        saved: Annotated[Path, PathText, TimestampText]

    with pytest.raises(TypeError):
        TwoRepresentations.capture(saved="/saved")


def test_identity_and_digest_text_is_one_rule_at_every_reader(tmp_path: Path) -> None:

    minted = ThreadLookup.mint()
    root_id = RootId.mint()
    # The field decodes at its boundary; the guard receives the namespace's declared kind.
    assert CoveragePage.capture(lookup=minted).lookup == minted
    assert PrivateRegistry(RegistryFile.path_in(tmp_path), root_id).namespace == root_id
    for invalid in (minted.upper(), minted[:31], int(minted, 16)):
        with pytest.raises(MalformedRecord):
            CoveragePage.capture(lookup=invalid)
    with pytest.raises(MalformedRecord):
        TextDigest("a" * 63)


@dataclass(frozen=True)
class _NominalIdentityRow:
    nominal: Id128
    annotated: Annotated[str, Id128Text]
    plain: str
    turn: TurnId


def test_nominal_ids_roundtrip_preserves_wire_schema_and_refuses_wrong_kind() -> None:
    value = Id128.mint()
    row = _NominalIdentityRow(value, value, "plain text", TurnId(value))
    wire = {
        "nominal": str(value),
        "annotated": str(value),
        "plain": "plain text",
        "turn": str(value),
    }
    encoded = FieldCodec.encode(row)
    assert encoded == wire
    assert all(type(item) is str for item in encoded.values())
    assert FieldCodec.compact(encoded) == FieldCodec.compact(wire)
    decoded = FieldCodec.decode(_NominalIdentityRow, wire)
    assert decoded == row
    assert type(decoded.nominal) is Id128
    assert type(decoded.annotated) is str
    assert type(decoded.plain) is str
    assert type(decoded.turn) is TurnId

    spelling = {"type": "string", "pattern": "^(?:[0-9a-f]{32})$"}
    assert FieldCodec.value_schema(Id128) == spelling
    assert FieldCodec.value_schema(Annotated[str, Id128Text]) == spelling
    assert FieldCodec.record_schema(_NominalIdentityRow)["properties"] == {
        "nominal": spelling, "annotated": spelling, "plain": {"type": "string"}, "turn": spelling,
    }
    for kind in Id128.__subclasses__():
        assert type(kind.mint()) is kind
        assert type(FieldCodec.decode(kind, str(value))) is kind
        assert FieldCodec.value_schema(kind) == spelling

    class SpecializedTurnId(TurnId):
        pass

    assert FieldCodec.encode(SpecializedTurnId(value), TurnId) == str(value)
    with pytest.raises(MalformedRecord):
        FieldCodec.encode(_NominalIdentityRow(value, value, "plain text", InputId(value)))
    with pytest.raises(MalformedRecord):
        FieldCodec.encode("not-an-id", Annotated[str, Id128Text])

    # Fixed outputs of MessageIdText.mint at origin/main b966250de, before moving it.
    for text, expected in (
        ("", "e3b0c44298fc"),
        ("sender:target:0:hello", "a83ada163b6a"),
        ("λ/native input\nmessage:body", "c2fad731397c"),
    ):
        message = MessageId.mint(text)
        assert type(message) is MessageId
        assert message == expected
        assert FieldCodec.encode(message, MessageId) == expected


@pytest.mark.parametrize("count", (1, 9, 17))
def test_hex_spelling_derives_new_lengths_from_the_declaration(count: int) -> None:

    class DeclaredHex(HexDigits):
        digits = count

    value = "a" * count
    annotation = Annotated[str, DeclaredHex]
    assert FieldCodec.decode(annotation, value) == value
    assert FieldCodec.encode(value, annotation) == value
    for malformed in (value.upper(), value[:-1], value + "a", "g" * count):
        with pytest.raises(MalformedRecord):
            FieldCodec.decode(annotation, malformed)


def test_hex_commit_spelling_keeps_its_bounded_length_contract() -> None:

    class InheritedCommit(GitCommitText):
        pass

    for owner in (GitCommitText, InheritedCommit):
        for count in (7, 12, 40):
            assert owner.decode("a" * count) == "a" * count
        for malformed in ("a" * 6, "a" * 41, "A" * 40, "g" * 7):
            with pytest.raises(MalformedRecord):
                owner.decode(malformed)


def test_order_identity_owns_minting_and_wire_spelling() -> None:

    order = OrderId.mint()
    assert type(order) is OrderId
    assert len(order) == OrderIdText.digits
    assert FieldCodec.encode(order, OrderId) == str(order)
    assert type(FieldCodec.decode(OrderId, str(order))) is OrderId
    assert FieldCodec.decode(OrderId, str(order)) == order
    assert FieldCodec.value_schema(OrderId) == {
        "type": "string", "pattern": OrderIdText.anchored(),
    }
    for malformed in ("not-an-order", "a" * 32, 12):
        with pytest.raises(MalformedRecord):
            FieldCodec.decode(OrderId, malformed)
    with pytest.raises(MalformedRecord):
        FieldCodec.encode(MessageId.mint("not an order"), OrderId)


@dataclass(frozen=True)
class SecretMember(RecordMember):
    name: str
    token: Annotated[str, SnapshotExclude()]


@dataclass(frozen=True)
class CountWire(WireValue):
    count: int

    def to_wire(self) -> str:
        return f"count={self.count}"

    @classmethod
    def from_wire(cls, data: object) -> Self:
        return cls(int(str(data).removeprefix("count=")))


def test_record_members_use_their_field_decoder_without_reencoding_raw_input(monkeypatch):
    calls = []
    encode = FieldCodec.encode

    def counted(value, annotation=None):
        calls.append(value)
        return encode(value, annotation)

    monkeypatch.setattr(FieldCodec, "encode", counted)
    assert FieldCodec.decode(SecretMember, {"name": "kept", "token": "secret"}) == SecretMember("kept", "secret")
    assert calls == []
    # Arbitrary wire-value forms retain their independent validation contract.
    assert FieldCodec.decode(CountWire, "count=4") == CountWire(4)
    assert calls == ["count=4"]


@pytest.mark.parametrize("raw", [None, [], {"name": "kept"},
    {"name": 2, "token": "secret"}, {"name": "kept", "token": object()},
    {"name": "kept", "token": "secret", "extra": True}])
def test_direct_record_shape_still_validates_every_declared_field(raw):
    with pytest.raises(MalformedRecord):
        FieldCodec.decode(SecretMember, raw)


def test_represented_value_projects_as_its_record_only_when_its_record_is_its_wire_form() -> None:
    member = SecretMember("kept", "secret")
    assert FieldCodec.encode(member) == {"name": "kept", "token": "secret"}
    assert FieldCodec.project(member, SnapshotExclude) == {"name": "kept"}
    assert FieldCodec.project(CountWire(3), SnapshotExclude) == "count=3"


def test_an_annotation_lambda_sees_the_module_that_declared_it():
    """get_type_hints evaluated class annotations with the class dict as globals, so a lambda in
    one could not see its own module: WireRevision.goal_execution raised NameError on
    GoalWakeFile and every Toad observer died (2026-10-30)."""
    import sys
    import types
    module = types.ModuleType("annotation_lambda_module")
    sys.modules[module.__name__] = module
    exec(
        "from __future__ import annotations\n"
        "from typing import Annotated\n"
        "import os\n"
        "class Declared:\n"
        "    sep: Annotated[int, (lambda: os.sep)]\n",
        module.__dict__,
    )
    hint = FieldCodec._types(module.Declared)["sep"]
    assert hint.__metadata__[0]() == __import__("os").sep


def test_every_declared_field_type_resolves() -> None:
    """Resolve compared records through their codec; live-resource refusals define its domain."""
    import importlib
    import pkgutil
    from dataclasses import fields, is_dataclass


    declarations: set[type] = set()
    pending: list[object] = []
    import_failures: list[str] = []
    for module_info in pkgutil.walk_packages(agent_comms.__path__, agent_comms.__name__ + "."):
        try:
            module = importlib.import_module(module_info.name)
        except ImportError as error:
            import_failures.append(f"{module_info.name}: {error}")
        else:
            pending.extend(vars(module).values())
    while pending:
        value = pending.pop()
        if not isinstance(value, type) or value in declarations:
            continue
        if not value.__module__.startswith(agent_comms.__name__ + "."):
            continue
        declarations.add(value)
        pending.extend(vars(value).values())
    records = {declaration for declaration in declarations if is_dataclass(declaration)}
    assert records, "No codec records were discovered"
    failures = import_failures
    for record in sorted(records, key=lambda item: (item.__module__, item.__qualname__)):
        for item in fields(record):
            if not item.compare:
                continue
            try:
                annotation = FieldCodec.field_annotation(record, item.name)
                compile_decoder(annotation).compile_comparison(set())
            except UnsupportedFieldType:
                # Only this unsupported field is outside the codec's domain.
                continue
            except (NameError, TypeError, ImportError) as error:
                failures.append(f"{record.__module__}.{record.__qualname__}.{item.name}: {error}")
    assert not failures, "Unresolved compared field annotations:\n" + "\n".join(failures)


def test_represented_record_comparison_reuses_declared_annotations():
    """The represented path must retain the compiled record, not only its wire plan."""
    import sys
    import types

    module = types.ModuleType("represented_annotation_counter")
    sys.modules[module.__name__] = module
    try:
        exec(
            "from __future__ import annotations\n"
            "from dataclasses import dataclass\n"
            "from python_introspect.nominal.field_codec import RecordMember\n"
            "evaluations = 0\n"
            "def counted():\n"
            "    global evaluations\n"
            "    evaluations += 1\n"
            "    return int\n"
            "@dataclass(frozen=True)\n"
            "class Counted(RecordMember):\n"
            "    value: counted()\n",
            module.__dict__,
        )
        value = module.Counted(3)
        compared = FieldCodec.comparison_digest(value)
        warmed = module.evaluations
        assert warmed > 0
        assert FieldCodec.comparison_digest(value) == compared
        assert FieldCodec.comparison_digest(module.Counted(4)) != compared
        assert module.evaluations == warmed
    finally:
        del sys.modules[module.__name__]


def test_a_declaration_evaluates_its_annotations_once():
    """Pi payloads call _types on every decode. Uncached, a real journal entry cost 2.21 ms
    instead of 0.16 ms and the resident worker burned 112% CPU (2026-10-30)."""
    assert FieldCodec._types(SecretMember) is FieldCodec._types(SecretMember)


def test_a_decoder_registered_after_a_lookup_is_not_invisible_to_it():
    """The compiled lookup is only good for the registry it read.

    `_registered` walks an annotation's whole MRO asking `get_origin` of each entry, and
    was doing it for every value decoded — on a phone profiled while scrolling, every one
    of 80,808 `get_origin` samples came from there. Caching it is safe only while the
    registration that writes `_by_origin` and `_by_annotation` drops the cache, which is
    what separates this from the annotation-metadata caches beside it: those read nothing
    that changes.
    """

    class Later:
        pass

    assert ValueDecoder._registered(Later) == ()

    class LaterDecoder(ValueDecoder):
        annotations = (Later,)

    assert ValueDecoder._registered(Later) == (LaterDecoder,)


def test_a_compiled_decoder_lookup_is_compiled_once():
    """Twice for one annotation is the same tuple, not a second MRO walk."""

    class Looked:
        pass

    assert ValueDecoder._registered(Looked) is ValueDecoder._registered(Looked)


def test_an_unknown_field_hint_walks_each_record_type_once() -> None:
    """Every level holds the next one twice: 2**24 paths to ``leaf``, one type per level. A
    per-path cycle guard re-walked each shared type down every branch, and on 2026-11-10
    printing one such decode failure held Toad's UI thread until it was killed."""
    from dataclasses import make_dataclass


    level = make_dataclass("Level24", [("leaf", int)], frozen=True)
    for depth in range(23, -1, -1):
        level = make_dataclass(f"Level{depth}", [("a", level), ("b", level)], frozen=True)
    with pytest.raises(RecordProblems) as raised:
        FieldCodec.decode(level, {"leaf": 1})
    hint = raised.value.problems["leaf"]
    assert hint.startswith("leaf belongs under a.") and hint.endswith(".leaf")


@pytest.mark.parametrize("record, key", [
    ("agent_comms.presentation:ChannelView", "kind"),
    ("agent_comms.registry.thread_views:ThreadRecord", "execution"),
    ("agent_comms.registry.thread_views:ThreadView", "execution"),
])
def test_a_missing_key_an_inlined_field_contributes_is_named(record: str, key: str) -> None:
    """An inlined field contributes required keys that are not its own binding's key; the
    refusal still names each one and what to supply, never an empty problem list."""
    module, name = record.split(":")
    target = getattr(importlib.import_module(module), name)
    plan = FieldCodec._record_plan(target)
    data = {required: None for required in plan.required_wire_keys if required != key}
    with pytest.raises(MalformedRecord) as refused:
        FieldCodec.decode(target, data)
    assert f"{key}: Missing required fields for {name}: {key}; fix: supply" in str(refused.value)
