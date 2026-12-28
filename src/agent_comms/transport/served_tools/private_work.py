"""Publish fresh private-work archives without granting ordinary archive writes."""

from __future__ import annotations

from functools import partial

from agent_comms.cli_support.checkout_grant import RegisteredThreadGrant
from agent_comms.comms import Comms
from agent_comms.projects.checkout_allocations import StorageRule
from agent_comms.projects.private_work_directories import VerificationWorkDirectory
from agent_comms.transport.tool_caller import ThreadCaller
from agent_comms.transport.tool_request import HostThreadTool
from agent_comms.transport.tools.private_work import (
    CommsArchivePrivateWorkTool,
    PrivateWorkArchiveResult,
)


class ServedCommsArchivePrivateWorkTool(
    HostThreadTool[PrivateWorkArchiveResult, Comms], CommsArchivePrivateWorkTool,
):
    def apply(self, comms: Comms, caller: ThreadCaller) -> PrivateWorkArchiveResult:
        grant = RegisteredThreadGrant(caller.authority(comms))
        grant.revalidate(comms)
        rule = StorageRule.load(comms.root)
        rule.require_floor()
        work = VerificationWorkDirectory.for_storage(rule.roots_of(grant.thread), rule.checkout_base)
        archived = work.archives.capture(self.source, partial(grant.revalidate, comms))
        return PrivateWorkArchiveResult(archived)
