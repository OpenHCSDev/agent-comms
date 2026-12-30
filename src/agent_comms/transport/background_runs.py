"""Background runs: work a thread starts detached and is told about when it ends.

A run is a record in a durable store. A shell command and a deferred tool call are the two
members of one family: each names the process whose life is the run's, where its output goes
and where it stands. A run is running, then ended, then being told to its thread, then told;
a telling that fails leaves the run untold and raises, so the next touch tries again. One
watcher waits for a run's end; every tool touch first recovers the runs a bridge restart
left behind, so a run that outlives its bridge is watched again and one that ended in the
meantime is told.
"""

from __future__ import annotations

import json
import math
import os
import threading
import time
import uuid
from abc import abstractmethod
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, replace
from functools import partial
from os import SEEK_END
from pathlib import Path
from typing import ClassVar, Self

from metaclass_registry.declared_family import DeclaredFamily

from agent_comms.coordination.errors import CommandFailure
from agent_comms.execution.child_outcome import ExitCodeSummary
from agent_comms.execution.child_process import (
    BoundedScope,
    OutlivesLauncherLifetime,
    ResidentManager,
    Platform,
    SpawnedProcess,
)
from agent_comms.execution.launch_runtime import LaunchRuntime
from agent_comms.execution.process_platform import ProcessIdentity
from agent_comms.installer.native_build_inputs import DetachedChildStdio
from agent_comms.messaging.channel_targets import ThreadTarget
from python_introspect.nominal.field_codec import FieldCodec, NullMember, PresentMember
from python_introspect.nominal.lifecycle import LifecycleState
from python_introspect.nominal.lifecycle_capability import Terminal
from agent_comms.registry.activity import WakesThreadActivity
from agent_comms.registry.agent_settings_wire import AgentSettingsAccess
from agent_comms.registry.registry_document import RegistrySnapshot
from agent_comms.registry.registry_provenance import RegistryProvenance
from agent_comms.registry.thread_identity import ThreadIncarnation
from agent_comms.storage.file_append import AppendedBytes, FileAppendCursor
from agent_comms.storage.locked_store import (
    DependentLockedStore,
    DocumentChange,
    DocumentRetirement,
)
from agent_comms.task_attachments.owner_notices import BackgroundRunNotice
from agent_comms.transport.branch_files import (
    BackgroundRunFile,
    BackgroundRunLogFile,
)
from agent_comms.transport.bus_context import BusBackedStore, BusContext
from agent_comms.transport.tool_result import ToolResult
from agent_comms.storage.locked_store import RuntimePatternFile
from agent_comms.storage.store_files import AtomicFile

TAIL_BYTES = 2000
KILL_GRACE = 30.0
RETENTION = 24 * 3600


@dataclass(frozen=True)
class RunOutcome(DeclaredFamily, affix="Outcome"):
    """How a run ended, and when."""

    at: float

    @property
    @abstractmethod
    def summary(self) -> str:
        """The outcome as its thread reads it, after the words 'Background run ID'."""


@dataclass(frozen=True)
class ExitedOutcome(ExitCodeSummary, RunOutcome):
    pass


@dataclass(frozen=True)
class KilledOutcome(RunOutcome):
    @property
    def summary(self) -> str:
        return "hit its deadline and was killed"


@dataclass(frozen=True)
class ReturnedOutcome(RunOutcome):
    @property
    def summary(self) -> str:
        return "returned its result"


@dataclass(frozen=True)
class RaisedOutcome(RunOutcome):
    @property
    def summary(self) -> str:
        return "failed"


@dataclass(frozen=True)
class GoneOutcome(RunOutcome):
    @property
    def summary(self) -> str:
        return "is gone: its process ended without leaving an outcome"


