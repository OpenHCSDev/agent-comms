"""Select the interpreter running this module as the published runtime.

``PublicationProbe`` runs it in the runtime the installer built: console launchers and
harness links move to it, then ``current`` does.
"""
from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from importlib.metadata import Distribution, distribution
from pathlib import Path
from typing import Annotated

from nominal_refactor_advisor.runtime_layout import RuntimeLayout
from python_introspect.nominal.field_codec import PathText

import agent_comms
from agent_comms.execution.child_process import ResidentManager
from agent_comms.execution.launch_runtime import LaunchRuntime
from agent_comms.installer.commands import InstallCommands
from agent_comms.installer.harness_install import (
    ConnectorClientHarness,
    Harness,
    InstalledHarness,
    replace_link,
)
from agent_comms.installer.runtime_record import (
    ConsoleScriptPackage,
    RecordedResolution,
    RuntimePackage,
)
from agent_comms.transport.connector_store import ConnectorStore
from agent_comms.transport.connector_verbs import LOOPBACK, PORT


@dataclass(frozen=True)
class RuntimePublication:
    runtime: Annotated[Path, PathText]
    links: dict[Annotated[Path, PathText], Annotated[Path, PathText]]

    @classmethod
    def installed(cls) -> RuntimePublication:
        binary = Path(sys.executable).parent.resolve(strict=True)
        if not Path(agent_comms.__file__).resolve().is_relative_to(binary.parent):
            raise ValueError("Editable Core cannot publish a runtime; build the selected source")
        RecordedResolution.at(binary.parent)
        packages = (
            member.distribution for member in RuntimePackage.members_with(ConsoleScriptPackage)
        )
        links = {
            Harness.commands(Path.home()) / entry.name: binary / entry.name
            for package in packages
            for entry in distribution(package).entry_points.select(group='console_scripts')
        }
        links |= Harness.published_links(Path.home())
        for link, target in links.items():
            target.stat()
            if link.exists() and not link.is_symlink():
                raise FileExistsError(f'Publication cannot replace a regular file: {link}')
        return cls(binary.parent, links)

    def published_target(self, current: Path, target: Path) -> Path:
        """Runtime-owned links follow current; user-owned paths remain where declared."""
        if target.is_relative_to(self.runtime):
            return current / target.relative_to(self.runtime)
        return target

    def retire_undeclared(self, current: Path) -> None:
        """A runtime-owned link this publication no longer declares (a renamed console script or
        skill) would dangle once its runtime is pruned: in every directory publication writes,
        a link into ``current`` that no declaration names is removed."""
        for directory in {link.parent for link in self.links}:
            for entry in directory.iterdir():
                if (entry.is_symlink() and entry not in self.links
                        and Path(os.readlink(entry)).is_relative_to(current)):
                    entry.unlink()

    def retire_private_commands(self) -> tuple[Path, ...]:
        """Remove NRA command copies that shadow its independent publication in old PATHs."""
        return self._retire_private_commands_in(self.runtime.parent)

    @classmethod
    def retire_installed_private_commands(cls) -> tuple[Path, ...]:
        runtimes = LaunchRuntime.current_pointer().parent / "runtimes"
        if not runtimes.is_dir():
            return ()
        return cls._retire_private_commands_in(runtimes)

    @staticmethod
    def _retire_private_commands_in(runtimes: Path) -> tuple[Path, ...]:
        layout = RuntimeLayout.default()
        if not layout.current.exists():
            return ()
        independent = layout.current_ref()
        retired: list[Path] = []
        for prefix in runtimes.iterdir():
            if not (prefix / RecordedResolution.record_path().name).is_file():
                continue
            recorded = RecordedResolution.at(prefix)
            if independent.manifest.package not in recorded.packages:
                continue
            installed = next(Distribution.discover(
                name=independent.manifest.package,
                path=[str(LaunchRuntime.at_prefix(prefix).purelib)],
            ))
            for entry in installed.entry_points.select(group="console_scripts"):
                command = prefix / "bin" / entry.name
                if command.is_file() or command.is_symlink():
                    retired.append(command)
        for command in retired:
            command.unlink()
        return tuple(retired)

    @staticmethod
    def publish_independent_tools() -> None:
        """The independent installer alone publishes its commands and skill links."""
        layout = RuntimeLayout.default()
        if not layout.current.exists():
            return
        current = layout.current_ref()
        program = layout.current / current.script("nra").relative_to(current.root)
        with InstallCommands() as commands:
            commands.run(program, "bootstrap", layout.current)
            commands.run(
                program, "publish-skills", "--home", layout.home,
                "--bin-dir", layout.launcher_dir,
                *InstalledHarness.skill_directories(Path.home()),
            )

    def publish_links(self) -> None:
        """Refresh the declared installation, including an already-current runtime."""
        current = LaunchRuntime.current_pointer()
        selected = self.runtime.resolve(strict=True)
        RecordedResolution.at(selected)
        ResidentManager.current().prepare_units(home=Path.home())
        for link, target in self.links.items():
            replace_link(link, self.published_target(current, target))
        self.retire_undeclared(current)
        replace_link(current, selected)
        self.publish_independent_tools()
        self.retire_private_commands()
        for harness in Harness.present(Path.home()):
            harness.configure()
        store = ConnectorStore.owned()
        for client in ConnectorClientHarness.present(Path.home()):
            for name in client.bus_threads:
                if not store.read().thread_held(name) or not client.connector_registered():
                    token = store.thread_granted(name)
                    client.register_connector(f"http://{LOOPBACK}:{PORT}/mcp", token)
