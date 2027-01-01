"""Exercise native command admission on a new private Core bus, without contacting a provider."""
import asyncio
import json
import os
import shlex
import shutil
import subprocess
import sys
import time
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

from agent_comms.transport.tool_denial import StorageDenied
from colab_cli.state import SessionState, StateStore
from python_introspect.nominal.field_codec import FieldCodec

from agent_comms.comms import wire
from agent_comms.execution.process_identity import ProcessIdentity
from agent_comms.planning.order_goal_actions import CreateProblemGoalAction
from agent_comms.planning.order_words import PlainText
from agent_comms.planning.orders import (
    CorrectOperationScopeTodo,
    EventTime,
    OperationScope,
    PendingProblemOrder,
    ProblemCommand,
    RemoteCommandOperationScope,
    RemoteOperationScope,
)
from agent_comms.projects.checkouts import Checkout
from agent_comms.projects.repo import Repo
from agent_comms.projects.shell_effects import shell_storage_effects
from agent_comms.projects.storage_projection import StorageProjection
from agent_comms.projects.storage_rules import StorageRule
from agent_comms.registry.threads import NativeThread
from agent_comms.team.order import Team
from agent_comms.transport.served_tools.colab_transport import ColabTransport
from agent_comms.transport.tool_caller import PeerCaller
from agent_comms.transport.tools.order_commands import CommsTodoCreateTool

root = Path(__file__).resolve().parent / 'remote-command-application' / uuid4().hex
root.mkdir(parents=True)
checkout = root / 'checkout'
Repo.git(root, 'init', str(checkout))
Repo.git(checkout, 'remote', 'add', 'origin', 'https://github.com/OpenHCSDev/personal-model')
(checkout / 'fixture.py').write_text('class NativeRemoteBoundary:\n    pass\n')
Repo.git(checkout, 'add', 'fixture.py')
Repo.git(checkout, '-c', 'user.name=Private fixture', '-c', 'user.email=fixture@example.invalid',
         'commit', '-m', 'Private remote boundary')
Repo.git(checkout, 'branch', '-M', 'main')
repository = Repo.of(checkout)
origin = root / 'origin.git'
Repo.git(root, 'clone', '--bare', str(checkout), str(origin))
Repo.git(checkout, 'config', f'url.{origin.as_uri()}.insteadOf',
         'https://github.com/OpenHCSDev/personal-model')
comms = wire(root / 'bus')
comms.registry.store.prepare_native_root()
name = 'private-command-consumer'
comms.registry.declare(NativeThread(name, frozenset({'model'}), worktree=Checkout(checkout),
    process_identity=ProcessIdentity.capture(os.getpid())))
actor = comms.registry.require(name).acting_identity
store = comms.goals.todos
request = store.add_request(actor, 'Private native command check; no live provider authority.')
provider = root / 'private-provider.json'
selector, endpoint, alias = 'private-session', 'private-endpoint', 'private-colab'
state = SessionState(name=selector, endpoint=endpoint, token='private-fixture-only', url='https://example.invalid')
StateStore(str(provider)).add(state)
configuration = root / 'ssh.config'
key = root / 'existing-key'
subprocess.run(('ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-f', str(key)),
               check=True, timeout=10, capture_output=True)
proxy = shlex.join((str(Path(sys.executable).parent / 'colab'), '--config', str(provider), 'ssh',
                   '--session', selector, '--proxy-mode', '--colab-internal-mode', 'cmd',
                   '--identity', str(key)))
configuration.write_text(f'Host {alias}\n  HostName colab-runtime\n  User root\n  UserKnownHostsFile /dev/null\n  ProxyCommand {proxy}\n')
binding = asyncio.run(ColabTransport.capture(provider, selector, endpoint, alias, configuration))
# Actual native HF command shape; it is admitted here, never remotely executed.
body = ('cd /workspace/personal-model && .venv/bin/python tools/live_training_vm.py '
        'hf_pod_sync --direction push --repo trissim/personal-model-pod-cache '
        '--rung compact_350m --domains all --repo-root /workspace/personal-model')
environment = ('cd /workspace/personal-model && env -u UV_NO_CACHE '
    'UV_CACHE_DIR=/workspace/.uv_cache UV_LINK_MODE=hardlink '
    '$HOME/.local/bin/uv sync -q --locked --all-extras')
commands = frozenset({body, body.replace('--direction push', '--direction pull'), environment})
scope = RemoteCommandOperationScope(operation=PlainText('Exercise the existing native cache commands'),
    targets=(Path('/workspace/personal-model'), Path('/workspace/host_cache'), Path('/workspace/hf_home')),
    transport=binding, commands=commands)