@dataclass(frozen=True)
class RunState(DeclaredFamily, LifecycleState, affix="State"):
    """Where a run stands. Each member answers what a store touch does with a run in it,
    so the store asks the state and tests none."""

    @property
    @abstractmethod
    def summary(self) -> str: ...

    def recovered(self, run: BackgroundRun) -> RunState:
        """This state as a touch finds it now, for a run no watcher here holds."""
        return self

    def still_running(self) -> bool:
        """Whether the run has not ended: a view lists running runs first."""
        return False

    def running_entries(self, run: BackgroundRun) -> tuple[BackgroundRun, ...]:
        return ()

    def completion_entries(self, run: BackgroundRun) -> tuple[BackgroundRun, ...]:
        """Completed work whose owning input transport has not consumed it."""
        return ()

    def completion_consumed(self, at: float) -> RunState:
        """Only an ended native task can consume its original completion input."""
        return self

    def completion_handling_finished(self) -> RunState:
        """A finished handler never invents model-context evidence."""
        return self

    def watched(self, store: BackgroundRunStore, run: BackgroundRun) -> None:
        """Only a running run has an end to wait for."""

    def claimed(self, teller: ProcessIdentity) -> RunState:
        """Only an ended run is owed a telling."""
        return self

    def record_in(self, store: BackgroundRunStore, run_id: str) -> StoredRunRecord:
        """Where a run in this state lives on disk."""
        return store.record(run_id)

    def commit_settle(
        self, store: BackgroundRunStore, settled: BackgroundRun,
    ) -> DocumentChange[StoredBackgroundRun, None]:
        """Non-terminal transitions stay in the active record file."""
        return DocumentChange.to(settled)

    @abstractmethod
    def forgotten(self, now: float, *, has_reader: bool, retention: float = RETENTION) -> bool:
        """Whether the store drops a run in this state."""


@dataclass(frozen=True)
class RunningState(RunState):
    @classmethod
    def successors(cls) -> tuple[type[LifecycleState], ...]:
        return (EndedState,)

    def still_running(self) -> bool:
        return True

    def running_entries(self, run: BackgroundRun) -> tuple[BackgroundRun, ...]:
        return (run,)

    @property
    def summary(self) -> str:
        return "is running"

    def recovered(self, run: BackgroundRun) -> RunState:
        return self if run.alive() else EndedState(run.left_behind())

    def watched(self, store: BackgroundRunStore, run: BackgroundRun) -> None:
        run.watch_in(store)

    def forgotten(self, now: float, *, has_reader: bool, retention: float = RETENTION) -> bool:
        """A running run is kept, so its deadline still ends it."""
        return False


@dataclass(frozen=True)
class OutcomeState(RunState, declared_name=None):
    """A run that has ended carries how."""

    outcome: RunOutcome

    @property
    def summary(self) -> str:
        return self.outcome.summary

    def forgotten(self, now: float, *, has_reader: bool, retention: float = RETENTION) -> bool:
        """An ended run waits for its thread, unless that thread no longer exists."""
        return not has_reader


@dataclass(frozen=True)
class EndedState(OutcomeState):
    """Ended, and its thread has not been told."""

    @classmethod
    def successors(cls) -> tuple[type[LifecycleState], ...]:
        return (TellingState, ToldState, UntoldState)

    def completion_entries(self, run: BackgroundRun) -> tuple[BackgroundRun, ...]:
        return (run,)

    def completion_consumed(self, at: float) -> RunState:
        return ToldState(self.outcome, at)

    def completion_handling_finished(self) -> RunState:
        return UntoldState(self.outcome)

    def claimed(self, teller: ProcessIdentity) -> RunState:
        return TellingState(self.outcome, teller)


@dataclass(frozen=True)
class UntoldState(EndedState):
    """A telling or native handler finished without confirmed delivery.

    Keep uncertainty distinct from Ended so another watcher cannot publish a fresh
    native input. The saved original and result remain available for inspection.
    """

    @classmethod
    def successors(cls) -> tuple[type[LifecycleState], ...]:
        return (TellingState,)

    def completion_entries(self, run: BackgroundRun) -> tuple[BackgroundRun, ...]:
        """An uncertain publication or handler cannot become a fresh native input."""
        return ()

    def completion_handling_finished(self) -> RunState:
        return self


@dataclass(frozen=True)
class TellingState(OutcomeState):
    """One process holds the telling. It ends told, or untold."""

    teller: ProcessIdentity

    @classmethod
    def successors(cls) -> tuple[type[LifecycleState], ...]:
        return (ToldState, UntoldState)

    def recovered(self, run: BackgroundRun) -> RunState:
        return self if Platform.current().matches(self.teller) else self.undelivered()

    def undelivered(self) -> UntoldState:
        return UntoldState(self.outcome)

    def delivered(self, at: float) -> ToldState:
        return ToldState(self.outcome, at)


