"""Scoped attachment retirement through original stores, sockets and ACP routing."""

import asyncio
import os

import pytest
from acp import RequestError
from acp.agent.router import build_agent_router
from acp.schema import SessionInfoUpdate

from agent_comms.comms import wire
from agent_comms.execution.acp import CommsAgent, CommsClient
from agent_comms.execution.process_platform import ProcessIdentity
from agent_comms.execution.questions import CancelledAnswer, PermissionQuestion
from agent_comms.nominal.field_codec import AcpSessionId
from agent_comms.projects.checkouts import Checkout
from agent_comms.registry.threads import NativeThread
from agent_comms.transport.native_tool_transport import AcpUpdateSink
from agent_comms.transport.owner_connection import NoControllerToken
from asked_person_fixture import run_permission_question
from conftest import installed_comms


class AttachmentClient(AcpUpdateSink):
    def __init__(self):
        self.updates = []
        self.entered = {name: asyncio.Event() for name in ("alpha", "beta")}
        self.release = asyncio.Event()
        self.retired = set()

    async def publish_update(self, *, session_id, update, **kwargs):
        self.updates.append((session_id, update))
        return True

    async def request_permission(self, *, session_id, **kwargs):
        self.entered[session_id].set()
        try:
            await self.release.wait()
            return {"outcome": {"outcome": "cancelled"}}
        finally:
            self.retired.add(session_id)


@pytest.mark.asyncio
async def test_close_retires_one_real_subscription_and_permission(tmp_path, monkeypatch):
    # This declared model catalogue avoids SDK/model discovery; no model runs.
    monkeypatch.setenv("AGENT_COMMS_AGENT_MODELS", "test/one")
    comms = installed_comms(tmp_path / "w")
    owner = CommsAgent(comms, auto_wake=False)
    client = CommsClient.with_unstable_protocol(comms, auto_wake=False)
    other = CommsClient.with_unstable_protocol(comms, auto_wake=False)
    callbacks = AttachmentClient()
    client.on_connect(callbacks)
    permissions = []
    try:
        for name in ("alpha", "beta"):
            project = tmp_path / name
            project.mkdir()
            thread = owner.sessions.declare_thread(str(project))
            await owner.sessions.bind_owned(thread, AcpSessionId(name))
            await client.sessions.attach_owner(thread, AcpSessionId(name))
        await other.sessions.attach_owner(comms.registry.require("alpha"), AcpSessionId("alpha"))
        alpha = client.sessions.proxies["alpha"]
        beta = client.sessions.proxies["beta"]
        retained_owner = comms.registry.require("alpha").require_process()
        selected = {}
        for name, proxy in (("alpha", alpha), ("beta", beta)):
            selected[name] = next(socket for socket in owner._runtime.clients[name]
                                  if socket.token == proxy.controller_token)
            permissions.append(asyncio.create_task(owner._runtime.ask(
                name, selected[name], run_permission_question())))
        async with asyncio.timeout(5):
            await asyncio.gather(*(event.wait() for event in callbacks.entered.values()))
        router = build_agent_router(client, use_unstable_protocol=client.use_unstable_protocol)
        assert (await client.initialize(1)).agent_capabilities.session_capabilities.close is not None
        result = await router("session/close", {"sessionId": "alpha"}, False)
        assert result == {}  # SDK normalize_result serializes the official response.
        assert "alpha" not in client.sessions.proxies
        assert client.sessions.proxies["beta"] is beta
        assert alpha.task.done() and not alpha._question_tasks and not alpha._requests
        assert callbacks.retired == {"alpha"}
        async with asyncio.timeout(5):
            # A permission whose controller closed is answered cancelled, as the server declares.
            assert await permissions[0] == CancelledAnswer()
        assert not permissions[1].done()
        assert comms.registry.require("alpha").require_process() == retained_owner
        assert retained_owner.alive() and comms.registry.status("alpha").running_items(True)
        assert {session: published.name for session, published in owner.sessions.published.items()} == {"alpha": "alpha", "beta": "beta"}
        assert other.sessions.proxies["alpha"].controller_token != NoControllerToken()
        assert owner._runtime.is_controller("beta", selected["beta"])
        await owner._runtime.publish_update(session_id="beta", update=SessionInfoUpdate(
            session_update="session_info_update", title="Still attached"))
        async with asyncio.timeout(5):
            while not any(name == "beta" and isinstance(update, SessionInfoUpdate)
                          and update.title == "Still attached"
                          for name, update in callbacks.updates):
                await asyncio.sleep(0)
        # Reloading the closed ID creates a new original subscription.
        await client.sessions.attach_owner(comms.registry.require("alpha"), AcpSessionId("alpha"))
        assert client.sessions.proxies["alpha"] is not alpha
    finally:
        callbacks.release.set()
        await client.shutdown()
        await other.shutdown()
        await asyncio.gather(*permissions, return_exceptions=True)
        await owner.shutdown()


@pytest.mark.asyncio
async def test_close_joins_unsent_request_and_capability_requires_claim(tmp_path):
    comms = wire(tmp_path / "w")
    comms.registry.declare(NativeThread('cold', frozenset(), Checkout(tmp_path), process_identity=ProcessIdentity.capture(os.getpid())))
    client = CommsClient.with_unstable_protocol(comms, auto_wake=False)
    identifier = AcpSessionId("cold")
    proxy = client._create_runtime_proxy(comms.registry.require("cold"), identifier)
    client.sessions.proxies[identifier] = proxy
    request = asyncio.create_task(proxy.request("clear_queue"))
    try:
        async with asyncio.timeout(5):
            while not proxy._requests:
                await asyncio.sleep(0)
        await client.close_session("cold")
        assert request.cancelled() and not proxy._requests
        assert comms.registry.status("cold").running_items(True)
        with pytest.raises(ConnectionError):
            await proxy.request("clear_queue")
        with pytest.raises(RequestError):
            await client.close_session("cold")
        for agent_type, unstable in ((CommsClient, False), (CommsAgent, True)):
            agent = agent_type(comms, auto_wake=False, use_unstable_protocol=unstable)
            try:
                assert (await agent.initialize(1)).agent_capabilities.session_capabilities.close is None
                with pytest.raises(RequestError):
                    await agent.close_session("cold")
            finally:
                await agent.shutdown()
    finally:
        await client.shutdown()
