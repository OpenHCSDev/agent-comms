"""A UI's typed handle to a native terminal on Core's host."""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass

from aiohttp import ClientWebSocketResponse, WSMsgType

from agent_comms.nominal.field_codec import FieldCodec
from agent_comms.transport.terminal_wire import (
    TerminalGeometry,
    TerminalInputFrame,
    TerminalOutputFrame,
    ResizeTerminalInput,
    WriteTerminalInput,
)


@dataclass(frozen=True)
class TerminalClient:
    socket: ClientWebSocketResponse

    async def send(self, request: TerminalInputFrame) -> None:
        await self.socket.send_json(FieldCodec.encode(request))

    async def write(self, text: str) -> None:
        await self.send(WriteTerminalInput(text))

    async def resize(self, geometry: TerminalGeometry) -> None:
        await self.send(ResizeTerminalInput(geometry))

    async def outputs(self) -> AsyncIterator[TerminalOutputFrame]:
        async for frame in self.socket:
            if frame.type is not WSMsgType.TEXT:
                raise ValueError("Core returned an undeclared terminal frame")
            output = FieldCodec.decode(TerminalOutputFrame, frame.json())
            yield output
            if output.finished:
                return
        raise ConnectionError("Core closed the terminal before reporting its child outcome")