@dataclass(frozen=True)
class ToldState(Terminal, OutcomeState):
    """Its thread was told: the notice is on the bus."""

    told_at: float

    def record_in(self, store: BackgroundRunStore, run_id: str) -> StoredRunRecord:
        return store.told_record(run_id)

    def commit_settle(
        self, store: BackgroundRunStore, settled: BackgroundRun,
    ) -> DocumentChange[StoredBackgroundRun, None]:
        """Archive the settled record under told/ before retiring the active file so live
        reads never scan terminal history and the run is never absent between the two."""
        store.told_record(settled.run_id).replace(settled)
        return DocumentRetirement(AbsentRun(), None)

    def forgotten(self, now: float, *, has_reader: bool, retention: float = RETENTION) -> bool:
        return not has_reader or now - self.told_at > retention


class StoredBackgroundRun(DeclaredFamily, affix="Run"):
    """What one run record file holds: a detached run, or absence before write / after forget."""

    @abstractmethod
    def present(self) -> tuple[BackgroundRun, ...]: ...

    @abstractmethod
    def require_present(self) -> BackgroundRun: ...

    def settled(self, state: RunState) -> StoredBackgroundRun:
        return self

    def claimable(self, teller: ProcessIdentity) -> bool:
        return False

    def claimed(
        self, teller: ProcessIdentity,
    ) -> DocumentChange[StoredBackgroundRun, tuple[BackgroundRun, ...]]:
        return DocumentChange(self, ())

    def forgotten(
        self, now: float, snapshot: RegistryProvenance, *, retention: float = RETENTION,
    ) -> bool:
        return False

    def retired(
        self, now: float, snapshot: RegistryProvenance, *, retention: float = RETENTION,
    ) -> DocumentChange[StoredBackgroundRun, tuple[Path, ...]]:
        return DocumentChange(self, ())

    def files(self) -> tuple[Path, ...]:
        return ()


@dataclass(frozen=True)
class AbsentRun(NullMember, StoredBackgroundRun):
    """A run record file not yet published, or already retired."""


