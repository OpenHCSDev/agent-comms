"""Real scratch-bus connector/curl proof; no test doubles.

PYTHONPATH=src python -X faulthandler tests/verify_connector_live.py <owned-scratch>
The caller selects scratch; each subprocess run retires its temporary directory.
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
from pathlib import Path

from agent_comms.comms import wire
from agent_comms.messaging.bus import Bus
from agent_comms.projects.checkouts import Checkout
from agent_comms.registry.threads import NativeThread
from agent_comms.transport.connector_store import ConnectorStore
from connector_readiness import ConnectorReadiness


def curl_call(port, token, body, *, arguments=None):
    call = {"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {
        "name": "comms_send", "arguments": arguments if arguments is not None else {
            "to": "worker", "body": body}}}
    return subprocess.run([
        "curl", "--silent", "--show-error", "--max-time", "15", "-w", "\n%{http_code} %{time_total}\n",
        "-H", "Content-Type: application/json", "-H", f"Authorization: Bearer {token}",
        "--data", json.dumps(call), f"http://127.0.0.1:{port}/mcp",
    ], capture_output=True, text=True, check=True).stdout


def main(scratch: Path):
    scratch.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="live-", dir=scratch) as directory:
        base = Path(directory)
        root = base / "wire"
        root.mkdir(mode=0o700)
        Bus.install(Bus.path_in(root))
        comms = wire(root)
        for name in ("claude-ai", "worker"):
            comms.registry.declare(NativeThread(name, frozenset(), Checkout(base)))
        home = base / "home"
        store_root = home / ".local/state/agent-comms/connector"
        store_root.mkdir(mode=0o700, parents=True)
        store = ConnectorStore.at(store_root)
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        readiness = ConnectorReadiness()
        environment = readiness.environment({**os.environ, "HOME": str(home), "PYTHONUNBUFFERED": "1"})
        # Keep installed entrypoint and interpreter, changing only the source
        # path selected by the caller. Never publish or restart the live service.
        entrypoint = shutil.which("agent-comms-connector")
        error_path = base / "server.log"
        errors = error_path.open("w")
        service = subprocess.Popen([
            entrypoint, "serve", "--root", str(root), "--port", str(port),
        ], env=environment, stdout=subprocess.PIPE, stderr=errors, text=True)
        try:
            readiness.wait(service, port)
            with store.granted("scratch curl proof") as token:
                before = comms.bus.bus.revision()
                output = curl_call(port, token, "Fix the candidate now")
                response, status = output.strip().rsplit("\n", 1)
                assert status.split()[0] == "200"
                assert json.loads(response)["result"]["isError"] is False
                messages = comms.bus.inbox("worker").page.messages
                assert len(messages) == 1
                assert messages[0].sender == "claude-ai"
                assert messages[0].body == "Fix the candidate now"
                assert messages[0].seq > before
                read_command = [
                    shutil.which("agent-comms"), "--json", "--root", str(root), "tool",
                    "--tool", "comms_send_refusals", "--arguments",
                    json.dumps({"sender": "claude-ai"}),
                ]
                readback = subprocess.run(
                    read_command, env=environment, capture_output=True, text=True)
                assert readback.returncode == 0, readback.stdout + readback.stderr
                assert json.loads(readback.stdout)["refusals"] == []

                # Unknown destinations are still genuine refused sends. Exercise
                # the real connector path, not a fabricated refusal-table entry.
                before = comms.bus.bus.revision()
                output = curl_call(port, token, "", arguments={
                    "to": "#missing-channel", "body": "Fix this now",
                })
                response, status = output.strip().rsplit("\n", 1)
                result = json.loads(response)["result"]
                assert status.split()[0] == "200" and result["isError"] is True
                assert "Unknown channel" in response
                assert comms.bus.bus.revision() == before, "a refused send committed bytes"
                readback = subprocess.run(
                    read_command, env=environment, capture_output=True, text=True)
                assert readback.returncode == 0, readback.stdout + readback.stderr
                rows = json.loads(readback.stdout)["refusals"]
                assert len(rows) == 1, "each refused send must record exactly once"
                assert rows[0]["sender"] == "claude-ai"
                assert rows[0]["target"] == "#missing-channel"
                assert rows[0]["reason"] == json.loads(result["content"][0]["text"])["error"]
                assert rows[0]["refused_at_ms"] > 0
                output = curl_call(port, token, "", arguments={"unexpected": True})
                response, status = output.strip().rsplit("\n", 1)
                assert status.split()[0] == "200" and json.loads(response)["result"]["isError"]
                assert "Invalid comms_send arguments" in response
        finally:
            service.terminate()
            service.communicate(timeout=15)
            errors.close()
            readiness.close()


if __name__ == "__main__":
    main(Path(sys.argv[1]))
