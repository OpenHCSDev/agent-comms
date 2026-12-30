from __future__ import annotations

import json
import signal
import socket
from abc import ABC, abstractmethod
from collections import deque
from collections.abc import Iterable, Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Self

from metaclass_registry.declared_family import DeclaredFamily

from agent_comms.cli_bridges.monitor import InspectSession, PauseSession, SessionInformation
from agent_comms.cli_bridges.session_watch import (
    SessionConnectionClosed,
    SessionRequestTimeout,
    WatchClaim,
)
from agent_comms.execution.child_process import Platform
from agent_comms.execution.launch_runtime import LaunchRuntime
from agent_comms.execution.process_platform import ProcessIdentity
from agent_comms.installer.refusals import UpgradeRefused
from agent_comms.nominal.compact_text import ReportLines
from python_introspect.nominal.field_codec import FieldCodec
from agent_comms_hooks.watch import SessionCommandError


class ConfirmableBridge(ABC):
    @abstractmethod
    def confirm(self) -> BridgeResume: ...


class ResumableBridge(ABC):
    @abstractmethod
    def release(self) -> ConfirmableBridge: ...

    def require_paused(self) -> None:  # noqa: B027 - default hook
        """A pause the bridge acknowledged, or one with nothing left to pause, refuses nothing."""


@dataclass(frozen=True)
class BridgeResume(ResumableBridge, ConfirmableBridge, ReportLines, DeclaredFamily, affix="Bridge"):
    name: str

    def release(self) -> Self:
        return self

    def confirm(self) -> Self:
        return self

    def failures(self) -> tuple[UnresumedBridge, ...]:
        """A bridge that came back, or whose owner left, fails nothing."""
        return ()


class UnresumedBridge(BridgeResume, ValueError):
    """A bridge that should have come back on the new runtime and did not."""

    def failures(self) -> tuple[UnresumedBridge, ...]:
        return (self,)

    def __str__(self) -> str:
        return "\n".join(self.lines())


@dataclass(frozen=True)
class ResumedBridge(BridgeResume):
    from_runtime: LaunchRuntime
    to_runtime: LaunchRuntime

    def lines(self) -> tuple[str, ...]:
        return (f"Session bridge {self.name}: {self.from_runtime.prefix} -> "
                f"{self.to_runtime.prefix}",)


@dataclass(frozen=True)
class UnacknowledgedPause(UnresumedBridge):
    """A bridge that never answered pause may still hold bus resources: install refuses."""

    socket: Path
    timeout: float
    paused: PausedSessionBridge = field(compare=False, repr=False)

    def require_paused(self) -> None:
        raise UpgradeRefused(str(self))

    def release(self) -> Self:
        """The bridge may still be closing its bus resources; its runtime waits in the socket
        for the ready it writes once they close, so it resumes instead of staying stopped.
        The refusal stands."""
        self.paused.release()
        return self

    def lines(self) -> tuple[str, ...]:
        return (f"Session bridge {self.name} at {self.socket} did not acknowledge pause "
                f"within {self.timeout:g} s",)


class StoppedBridge(BridgeResume):
    """Nothing is left serving the claim, which is all a pause asks: no failure."""


@dataclass(frozen=True)
class StartingBridge(BridgeResume):
    """Handed its runtime and not serving yet: it resumes on its own, or at its session's next
    start. An install never waits on a peer; the team and the bus stay behind it otherwise."""

    runtime: LaunchRuntime

    def lines(self) -> tuple[str, ...]:
        return (f"Session bridge {self.name}: handed {self.runtime.prefix}; resumes on its own",)


@dataclass(frozen=True)
class OwnerExitedBridge(StoppedBridge):
    def lines(self) -> tuple[str, ...]:
        return (f"Session bridge {self.name}: owner exited; left stopped",)


@dataclass(frozen=True)
class ExitedBridge(StoppedBridge):
    """Its socket closed unanswered and its own process has exited."""

    def lines(self) -> tuple[str, ...]:
        return (f"Session bridge {self.name}: bridge exited during pause; left stopped",)


@dataclass(frozen=True)
class ReplacedBridge(UnresumedBridge):
    observed: ProcessIdentity
    current: ProcessIdentity

    def lines(self) -> tuple[str, ...]:
        return (f"Session bridge {self.name}: process or owner changed "
                f"({self.observed} -> {self.current}); re-arm this bridge",)


@dataclass(frozen=True)
class UnobservedBridge(UnresumedBridge):
    reason: str

    def lines(self) -> tuple[str, ...]:
        return (f"Session bridge {self.name}: new runtime was not observed "
                f"({self.reason}); re-arm this bridge",)


