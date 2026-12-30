"""Entrypoints import their APIs, not the package root's former catalog."""
import json
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.parametrize("entrypoint", ["agent_comms.ui_model.observation", "agent_comms.cli"])
def test_entrypoint_keeps_catalog_out_and_thread_lookup_seals_backends(entrypoint):
    source = Path(__file__).parents[1] / "src"
    program = f"""
import importlib, json, sys
sys.path.insert(0, {str(source)!r})
importlib.import_module({entrypoint!r})
from agent_comms.registry.threads import Thread
from agent_comms.execution.agent_backend import AgentBackend, NewThreadBackend
print(json.dumps({{
    'catalog_loaded': 'agent_comms.transport.served_tools.served' in sys.modules,
    'sealed': AgentBackend._sealed,
    'default': NewThreadBackend.selected().declared_name,
}}))
"""
    completed = subprocess.run(
        [sys.executable, "-I", "-c", program], capture_output=True, text=True, check=True,
    )
    assert json.loads(completed.stdout) == {
        "catalog_loaded": False,
        "sealed": True,
        "default": "pi_native",
    }


def test_saved_tool_record_acquires_its_family_without_package_bootstrap():
    source = Path(__file__).parents[1] / "src"
    program = f"""
import sys
sys.path.insert(0, {str(source)!r})
from dataclasses import dataclass
from agent_comms.nominal.field_codec import GoalId
from python_introspect.nominal.field_codec import FieldCodec
goal_id = GoalId.mint()
from agent_comms.transport.tool_declaration import ToolDeclaration
from agent_comms.transport.tools.sidebar import CommsServedRootTool
assert 'agent_comms.transport.served_tools.served' not in sys.modules
FieldCodec.encode(CommsServedRootTool())
@dataclass(frozen=True)
class SavedTool:
    tool: ToolDeclaration | None
record = FieldCodec.decode(SavedTool, {{'tool': {{
    'tool': 'comms_edit_goal', 'goal_id': str(goal_id), 'text': 'retained text'
}}}})
assert record.tool.declared_name == 'comms_edit_goal'
assert record.tool.goal_id == goal_id
assert record.tool.text == 'retained text'
assert 'agent_comms.transport.served_tools.served' not in sys.modules
assert 'agent_comms.comms' not in sys.modules
assert 'agent_comms.coordination.coordinator' not in sys.modules
assert 'agent_comms.installer.runtime_resolution' not in sys.modules
assert not any(m == 'packaging' or m.startswith('packaging.') for m in sys.modules)
"""
    subprocess.run([sys.executable, "-I", "-c", program], check=True, capture_output=True, text=True)
