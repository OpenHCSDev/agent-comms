"""Native child startup resources and readiness bounds."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path

from python_introspect.nominal.field_codec import boundary_decoder

from agent_comms.execution.native_pi import NativePiRpcLaunch
from agent_comms.execution.process_identity import NoProcess
from agent_comms.execution.process_platform import ProcessState
from agent_comms.execution.publication_measurements import PublicationMeasurements


class SessionLoad(ABC):
    """The observed session size owns its startup allowance and diagnostics."""

    @property
    @abstractmethod
    def diagnostic(self) -> dict[str, int]: ...

    @property
    @abstractmethod
    def summary(self) -> str: ...

    @abstractmethod
    def extra_steps(self, step_bytes: int) -> int: ...

    @classmethod
    @boundary_decoder
    def capture(cls, session_file: str | None) -> SessionLoad:
        if session_file is None:
            return UnmeasuredSessionLoad()
        try:
            return MeasuredSessionLoad(Path(session_file).stat().st_size)
        except FileNotFoundError:
            return UnmeasuredSessionLoad()


class UnmeasuredSessionLoad(SessionLoad):
    summary = "unknown"

    @property
    def diagnostic(self) -> dict[str, int]:
        return {}

    def extra_steps(self, step_bytes: int) -> int:
        return 0


@dataclass(frozen=True)
class MeasuredSessionLoad(SessionLoad):
    size: int

    @property
    def diagnostic(self) -> dict[str, int]:
        return {"session_bytes": self.size}

    @property
    def summary(self) -> str:
        return str(self.size)

    def extra_steps(self, step_bytes: int) -> int:
        return max(0, (self.size - 1) // step_bytes)


@dataclass(frozen=True)
class NativeStartupPolicy:
    # A cold extension can initialize a local stdio server before Pi answers get_state, and cold
    # starts share the CPU: 29 starting together on two busy cores under coverage ran 30.7 s.
    # This bound finds a hung Pi; it must not time the scheduler.
    readiness_seconds: float = 60.0
    readiness_step_bytes: int = 8 * 1024 * 1024
    readiness_step_seconds: float = 2.0
    readiness_max_seconds: float = 85.0

    def readiness_timeout(
        self, session_load: SessionLoad, *, base_seconds: float
    ) -> float:
        """Bound get_state wait by saved-session size, not the model/turn clock.

        A cold Pi parses the entire saved JSONL before responding. Allow two
        extra seconds for each full 8 MiB beyond the first 8 MiB, up to the
        maximum. Missing/unreadable sessions retain the base bound.
        """
        extra_steps = session_load.extra_steps(self.readiness_step_bytes)
        return min(
            self.readiness_max_seconds, base_seconds + extra_steps * self.readiness_step_seconds,
        )


NATIVE_STARTUP_POLICY = NativeStartupPolicy()


@dataclass
class NativeStartup:
    """Acquisition diagnostics shared by one operation, never send authority."""

    root: Path
    measurements: PublicationMeasurements = field(default_factory=PublicationMeasurements, kw_only=True)
    native_process: ProcessState = field(default_factory=NoProcess, init=False)

    @classmethod
    def for_launch(
        cls, launch: NativePiRpcLaunch,
    ) -> NativeStartup:
        return cls(launch.root)
