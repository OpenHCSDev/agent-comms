from __future__ import annotations

import logging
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

from agent_comms.errors import RelationViolationError
from agent_comms.execution.native_arguments import (
    ModelProvider,
    NativeArguments,
    ProviderChoice,
    SelectedModel,
)
from agent_comms.execution.native_failures import NativePiUnavailable
from agent_comms.execution.pi_vocabulary import ServiceTier, ThinkingChoice
from agent_comms.installer.harness_install import Harness, TmuxStartedHarness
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


logger = logging.getLogger(__name__)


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
        """Every choice the model picker offers, by its wire spelling."""
        return tuple(
            ProviderCatalogChoice(
                value=model.to_wire(), name=label, description=description,
                provider=model.provider_name() or "",
            )
            for label, model, description in ThreadModelChoices.catalog()
            if model.to_wire()
        )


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


class HarnessSelection(NamedModel):
    """A model a CLI harness runs, spelled `harness:model`. The selection names its harness, so
    a thread on it records which harness drives it, and picking it starts that harness."""

    __slots__ = ()
    separator: ClassVar[str] = ":"
    discovers_thinking_levels: ClassVar[bool] = False

    def __init__(self, text: str) -> None:
        super().__init__(text)
        if not self.names_harness(text):
            raise ValueError(f"{text!r} names no harness that runs a picked model.")

    @staticmethod
    def started_harnesses() -> tuple[type[TmuxStartedHarness], ...]:
        return tuple(Harness.members_with(TmuxStartedHarness))

    @classmethod
    def names_harness(cls, text: str) -> bool:
        name, separator, model = text.partition(cls.separator)
        return bool(separator and model) and any(
            harness.declared_name == name for harness in cls.started_harnesses())

    @classmethod
    def of(cls, harness: type[Harness], model: str) -> Self:
        return cls(f"{harness.declared_name}{cls.separator}{model}")

    @property
    def harness(self) -> type[TmuxStartedHarness]:
        return Harness.member_named(self.text.partition(self.separator)[0])

    @property
    def model_id(self) -> str:
        return self.text.partition(self.separator)[2]

    def native(self, arguments: NativeArguments) -> NativeArguments:
        return arguments

    def provider_name(self) -> str | None:
        return None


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

    def on_cli_inbox(self) -> ThreadModel:
        """This model on a thread that a CLI inbox runs: a native model does not carry over."""
        return CliInboxThreadModel()

    def leaves_for(self, following: ThreadModel, thread: str) -> None:
        """``thread`` moves from this model to ``following``: a model whose harness session
        runs stops it, unless the thread stays on that same model."""

    def on_plain_cli_inbox(self) -> ThreadModel:
        """The model a thread keeps when the owner picks plain CLI inbox: the one it has, which
        a native model keeps for switching back."""
        return self

    def picker_label(self) -> str:
        """How a picker shows this model when no catalog row names it."""
        return str(self) or "Default (no override)"

    def holds_session(self, thread: str, pid: int, read: bool) -> bool:
        """Whether a harness session enrolled to ``thread`` stays ``thread``'s when it is opened
        in process ``pid`` (``read``: a live reader already holds ``thread``'s inbox): a session
        attached by hand is its thread's wherever it reopens."""
        return True

    def takes_session(self, thread: str, pid: int, read: bool) -> bool:
        """Whether a session with no thread, opened in process ``pid``, is ``thread``'s; only a
        picked harness model takes one."""
        return False


class NativeModelText(NamedModel):
    """A model native Pi runs: never the CLI-inbox or a harness spelling, which their own
    members decode."""

    __slots__ = ()

    def __init__(self, text: str) -> None:
        super().__init__(text)
        if self.text == CliInboxSelection.wire_value:
            raise ValueError(f"{CliInboxSelection.wire_value!r} selects CLI inbox, not a native model.")
        if HarnessSelection.names_harness(self.text):
            raise ValueError(f"{self.text!r} selects a CLI harness, not a native model.")


class DeclaredModel(NativeModelText, ThreadModel):
    __slots__ = ()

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

    def on_cli_inbox(self) -> ThreadModel:
        return self

    def create_thread[Spec, Management, Created](
        self, spec: Spec, management: Management,
        native_create: Callable[[Spec], Created],
        cli_inbox_create: Callable[[Spec], Created],
    ) -> Created:
        return cli_inbox_create(spec)


