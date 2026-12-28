"""A runtime request that fails answers with its failure instead of dropping the connection,
whose caller could then only report "outcome unknown"."""

from __future__ import annotations

import asyncio
import json
from contextlib import nullcontext
from functools import partial
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_comms.execution.owner_protocol import OwnerLine
from agent_comms.nominal.field_codec import FieldCodec
from agent_comms.transport.runtime_server import RuntimeServer, ServedRuntimeRequest


class CrashingRequest:
    """The 2026-11-30 worker host: its first decode of a thread raised RuntimeError."""

    holder = SimpleNamespace(selected=nullcontext)

    async def bind(self, server, reader, client):
        raise RuntimeError("dictionary changed size during iteration")


def test_an_unexpected_failure_is_answered(tmp_path: Path, monkeypatch) -> None:
    decode = FieldCodec.decode

    def decoded(target, data, *args, **kwargs):
        return CrashingRequest() if target is ServedRuntimeRequest else decode(target, data, *args, **kwargs)

    monkeypatch.setattr(FieldCodec, "decode", decoded)
    server = SimpleNamespace(clients=SimpleNamespace(disconnect=lambda client: None))
    address = str(tmp_path / "runtime.sock")
    loop_errors: list[dict] = []

    async def exchange() -> bytes:
        asyncio.get_running_loop().set_exception_handler(lambda loop, context: loop_errors.append(context))
        listener = await asyncio.start_unix_server(partial(RuntimeServer.handle, server), path=address)
        async with listener:
            reader, writer = await asyncio.open_unix_connection(address)
            writer.write(json.dumps({"request": "any"}).encode() + b"\n")
            await writer.drain()
            line = await reader.readline()
            writer.close()
            await asyncio.sleep(0)
            return line

    line = asyncio.run(exchange())
    assert line, "the connection closed with no reply: the caller's outcome is unknown"
    with pytest.raises(Exception, match="dictionary changed size during iteration"):
        OwnerLine.read(line).reply()
    # The fault stays loud on the server's side too.
    assert any("dictionary changed size" in str(context.get("exception")) for context in loop_errors)
