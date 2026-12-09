"""The session's existing hook/socket boundary; standard library only."""
from __future__ import annotations

import hashlib
import json
import os
import socket
import sys
import time
from abc import (
    ABC,
    abstractmethod,
)
from collections.abc import (
    Callable,
    Mapping,
    Sequence,
)
from dataclasses import (
    asdict,
    dataclass,
    field,
)
from pathlib import Path
from typing import ClassVar, Protocol

from agent_comms_hooks import (
    ClaudeHook,
    ClaudeHookProgram,
    HookRecord,
    LaunchedPrompt,
    SessionFailure,
)
from agent_comms_hooks.board import SessionWire
from agent_comms_hooks.process_claim import ProcessSingleton
from agent_comms_hooks.shell_commands import ConnectCommand


class SessionCommandError(RuntimeError, SessionFailure):
    """A session command could not complete."""


class NoSessionBridge(SessionCommandError):
    """No bridge holds this claim; its recovery command remains available."""

    def __init__(self, session: str) -> None:
        super().__init__(
            f'No session bridge is running for session {session}; its log names why it stopped. '
            'Tools keep working, but bus messages wait, Core records nothing and the deal is not '
            f'enforced until it is back. Start it with {ConnectCommand.program.name} '
            f'{ConnectCommand.command_name()} as a Bash call of its own: no pipe, redirection or '
            'second command. If a stuck bridge still holds the session, stop that process first.')


class HookBridgeUnavailable(RuntimeError, SessionFailure):
    """A bound session cannot answer its hook; it did not become unbound."""


@dataclass(frozen=True)
class HookAnswer(HookRecord, SessionWire):
    """The resident hook's output and process result, not another saved record."""

    request: ClassVar[str] = "hook-answer"
    timeout: ClassVar[float] = 30
    stdout: str = ""
    stderr: str = ""
    status: int = 0

    @classmethod
    def replied(cls, record: dict[str, object]) -> HookAnswer:
        member = record.pop(cls.family_discriminator)
        if member != cls.request:
            raise HookBridgeUnavailable(f"The session bridge refused the hook: {member}: {record!r}")
        return cls.decode(record)

    def print(self, program: type[ClaudeHookProgram]) -> None:
        sys.stdout.write(self.stdout)
        sys.stderr.write(self.stderr)
        if self.status:
            raise SystemExit(program.failure_status(self.status))


@dataclass(frozen=True)
class WatchRecord:
    bus: str
    root: str
    command: tuple[str, ...]
    base_state: Path

    @classmethod
    def decode(cls, bus: str, root: str, command: Sequence[str], base_state: str) -> WatchRecord:
        """Normalize the saved JSON array before constructing the immutable record."""
        return cls(bus, root, tuple(command), Path(base_state))

    def to_json(self) -> str:
        """The saved command carries its declared base directory as path text."""
        return json.dumps({**asdict(self), "base_state": str(self.base_state)})


@dataclass(frozen=True)
class SessionEndpoint:
    """One locator, shared by the lightweight hook and the kernel-held WatchClaim."""

    thread: str
    home: Path = field(default_factory=Path.home)

    @staticmethod
    def environment_session() -> str:
        """Claude exports the identity shared by its hooks, its bare Monitor command and
        every Bash call its subagents make."""
        session = os.environ.get("CLAUDE_CODE_SESSION_ID", "")
        if not session:
            raise ValueError("Claude did not export CLAUDE_CODE_SESSION_ID")
        return session

    @classmethod
    def directory(cls, home: Path) -> Path:
        return home / ".local/state/agent-comms/cli-watch"

    @classmethod
    def endpoints(cls, home: Path) -> tuple[Path, ...]:
        return tuple(sorted(cls.directory(home).glob("*.sock")))

    @property
    def path(self) -> Path:
        key = hashlib.sha256(self.thread.encode()).hexdigest()
        return self.directory(self.home) / f"{key}.lock"

    @property
    def claim(self) -> ProcessSingleton:
        return ProcessSingleton(self.path)

    @staticmethod
    def record_beside(claim: Path) -> Path:
        return claim.with_suffix(".record")

    @property
    def record_path(self) -> Path:
        return self.record_beside(self.path)

    def recorded(self) -> WatchRecord:
        return WatchRecord.decode(**json.loads(self.record_path.read_text()))

    def bindings(self) -> tuple[WatchRecord, ...]:
        """The bus thread this session is bound to, once it is enrolled; none before."""
        return self.session().bindings()

    @property
    def socket_path(self) -> Path:
        # sockaddr_un is short. This is the existing claim-derived address.
        return self.path.with_name(self.path.stem[:32] + ".sock")

    def session(self) -> HookSession:
        """An enrolled record establishes binding, not a successful socket connection.

        Live and lapsed enrolled claims are both bound. An unrecorded launch or a
        session never enrolled has no bus; the endpoint never guesses its role.
        """
        if self.record_path.exists():
            return BoundSession(self)
        return UnboundSession(self)

    def absent(self) -> HookSession:
        """The kernel distinguishes a held install swap from a lapsed enrolled bridge."""
        return SwappingSession(self) if self.claim.held_elsewhere() else AbsentSession(self)


class SocketWatch:
    """An absent unheld socket is down; both transport and watch control use this policy."""

    def await_socket(self, claim: SessionEndpoint, absent: OSError) -> None:
        raise NoSessionBridge(claim.thread) from absent