@dataclass(frozen=True)
class SessionBridge:
    """A live endpoint's own description, captured before install stops anything."""

    claim: WatchClaim
    observed: SessionInformation

    @classmethod
    def running(cls, home: Path) -> tuple[SessionBridge, ...]:
        bridges = []
        for endpoint in WatchClaim.endpoints(home):
            try:
                observed = InspectSession().information(endpoint)
            except (FileNotFoundError, ConnectionRefusedError):
                # A bridge may exit after enumeration, leaving its old socket behind.
                continue
            claim = WatchClaim(observed.transcript.stem, home)
            if claim.socket_path != endpoint:
                raise ValueError("Session endpoint reported a different claim identity")
            bridges.append(cls(claim, observed))
        return tuple(sorted(bridges, key=lambda bridge: bridge.claim.thread))

    def pause(self, resources: ExitStack) -> ResumableBridge:
        if not self.observed.owner.alive():
            if self.observed.process.alive():
                self.observed.process.signal(signal.SIGTERM)
            return OwnerExitedBridge(self.claim.thread)
        self.observed.owner.require_alive()
        request = PauseSession(owner=self.observed.owner, process=self.observed.process)
        peer = resources.enter_context(request.connection(self.claim.socket_path))
        stream = resources.enter_context(peer.makefile('rb'))
        paused = PausedSessionBridge(self, peer)
        try:
            request.read_reply(stream)
        except SessionRequestTimeout:
            return UnacknowledgedPause(self.claim.thread, self.claim.socket_path,
                                       request.reply_timeout, paused)
        except SessionConnectionClosed:
            return self.closed(paused, request.reply_timeout)
        return paused

    def closed(self, paused: PausedSessionBridge, timeout: float) -> ResumableBridge:
        """A socket closed unanswered: stopped once its own process has exited, otherwise the
        live process may still hold bus resources and the pause stays unacknowledged."""
        Platform.current().wait_any_exited((self.observed.process,), timeout)
        if self.observed.process.alive():
            return UnacknowledgedPause(self.claim.thread, self.claim.socket_path, timeout, paused)
        return ExitedBridge(self.claim.thread)


@dataclass
class SessionBridgeResumes:
    """Every bridge an install paused. One failed resume cancels neither another resume nor
    the install steps after it: each outcome is reported, then the install exits non-zero."""

    paused: deque[ResumableBridge] = field(default_factory=deque)
    released: deque[ConfirmableBridge] = field(default_factory=deque)
    outcomes: list[BridgeResume] = field(default_factory=list)

    @contextmanager
    def holding(self, bridges: Iterable[SessionBridge]) -> Iterator[None]:
        """Each paused peer keeps its socket until released. Every exit releases and confirms
        what is still paused, so no bridge waits on a runtime that never comes."""
        with ExitStack() as resources:
            try:
                for bridge in bridges:
                    self.paused.append(bridge.pause(resources))
                    self.paused[-1].require_paused()
                yield
            finally:
                self.release()
                self.confirm()

    def release(self) -> None:
        """Give every paused peer its selected runtime before waiting for any successor."""
        while self.paused:
            self.released.append(self.paused[0].release())
            self.paused.popleft()

    def confirm(self) -> None:
        """Consume each released peer once, retaining outcomes for the terminal report."""
        while self.released:
            self.outcomes.append(self.released[0].confirm())
            self.released.popleft()

    @property
    def failures(self) -> tuple[UnresumedBridge, ...]:
        return tuple(error for outcome in self.outcomes for error in outcome.failures())

    def lines(self) -> tuple[str, ...]:
        return tuple(line for outcome in self.outcomes for line in outcome.lines())

    def require_resumed(self) -> None:
        failures = self.failures
        if failures:
            raise ExceptionGroup('Session bridges not resumed', failures)


@dataclass(frozen=True)
class PausedSessionBridge(ResumableBridge):
    bridge: SessionBridge
    peer: socket.socket

    def release(self) -> ConfirmableBridge:
        runtime = LaunchRuntime.installed()
        observed = self.bridge.observed
        name = self.bridge.claim.thread
        if not observed.owner.alive():
            return OwnerExitedBridge(name)
        try:
            self.peer.sendall((json.dumps(FieldCodec.encode(runtime)) + '\n').encode())
        except OSError as error:
            return UnobservedBridge(name, f"{type(error).__name__}: {error}")
        return ReleasedSessionBridge(self.bridge, runtime)


@dataclass(frozen=True)
class ReleasedSessionBridge(ConfirmableBridge):
    """A peer already given its runtime; its successor can start while install continues."""

    bridge: SessionBridge
    runtime: LaunchRuntime

    def confirm(self) -> BridgeResume:
        """The claim says whether the successor is still starting: its lock outlives the exec
        and is released only when the process exits, so no deadline guesses it."""
        observed = self.bridge.observed
        claim = self.bridge.claim
        runtime = self.runtime
        try:
            current = InspectSession().information(claim.socket_path)
        except (FileNotFoundError, ConnectionRefusedError):
            if claim.claim.held_elsewhere():
                return StartingBridge(claim.thread, runtime)
            return UnobservedBridge(claim.thread, f"process exited before serving {runtime.prefix}")
        except (OSError, SessionCommandError) as error:
            return UnobservedBridge(claim.thread, f"{type(error).__name__}: {error}")
        if current.process != observed.process or current.owner != observed.owner:
            return ReplacedBridge(claim.thread, observed.process, current.process)
        if current.runtime.prefix != runtime.prefix:
            return UnobservedBridge(
                claim.thread, f"observed {current.runtime.prefix}, expected {runtime.prefix}")
        return ResumedBridge(claim.thread, observed.runtime, current.runtime)
