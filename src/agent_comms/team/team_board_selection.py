"""Wire selection for visible team-board pages, shared by reader and client view."""

from __future__ import annotations

from abc import abstractmethod
from dataclasses import dataclass

from python_introspect.nominal.field_codec import NullMember, TaggedRecordMember, TaggedUnion

from agent_comms.registry.thread_identity import RecordedThreadIncarnation, ThreadIncarnation


class TeamBoardSelection(TaggedUnion, affix="TeamBoards"):
    """The recipients requested by visible board pages, shared by reader and view."""

    @classmethod
    def named(cls, name: str) -> TeamBoardSelection:
        """An empty user filter requests the whole board."""
        return NamedTeamBoards(frozenset((name,))) if name else AllTeamBoards()

    @abstractmethod
    def includes(self, recipient: ThreadIncarnation) -> bool: ...

    def combined(self, other: TeamBoardSelection) -> TeamBoardSelection:
        return CombinedTeamBoards(self, other)

    def with_names(self, names: frozenset[str]) -> TeamBoardSelection:
        return self.combined(NamedTeamBoards(names))


@dataclass(frozen=True)
class RecipientTeamBoards(TaggedRecordMember, TeamBoardSelection):
    recipient: RecordedThreadIncarnation

    def includes(self, recipient: ThreadIncarnation) -> bool:
        return self.recipient == recipient


@dataclass(frozen=True)
class CombinedTeamBoards(TaggedRecordMember, TeamBoardSelection):
    left: TeamBoardSelection
    right: TeamBoardSelection

    def includes(self, recipient: ThreadIncarnation) -> bool:
        return self.left.includes(recipient) or self.right.includes(recipient)


@dataclass(frozen=True)
class AllTeamBoards(NullMember, TeamBoardSelection):
    def includes(self, recipient: ThreadIncarnation) -> bool:
        return True

    def combined(self, other: TeamBoardSelection) -> TeamBoardSelection:
        return self

    def with_names(self, names: frozenset[str]) -> TeamBoardSelection:
        return self


@dataclass(frozen=True)
class NamedTeamBoards(TaggedRecordMember, TeamBoardSelection):
    names: frozenset[str]

    def includes(self, recipient: ThreadIncarnation) -> bool:
        return recipient.name in self.names

    def combined(self, other: TeamBoardSelection) -> TeamBoardSelection:
        return other.with_names(self.names)

    def with_names(self, names: frozenset[str]) -> TeamBoardSelection:
        return type(self)(self.names | names)
