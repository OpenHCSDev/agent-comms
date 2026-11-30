"""An owner lease is checked by the thread that holds it: Thread.owned_by and
Thread.require_owned_by, reached from a queued input's expected owner."""

from __future__ import annotations

import os
from dataclasses import replace

import pytest

from agent_comms.comms import Comms
from agent_comms.errors import RelationViolationError
from agent_comms.execution.process_identity import ProcessIdentity
from agent_comms.execution.queued_input import ExpectedInputOwner, QueuedInput
from agent_comms.projects.checkouts import Checkout
from agent_comms.registry.threads import NativeThread


@pytest.fixture
def leased(comms: Comms) -> Comms:
    comms.registry.declare(NativeThread(
        "worker", frozenset(), Checkout(comms.root),
        process_identity=ProcessIdentity.capture(os.getpid())))
    return comms


def test_a_queued_input_held_for_the_current_lease_resolves_its_owner(leased: Comms) -> None:
    snapshot = leased.registry.snapshot()
    expected = ExpectedInputOwner.from_optional(snapshot.owner_identity("worker"))

    name, owner = QueuedInput.owner_in(snapshot, "worker", expected)

    assert name == "worker"
    assert owner.owned_by(snapshot.owner_identity("worker"), snapshot.owner_identity("worker").generation,
                          ProcessIdentity.capture(os.getpid()))


def test_a_queued_input_held_for_an_earlier_lease_is_refused(leased: Comms) -> None:
    snapshot = leased.registry.snapshot()
    current = snapshot.owner_identity("worker")
    stale = replace(current, generation=current.generation - 1)

    with pytest.raises(RelationViolationError, match="Owner lease changed"):
        QueuedInput.owner_in(snapshot, "worker", ExpectedInputOwner.from_optional(stale))
    assert not snapshot.require("worker").owned_by(stale, current.generation, ProcessIdentity.capture(os.getpid()))
