

import os
import sqlite3
from contextlib import closing
from dataclasses import replace
from pathlib import Path

import pytest

from agent_comms.comms import wire
from agent_comms.errors import RelationViolationError, UnregisteredThreadError
from agent_comms.execution.pi_counts import PiCount
from agent_comms.execution.process_identity import NoProcess
from agent_comms.execution.process_platform import ProcessIdentity
from agent_comms.execution.context_reading import ContextUsage, UnmeasuredContext
from agent_comms.execution.launch_runtime import CallingThreadUnavailable
from agent_comms.execution.native_input_owner import RegistryOwner
from agent_comms.execution.runtime_info import AgentRuntimeInfo, RuntimeInfoStore
from agent_comms.execution.runtime_observations import AgentInfo, ContextUsageObservation
from agent_comms.execution.session_file import RegistrySessionLocation
from agent_comms.messaging.messages import HandoffKind, InfoKind, Message
from agent_comms.nominal.field_codec import FieldCodec, GoalId, TurnId
from agent_comms.planning.goals import Goal
from agent_comms.projects.checkouts import Checkout
from agent_comms.registry.registration import Registration
from agent_comms.registry.registry_document import RegistryDocument
from agent_comms.registry.registry_privacy import PrivateRegistry
from agent_comms.registry.registry_tables import EditTables, TurnChange
from agent_comms.registry.shared_ledger import SharedLedger
from agent_comms.registry.thread_model import DeclaredModel
from agent_comms.registry.thread_status import (
    DeletingThreadStatus,
    HeartbeatThreadStatus,
    StoppedThreadStatus,
)
from agent_comms.registry.thread_text import (
    ForkedParent,
    GivenThreadText,
)
from agent_comms.registry.threads import NativeThread, current_thread
from agent_comms.storage.locked_store import RegistryFile
from bus_record_fixture import prepare_native_comms


@pytest.mark.skipif(os.name == "nt", reason="private POSIX ownership unavailable on Windows")
def test_native_root_checks_relative_and_absolute_ancestor_permissions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    unsafe = tmp_path / "nonsticky-writable"
    unsafe.mkdir()
    unsafe.chmod(0o777)
    monkeypatch.chdir(unsafe)
    for root in (Path("relative-wire"), unsafe / "absolute-wire"):
        candidate = wire(root)
        with pytest.raises(RelationViolationError):
            prepare_native_comms(candidate)
        assert not candidate.registry.store.rows.namespace()
    monkeypatch.chdir(tmp_path)
    safe = prepare_native_comms(wire(Path("safe-relative")))
    assert safe.registry.store.prepare_native_root().namespace == PrivateRegistry.load(safe.registry.store.path).namespace


@pytest.mark.skipif(os.name == "posix", reason="Windows private-bus fail-closed contract")
def test_native_root_rejects_unattestable_windows_ownership(tmp_path: Path) -> None:
    with pytest.raises(RelationViolationError):
        prepare_native_comms(wire(tmp_path))


class TestAgentRuntimeInfo:
    def test_context_percent_and_persistence(self, tmp_path: Path):
        info = AgentRuntimeInfo(
            thread="a", model=DeclaredModel('provider/model'), context_used=PiCount.from_wire(25), context_size=PiCount.from_wire(100), timestamp=1.0
        )
        assert info.context_reading() == ContextUsage(25, 100)
        store = RuntimeInfoStore(tmp_path / "runtime.json")
        store.observe("a", 1.0, AgentInfo(model=DeclaredModel('provider/model'), context_size=PiCount.from_wire(100)))
        store.observe("a", 1.0, ContextUsageObservation(context_used=PiCount.from_wire(25)))
        assert store.read().observations["a"] == info

    def test_unknown_context_stays_unknown(self):
        assert AgentRuntimeInfo(thread="a", context_size=PiCount.from_wire(100), timestamp=1.0).context_reading() == UnmeasuredContext()

    def test_nonpositive_context_is_unreported(self):
        info = AgentRuntimeInfo(thread="a", context_used=PiCount.from_wire(-1), timestamp=1.0)
        assert info.context_used == PiCount.from_wire(None)
        assert info.context_reading() == UnmeasuredContext()