@dataclass(frozen=True, kw_only=True)
class BackgroundRun(PresentMember, StoredBackgroundRun, declared_name=None):
    """One detached run: which thread asked, the process whose life is the run's, where its
    output goes and where it stands."""

    run_id: str
    thread: ThreadIncarnation
    log: Path
    process: ProcessIdentity
    started_at: float
    state: RunState = RunningState()

    def same_execution(self, other: BackgroundRun) -> bool:
        """A state transition does not replace the run's immutable execution record."""
        return replace(self, state=other.state) == other

    @staticmethod
    def named(directory: Path, *parts: str) -> tuple[str, Path]:
        """A fresh run id and the log file it owns."""
        directory.mkdir(parents=True, exist_ok=True)
        run_id = "-".join((*parts, uuid.uuid4().hex[:8]))
        return run_id, directory / f"{run_id}.log"

    @property
    @abstractmethod
    def work(self) -> str:
        """What runs, as one line of the notice."""

    @abstractmethod
    def wait(self) -> RunOutcome:
        """Block until the run ends and answer how. The same wait serves a run this bridge
        started and one a restart left behind."""

    def left_behind(self) -> RunOutcome:
        """The outcome a process that has already ended left for this run."""
        return GoneOutcome(time.time())

    def alive(self) -> bool:
        return Platform.current().matches(self.process)

    def completion_entries(self) -> tuple[BackgroundRun, ...]:
        return self.state.completion_entries(self)

    def require_native_goal_wait(self) -> None:
        """Only running work or an original pending native input can hold a goal."""
        if self.state.running_entries(self) or self.completion_entries():
            return
        raise ValueError(
            f"Task {self.run_id} {self.state.summary}; no original native completion is pending. "
            "Inspect its saved result without replaying it."
        )

    def read_output(self, cursor: FileAppendCursor, limit: int) -> AppendedBytes:
        """Read this run's next bounded byte cut without acquiring its process lifetime."""
        return cursor.read(self.log, limit)

    def tail(self, limit: int = TAIL_BYTES) -> str:
        if limit < 0:
            raise ValueError("An output tail needs a nonnegative byte limit")
        with self.log.open("rb", buffering=0) as source:
            source.seek(0, SEEK_END)
            source.seek(max(0, source.tell() - limit))
            return source.read(limit).decode(errors="replace")

    def completion_prompt(self) -> str:
        """Native context references the run; its output stays in the owned stream."""
        return (
            "Native background task completed. This is a task event, not a user message.\n"
            f"{FieldCodec.compact(FieldCodec.encode(self))}\n"
            "Read its live output surface or background_status when output is needed. "
            "Continue the work this task belongs to; no acknowledgement is required."
        )

    def notice(self) -> str:
        return (f"Background run {self.run_id} {self.state.summary}.\n{self.work}\n"
                f"last {TAIL_BYTES} bytes of output:\n{self.tail()}")

    def claim_notice(
        self, record: BackgroundRunRecord, teller: ProcessIdentity, snapshot: RegistrySnapshot,
    ) -> tuple[BackgroundRun, ...]:
        owner = snapshot.require(self.thread.resolved(snapshot).name)
        return owner.claim_background_notice(partial(record.claim, teller))

    def deliver_notice(self, comms: BusContext, target_name: str) -> None:
        """Publish this run's completion notice on the bus (no-op for harness-notified runs)."""
        BackgroundRunNotice().publish(comms.messaging, ThreadTarget(target_name), self.notice())

    def files(self) -> tuple[Path, ...]:
        return (self.log,)

    def watch_in(self, store: BackgroundRunStore) -> None:
        """Start watching this run to its end in `store`."""
        store.watch(self)

    def settled(self, state: RunState) -> StoredBackgroundRun:
        if state == self.state:
            return self
        return replace(self, state=state) if self.state.may_become(state) else self

    def claimable(self, teller: ProcessIdentity) -> bool:
        return self.state.claimed(teller) is not self.state

    def claimed(
        self, teller: ProcessIdentity,
    ) -> DocumentChange[StoredBackgroundRun, tuple[BackgroundRun, ...]]:
        state = self.state.claimed(teller)
        if state is self.state:
            return DocumentChange(self, ())
        claimed = replace(self, state=state)
        return DocumentChange(claimed, (claimed,))

    def forgotten(
        self, now: float, snapshot: RegistryProvenance, *, retention: float = RETENTION,
    ) -> bool:
        return self.state.forgotten(
            now, has_reader=self.thread.current(snapshot), retention=retention
        )

    def retired(
        self, now: float, snapshot: RegistryProvenance, *, retention: float = RETENTION,
    ) -> DocumentChange[StoredBackgroundRun, tuple[Path, ...]]:
        if not self.forgotten(now, snapshot, retention=retention):
            return DocumentChange(self, ())
        return DocumentRetirement(AbsentRun(), self.files())


