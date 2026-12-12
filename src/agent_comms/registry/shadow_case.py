"""The watcher selects its live question; source messages remain on the bus."""
from collections.abc import Callable
from dataclasses import dataclass
from typing import ClassVar

from metaclass_registry.declared_family import DeclaredFamily

from agent_comms.messaging.message_reads import MessageReferencesRead
from agent_comms.messaging.message_reference import MessageReference, NoMessageReferences
from agent_comms.messaging.messages import Message


@dataclass(frozen=True)
class ShadowCase(NoMessageReferences, DeclaredFamily, affix="ShadowCase"):
    heading: ClassVar[str] = "Recent human originals available to you"

    def related(self) -> tuple[MessageReference, ...]:
        return ()

    def current_messages(
        self, recall: Callable[[], tuple[Message, ...]], source: MessageReferencesRead,
    ) -> tuple[Message, ...]:
        return recall()


class UnselectedShadowCase(ShadowCase):
    """Offer bounded human recall until the watcher selects the actual question."""


@dataclass(frozen=True)
class FocusedShadowCase(ShadowCase):
    heading = "Live question"
    question: MessageReference
    originals: tuple[MessageReference, ...]
    """Other unfinished asks and challenges. A linked reply never removes these."""

    def references(self) -> tuple[MessageReference, ...]:
        return tuple(dict.fromkeys((self.question, *self.originals)))

    def related(self) -> tuple[MessageReference, ...]:
        return self.originals

    def current_messages(
        self, recall: Callable[[], tuple[Message, ...]], source: MessageReferencesRead,
    ) -> tuple[Message, ...]:
        return source.messages_for_references((self.question,))


@dataclass(frozen=True)
class ShadowCaseEdit(NoMessageReferences, DeclaredFamily, affix="ShadowCaseEdit"):
    def apply(self, previous: ShadowCase) -> ShadowCase:
        return previous


class KeepShadowCaseEdit(ShadowCaseEdit):
    """Changing a threshold or reading a reply does not replace the selected case."""


@dataclass(frozen=True)
class SetShadowCaseEdit(ShadowCaseEdit):
    case: FocusedShadowCase

    def references(self) -> tuple[MessageReference, ...]:
        return self.case.references()

    def apply(self, previous: ShadowCase) -> ShadowCase:
        return self.case
