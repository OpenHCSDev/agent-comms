"""Resolve the actual saved wire binding through normal native tool discovery."""
import asyncio
import json
import sys
from pathlib import Path, PurePosixPath

from agent_comms.transport.tool_denial import StorageDenied
from python_introspect.nominal.field_codec import FieldCodec

from agent_comms.planning.order_words import PlainText
from agent_comms.planning.orders import OperationScope, RemoteOperationScope
from agent_comms.projects.remote_transport import ColabTransport, RemoteWriteTarget
from agent_comms.transport.tool_request import ServedRequest

# No provider implementation is imported by this application: the native serving
# boundary acquires it through its existing declared-tool discovery.
ServedRequest.acquire_declarations()
read = FieldCodec.decode(ColabTransport, json.loads(Path(sys.argv[1]).read_text()))
print('NATIVE_DISCOVERY_CLASS', type(read).__module__, flush=True)
# The fixture deliberately changed configuration after its saved first capture.
# Capture today's fixture before accepting an operation against it.
binding = asyncio.run(type(read).capture(read.store.path, read.name, read.endpoint,
                                       read.alias, read.configuration.path))
scope = RemoteOperationScope(operation=PlainText('Upload through the native transport owner'),
                            targets=(Path('/workspace/personal-model'),), transport=binding)
scope.prepare_authority()
restored = FieldCodec.decode(OperationScope, FieldCodec.encode(scope))
restored.prepare_authority()
shell = ('ssh', '-F', str(binding.configuration.path))
restored.require_remote(RemoteWriteTarget(binding.alias, PurePosixPath('/workspace/personal-model/data')),
                        shell, binding.configuration.path.parent)
print('NATIVE_SCOPE_ACCEPTANCE_ROUNDTRIP_AND_RECEIVER accepted', flush=True)
for label, host, root in (
    ('OUTSIDE_ROOT', binding.alias, '/workspace/other/data'),
    ('FOREIGN_HOST', 'not-the-bound-host', '/workspace/personal-model/data'),
):
    try:
        restored.require_remote(RemoteWriteTarget(host, PurePosixPath(root)),
                                shell, binding.configuration.path.parent)
    except StorageDenied:
        print(label, 'denied', flush=True)
    else:
        raise AssertionError(label + ' accepted')
print('REMOTE_CONTACT false', flush=True)
