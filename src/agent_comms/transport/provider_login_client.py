"""A UI's typed handle to the native provider-login terminal on Core's host."""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass

from aiohttp import ClientWebSocketResponse, WSMsgType

from agent_comms.nominal.field_codec import FieldCodec
from agent_comms.transport.provider_login_wire import (
    LoginGeometry,
    ProviderLoginInput,
    ProviderLoginOutput,
    ResizeLoginInput,
    WriteLoginInput,
)


@dataclass(frozen=True)
class ProviderLoginClient:
    socket: ClientWebSocketResponse

    async def send(self, request: ProviderLoginInput) -> None:
        await self.socket.send_json(FieldCodec.encode(request))

    async def write(self, text: str) -> None:
        await self.send(WriteLoginInput(text))

    async def resize(self, geometry: LoginGeometry) -> None:
        await self.send(ResizeLoginInput(geometry))

    async def outputs(self) -> AsyncIterator[ProviderLoginOutput]:
        async for frame in self.socket:
            if frame.type is not WSMsgType.TEXT:
                raise ValueError("Core provider login returned an undeclared terminal frame")
            output = FieldCodec.decode(ProviderLoginOutput, frame.json())
            yield output
            if output.finished:
                return
        raise ConnectionError("Core provider login closed before reporting its child outcome")
