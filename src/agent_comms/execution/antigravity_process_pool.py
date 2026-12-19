"""Account-scoped process ownership, independent of the ACP event/backend implementation."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Hashable
from pathlib import Path
from weakref import WeakKeyDictionary


class AntigravityAccountProcess(ABC):
    """The two operations account retirement needs from its pooled process."""

    @abstractmethod
    def live_pid(self) -> int | None: ...

    @abstractmethod
    async def shutdown(self) -> None: ...

_by_runner: WeakKeyDictionary[object, dict[Hashable, AntigravityAccountProcess]] = (
    WeakKeyDictionary()
)


def managed_pids() -> set[int]:
    pids: set[int] = set()
    for by_account in list(_by_runner.values()):
        for proc in list(by_account.values()):
            pid = proc.live_pid()
            if pid is not None:
                pids.add(pid)
    return pids


def external_antigravity_pids() -> tuple[int, ...]:
    """Return PIDs of running ``agy`` processes not managed by this pool."""
    proc_root = Path("/proc")
    if not proc_root.is_dir():
        return ()
    managed = managed_pids()
    external: list[int] = []
    for entry in proc_root.iterdir():
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        if pid in managed:
            continue
        try:
            raw = (entry / "cmdline").read_bytes()
        except (FileNotFoundError, ProcessLookupError, PermissionError):
            continue
        parts = [part for part in raw.decode("utf-8", errors="ignore").split("\x00") if part]
        if not parts:
            continue
        exe = Path(parts[0]).name
        if exe == "agy" or any(Path(arg).name == "agy" for arg in parts[:2]):
            external.append(pid)
    return tuple(sorted(external))


async def retire_account(account: Hashable) -> int:
    """Stop every pooled ``agy acp`` process for ``account`` before re-auth/logout."""
    processes: list[AntigravityAccountProcess] = []
    for by_account in list(_by_runner.values()):
        proc = by_account.pop(account, None)
        if proc is not None:
            processes.append(proc)
    for proc in processes:
        await proc.shutdown()
    return len(processes)
