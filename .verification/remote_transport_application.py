"""Exercise actual Colab state, OpenSSH config query, scope codec and rsync effect owners locally."""
import asyncio
import inspect
import json
import shlex
from dataclasses import replace
from pathlib import Path, PurePosixPath
from uuid import uuid4

from agent_comms.transport.tool_denial import StorageDenied
from colab_cli.state import SessionState, StateStore
from python_introspect.nominal.field_codec import FieldCodec

from agent_comms.planning.order_words import PlainText
from agent_comms.planning.orders import OperationScope, RemoteOperationScope
from agent_comms.projects.remote_transport import RemoteWriteTarget, TransportFile
from agent_comms.projects.shell_effects import shell_storage_effects
from agent_comms.transport.served_tools.colab_transport import ColabTransport

root = Path(__file__).resolve().parent / 'remote-transport-application' / uuid4().hex
root.mkdir(parents=True)
store = root / 'sessions.json'
configuration = root / 'ssh.config'
name = 'private-existing-colab'
endpoint = 'private-runtime-endpoint'
alias = 'private-colab'
StateStore(str(store)).add(SessionState(name=name, endpoint=endpoint,
                                     token='private-fixture-only', url='https://example.invalid'))
proxy = shlex.join(('/home/ts/.local/bin/colab', '--config', str(store), 'ssh',
                    '--session', name, '--proxy-mode', '--colab-internal-mode', 'cmd'))
configuration.write_text(f'Host {alias}\n  HostName colab-runtime\n  User root\n  UserKnownHostsFile /dev/null\n  ProxyCommand {proxy}\n')
binding = asyncio.run(ColabTransport.capture(store, name, endpoint, alias, configuration))
scope = RemoteOperationScope(operation=PlainText('Upload private fixture through an existing session'),
                            targets=(Path('/content/private-bootstrap'),), transport=binding)
scope.prepare_authority()
wire = FieldCodec.encode(scope)
decoded = FieldCodec.decode(OperationScope, wire)
assert decoded == scope
command = shlex.join(('rsync', '-a', '-e', shlex.join(('ssh', '-F', str(configuration))),
                      'source/', f'{alias}:/content/private-bootstrap/'))
effects = shell_storage_effects(command, root)
denials = {}

def denied(label, operation):
    try:
        operation()
    except StorageDenied as error:
        denials[label] = str(error)
    else:
        raise AssertionError(f'Unsafe operation admitted: {label}')

shell = ('ssh', '-F', str(configuration))
receiver = RemoteWriteTarget(alias, PurePosixPath('/content/private-bootstrap/data'))
scope.require_remote(receiver, shell, root)
denied('foreign-root', lambda: scope.require_remote(
    RemoteWriteTarget(alias, PurePosixPath('/content/private-bootstrap-other/data')), shell, root))
denied('foreign-alias', lambda: scope.require_remote(
    RemoteWriteTarget('foreign-colab', receiver.path), shell, root))
denied('parent-traversal', lambda: RemoteWriteTarget.from_rsync(f'{alias}:/content/private-bootstrap/../escape'))
denied('shell-syntax', lambda: RemoteWriteTarget.from_rsync(f'{alias}:/content/private-bootstrap/;unexpected'))
denied('daemon-mode', lambda: RemoteWriteTarget.from_rsync('rsync://private-colab/module'))
original = StateStore(str(store)).get(name)
StateStore(str(store)).add(original.model_copy(update={'endpoint': 'retargeted-private-endpoint'}))
denied('stale-endpoint', lambda: scope.require_remote(receiver, shell, root))
StateStore(str(store)).add(original.model_copy(update={'token': 'refreshed-private-fixture',
                                                     'url': 'https://refreshed.example.invalid'}))