@dataclass(frozen=True, kw_only=True)
class ShellRun(BackgroundRun):
    """A detached shell command; its process is the session leader that runs it."""

    command: str
    seconds: int

    @classmethod
    def launched(
        cls, directory: Path, thread: ThreadIncarnation, command: str, seconds: int,
        *, cwd: Path,
    ) -> ShellRun:
        """The one detached-shell launch: a session leader writing to the owned log, in its
        own scope under the host's resident manager, because a bridge that is a systemd unit
        takes its whole cgroup with it when it restarts. The leader records the command's
        exit code in a file: after a restart the command is nobody's child and its code can
        be read nowhere else."""
        run_id, log = cls.named(directory, thread.name)
        runtime = LaunchRuntime.running()
        with open(log, "ab") as output:
            child = SpawnedProcess.launch(
                ("/bin/bash", "-c", 'bash -c "$1"; echo $? > "$2"', "background-run",
                 command, str(cls.exit_file_of(log))),
                cwd=cwd,
                stdio=DetachedChildStdio(stdout=output),
                env=runtime.interactive_environment(os.environ),
                runtime=runtime,
                lifetime=OutlivesLauncherLifetime,
                scope=BoundedScope(unit=cls.scope_unit_of(run_id), seconds=seconds),
            )
        return cls(run_id=run_id, thread=thread, log=log, command=command, seconds=seconds,
                   process=child.identity, started_at=time.time())

    @staticmethod
    def exit_file_of(log: Path) -> Path:
        return log.with_suffix(".exit")

    @staticmethod
    def scope_unit_of(run_id: str) -> str:
        return f"agent-comms-run-{run_id}.scope"

    @property
    def exit_file(self) -> Path:
        return self.exit_file_of(self.log)

    @property
    def scope_unit(self) -> str:
        return self.scope_unit_of(self.run_id)

    @property
    def work(self) -> str:
        return f"command: {self.command}"

    def files(self) -> tuple[Path, ...]:
        return (*super().files(), self.exit_file)

    def wait(self) -> RunOutcome:
        platform = Platform.current()
        deadline = self.started_at + self.seconds
        try:
            platform.wait_any_exited((self.process,), deadline - time.time())
            if time.time() < deadline or not self.alive():
                return self.left_behind()
            platform.terminate_group(self.process)
            platform.wait_any_exited((self.process,), KILL_GRACE)
            if self.alive():
                platform.force_group(self.process)
            return KilledOutcome(time.time())
        finally:
            ResidentManager.current().stop_scope(self.scope_unit)

    def left_behind(self) -> RunOutcome:
        try:
            return ExitedOutcome(time.time(), int(self.exit_file.read_text()))
        except FileNotFoundError:
            return GoneOutcome(time.time())


@dataclass(frozen=True, kw_only=True)
class ToolCallRun(BackgroundRun):
    """A tool call applied on a bridge thread; its process is that bridge. The call lives
    in that process and nowhere else, so a restart leaves it gone, never running."""

    tool: str
    hosted_here: ClassVar[dict[str, Callable[[], RunOutcome]]] = {}

    @classmethod
    def hosted(
        cls, directory: Path, thread: ThreadIncarnation, tool: str,
        call: Callable[[], ToolResult],
    ) -> ToolCallRun:
        """A call this process will apply when the run is waited on."""
        run_id, log = cls.named(directory, thread.name, tool)
        log.touch(mode=0o600, exist_ok=False)
        run = cls(run_id=run_id, thread=thread, log=log, tool=tool,
                  process=ProcessIdentity.current(), started_at=time.time())
        cls.hosted_here[run_id] = partial(run.applied, call)
        return run

    @property
    def work(self) -> str:
        return f"tool: {self.tool}"

    def wait(self) -> RunOutcome:
        """Apply the call this process hosts. A run another bridge hosts has no call here:
        its end is that bridge's exit."""
        return self.hosted_here.pop(self.run_id, self.outlived)()

    def applied(self, call: Callable[[], ToolResult]) -> RunOutcome:
        """The call's result, or its failure, is the run's output."""
        try:
            AtomicFile(self.log).write_text(json.dumps(
                FieldCodec.encode(call().to_wire()), default=str))
        except (
            CommandFailure,
            ValueError,
            OSError,
            TimeoutError,
            RuntimeError,
            LookupError,
        ) as error:
            self.log.write_text(f"{type(error).__name__}: {error}", encoding="utf-8")
            return RaisedOutcome(time.time())
        return ReturnedOutcome(time.time())

    def outlived(self) -> RunOutcome:
        Platform.current().wait_any_exited((self.process,), math.inf)
        return self.left_behind()


@dataclass(frozen=True, kw_only=True)
class HarnessTaskRun(BackgroundRun):
    """A background task launched and notified by an agent harness (such as Antigravity's
    backgrounded `run_command`, `schedule`, or `run_workflow`). Core tracks its lifetime so
    it appears in `ThreadBranch.background_runs` and `background_status`, without deleting
    the harness's log file or duplicating the harness's own completion notification."""

    task_id: str
    description: str

    @property
    def work(self) -> str:
        return self.description or self.task_id

    def completion_entries(self) -> tuple[BackgroundRun, ...]:
        """The harness owns this task's input notification as well as its execution."""
        return ()

    def claim_notice(
        self, record: BackgroundRunRecord, teller: ProcessIdentity, snapshot: RegistrySnapshot,
    ) -> tuple[BackgroundRun, ...]:
        """The harness already owns delivery, including for a Core-native owner."""
        return record.claim(teller)

    def deliver_notice(self, comms: BusContext, target_name: str) -> None:
        """The owning harness delivers its own completion notification to the thread."""
        del comms, target_name

    def files(self) -> tuple[Path, ...]:
        return ()

    def watch_in(self, store: BackgroundRunStore) -> None:
        """Share one host-process exit watcher per harness PID instead of one thread per task."""
        store.watch_host_process(self.process)

    def wait(self) -> RunOutcome:
        Platform.current().wait_any_exited((self.process,), math.inf)
        return self.left_behind()


