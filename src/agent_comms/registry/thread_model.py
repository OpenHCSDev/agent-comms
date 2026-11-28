from __future__ import annotations

from abc import (
    ABC,
    abstractmethod,
)
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, ClassVar, Self

from pydantic import JsonValue
from python_introspect.choices import AnnotationChoices

from agent_comms.execution.native_arguments import (
    ModelProvider,
    NativeArguments,
    ProviderChoice,
    SelectedModel,
)
from agent_comms.execution.native_failures import NativePiUnavailable
from agent_comms.execution.pi_vocabulary import ServiceTier, ThinkingChoice
from agent_comms.nominal.field_codec import (
    Argument,
    DecoderPlan,
    ExternalField,
    FieldCodec,
    SubclassUnion,
    WireValue,
    boundary_decoder,
    compile_decoder,
)
from agent_comms.registry.thread_text import AbsentText, RequiredTextChoice, TextChoice


@dataclass(frozen=True, slots=True)
class ProviderCatalogChoice:
    """One model choice declared by a ``ModelProvider`` or registered catalog source."""

    value: str
    name: str
    description: str | None = None
    provider: str = ""


class ModelSelection(TextChoice):
    """A model's spelling and native arguments, shared by saved values and requests."""

    __slots__ = ()
    discovers_thinking_levels: ClassVar[bool] = True

    def __copy__(self) -> Self:
        return self

    def __deepcopy__(self, memo: object) -> Self:
        del memo
        return self

    @abstractmethod
    def native(self, arguments: NativeArguments) -> NativeArguments: ...

    def provider_name(self) -> str | None:
        """Normalized provider identifier for a provider-qualified model, or ``None``."""
        return None

    def crosses_provider_from(self, current: ModelSelection) -> bool:
        """True when both selections declare concrete providers and those providers differ."""
        current_provider = current.provider_name()
        target_provider = self.provider_name()
        return (
            current_provider is not None
            and target_provider is not None
            and current_provider != target_provider
        )

    @classmethod
    def crosses_provider_values(cls, current_wire: str, target_wire: str) -> bool:
        """Decide whether switching from ``current_wire`` to ``target_wire`` crosses providers."""
        if (
            not current_wire
            or not target_wire
            or current_wire == CliInboxSelection.wire_value
            or target_wire == CliInboxSelection.wire_value
            or "/" not in current_wire
            or "/" not in target_wire
        ):
            return False
        return (
            SelectedModel.decode(current_wire).provider
            != SelectedModel.decode(target_wire).provider
        )

    @classmethod
    def provider_catalog_choices(cls) -> tuple[ProviderCatalogChoice, ...]:
        """Generic provider-driven model catalog across every declared ``ModelProvider``."""
        seen: dict[str, ProviderCatalogChoice] = {}
        for source in ThreadModelChoices._sources:
            for label, model in source():
                wire = model.to_wire() if isinstance(model, WireValue) else str(model)
                if not wire:
                    continue
                seen.setdefault(
                    wire,
                    ProviderCatalogChoice(
                        value=wire,
                        name=label,
                        description=None,
                        provider=model.provider_name() or "",
                    ),
                )
        for provider in ModelProvider.members_with(ModelProvider):
            provider_name = provider.declared_name
            if not provider_name:
                continue
            for model_id, display_label, description in provider.catalog_models():
                qualified = f"{provider_name}/{model_id}"
                seen.setdefault(
                    qualified,
                    ProviderCatalogChoice(
                        value=qualified,
                        name=display_label,
                        description=description,
                        provider=provider_name,
                    ),
                )
        seen.setdefault(
            CliInboxSelection.wire_value,
            ProviderCatalogChoice(
                value=CliInboxSelection.wire_value,
                name=CliInboxSelection.choice_label,
                description=CliInboxSelection.choice_description,
                provider="",
            ),
        )
        return tuple(seen.values())


class CliInboxSelection(ExternalField, WireValue, ModelSelection):
    """Selects external CLI-inbox execution instead of a native Pi provider/model."""

    __slots__ = ()
    wire_value: ClassVar[str] = "cli-inbox"
    choice_label: ClassVar[str] = "CLI inbox"
    choice_description: ClassVar[str] = "External CLI or MCP session on this thread's inbox"
    discovers_thinking_levels: ClassVar[bool] = False

    def otherwise[Default](self, default: Default) -> str:
        return self.wire_value

    def require(self, missing: str) -> str:
        return self.wire_value

    def texts(self) -> tuple[str, ...]:
        return (self.wire_value,)

    def native(self, arguments: NativeArguments) -> NativeArguments:
        return arguments

    @classmethod
    def wire_structure(cls, structural: DecoderPlan) -> DecoderPlan:
        return compile_decoder(str)

    @classmethod
    def decode_external_value(cls, value: object, record: Mapping[str, object]) -> object:
        return cls.from_wire(value)

    @classmethod
    def schema(cls) -> dict[str, JsonValue]:
        return {"const": cls.wire_value}

    def to_wire(self) -> str:
        return self.wire_value

    @classmethod
    def from_wire(cls, data: object) -> Self:
        if data == cls.wire_value:
            return cls()
        raise ValueError(f"Expected {cls.wire_value!r}")


    def __eq__(self, other: object) -> bool:
        return type(self) is type(other)

    def __hash__(self) -> int:
        return hash(type(self))

    def __repr__(self) -> str:
        return f"{type(self).__name__}()"

    def __str__(self) -> str:
        return self.wire_value


