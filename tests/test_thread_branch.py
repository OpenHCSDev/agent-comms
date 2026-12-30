"""A thread's branch of the conversation tree: the subagents working in its turns and the
background runs it started, listed under it and never at the top of a channel."""

from __future__ import annotations

import threading
from dataclasses import replace

import pytest

from agent_comms.comms import Comms
from agent_comms.errors import UnregisteredThreadError
from agent_comms.messaging.channel_targets import (
    CommandTarget,
    IncarnationPersonalChannelTarget,
    PersonalChannelTarget,
)
from python_introspect.nominal.field_codec import FieldCodec
from agent_comms.projects.checkouts import Checkout
from agent_comms.registry.threads import SubagentThread
from agent_comms.transport.background_runs import (
    BackgroundRunStore,
    EndedState,
    ExitedOutcome,
    ShellRun,
)
from agent_comms.transport.served_tools.ui_reads import ServedCommsThreadBranchTool
from agent_comms.transport.tool_caller import ForkCaller
from agent_comms.transport.tools.background import CommsRunBackgroundTool
from agent_comms.transport.tools.sidebar import ThreadBranch
from agent_comms.ui_model.sidebar import ObservedSidebar, SidebarModel
from agent_comms.ui_model.unread import UnobservedUnread


def test_a_threads_own_channel_is_a_channel_row_listed_only_under_it(wired: Comms) -> None:
    wired.registry.register_child("helper", "PR111", SubagentThread, wired.goals)
    store = BackgroundRunStore.of(wired)
    run = ShellRun.launched(
        store.log_directory, wired.registry.require("PR111").incarnation, "true", 60,
        cwd=wired.root)
    store.record(run.run_id).replace(run)

    branch = ServedCommsThreadBranchTool(thread="PR111").apply(wired, None)
    decoded = FieldCodec.decode(ThreadBranch, FieldCodec.encode(branch))
    model = SidebarModel(lambda flush: flush())
    snapshot = wired.views.viewer_snapshot(Checkout(wired.root))
    model.apply(snapshot, SidebarModel.derive(snapshot))

    assert [found.run_id for found in decoded.background_runs.members()] == [run.run_id]
    assert decoded.background_runs.summary() == "1 running"
    own = model.channels.rows["##PR111"]
    assert ("##PR111" in model.listed_channels(), set(own.members)) == (False, {"PR111", "helper"})
    assert "tags" not in own.summary(), "no tag is behind a thread's own channel"
    listed = model.listed_channels()
    assert not any(name.startswith("##") for name in listed)
    assert set(listed) == set(model.channels.rows) - {
        f"##{name}" for name in wired.registry.snapshot().threads}
    assert "helper" not in listed["#base"].members
    assert {"PR111", "fixer"} <= set(listed["#base"].members) | set(listed["#auth"].members)


def test_a_child_whose_parent_is_archived_stays_at_the_top_with_its_own_channel_row(
    wired: Comms,
) -> None:
    wired.registry.register_child("helper", "PR111", SubagentThread, wired.goals)
    wired.registry.archive("PR111")

    channels, _threads = SidebarModel.derive(wired.views.viewer_snapshot(Checkout(wired.root)))

    assert "helper" in channels["#base"].members
    assert channels["##helper"].members == ("helper",)


def test_a_threads_own_channel_holds_it_and_its_subagents_and_goes_with_it(wired: Comms) -> None:
    wired.registry.register_child("helper", "PR111", SubagentThread, wired.goals)
    channel = wired.bus.require_channel("##PR111")
    members = {resolved.thread.name for resolved in wired.registry.snapshot().resolve_channel(channel).members}

    assert type(CommandTarget.named("##PR111")) is PersonalChannelTarget
    assert members == {"PR111", "helper"}
    assert "##PR111" not in wired.channels.channels()
    with pytest.raises(UnregisteredThreadError):
        PersonalChannelTarget("##gone").initial_delivery(
            "PR111", None, wired.registry.snapshot(), wired.bus.require_channel)


def test_a_threads_branch_lists_its_running_runs_and_none_that_ended(wired: Comms) -> None:
    store = BackgroundRunStore.of(wired)
    owner = wired.registry.require("PR111").incarnation
    running = ShellRun.launched(store.log_directory, owner, "true", 60, cwd=wired.root)
    ended = replace(running, run_id=f"{running.run_id}-ended",
                    state=EndedState(ExitedOutcome(at=running.started_at, code=0)))
    for run in (running, ended):
        store.record(run.run_id).replace(run)

    runs = ServedCommsThreadBranchTool(thread="PR111").apply(wired, None).background_runs

    assert [run.run_id for run in runs.members()] == [running.run_id]


