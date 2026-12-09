"""A saved native owner answers a fresh DM through its bus-owned proof resource."""
import asyncio
import json
import signal
from contextlib import AsyncExitStack, suppress
from dataclasses import replace
from pathlib import Path

import pytest

import agent_comms.installer.native_package as native_package
from agent_comms.execution.backend import NativeSession
from agent_comms.execution.child_process import Platform
from agent_comms.execution.native_arguments import NativeInputProofArgument
from agent_comms.execution.native_input_proof import NativeContextJournal
from agent_comms.execution.native_transcript import NativeTranscript
from agent_comms.execution.pi_payloads import UserMessage
from agent_comms.execution.turn_inbox import (
    ClearQueuedInputs,
    InputContent,
    InputRequest,
    SteerInputPolicy,
    TurnInbox,
)
from agent_comms.execution.turn_failure import QueuedInputMissing
from agent_comms.execution.turn_watchdog import ModelWait
from agent_comms.installer.native_package import VerifiedNativePackage
from agent_comms.nominal.field_codec import InputId
from agent_comms.projects.checkouts import Checkout
from agent_comms.storage.locked_store import RegistryFile
from agent_comms.storage.store_files import RegistryLocking
from bus_history import read_history
from delivery_owner_fixture import reply_turn_finished
from native_backend_fixture import native_backend_fixture, wait_for
from native_package_acquisition_fixture import PackageTrace
from native_proof_cases import read_context_proof


async def test_saved_owner_dm_replies_and_core_reads_exact_native_proof(tmp_path, native_runtime_package):
    async with native_backend_fixture(tmp_path, package=native_runtime_package) as native:
        await native.author_history()
        trace = PackageTrace(native_package.package_tree_digest.__code__)
        async with AsyncExitStack() as lifetime:
            lifetime.enter_context(trace.active())
            agent, session = await lifetime.enter_async_context(
                native.open_owner(auto_wake=True))
            comms = agent._comms
            comms.threads.claim_thread('sender', tags=frozenset(), worktree=Checkout(native.project))
            native.provider.text = 'The bus-owned native proof answered.'
            comms.messaging.send('sender', session, 'Qualify this fresh bus-owned proof turn.')
            async with asyncio.timeout(60):
                await agent.inputs.drain_inbox(session)
                await reply_turn_finished(agent, session)
            assert any(message.body == 'The bus-owned native proof answered.'
                       for message in read_history(comms))
            assert native.provider.posts == 1
            assert 'Original saved question' in json.dumps(native.provider.requests)
            child = agent.turns.persistent_backends[session].child_state.child
            launch = child.key[0]
            files = launch.session.files(launch.root)
            assert NativeInputProofArgument(str(files.input_proof)).argv in tuple(zip(launch.argv, launch.argv[1:]))
            assert files.input_proof.is_relative_to(native.root)
            with NativeContextJournal.open_evidence(files.input_proof) as db:
                rows = NativeContextJournal.select(db)
            assert len(rows) == 1
            record = next(record for record in NativeTranscript(native.session).forward(
                0, native.session.stat().st_size)
                if record.entry.input_id.present() == (rows[0].input_id,))
            proof = read_context_proof(files, rows[0].input_id,
                                                     session_entry_start=record.start)
            assert proof.session_id == files.session_id
            assert not agent.turns.turn_state(session).active.phase.busy
        assert trace.tree_hash_calls == 0
    assert all(child.retired for child in native.children)


@pytest.fixture
def steering_input() -> InputRequest:
    return InputRequest(
        input_id=InputId.mint(), content=InputContent(text="Second isolated input"),
        when_busy=SteerInputPolicy,
    )


@pytest.mark.parametrize("clear, expected_turns", ((False, 2), (True, 1)))
async def test_written_following_input_settles_after_native_queue_decision(
    tmp_path: Path, native_runtime_package: VerifiedNativePackage,
    clear: bool, expected_turns: int, steering_input: InputRequest,
):
    async with native_backend_fixture(tmp_path, package=native_runtime_package) as native:
        native.provider.response_gate = asyncio.Event()
        inbox = TurnInbox()
        task = asyncio.create_task(native.run("First isolated turn", queue=inbox))
        try:
            await wait_for(lambda: native.provider.posts == 1)
            running = NativeSession.active[task]
            following = steering_input
            inbox.put_nowait(following)
            await wait_for(lambda: bool(running.inputs.pending))
            await running.native.reader.pending.before_settlement()
            assert QueuedInputMissing.detected(running, transport_ok=True)
            assert not running.inputs.settled
            if clear:
                inbox.put_nowait(ClearQueuedInputs((following.input_id,)))
                await wait_for(lambda: not running.inputs.pending)
            native.provider.response_gate.set()
            result = await task
            assert result[-1].ok, result[-1]
            assert native.provider.posts == expected_turns
            assert len(native.starts) == expected_turns
            assert [started[0] for started in native.starts[1:]] == (
                [following.input_id] if not clear else []
            )
            assert running.inputs.settled and running.stats.complete
            assert native.persistent.child_state.retained
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