class HarnessThreadModel(HarnessSelection, CliInboxThreadModel):
    """A CLI-inbox thread whose harness was picked with its model: the thread knows what drives
    it, and leaving the model stops the session the pick started."""

    __slots__ = ()

    def create_thread[Spec, Management, Created](
        self, spec: Spec, management: Management,
        native_create: Callable[[Spec], Created],
        cli_inbox_create: Callable[[Spec], Created],
    ) -> Created:
        """Threads are created from a command line, which never stands for the owner; a
        harness session starts only from the owner's pick on a thread in the app."""
        raise ValueError(
            f"Create the thread, then pick {self.text} for it in the app; a command line never "
            "starts a CLI harness session.")

    def leaves_for(self, following: ThreadModel, thread: str) -> None:
        if following != self:
            self.harness.stop(thread)

    def on_plain_cli_inbox(self) -> ThreadModel:
        """Plain CLI inbox leaves the harness, so its model goes and its session stops."""
        return CliInboxThreadModel()

    def picker_label(self) -> str:
        return f"{self.harness.model_label(self.model_id)} ({self.harness.title})"

    def holds_session(self, thread: str, pid: int, read: bool) -> bool:
        """A session enrolled to a picked thread is that thread's only inside its tmux session."""
        return self.takes_session(thread, pid, read)

    def takes_session(self, thread: str, pid: int, read: bool) -> bool:
        """The first process in ``thread``'s tmux session to attach while nothing reads its
        inbox: a second OpenCode in a split, or one the agent starts from its own shell, keeps
        its own thread rather than make two live sessions of one."""
        return not read and self.harness.runs_process(thread, pid)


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

    @classmethod
    def catalog(cls) -> tuple[tuple[str, ThreadModel, str | None], ...]:
        """Every model the picker offers, as (label, model, description): registered sources,
        each native provider's catalog, each started harness's models, and plain CLI inbox."""
        seen: dict[ThreadModel, tuple[str, str | None]] = {
            UndeclaredModel(): ("Default (no override)", None)}
        for source in cls._sources:
            for label, model in source():
                seen.setdefault(model, (label, None))
        for provider in ModelProvider.members_with(ModelProvider):
            if not provider.declared_name:
                continue
            for model_id, label, description in provider.catalog_models():
                seen.setdefault(DeclaredModel(f"{provider.declared_name}/{model_id}"), (label, description))
        for label, model, description in cls.cli_inbox_catalog():
            seen.setdefault(model, (label, description))
        return tuple((label, model, description) for model, (label, description) in seen.items())

    @staticmethod
    def cli_inbox_catalog() -> tuple[tuple[str, ThreadModel, str | None], ...]:
        """The picks a CLI inbox runs that are known without asking a harness: each started
        harness's declared models, then plain CLI inbox. Native Pi's own discovery never lists
        these, so whoever lists Pi's adds them."""
        return (
            *((HarnessThreadModel.of(harness, model_id).picker_label(), HarnessThreadModel.of(harness, model_id), None)
              for harness in HarnessSelection.started_harnesses()
              for model_id, _label in harness.declared_models()),
            (CliInboxSelection.choice_label, CliInboxThreadModel(), CliInboxSelection.choice_description),
        )

    @staticmethod
    async def offered_cli_inbox_catalog() -> tuple[tuple[str, ThreadModel, str | None], ...]:
        """The CLI inbox picks the menu offers now: each started harness is asked what it runs.
        A harness whose list does not load is left out and the reason logged, so the menu still
        opens with every other pick."""
        rows: list[tuple[str, ThreadModel, str | None]] = []
        for harness in HarnessSelection.started_harnesses():
            try:
                offered = await harness.offered_models()
            except RelationViolationError as error:
                logger.warning("%s models are not offered: %s", harness.title, error)
                continue
            rows.extend((model.picker_label(), model, None) for model in
                        (HarnessThreadModel.of(harness, model_id) for model_id, _label in offered))
        return (*rows, (CliInboxSelection.choice_label, CliInboxThreadModel(),
                        CliInboxSelection.choice_description))

    def labelled_choices(self) -> tuple[tuple[str, ThreadModel], ...]:
        return tuple((label, model) for label, model, _description in self.catalog())

    def choices(self) -> Sequence[object]:
        return _ThreadModelChoiceSequence(tuple(model for _, model in self.labelled_choices()))

    def label(self, choice: ThreadModel) -> str:
        """A catalog model keeps its catalog label; any other model labels itself, so a
        harness's live list is never asked for to label one row."""
        for display_label, model in self.labelled_choices():
            if model == choice:
                return display_label
        return choice.picker_label()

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