class NamedModel(RequiredTextChoice, ExternalField, WireValue, ModelSelection):
    """Atomic model name value object (not a nested config dataclass for ObjectState)."""

    __slots__ = ("text",)

    def __init__(self, text: str) -> None:
        if type(text) is not str or not text.strip():
            raise ValueError("Thread model cannot be empty.")
        object.__setattr__(self, "text", text)

    def __setattr__(self, name: str, value: object) -> None:
        raise AttributeError(f"{type(self).__name__} is immutable")

    def __reduce__(self) -> tuple[type[Self], tuple[str]]:
        # Default slot-state unpickling restores ``text`` through ``__setattr__``,
        # which this immutable value refuses; rebuild through ``__init__`` instead.
        return (type(self), (self.text,))

    def __eq__(self, other: object) -> bool:
        return type(self) is type(other) and self.text == other.text

    def __hash__(self) -> int:
        return hash((type(self), self.text))

    def __repr__(self) -> str:
        return f"{type(self).__name__}({self.text!r})"

    def __str__(self) -> str:
        return self.text

    def native(self, arguments: NativeArguments) -> NativeArguments:
        return arguments.with_model(self.text)

    def provider_name(self) -> str | None:
        if "/" not in self.text:
            return None
        return SelectedModel.decode(self.text).provider

    @classmethod
    def wire_structure(cls, structural: DecoderPlan) -> DecoderPlan:
        return compile_decoder(str)

    @classmethod
    def decode_external_value(cls, value: object, record: Mapping[str, object]) -> object:
        return cls.from_wire(value)

    @classmethod
    def schema(cls) -> dict[str, JsonValue]:
        return FieldCodec.value_schema(str)

    @classmethod
    def argument_options(cls, argument: Argument) -> dict[str, object]:
        return compile_decoder(str).argument_options(argument)

    def to_wire(self) -> str:
        return self.text

    @classmethod
    def from_wire(cls, data: object) -> Self:
        return cls(FieldCodec.decode(str, data))


class UnselectedModel(AbsentText, ModelSelection):
    __slots__ = ()

    def __eq__(self, other: object) -> bool:
        return type(self) is type(other)

    def __hash__(self) -> int:
        return hash(type(self))

    def __repr__(self) -> str:
        return f"{type(self).__name__}()"

    def __str__(self) -> str:
        return ""

    def native(self, arguments: NativeArguments) -> NativeArguments:
        return arguments


class ThreadModel(SubclassUnion, ModelSelection, affix="Model"):
    """A thread's declared model; an undeclared one is observed from its runtime."""

    @staticmethod
    @boundary_decoder
    def reported(name: str | None) -> ThreadModel:
        """The model an external producer reports by name, or none."""
        return ThreadModel.from_wire(name)

    @staticmethod
    @boundary_decoder
    def selected_by(arguments: NativeArguments) -> ThreadModel:
        """The model a launch's native arguments select, or none."""
        selected = arguments.last(lambda entry: entry.apply_model)(UndeclaredModel())
        return selected.qualified_by(arguments.provider)

    def declared(self, text: str) -> DeclaredModel:
        """The model a launch argument names, replacing this one."""
        return DeclaredModel(text)

    @abstractmethod
    def applied(self, previous: ThreadModel) -> ThreadModel:
        """An undeclared model takes the previous or observed one; a declared one keeps itself."""

    @abstractmethod
    def set_model[Command](self, command: Callable[..., Command]) -> Command: ...

    @abstractmethod
    def require_reported(self) -> DeclaredModel:
        """A native runtime's configuration report must name its model."""

    @abstractmethod
    def qualified_by(self, provider: ProviderChoice) -> ThreadModel: ...

    def create_thread[Spec, Management, Created](
        self, spec: Spec, management: Management,
        native_create: Callable[[Spec], Created],
        cli_inbox_create: Callable[[Spec], Created],
    ) -> Created:
        return native_create(spec)


