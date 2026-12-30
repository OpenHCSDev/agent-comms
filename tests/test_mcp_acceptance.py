"""Opt-in real native Pi + MCP SDK + ACP + optional actual Toad acceptance.

AC_MCP_NATIVE_BIN names an explicitly prepared native Pi launcher. No installation,
real credentials or external provider is used. AC_MCP_TOAD_ADAPTER optionally names
an owner-supplied module exporting async-context-manager open_observer(case, path).
Without that adapter these tests prove the Pi/ACP path, NOT Toad rendering.
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import pty
import select
import shutil
import subprocess
import sys
import threading
import time
from contextlib import AsyncExitStack, asynccontextmanager, contextmanager
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from acp.schema import PromptRequest, TextContentBlock

from agent_comms.cli_verbs.rule_gate import RuleGateCliCommand
from agent_comms.comms import wire
from agent_comms.coordination.coordinator import Coordination
from agent_comms.execution.acp_extension import (
    McpClientAcknowledgementUpdate,
    TurnChangedUpdate,
    decode_updates,
)
from agent_comms.execution.child_process import SpawnedProcess
from agent_comms.execution.controller import NO_CONTROLLER
from agent_comms.execution.native_arguments import GivenArguments, GivenBinary
from agent_comms.installer.native_build_inputs import DetachedChildStdio
from python_introspect.nominal.field_codec import FieldCodec
from agent_comms.nominal.field_codec import AcpSessionId
from agent_comms.registry.thread_identity import (
    NoObservedTurn,
    TurnFence,
)
from agent_comms.team.pi_rule_gate import PiRedeal
from agent_comms.team.rule_deal import OffDealMode
from agent_comms.transport.native_tool_transport import AcpUpdateSink
from delivery_owner_fixture import canonical_agent

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX PTY acceptance")
TIMEOUT = 40


async def _before_prompt_ends(signal: asyncio.Event, prompt: asyncio.Task) -> None:
    """Wait for ``signal`` while the prompt runs. A prompt that ends first fails the case at
    once with its own error, instead of after the whole timeout as a bare TimeoutError."""
    waiter = asyncio.ensure_future(signal.wait())
    try:
        done, _ = await asyncio.wait(
            {waiter, prompt}, timeout=TIMEOUT, return_when=asyncio.FIRST_COMPLETED)
    finally:
        waiter.cancel()
    if waiter in done:
        return
    if prompt in done:
        raise AssertionError(f"the prompt ended before the permission ask: {prompt.result()!r}")
    raise TimeoutError(f"no permission ask within {TIMEOUT} s while the prompt still ran")


def _node_run(native_package, node, env, script, cwd, artifact):
    command = [
        node, "--no-global-search-paths",
        "--import", str(native_package / "dist/agent-comms-import-fence.mjs"),
        "--import", str(native_package / "dist/agent-comms-project-bootstrap.mjs"),
        "--input-type=module", "-e", script,
    ]
    child = outcome = None
    stdout = stderr = b""
    error = None
    try:
        with SpawnedProcess.launch(tuple(command), cwd=cwd, env=env,
                                   stdio=DetachedChildStdio(stdout=subprocess.PIPE,
                                                            stderr=subprocess.PIPE)) as child:
            try:
                stdout, stderr = child.process.communicate(timeout=15)
                outcome = child.reap()
            except subprocess.TimeoutExpired as failure:
                stdout, stderr = failure.stdout or b"", failure.stderr or b""
                raise
    except BaseException as failure:
        error = repr(failure)
        raise
    finally:
        artifact.with_suffix(".stdout").write_bytes(stdout)
        artifact.with_suffix(".stderr").write_bytes(stderr)
        artifact.with_suffix(".command.json").write_text(json.dumps({
            "argv": command, "cwd": str(cwd),
            "identity": FieldCodec.encode(child.identity) if child else None,
            "outcome": FieldCodec.encode(outcome) if outcome else None,
            "error": error, "output_complete": outcome is not None,
            "retired": child.retired if child else None,
            "remaining_groups": [FieldCodec.encode(member) for member in
                                 child.platform.group_members(child.identity)] if child else [],
        }, indent=2))
    assert outcome.successful, stderr.decode(errors="replace")
    return stdout.decode().strip()


def _prepare(root, native_package):
    package = native_package / "agent-comms-extensions" / "pi-mcp-client"
    node = shutil.which("node")
    assert node
    agent, project = root / "agent", root / "project"
    agent.mkdir()
    (project / ".pi").mkdir(parents=True)
    starts, calls = root / "server-starts", root / "server-calls"
    server = root / "fixture.mjs"
    sdk = package / "node_modules" / "@modelcontextprotocol" / "sdk" / "dist" / "esm"
    zod = package / "node_modules" / "zod" / "index.js"
    server.write_text(
        "import {appendFileSync} from 'node:fs';\n"
        f"import {{McpServer}} from {json.dumps((sdk / 'server/mcp.js').as_uri())};\n"
        f"import {{StdioServerTransport}} from {json.dumps((sdk / 'server/stdio.js').as_uri())};\n"
        f"import {{z}} from {json.dumps(zod.as_uri())};\n"
        f"appendFileSync({json.dumps(str(starts))}, String(process.pid)+'\\n');\n"
        "const server=new McpServer({name:'acceptance-fixture',version:'1.0.0'});\n"
        "server.registerTool('echo',{inputSchema:{message:z.string()}},async ({message})=>{\n"
        f"appendFileSync({json.dumps(str(calls))}, message+'\\n');\n"
        "return {content:[{type:'text',text:message}]};});\n"
        "await server.connect(new StdioServerTransport());\n"
    )
    declaration = {
        "id": "fixture",
        "enabled": True,
        "instructionsPolicy": "status-only",
        "transport": {"type": "stdio", "command": node, "args": [str(server)], "cwd": "project"},
    }
    document = json.dumps({"version": 1, "servers": [declaration]})
    (project / ".pi" / "mcp.json").write_text(document)
    env = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": str(root),
        "PI_CODING_AGENT_DIR": str(agent),
        "CI": "true",
        "NO_COLOR": "1",
        "PI_OFFLINE": "1",
        "AGENT_COMMS_AGENT_MODELS": "openrouter/z-ai/glm-5.3-flash",
    }
    api = native_package / "dist" / "index.js"
    _node_run(
        native_package,
        node,
        env,
        f"import {{ProjectTrustStore}} from {json.dumps(api.as_uri())};"
        f"new ProjectTrustStore({json.dumps(str(agent))}).set({json.dumps(str(project))},true);",
        project,
        root / "project-trust",
    )
    digest = _node_run(
        native_package,
        node,
        env,
        "import {declarationDigest,parseNativeConfig} from "
        f"{json.dumps((package / 'src/config.mjs').as_uri())};"
        f"console.log(declarationDigest(parseNativeConfig({json.dumps(document)}).servers[0]));",
        project,
        root / "mcp-declaration",
    )
    # Initial fixture setup uses the real package writer, never a Toad ledger.
    _node_run(
        native_package,
        node,
        env,
        "import {recordProjectDecision} from "
        f"{json.dumps((package / 'src/ledger-write.mjs').as_uri())};"
        f"await recordProjectDecision({{agentDir:{json.dumps(str(agent))},"
        f"projectRoot:{json.dumps(str(project))},declaration:{json.dumps(declaration)},decision:'approve'}});",
        project,
        root / "mcp-approval",
    )
    (agent / "settings.json").write_text(
        json.dumps(
            {
                "retry": {"enabled": False, "maxRetries": 0, "provider": {"maxRetries": 0}},
                "compaction": {"enabled": False},
            }
        )
    )
    return package, node, agent, project, digest, starts, calls, env


def _deny_via_simulated_user_pty(package, node, project, digest, env, artifact):
    """Acceptance-owned simulated user; never production auto-confirmation."""
    master, slave = pty.openpty()
    process = None
    output = bytearray()
    try:
        process = subprocess.Popen(
            [
                node,
                str(package / "bin/pi-mcp.mjs"),
                "trust",
                "deny",
                "--id",
                "fixture",
                "--digest",
                digest,
                "--project",
                str(project),
            ],
            stdin=slave,
            stdout=slave,
            stderr=slave,
            cwd=project,
            env=env,
            close_fds=True,
        )
        os.close(slave)
        slave = -1
        deadline, typed = time.monotonic() + 15, False
        while time.monotonic() < deadline:
            if not select.select([master], [], [], max(0, deadline - time.monotonic()))[0]:
                break
            try:
                chunk = os.read(master, 4096)
            except OSError:
                break
            if not chunk:
                break
            output.extend(chunk)
            assert len(output) <= 65536
            if not typed and b"to apply:" in output:
                os.write(master, f"deny:fixture:{digest}\n".encode())
                typed = True
        assert typed
        assert process.wait(timeout=3) == 0, output.decode(errors="replace")
        rows = [
            json.loads(line)
            for line in output.decode().splitlines()
            if line.startswith('{"version":')
        ]
        assert rows[-1]["applied"] is True
    finally:
        artifact.write_bytes(output)
        os.close(master)
        if slave >= 0:
            os.close(slave)
        if process is not None and process.poll() is None:
            process.kill()
            process.wait(timeout=3)


@contextmanager
def _mock_model(root, agent, receipt_seen, second_request, release_final):
    requests, errors = [], []
    guard_requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            guard_requests.append({"path": self.path, "host": self.headers.get("Host")})
            if self.path == "/guard-positive":
                self.send_response(200)
                self.send_header("Content-Length", "0")
            elif self.path == "/guard-redirect":
                self.send_response(302)
                self.send_header("Location", f"https://127.0.0.1:{self.server.server_port}/guard-target")
                self.send_header("Content-Length", "0")
            else:
                errors.append(f"Unexpected guard request: {self.path}")
                self.send_response(500)
                self.send_header("Content-Length", "0")
            self.end_headers()

        def do_POST(self):
            try:
                size = int(self.headers["Content-Length"])
                assert 0 < size < 1000000
                request = json.loads(self.rfile.read(size))
                requests.append(request)
                assert len(requests) <= 2, "Unexpected model retry/round"
                assert receipt_seen.wait(12), "Native live acknowledgement never reached ACP"
                if len(requests) == 1:
                    names = [tool["function"]["name"] for tool in request["tools"]]
                    name = next(name for name in names if name.startswith("mcp_fixture_echo_"))
                    delta = {
                        "role": "assistant",
                        "tool_calls": [
                            {
                                "index": 0,
                                "id": "echo-1",
                                "type": "function",
                                "function": {
                                    "name": name,
                                    "arguments": json.dumps({"message": "ACCEPTANCE_ECHO"}),
                                },
                            }
                        ],
                    }
                    finish = "tool_calls"
                else:
                    assert any(row["role"] == "tool" for row in request["messages"])
                    second_request.set()
                    assert release_final.wait(12), "Midturn evidence gate was not released"
                    delta, finish = {"role": "assistant", "content": "ACCEPTANCE_DONE"}, "stop"
                chunk = {
                    "id": f"local-{len(requests)}",
                    "object": "chat.completion.chunk",
                    "created": 12345,
                    "model": "z-ai/glm-5.3-flash",
                    "choices": [{"index": 0, "delta": delta, "finish_reason": None}],
                }
                terminal = {
                    **chunk,
                    "choices": [{"index": 0, "delta": {}, "finish_reason": finish}],
                    "usage": {"prompt_tokens": 100, "completion_tokens": 5, "total_tokens": 105},
                }
                body = (
                    "".join(f"data: {json.dumps(row)}\n\n" for row in [chunk, terminal])
                    + "data: [DONE]\n\n"
                ).encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            except Exception as error:
                errors.append(repr(error))
                self.send_error(500)

        def log_message(self, *_args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    origin = f"http://127.0.0.1:{server.server_port}"
    (agent / "models.json").write_text(
        json.dumps({"providers": {"openrouter": {"baseUrl": origin + "/v1"}}})
    )
    try:
        yield requests, errors, origin
    finally:
        receipt_seen.set()
        release_final.set()
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)
        (root / "model-requests.json").write_text(json.dumps(requests, indent=2))
        (root / "model-errors.json").write_text(json.dumps(errors))
        (root / "guard-http-requests.json").write_text(json.dumps(guard_requests, indent=2))


@asynccontextmanager
async def _observer(case, root):
    path = os.environ.get("AC_MCP_TOAD_ADAPTER")
    if not path:
        yield None
        return
    # The selected adapter owns its sibling test dependencies. Keep their
    # resolution in the same lifetime as its external open_observer contract.
    with pytest.MonkeyPatch.context() as imports:
        imports.syspath_prepend(str(Path(path).resolve().parent))
        spec = importlib.util.spec_from_file_location("mcp_toad_acceptance_adapter", path)
        assert spec and spec.loader
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        async with module.open_observer(case, root) as observer:
            yield observer


@pytest.mark.parametrize("case", ["allow", "no_controller", "revoke_midturn", "disconnect"])
async def test_real_pi_mcp_acp_link(case, tmp_path, monkeypatch, native_runtime_package):
    binary = os.environ.get("AC_MCP_NATIVE_BIN")
    if not binary:
        pytest.skip("Set AC_MCP_NATIVE_BIN to an explicitly prepared native Pi launcher")
    assert binary == "pi" or (Path(binary).is_absolute() and os.access(binary, os.X_OK))
    native_package = native_runtime_package.path
    package, node, agent, project, digest, starts, calls, env = _prepare(
        tmp_path, native_package
    )
    receipt_seen, second_request, release_final = (threading.Event() for _ in range(3))
    if case != "revoke_midturn":
        release_final.set()
    attachment_settled = asyncio.Event()
    attachment_turn = NoObservedTurn()
    updates, permissions = [], []
    entered, release = asyncio.Event(), asyncio.Event()
    task = proxy = owner = None
    (tmp_path / "launch.json").write_text(
        json.dumps(
            {
                "launcher": binary,
                "nativePackage": str(native_package),
                "package": str(package),
                "case": case,
            }
        )
    )
    async with _observer(case, tmp_path) as observer:
        with monkeypatch.context() as environment, _mock_model(
            tmp_path, agent, receipt_seen, second_request, release_final
        ) as (
            requests,
            errors,
            origin,
        ):
            env.update(
                OPENROUTER_API_KEY="offline-fixture-no-real-key",
                AGENT_COMMS_NATIVE_ORIGIN=origin,
            )
            if observer is not None:
                # The mounted observer already selected its isolated UI paths.
                for key in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME"):
                    if key in os.environ:
                        env[key] = os.environ[key]
            environment.setattr(os, "environ", env)
            # The unchanged origin guard has its own retained SDK qualification.
            # These four cases exercise MCP/ACP under that committed policy.
            args = [
                "--offline",
                "--no-extensions",
                "--no-skills",
                "--no-prompt-templates",
                "--no-themes",
                "--no-context-files",
                "--no-builtin-tools",
                "--provider",
                "openrouter",
                "--model",
                "z-ai/glm-5.3-flash",
                "-e",
                str(package),
            ]
            retirement = AsyncExitStack()
            try:
                owner = canonical_agent(
                    wire(tmp_path / "wire"),
                    agent_bin=GivenBinary(binary),
                    agent_args=GivenArguments(tuple(args)),
                    
                    auto_wake=False,
                )
                retirement.push_async_callback(owner.shutdown)

                env.update(
                    AGENT_COMMS_ROOT=str(owner._comms.root),
                    AGENT_COMMS_NATIVE_CONFIG_DIR=str(agent),
                )

                owner_turn_ended = asyncio.Event()

                class Audit(AcpUpdateSink):
                    """The owner's passive log; it outlives any attachment, so it also sees
                    the turn end after the controlling attachment is gone."""

                    async def publish_update(self, session_id, update):
                        row = {
                            "sessionId": session_id,
                            "update": update.model_dump(mode="json", by_alias=True, exclude_none=True),
                        }
                        updates.append(row)
                        for fact in decode_updates(row["update"].get("_meta")):
                            if isinstance(fact, TurnChangedUpdate) and receipt_seen.is_set() \
                                    and not fact.state.active.phase.busy:
                                owner_turn_ended.set()
                        return True

                class Attachment(AcpUpdateSink):
                    async def publish_update(self, session_id, update):
                        nonlocal attachment_turn
                        update = update.model_dump(mode="json", by_alias=True, exclude_none=True)
                        if observer:
                            await observer.session_update(session_id=session_id, update=update)
                        for fact in decode_updates(update.get("_meta")):
                            if isinstance(fact, McpClientAcknowledgementUpdate):
                                # The original response gate belongs to this
                                # attachment, after any mounted observer has
                                # consumed the acknowledgement. Passive owner logging
                                # cannot attest that the live view received it.
                                receipt_seen.set()
                            if isinstance(fact, TurnChangedUpdate):
                                thread, claim = owner._comms.registry.live_owner_with_claim(
                                    owner.sessions.require(session_id)
                                )
                                observed = fact.state.active.observed_turn(
                                    fact.state.finished, thread.turn_identity, claim,
                                )
                                if fact.state.active.phase.busy:
                                    if attachment_turn == NoObservedTurn():
                                        attachment_turn = observed
                                    else:
                                        assert observed == attachment_turn
                                elif attachment_turn != NoObservedTurn():
                                    assert observed == attachment_turn
                                    attachment_settled.set()
                        return True

                    async def request_permission(self, **kwargs):
                        permissions.append(kwargs)
                        entered.set()
                        answer = (
                            await observer.request_permission(**kwargs)
                            if observer
                            else {"outcome": {"outcome": "selected", "optionId": "allow-once"}}
                        )
                        await release.wait()
                        return answer

                owner.on_connect(Audit())  # Passive evidence sink, never a permission controller.
                session = await owner.new_session(cwd=str(project), mcp_servers=[])
                session_id = FieldCodec.decode(AcpSessionId, session.session_id)
                # These cases test MCP, not the rule deal: binding dealt the session, and
                # the product's own switch turns its gate off, keeping the deal's evidence.
                # test_pi_rule_gate's dealt-session case refuses an McpToolCall like any tool.
                RuleGateCliCommand(
                    stem=PiRedeal.of(owner._comms, owner._comms.registry.require(
                        owner.sessions.require(session_id))).stem,
                    mode=OffDealMode,
                ).apply(owner._comms)
                attached = canonical_agent(owner._comms, auto_wake=False)
                retirement.push_async_callback(attached.shutdown)
                attached.on_connect(Attachment())
                proxy = attached._create_runtime_proxy(
                    owner._comms.registry.require(session_id), session_id)
                retirement.push_async_callback(proxy.close)
                await proxy.subscribe()
                assert not attachment_settled.is_set()  # Initial idle replay is not this turn.
                if case == "no_controller":
                    context = owner._runtime.controller.set(NO_CONTROLLER)
                    try:
                        task = asyncio.create_task(
                            owner.prompt(
                                session_id,
                                [TextContentBlock(type="text", text="Run fixture echo once.")],
                            )
                        )
                    finally:
                        owner._runtime.controller.reset(context)
                else:
                    task = asyncio.create_task(
                        proxy.request(
                            "prompt",
                            request=PromptRequest(
                                session_id=session_id,
                                prompt=[
                                    TextContentBlock(type="text", text="Run fixture echo once.")
                                ],
                            ),
                        )
                    )
                    await _before_prompt_ends(entered, task)
                    assert (await Coordination.run_worker(partial(
                        owner.turns.turn_state, session_id
                    ))).active.phase.busy
                    if case == "revoke_midturn":
                        await asyncio.to_thread(
                            _deny_via_simulated_user_pty,
                            package,
                            node,
                            project,
                            digest,
                            env,
                            tmp_path / "pty-deny.log",
                        )
                        assert (await Coordination.run_worker(partial(
                            owner.turns.turn_state, session_id
                        ))).active.phase.busy  # Genuine mid-turn denial.
                    elif case == "disconnect":
                        if observer:
                            # Receipt of the RPC is not proof that the user saw
                            # an Ask. The UI adapter signals only after mounting.
                            await asyncio.wait_for(observer.permission_presented.wait(), 5)
                        await proxy.close()  # Actual controlling Unix-socket attachment loss.
                        if observer:
                            await observer.disconnected()
                    release.set()
                    if case == "revoke_midturn":
                        assert await asyncio.to_thread(second_request.wait, 12)
                        current = await Coordination.run_worker(partial(
                            owner.turns.turn_state, session_id
                        ))
                        assert current.active.phase.busy
                        # The final model response is still held at localhost:
                        # connection retirement cannot be Pi turn shutdown.
                        for pid in map(int, starts.read_text().splitlines()):
                            with pytest.raises(ProcessLookupError):
                                os.kill(pid, 0)
                        (tmp_path / "midturn-retired.json").write_text(
                            json.dumps(
                                {
                                    "turnId": current.active.id,
                                    "finalModelResponseHeld": True,
                                    "mcpPidsAbsent": True,
                                }
                            )
                        )
                        release_final.set()
                if case == "disconnect":
                    # Closing the attachment cancels its own in-flight request
                    # (OwnerConnection.close); the owner's turn runs on to its end.
                    with pytest.raises(asyncio.CancelledError):
                        await task
                    await asyncio.wait_for(owner_turn_ended.wait(), TIMEOUT)
                else:
                    result = await asyncio.wait_for(task, TIMEOUT)
                    await asyncio.wait_for(attachment_settled.wait(), 5)
                    stop_reason = (
                        result.get("stopReason") if isinstance(result, dict) else result.stop_reason
                    )
                    assert stop_reason == "end_turn", updates
                assert not errors, errors
                assert len(requests) == 2
                assert len(permissions) == (0 if case == "no_controller" else 1)
                assert calls.exists() == (case == "allow")
                if calls.exists():
                    assert calls.read_text().splitlines() == ["ACCEPTANCE_ECHO"]
                active, receipts, settlements = NoObservedTurn(), [], []
                for row in updates:
                    assert row["sessionId"] == session_id
                    for fact in decode_updates(row["update"].get("_meta")):
                        if isinstance(fact, TurnChangedUpdate):
                            thread, claim = owner._comms.registry.live_owner_with_claim(
                                owner.sessions.require(session_id)
                            )
                            observed = fact.state.active.observed_turn(
                                fact.state.finished, thread.turn_identity, claim,
                            )
                            if fact.state.active.phase.busy:
                                if active == NoObservedTurn():
                                    active = observed
                                else:
                                    assert observed == active
                            elif active != NoObservedTurn():
                                assert observed == active
                                settlements.append(fact.state)
                                active = NoObservedTurn()
                        if isinstance(fact, McpClientAcknowledgementUpdate):
                            assert active != NoObservedTurn()
                            assert active == TurnFence(
                                thread.turn_identity, fact.turn_id, claim,
                            )
                            receipts.append(fact.acknowledgement)
                assert (
                    active == NoObservedTurn() and len(settlements) == len(receipts) == 1
                ), updates
                assert [FieldCodec.encode(server) for server in receipts[0].servers] == [
                    {
                        "id": "fixture",
                        "scope": "project",
                        "state": "ready",
                        "calls": "confirm",
                        "tools": 1,
                        "resources": 0,
                        "prompts": 0,
                    }
                ]
                (tmp_path / "evidence.json").write_text(
                    json.dumps(
                        {
                            "case": case,
                            "toadAdapter": observer is not None,
                            "modelRequests": len(requests),
                            "permissionRequests": len(permissions),
                            "receiptCount": len(receipts),
                            "receiptBeforeSettlement": True,
                            "executedMcpCalls": 1 if calls.exists() else 0,
                            "controllingSocketDisconnected": case == "disconnect",
                            "midturnRetirement": case == "revoke_midturn",
                        },
                        indent=2,
                    )
                )
                if case == "revoke_midturn":
                    # Must be reaped by package revalidation BEFORE Pi shutdown (`retirement.aclose()`).
                    reap_deadline = time.monotonic() + 3.0
                    for pid in map(int, starts.read_text().splitlines()):
                        while time.monotonic() < reap_deadline:
                            try:
                                os.kill(pid, 0)
                            except ProcessLookupError:
                                break
                            await asyncio.sleep(0.05)
                        with pytest.raises(ProcessLookupError):
                            os.kill(pid, 0)
            finally:
                release.set()
                release_final.set()
                receipt_seen.set()
                try:
                    if task and not task.done():
                        task.cancel()
                        await asyncio.gather(task, return_exceptions=True)
                finally:
                    try:
                        await retirement.aclose()
                    finally:
                        (tmp_path / "acp-updates.json").write_text(json.dumps(updates, indent=2))
                        if starts.exists():
                            fin_deadline = time.monotonic() + 3.0
                            for pid in map(int, starts.read_text().splitlines()):
                                while time.monotonic() < fin_deadline:
                                    try:
                                        os.kill(pid, 0)
                                    except ProcessLookupError:
                                        break
                                    await asyncio.sleep(0.05)
                                with pytest.raises(ProcessLookupError):
                                    os.kill(pid, 0)
