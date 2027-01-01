"""Run native creation, durable correction and projection on an isolated real Core bus.

Only one nonsecret accepted request row is copied; no live owners, sessions,
connection material, messages or queued inputs are cloned or replayed.
"""
import asyncio
import json
import os
import shlex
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
    OrderScope,
    PendingProblemOrder,
    ProblemCommand,
    RegistryStore,
    RepositoryReads,
    StorageRule,
    TodoOperation,
    TodoStore,
)
from agent_comms.planning.owner_requests import OwnerRequestId
from agent_comms.projects.checkouts import Checkout
from agent_comms.projects.repo import Repo
from agent_comms.projects.shell_effects import WriteStorageEffect, shell_storage_effects
from agent_comms.projects.storage_projection import StorageProjection
from agent_comms.registry.threads import NativeThread
from agent_comms.team.order import Team
from agent_comms.transport.served_tools.colab_transport import ColabTransport
from agent_comms.transport.tool_caller import PeerCaller
from agent_comms.transport.tools.order_commands import CommsTodoCreateTool

root = Path(__file__).resolve().parent / 'remote-operation-application' / uuid4().hex
root.mkdir(parents=True)
checkout = root / 'checkout'
Repo.git(root, 'init', str(checkout))
Repo.git(checkout, 'remote', 'add', 'origin', 'https://github.com/OpenHCSDev/personal-model')
(checkout / 'fixture.py').write_text('class ExistingUploadBoundary:\n    pass\n')
Repo.git(checkout, 'add', 'fixture.py')
Repo.git(checkout, '-c', 'user.name=Private fixture', '-c', 'user.email=fixture@example.invalid',
         'commit', '-m', 'Private transport boundary')
Repo.git(checkout, 'branch', '-M', 'main')
# Preserve the logical repository identity while Git's supported local mirror
# supplies the required source-reference fetch without contacting GitHub.
repository = Repo.of(checkout)
origin = root / 'origin.git'
Repo.git(root, 'clone', '--bare', str(checkout), str(origin))
Repo.git(checkout, 'config', f'url.{origin.as_uri()}.insteadOf',
         'https://github.com/OpenHCSDev/personal-model')
live = TodoStore(Path('/home/ts/.agent-comms'))
request_id = FieldCodec.decode(OwnerRequestId, '6b3034571e0343ff943f15f7132e6856')
accepted = live.owner_request(request_id)
actual = live.registry_cut().require('sol-pm-trainer-cloud')
comms = wire(root / 'bus')
comms.registry.store.prepare_native_root()
comms.registry.declare(NativeThread(actual.name, frozenset({'model'}),
    created_at=actual.created_at, worktree=Checkout(checkout),
    process_identity=ProcessIdentity.capture(os.getpid())))
store = comms.goals.todos
with store.writing() as db:
    accepted.insert_if_absent(db)
assert store.owner_request(request_id) == accepted
actor = comms.registry.require(actual.name).acting_identity

state_path = root / 'canonical-provider-fixture.json'
selector = 'compact350m-cloud'
endpoint = 'gpu-g4-s-euw4a0-nxuw75apdlr5'
StateStore(str(state_path)).add(SessionState(name=selector, endpoint=endpoint,
    token='private-fixture-only', url='https://example.invalid'))
configuration = root / 'ssh.config'
alias = 'colab-compact350m-g4'
proxy = shlex.join(('/home/ts/.local/bin/colab', '--config', str(state_path), 'ssh',
                   '--session', selector, '--proxy-mode', '--colab-internal-mode', 'cmd'))
configuration.write_text(f'Host {alias}\n  HostName colab-runtime\n  User root\n  UserKnownHostsFile /dev/null\n  ProxyCommand {proxy}\n')
binding = asyncio.run(ColabTransport.capture(state_path, selector, endpoint, alias, configuration))
scope = FieldCodec.decode(OperationScope, {'kind': 'remote_operation',
    'operation': 'Bootstrap only the already-authorized existing Colab session; no allocation or GPU lifecycle changes.',
    'targets': ['/content/compact350m-prep', '/workspace/personal-model'],
    'transport': FieldCodec.encode(binding)})
