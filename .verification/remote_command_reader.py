"""Read exact native-command scope in a cold provider-free HUD process."""
import importlib.abc
import json
import sys
from pathlib import Path


class AbsentProvider(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname == 'colab_cli' or fullname.startswith('colab_cli.'):
            raise ModuleNotFoundError('Provider unavailable in reader', name=fullname)
        return None

sys.meta_path.insert(0, AbsentProvider())
from python_introspect.nominal.field_codec import FieldCodec

from agent_comms.planning.orders import OperationScope, RemoteCommandOperationScope
from agent_comms.team import team_hud

wire = json.loads(Path(sys.argv[1]).read_text())
scope = FieldCodec.decode(OperationScope, wire)
assert isinstance(scope, RemoteCommandOperationScope)
assert FieldCodec.decode(OperationScope, FieldCodec.encode(scope)) == scope
for command in scope.commands:
    assert command in scope.instructions('private-command-operation')
assert not any(name == 'colab_cli' or name.startswith('colab_cli.') for name in sys.modules)
print('COLD_HUD_COMMAND_SCOPE_ROUNDTRIP_AND_INSTRUCTIONS accepted; provider absent', flush=True)
print('COMMANDS', len(scope.commands), flush=True)