class TestGoalRevision:
    @pytest.mark.parametrize("revision", [True, 1.0, "1", -1, 1 << 63])
    def test_rejects_noncanonical_or_exhausted_revision(self, revision):
        goal_id = GoalId.mint()
        with pytest.raises(ValueError):
            Goal(text="work", id=goal_id, published_seq=0, revision=revision)


class TestThreadDeclaration:
    @pytest.mark.parametrize("name", ["bad name!", ""])
    def test_rejects_bad_name(self, name, *, thread_registration):
        with pytest.raises(ValueError):
            NativeThread(name=name, tags=frozenset(), worktree=Checkout(Path("/wt")))

    def test_rejects_self_parent(self, *, thread_registration):
        with pytest.raises(RelationViolationError):
            NativeThread(name='a', tags=frozenset(), worktree=Checkout(Path('/wt')), parent=ForkedParent('a'))

    def test_fork_provenance(self, *, thread_registration):
        assert NativeThread(name='a', tags=frozenset(), worktree=Checkout(Path('/wt'))).is_fork is False
        fork = NativeThread(name='b', tags=frozenset(), worktree=Checkout(Path('/wt')), parent=ForkedParent('a'))
        assert fork.is_fork is True
        assert fork.parent == ForkedParent("a")


class TestMessageDeclaration:
    @pytest.mark.parametrize(("sender", "target", "body", "refusal"), [
        ("a", "a", "hello", RelationViolationError),
        ("", "b", "hello", RelationViolationError),
        ("a", "", "hello", RelationViolationError),
        ("a", "b", "", ValueError),
    ])
    def test_rejects_self_or_empty_parts(self, sender, target, body, refusal):
        with pytest.raises(refusal):
            Message(sender=sender, target=target, body=body, type=InfoKind)

    def test_id_is_identity_not_ordering(self):
        # Hash identity: two identical messages share an id, ids are not
        # monotonic in time, so delivery order must come from seq.
        a = Message(sender="a", target="b", body="x", type=InfoKind, timestamp=1.0)
        b = Message(sender="a", target="b", body="x", type=InfoKind, timestamp=1.0)
        assert a.message_id == b.message_id

    def test_wire_roundtrip(self):
        original = Message(sender="a", target="b", body="hello", type=HandoffKind, seq=7)
        assert Message.from_wire(original.to_wire()) == original


