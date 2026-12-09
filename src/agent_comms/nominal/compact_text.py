"""Shared compact text formatting for model-facing tool replies and domain records.

Every ``DeclaredReply`` (all ``ToolResult`` and ``CliResult`` subclasses) inherits
``CompactText`` so MCP and agent-facing outputs render compact, unescaped, noise-free
text instead of dumping nested wire JSON into a model's working memory. Domain value
types (messages, references, threads, channels, goals) override ``compact_text()`` once
and are formatted identically everywhere they appear.
"""

from __future__ import annotations

import dataclasses
from abc import ABC, abstractmethod
from collections.abc import Mapping, Sequence
from enum import Enum
from typing import ClassVar

from metaclass_registry.mro_dispatch import MroDispatch, handles

from agent_comms.nominal.declared_family import DeclaredFamily
from agent_comms.nominal.field_codec import (
    FieldCodec,
    NullMember,
    WireExclude,
    WireTransient,
    WireValue,
)

_NOISE_KEYS: frozenset[str] = frozenset({"agentCommsKind", "agent_comms_kind"})
_TRIVIAL_KINDS: frozenset[str] = frozenset({
    "none",
    "default",
    "complete",
    "unordered",
    "unreported",
    "no_goal",
    "absent",
})


class ReportLines(ABC):
    """Rendered output lines for a board or bridge report."""

    __slots__ = ()

    @abstractmethod
    def lines(self) -> tuple[str, ...]: ...


class CompactText:
    """Inherited compact text rendering for replies and domain values."""

    __slots__ = ()

    def compact_text(self) -> str:
        """Render this object compactly for a model or human reader."""
        return COMPACT_RENDERER.render_record(self)


class NamedCompactText(CompactText):
    """A compact-text value whose compact rendering is its declared ``name``."""

    __slots__ = ()

    def compact_text(self) -> str:
        return self.name


class _NullMemberCheck(MroDispatch):
    """MRO check for ``NullMember`` values without an explicit ``isinstance`` test."""

    def matches(self, value: object) -> bool:
        return self.handler_for(type(value))(self, value)

    @handles(NullMember)
    def _null_member(self, value: NullMember) -> bool:
        del value
        return True

    @handles(object)
    def _other(self, value: object) -> bool:
        del value
        return False


class _RecordTagLookup(MroDispatch):
    """Read declared wire tags for ``DeclaredFamily`` records via MRO dispatch."""

    def tags_of(self, record: object) -> Mapping[str, str]:
        return self.handler_for(type(record))(self, record)

    @handles(DeclaredFamily)
    def _declared(self, record: DeclaredFamily) -> Mapping[str, str]:
        return record.record_tag()

    @handles(object)
    def _other(self, record: object) -> Mapping[str, str]:
        del record
        return {}


class _TypeNameLookup(MroDispatch):
    """Read a type's declared name via MRO dispatch without probing attributes."""

    def name_of(self, value: type) -> str:
        return self.handler_for(value)(self, value)

    @handles(DeclaredFamily)
    def _declared(self, value: type[DeclaredFamily]) -> str:
        return value.compact_name()

    @handles(object)
    def _other(self, value: type) -> str:
        return value.__name__


class _NonDataclassRenderer(MroDispatch):
    """Render non-dataclass objects passed to ``render_record`` via MRO dispatch."""

    def render(self, renderer: CompactRenderer, value: object) -> str:
        return self.handler_for(type(value))(self, renderer, value)

    @handles(WireValue)
    def _wire_value(self, renderer: CompactRenderer, value: WireValue) -> str:
        return renderer.render(value.to_wire())

    @handles(object)
    def _other(self, renderer: CompactRenderer, value: object) -> str:
        del renderer
        return str(value)


_NULL_MEMBER_CHECK = _NullMemberCheck()
_RECORD_TAG_LOOKUP = _RecordTagLookup()
_TYPE_NAME_LOOKUP = _TypeNameLookup()
_NON_DATACLASS_RENDERER = _NonDataclassRenderer()


def _is_empty(value: object) -> bool:
    if value is None or _NULL_MEMBER_CHECK.matches(value):
        return True
    if isinstance(value, str):
        return not value
    if isinstance(value, (list, tuple, set, frozenset, dict, Mapping)):
        return len(value) == 0
    return False


