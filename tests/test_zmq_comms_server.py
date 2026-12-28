"""End-to-end tests for the shared zmqruntime comms server, unified CLI client, and live events."""

from __future__ import annotations

import socket
import threading
import time

import pytest
from formbridge.services.zmq_server_scan_service import ZMQServerScanService
from zmqruntime import EndpointStartupStatus, TransportMode, resolve_transport_mode

from agent_comms.registry.agent_settings_wire import ScopedSettingsProjection
from agent_comms.registry.thread_settings import CliTransportMode
from agent_comms.transport.served_tools.served import ServedRequest
from agent_comms.transport.tool_caller import HumanCaller
from agent_comms.transport.tools.settings_tools import (
    CommsAgentSettingsTool,
    CommsSetAgentSettingsTool,
)
from agent_comms.transport.zmq_comms_server import (
    CliAttachedEvent,
    CliDetachedEvent,
    CommsPongResponse,
    CommsZMQClient,
    CommsZMQConfig,
    CommsZMQServer,
    ToolExecutedEvent,
)


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    # Keep port + control_port_offset (1000) well inside TCP port range.
    return port if port < 60000 else 17790


def _start_server_thread(
    server: CommsZMQServer,
) -> tuple[threading.Thread, threading.Event]:
    stop = threading.Event()
    started = threading.Event()

    def _run() -> None:
        server.start()
        started.set()
        try:
            while server.is_running() and not stop.is_set():
                server.process_messages()
                time.sleep(0.005)
        finally:
            server.stop()

    thread = threading.Thread(target=_run, daemon=True)
    thread.start()
    assert started.wait(timeout=5.0)
    return thread, stop


@pytest.mark.parametrize(
    ("cli_mode", "expected_transport"),
    [
        (CliTransportMode.ZMQ_IPC, TransportMode.IPC),
        (CliTransportMode.ZMQ_TCP, TransportMode.TCP),
    ],
)
def test_zmq_comms_server_unified_cli_core_access_and_live_events(
    comms,
    cli_mode: CliTransportMode,
    expected_transport: TransportMode,
) -> None:
    transport = resolve_transport_mode(TransportMode(cli_mode.zmq_transport_name()))
    assert transport is expected_transport
    port = _free_port()
    config = CommsZMQConfig.for_root(comms.root, port=port)
    server = CommsZMQServer(
        comms,
        port=port,
        host="127.0.0.1",
        transport_mode=transport,
        config=config,
    )
    thread, stop = _start_server_thread(server)
    startup_statuses: list[EndpointStartupStatus] = []
    client = CommsZMQClient(
        comms.root,
        port=port,
        host="127.0.0.1",
        transport_mode=transport,
        config=config,
        connection_status_callback=startup_statuses.append,
        caller_thread="claude-cli-1",
    )
    try:
        # 1. ZMQServerScanService discovers the running comms server and returns PongResponse.
        scanner = ZMQServerScanService(
            config=config,
            host="127.0.0.1",
            transport_mode=transport,
            timeout_ms=1000,
        )
        snapshot = scanner.scan_ports((port,))
        assert len(snapshot.responses) == 1
        assert snapshot.responses[0].ready is True
        assert snapshot.responses[0].server == "CommsZMQServer"

        # 2. Client connects to existing server with live EndpointStartupStatus callbacks.
        assert client.connect_existing(timeout=3.0) is True
        assert client.is_connected() is True
        assert any(status.phase.value == "connected" for status in startup_statuses)

        # 3. Unified CLI attach / heartbeat updates live server state and broadcasts PUB event.
        attached = client.attach_cli("claude-cli-1", client_kind="claude", pid=4242)
        assert isinstance(attached, CommsPongResponse)
        assert attached.bus_root == str(comms.root)
        assert attached.connected_clis == ("claude-cli-1",)
        assert attached.active_executions == 1
        assert attached.workers is not None and attached.workers[0].status == "claude:claude-cli-1"

        heartbeated = client.heartbeat_cli("claude-cli-1", pid=4242)
        assert heartbeated.connected_clis == ("claude-cli-1",)

        # 4. The socket names its caller but proves nothing, so a CLI's call runs as its own
        # thread: an owner-only edit is refused, and a read sees what the owner set.
        settings = {"rule_gate.audit": "required", "thread.thinking_level": "low"}
        with pytest.raises(RuntimeError, match="human"):
            client.call(CommsSetAgentSettingsTool(scope="project::agent-comms", values=settings))
        ServedRequest.serving(
            CommsSetAgentSettingsTool(scope="project::agent-comms", values=settings)
        ).apply(comms, HumanCaller())

        read_back = client.call(
            CommsAgentSettingsTool(scope="project::agent-comms::thread::claude-cli-1")
        )
        assert isinstance(read_back, ScopedSettingsProjection)
        assert read_back.resolved["thread.thinking_level"].value == "low"
        assert read_back.resolved["rule_gate.audit"].value == "required"

        # 5. Detach clears connected CLI and emits CliDetachedEvent.
        detached = client.detach_cli("claude-cli-1", pid=4242)
        assert detached.connected_clis == ()
        assert detached.active_executions == 0

        # Drain live PUB/SUB events (give ZMQ socket a moment to deliver).
        events = []
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            events.extend(client.poll_events())
            if any(isinstance(ev, CliDetachedEvent) for ev in events):
                break
            time.sleep(0.02)
        assert any(
            isinstance(ev, CliAttachedEvent) and ev.thread_name == "claude-cli-1" for ev in events
        )
        assert any(
            isinstance(ev, ToolExecutedEvent)
            and ev.tool_name == "comms_set_agent_settings"
            and not ev.ok
            for ev in events
        )
        assert any(
            isinstance(ev, CliDetachedEvent) and ev.thread_name == "claude-cli-1" for ev in events
        )

        # 6. Graceful shutdown over control socket stops the server cleanly.
        shutdown = client.shutdown_server()
        assert shutdown.succeeded is True
        assert shutdown.acknowledged is True
        thread.join(timeout=3.0)
        assert not thread.is_alive()
    finally:
        client.disconnect()
        stop.set()
        thread.join(timeout=3.0)