scope.require_remote(receiver, shell, root)
assert 'private-fixture' not in json.dumps(FieldCodec.encode(scope))
assert 'example.invalid' not in json.dumps(FieldCodec.encode(scope))
config_text = configuration.read_text()
configuration.write_text(config_text + '# changed input\n')
denied('changed-config', lambda: scope.require_remote(receiver, shell, root))
configuration.write_text(config_text.replace(' cmd', ' auto'))
forged = replace(binding, configuration=TransportFile.capture(configuration))
denied('allocating-proxy', lambda: asyncio.run(forged.require_configuration()))
configuration.write_text(config_text)
for filename, quoted in (('$(false).json', True), ('%h.json', False)):
    unsafe_store = root / filename
    StateStore(str(unsafe_store)).add(original)
    unsafe_proxy = shlex.join(('/home/ts/.local/bin/colab', '--config', str(unsafe_store), 'ssh',
        '--session', name, '--proxy-mode', '--colab-internal-mode', 'cmd'))
    if quoted:
        unsafe_proxy = unsafe_proxy.replace(shlex.quote(str(unsafe_store)), f'"{unsafe_store}"')
    configuration.write_text(config_text.replace(proxy, unsafe_proxy))
    denied(f'proxy-expansion:{filename}', lambda unsafe_store=unsafe_store:
        asyncio.run(ColabTransport.capture(unsafe_store, name, endpoint, alias, configuration)))
configuration.write_text(config_text)
for selected in (store, configuration):
    saved = selected.with_suffix('.saved')
    selected.rename(saved)
    selected.symlink_to(saved)
    denied(f'symlink-retarget:{selected.name}', lambda: scope.require_remote(receiver, shell, root))
    selected.unlink()
    saved.rename(selected)
forged_client = replace(binding, client=TransportFile.capture(Path('/usr/bin/true')))
denied('foreign-client-witness', lambda: asyncio.run(forged_client.require_configuration()))
stored_bytes = store.read_bytes()
store.write_text('{"private-secret-sentinel": "not a valid provider record"}')
denied('malformed-provider-data', lambda: scope.require_remote(receiver, shell, root))
assert 'private-secret-sentinel' not in denials['malformed-provider-data']
store.write_bytes(stored_bytes)
for destination in (str(root / 'local-download'), f'{alias}:/content/private-bootstrap/'):
    download = shlex.join(('rsync', '-a', '-e', shlex.join(shell),
        f'{alias}:/content/private-bootstrap/source', destination))
    denied(f'remote-source:{destination}', lambda download=download:
        shell_storage_effects(download, root))
for flag in ('--temp-dir=/content/elsewhere', '--partial-dir=/content/elsewhere',
             '--backup-dir=/content/elsewhere', '--rsync-path=unexpected',
             '--remote-option=unexpected', '--write-batch=local-batch', '--delete', '-K'):
    selected = shlex.join(('rsync', '-a', flag, '-e', shlex.join(shell),
                           'source/', f'{alias}:/content/private-bootstrap/'))
    denied(f'unsupported:{flag}', lambda selected=selected: shell_storage_effects(selected, root))
local_effects = shell_storage_effects(shlex.join(('rsync', '-a', '--remove-source-files',
    '--log-file', str(root / 'transfer.log'), '-e', shlex.join(shell),
    'source/', f'{alias}:/content/private-bootstrap/')), root)
assert tuple(effect.path for effect in local_effects[1:]) == (root / 'transfer.log', root / 'source')
for flag in ('--write-batch', '--only-write-batch'):
    batch = root / 'local-batch'
    local_batch = shell_storage_effects(shlex.join(('rsync', '-a', f'{flag}={batch}',
        'source/', str(root / 'local-receiver'))), root)
    assert tuple(effect.path for effect in local_batch) == (
        root / 'local-receiver', batch, batch.with_name(batch.name + '.sh'))
print(json.dumps({'root': str(root), 'provider_source': inspect.getfile(StateStore),
                  'scope_roundtrip': True, 'scope': wire,
                  'effect_types': [type(effect).__name__ for effect in effects],
                  'denials': denials, 'same-identity-token-refresh': 'accepted',
                  'local-log-and-remove-source-effects': 'retained', 'local-batch-script-effects': 'retained'}, indent=2), flush=True)
