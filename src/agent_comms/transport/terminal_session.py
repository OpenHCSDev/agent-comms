"""The original Core-hosted PTY and its typed terminal channel."""

import asyncio
import codecs
import errno
from contextlib import AsyncExitStack
from dataclasses import dataclass

from aiohttp import WSMsgType, web
from python_introspect.nominal.field_codec import FieldCodec

from agent_comms.execution.pty_process import PtyProcess
from agent_comms.execution.terminal_invocation import TerminalInvocation
from agent_comms.transport.terminal_wire import (
    ExitedTerminalOutput,
    TerminalGeometry,
    TerminalInputFrame,
    TerminalInputTarget,
    TerminalOutputFrame,
    TextTerminalOutput,
)


@dataclass(frozen=True)
class TerminalSession(TerminalInputTarget):
    """A native terminal session, independent of the policy that launched it."""

    process: PtyProcess
    viewer: web.WebSocketResponse

    @classmethod
    async def launch(
        cls,
        viewer: web.WebSocketResponse,
        invocation: TerminalInvocation,
        geometry: TerminalGeometry,
    ) -> None:
        async with AsyncExitStack() as cleanup:
            process = await PtyProcess.acquire(
                invocation.argv,
                env=invocation.environment(),
                cwd=invocation.working_directory(),
                width=geometry.width,
                height=geometry.height,
                cleanup=cleanup,
            )
            session = cls(process, viewer)
            async with asyncio.TaskGroup() as tasks:
                inputs = tasks.create_task(session.read_inputs())
                output = tasks.create_task(session.read_output())
                exited = tasks.create_task(process.child.wait())
                try:
                    done, _ = await asyncio.wait(
                        (inputs, exited),
                        return_when=asyncio.FIRST_COMPLETED,
                    )
                    if inputs in done:
                        inputs.result()
                    else:
                        outcome = exited.result()
                        # Descendants must not retain the slave after its leader exits.
                        await process.child.stop()
                        await output
                        await session.send(ExitedTerminalOutput(outcome))
                finally:
                    inputs.cancel()
                    output.cancel()
                    exited.cancel()

    async def send(self, output: TerminalOutputFrame) -> None:
        await self.viewer.send_json(FieldCodec.encode(output))

    async def read_inputs(self) -> None:
        async for frame in self.viewer:
            if frame.type is not WSMsgType.TEXT:
                raise ValueError("A terminal accepts declared JSON input records")
            await FieldCodec.decode(TerminalInputFrame, frame.json()).apply(self)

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
                    await self.send(TextTerminalOutput(text))
                return
            if text := decoder.decode(chunk):
                await self.send(TextTerminalOutput(text))

    async def write(self, text: str) -> None:
        encoded = memoryview(text.encode("utf-8"))
        offset = 0
        while offset < len(encoded):
            written = await self.process.write(encoded[offset:])
            if not written:
                raise BrokenPipeError("The terminal stopped accepting input")
            offset += written

    def resize(self, geometry: TerminalGeometry) -> None:
        self.process.resize(geometry.width, geometry.height)
