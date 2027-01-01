"""One install, with checked target packages and a systemd unit of its own.

The current launcher's bootstrap selects the packages before loading old target code.
It then becomes the checked target runtime. Carry, rehearsal and harness setup still run
through the target's own declarations, never the outgoing runtime's.
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path
from typing import Annotated, TextIO

from python_introspect.nominal.field_codec import FieldCodec, PathText

import agent_comms.installer
from agent_comms.execution.launch_runtime import RunningSource
from agent_comms.installer.commands import InstallCommands
from agent_comms.installer.interpreter_operation import (
    LaunchedPhaseTiming,
    LauncherPhase,
    TargetCheckoutPreparePhase,
)
from agent_comms.installer.logs import InstallLogs, InstallUnit
from agent_comms.installer.request import InstallRequest
from agent_comms.installer.target_tree import TargetTree
from agent_comms.projects.checkout_allocations import StorageRule
from agent_comms.storage.store_files import AtomicFile


@dataclass(frozen=True)
class InstallRun:
    command: InstallRequest
    root: Annotated[Path, PathText]
    scratch: Annotated[Path, PathText]
    target: str
    phases: list[LaunchedPhaseTiming] = field(default_factory=list)

    @classmethod
    def start(cls, command: InstallRequest, root: Path,
              launcher: LauncherPhase) -> InstallRun:
        checkout = command.checkout
        with InstallCommands() as commands, launcher.running(commands.clock):
            commands.git(checkout, "fetch", "-q", "origin")
            target = commands.git(checkout, "rev-parse", "--verify",
                                  f"{command.to}^{{commit}}").strip()
        parent = command.installer.scratch(StorageRule.load(root))
        parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        scratch = Path(tempfile.mkdtemp(dir=parent, prefix="install-"))
        with TargetCheckoutPreparePhase().running(commands.clock):
            TargetTree(scratch, target, repo=checkout).add()
        return cls(command, root, scratch, target,
                   [timing.launched() for timing in commands.clock.phases])

    @classmethod
    def read(cls, unit: InstallUnit) -> InstallRun:
        """The run a launched unit was handed, decoded from its request file."""
        return FieldCodec.decode(cls, FieldCodec.parse(unit.request.read_text()))

    @cached_property
    def unit(self) -> InstallUnit:
        return InstallLogs(self.root).minted()

    def spawn(self, *, wait: bool) -> None:
        """The install runs in its own unit and reads its request from a file beside the bus,
        so stopping the caller's unit, the connector's included, cannot cut it short."""
        tree = TargetTree(self.scratch, self.target, repo=self.command.checkout)
        AtomicFile(self.unit.request).write_text(json.dumps(FieldCodec.encode(self)))
        print(f"install: {self.unit.unit} runs {self.target[:12]}; "
              f"diagnostics {self.unit.errors}", file=sys.stderr, flush=True)
        self.unit.start(
            tree.path, (sys.executable, "-m", agent_comms.installer.__name__),
            str(RunningSource.current().root), wait=wait,
        )

    def launch(self, output: TextIO) -> int:
        try:
            self.spawn(wait=True)
        except subprocess.CalledProcessError as failed:
            print(f"install failed ({failed.returncode}): {self.unit.errors.read_text().strip()}",
                  file=sys.stderr)
            return failed.returncode
        output.write(self.unit.result.read_text())
        return 0
