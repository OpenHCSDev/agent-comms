"""Current registration declarations, incarnation and saved relationship ownership."""
import os
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Annotated

import pytest

from agent_comms.comms import wire
from agent_comms.coordination.errors import StaleFence
from agent_comms.coordination.response import LiveResponseOwner
from agent_comms.execution.process_identity import ProcessIdentity
from agent_comms.execution.pi_vocabulary import HighThinkingLevel
from agent_comms.execution.session_file import RegistrySessionLocation
from agent_comms.execution.turn_lease import NoTurnLease
from agent_comms.nominal import field_codec
from agent_comms.nominal.field_codec import TurnId
from agent_comms.nominal.registration_inheritance import PredicateInheritance
from agent_comms.projects.checkouts import Checkout
from agent_comms.registry.thread_model import DeclaredModel
from agent_comms.registry.thread_text import GivenThreadText
from agent_comms.registry.threads import NativeThread, PreviousThreadRegistration, Thread


def test_unchanged_registration_retains_creation_allocation():
    incoming = NativeThread('fresh', frozenset(), Checkout(Path('/wt')))
    assert incoming.for_registration("fresh", PreviousThreadRegistration.from_optional(None)) is incoming
    renamed = incoming.for_claim("allocated")
    assert renamed.created_at is incoming.created_at
    assert renamed.created_at.distinct_from({incoming.created_at}) > incoming.created_at


def test_declared_new_inheritance_case_needs_no_registration_consumer_edit(thread_registration):
    class InheritUnsetCount(PredicateInheritance):
        @staticmethod
        def inherits(incoming: object) -> bool:
            return incoming == -1

    @dataclass(frozen=True, slots=True)
    class CountedThread(Thread):
        count: Annotated[int, field_codec.RegistrationPolicy(InheritUnsetCount)] = -1

    previous = CountedThread('owner', frozenset(), '/wt', created_at=42.0, count=9,
                             storage_roots=thread_registration.storage_rule.initial_roots('owner'))
    omitted = replace(previous, count=-1)
    assert omitted.for_registration("owner", PreviousThreadRegistration.from_optional(previous)) == previous
    explicit = replace(previous, count=0)
    assert explicit.for_registration("owner", PreviousThreadRegistration.from_optional(previous)) is explicit


def test_registry_redeclaration_inherits_metadata_but_respects_explicit_values(tmp_path):
    comms = wire(tmp_path)
    initial = NativeThread(
        "owner",
        frozenset({"team"}),
        Checkout(Path('/old')),
        session_file=RegistrySessionLocation.from_path(str(tmp_path / "session.jsonl"), comms.root),
        model=DeclaredModel('provider/model'),
        thinking_level=HighThinkingLevel,
        auto_title_pending=True,
        title=GivenThreadText("retained"))
    initial = replace(initial, worktree=Checkout(tmp_path))
    initial = comms.registry.declare(initial)
    comms.registry.declare(NativeThread('owner', frozenset(), Checkout(tmp_path)))
    restored = comms.registry.require("owner")
    assert restored == initial
    assert restored.incarnation == initial.incarnation
    updated = replace(restored, tags=frozenset({"new"}), title=GivenThreadText(""), auto_title_pending=False)
    comms.registry.declare(updated)
    current = comms.registry.require("owner")
    assert current.tags == frozenset({"new"}) and current.title == GivenThreadText("")
    assert current.auto_title_pending  # Existing pending ownership is retained, not reset.
    assert current.incarnation == initial.incarnation
    assert current.channel_scope_generation == restored.channel_scope_generation + 1


def test_operational_alias_redeclaration_returns_preserved_current_owner(tmp_path):
    comms = wire(tmp_path)
    first = comms.registry.declare(NativeThread('before', frozenset({'team'}), Checkout(tmp_path)))
    comms.registry.rename("before", "after")
    returned = comms.registry.declare(NativeThread('before', frozenset(), Checkout(tmp_path), title=GivenThreadText('new')))
    assert returned == comms.registry.require("after")
    assert returned.incarnation.created_at == first.created_at
    assert returned.name == "after" and returned.tags == first.tags
    assert returned.title == GivenThreadText("new")


def test_project_round_trip_excludes_current_project_from_history(tmp_path):
    first, second = tmp_path / 'a', tmp_path / 'b'
    first.mkdir()
    second.mkdir()
    comms = wire(tmp_path / 'wire')
    original = comms.registry.declare(NativeThread('owner', frozenset(), Checkout(first)))
    comms.threads.set_project(original.incarnation, str(second))
    comms.threads.set_project(original.incarnation, str(first))
    current = comms.registry.require('owner')
    assert current.worktree == Checkout(first)
    assert current.earlier_projects == (Checkout(second),)


def test_project_change_retains_executing_source_but_refuses_another_input(tmp_path):
    old, new = tmp_path / 'old', tmp_path / 'new'
    old.mkdir()
    new.mkdir()
    comms = wire(tmp_path / 'wire')
    comms.registry.declare(NativeThread('owner', frozenset(), Checkout(old), process_identity=ProcessIdentity.capture(os.getpid())))
    original = comms.agents.begin_turn('owner', TurnId('ab87f599dc0a50a56b7c65de71c39426'))
    try:
        comms.threads.set_project(original.thread.incarnation, str(new))
        with pytest.raises(StaleFence):
            original.require_snapshot(comms.registry.snapshot(), 'New input refused')
        saved = str(old / 'native.jsonl')
        observed = comms.registry.attach_native_session(original, saved)
        current = comms.registry.require('owner')
        assert current.worktree == Checkout(new) and current.earlier_projects == (Checkout(old),)
        assert current.session_file == observed.thread.session_file == RegistrySessionLocation.from_path(saved, comms.root)
        assert observed.thread.worktree == Checkout(old)
        assert observed.turn_lease == original.turn_lease == current.turn_lease
        # Later native observations use the same source and preserve old -> new.
        observed = comms.registry.attach_native_session(observed, saved)
        assert observed.thread.worktree == Checkout(old)
        with pytest.raises(StaleFence):
            observed.require_snapshot(comms.registry.snapshot(), 'New input refused')
        LiveResponseOwner(thread=observed.thread,
            claimed_generation=original.claimed_generation).require_snapshot(
                comms.registry.snapshot(), 'Original reply publication')
    finally:
        assert comms.agents.finish_turn(original.turn_lease)
    assert comms.registry.require('owner').turn_lease == NoTurnLease()


def test_source_publication_refuses_unrecorded_project_replacement(tmp_path):
    comms = wire(tmp_path)
    comms.registry.declare(NativeThread('owner', frozenset(), Checkout(tmp_path / 'old'), process_identity=ProcessIdentity.capture(os.getpid())))
    original = comms.agents.begin_turn('owner', TurnId('ab87f599dc0a50a56b7c65de71c39426'))
    current = comms.registry.require('owner')
    comms.registry.register(replace(current, worktree=Checkout(tmp_path / 'other')))
    before = comms.registry.store.path.read_bytes()
    with pytest.raises(StaleFence):
        comms.registry.attach_native_session(original, str(tmp_path / 'native.jsonl'))
    assert comms.registry.store.path.read_bytes() == before
    assert comms.agents.finish_turn(original.turn_lease)