@dataclass(frozen=True)
class BackgroundRunStarted(ToolResult):
    """What the caller gets back at once: the run keeps going without the turn."""

    run_id: str
    log: Path


@dataclass(frozen=True, slots=True)
class StoredRunRecord(
    DependentLockedStore[StoredBackgroundRun],
    declared_name=None,
):
    """Shared per-run file operations for active and told background run records."""

    record_type = StoredBackgroundRun

    @classmethod
    def for_run(cls, root: Path | str, run_id: str) -> Self:
        path = cls.path_in(root, run_id=run_id)
        if path.parent != cls.watch_directory(root) or path.stem != run_id:
            raise ValueError(f"Invalid background run id: {run_id!r}")
        return cls(path)

    @classmethod
    def all_in(cls, root: Path | str) -> tuple[Self, ...]:
        return tuple(cls(path) for path in sorted(cls.matching_in(cls.directory_in(root))))

    def empty(self) -> StoredBackgroundRun:
        return AbsentRun()

    def forget(
        self, now: float, snapshot: RegistryProvenance, *, retention: float = RETENTION,
    ) -> bool:
        if not self.read_shared().forgotten(now, snapshot, retention=retention):
            return False
        files = self.update(lambda latest: latest.retired(now, snapshot, retention=retention))
        for path in files:
            path.unlink(missing_ok=True)
        return bool(files)


@dataclass(frozen=True, slots=True)
class BackgroundRunRecord(WakesThreadActivity, BackgroundRunFile, StoredRunRecord):
    """One active (non-terminal) detached run's durable record: its own file and lock, so no
    two runs contend and live branch reads never scan told history."""

    def claim(self, teller: ProcessIdentity) -> tuple[BackgroundRun, ...]:
        if not self.read_shared().claimable(teller):
            return ()
        return self.update(lambda stored: stored.claimed(teller))


@dataclass(frozen=True, slots=True)
class ToldBackgroundRunRecord(RuntimePatternFile, StoredRunRecord):
    """One settled (told) detached run's record, retained for background_status."""



    filename: ClassVar[str] = "background_runs/told/{run_id}.json"


