from agent_comms.transport.tool_invocation import invoke_tool

"""Presence behavior across persisted lifecycle changes and current UI consumers."""

import json
import os
import subprocess
import sys
import time
from dataclasses import replace

import pytest

from agent_comms.cli_verbs.tools import ToolsCliCommand
from agent_comms.comms import wire
from agent_comms.coordination.errors import StaleRevision
from agent_comms.errors import RelationViolationError, UnregisteredThreadError
from agent_comms.execution.pi_vocabulary import ServiceTier
from agent_comms.execution.process_identity import NoProcess
from agent_comms.execution.process_platform import ProcessIdentity
from agent_comms.execution.session_file import RegistrySessionLocation
from python_introspect.nominal.field_codec import FieldCodec
from agent_comms.projects.checkouts import Checkout
from agent_comms.registry.activity import Activity, ActivityState
from agent_comms.registry.registration import Registration
from agent_comms.registry.roster_visibility import DEFAULT_ROSTER, RosterVisibility
from agent_comms.registry.thread_model import DeclaredModel
from agent_comms.registry.thread_presentation import SessionDisconnected
from agent_comms.registry.thread_status import (
    ArchivedThreadStatus,
    ConnectedThreadStatus,
    DeletingThreadStatus,
    HeartbeatThreadStatus,
    IdleThreadStatus,
    NoBridgeThreadStatus,
    PausedBridgeThreadStatus,
    ProcessThreadStatus,
    RunningThreadStatus,
    StoppedThreadStatus,
    ThreadStatus,
)
from agent_comms.registry.thread_text import GivenThreadText
from agent_comms.registry.thread_views import CountedRead, ThreadView
from agent_comms.registry.threads import NativeThread, OwnerLifecycleControl
from agent_comms.storage.locked_store import RegistryFile
from agent_comms.transport.request import ToolRequest
from agent_comms.transport.served_tools.served import (
    ServedCommsStartTool as CommsStartTool,
)
from agent_comms.transport.tool_caller import ThreadCaller
from agent_comms.ui_model.status import ThreadStatusModel
from conftest import installed_comms


def test_captured_owner_presentation_survives_exit_until_fresh_acquisition(tmp_path):
    comms = wire(tmp_path)
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        thread = NativeThread('owner', frozenset(), Checkout(tmp_path), process_identity=ProcessIdentity.capture(child.pid))
        comms.registry.register(thread, RunningThreadStatus())
        view, = comms.views.thread_views()
        displayed = view.presentation
        # Cross the same original codec boundary used by worker-prepared views.
        transferred = FieldCodec.decode(ThreadView, FieldCodec.encode(view))
        child.terminate()
        child.wait(timeout=5)
        assert not thread.process_alive
        assert view.presentation == displayed
        assert transferred.presentation == displayed
        fresh, = comms.views.thread_views()
        assert fresh.status == StoppedThreadStatus()
        assert fresh.presentation.summary == "Stopped"
        assert not fresh.presentation.status.is_working()
    finally:
        if child.poll() is None:
            child.terminate()
        child.wait(timeout=5)