async def test_stalled_real_native_run_records_phase_failure_instead_of_name_error(
    tmp_path: Path, native_runtime_package: VerifiedNativePackage,
):
    async with native_backend_fixture(tmp_path, package=native_runtime_package) as native:
        native.provider.status = 0
        result = await native.run("An isolated request whose provider never answers", model_wait=ModelWait(1.0))
        assert not result[-1].ok
        assert result[-1].reason_code == "model_stalled"
        assert native.provider.posts == 1
        assert len(native.starts) == 1


async def test_agent_settled_preserves_unwritten_input_for_the_next_run(
    tmp_path: Path, native_runtime_package: VerifiedNativePackage, steering_input: InputRequest,
):
    async with native_backend_fixture(tmp_path, package=native_runtime_package) as native:
        gate = asyncio.Event()
        native.provider.response_gate = gate
        inbox = TurnInbox()
        task = asyncio.create_task(native.run("Finish while the next input awaits ingress", queue=inbox))
        try:
            await wait_for(lambda: native.provider.posts == 1)
            running = NativeSession.active[task]
            # Hold the actual wire lock, not a patched forwarder or send seam.
            async with RegistryLocking.write_guard_async(RegistryFile.path_in(native.root)):
                inbox.put_nowait(steering_input)
                await wait_for(lambda: running.inputs.current is steering_input)
                gate.set()
                await wait_for(lambda: inbox.has_ready_work)
            result = await task
            assert result[-1].ok, result[-1]
            assert inbox.get_nowait() is steering_input
            assert inbox.empty()
            assert native.provider.posts == 1 and len(native.starts) == 1
            assert native.persistent.child_state.retained
            following = await native.run(steering_input.content.text)
            assert following[-1].ok, following[-1]
            assert native.provider.posts == 2 and len(native.starts) == 2
            assert sum(UserMessage.from_wire(message).original_text == steering_input.content.text
                       for message in native.saved_inputs()) == 1
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


async def test_busy_snapshot_restarts_forwarding_and_accepts_a_third_input(
    tmp_path: Path, native_runtime_package: VerifiedNativePackage, steering_input: InputRequest,
):
    async with native_backend_fixture(tmp_path, package=native_runtime_package) as native:
        first_gate, second_gate = asyncio.Event(), asyncio.Event()
        native.provider.response_gate = first_gate
        inbox = TurnInbox()
        finish = asyncio.Event()
        task = asyncio.create_task(native.run("First of three real native inputs", queue=inbox,
                                             finish_event=finish))
        try:
            await wait_for(lambda: native.provider.posts == 1)
            running = NativeSession.active[task]
            original_forwarder = running.native.forwarding.tasks[0]
            inbox.put_nowait(steering_input)
            await wait_for(lambda: bool(running.inputs.pending))
            await running.native.reader.pending.before_settlement()
            native.provider.response_gate = second_gate
            first_gate.set()
            await wait_for(lambda: native.provider.posts == 2)
            finish.set()
            await wait_for(lambda: original_forwarder.done() and bool(running.native.forwarding.tasks))
            assert original_forwarder not in running.native.forwarding.tasks
            assert not finish.is_set()
            third = replace(steering_input, input_id=InputId.mint(),
                            content=InputContent(text="Third isolated input after busy settlement"))
            inbox.put_nowait(third)
            await wait_for(lambda: bool(running.inputs.pending))
            await running.native.reader.pending.before_settlement()
            native.provider.response_gate = None
            second_gate.set()
            result = await task
            assert result[-1].ok, result[-1]
            assert native.provider.posts == 3
            assert [started[0] for started in native.starts[1:]] == [steering_input.input_id, third.input_id]
            assert running.inputs.settled and running.stats.complete
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


async def test_cancelled_pipe_drain_does_not_requeue_an_already_written_steer(
    tmp_path: Path, native_runtime_package: VerifiedNativePackage, steering_input: InputRequest,
):
    async with native_backend_fixture(tmp_path, package=native_runtime_package) as native:
        gate = asyncio.Event()
        native.provider.response_gate = gate
        inbox = TurnInbox()
        finish = asyncio.Event()
        task = asyncio.create_task(native.run("A real pipe-backed handoff", queue=inbox,
                                             finish_event=finish))
        try:
            await wait_for(lambda: native.provider.posts == 1)
            running = NativeSession.active[task]
            identity = running.native.proc.identity
            original_forwarder = running.native.forwarding.tasks[0]
            platform = Platform.current()
            platform.send(identity, signal.SIGSTOP)
            try:
                following = replace(steering_input, content=InputContent(text="x" * 262144))
                inbox.put_nowait(following)
                await wait_for(lambda: bool(running.inputs.pending))
                assert not running.native.forwarding.tasks[0].done()
                assert not running.inputs.unwritten_inputs
                finish.set()
                await wait_for(original_forwarder.done)
                assert inbox.empty()
                assert all(not entry.future.done() for entry in running.inputs.pending.values())
            finally:
                with suppress(ProcessLookupError):
                    platform.send(identity, signal.SIGCONT)
            await running.native.reader.pending.before_settlement()
            gate.set()
            result = await task
            assert result[-1].ok, result[-1]
            assert native.provider.posts == 2
            assert [started[0] for started in native.starts[1:]] == [following.input_id]
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