class HeldSocketWatch(SocketWatch):
    """An inherited claim stays held through an install's exec and its socket gap."""

    def await_socket(self, claim: SessionEndpoint, absent: OSError) -> None:
        time.sleep(.05)


class _WatchStateOwner[State](Protocol):
    def unbound_state(self, held: bool) -> State: ...
    def recorded_state(self, held: bool) -> State: ...


@dataclass(frozen=True)
class HookSession(SocketWatch, ABC):
    enrolled: ClassVar[bool] = False
    endpoint: SessionEndpoint

    def require_bound(self) -> None:
        raise HookBridgeUnavailable(
            f"Session {self.endpoint.thread} is bound to no bus thread; bind it to the bus first")

    def bindings(self) -> tuple[WatchRecord, ...]:
        """An unbound session supplies no enrolled record to the resident watch."""
        return ()

    def watch_state[State](self, watch: _WatchStateOwner[State], held: bool) -> State:
        return watch.unbound_state(held)

    @abstractmethod
    def invoke(self, program: type[SessionHookProgram], record: Mapping[str, object]) -> None: ...


class UnboundSession(HookSession):
    """A genuinely unenrolled session keeps the program's existing local answer."""

    def invoke(self, program: type[SessionHookProgram], record: Mapping[str, object]) -> None:
        program.unbound(record)


@dataclass(frozen=True)
class BoundSession(HookSession):
    enrolled: ClassVar[bool] = True

    def require_bound(self) -> None:
        """Enrollment is already established by this state; socket liveness is separate."""

    def bindings(self) -> tuple[WatchRecord, ...]:
        return (self.endpoint.recorded(),)

    def watch_state[State](self, watch: _WatchStateOwner[State], held: bool) -> State:
        return watch.recorded_state(held)

    def answer(self, program: type[ClaudeHookProgram], record: Mapping[str, object],
               *, timeout: float = HookAnswer.timeout) -> HookAnswer:
        """One request on the one resident socket; absence is handled by the session state."""
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as peer:
            peer.settimeout(timeout)
            peer.connect(str(self.endpoint.socket_path))
            peer.sendall(json.dumps({
                SessionWire.family_discriminator: program.wire_name(), "payload": record,
            }).encode() + b"\n")
            with peer.makefile("rb") as stream:
                raw = stream.readline()
        if not raw:
            # A bridge that accepted the connection and closed it is the install's socket gap, not
            # a dead endpoint: the swap wait retries this, a real outage ends in program.absent.
            raise ConnectionResetError("the bound session bridge closed without answering")
        return HookAnswer.replied(json.loads(raw))

    def invoke(self, program: type[SessionHookProgram], record: Mapping[str, object]) -> None:
        try:
            answer = self.answer(program, record, timeout=program.reply_wait)
        except (FileNotFoundError, ConnectionRefusedError):
            self.endpoint.absent().invoke(program, record)
            return
        except OSError as error:
            raise HookBridgeUnavailable(
                f"Bound session {self.endpoint.thread} cannot answer its hook: {error}"
            ) from error
        answer.print(program)


class AbsentSession(BoundSession):
    """Enrollment survives the outage; only the declared recovery command may bypass it."""

    def invoke(self, program: type[SessionHookProgram], record: Mapping[str, object]) -> None:
        program.absent(record, NoSessionBridge(self.endpoint.thread))


class SwappingSession(AbsentSession, HeldSocketWatch):
    """Wait briefly for the held claim's successor. A holder that never restores its socket is a
    stuck bridge, not a swap, and every tool call would otherwise pay this wait and then fail."""

    wait: ClassVar[float] = 5

    def invoke(self, program: type[SessionHookProgram], record: Mapping[str, object]) -> None:
        deadline = time.monotonic() + self.wait
        bound = BoundSession(self.endpoint)
        while time.monotonic() < deadline:
            try:
                answer = bound.answer(program, record, timeout=max(.001, deadline - time.monotonic()))
            except OSError as absent:
                # Every way an install's socket gap looks: missing, refused, timed out, reset. The
                # wait exists for exactly this, so it keeps asking until the deadline and then lets
                # the program answer alone; a gap is never reported as a failed tool call.
                try:
                    self.endpoint.absent().await_socket(self.endpoint, absent)
                except NoSessionBridge as lapsed:
                    program.absent(record, lapsed)
                    return
            else:
                answer.print(program)
                return
        program.absent(record, NoSessionBridge(self.endpoint.thread))


class SessionHookProgram(ClaudeHookProgram):
    """The boundary reads once, sends to the existing session, and prints its answer."""

    reply_wait: ClassVar[float] = HookAnswer.timeout
    """How long this program waits for the resident session's answer."""

    @classmethod
    def main(cls) -> None:
        try:
            record = LaunchedPrompt.carried(json.load(sys.stdin))
            hook = ClaudeHook.decode(record)
            SessionEndpoint(hook.session_id).session().invoke(cls, record)
        except SessionFailure as error:
            cls.refused(error)
        except (OSError, ValueError, KeyError, TypeError) as error:
            # Nobody wrote this one a report, and a notification program's own
            # failure status is lost if it reaches Python's default handler.
            cls.failed(error)


class UninstalledHookProgram(SessionHookProgram):
    """A resident or superseded hook program that never installs a separate CLI entry."""

    @classmethod
    def installation_members(cls) -> tuple[type[ClaudeHookProgram], ...]:
        return ()


class SkillText(UninstalledHookProgram):
    """Startup deals through the resident after launch, not through a parallel hook."""

    events = ("SessionStart",)