class ConnectorCaller(ForkCaller):
    """A connector client acting for PR111, with no transcript bridge of its own."""

    def authority(self, comms: Comms):
        return comms.registry.require("PR111")


def test_a_run_a_connector_caller_starts_moves_its_threads_activity_when_it_starts_and_ends(
    wired: Comms,
) -> None:
    """A connector client's background call has no transcript bridge reporting activity after
    it, so the run's own writes move what a thread's branch is re-read on: once when it starts,
    and again when it ends and leaves the branch."""
    before = wired.views.revision().activity
    started = CommsRunBackgroundTool(thread="PR111", command="true").apply(
        wired, ConnectorCaller("PR111"))
    after_start = wired.views.revision().activity
    for watcher in threading.enumerate():
        if watcher.name == f"background-{started.run_id}":
            watcher.join(10)  # its end writes to this test's bus, which teardown deletes

    runs = ServedCommsThreadBranchTool(thread="PR111").apply(wired, None).background_runs
    assert before != after_start != wired.views.revision().activity
    assert runs.members() == ()


def test_a_post_to_a_threads_own_channel_is_unread_there_and_its_page_reads_it(
    wired: Comms,
) -> None:
    """A personal channel has unread like any channel, though no sidebar list shows it at
    the top; painting its page marks it read through the ordinary page read."""
    worktree = Checkout(wired.root)
    wired.messaging.send("fixer", "##PR111", "for PR111 and its helpers")

    snapshot = wired.views.viewer_snapshot(worktree)
    channels, _threads = SidebarModel.derive(snapshot)
    assert snapshot.channel_unread["##PR111"].count == 1
    model = SidebarModel(lambda flush: flush())
    model.apply(snapshot, (channels, _threads))
    assert "##PR111" in channels and "##PR111" not in model.listed_channels()

    wired.views.mark_user_view_read("##PR111", worktree=worktree)
    assert wired.views.viewer_snapshot(worktree).channel_unread["##PR111"].count == 0


def test_a_threads_own_channel_tab_follows_a_rename_and_reads_nothing_once_retired(
    wired: Comms,
) -> None:
    """A ## tab is keyed by its owner's birth, as a DM tab by its peer's: a renamed owner's tab
    reads its new ##channel, and a removed owner's reads nothing instead of raising KeyError."""
    worktree = Checkout(wired.root)
    owner = wired.registry.require("PR111").incarnation
    wired.messaging.send("fixer", "##PR111", "for PR111 and its helpers")
    assert ObservedSidebar(wired.views.viewer_snapshot(worktree)).personal_unread(owner).count == 1

    wired.registry.rename("PR111", "PR112")
    renamed = ObservedSidebar(wired.views.viewer_snapshot(worktree))
    assert renamed.personal_unread(owner) == renamed.channel_unread("##PR112")
    assert renamed.personal_unread(owner).count == 1  # the post made before the rename

    wired.registry.remove("PR112")
    assert ObservedSidebar(wired.views.viewer_snapshot(worktree)).personal_unread(owner) == UnobservedUnread()


def test_a_renamed_threads_own_channel_keeps_its_history_and_its_old_address(wired: Comms) -> None:
    """The channel is the owner's, not a name's: what was posted to ##PR111 pages under
    ##PR112 after the rename, and a post to the old address lands there too."""
    wired.messaging.send("fixer", "##PR111", "before the rename")
    wired.registry.rename("PR111", "PR112")
    wired.messaging.send("fixer", "##PR111", "to the old address after it")

    page = wired.views.channel_display_page("##PR112")
    assert [message.body for message in page.messages] == [
        "before the rename", "to the old address after it"]


def test_a_retained_own_channel_target_follows_its_owners_birth(wired: Comms) -> None:
    """A ## tab keeps the owner's birth, as a DM tab keeps its peer's: it addresses the owner's
    current ##name and refuses once the owner is gone, never a successor's channel."""
    target = IncarnationPersonalChannelTarget(wired.registry.require("PR111").incarnation)
    assert target.name == "##PR111"
    assert FieldCodec.decode(CommandTarget, FieldCodec.encode(target)) == target

    wired.registry.rename("PR111", "PR112")
    assert target.selected_name(wired.registry.snapshot()) == "##PR112"

    wired.registry.remove("PR112")
    with pytest.raises(UnregisteredThreadError):
        target.selected_name(wired.registry.snapshot())
