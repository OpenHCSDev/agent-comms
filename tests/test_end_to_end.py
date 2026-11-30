"""The real console adapter forks, routes messages, polls and acknowledges."""


import json
import os
import sys

import pytest

from agent_comms.cli import main
from agent_comms.comms import wire
from agent_comms.execution.child_process import BoundedRun
from agent_comms.messaging.channel_targets import CommandTarget
from agent_comms.messaging.read_basis import NamedViewer
from agent_comms.projects.checkouts import Checkout
from agent_comms.transport.owner_connection import socket_path
from native_backend_fixture import native_backend_fixture

# Each test boots native Pi and chains CLI children; `fork` alone boots Pi twice (its
# --model catalog through GetAvailableModels, then the thread), so 60 s is not a budget.
pytestmark = pytest.mark.timeout(180)


@pytest.fixture
async def native(tmp_path, native_runtime_package):
    async with native_backend_fixture(tmp_path, package=native_runtime_package) as owner:
        yield owner


async def cli_result(programs, root, *arguments):
    # CLI and in-process wire share an interpreter: a root refuses two runtimes.
    return await BoundedRun.run(
        (sys.executable, str(programs.script(main)), '--json', '--root', str(root), *arguments),
        timeout=60, env=dict(os.environ),
    )


async def cli(programs, root, *arguments):
    result = await cli_result(programs, root, *arguments)
    assert result.outcome.successful, (result.stdout + result.stderr).decode()
    return json.loads(result.stdout)


class TestEndToEndLifecycle:
    @pytest.mark.parametrize('operation,parent_arguments', [
        ('new', ()), ('fork', ('--parent', 'parent')),
    ])
    async def test_new_and_fork_require_a_declared_checkout(
        self, native, source_programs, operation, parent_arguments,
    ):
        await native.author_history()
        comms = wire(native.root)
        await cli(source_programs, native.root, 'register', '--name', 'parent',
                  '--worktree', str(native.project), '--execution', 'native')
        parent = comms.registry.require('parent')
        comms.threads.attach_session(parent, str(native.session), process=parent.process_identity)
        command = (operation, '--name', 'probe', *parent_arguments)
        plain = native.project.parent / 'plain'
        plain.mkdir()
        for project_arguments in ((), ('--project', ''), ('--project', str(plain))):
            refused = await cli_result(source_programs, native.root, *command, *project_arguments)
            assert not refused.outcome.successful
            assert 'probe' not in comms.registry.snapshot().threads
        try:
            created = await cli(source_programs, native.root, *command,
                                '--project', str(native.project),
                                '--model', 'response-local/fixture', '--thinking-level', 'off')
            assert created['created'] == 'probe'
            assert comms.registry.require('probe').worktree == Checkout(native.project.resolve())
        finally:
            for thread in comms.registry.snapshot().threads.values():
                if thread.process_alive:
                    await cli(source_programs, native.root, 'stop', '--name', thread.name)

    async def test_fork_send_receive_respond(self, native, source_programs):
        await native.author_history()
        root = native.root
        await cli(source_programs, root, 'register', '--name', 'PR111',
                  '--worktree', str(native.project), '--execution', 'native')
        comms = wire(root)
        parent = comms.registry.require('PR111')
        comms.threads.attach_session(parent, str(native.session), process=parent.process_identity)
        try:
            result = await cli(
                source_programs, root, 'fork', '--name', 'kid', '--parent', 'PR111',
                '--task', 'review the diff', '--project', str(native.project),
                '--model', 'response-local/fixture', '--thinking-level', 'off',
            )
            assert result['created'] == 'kid'
            detail = await cli(source_programs, root, 'thread', '--name', 'kid')
            assert detail['parent'] == 'PR111' and detail['task'] == 'review the diff'
            owner_pid = comms.registry.require('kid').process_identity.pid
            assert owner_pid > 0
            await cli(source_programs, root, 'stop', '--name', 'kid')
            assert comms.registry.status('kid').declared_name == 'stopped'
            assert not socket_path(root, owner_pid).exists()

            # The actual fork has been exercised. Explicit CLI consumers are
            # external participants, not extinct native processes fabricated by env.
            for name, extra in (('PR111', ()), ('kid', ('--parent', 'PR111'))):
                await cli(source_programs, root, 'register', '--name', name,
                          '--worktree', str(native.project), *extra)
            await cli(source_programs, root, 'send', '--from', 'PR111', '--to', 'kid',
                      '--body', 'please review PR 112', '--type', 'handoff')
            snapshot = await cli(source_programs, root, 'poll', '--thread', 'kid')
            assert snapshot['thread']['name'] == 'kid'
            assert [message['text'] for message in snapshot['inbox']] == ['please review PR 112']
            assert snapshot['inbox'][0]['type'] == 'handoff'
            await cli(source_programs, root, 'send', '--from', 'kid', '--to', 'PR111',
                      '--body', 'review complete, one nit', '--type', 'ack')
            assert [message['text'] for message in (await cli(
                source_programs, root, 'inbox', '--thread', 'PR111'))['messages']] == ['review complete, one nit']
        finally:
            for thread in comms.registry.snapshot().threads.values():
                if thread.process_alive:
                    await cli(source_programs, root, 'stop', '--name', thread.name)

    async def test_all_channel_reaches_every_thread_via_cli(self, native, source_programs):
        for name in ('a', 'b', 'c'):
            await cli(source_programs, native.root, 'register', '--name', name,
                      '--worktree', str(native.project))
        await cli(source_programs, native.root, 'send', '--from', 'a', '--to', '#all',
                  '--body', 'heads up')
        for name in ('b', 'c'):
            inbox = await cli(source_programs, native.root, 'inbox', '--thread', name)
            assert [message['text'] for message in inbox['messages']] == ['heads up']
        assert (await cli(source_programs, native.root, 'inbox', '--thread', 'a'))['messages'] == []

    async def test_acp_client_and_cli_share_one_wire(self, native, source_programs):
        async with native.open_owner(auto_wake=False) as (agent, session):
            await cli(source_programs, native.root, 'register', '--name', 'cli-agent',
                      '--worktree', str(native.project))
            await cli(source_programs, native.root, 'send', '--from', 'cli-agent', '--to', session,
                      '--body', 'from the cli side')
            comms = agent._comms
            target = CommandTarget.named(session)
            assert [message.body for message in comms.views.history_page(
                target, viewer=NamedViewer('cli-agent')).messages] == ['from the cli side']
            await cli(source_programs, native.root, 'send', '--from', 'cli-agent', '--to', session,
                      '--body', 'roger')
            assert [message.body for message in wire(native.root).views.history_page(
                target, viewer=NamedViewer('cli-agent')).messages] == ['from the cli side', 'roger']