@dataclass(frozen=True, slots=True)
class BackgroundRunStore(BusBackedStore):
    """The detached runs on one bus, each in its own record, and the watcher
    that settles them and tells their threads."""

    watching: ClassVar[set[str]] = set()
    watched_hosts: ClassVar[set[tuple[Path, ProcessIdentity]]] = set()
    watching_lock: ClassVar[threading.Lock] = threading.Lock()
    _last_told_sweep: ClassVar[dict[Path, float]] = {}
    told_sweep_seconds: ClassVar[float] = 300.0

    @classmethod
    def of(cls, comms: BusContext) -> BackgroundRunStore:
        return cls(comms)

    @property
    def log_directory(self) -> Path:
        return BackgroundRunLogFile.watch_directory(self.root)

    def record(self, run_id: str) -> BackgroundRunRecord:
        return BackgroundRunRecord.for_run(self.root, run_id)

    def told_record(self, run_id: str) -> ToldBackgroundRunRecord:
        return ToldBackgroundRunRecord.for_run(self.root, run_id)

    def active_records(self) -> tuple[BackgroundRunRecord, ...]:
        return BackgroundRunRecord.all_in(self.root)

    def told_records(self) -> tuple[ToldBackgroundRunRecord, ...]:
        return ToldBackgroundRunRecord.all_in(self.root)

    def records(self) -> tuple[StoredRunRecord, ...]:
        return (*self.active_records(), *self.told_records())

    def run(self, run_id: str) -> StoredBackgroundRun:
        """Read one run from active records first, falling back to told records."""
        active = self.record(run_id).read_shared()
        return active if active.present() else self.told_record(run_id).read_shared()

    def active_runs(self) -> tuple[BackgroundRun, ...]:
        found = [
            run for record in self.active_records()
            for run in record.read_shared().present()
        ]
        found.sort(key=lambda run: (run.started_at, run.run_id))
        return tuple(found)

    def runs(self) -> tuple[BackgroundRun, ...]:
        found = [
            run for record in self.records()
            for run in record.read_shared().present()
        ]
        found.sort(key=lambda run: (run.started_at, run.run_id))
        return tuple(found)

    def live_for_thread(self, thread: ThreadIncarnation) -> tuple[BackgroundRun, ...]:
        """Only running runs for `thread`, reading exclusively the active directory."""
        return tuple(
            active
            for run in self.active_runs()
            if run.thread == thread
            for active in run.state.running_entries(run)
        )

    def for_thread(self, thread: ThreadIncarnation) -> tuple[BackgroundRun, ...]:
        """Read current outcomes without settling or telling the original records."""
        return tuple(
            run.settled(run.state.recovered(run)).require_present()
            for run in self.runs()
            if run.thread == thread
        )

    def start(self, run: BackgroundRun) -> BackgroundRunStarted:
        """Record a run in its own file and watch it to its end."""
        self.record(run.run_id).replace(run)
        self.watch(run)
        return BackgroundRunStarted(run_id=run.run_id, log=run.log)

    def observe_running(self, run: HarnessTaskRun) -> None:
        """Record a harness-owned background task as running and watch its host process."""
        self.record(run.run_id).replace(run)
        run.watch_in(self)

    def finish_observed(self, run_id: str, outcome: RunOutcome) -> None:
        """Settle a harness-owned background task through the normal lifecycle without
        emitting a duplicate bus notice."""
        self.settle(run_id, EndedState(outcome))
        self._tell_records((self.record(run_id),))

    def _recover_record(
        self, record: BackgroundRunRecord, watched_here: frozenset[str],
    ) -> None:
        for run in record.read_shared().present():
            if run.run_id in watched_here:
                continue
            found = run.state.recovered(run)
            if found is not run.state:
                self.settle(run.run_id, found)
            found.watched(self, run)

    def recover_run(self, run_id: str) -> None:
        """Recover and tell one active run in O(1) without scanning unrelated or told records."""
        record = self.record(run_id)
        with self.watching_lock:
            watched_here = frozenset(self.watching)
        self._recover_record(record, watched_here)
        if record.read_shared().present():
            self._tell_records((record,), sweep=False)

    def status_for_run(self, thread: ThreadIncarnation, run_id: str) -> tuple[BackgroundRun, ...]:
        """Recover and read one run owned by `thread` without scanning told history."""
        self.recover_run(run_id)
        return tuple(run for run in self.run(run_id).present() if run.thread == thread)

    def recover(self) -> None:
        """What every tool touch does first. A run no watcher here holds takes the state a
        touch finds it in now (ended if its process is gone, owed again if its teller died)
        and is watched if it is still running. Settled runs are never rewritten."""
        with self.watching_lock:
            watched_here = frozenset(self.watching)
        for record in self.active_records():
            self._recover_record(record, watched_here)
        self.tell()

    def watch(self, run: BackgroundRun) -> None:
        """A thread per run: the bridge outlives turns, and wait-settle-tell is all the
        watcher does. A run already watched in this process keeps its one watcher."""
        with self.watching_lock:
            if run.run_id in self.watching:
                return
            self.watching.add(run.run_id)

        def watched() -> None:
            try:
                self.settle(run.run_id, EndedState(run.wait()))
                self._tell_records((self.record(run.run_id),))
            finally:
                with self.watching_lock:
                    self.watching.discard(run.run_id)

        threading.Thread(target=watched, daemon=True, name=f"background-{run.run_id}").start()

    def watch_host_process(self, process: ProcessIdentity) -> None:
        """Watch one long-lived harness host PID once, not once per task it emits."""
        key = (self.root, process)
        with self.watching_lock:
            if key in self.watched_hosts:
                return
            self.watched_hosts.add(key)

        def watched_host() -> None:
            try:
                Platform.current().wait_any_exited((process,), math.inf)
                self.recover()
            finally:
                with self.watching_lock:
                    self.watched_hosts.discard(key)

        threading.Thread(
            target=watched_host, daemon=True, name=f"background-host-{process.pid}",
        ).start()

    def settle(self, run_id: str, state: RunState) -> None:
        """A run takes a state only its own state allows next, so two watchers of one run
        cannot disagree about how it ended and a told run stays told."""
        record = self.record(run_id)
        current = record.read_shared()
        if current.settled(state) is current:
            return

        def apply(stored: StoredBackgroundRun) -> DocumentChange[StoredBackgroundRun, None]:
            next_stored = stored.settled(state)
            if next_stored is stored:
                return DocumentChange(stored, None)
            return state.commit_settle(self, next_stored.require_present())

        record.update(apply)

    def _retention_seconds(self) -> float:
        return (
            AgentSettingsAccess.active()
            .at(self.root)
            .execution_for()
            .resolved_background_run_retention_seconds()
        )

    @staticmethod
    def _prune_orphan_locks(directory: Path, now: float, *, grace_seconds: float = 60.0) -> None:
        """Remove stale `.{stem}.json.lock` dotfiles whose `.json` record no longer exists."""
        if not directory.is_dir():
            return
        for entry in directory.iterdir():
            name = entry.name
            if not (name.startswith(".") and name.endswith(".json.lock")):
                continue
            if (directory / name[1:-5]).exists():
                continue
            try:
                if now - entry.stat().st_mtime < grace_seconds:
                    continue
                entry.unlink(missing_ok=True)
            except FileNotFoundError:
                continue

    def forget_told(
        self,
        now: float | None = None,
        snapshot: RegistryProvenance | None = None,
        *,
        retention: float | None = None,
    ) -> None:
        """Drop told runs past retention or whose thread no longer exists, and prune stale lockfiles."""
        at = time.time() if now is None else now
        told = self.told_records()
        if told:
            registry = self.comms.registry.snapshot() if snapshot is None else snapshot
            keep = self._retention_seconds() if retention is None else retention
            for record in told:
                record.forget(at, registry, retention=keep)
        self._prune_orphan_locks(BackgroundRunRecord.directory_in(self.root), at)
        self._prune_orphan_locks(ToldBackgroundRunRecord.directory_in(self.root), at)
        with self.watching_lock:
            self._last_told_sweep[self.root] = at

    def _schedule_told_sweep(self, now: float) -> None:
        """Claim the periodic told-retention sweep slot atomically and run it off the hot path."""
        with self.watching_lock:
            if now - self._last_told_sweep.get(self.root, 0.0) < self.told_sweep_seconds:
                return
            self._last_told_sweep[self.root] = now

        threading.Thread(
            target=self.forget_told, daemon=True, name="background-forget-told",
        ).start()

    def _tell_records(
        self, records: tuple[BackgroundRunRecord, ...], *, sweep: bool = True,
    ) -> None:
        now = time.time()
        if records:
            snapshot = self.comms.registry.snapshot()
            retention = self._retention_seconds()
            teller = ProcessIdentity.current()
            claimed: list[BackgroundRun] = []
            for record in records:
                if record.forget(now, snapshot, retention=retention):
                    continue
                for run in record.read_shared().present():
                    claimed.extend(run.claim_notice(record, teller, snapshot))
            telling = deque(sorted(claimed, key=lambda run: (run.started_at, run.run_id)))
            try:
                while telling:
                    run = telling[0]
                    run.deliver_notice(self.comms, run.thread.resolved(snapshot).name)
                    self.settle(run.run_id, run.state.delivered(time.time()))
                    telling.popleft()
            finally:
                for run in telling:
                    self.settle(run.run_id, run.state.undelivered())
        if sweep:
            self._schedule_told_sweep(now)

    def tell(self) -> None:
        """Tell each thread about its ended runs. Active runs whose thread no longer exists
        are forgotten first, so a later thread of the same name is never told; told runs past
        retention are swept periodically off the hot path and on unfiltered background_status.
        A run is told only once its notice is on the bus: a delivery that raises leaves it,
        and every run claimed after it, untold, and the error reaches whoever touched the store."""
        self._tell_records(self.active_records(), sweep=True)
