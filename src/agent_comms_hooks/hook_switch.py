"""Turn Claude Code hooks off or on: the way out when a gate is what's wrong. `stop` turns every
hook off; `stop --only gate` turns off only the rule gate's, and every other hook keeps running.

`stop` works with the bus down: the settings change comes first, and a post that fails is reported
without undoing it.
"""

from __future__ import annotations

import subprocess
import sys
from abc import abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, ClassVar

from python_introspect.nominal.field_codec import Argument, SubclassUnion

from agent_comms.cli_verbs.declared_verb import DeclaredVerb
from agent_comms.installer.harness_install import ClaudeCodeHarness, merge_json
from agent_comms.registry.agent_settings import AgentSettings, default_bus_root
from agent_comms.registry.agent_settings_wire import GlobalSettingsScope
from agent_comms.registry.thread_text import AbsentText, GivenText, TextChoice
from agent_comms.team.rule_deal import OffDealMode
from agent_comms_hooks import HookFamily
from agent_comms_hooks.antigravity import ANTIGRAVITY_HOOK_NAME
from agent_comms_hooks.shell_commands import (
    emergency_hook_stop_program,
    emergency_hook_stop_verb,
)


@dataclass(frozen=True, slots=True)
class HostHookSwitch:
    """Host-level hook control: stopping ``gate`` writes the same ``AgentSettings`` value
    exposed in the Settings UI; stopping another family removes its Claude hook entries."""

    home: Path

    def stop_gate(self) -> None:
        AgentSettings.at(default_bus_root(self.home)).update_scope(
            GlobalSettingsScope(), {"rule_gate.mode": OffDealMode.declared_name}
        )

    def stop_family(self, family: type[HookFamily]) -> None:
        family.stop(self.home)
        ClaudeCodeHarness(self.home).configure()


class StopScope(SubclassUnion, TextChoice, affix="StopScope"):
    """What a stop turns off: every hook, or one family's."""

    @abstractmethod
    def stop(self, home: Path) -> None:
        """Turn this scope's hooks off on the host at ``home``."""

    @abstractmethod
    def stopped(self) -> str:
        """What is off now, as the person reads it."""


@dataclass(frozen=True, slots=True)
class FamilyStop(GivenText, StopScope):
    """One family's hooks, by its name."""

    text: str

    def stop(self, home: Path) -> None:
        HookFamily.named(self.text).stop_with(HostHookSwitch(home))

    def stopped(self) -> str:
        return f"the {self.text} hooks on this host are off, and every other hook stays on"


@dataclass(frozen=True, slots=True)
class EveryHookStop(AbsentText, StopScope):
    """Claude Code's own switch for every hook, plus Global ``rule_gate.mode = off`` in
    ``AgentSettings`` so the UI Settings panel reflects the stopped gate directly."""

    def stop(self, home: Path) -> None:
        merge_json(home / ".claude/settings.json", self.switched)
        HostHookSwitch(home).stop_gate()

    @staticmethod
    def switched(document: dict) -> None:
        document[HooksVerb.setting] = True

    def stopped(self) -> str:
        return "every Claude Code and Antigravity hook on this host is off"


def merge_antigravity(home: Path, change) -> None:
    """Antigravity's hooks file, changed only where the host has one."""
    hooks = home / ".gemini/config/hooks.json"
    if hooks.is_file():
        merge_json(hooks, change)


@dataclass(frozen=True, kw_only=True)
class HooksVerb(DeclaredVerb, affix="Verb"):
    """One switch of the setting Claude Code reads on every hook."""

    setting: ClassVar[str] = "disableAllHooks"
    post_seconds: ClassVar[int] = 10
    """Under the 15 s foreground cap, so a wedged bus can't kill the stop before it reports."""

    @classmethod
    def tool(cls) -> str:
        return emergency_hook_stop_program.name

    @abstractmethod
    def run(self, home: Path) -> str:
        """Switch the hooks at ``home``; what happened, as the person running it reads it."""


@dataclass(frozen=True, kw_only=True)
class StopVerb(HooksVerb, declared_name=emergency_hook_stop_verb):
    help = "Turn every hook off, or one family's with --only, and say so in #comms"
    sender: Annotated[str, Argument(flags=("--from",), options={"help": "your name on the bus"})]
    why: Annotated[str, Argument(flags=("--why",), options={"help": "what the gate got wrong"})]
    scope: Annotated[StopScope, Argument(
        flags=("--only",), options={"help": "one hook family to turn off, such as gate"})] = EveryHookStop()

    def run(self, home: Path) -> str:
        self.scope.stop(home)
        body = (f"Emergency hook stop pulled by {self.sender}: {self.scope.stopped()}."
                f" Why: {self.why}. `{self.tool()} start` turns them back on.")
        try:
            posted = subprocess.run(
                ("agent-comms", "send", "--from", self.sender, "--to", "#comms", "--type", "alert",
                 "--body", body),
                capture_output=True, text=True, timeout=self.post_seconds, check=False)
        except (OSError, subprocess.TimeoutExpired) as error:
            return f"Hooks are off. The #comms post failed, so say it yourself: {error}"
        if posted.returncode:
            return f"Hooks are off. The #comms post failed, so say it yourself: {posted.stderr}"
        return "Hooks are off, and #comms has been told."


@dataclass(frozen=True, kw_only=True)
class StartVerb(HooksVerb, declared_name="start"):
    help = "Turn the hooks back on"

    def run(self, home: Path) -> str:
        merge_json(home / ".claude/settings.json", self.switched)
        merge_antigravity(home, self.switched_antigravity)
        AgentSettings.at(default_bus_root(home)).clear_global_rule_gate_mode()
        if HookFamily.start_every(home):
            # Only a family stop removed entries; install writes them back.
            ClaudeCodeHarness(home).configure()
        return "Hooks are on."

    def switched(self, document: dict) -> None:
        document.pop(self.setting, None)

    @staticmethod
    def switched_antigravity(document: dict) -> None:
        entry = document.get(ANTIGRAVITY_HOOK_NAME)
        if isinstance(entry, dict):
            entry.pop("enabled", None)


def main() -> int:
    try:
        print(HooksVerb.parse(sys.argv[1:]).run(Path.home()))
    except ValueError as error:
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