class TestRegistration:
    def test_register_and_require(self, tmp_path: Path):
        registry = Registration(RegistryFile.path_in(tmp_path))
        thread = NativeThread(name='a', tags=frozenset(), worktree=Checkout(Path('/wt')))
        registry.register(thread)
        assert registry.require("a") is not None
        assert "a" in registry

    def test_fail_closed_unknown_reference(self, tmp_path: Path):
        registry = Registration(RegistryFile.path_in(tmp_path))
        with pytest.raises(UnregisteredThreadError):
            registry.require("missing")

    def test_status_transitions(self, tmp_path: Path):
        registry = Registration(RegistryFile.path_in(tmp_path))
        registry.register(NativeThread(name='a', tags=frozenset(), worktree=Checkout(Path('/wt'))))
        assert registry.status("a") == HeartbeatThreadStatus()
        registry.unregister("a")
        assert registry.status("a") == StoppedThreadStatus()
        # Unregistering a stopped (but known) thread is idempotent.
        registry.unregister("a")
        assert registry.status("a") == StoppedThreadStatus()
        # Only unknown references fail closed.
        with pytest.raises(UnregisteredThreadError):
            registry.unregister("ghost")

    def test_owner_claim_survives_session_metadata_and_rotates_on_restart(
        self, tmp_path: Path
    ) -> None:
        registry = Registration(RegistryFile.path_in(tmp_path))
        owner = NativeThread(name='a', tags=frozenset(), worktree=Checkout(Path('/wt')), process_identity=ProcessIdentity.capture(os.getpid()))
        registry.register(owner)
        before = registry.snapshot().claim_generation("a")
        registry.register(replace(owner, session_file=RegistrySessionLocation.from_path(str(tmp_path / "session.jsonl"), tmp_path)))
        assert registry.snapshot().claim_generation("a") == before
        assert Registration(registry.store.path).snapshot().claim_generation("a") == before

        registry.register(replace(registry.require("a"), process_identity=ProcessIdentity.capture(os.getppid())))
        assert registry.snapshot().claim_generation("a") > before

    def test_owner_claim_follows_same_owner_rename(self, tmp_path: Path) -> None:
        registry = Registration(RegistryFile.path_in(tmp_path))
        registry.register(NativeThread(name='a', tags=frozenset(), worktree=Checkout(Path('/wt')), process_identity=ProcessIdentity.capture(os.getpid())))
        before = registry.snapshot().claim_generation("a")
        registry.rename("a", "renamed-a")
        snapshot = Registration(registry.store.path).snapshot()
        assert snapshot.claim_generation("renamed-a") == before
        assert snapshot.claim_generation("a") == before

    def test_rename_reclaims_own_alias_without_losing_owner_or_turn(self, tmp_path: Path) -> None:
        goal_1_goal_id = GoalId.mint()
        registry = Registration(RegistryFile.path_in(tmp_path))
        registry.register(
            NativeThread(
                name='agent-comms-ux', tags=frozenset(), worktree=Checkout(Path('/wt')),
                process_identity=ProcessIdentity.capture(os.getpid()),
                goal=Goal('Finish the goal', goal_1_goal_id, published_seq=0))
        )
        registry.register(
            NativeThread(name='child', tags=frozenset(), worktree=Checkout(Path('/wt')), parent=ForkedParent('agent-comms-ux'))
        )
        original = registry.require("agent-comms-ux")
        registry.rename("agent-comms-ux", "pr17")
        claim_scope = registry.snapshot().claim_generation("pr17")
        registry.lease_local_turn("pr17", TurnId('3de341077ab881901aed7df98057d67f'))

        assert registry.rename("pr17", "agent-comms-ux") == ("pr17", "agent-comms-ux")

        reopened = Registration(registry.store.path)
        snapshot = reopened.snapshot()
        assert snapshot.aliases == {"pr17": "agent-comms-ux"}
        assert reopened.require("pr17").name == "agent-comms-ux"
        assert reopened.require("agent-comms-ux").created_at == original.created_at
        assert reopened.require("agent-comms-ux").goal == original.goal
        assert reopened.require("child").parent == ForkedParent("agent-comms-ux")
        assert snapshot.claim_generation("agent-comms-ux") == claim_scope
        assert reopened.release_turn(reopened.require("pr17").turn_lease)[0]

    def test_other_owner_writes_do_not_invalidate_private_generation(self, tmp_path: Path):
        registry = Registration(RegistryFile.path_in(tmp_path))
        for name in ("a", "b"):
            registry.register(NativeThread(name=name, tags=frozenset(), worktree=Checkout(Path('/wt')), process_identity=ProcessIdentity.capture(os.getpid())))
        snapshot = registry.snapshot()
        owner = RegistryOwner.capture_local(snapshot, "a").thread
        claimed_generation = snapshot.owner_identity("a").generation
        registry.heartbeat("b")
        snapshot = registry.snapshot()
        other = RegistryOwner.capture_local(snapshot, "b").thread
        registry.lease_local_turn(other.name, TurnId('d9298a10d1b0735837dc4bd85dac641b'))
        snapshot = registry.snapshot()
        assert RegistryOwner.capture_local(snapshot, "a").thread == owner
        assert snapshot.owner_identity("a").generation == claimed_generation
        turn, _ = registry.lease_local_turn(owner.name, TurnId('3fd30542fe3f61b14bd4a4b2dc0b6fb3'))
        lease = turn.require_turn_lease()
        assert registry.release_turn(lease)[0]
        assert not registry.release_turn(lease)[0]

    @pytest.mark.parametrize("revocation", ["stop", "finish"])
    def test_registering_saved_turn_never_attests_a_revoked_incarnation(
        self, tmp_path: Path, revocation: str
    ) -> None:
        registry = Registration(RegistryFile.path_in(tmp_path))
        registry.register(NativeThread(name='a', tags=frozenset(), worktree=Checkout(Path('/wt')), process_identity=ProcessIdentity.capture(os.getpid())))
        snapshot = registry.snapshot()
        owner = RegistryOwner.capture_local(snapshot, "a").thread
        leased, owner_generation = registry.lease_local_turn(owner.name, TurnId('d79d3458a58877cd8e48c18ebaf4c27b'))
        snapshot = registry.snapshot()
        assert RegistryOwner.capture_local(snapshot, "a").thread == leased
        assert snapshot.owner_identity("a").generation == owner_generation
        if revocation == "stop":
            registry.unregister("a")
        else:
            assert registry.release_turn(registry.require("a").turn_lease)[0]
        registry.register(leased)
        with pytest.raises(
            RelationViolationError
        ):
            registry.live_owner_with_claim("a")
        if revocation == "stop":
            assert registry.snapshot().owner_generations["a"] > owner_generation
        else:
            assert registry.snapshot().owner_generations["a"] == owner_generation

    def test_comms_begin_turn_cannot_revive_stopped_owner(self, tmp_path: Path) -> None:
        comms = wire(tmp_path / "wire")
        comms.registry.declare(NativeThread(name='a', tags=frozenset(), worktree=Checkout(Path('/wt')), process_identity=ProcessIdentity.capture(os.getpid())))
        comms.registry.unregister("a")
        with pytest.raises(RelationViolationError):
            comms.agents.begin_turn("a", TurnId('eb1c7f738bbe6d0fd106bf4a2fe97600'))
        assert comms.registry.status("a") == StoppedThreadStatus()

    @pytest.mark.skipif(os.name == "nt", reason="private POSIX ownership unavailable on Windows")
    def test_native_guard_can_precede_first_registry_snapshot(self, tmp_path: Path) -> None:
        root = tmp_path / "private-fresh"
        root.mkdir(mode=0o700)
        comms = wire(root)
        prepare_native_comms(comms)
        reopened = wire(root)
        reopened.registry.declare(NativeThread(name='a', tags=frozenset(), worktree=Checkout(Path('/wt')), process_identity=ProcessIdentity.capture(os.getpid())))
        assert reopened.registry.snapshot().owner_identity("a").generation > 0

    @pytest.mark.skipif(os.name == "nt", reason="private POSIX ownership unavailable on Windows")
    def test_native_guard_does_not_bootstrap_stripped_owner_generation(
        self, tmp_path: Path
    ) -> None:
        root = tmp_path / "private-wire"
        root.mkdir(mode=0o700)
        comms = wire(root)
        comms.registry.declare(NativeThread(name='a', tags=frozenset(), worktree=Checkout(Path('/wt')), process_identity=ProcessIdentity.capture(os.getpid())))
        prepare_native_comms(comms)
        data = comms.registry.store.stored()
        for field in ("owners", "claims"):
            data[FieldCodec.record_key(RegistryDocument, field)]["generations"].clear()
        comms.registry.store.rewrite_stored(lambda _: data)
        with pytest.raises(RelationViolationError):
            comms.agents.begin_turn("a", TurnId('18e37571ddd8a9cd1f2b7ffa63493bb6'))
        with pytest.raises(RelationViolationError):
            comms.registry.register(NativeThread(name='a', tags=frozenset(), worktree=Checkout(Path('/wt'))))

    @pytest.mark.skipif(os.name == "nt", reason="private POSIX ownership unavailable on Windows")
    @pytest.mark.parametrize("damage", ["missing", "strip_epochs"])
    def test_private_registry_rejects_disk_downgrade_even_with_cached_revision(
        self, tmp_path: Path, damage: str
    ) -> None:

        root = tmp_path / "guarded"
        comms = wire(root)
        comms.registry.declare(NativeThread(name='a', tags=frozenset(), worktree=Checkout(Path('/wt')), process_identity=ProcessIdentity.capture(os.getpid())))
        prepare_native_comms(comms)
        # A native coordinator is retained evidence of private mode even if its namespace vanishes.
        cold = Registration(RegistryFile.path_in(root))
        assert cold.require("a").name == "a"
        if damage == "missing":
            with closing(sqlite3.connect(RegistryFile.path_in(root))) as db:
                db.execute('DELETE FROM "registry_namespace"')
                db.commit()
        else:
            source = comms.registry.store.read_revision().source
            data = comms.registry.store.stored()
            for field in ("owners", "claims"):
                data[FieldCodec.record_key(RegistryDocument, field)]["generations"].clear()
            # A writer outside the registry's edit removes required generation rows.
            comms.registry.store.rows.commit(data, source, EditTables.unchanged())
        with pytest.raises(RelationViolationError):
            cold.require("a")
        with pytest.raises(RelationViolationError):
            comms.registry.register(NativeThread(name='b', tags=frozenset(), worktree=Checkout(Path('/wt'))))

    def test_release_turn_resolves_retained_alias_only_for_exact_lease(self, tmp_path: Path):
        registry = Registration(RegistryFile.path_in(tmp_path))
        registry.register(NativeThread(name='a', tags=frozenset(), worktree=Checkout(Path('/wt')), process_identity=ProcessIdentity.capture(os.getpid())))
        registry.rename("a", "b")
        snapshot = registry.snapshot()
        owner = RegistryOwner.capture_local(snapshot, "a").thread
        assert owner.name == "b"
        leased, _ = registry.lease_local_turn(owner.name, TurnId('d79d3458a58877cd8e48c18ebaf4c27b'))
        registry.rename("b", "c")
        assert not registry.release_turn(
            replace(leased.turn_lease, turn_id=TurnId('d9298a10d1b0735837dc4bd85dac641b'))
        )[0]
        assert registry.release_turn(leased.turn_lease)[0]

    def test_deleting_thread_cannot_be_revived(self, tmp_path: Path):
        registry = Registration(RegistryFile.path_in(tmp_path))
        thread = NativeThread(name='a', tags=frozenset(), worktree=Checkout(Path('/wt')))
        registry.register(thread)
        registry.unregister("a")
        registry.begin_delete("a")
        assert registry.status("a") == DeletingThreadStatus()
        with pytest.raises(RelationViolationError):
            registry.heartbeat("a")
        with pytest.raises(RelationViolationError):
            registry.register(thread)

    def test_active_threads_excludes_stopped(self, tmp_path: Path):
        registry = Registration(RegistryFile.path_in(tmp_path))
        registry.register(NativeThread(name='a', tags=frozenset(), worktree=Checkout(Path('/wt'))))
        registry.register(NativeThread(name='b', tags=frozenset(), worktree=Checkout(Path('/wt'))))
        registry.unregister("a")
        assert set(registry.active_threads()) == {"b"}
        assert set(registry.all_threads()) == {"a", "b"}

    def test_remove_drops_declaration_entirely(self, tmp_path: Path):
        registry = Registration(RegistryFile.path_in(tmp_path))
        registry.register(NativeThread(name='a', tags=frozenset(), worktree=Checkout(Path('/wt'))))
        registry.remove("a")
        assert "a" not in registry
        with pytest.raises(UnregisteredThreadError):
            registry.require("a")
        # remove is not idempotent: unknown references fail closed.
        with pytest.raises(UnregisteredThreadError):
            registry.remove("a")

    def test_persistence_roundtrip(self, tmp_path: Path):
        path = RegistryFile.path_in(tmp_path)
        registry = Registration(path)
        registry.register(
            NativeThread(name='a', tags=frozenset({'x', 'y'}), worktree=Checkout(Path('/wt')), parent=ForkedParent('p'), task=GivenThreadText('t'), process_identity=ProcessIdentity.capture(os.getpid()))
        )
        thread = Registration(path).require("a")
        assert thread.parent == ForkedParent("p") and thread.task == GivenThreadText("t") and thread.process_identity == ProcessIdentity.capture(os.getpid())
        assert thread.tags == frozenset({"x", "y"})
        registry.unregister("a")
        reloaded = Registration(path)
        assert reloaded.require("a").process_identity == NoProcess()
        assert reloaded.status("a") == StoppedThreadStatus()

    def test_peers_excludes_self(self, tmp_path: Path):
        registry = Registration(RegistryFile.path_in(tmp_path))
        for name in ("a", "b", "c"):
            registry.register(NativeThread(name=name, tags=frozenset(), worktree=Checkout(Path('/wt'))))
        assert set(registry.peers("b")) == {"a", "c"}


