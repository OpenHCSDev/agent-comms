"""The CLI that attached a bridge, independently of any model it reports."""

from __future__ import annotations

from abc import abstractmethod
from dataclasses import dataclass

from python_introspect.nominal.field_codec import NullMember, SingleFieldValue, SubclassUnion

from agent_comms.installer.harness_install import Harness


class CliIdentity(SubclassUnion, affix="CliIdentity"):
    @abstractmethod
    def label(self) -> str: ...

    def require_harness(self) -> type[Harness]:
        raise ValueError("The CLI hasn't identified its bridge.")

    def matches_harness(self, harness: object) -> bool:
        del harness
        return False


@dataclass(frozen=True)
class UnreportedCliIdentity(NullMember, CliIdentity):
    def label(self) -> str:
        return "not reported"


@dataclass(frozen=True)
class ReportedCliIdentity(SingleFieldValue, CliIdentity):
    harness: type[Harness]

    def label(self) -> str:
        return self.harness.title

    def require_harness(self) -> type[Harness]:
        return self.harness

    def matches_harness(self, harness: object) -> bool:
        return self.harness is harness