class DeclaredModel(NamedModel, ThreadModel):
    __slots__ = ()

    def __init__(self, text: str) -> None:
        super().__init__(text)
        if self.text == CliInboxSelection.wire_value:
            raise ValueError(f"{CliInboxSelection.wire_value!r} selects CLI inbox, not a native model.")

    def applied(self, previous: ThreadModel) -> DeclaredModel:
        return self

    def set_model[Command](self, command: Callable[..., Command]) -> Command:
        selected = SelectedModel.decode(self.text)
        return command(provider=selected.provider, model_id=selected.model)

    def require_reported(self) -> DeclaredModel:
        return self

    def qualified_by(self, provider: ProviderChoice) -> DeclaredModel:
        return DeclaredModel(provider.qualified(self.text))


class CliInboxThreadModel(CliInboxSelection, ThreadModel):
    """Explicit CLI-inbox selection in a thread model slot (e.g. + New Session or Configure)."""

    __slots__ = ()

    def applied(self, previous: ThreadModel) -> CliInboxThreadModel:
        return self

    def set_model[Command](self, command: Callable[..., Command]) -> Command:
        return command()

    def require_reported(self) -> DeclaredModel:
        raise NativePiUnavailable("CLI inbox thread has no native Pi model")

    def qualified_by(self, provider: ProviderChoice) -> CliInboxThreadModel:
        return self

    def create_thread[Spec, Management, Created](
        self, spec: Spec, management: Management,
        native_create: Callable[[Spec], Created],
        cli_inbox_create: Callable[[Spec], Created],
    ) -> Created:
        return cli_inbox_create(spec)


class UndeclaredModel(UnselectedModel, ThreadModel):
    __slots__ = ()

    def applied(self, previous: ThreadModel) -> ThreadModel:
        return previous

    def set_model[Command](self, command: Callable[..., Command]) -> Command:
        return command()

    def require_reported(self) -> DeclaredModel:
        raise NativePiUnavailable("Native configuration did not report a model")

    def qualified_by(self, provider: ProviderChoice) -> UndeclaredModel:
        return self


class _ThreadModelChoiceSequence(Sequence[object]):
    """Declared model choices that still admit any valid runtime-discovered ``ThreadModel``."""

    __slots__ = ("_items",)

    def __init__(self, items: tuple[ThreadModel, ...]) -> None:
        self._items = items

    def __contains__(self, value: object) -> bool:
        return isinstance(value, ThreadModel)

    def __getitem__(self, index):
        return self._items[index]

    def __len__(self) -> int:
        return len(self._items)


class ThreadModelChoices(AnnotationChoices):
    """Provider-driven choice set for ``ThreadModel`` fields in ``ConfigWindow`` and forms."""

    _sources: ClassVar[list[Callable[[], Sequence[tuple[str, ThreadModel]]]]] = []

    @classmethod
    def register_source(
        cls,
        source: Callable[[], Sequence[tuple[str, ThreadModel]]],
    ) -> None:
        if source not in cls._sources:
            cls._sources.append(source)

    def labelled_choices(self) -> tuple[tuple[str, ThreadModel], ...]:
        seen: dict[ThreadModel, str] = {UndeclaredModel(): "Default (no override)"}
        for source in self._sources:
            for label, model in source():
                seen.setdefault(model, label)
        for provider in ModelProvider.members_with(ModelProvider):
            provider_name = provider.declared_name
            if not provider_name:
                continue
            for model_id, display_label, _description in provider.catalog_models():
                model = DeclaredModel(f"{provider_name}/{model_id}")
                seen.setdefault(model, display_label)
        seen.setdefault(CliInboxThreadModel(), CliInboxSelection.choice_label)
        return tuple((label, model) for model, label in seen.items())

    def choices(self) -> Sequence[object]:
        return _ThreadModelChoiceSequence(tuple(model for _, model in self.labelled_choices()))

    def label(self, choice: object) -> str:
        for display_label, model in self.labelled_choices():
            if model == choice:
                return display_label
        text = str(choice)
        return text if text else "Default (no override)"

    def __eq__(self, other: object) -> bool:
        return type(self) is type(other)

    def __hash__(self) -> int:
        return hash(type(self))

    def __repr__(self) -> str:
        return f"{type(self).__name__}()"


ThreadModelField = Annotated[ThreadModel, ThreadModelChoices()]


class CatalogSelection(ABC):
    """The settings and project supplied by the selection's actual owner."""

    __slots__ = ()

    @property
    @abstractmethod
    def project_path(self) -> Path: ...

    model: ThreadModel
    thinking_level: type[ThinkingChoice]
    service_tier: ServiceTier
