from __future__ import annotations

from abc import abstractmethod
from collections.abc import Generator, Sequence
from contextlib import nullcontext
from pathlib import Path
from typing import BinaryIO

from agent_comms.execution.native_records import NativeRecord
from agent_comms.execution.native_session_reopen import PiSessionId
from agent_comms.execution.session_cut import ReadsPublicationRevision



def reverse_records(
    path: Path, before: int, *, floor: int = 0, stream=None
) -> Generator[tuple[int, int, bytes]]:
    """Scan offsets in fixed chunks, then read each complete record exactly once.

    Record size is independent of scan-buffer size. In particular, images/tool
    output exceeding a buffer are neither dropped nor repeatedly concatenated.
    """
    with (path.open("rb") if stream is None else nullcontext(stream)) as stream:
        position = end = before
        while position > floor:
            count = min(position - floor, 65536)
            position -= count
            stream.seek(position)
            block = stream.read(count)
            stop = len(block)
            while (boundary := block.rfind(b"\n", 0, stop)) >= 0:
                start = position + boundary + 1
                stop = boundary
                if start == end:
                    continue
                stream.seek(start)
                yield start, end, stream.read(end - start)
                end = start
        if end > floor:
            stream.seek(max(0, floor - 1))
            if floor == 0 or stream.read(1) == b"\n":
                stream.seek(floor)
                yield floor, end, stream.read(end - floor)


def record_end(stream: BinaryIO, size: int) -> int:
    """The end of the last newline-terminated record within the first ``size`` bytes."""
    position = size
    while position > 0:
        count = min(position, 65536)
        stream.seek(position - count)
        boundary = stream.read(count).rfind(b"\n")
        if boundary >= 0:
            return position - count + boundary + 1
        position -= count
    return 0


class ReadsNativeInputs(ReadsPublicationRevision):
    """The original native file supplies its session identity and input ancestry."""

    path: Path

    @property
    @abstractmethod
    def session_id(self) -> PiSessionId | None: ...

    @abstractmethod
    def inputs_for(self, records: Sequence[NativeRecord], *, floor: int = 0) -> tuple[NativeRecord, ...]: ...
