"""An actual idle owner restart preserves the saved session and retained state."""

import asyncio

from agent_comms.cli_verbs.queue_restart import QueueRestartCliCommand
from agent_comms.comms import wire
from agent_comms.execution import restart_queue
from agent_comms.execution.launch_root import LaunchRoot
from agent_comms.execution.native_arguments import GivenBinary
from agent_comms.execution.pi_counts import PiCount
from agent_comms.execution.restart_queue import PendingRestart, RestartedRestart
from agent_comms.execution.restart_scope import OwnersNamed
from agent_comms.execution.runtime_observations import AgentInfo, ContextUsageObservation
from agent_comms.execution.session_file import RegistrySessionLocation
from agent_comms.messaging.routing import NoTurnRouting
from agent_comms.nominal.field_codec import FieldCodec, TurnId
from agent_comms.nominal.lifecycle_capability import Active
from agent_comms.projects.checkouts import Checkout
from agent_comms.registry.thread_model import DeclaredModel
from agent_comms.registry.threads import NativeThread
from agent_comms.transport.owner_connection import socket_path
from native_backend_fixture import native_backend_fixture


async def test_real_idle_owner_is_replaced_without_losing_session(
        tmp_path, monkeypatch, native_runtime_package, source_programs):
    async with native_backend_fixture(tmp_path, package=native_runtime_package) as native:
        source_programs.bind(native.project)
        monkeypatch.setenv('AGENT_COMMS_AGENT_MODELS', 'response-local/fixture')
        comms = wire(native.root)
        with LaunchRoot.from_path(comms.root).selected():
            comms.registry.declare(NativeThread(
                'worker', frozenset(), Checkout(native.project), session_file=RegistrySessionLocation.from_path(str(native.session), comms.root)))
            comms.agents.observe_runtime_info('worker', ContextUsageObservation(
                context_used=PiCount.from_wire(23)))
            comms.agents.observe_runtime_info('worker', AgentInfo(
                model=DeclaredModel('response-local/fixture'), context_size=PiCount.from_wire(100)))
            comms.ledger.merge({'saved': {'worker': ['work remains', 23]}}, 'worker')
            metadata = comms.agents.runtime_info.path.read_bytes()
            collaboration = comms.ledger.path.read_bytes()
            owner = await asyncio.to_thread(comms.owners.ensure_owner, 'worker', agent_bin='pi')
            process = owner.require_process()

            async def ready(pid):
                async with asyncio.timeout(10):
                    while not socket_path(comms.root, pid).exists():
                        assert comms.registry.require('worker').process_alive
                        await asyncio.sleep(.05)

            try:
                await ready(process.pid)
                results = await asyncio.to_thread(
                    comms.owners.restart_owners, OwnersNamed(('worker',)), agent_bin=GivenBinary('pi'))
                assert results[0].previous_pid == process.pid
                assert results[0].pid != process.pid
                assert not owner.process_alive
                await ready(results[0].pid)
                assert comms.registry.require('worker').session_file == RegistrySessionLocation.from_path(str(native.session), comms.root)
                assert not comms.registry.require('worker').executing
                assert comms.agents.runtime_info.path.read_bytes() == metadata
                assert comms.ledger.path.read_bytes() == collaboration
                reopened = wire(comms.root)
                assert reopened.agents.agent_info_of('worker').context_used == PiCount.from_wire(23)
                assert FieldCodec.encode(reopened.ledger.read())['saved'] == {'worker': ['work remains', 23]}
                assert native.provider.posts == 0
            finally:
                await asyncio.to_thread(comms.owners.stop, 'worker')


async def test_busy_owner_restart_queues_and_runs_at_idle(
        tmp_path, monkeypatch, native_runtime_package, source_programs):
    async with native_backend_fixture(tmp_path, package=native_runtime_package) as native:
        source_programs.bind(native.project)
        monkeypatch.setenv('AGENT_COMMS_AGENT_MODELS', 'response-local/fixture')
        comms = wire(native.root)
        with LaunchRoot.from_path(comms.root).selected():
            session = RegistrySessionLocation.from_path(str(native.session), comms.root)
            comms.registry.declare(NativeThread('worker', frozenset(), Checkout(native.project),
                                          session_file=session))
            owner = await asyncio.to_thread(comms.owners.ensure_owner, 'worker', agent_bin='pi')
            process = owner.require_process()
            try:
                async with asyncio.timeout(10):
                    while not socket_path(comms.root, process.pid).exists():
                        await asyncio.sleep(.05)
                # The worker's own begin-turn transaction, so the live owner holds the turn.
                with comms.registry.store.editing() as edit:
                    leased, _ = edit.lease_turn(
                        edit.original.snapshot.require_active('worker'), TurnId.mint(), NoTurnRouting())
                    edit.commit()
                assert comms.registry.require('worker').executing

                queued = QueueRestartCliCommand(name='worker').apply(comms).restart
                assert queued.state == PendingRestart()
                queue_store = restart_queue.RestartQueue(comms.root)
                incarnation = comms.registry.require('worker').incarnation.require_recorded()
                await asyncio.to_thread(queue_store.step, comms)
                assert queue_store.history(incarnation) == [queued]
                assert comms.registry.require('worker').require_process() == process

                comms.registry.release_turn(leased.require_turn_lease())
                # Wait out the queue's own active states, then name where it settled: a
                # blocked or uncertain restart reports its reason instead of a bare timeout.
                async with asyncio.timeout(30):
                    while queue_store.history(incarnation)[-1].state.items_with(Active, queued):
                        await asyncio.to_thread(queue_store.step, comms)
                        await asyncio.sleep(.1)
                settled = queue_store.history(incarnation)[-1]
                assert settled.state.items_with(RestartedRestart, settled), settled
                assert comms.registry.require('worker').require_process() != process
            finally:
                await asyncio.to_thread(comms.owners.stop, 'worker')
