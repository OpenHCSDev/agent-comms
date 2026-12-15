"""Families whose members name the SQL that coordinator rows format into their DDL."""

from __future__ import annotations

from abc import abstractmethod
from collections.abc import Iterable
from functools import cache
from typing import Any, ClassVar

from metaclass_registry.class_fact import ClassFact
from metaclass_registry.declared_family import DeclaredFamily

from agent_comms.storage.typed_table import sql_literal


class CoordinatorVocabulary(DeclaredFamily, declared_name=None):
    """A family root declaring the SQL fragments its members imply.

    Each root that composes this capability directly is one vocabulary; the
    coordinator schema reads them all from here, never from a list of families.
    """

    sql_names_key: ClassVar[str]

    @classmethod
    def sql_subset_markers(cls) -> dict[str, type[Any]]:
        return {}

    @classmethod
    def sql_vocabulary(cls) -> dict[str, str]:
        """The named SQL fragments this family's current members imply."""
        return {
            cls.sql_names_key: cls.sql_values(cls.names()),
            **{
                key: cls.sql_members(cls.members_with(marker))
                for key, marker in cls.sql_subset_markers().items()
            },
        }

    @ClassFact
    @staticmethod
    def _rendered(cls: type[CoordinatorVocabulary]) -> dict[str, str]:
        return _merged(
            *(
                vocabulary.members_with(vocabulary)
                for vocabulary in CoordinatorVocabulary.__subclasses__()
            )
        )

    @staticmethod
    def schema_context() -> dict[str, str]:
        """Every vocabulary's SQL, rebuilt only when a family gains a member."""
        return CoordinatorVocabulary._rendered

    @staticmethod
    def sql_values(names: Iterable[str]) -> str:
        # Every fragment is an SQL IN domain: an unordered set, so declaration order stays out of the schema text.
        return ",".join(sorted(sql_literal(name) for name in names))

    @classmethod
    def sql_members(cls, members: Iterable[type[DeclaredFamily]]) -> str:
        return cls.sql_values(member.declared_name for member in members)


@cache
def _merged(*members: tuple[type[DeclaredFamily], ...]) -> dict[str, str]:
    context: dict[str, str] = {}
    owners: dict[str, type[CoordinatorVocabulary]] = {}
    for vocabulary in CoordinatorVocabulary.__subclasses__():
        for name, sql in vocabulary.sql_vocabulary().items():
            if name in owners:
                raise TypeError(
                    f"{name} is declared by both {owners[name].__name__} and {vocabulary.__name__}"
                )
            owners[name] = vocabulary
            context[name] = sql
    return context