@pytest.mark.parametrize("status", [member() for member in ThreadStatus.members_with(ThreadStatus)])
@pytest.mark.parametrize("age", [0.0, HeartbeatThreadStatus.max_age + 1])
def test_saved_presence_roundtrip_and_wire_views_preserve_data(tmp_path, status, age):
    comms = installed_comms(tmp_path)
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        thread = NativeThread('owner', frozenset({'team'}), Checkout(tmp_path), process_identity=ProcessIdentity.capture(child.pid), title=GivenThreadText('Retained title'), session_file=RegistrySessionLocation.from_path('/retained/session.jsonl', comms.root), created_at=12.5)
        comms.registry.register(thread, status)
        with comms.registry.store.editing() as edit:
            edit.document.last_seen[thread.name] = time.time() - age
            edit.commit()
        before = comms.registry.snapshot()
        saved = comms.registry.store.rows.mark()
        raw = comms.registry.store.stored()
        assert FieldCodec.decode(ThreadStatus, raw["statuses"]["owner"]) == status.declaration()
        assert raw["threads"]["owner"]["created_at"] == 12.5
        reopened = Registration(comms.registry.store.path)
        assert reopened.snapshot() == before
        expected = status.declaration().registered(thread, before.seen_at(thread.name))
        assert reopened.status("owner") == expected
        assert FieldCodec.decode(ThreadStatus, FieldCodec.encode(status)) == status
        assert comms.views.thread_detail("owner", CountedRead()).to_wire()["status"] == expected.declared_name
        listed = {row.thread.name: row.status.declared_name for row in comms.views.list_threads()}
        assert listed == ({"owner": expected.declared_name}
                          if expected.in_view(DEFAULT_ROSTER) else {})
        activity = Activity("owner", ActivityState.WORKING, "stale or current activity")
        comms.agents.activity.emit(activity)
        visible = comms.views.thread_views()
        individual = comms.views.thread_presentations(("owner",)).read("owner")
        if visible:
            # Opening the individual acquires a transcript reader; the roster owns
            # none. Its original identity must bind this owner, while presentation
            # of the common lifecycle/readiness is identical.
            assert individual.read_identity.thread.incarnation == thread.incarnation
            assert individual.same_status(visible[0].presentation)
        else:
            if expected.in_view(RosterVisibility(archived=True)):
                assert individual.require("owner") is individual
            else:
                with pytest.raises(UnregisteredThreadError):
                    individual.require("owner")
        with pytest.raises(UnregisteredThreadError):
            comms.views.thread_presentations(("missing",)).require("missing")
        child.kill()
        child.wait(timeout=5)
        expected = status.declaration().registered(thread, before.seen_at(thread.name))
        assert reopened.status("owner") == expected
        assert comms.agents.is_live(thread.incarnation, reopened.snapshot()) == bool(expected.running_items(True))
        assert comms.registry.store.rows.mark() == saved
    finally:
        child.kill()
        child.wait(timeout=5)


@pytest.mark.parametrize("status", [RunningThreadStatus(), IdleThreadStatus()])
def test_live_owner_cannot_be_deleted_and_heartbeat_keeps_both_counters(tmp_path, status):
    registry = Registration(RegistryFile.path_in(tmp_path))
    registry.register(
        NativeThread('owner', frozenset(), Checkout(tmp_path), process_identity=ProcessIdentity.capture(os.getpid())),
        status,
    )
    before = registry.snapshot()
    saved = registry.store.path.read_bytes()
    with pytest.raises(RelationViolationError):
        registry.begin_delete("owner")
    assert registry.store.path.read_bytes() == saved
    registry.heartbeat("owner")
    assert registry.snapshot().owner_generations == before.owner_generations
    assert registry.snapshot().claim_generation('owner') == before.claim_generation('owner')
    assert registry.status("owner").running_items(True)


@pytest.mark.parametrize("status", [StoppedThreadStatus(), ArchivedThreadStatus()])
def test_reactivation_rotates_owner_and_claim_without_rebinding_history(tmp_path, status):
    registry = Registration(RegistryFile.path_in(tmp_path))
    registry.register(
        NativeThread('owner', frozenset(), Checkout(tmp_path), process_identity=ProcessIdentity.capture(os.getpid())),
        status,
    )
    before = registry.snapshot()
    registry.heartbeat("owner")
    after = registry.snapshot()
    assert after.threads["owner"].incarnation == before.threads["owner"].incarnation
    assert after.owner_generations["owner"] > before.owner_generations["owner"]
    assert after.claim_generation("owner") > before.claim_generation("owner")
    assert not after.threads["owner"].executing


def test_delete_fence_rejects_metadata_and_presence_without_erasing_data(tmp_path):
    registry = Registration(RegistryFile.path_in(tmp_path))
    registry.register(NativeThread('owner', frozenset(), Checkout(tmp_path)), StoppedThreadStatus())
    registry.begin_delete("owner")
    before = registry.store.path.read_bytes()
    with pytest.raises(RelationViolationError):
        registry.heartbeat("owner")
    with pytest.raises(RelationViolationError):
        registry.register(replace(registry.require("owner"), title=GivenThreadText("late metadata")))
    assert registry.store.path.read_bytes() == before
    assert registry.status("owner") == DeletingThreadStatus()