class TestSharedLedger:
    def test_rejects_non_string_keys(self, tmp_path: Path):
        ledger = SharedLedger(tmp_path / "ledger.json")
        with pytest.raises(ValueError):
            ledger.merge({1: "x"}, author="x")

    def test_persistence_roundtrip(self, tmp_path: Path):
        path = tmp_path / "ledger.json"
        SharedLedger(path).merge({"k": "v"}, author="x")
        assert FieldCodec.encode(SharedLedger(path).read())["k"] == "v"

    def test_records_author(self, tmp_path: Path):
        ledger = SharedLedger(tmp_path / "ledger.json")
        ledger.merge({}, author="me")
        assert FieldCodec.encode(ledger.read())["last_updated_by"] == "me"


class TestCurrentThread:
    def test_fail_closed_without_env(self, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.delenv("AGENT_COMMS_THREAD", raising=False)
        with pytest.raises(CallingThreadUnavailable):
            current_thread(None)

    def test_owner_launch_environment_declares_the_same_thread(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ):
        registry = wire(tmp_path).registry
        launched = NativeThread(
            "worker", frozenset({"a", "b"}), Checkout(tmp_path / "project"), parent=ForkedParent("colleague"), task=GivenThreadText("Ship it")
        )
        for name, value in launched.launch().apply(dict(os.environ)).items():
            monkeypatch.setenv(name, value)
        thread = current_thread(registry)
        assert (thread.name, thread.tags, thread.worktree, thread.parent, thread.task) == (
            "worker", frozenset({"a", "b"}), Checkout(tmp_path / "project"), ForkedParent("colleague"), GivenThreadText("Ship it")
        )


def test_an_edit_that_removes_a_thread_retires_its_turn_row(tmp_path: Path) -> None:
    """A turn row exists exactly while its thread's row names it: removing the thread retires
    the turn in the same commit, and a thread that never leased leaves nothing to retire."""

    registry = Registration(RegistryFile.path_in(tmp_path))
    for name in ("a", "b"):
        registry.register(NativeThread(name=name, tags=frozenset(), worktree=Checkout(Path("/wt")),
                                       process_identity=ProcessIdentity.capture(os.getpid())))
    leased, _ = registry.lease_local_turn("a", TurnId("d79d3458a58877cd8e48c18ebaf4c27b"))
    original = registry.store.read()
    removed = original.copy()
    del removed.threads["a"]
    del removed.threads["b"]
    assert TurnChange().leaving(original, removed).retired == (leased.turn_identity,)
    assert TurnChange().leaving(original, original.copy()) == TurnChange()


def test_turn_retirement_preserves_renames_and_orders_removed_identities(tmp_path: Path, monkeypatch) -> None:
    from agent_comms.registry.registry_document import ThreadRows

    registry = Registration(RegistryFile.path_in(tmp_path))
    leased = []
    for name, turn in (("a", "d79d3458a58877cd8e48c18ebaf4c27b"),
                       ("b", "d79d3458a58877cd8e48c18ebaf4c27c")):
        registry.register(NativeThread(name, frozenset(), Checkout(tmp_path),
                                       process_identity=ProcessIdentity.capture(os.getpid())))
        thread, _ = registry.lease_local_turn(name, TurnId(turn))
        leased.append(thread)
    original = registry.store.read()
    registry.rename("a", "renamed")
    assert TurnChange().leaving(original, registry.store.read()) == TurnChange()
    registry.remove("renamed")
    registry.remove("b")
    replacement = registry.declare(NativeThread("b", frozenset(), Checkout(tmp_path)))
    current = registry.store.read()
    assert replacement.created_at != leased[1].created_at

    def no_complete_walk(_rows):
        raise AssertionError("retiring changed turns enumerated every declaration")

    monkeypatch.setattr(ThreadRows, "__iter__", no_complete_walk)
    assert TurnChange().leaving(original, current).retired == tuple(
        thread.turn_identity for thread in leased
    )
