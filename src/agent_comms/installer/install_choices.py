"""Whether an install stops after rehearsal or commits live."""

from __future__ import annotations

from abc import abstractmethod
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Literal

from python_introspect.nominal.field_codec import BoundedText, SingleFieldValue, SubclassUnion

from agent_comms.cli_bridges.bridge_pause import SessionBridgeResumes
from agent_comms.installer.probes.harnesses import InstallResult
from agent_comms.installer.reporting import RootWriter, UnpostedWriter
from agent_comms.projects.checkout_allocations import StorageRule
from agent_comms.registry.thread_text import AbsentText, GivenText, TextChoiceUnion

if TYPE_CHECKING:
    from agent_comms.installer.install_report import InstallReport
    from agent_comms.installer.upgrade import Install
    from agent_comms.installer.upgrade_phases import (
        OwnersStopped,
        Stack,
    )
    from agent_comms.installer.upgrade_records import Rehearsal, RehearsedUpgrade


class InstallerChoice(TextChoiceUnion, affix='Installer'):
    """The unit running this install, or none."""

    @abstractmethod
    def scratch(self, rule: StorageRule) -> Path:
        """Where this install keeps its worktree and practice copies."""


@dataclass(frozen=True, slots=True)
class NamedInstaller(GivenText, InstallerChoice):
    text: Annotated[str, BoundedText]

    def scratch(self, rule: StorageRule) -> Path:
        return rule.initial_roots(self.text).scratch


@dataclass(frozen=True, slots=True)
class UnnamedInstaller(AbsentText, InstallerChoice):
    def scratch(self, rule: StorageRule) -> Path:
        return rule.scratch_base


class RunMode(SubclassUnion, affix="Mode"):
    """The command selects once whether the run stops after rehearsal."""

    @abstractmethod
    def destination(self, live: RootWriter) -> RootWriter: ...

    @abstractmethod
    def owners_stopped(self, member: type[Install], root: Path, installed: Stack, staged: Stack,
                       bridges: SessionBridgeResumes) -> AbstractContextManager[OwnersStopped]: ...

    @abstractmethod
    def finish[Rehearsed: Rehearsal](self, install: Install[Rehearsed], rehearsal: Rehearsed,
               bridges: SessionBridgeResumes, harnesses: Callable[[Stack], InstallResult],
               report: InstallReport) -> RehearsedUpgrade: ...


@dataclass(frozen=True)
class RehearsalMode(SingleFieldValue, RunMode):
    value: Literal[True] = True

    def destination(self, live: RootWriter) -> RootWriter:
        return UnpostedWriter()

    def owners_stopped(self, member: type[Install], root: Path, installed: Stack, staged: Stack,
                       bridges: SessionBridgeResumes) -> AbstractContextManager[OwnersStopped]:
        return member.owners_kept(root, installed, staged)

    def finish[Rehearsed: Rehearsal](self, install: Install[Rehearsed], rehearsal: Rehearsed,
               bridges: SessionBridgeResumes, harnesses: Callable[[Stack], InstallResult],
               report: InstallReport) -> RehearsedUpgrade:
        return install.reported(rehearsal)


@dataclass(frozen=True)
class LiveMode(SingleFieldValue, RunMode):
    value: Literal[False] = False

    def destination(self, live: RootWriter) -> RootWriter:
        return live

    @contextmanager
    def owners_stopped(self, member: type[Install], root: Path, installed: Stack, staged: Stack,
                       bridges: SessionBridgeResumes) -> Iterator[OwnersStopped]:
        with (member.bridges_paused(installed, staged, bridges),
              member.owners_stopped(root, installed, staged) as owners):
            yield owners

    def finish[Rehearsed: Rehearsal](self, install: Install[Rehearsed], rehearsal: Rehearsed,
               bridges: SessionBridgeResumes, harnesses: Callable[[Stack], InstallResult],
               report: InstallReport) -> RehearsedUpgrade:
        return install.finished(rehearsal, bridges, harnesses, report)
