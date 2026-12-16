from __future__ import annotations

from dataclasses import dataclass

from agent_comms.cli_support.named_thread import NamedThreadCliCommand
from agent_comms.cli_verbs.cli_command import AppliedTogether, MultipleTargets, TargetActionCommand
from agent_comms.cli_verbs.cli_result import TargetEditResult
from agent_comms.registry.registry_document import ResolvedChannel, ResolvedThread
from agent_comms.registry.threads import NativeOwnerCommand, OwnerLifecycleControl


@dataclass(frozen=True, kw_only=True)
class ThreadLifecycleCliCommand(MultipleTargets, NamedThreadCliCommand):
    @classmethod
    def channel_members(cls, resolved: ResolvedChannel) -> tuple[ResolvedThread, ...]:
        return resolved.members


class OwnerLifecycleControlCliCommand[Result: TargetEditResult = TargetEditResult](
    AppliedTogether[Result],
    NativeOwnerCommand,
    OwnerLifecycleControl,
    ThreadLifecycleCliCommand,
    TargetActionCommand[Result],
    declared_name=None,
):
    """Composes AppliedTogether, NativeOwnerCommand, OwnerLifecycleControl, TargetActionCommand, ThreadLifecycleCliCommand."""