# The check is order-record scaffolding; it is not executed or offered as
# transport evidence. The real admission owner below is the acceptance exercise.
order = FieldCodec.decode(PendingProblemOrder, {
    'kind': PendingProblemOrder.declared_name,
    'owner': 'fixture.py:1', 'scope': FieldCodec.encode(scope),
    'check': {'directory': str(checkout), 'command': "python -c 'print(1)'",
              'result': {'kind': 'count', 'expected': 1}},
    'edits': ['Use the existing-session bound native transport; do not author source.'],
    'banned': ['new runtime allocation', 'source or credentials copied by this fixture'],
    'report': 'Record the selected existing session, request and remote directories.',
    'run': {'kind': 'mechanical'},
})
context = Team(root=root / 'bus', actor=PeerCaller(actual.name))
action = CreateProblemGoalAction(problem='P900001', repo=repository.github,
    text='Broken transport check prevents the already-authorized existing-session source bootstrap.',
    order=order, request=request_id, review_at=EventTime.capture(time.time()), assigner=actor)
bad_scope = replace(scope, transport=replace(binding, endpoint='unapproved-private-endpoint'))
bad_order = PendingProblemOrder(owner=order.owner, scope=bad_scope, check=order.check,
    edits=order.edits, banned=order.banned, report=order.report, run=order.run)
try:
    context.call(CommsTodoCreateTool(owner=actual.name,
        order=replace(action, problem='P900000', order=bad_order)))
except StorageDenied as error:
    print('INVALID_SCOPE_CREATION', str(error), flush=True)
else:
    raise AssertionError('Native creation accepted a false transport binding')
result = context.call(CommsTodoCreateTool(owner=actual.name, order=action))
created = store.get('P900001')
try:
    store.apply_together((ProblemCommand(created.id, CorrectOperationScopeTodo(created.revision, actor,
        reason='Exercise a false private endpoint at the actual scope correction boundary.',
        previous=scope, scope=bad_scope)),))
except StorageDenied as error:
    print('INVALID_SCOPE_CORRECTION', str(error), flush=True)
else:
    raise AssertionError('Native correction accepted a false transport binding')
assert store.get(created.id) == created
assert created.request == request_id
assert created.order.checked().scope == scope
assert created.held().owner_identity == actor
shell = shlex.join(('ssh', '-F', str(configuration)))
command = shlex.join(('rsync', '-a', '-e', shell, str(checkout) + '/',
                      f'{alias}:/content/compact350m-prep/'))

def projection(name=actual.name):
    return StorageProjection(StorageRule.load(root / 'bus'),
        comms.registry.require(name), comms, RepositoryReads())

def admit(command):
    projection().check(shell_storage_effects(command, checkout))

def deny(label, command):
    try:
        admit(command)
    except StorageDenied as error:
        print(label, str(error), flush=True)
    else:
        raise AssertionError(f'Unsafe operation admitted: {label}')

admit(command)
denied_path = command.replace('/content/compact350m-prep/', '/content/foreign-receiver/')
deny('FOREIGN_RECEIVER', denied_path)
state = StateStore(str(state_path)).get(selector)
StateStore(str(state_path)).add(state.model_copy(update={'endpoint': 'stale-private-endpoint'}))
deny('STALE_ENDPOINT', command)
StateStore(str(state_path)).remove(selector)
deny('PRUNED_SESSION', command)
StateStore(str(state_path)).add(state)

# A separately created local source order must retain its local write while
# granting no remote write. It is a private source fixture, not runtime authority.
source_checkout = root / 'source-checkout'
Repo.git(root, 'clone', '--shared', str(checkout), str(source_checkout))
Repo.git(source_checkout, 'remote', 'set-url', 'origin', 'https://github.com/OpenHCSDev/personal-model')
source_repository = Repo.of(source_checkout)
Repo.git(source_checkout, 'config', f'url.{origin.as_uri()}.insteadOf',
         'https://github.com/OpenHCSDev/personal-model')
source_name = 'private-source-fixture'
comms.registry.declare(NativeThread(source_name, frozenset({'model'}),
    worktree=Checkout(source_checkout), process_identity=ProcessIdentity.capture(os.getpid())))