@pytest.mark.parametrize("status", [StoppedThreadStatus(), ArchivedThreadStatus()])
def test_inactive_owner_survives_a_refused_viewer(tmp_path, status):

    comms = wire(tmp_path)
    comms.registry.register(NativeThread('owner', frozenset(), Checkout(tmp_path)), status)
    view = comms.views.thread_presentations(('owner',)).views['owner']
    transferred = FieldCodec.decode(ThreadView, FieldCodec.encode(view)).presentation
    row = ThreadStatusModel.known('owner', transferred)
    assert row.disconnected(SessionDisconnected('Request failed')) is row
    assert row.presentation.summary == status.declared_name.title()
    assert transferred.status.without_work() is transferred.status


@pytest.mark.parametrize("status,listed,rename", [
    (RunningThreadStatus(), True, True),
    (IdleThreadStatus(), True, False),
    (ProcessThreadStatus(), True, False),
    (HeartbeatThreadStatus(), True, True),
    (ConnectedThreadStatus(), True, True),
    (PausedBridgeThreadStatus(), True, True),
    (NoBridgeThreadStatus(), True, True),
    (StoppedThreadStatus(), False, False),
    (ArchivedThreadStatus(), False, False),
    (DeletingThreadStatus(), False, False),
])
def test_presence_owns_roster_membership_and_self_rename(status, listed, rename):
    assert status.in_view(RosterVisibility(stopped=False)) == listed
    if rename:
        status.require_self_rename()
    else:
        with pytest.raises(RelationViolationError, match="Only a running thread"):
            status.require_self_rename()


@pytest.mark.parametrize("status", [RunningThreadStatus(), IdleThreadStatus()])
def test_tier_only_tool_changes_next_catalog_without_changing_active_request(tmp_path, status):

    comms = wire(tmp_path)
    comms.registry.declare(NativeThread("colleague", frozenset(), Checkout(tmp_path)))
    comms.registry.register(NativeThread(
        "subject", frozenset(), Checkout(tmp_path),
        process_identity=ProcessIdentity.capture(os.getpid()),
        model=DeclaredModel("openai/test"), service_tier=ServiceTier.PRIORITY), RunningThreadStatus())
    # Only a running thread renames; the tier change is then asked of the given status.
    comms.registry.rename("subject", "renamed")
    comms.registry.register(comms.registry.require("renamed"), status)
    original = comms.registry.require("renamed")
    active_request = ToolsCliCommand(name=ThreadCaller("renamed")).apply(comms)

    result = invoke_tool(comms, "comms_model", {
        "owner": FieldCodec.encode(comms.threads.connection(original.name).owner),
        "thread": "subject", "service_tier": "standard",
    }, caller=ThreadCaller("colleague"))

    updated = comms.registry.require("renamed")
    next_request = ToolsCliCommand(name=ThreadCaller("renamed")).apply(comms)
    assert result["service_tier"] == "standard"
    assert updated.service_tier is ServiceTier.STANDARD
    assert updated.model == original.model
    assert updated.thinking_level == original.thinking_level
    assert updated.process_identity == original.process_identity
    assert updated.turn_record == original.turn_record
    assert active_request.service_tier is ServiceTier.PRIORITY
    assert next_request.service_tier is ServiceTier.STANDARD


def test_roster_and_controls_keep_archived_threads_dormant():

    archived = ArchivedThreadStatus()
    assert archived.restored() == archived
    for command in ToolRequest.members_with(OwnerLifecycleControl):
        assert not command.available_for(archived, process=ProcessIdentity(123, 1))
    stopped = StoppedThreadStatus()
    assert CommsStartTool.available_for(stopped, process=ProcessIdentity(123, 1))
    for live in (RunningThreadStatus(), IdleThreadStatus()):
        assert live.restored() == stopped
        assert not CommsStartTool.available_for(live, process=ProcessIdentity(123, 1))
        assert CommsStartTool.available_for(live, process=NoProcess())


def test_batch_source_rename_keeps_the_original_registry_fence(comms):

    comms.registry.register(
        NativeThread('alpha', frozenset(), Checkout(comms.root), process_identity=ProcessIdentity.capture(os.getpid())),
        RunningThreadStatus(),
    )
    batch = comms.views.thread_presentations(("alpha",))
    comms.registry.rename("alpha", "renamed")
    with pytest.raises(StaleRevision):
        batch.read("alpha")
    current = comms.views.thread_presentations(("alpha",))
    assert set(current.views) == {"renamed"}
    assert current.require("alpha").read_identity.thread.incarnation == comms.registry.require("renamed").incarnation
