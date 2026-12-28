"""Systemd unit definitions and the resource slice shared by agent launches."""

from __future__ import annotations

import multiprocessing
from abc import ABC, abstractmethod
from pathlib import Path
from typing import ClassVar


class SystemdUnit(ABC):
    """A user unit declares the definition the resident manager installs."""

    unit: ClassVar[str]

    @classmethod
    def unit_file(cls, home: Path) -> Path:
        return home / ".config/systemd/user" / cls.unit

    @classmethod
    def required_units(cls) -> tuple[type[SystemdUnit], ...]:
        return ()

    @classmethod
    @abstractmethod
    def unit_text(cls, arguments: tuple[str, ...]) -> str: ...


class AgentsSlice(SystemdUnit):
    """Cap aggregate agent CPU and memory, leaving a desktop resource budget."""

    unit = "agents.slice"
    reserved: ClassVar[int] = 2
    memory_high: ClassVar[str] = "75%"
    memory_max: ClassVar[str] = "85%"
    memory_swap_max: ClassVar[str] = "4G"
    background_run_memory_max: ClassVar[str] = "60%"

    owner_initialization_capacity: ClassVar[int] = 2

    @classmethod
    def unit_text(cls, arguments: tuple[str, ...] = ()) -> str:
        count = multiprocessing.cpu_count()
        return (
            f"[Slice]\n"
            f"CPUQuota={(count - cls.reserved) * 100}%\n"
            f"CPUWeight=50\n"
            f"MemoryAccounting=yes\n"
            f"MemoryHigh={cls.memory_high}\n"
            f"MemoryMax={cls.memory_max}\n"
            f"MemorySwapMax={cls.memory_swap_max}\n"
        )

    @classmethod
    def require_current(cls) -> None:
        """Require the actual kernel placement, not a requested launch flag."""
        paths = (Path(line.split(":", 2)[2])
                 for line in Path("/proc/self/cgroup").read_text().splitlines())
        if not any(cls.unit in path.parts for path in paths):
            raise RuntimeError(f"Integration must run inside {cls.unit}")

    @classmethod
    def run_prefix(cls) -> tuple[str, ...]:
        return (
            "systemd-run", "--user", "--quiet", "--collect",
            "--expand-environment=no", f"--slice={cls.unit}",
        )
