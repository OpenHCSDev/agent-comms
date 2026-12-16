from __future__ import annotations

import re
import signal
from abc import abstractmethod
from collections.abc import Callable
from dataclasses import dataclass

from metaclass_registry.declared_family import DeclaredFamily

from agent_comms.nominal.field_codec import DisclosedRecord


class OrderCheckFailedError(ValueError):
    """A completed order check did not prove its expected result."""


class CheckPrinted(DisclosedRecord, DeclaredFamily, affix="Printed"):
    """The count printed by a child, or the absence of an integer."""

    @staticmethod
    def decoded(stdout: bytes) -> CheckPrinted:
        counts = re.findall(r"\d+", stdout.decode(errors="replace"))
        return CountPrinted(int(counts[-1])) if counts else NoIntegerPrinted()

    @abstractmethod
    def unproven(self, command: str, expected: int) -> tuple[str, ...]: ...

    @abstractmethod
    def distance(self, expected: int) -> CheckPrinted: ...

    @abstractmethod
    def plus(self, amount: int) -> CheckPrinted: ...

    @abstractmethod
    def require(self, expected: object) -> None: ...


@dataclass(frozen=True)
class CountPrinted(CheckPrinted):
    count: int

    def distance(self, expected: int) -> CheckPrinted:
        return CountPrinted(abs(self.count - expected))

    def plus(self, amount: int) -> CheckPrinted:
        return CountPrinted(self.count + amount)

    def require(self, expected: object) -> None:
        if self.count:
            raise OrderCheckFailedError(f"The order check is {self.count} away from {expected}.")

    def unproven(self, command: str, expected: int) -> tuple[str, ...]:
        return ((f"Check already prints {self.count} before any work: `{command}` proves nothing; "
                 "write a check that fails now",) if self.count == expected else ())


@dataclass(frozen=True)
class NoIntegerPrinted(CheckPrinted):
    def distance(self, expected: int) -> CheckPrinted:
        return self

    def plus(self, amount: int) -> CheckPrinted:
        return self

    def require(self, expected: object) -> None:
        raise OrderCheckFailedError(
            f"The order check cannot prove {expected}: it printed no integer.")

    def progress(self, command: str) -> str:
        return f"; check prints no integer: {command}"

    def unproven(self, command: str, expected: int) -> tuple[str, ...]:
        return ("the check printed no integer; use grep -c PATTERN FILE or ... | wc -l",)


class NoCountYetPrinted(NoIntegerPrinted):
    """An unfinished child contributes no count, including digits in partial stdout."""

    def require(self, expected: object) -> None:
        raise ValueError(f"The order check has no count yet; cannot prove {expected}.")

    def unproven(self, command: str, expected: int) -> tuple[str, ...]:
        return (f"the check has no count yet: `{command}` did not finish",)

    def progress(self, command: str) -> str:
        return "; no count yet"


class ChildOutcome(DeclaredFamily, affix="Outcome"):

    def report_shutdown(self, output, failure) -> None:
        pass

    def report_forced(self, report: Callable[[str], None]) -> None:
        pass

    def report_stopped(self, report: Callable[[], None], stop_exits: frozenset[int]) -> None:
        """Only a signal, or a program's declared stop exit, ends a child as stopped."""

    def fork_failure(self, interrupted_consequence: Callable[[], str]) -> str:
        return ""

    def printed_count(self, stdout: bytes) -> CheckPrinted:
        return NoCountYetPrinted()

    @property
    @abstractmethod
    def summary(self) -> str: ...

    @property
    @abstractmethod
    def successful(self) -> bool: ...

    def require_success(self, failure: Callable[[], Exception]) -> None:
        raise failure()

    @classmethod
    def from_returncode(cls, code: int) -> ChildOutcome:
        return SignaledOutcome(-code) if code < 0 else ExitedOutcome(code)


@dataclass(frozen=True)
class ExitCodeSummary:
    """A process exit outcome carrying its integer exit code and summary."""

    code: int

    @property
    def summary(self) -> str:
        return f"exited with code {self.code}"


@dataclass(frozen=True)
class ExitedOutcome(ExitCodeSummary, ChildOutcome):
    def printed_count(self, stdout: bytes) -> CheckPrinted:
        return CheckPrinted.decoded(stdout)

    def report_stopped(self, report: Callable[[], None], stop_exits: frozenset[int]) -> None:
        if self.code in stop_exits:
            report()

    @property
    def successful(self) -> bool:
        return self.code == 0

    def require_success(self, failure: Callable[[], Exception]) -> None:
        if self.code:
            raise failure()


class InterruptedForkOutcome(ChildOutcome):
    """A killed helper may leave its native writer locks behind."""

    def fork_failure(self, interrupted_consequence: Callable[[], str]) -> str:
        return interrupted_consequence()


class UnsuccessfulChildOutcome(ChildOutcome, declared_name=None):
    """A child process outcome that did not exit cleanly with code zero."""

    @property
    def successful(self) -> bool:
        return False


class InterruptedUnsuccessfulOutcome(UnsuccessfulChildOutcome, InterruptedForkOutcome, declared_name=None):
    """Unsuccessful child outcome from interruption."""


@dataclass(frozen=True)
class SignaledOutcome(InterruptedUnsuccessfulOutcome):
    signal_number: int

    def report_stopped(self, report: Callable[[], None], stop_exits: frozenset[int]) -> None:
        report()

    @property
    def summary(self) -> str:
        return f"stopped by {signal.Signals(self.signal_number).name}"


@dataclass(frozen=True)
class TimedOutOutcome(InterruptedUnsuccessfulOutcome):
    termination: ChildOutcome

    def report_shutdown(self, output, failure) -> None:
        output.record_failure(failure)

    @property
    def summary(self) -> str:
        return f"timed out; {self.termination.summary}"


@dataclass(frozen=True)
class ForcedStopOutcome(ChildOutcome):
    """At least one member required the forced stage, even if leader exited."""
    termination: ChildOutcome

    @property
    def summary(self) -> str:
        return self.termination.summary

    @property
    def successful(self) -> bool:
        return self.termination.successful

    def require_success(self, failure: Callable[[], Exception]) -> None:
        self.termination.require_success(failure)

    def report_forced(self, report: Callable[[str], None]) -> None:
        report(self.summary)


@dataclass(frozen=True)
class FailedToStartOutcome(UnsuccessfulChildOutcome):
    error: str

    @property
    def summary(self) -> str:
        return f"failed to start: {self.error}"


@dataclass(frozen=True)
class DetachedExitOutcome(UnsuccessfulChildOutcome):
    """Exit observed; a non-parent cannot claim an exit code."""

    @property
    def summary(self) -> str:
        return "exited; status unavailable"
