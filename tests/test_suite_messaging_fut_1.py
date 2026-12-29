"""Consolidated messaging behavioral regression suite (2 modules, 8 tests)."""

from __future__ import annotations

import os
import shutil
from pathlib import Path
import pytest
from agent_comms.messaging.channel_targets import CommandTarget, ThreadTarget
from agent_comms.coordination.errors import DMPaintedBoundChanged, DMScopeChanged, TranscriptChanged
from agent_comms.execution.process_platform import ProcessIdentity
from agent_comms.messaging.message_page import PageBounds
from agent_comms.projects.checkouts import Checkout
from agent_comms.messaging.read_basis import DMSelection, EmptyTail
from agent_comms.registry.threads import NativeThread, Thread
from conftest import installed_comms
from agent_comms.messaging.channel_targets import ThreadTarget
from agent_comms.messaging.messages import NoticeRole
from agent_comms.registry.threads import NativeThread
from test_coordinated_runtime import tmp_path as private_root_fixture


# --- test_dm_scoped_ack.py ---

def _thread(root: Path, name: str) -> Thread:
    return NativeThread(name, frozenset({'talk'}), Checkout(root), process_identity=ProcessIdentity.capture(os.getpid()))


def test_dm_page_marks_covered_range_preserving_omitted_older_unread(tmp_path: Path):
    comms = installed_comms(tmp_path)
    comms.registry.declare(_thread(tmp_path, "peer"))
    viewer = comms.messaging.user_identity(Checkout(tmp_path)).name
    for index in range(50):
        comms.messaging.send("peer", viewer, f"old {index}")
    page = comms.views.dm_display_page(ThreadTarget("peer"), worktree=Checkout(tmp_path), bounds=PageBounds(limit=5))
    assert len(page.messages) == 5 and page.has_older
    assert isinstance(page.selection, DMSelection)
    comms.views.mark_page_read(page, worktree=Checkout(tmp_path))
    assert comms.bus.pending_count(viewer, CommandTarget.named("peer")) == 45
    assert [message.body for message in comms.bus.inbox(viewer, CommandTarget.named("peer")).page.messages] == [
        f"old {index}" for index in range(45)
    ]


def test_peer_delete_same_name_rebind_rejects_stale_page_without_read_ack(tmp_path: Path):
    comms = installed_comms(tmp_path)
    for name in ("peer", "other"):
        comms.registry.declare(_thread(tmp_path, name))
    viewer = comms.messaging.user_identity(Checkout(tmp_path)).name
    comms.messaging.send("other", viewer, "OTHER_UNPAINTED_1")
    comms.messaging.send("peer", viewer, "PEER_PAINTED_2")
    comms.messaging.send("other", viewer, "OTHER_UNPAINTED_3")
    comms.messaging.send("other", "#all", "OTHER_CHANNEL_4")
    comms.messaging.send("peer", viewer, "PEER_PAINTED_5")
    comms.messaging.send("other", viewer, "OTHER_UNPAINTED_6")
    page = comms.views.dm_display_page(ThreadTarget("peer"), worktree=Checkout(tmp_path))
    assert [message.body for message in page.messages] == ["PEER_PAINTED_2", "PEER_PAINTED_5"]
    assert page.newest_seq == 5 and isinstance(page.selection, DMSelection)
    comms.registry.unregister("peer")
    comms.registry.remove("peer")
    comms.threads.rename_managed_thread(comms.registry.require("other").incarnation, "peer", owner=ProcessIdentity.capture(os.getpid()))
    before = comms.bus.pending_count(viewer, CommandTarget.named("peer"))
    marker_path = tmp_path / "read_ledger.json"
    markers_before = marker_path.read_bytes() if marker_path.exists() else None
    assert before == 3
    with pytest.raises(DMScopeChanged):
        comms.views.mark_page_read(page, worktree=Checkout(tmp_path))
    markers_after = marker_path.read_bytes() if marker_path.exists() else None
    assert markers_after == markers_before
    assert comms.bus.pending_count(viewer, CommandTarget.named("peer")) == before


def test_foreign_root_wrong_peer_and_unbounded_or_bool_through_rejected(tmp_path: Path):
    first, second = installed_comms(tmp_path / "first"), installed_comms(tmp_path / "second")
    for comms in (first, second):
        for name in ("peer", "other"):
            comms.registry.declare(_thread(comms.root, name))
        viewer = comms.messaging.user_identity(Checkout(comms.root)).name
        comms.messaging.send("peer", viewer, "painted")
    page = first.views.dm_display_page(ThreadTarget("peer"), worktree=Checkout(first.root))
    assert isinstance(page.selection, DMSelection) and page.newest_seq is not None
    for comms, target, through, error in (
        (second, "peer", page.newest_seq, DMScopeChanged),
        (first, "other", page.newest_seq, DMScopeChanged),
        (first, "peer", page.newest_seq + 1, DMPaintedBoundChanged),
        (first, "peer", True, ValueError),
        (first, "peer", -1, ValueError),
    ):
        with pytest.raises(error):
            page.selection.basis.acknowledge(
                comms.bus, comms.registry, comms.root, target,
                worktree=Checkout(comms.root), through=through,
            )
    assert first.bus.pending_count(first.messaging.user_identity(Checkout(first.root)).name, CommandTarget.named("peer")) == 1


