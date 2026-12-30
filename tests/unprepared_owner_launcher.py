"""Start one owner from a checkout copy that holds no prepared native package.

Run with that copy's ``src`` first on the import path: the launcher and the worker it
starts both derive their native resources from the copy, so the worker's launch fails
because the package is really missing.
"""

from __future__ import annotations

import sys
from contextlib import suppress
from pathlib import Path

from agent_comms.comms import wire
from agent_comms.execution.root_host_store import RecordedRootHost, RootHostStore
from agent_comms.projects.checkouts import Checkout
from agent_comms.registry.threads import NativeThread
from agent_comms.transport.owner_connection import OwnerReplyLostError


def main(root: Path, name: str) -> None:
    launched_pids: list[int] = []
    original_update = RootHostStore.update

    def capture_update(self: RootHostStore, transform):
        result = original_update(self, transform)
        host = self.read().host
        if isinstance(host, RecordedRootHost):
            launched_pids.append(host.process.pid)
        return result

    RootHostStore.update = capture_update  # type: ignore[method-assign]
    comms = wire(root)
    comms.registry.declare(NativeThread(name, frozenset(), Checkout(root)))
    # The worker dies on the invalid launch, taking the start's reply with it;
    # _stop_half_started (bbacc64c25) then retires the failed reservation.
    with suppress(OwnerReplyLostError):
        comms.owners.start_many((name,))
    print(launched_pids[-1])


if __name__ == "__main__":
    main(Path(sys.argv[1]), sys.argv[2])