source_actor = comms.registry.require(source_name).acting_identity
source_request = store.add_request(source_actor, 'Private source-only fixture; edit its local class without remote authority.')
source_scope = FieldCodec.decode(OrderScope, {'kind': 'fix',
    'shape': {'parents': ['fixture.py:1'], 'members': []}})
source_order = PendingProblemOrder(owner=order.owner, scope=source_scope,
    check=replace(order.check, directory=source_checkout),
    edits=('Edit only the declared private fixture class.',),
    banned=('remote writes',), report='Record the local fixture result.', run=order.run)
source_context = Team(root=root / 'bus', actor=PeerCaller(source_name))
source_context.call(CommsTodoCreateTool(owner=source_name, order=CreateProblemGoalAction(
    problem='P900002', repo=source_repository.github, text='Broken private fixture needs its local source boundary.',
    order=source_order, request=source_request.id, review_at=EventTime.capture(time.time()), assigner=source_actor)))
local_source = source_checkout / 'fixture.py'
projection(source_name).check((WriteStorageEffect(local_source),))
try:
    projection(source_name).check(shell_storage_effects(command, source_checkout))
except StorageDenied as error:
    print('SOURCE_SCOPE_REMOTE_DENIED', str(error), flush=True)
else:
    raise AssertionError('A source order granted remote authority')
for flag in ('--remove-source-files', f'--log-file={local_source}'):
    selected_source = str(local_source) if flag == '--remove-source-files' else str(checkout) + '/'
    guarded = shlex.join(('rsync', '-a', flag, '-e', shell, selected_source,
                         f'{alias}:/content/compact350m-prep/'))
    deny(f'FOREIGN_LOCAL_WRITE:{flag}', guarded)
ordinary = OperationScope(operation=PlainText('Private ordinary operation without transport authority'),
                          targets=(checkout,))
configuration2 = root / 'competing-ssh.config'
configuration2.write_text(configuration.read_text())
binding2 = asyncio.run(ColabTransport.capture(state_path, selector, endpoint, alias, configuration2))
scope2 = replace(scope, transport=binding2)
order2 = PendingProblemOrder(owner=order.owner, scope=scope2, check=order.check,
    edits=order.edits, banned=order.banned, report=order.report, run=order.run)
context.call(CommsTodoCreateTool(owner=actual.name, order=CreateProblemGoalAction(
    problem='P900003', repo=repository.github, text='Broken private competing transport needs its explicit scope.',
    order=order2, request=request_id, review_at=EventTime.capture(time.time()), assigner=actor)))
deny('CONFLICTING_TRANSPORTS', command)
competing = store.get('P900003')
store.apply_together((ProblemCommand(competing.id, CorrectOperationScopeTodo(competing.revision, actor,
    reason='Remove the competing private transport after exercising the conflicting binding guard.',
    previous=scope2, scope=ordinary)),))
admit(command)
created = store.get(created.id)
correction = CorrectOperationScopeTodo(created.revision, actor,
    reason='The private negative control is an ordinary non-authoring operation and grants no remote receiver.',
    previous=scope, scope=ordinary)
correction = FieldCodec.decode(TodoOperation, FieldCodec.encode(correction))
store.apply_together((ProblemCommand(created.id, correction),))
changed = store.get(created.id)
assert changed.assignment == created.assignment
assert changed.request == created.request
deny('ORDINARY_OPERATION', command)
restore = CorrectOperationScopeTodo(changed.revision, actor,
    reason='Restore the exact existing-session transport after the private ordinary-operation negative control.',
    previous=ordinary, scope=scope)
store.apply_together((ProblemCommand(changed.id, restore),))
admit(command)
print(json.dumps({'root': str(root), 'request': str(request_id),
    'native_creation': 'accepted', 'invalid_creation-and-correction': 'denied', 'scope_codec': 'preserved',
    'durable_correction': 'accepted', 'remote_effect_projection': 'accepted',
    'source-only-local-write': 'accepted', 'source-only-remote-write': 'denied',
    'foreign-log-and-remove-source': 'denied', 'pruned-session': 'denied',
    'conflicting-transports': 'denied',
    'remote_contact': False, 'source_or_corpus_transfer': False}, indent=2), flush=True)
