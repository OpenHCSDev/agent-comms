"""A remote call keeps the error owner's refusal and recovery roles."""

import pytest
from yarl import URL

from agent_comms.coordination.errors import (
    CoordinationReadUnavailable,
    DMPaintedBoundChanged,
    ReadAgain,
    Refused,
)
from agent_comms.errors import RelationViolationError
from agent_comms.storage.maintenance_barrier import MaintenanceHeldError
from agent_comms.transport.mcp_wire import ToolsCallReply, ToolsCallResult
from agent_comms.transport.remote_core import ConnectorObserverClosed, ServiceFailed
from agent_comms.ui_model.observation_wire import PeerClosed


@pytest.mark.parametrize('error,expected', [
    (MaintenanceHeldError('maintenance'), MaintenanceHeldError),
    (CoordinationReadUnavailable('busy source'), CoordinationReadUnavailable),
    # A declared error arrives as itself: a stale page read stays a reload (ReadAgain), which
    # the remote UI answers by reloading, never a failed call shown as an error.
    (DMPaintedBoundChanged(), DMPaintedBoundChanged),
    (Refused(3, 'no such channel'), Refused),
    (RuntimeError('broken service'), RelationViolationError),
])
def test_a_remote_failure_keeps_its_declared_recovery(error, expected):
    reply = ToolsCallReply(jsonrpc='2.0', id=1, result=ToolsCallResult.failed(error))
    with pytest.raises(expected, match=str(error)):
        reply.structured()


def test_a_remote_stale_page_read_is_the_read_again_a_ui_reloads_on():
    """Toad's page marking reloads on ReadAgain; over the connector the refusal must still be
    one (phone, 2026-12-02: three error notices for a page a new message had changed)."""
    reply = ToolsCallReply(jsonrpc='2.0', id=1, result=ToolsCallResult.failed(DMPaintedBoundChanged()))
    with pytest.raises(ReadAgain):
        reply.structured()


@pytest.mark.parametrize('ending', [PeerClosed(), ServiceFailed('original service traceback')])
def test_an_ended_observation_defers_reads_and_retains_its_report(ending):
    error = ConnectorObserverClosed(URL('https://core.example/observe'), ending)
    assert isinstance(error, CoordinationReadUnavailable)
    assert error.ending is ending
    assert ending.describe() in str(error)
