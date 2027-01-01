"""Repository changes configure the one native registry project."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Self

from python_introspect.nominal.field_codec import (
    AbsolutePathText,
    DeclaredWireType,
    FieldCodec,
    NullMember,
    SubclassUnion,
)

from agent_comms.projects.repo import Repo, RepositorySelection
from agent_comms.projects.repository_name import RepositoryName


class RepoChoice(RepositorySelection, SubclassUnion, affix="Repos"):
    """Explicit repository checkouts or the project's current native repositories."""


@dataclass(frozen=True)
class AdditionalRepositories(RepositorySelection):
    """Register checkout/source bindings without removing existing bindings."""

    repositories: tuple[Repo, ...]

    def applied(self, recorded: tuple[Repo, ...]) -> tuple[Repo, ...]:
        return tuple(dict.fromkeys((*recorded, *self.repositories)))

    def founded[A, F](self, absent: A, found: Callable[[tuple[Repo, ...]], F]) -> A | F:
        return found(self.repositories) if self.repositories else absent


@dataclass(frozen=True, slots=True)
class GivenRepos(DeclaredWireType, RepoChoice):
    wire_type = str  # comma-separated checkouts
    checkouts: tuple[Path, ...]

    @classmethod
    def from_wire(cls, data: object) -> Self:
        text = FieldCodec.decode(cls.wire_type, data)
        return cls(tuple(AbsolutePathText.decode(part.strip())
                         for part in text.split(",") if part.strip()))

    def to_wire(self) -> str:
        return ",".join(map(str, self.checkouts))

    def applied(self, recorded: tuple[Repo, ...]) -> tuple[Repo, ...]:
        bindings: defaultdict[tuple[Path, RepositoryName], list[Repo]] = defaultdict(list)
        for repository in recorded:
            bindings[repository.checkout, repository.github].append(repository)
        selected: dict[Repo, None] = {}
        for observed in dict.fromkeys(Repo.of(checkout) for checkout in self.checkouts):
            for repository in bindings.get((observed.checkout, observed.github), (observed,)):
                selected[repository] = None
        return tuple(selected)

    def founded[A, F](self, absent: A, found: Callable[[tuple[Repo, ...]], F]) -> A | F:
        return found(self.applied(()))


@dataclass(frozen=True, slots=True)
class KeptRepos(NullMember, RepoChoice):
    def applied(self, recorded: tuple[Repo, ...]) -> tuple[Repo, ...]:
        return recorded

    def founded[A, F](self, absent: A, found: Callable[[tuple[Repo, ...]], F]) -> A | F:
        return absent

