from __future__ import annotations

from dataclasses import dataclass

from agent_comms.cli_support.named_thread import NamedThreadCliCommand
from agent_comms.cli_verbs.cli_command import AppliedTogether, MultipleTargets, TargetActionCommand
from agent_comms.execution.owner_lifecycle import OwnerStartResult
from agent_comms.registry.registry_document import ResolvedChannel, ResolvedThread
from agent_comms.registry.threads import NativeOwnerCommand, OwnerLifecycleControl


@dataclass(frozen=True, kw_only=True)
class ThreadLifecycleCliCommand(MultipleTargets, NamedThreadCliCommand):
    @classmethod
    def channel_members(cls, resolved: ResolvedChannel) -> tuple[ResolvedThread, ...]:
        return resolved.members


class OwnerLifecycleControlCliCommand(AppliedTogether[OwnerStartResult], NativeOwnerCommand, OwnerLifecycleControl, ThreadLifecycleCliCommand, TargetActionCommand[OwnerStartResult], declared_name=None):
    """Composes AppliedTogether, NativeOwnerCommand, OwnerLifecycleControl, TargetActionCommand, ThreadLifecycleCliCommand."""
