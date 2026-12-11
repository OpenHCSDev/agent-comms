"""Named family members used as choices across backend and user interfaces."""

from typing import ClassVar

from metaclass_registry.declared_family import DeclaredFamily



class DeclaredChoice(DeclaredFamily):
    @classmethod
    def choice_label(cls) -> str:
        return cls.display_label()


class TitledChoice:
    """A declared display title replaces the humanized family name."""
    title: ClassVar[str]

    @classmethod
    def choice_label(cls) -> str:
        return cls.title
