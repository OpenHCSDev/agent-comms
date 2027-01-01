"""Read the actual transport wire value with the host provider unavailable."""
import importlib.abc
import json
import sys
from pathlib import Path


class NoColabProvider(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname == 'colab_cli' or fullname.startswith('colab_cli.'):
            raise ModuleNotFoundError('Colab provider is absent in this reader', name=fullname)
        return None

sys.meta_path.insert(0, NoColabProvider())
from python_introspect.nominal.field_codec import FieldCodec

from agent_comms.planning.order_words import PlainText
from agent_comms.planning.orders import OperationScope, RemoteOperationScope
from agent_comms.projects.remote_transport import ColabTransport
from agent_comms.team import team_hud

binding = FieldCodec.decode(ColabTransport, json.loads(Path(sys.argv[1]).read_text()))
scope = RemoteOperationScope(operation=PlainText('Read declared remote transfer'),
                            targets=(Path('/workspace/personal-model'),), transport=binding)
wire = FieldCodec.encode(scope)
read = FieldCodec.decode(OperationScope, wire)
assert read == scope
assert read.instructions('private-operation')
assert not any(name == 'colab_cli' or name.startswith('colab_cli.') for name in sys.modules)
print('HUD_IMPORT_SCOPE_CODEC_AND_INSTRUCTIONS accepted without Colab SDK', flush=True)
print('WIRE_READER_CLASS', type(read.transport).__module__, flush=True)
