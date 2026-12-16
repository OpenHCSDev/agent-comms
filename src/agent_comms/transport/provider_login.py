"""One writable UI connection's native login terminal, retired on disconnect."""

from __future__ import annotations

import asyncio
import codecs
import errno
from contextlib import AsyncExitStack
from dataclasses import dataclass

from aiohttp import WSMsgType, web

from agent_comms.execution.antigravity_acp_process import AntigravityAcpPool
from agent_comms.execution.config_options import ConfigOptions
from agent_comms.execution.login import LoginInvocation
from agent_comms.execution.native_arguments import ModelProvider
from agent_comms.execution.provider_account import DEFAULT_PROVIDER_ACCOUNT, LoginAction, SignInAction
from agent_comms.execution.pty_process import PtyProcess
from agent_comms.nominal.field_codec import FieldCodec
from agent_comms.transport.provider_login_wire import (
    ExitedLoginOutput,
    LoginGeometry,
    LoginTerminal,
    OpenProviderLogin,
    ProviderLoginInput,
    ProviderLoginOutput,
    TextLoginOutput,
)


@dataclass(frozen=True)
class ProviderLoginSession(LoginTerminal):
    process: PtyProcess
    viewer: web.WebSocketResponse

    @classmethod
    async def carry(cls, viewer: web.WebSocketResponse, configuration: ConfigOptions) -> None:
        opening = FieldCodec.decode(OpenProviderLogin, await viewer.receive_json())
        action_cls = LoginAction.member_named(opening.action) if opening.action else SignInAction
        if opening.provider == "antigravity":
            await AntigravityAcpPool.retire_account(opening.account)
            if opening.account == DEFAULT_PROVIDER_ACCOUNT:
                external = AntigravityAcpPool.external_antigravity_pids()
                if external:
                    pids_text = ", ".join(str(pid) for pid in external)
                    notice = (
                        f"[agent-comms] Note: another Antigravity (agy) process is running outside Comms "
                        f"(PIDs: {pids_text}). Close it before signing into 'default' so it cannot overwrite "
                        f"the refreshed OAuth token, or sign into a named account instead.\r\n"
                    )
                    await viewer.send_json(FieldCodec.encode(TextLoginOutput(notice)))
        storage = ModelProvider.configured(opening.provider).account_storage
        had_credentials = (
            action_cls.preserves_existing_credentials()
            and storage.has_credentials(opening.account)
        )
        try:
            invocation = LoginInvocation.for_config(
                configuration,
                opening.provider,
                account=opening.account,
                action=action_cls,
            )
            async with AsyncExitStack() as cleanup:
                process = await PtyProcess.acquire(
                    invocation.command,
                    env=invocation.env,
                    cwd=None,
                    width=opening.geometry.width,
                    height=opening.geometry.height,
                    cleanup=cleanup,
                )
                session = cls(process, viewer)
                async with asyncio.TaskGroup() as tasks:
                    inputs = tasks.create_task(session.read_inputs())
                    output = tasks.create_task(session.read_output())
                    exited = tasks.create_task(process.child.wait())
                    try:
                        done, _ = await asyncio.wait(
                            (inputs, exited), return_when=asyncio.FIRST_COMPLETED,
                        )
                        if inputs in done:
                            inputs.result()
                        else:
                            outcome = exited.result()
                            # An exited leader's descendants must not hold its slave
                            # open and keep either the terminal or credentials alive.
                            await process.child.stop()
                            await output
                            await session.send(ExitedLoginOutput(outcome))
                    finally:
                        inputs.cancel()
                        output.cancel()
                        exited.cancel()
        finally:
            storage.cleanup_unauthenticated(opening.account, had_credentials=had_credentials)

    async def send(self, output: ProviderLoginOutput) -> None:
        await self.viewer.send_json(FieldCodec.encode(output))

    async def read_inputs(self) -> None:
        async for frame in self.viewer:
            if frame.type is not WSMsgType.TEXT:
                raise ValueError("Provider login accepts declared JSON terminal records")
            await FieldCodec.decode(ProviderLoginInput, frame.json()).apply(self)

    async def read_output(self) -> None:
        decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        while True:
            try:
                chunk = await self.process.reader.read(65536)
            except OSError as error:
                if error.errno != errno.EIO:
                    raise
                # Linux reports PTY slave closure as EIO rather than EOF.
                chunk = b""
            if not chunk:
                if text := decoder.decode(b"", final=True):
                    await self.send(TextLoginOutput(text))
                return
            if text := decoder.decode(chunk):
                await self.send(TextLoginOutput(text))

    async def write(self, text: str) -> None:
        encoded = memoryview(text.encode("utf-8"))
        offset = 0
        while offset < len(encoded):
            written = await self.process.write(encoded[offset:])
            if not written:
                raise BrokenPipeError("The provider-login terminal stopped accepting input")
            offset += written

    def resize(self, geometry: LoginGeometry) -> None:
        self.process.resize(geometry.width, geometry.height)