def _is_trivial_wire_dict(value: Mapping[object, object]) -> bool:
    if not value:
        return True
    if len(value) == 1 and "kind" in value and value["kind"] in _TRIVIAL_KINDS:
        return True
    return False


def _indent(text: str, prefix: str = "  ") -> str:
    return "\n".join(f"{prefix}{line}" if line else "" for line in text.splitlines())


class CompactRenderer(MroDispatch):
    """Single shared recursive formatter for all ``CompactText`` subclasses and wire values."""

    max_inline_items: ClassVar[int] = 8

    def render(self, value: object) -> str:
        return self.handler_for(type(value))(self, value)

    def render_record(self, record: object) -> str:
        """Render a dataclass or declared reply by walking its live fields so nested
        ``CompactText`` children format through their own ``compact_text()`` methods."""
        if not dataclasses.is_dataclass(record) or isinstance(record, type):
            return _NON_DATACLASS_RENDERER.render(self, record)
        plans = {plan.name: plan for plan in FieldCodec.field_plans(type(record))}
        lines: list[str] = []
        for tag_key, tag_value in _RECORD_TAG_LOOKUP.tags_of(record).items():
            if tag_key in _NOISE_KEYS or not tag_value:
                continue
            lines.append(f"{tag_key}: {tag_value}")
        for field in dataclasses.fields(record):
            if field.name in _NOISE_KEYS:
                continue
            plan = plans.get(field.name)
            if plan is not None and (
                plan.setting(WireExclude, False) or plan.setting(WireTransient, False)
            ):
                continue
            value = getattr(record, field.name)
            if _is_empty(value):
                continue
            rendered = self.render(value)
            if not rendered:
                continue
            key = plan.key if plan is not None else field.name
            if key in _NOISE_KEYS:
                continue
            if "\n" in rendered:
                lines.append(f"{key}:\n{_indent(rendered)}")
            else:
                lines.append(f"{key}: {rendered}")
        return "\n".join(lines) if lines else type(record).__name__

    @handles(CompactText)
    def _compact_text(self, value: CompactText) -> str:
        return value.compact_text()

    @handles(NullMember)
    def _null_member(self, value: NullMember) -> str:
        return ""

    @handles(bool)
    def _bool(self, value: bool) -> str:
        return "true" if value else "false"

    @handles(int)
    def _int(self, value: int) -> str:
        return str(value)

    @handles(float)
    def _float(self, value: float) -> str:
        return f"{value:.12g}"

    @handles(str)
    def _str(self, value: str) -> str:
        return value

    @handles(Enum)
    def _enum(self, value: Enum) -> str:
        return self.render(value.value)

    @handles(type)
    def _type(self, value: type) -> str:
        return _TYPE_NAME_LOOKUP.name_of(value)

    @handles(dict, Mapping)
    def _mapping(self, value: Mapping[object, object]) -> str:
        if _is_trivial_wire_dict(value):
            return ""
        lines: list[str] = []
        for raw_key, item in value.items():
            key = str(raw_key)
            if key in _NOISE_KEYS or _is_empty(item):
                continue
            if isinstance(item, Mapping) and _is_trivial_wire_dict(item):
                continue
            rendered = self.render(item)
            if not rendered:
                continue
            if "\n" in rendered:
                lines.append(f"{key}:\n{_indent(rendered)}")
            else:
                lines.append(f"{key}: {rendered}")
        return "\n".join(lines)

    @handles(tuple, list, Sequence)
    def _sequence(self, value: Sequence[object]) -> str:
        items = [rendered for item in value if not _is_empty(item) and (rendered := self.render(item))]
        if not items:
            return ""
        if len(items) <= self.max_inline_items and all(
            "\n" not in item and len(item) <= 40 for item in items
        ):
            return ", ".join(items)
        if any("\n" in item for item in items):
            return "\n\n".join(items)
        return "\n".join(f"- {item}" for item in items)

    @handles(frozenset, set)
    def _set(self, value: set[object] | frozenset[object]) -> str:
        items = sorted(
            rendered for item in value if not _is_empty(item) and (rendered := self.render(item))
        )
        return ", ".join(items)

    @handles(object)
    def _object(self, value: object) -> str:
        if dataclasses.is_dataclass(value) and not isinstance(value, type):
            return self.render_record(value)
        return str(value)


COMPACT_RENDERER = CompactRenderer()


def compact_format(value: object) -> str:
    """Format any reply or value using the shared compact renderer."""
    return COMPACT_RENDERER.render(value)