def test_painted_bound_uses_existing_transcript_refresh_error(tmp_path: Path):
    comms = installed_comms(tmp_path)
    comms.registry.declare(_thread(tmp_path, "peer"))
    viewer = comms.messaging.user_identity(Checkout(tmp_path)).name
    comms.messaging.send("peer", viewer, "painted")
    page = comms.views.dm_display_page(ThreadTarget("peer"), worktree=Checkout(tmp_path))
    with pytest.raises(TranscriptChanged):
        page.selection.basis.acknowledge(
            comms.bus, comms.registry, comms.root, "peer",
            worktree=Checkout(tmp_path), through=page.newest_seq + 1,
        )
    assert comms.bus.pending_count(viewer, CommandTarget.named("peer")) == 1


def test_root_replaced_after_fetch_rejects_mark_without_reading_new_root(tmp_path: Path):
    comms = installed_comms(tmp_path)
    comms.registry.declare(_thread(tmp_path, "peer"))
    viewer = comms.messaging.user_identity(Checkout(tmp_path)).name
    comms.messaging.send("peer", viewer, "painted in original root")
    page = comms.views.dm_display_page(ThreadTarget("peer"), worktree=Checkout(tmp_path))
    previous = tmp_path.with_name(tmp_path.name + "-previous")
    tmp_path.rename(previous)
    shutil.copytree(previous, tmp_path, symlinks=True)
    with pytest.raises(DMScopeChanged):
        comms.views.mark_page_read(page, worktree=Checkout(tmp_path))
    assert comms.bus.pending_count(viewer, CommandTarget.named("peer")) == 1


def test_independent_read_is_idempotent_and_never_retargets_page(tmp_path: Path):
    comms = installed_comms(tmp_path)
    comms.registry.declare(_thread(tmp_path, "peer"))
    viewer = comms.messaging.user_identity(Checkout(tmp_path)).name
    comms.messaging.send("peer", viewer, "painted")
    page = comms.views.dm_display_page(ThreadTarget("peer"), worktree=Checkout(tmp_path))
    comms.views.mark_user_view_read("peer", worktree=Checkout(tmp_path))
    comms.messaging.send("peer", viewer, "unpainted after explicit mark")
    comms.views.mark_page_read(page, worktree=Checkout(tmp_path))
    assert comms.bus.pending_count(viewer, CommandTarget.named("peer")) == 1


def test_empty_dm_basis_is_no_op_without_creating_read_ledger(tmp_path: Path):
    comms = installed_comms(tmp_path)
    comms.registry.declare(_thread(tmp_path, "peer"))
    page = comms.views.dm_display_page(ThreadTarget("peer"), worktree=Checkout(tmp_path))
    assert page.selection.basis.displayed.tail == EmptyTail()
    page.selection.basis.acknowledge(
        comms.bus, comms.registry, comms.root, "peer",
        worktree=Checkout(tmp_path), through=0,
    )
    assert not (tmp_path / "read_ledger.json").exists()


# --- test_ordinary_nk_delivery.py ---

tmp_path = private_root_fixture


def test_fresh_send_uses_canonical_publication_and_human_delivery_has_no_wake(tmp_path):
    comms = installed_comms(tmp_path / "wire")
    for name in ("sender", "beta"):
        comms.registry.declare(
            NativeThread(name, frozenset(), Checkout(tmp_path), process_identity=ProcessIdentity.capture(os.getpid()))
        )
    message = comms.messaging.send("sender", "beta", "ordinary send").message
    initial = comms.bus.bus.delivery(message.seq)
    assert initial.message == message
    assert initial.canonical_members == frozenset({"beta"})
    viewer = comms.messaging.user_identity(Checkout(tmp_path)).name
    reply = comms.messaging.send("sender", viewer, "human notification").message
    human = comms.bus.bus.delivery(reply.seq)
    assert isinstance(human.message.role, NoticeRole)
    assert human.recipients == ()
    assert human.decisions == ()
    assert comms.views.dm_display_page(ThreadTarget("sender"), worktree=Checkout(tmp_path)).messages[-1] == reply


