from __future__ import annotations

import asyncio
import logging
import os
import pty
import termios
from collections.abc import Buffer, Mapping
from contextlib import AsyncExitStack
from dataclasses import dataclass
from io import FileIO

from agent_comms.execution.child_process import (
    AttachedChild,
    TerminalChildStdio,
    TerminalLifetime,
    join_retirement,
)


@dataclass(frozen=True)
class PtyProcess:
    """Complete acquired handles, scoped by the execution's AsyncExitStack."""

    child: AttachedChild
    master: FileIO
    reader: asyncio.StreamReader
    transport: asyncio.ReadTransport

    @classmethod
    async def acquire(
        cls,
        command: tuple[str, ...],
        *,
        env: Mapping[str, str],
        cwd,
        width: int,
        height: int,
        cleanup: AsyncExitStack,
        buffer_size: int = 128 * 1024,
    ):
        master, slave = pty.openpty()
        master_file = cleanup.enter_context(os.fdopen(master, "rb", 0))
        slave_file = cleanup.enter_context(os.fdopen(slave, "wb", 0))
        os.set_blocking(master, False)
        # The child can query its geometry immediately after exec.
        cls.resize_fd(master, width, height)

        reader = asyncio.StreamReader(buffer_size)
        protocol = asyncio.StreamReaderProtocol(reader)
        transport, _ = await asyncio.get_running_loop().connect_read_pipe(
            lambda: protocol,
            master_file,
        )
        cleanup.callback(transport.close)

        async def acquire_child():
            child = await AttachedChild.start(
                command,
                stdio=TerminalChildStdio(slave_file),
                lifetime=TerminalLifetime,
                env=env,
                cwd=cwd,
            )
            cleanup.push_async_callback(child.stop)
            return child

        spawn = asyncio.create_task(acquire_child())
        try:
            child = await asyncio.shield(spawn)
        except asyncio.CancelledError:
            # Register the SAME child before releasing its descriptors, even
            # when cancellation races the operating system's actual spawn.
            await join_retirement(spawn)
            raise
        slave_file.close()
        return cls(child, master_file, reader, transport)

    def resize(self, width: int, height: int):
        if self.master.closed:
            return
        try:
            self.resize_fd(self.master.fileno(), width, height)
        except OSError as error:
            logging.getLogger(__name__).debug("PTY resize skipped: %s", error)

    @staticmethod
    def resize_fd(fd: int, width: int, height: int):
        termios.tcsetwinsize(fd, (height, width))

    async def write(self, data: Buffer) -> int:
        # Nonblocking owned FD is consumed on this loop, not by a delayed
        # thread that could write to an unrelated reused descriptor.
        fd = self.master.fileno()
        loop = asyncio.get_running_loop()
        while True:
            try:
                return os.write(fd, data)
            except BlockingIOError:
                writable: asyncio.Future[None] = loop.create_future()
                loop.add_writer(fd, writable.set_result, None)
                try:
                    await writable
                finally:
                    loop.remove_writer(fd)

    def kill(self) -> None:
        self.child.force()

    async def close(self):
        """Hang up the terminal: the launched child stops, then the master closes.

        A process the child left behind (an interactive shell, a background job)
        can hold the slave open forever; the master's EOF must not wait for it.
        """
        await self.child.stop()
        self.transport.close()
