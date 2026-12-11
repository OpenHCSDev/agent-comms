"""The CLI that attached a bridge, independently of any model it reports."""

from __future__ import annotations

from abc import abstractmethod
from dataclasses import dataclass

from agent_comms.installer.harness_install import Harness
from agent_comms.nominal.field_codec import NullMember, SingleFieldValue, SubclassUnion


class CliIdentity(SubclassUnion, affix="CliIdentity"):
    @abstractmethod
    def label(self) -> str: ...


@dataclass(frozen=True)
class UnreportedCliIdentity(NullMember, CliIdentity):
    def label(self) -> str:
        return "not reported"


@dataclass(frozen=True)
class ReportedCliIdentity(SingleFieldValue, CliIdentity):
    harness: type[Harness]

    def label(self) -> str:
        return self.harness.title