assert FieldCodec.decode(OperationScope, FieldCodec.encode(scope)) == scope
(root / 'scope.json').write_text(json.dumps(FieldCodec.encode(scope)))
order = FieldCodec.decode(PendingProblemOrder, {
    'kind': PendingProblemOrder.declared_name,
    'owner': 'fixture.py:1', 'scope': FieldCodec.encode(scope),
    'check': {'directory': str(checkout), 'command': "python -c 'print(1)'",
              'result': {'kind': 'count', 'expected': 1}},
    'edits': ['Exercise the declared native command without contacting a provider.'],
    'banned': ['remote contact', 'credential transfer', 'allocation'],
    'report': 'Report actual private native command check and negative boundaries.',
    'run': {'kind': 'mechanical'},
})
Team(root=root / 'bus', actor=PeerCaller(name)).call(CommsTodoCreateTool(owner=name,
    order=CreateProblemGoalAction(problem='P900101', repo=repository.github,
        text='Broken native command checking needs its actual supported boundary.', order=order,
        request=request.id, review_at=EventTime.capture(time.time()), assigner=actor)))

def admit(command):
    StorageProjection(StorageRule.load(root / 'bus'), comms.registry.require(name), comms).check(
        shell_storage_effects(command, checkout))

results = {}
def deny(label, command):
    try:
        admit(command)
    except StorageDenied as error:
        results[label] = str(error)
    else:
        raise AssertionError(f'Unexpected admission: {label}')

ssh = str(binding.client.path)
command = shlex.join((ssh, '-F', str(configuration), alias, body))
admit(command)
results['exact_native_command'] = 'admitted'
for selected in commands:
    admit(shlex.join((ssh, '-F', str(configuration), alias, selected)))
    assert selected in scope.instructions('P900101')
results['native_cache_pull_push_and_uv'] = 'admitted'
deny('changed_cache_root', shlex.join((ssh, '-F', str(configuration), alias,
    environment.replace('/workspace/.uv_cache', '/workspace/other-cache'))))
deny('changed_command', shlex.join((ssh, '-F', str(configuration), alias, body + ' && false')))
deny('changed_alias', shlex.join((ssh, '-F', str(configuration), 'other-colab', body)))
deny('opaque_ssh', shlex.join((ssh, alias, body)))
deny('forwarding_option', shlex.join((ssh, '-F', str(configuration), '-L', '1234:localhost:1', alias, body)))
foreign = root / 'foreign' / 'ssh'
foreign.parent.mkdir()
shutil.copy2(binding.client.path, foreign)
deny('foreign_executable', shlex.join((str(foreign), '-F', str(configuration), alias, body)))
deny('alternate_config', shlex.join((ssh, '-F', str(provider), alias, body)))
deny('remote_option_as_host', shlex.join((ssh, '-F', str(configuration), '--', '-oProxyCommand=false', body)))
deny('changed_command_body', shlex.join((ssh, '-F', str(configuration), alias, body + ' < local.sh')))
# Same host and exact command cannot silently select one of two conflicting bindings.
second_configuration = root / 'other-ssh.config'
second_configuration.write_text(configuration.read_text())
second_binding = asyncio.run(ColabTransport.capture(provider, selector, endpoint, alias, second_configuration))
second_scope = replace(scope, transport=second_binding)
second_order = replace(order, scope=second_scope)
Team(root=root / 'bus', actor=PeerCaller(name)).call(CommsTodoCreateTool(owner=name,
    order=CreateProblemGoalAction(problem='P900102', repo=repository.github,
        text='Competing exact command transport needs a separate private exercise.', order=second_order,
        request=request.id, review_at=EventTime.capture(time.time()), assigner=actor)))
deny('conflicting_transport', command)
second = store.get('P900102')
second_rsync = RemoteOperationScope(operation=scope.operation, targets=scope.targets, transport=binding)
store.apply_together((ProblemCommand(second.id, CorrectOperationScopeTodo(second.revision, actor,
    reason='Retire competing execution through its actual scope correction owner.',
    previous=second_scope, scope=second_rsync)),))
admit(command)
StateStore(str(provider)).add(state.model_copy(update={'endpoint': 'changed-endpoint'}))
deny('stale_endpoint', command)
StateStore(str(provider)).remove(selector)
deny('pruned_session', command)
StateStore(str(provider)).add(state)
# RSync-only authority must not silently acquire command execution.
created = store.get('P900101')
rsync_only = RemoteOperationScope(operation=scope.operation, targets=scope.targets, transport=binding)
store.apply_together((ProblemCommand(created.id, CorrectOperationScopeTodo(created.revision, actor,
    reason='Exercise rsync-only scope separation through the real correction owner.',
    previous=scope, scope=rsync_only)),))
deny('rsync_only_scope', command)
changed = store.get(created.id)
store.apply_together((ProblemCommand(changed.id, CorrectOperationScopeTodo(changed.revision, actor,
    reason='Restore the declared native command through the real correction owner.',
    previous=rsync_only, scope=scope)),))
admit(command)
results['durable_scope_correction'] = 'admitted'
print(json.dumps({'root': str(root), 'results': results, 'remote_contact': False,
                  'deployment_or_HF_upload': False}, indent=2), flush=True)
