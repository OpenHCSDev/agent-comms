"""Exercise explicit existing-key transport capture without a provider connection."""
import asyncio
import json
import shlex
import subprocess
import sys
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

from agent_comms.transport.tool_denial import StorageDenied
from colab_cli.state import SessionState, StateStore
from python_introspect.nominal.field_codec import FieldCodec

from agent_comms.transport.served_tools.colab_transport import ColabTransport

root = Path(__file__).resolve().parent / 'colab-identity-application' / uuid4().hex
root.mkdir(parents=True)
provider = root / 'private-provider.json'
StateStore(str(provider)).add(SessionState(name='private-session', endpoint='private-endpoint',
    token='private-fixture-only', url='https://example.invalid'))
key = root / 'ed25519'
other = root / 'other-ed25519'
for path in (key, other):
    subprocess.run(('ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-f', str(path)),
                   check=True, timeout=10, capture_output=True)
reference = root / 'selected-key'
reference.symlink_to(key)
configuration = root / 'ssh.config'
base = (str(Path(sys.executable).parent / 'colab'), '--config', str(provider), 'ssh',
        '--session', 'private-session', '--proxy-mode', '--colab-internal-mode', 'cmd')

def configure(extra):
    proxy = shlex.join((*base, *extra))
    configuration.write_text('Host private-colab\n  HostName colab-runtime\n  User root\n'
        '  UserKnownHostsFile /dev/null\n  ProxyCommand ' + proxy + '\n')

def capture():
    return asyncio.run(ColabTransport.capture(provider, 'private-session', 'private-endpoint',
                                             'private-colab', configuration))

configure(('--identity', str(reference)))
binding = capture()
assert binding.identities[0].path == reference
assert binding.identities[0].physical == key
wire = FieldCodec.encode(binding)
(root / 'binding.json').write_text(json.dumps(wire))
assert FieldCodec.decode(ColabTransport, wire) == binding
from agent_comms.projects.remote_transport import ColabTransport as WireColabTransport

assert type(FieldCodec.decode(WireColabTransport, wire)) is ColabTransport
print('NATIVE_SERVED_WIRE_DECODE accepted', flush=True)
assert key.read_text() not in json.dumps(wire)
binding.require_shell(('ssh', '-F', str(configuration)), root)
print('EXPLICIT_IDENTITY_CAPTURE_AND_CODEC accepted; key contents absent from wire', flush=True)
reference.unlink()
reference.symlink_to(other)
try:
    binding.require_current()
except StorageDenied:
    print('RETARGETED_KEY denied', flush=True)
else:
    raise AssertionError('retargeted key reference accepted')
reference.unlink()
reference.symlink_to(key)
# The incoming scope cannot claim a different key reference than its actual configuration.
forged = replace(binding, identities=())
try:
    asyncio.run(forged.require_configuration())
except StorageDenied:
    print('FORGED_IDENTITY_WITNESS denied', flush=True)
else:
    raise AssertionError('forged identity witness accepted')
for label, extra in (
    ('RELATIVE_IDENTITY', ('--identity', 'relative-key')),
    ('MISSING_IDENTITY', ('--identity', str(root / 'missing-key'))),
    ('DUPLICATE_IDENTITY', ('--identity', str(key), '--identity', str(other))),
):
    configure(extra)
    try:
        capture()
    except StorageDenied:
        print(label, 'denied', flush=True)
    else:
        raise AssertionError(label + ' accepted')
configure(())
assert not capture().identities
print('SDK_DEFAULT_IDENTITY_CONFIGURATION unchanged', flush=True)
print(json.dumps({'root': str(root), 'remote_contact': False, 'key_copy': False,
                  'live_key_or_provider_store_read': False}), flush=True)
