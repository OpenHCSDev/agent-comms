"""A thread's branch of the conversation tree: the subagents working in its turns and the
background runs it started, listed under it and never at the top of a channel."""

from __future__ import annotations

from agent_comms.comms import Comms
from agent_comms.nominal.field_codec import FieldCodec
from agent_comms.projects.checkouts import Checkout
from agent_comms.registry.threads import SubagentThread
from agent_comms.transport.background_runs import BackgroundRunStore, ShellRun
from agent_comms.transport.served_tools.served import ServedCommsThreadBranchTool
from agent_comms.transport.tools.sidebar import ThreadBranch
from agent_comms.ui_model.sidebar import SidebarModel


def test_a_threads_branch_holds_its_subagent_and_run_and_its_channel_lists_neither(
    wired: Comms,
) -> None:
    wired.registry.register_child("helper", "PR111", SubagentThread, wired.goals)
    store = BackgroundRunStore.of(wired)
    run = ShellRun.launched(
        store.log_directory, wired.registry.require("PR111").incarnation, "true", 60)
    store.record(run.run_id).replace(run)

    branch = ServedCommsThreadBranchTool(thread="PR111").apply(wired, None)
    decoded = FieldCodec.decode(ThreadBranch, FieldCodec.encode(branch))

    assert [(type(child), child.name) for child in decoded.subagents] == [(SubagentThread, "helper")]
    assert [found.run_id for found in decoded.background_runs] == [run.run_id]
    assert ServedCommsThreadBranchTool(thread="helper").apply(wired, None).subagents == ()
    channels, _threads = SidebarModel.derive(wired.views.viewer_snapshot(Checkout(wired.root)))
    assert "helper" not in channels["#base"].members
    assert {"PR111", "fixer"} <= set(channels["#base"].members) | set(channels["#auth"].members)


def test_a_child_whose_parent_is_archived_stays_at_the_top_and_its_branch_still_reads(
    wired: Comms,
) -> None:
    wired.registry.register_child("helper", "PR111", SubagentThread, wired.goals)
    wired.registry.archive("PR111")

    channels, _threads = SidebarModel.derive(wired.views.viewer_snapshot(Checkout(wired.root)))

    assert "helper" in channels["#base"].members
    assert ServedCommsThreadBranchTool(thread="helper").apply(wired, None).thread == "helper"
