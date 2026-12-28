"""Default-OFF public ACP operator preplan; selected file bytes are not model tools."""

from __future__ import annotations

import asyncio
import json
import os
import signal
import subprocess
import sys
from pathlib import Path

import pytest

from agent_comms.execution.acp import CommsAgent
from agent_comms.comms import wire
from agent_comms.coordination.assignment_states import TriagePendingAssignment
from agent_comms.coordination.cohort import sealed_cohort_assignments
from agent_comms.coordination.cohort_foreground import AcceptsDeliveries
from agent_comms.coordination.coordinator import Coordination
from agent_comms.execution.acp_extension import (
    SelectedWriteAcceptedUpdate,
    SelectedWriteRequest,
    decode_updates,
    encode_request,
)
from agent_comms.execution.process_platform import ProcessIdentity
from agent_comms.execution.launch_root import LaunchRoot
from agent_comms.execution.native_runtime_input import NativeRuntimeInput
from agent_comms.messaging.bus_tables import ClaimOperations
from agent_comms.messaging.envelope_claim_transitions import UnclaimedResource
from agent_comms.projects.checkouts import Checkout
from agent_comms.registry.thread_model import DeclaredModel
from agent_comms.registry.threads import NativeThread
from bus_record_fixture import prepare_native_comms
from conftest import responder
from native_backend_fixture import native_backend_fixture

pytestmark = pytest.mark.skipif(
    sys.platform != "linux" or Path("/var").is_symlink() or Path("/var/tmp").is_symlink(),
    reason="selected private root requires a physical POSIX /var/tmp",
)


@pytest.mark.asyncio
async def test_second_pid_public_acp_owner_ipc_preplan(tmp_path, native_runtime_package):
    async with native_backend_fixture(tmp_path, package=native_runtime_package) as native:
        base = tmp_path
        root, work = native.root, native.project
        resource = work / "module.py"
        resource.write_bytes(b"before\n")
        comms = prepare_native_comms(wire(root))
        sender_pid = os.getpid()
        comms.registry.declare(
            NativeThread('sender', frozenset(), Checkout(work), process_identity=ProcessIdentity.capture(sender_pid), created_at=61001.0)
        )
        alpha = comms.registry.declare(
            NativeThread('alpha', frozenset({'team'}), Checkout(work), process_identity=ProcessIdentity.capture(sender_pid), created_at=61002.0, model=DeclaredModel('response-local/fixture'))
        )
        root_id = comms.owners.require_private_launch().wire_root_id
        with Coordination(str(root / "coordination.sqlite3")) as store:
            store.participants.register(
                alpha.incarnation.lookup, committed=True
            )
        env = dict(os.environ)
        source_root = Path(__file__).resolve().parents[1]
        env["PYTHONPATH"] = f"{source_root / 'src'}:{source_root / 'tests'}"
        env.update(
            AGENT_COMMS_THREAD="beta",
            PYTHONDONTWRITEBYTECODE="1",
        )
        env.pop("PI_PROMPT", None)
        child = Path(__file__).with_name("selected_write_owner_child.py")
        stderr_path = base / "worker-stderr.log"
        stderr_file = stderr_path.open("w")
        process = subprocess.Popen(
            [sys.executable, "-u", str(child), str(base), *LaunchRoot.from_path(root).arguments()],
            env=env,
            cwd=work,
            text=True,
            stdout=subprocess.PIPE,
            stderr=stderr_file,
            start_new_session=True,
        )
        attached = None
        try:
            assert process.pid != sender_pid
            beta = comms.registry.declare(
                NativeThread('beta', frozenset({'team'}), Checkout(work), process_identity=ProcessIdentity.capture(process.pid), created_at=61003.0, model=DeclaredModel('response-local/fixture'))
            )
            with Coordination(str(root / "coordination.sqlite3")) as store:
                store.participants.register(
                    beta.incarnation.lookup, committed=True
                )
            (base / "registered").touch()

            async def event(expected: str) -> dict:
                try:
                    async with asyncio.timeout(20):
                        while True:
                            line = await asyncio.to_thread(process.stdout.readline)
                            if not line:
                                await asyncio.to_thread(process.wait, timeout=3)
                                raise AssertionError(
                                    f"worker EOF {process.returncode}: {stderr_path.read_text()[-1600:]}"
                                )
                            row = json.loads(line)
                            if row["event"] == expected:
                                return row
                except TimeoutError as error:
                    raise AssertionError(
                        f"worker did not report {expected}: {stderr_path.read_text()[-1600:]}"
                    ) from error

            assert (await event("ready"))["pid"] == process.pid
            attached = CommsAgent(comms, auto_wake=False)
            await attached.load_session(str(work), "beta")
            message = comms.messaging.send("sender", "#team", "@beta inspect module.py").message
            bus = responder(root, comms.registry)
            with Coordination(str(root / "coordination.sqlite3")) as store:
                await AcceptsDeliveries(
                    bus=bus, root_id=root_id, thread_name="beta"
                ).accepted(store.session.path)
                alpha_before = sealed_cohort_assignments(store, alpha.incarnation.lookup)
                assert len(alpha_before) == 1
                assert alpha_before[0].lifecycle == TriagePendingAssignment()
            options = encode_request(
                SelectedWriteRequest(
                    source_seq=message.seq, source_message_id=message.message_id,
                    resource=str(resource), contents="after second pid\n",
                )
            )
            response = await attached.prompt("beta", [], field_meta=options)
            (acknowledgement,) = decode_updates(response.field_meta)
            assert isinstance(acknowledgement, SelectedWriteAcceptedUpdate)
            assert resource.read_bytes() == b"before\n"
            (base / "dispatch").touch()
            result = await event("terminal")
            assert result["pid"] == process.pid and result["woke"] is True
            assert native.provider.posts == 1 and resource.read_bytes() == b"after second pid\n"
            with wire(root).bus.bus.reading() as source:
                with source.observing() as db:
                    assert ClaimOperations.exists(
                        db, where="{operation_id} = ?", parameters=(acknowledgement.operation_id,)
                    )
                assert source.resource_owner(str(resource)) == UnclaimedResource()
            rows = list((root / "selected-write-plans").glob("*.json"))
            assert len(rows) == 1 and json.loads(rows[0].read_text())["status"] == "applied"
            assert attached._selected_write_controllers == {}
            with Coordination(str(root / "coordination.sqlite3")) as store:
                selected = sealed_cohort_assignments(
                    store, beta.incarnation.lookup
                )
                assert len(selected) == 1 and selected[0].lifecycle.declared_name == "completed"
                assert (
                    store.session._connection.execute(
                        f"SELECT COUNT(*) FROM {NativeRuntimeInput.declared_name}"
                    ).fetchone()[0]
                    == 1
                )
                assert sealed_cohort_assignments(store, alpha.incarnation.lookup) == alpha_before
        finally:
            if attached is not None:
                await attached.shutdown()
            if process.poll() is None:
                process.send_signal(signal.SIGTERM)  # fixture process only
            try:
                process.communicate(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()  # fixture process only
                process.communicate(timeout=5)
            stderr_file.close()
