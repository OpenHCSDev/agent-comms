"""Owner process lifecycle, maintenance and launch pin ownership."""

from __future__ import annotations

import logging
import os
import time
from abc import ABC, abstractmethod
from collections.abc import (
    Callable,
    Iterator,
    Mapping,
    Sequence,
)
from concurrent.futures import ThreadPoolExecutor
from contextlib import (
    ExitStack,
    contextmanager,
)
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from functools import cached_property, partial
from pathlib import Path

from metaclass_registry.declared_family import verified_module_name

from agent_comms.cli_verbs.cli_result import TargetEditResult
from agent_comms.execution.input_disposition import InputDispositions
from agent_comms.coordination.attempt_recovery import RecoveryMonitorCapability
from agent_comms.coordination.errors import CommandFailure
from agent_comms.errors import RelationViolationError
from agent_comms.execution.diagnostics import OwnerProcessOutput
from agent_comms.execution.input_key import AcpInputKey, InputKey
from agent_comms.execution.launch_root import LaunchRoot
from agent_comms.execution.launch_runtime import (
    INHERITED_ENVIRONMENT,
    LaunchRuntime,
    RestartEnvironment,
    SetVariable,
)
from agent_comms.execution.native_arguments import (
    ConfiguredBinary,
    InheritedArguments,
    LaunchArguments,
    LaunchBinary,
    NativeArguments,
)
from agent_comms.execution.private_nk_entrypoint import PrivateNkLaunch, RootLaunch
from agent_comms.execution.process_identity import ProcessFence, ProcessIdentity, ProcessPlatform
from agent_comms.execution.restart_refusals import (
    OwnerBusyRefusal,
    OwnerGenerationChangedRefusal,
    OwnerSelectionChangedRefusal,
)
from agent_comms.execution.restart_scope import AllOwners, RestartScope
from agent_comms.execution.root_host_store import RootHostStore
from agent_comms.execution.systemd_unit import AgentsSlice
from agent_comms.execution.thread_launch import ThreadLaunch
from agent_comms.execution.turn_terminal import InstallStopped, OperatorStopped
from agent_comms.installer.active_route import resolve_comms_route
from agent_comms.messaging.channel_targets import ThreadTarget
from agent_comms.messaging.message_bus import MessageBus
from agent_comms.messaging.sending import Messaging
from agent_comms.nominal.field_codec import InputId, RecordMember
from agent_comms.planning.goal_management import Goals
from agent_comms.registry.owner_release import OwnerReleaseStore
from agent_comms.registry.registration import Registration
from agent_comms.registry.registry_document import RegistrySnapshot
from agent_comms.registry.registry_store import RegistryEdit
from agent_comms.registry.thread_identity import ClaimedIdentity, OwnerIdentity
from agent_comms.registry.thread_text import GivenThreadText, NoThreadText, ThreadText
from agent_comms.registry.threads import NativeThread, Thread
from agent_comms.storage.maintenance_barrier import MaintenanceBarrier
from agent_comms.storage.store_files import StoreLockBusyError
from agent_comms.task_attachments.owner_notices import RestartNotice
from agent_comms.transport.owner_connection import OwnerConnection
from agent_comms.transport.owner_requests import (
    RetainedOwnerLaunch,
    StartOwnerRuntimeRequest,
    StopOwnerRuntimeRequest,
)

_LOG = logging.getLogger(__name__)
_STOP_STORE_LOCK_BUDGET_SECONDS = 30.0


def wait_store_lock[Result](
    operation: Callable[[], Result], *, budget: float = _STOP_STORE_LOCK_BUDGET_SECONDS,
) -> Result:
    """Retry transient store-lock contention during owner retirement within a bounded budget."""
    deadline = time.monotonic() + budget
    while True:
        try:
            return operation()
        except StoreLockBusyError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.05)


class LaunchInput:
    def thread_text(self) -> ThreadText:
        """No first input, so the thread records no original assignment."""
        return NoThreadText()

    def launch(self, launch: ThreadLaunch) -> ThreadLaunch:
        return launch

    def record_first_input(self, record) -> None:
        pass


@dataclass(frozen=True)
class TaskLaunchInput(LaunchInput):
    text: str = field()
    input_key: InputKey = field(default_factory=lambda: AcpInputKey(InputId.mint()), init=False)

    def thread_text(self) -> GivenThreadText:
        return GivenThreadText(self.text)

    def launch(self, launch: ThreadLaunch) -> ThreadLaunch:
        return replace(launch, startup_input=SetVariable(str(self.input_key)))

    def record_first_input(self, record) -> None:
        record(self.input_key, seq=None, text=self.text)


@dataclass(frozen=True, slots=True)
class OwnerRestartSelection:
    identity: OwnerIdentity
    process: ProcessIdentity
    claimed_generation: int
    interpreter: str

    @classmethod
    def capture(cls, snapshot: RegistrySnapshot, name: str):
        owner = snapshot.require_active(name)
        process = owner.require_process()
        platform = ProcessPlatform.current()
        platform.require(process)
        interpreter = process.arguments()[0]
        if not interpreter:
            raise RelationViolationError("Selected source owner interpreter is unavailable")
        platform.require(process)
        return cls(
            snapshot.owner_identity(owner.name), process,
            snapshot.claim_generation(owner.name), interpreter,
        )

    @classmethod
    def live(cls, selections, snapshot) -> tuple[OwnerRestartSelection, ...]:
        """Retain only the exact selected processes that have not stopped."""
        living = []
        for selection in selections:
            if selection.process.alive():
                selection.require_current(snapshot)
                living.append(selection)
        return tuple(living)

    @property
    def name(self) -> str:
        return self.identity.incarnation.name

    def require_current(self, snapshot: RegistrySnapshot) -> Thread:
        try:
            snapshot.require_owner_process(self.identity, self.process)
        except RelationViolationError as error:
            raise OwnerSelectionChangedRefusal() from error
        if snapshot.claim_generation(self.name) != self.claimed_generation:
            raise OwnerGenerationChangedRefusal()
        return snapshot.require_active(self.name)


@dataclass(frozen=True, slots=True)
class OwnerRestartResult:
    thread: str
    previous_pid: int
    pid: int


@dataclass(frozen=True, slots=True)
class OwnerStartResult(RecordMember, TargetEditResult):
    thread: str
    pid: int
    launched: bool

    def reconnect_targets(self) -> tuple[str, ...]:
        return (self.thread,)


@dataclass(frozen=True, slots=True)
class PreparedOwnerStart(ABC):
    thread: Thread

    @classmethod
    def preflight(cls, lifecycle: OwnerLifecycle, name: str) -> PreparedOwnerStart:
        snapshot = lifecycle.registry.snapshot()
        thread = snapshot.require_member(name, NativeThread)
        status = snapshot.status(thread.name)
        refusal = RelationViolationError("Only visible agent threads can be started.")
        thread.role.require_executable(refusal)
        status.require_visible(str(refusal))
        if not thread.process_alive:
            return LaunchingOwnerStart(thread)
        return status.select_owner_start(
            active=lambda: ExistingOwnerStart(
                thread, OwnerStartResult(thread.name, thread.require_process().pid, False)
            ),
            stopping=lambda: RetiringOwnerStart(
                thread, snapshot.owner_identity(thread.name), snapshot.claim_generation(thread.name)
            ),
            vacant=lambda: LaunchingOwnerStart(thread),
        )

    @abstractmethod
    def launch(
        self, lifecycle: OwnerLifecycle, launches: ExitStack,
        agent_bin: LaunchBinary, agent_args: LaunchArguments,
    ) -> OwnerStartResult: ...


@dataclass(frozen=True, slots=True)
class ExistingOwnerStart(PreparedOwnerStart):
    result: OwnerStartResult

    def launch(
        self, lifecycle: OwnerLifecycle, launches: ExitStack,
        agent_bin: LaunchBinary, agent_args: LaunchArguments,
    ) -> OwnerStartResult:
        return self.result


@dataclass(frozen=True, slots=True)
class RetiringOwnerStart(PreparedOwnerStart):
    """A fenced stop whose host session has not finished retiring yet; complete it before launch."""

    owner_identity: OwnerIdentity
    claim_generation: int

    def launch(
        self, lifecycle: OwnerLifecycle, launches: ExitStack,
        agent_bin: LaunchBinary, agent_args: LaunchArguments,
    ) -> OwnerStartResult:
        lifecycle.retire_stopping_owner(self.thread.name, self.owner_identity, self.claim_generation)
        snapshot = lifecycle.registry.snapshot()
        fresh = snapshot.require_member(self.thread.name, NativeThread)
        status = snapshot.status(fresh.name)
        if not fresh.process_alive:
            return LaunchingOwnerStart(fresh).launch(lifecycle, launches, agent_bin, agent_args)
        def _still_stopping() -> OwnerStartResult:
            raise RelationViolationError("Stopped owner session has not retired yet.")
        return status.select_owner_start(
            active=lambda: OwnerStartResult(fresh.name, fresh.require_process().pid, False),
            stopping=_still_stopping,
            vacant=lambda: LaunchingOwnerStart(fresh).launch(lifecycle, launches, agent_bin, agent_args),
        )


@dataclass(frozen=True, slots=True)
class LaunchingOwnerStart(PreparedOwnerStart):
    def launch(
        self, lifecycle: OwnerLifecycle, launches: ExitStack,
        agent_bin: LaunchBinary, agent_args: LaunchArguments,
    ) -> OwnerStartResult:
        owner = launches.enter_context(lifecycle.launching_owner(
            self.thread, agent_bin.configured(), agent_args,
            launch_runtime=LaunchRuntime.running(),
        ))
        return OwnerStartResult(owner.name, owner.require_process().pid, True)


from agent_comms.execution.owner_cutover import OwnerCutover, PreserveOwnerRuntime


@dataclass(frozen=True, slots=True)
class OwnerStop(ProcessFence[tuple[tuple[Thread, int], ...]]):
    """Finish an unbound stop here; only a bound session needs a retirement request."""

    edit: RegistryEdit
    thread: Thread

    def unbound(self) -> tuple[()]:
        status = self.edit.original.snapshot.status(self.thread.name)
        for thread in status.unstopped_items(self.thread):
            self.edit.document.unregister(thread.name)
        return ()

    def fenced(self) -> tuple[tuple[Thread, int], ...]:
        return ((self.thread, self.edit.original.snapshot.claim_generation(self.thread.name)),)


class OwnerLifecycle:

    def launch_waves[Item, Result](
        self, items: Sequence[Item], launch: Callable[[ExitStack, Item], Result],
    ) -> tuple[Result, ...]:
        """Join each admitted owner-initialization wave before admitting its successor."""
        results: list[Result] = []
        capacity = AgentsSlice.owner_initialization_capacity
        for start in range(0, len(items), capacity):
            with ExitStack() as launches:
                results.extend(
                    launch(launches, item) for item in items[start:start + capacity]
                )
        return tuple(results)

    def require_restartable(self, thread: Thread) -> None:
        """Do not interrupt a working turn; a wedged one ends the way stop ends it."""
        try:
            thread.require_restartable()
        except RelationViolationError as error:
            raise OwnerBusyRefusal() from error

    def __init__(self, root: Path, registry: Registration, bus: MessageBus,
                 goals: Goals, messaging: Messaging):
        self.root = root
        self.registry = registry
        self.bus = bus
        self.goals = goals
        self.messaging = messaging
        self.maintenance = MaintenanceBarrier(registry.store.path)
        self.releases = OwnerReleaseStore(root)
        # A native session joins its outstanding tool calls on shutdown. Only
        # the call it is waiting for carries that dependency, not every tool
        # in the same host or a detached run using the same client.
        self.waiting_for_tool = ContextVar[tuple[Thread, ...]]("waiting_for_tool", default=())

    def require_independent_stop(self, snapshot: RegistrySnapshot, targets: Sequence[Thread]) -> None:
        """Never join the session waiting for this call, even through an alias."""
        for caller in self.waiting_for_tool.get():
            if any(target.incarnation == caller.incarnation for target in targets):
                raise RelationViolationError(
                    f"Session {caller.name!r} is waiting for this tool to return. "
                    "Stop or switch it from another session."
                )
            # A stops B and B stops A would make the same cycle. Under the
            # registry write lock only the first can still have a live caller.
            caller.incarnation.require_current(snapshot)
            snapshot.require_active(caller.name).require_local_process(caller.require_process())

    def acquire_thread(self, name: str) -> Thread:
        """Bind only this calling process; stored birth time is signal authority."""
        identity = ProcessIdentity.capture(os.getpid())
        thread = self.registry.require_member(name, NativeThread)
        thread.role.require_executable(
            RelationViolationError("A human participant cannot become an executor.")
        )
        if thread.process_alive:
            return thread
        with self.registry.store.editing() as edit:
            return self._register_owner(edit, thread, identity)

    def _register_owner(
        self, edit: RegistryEdit, previous: Thread, identity: ProcessIdentity,
        initial_input: LaunchInput = LaunchInput(),
    ) -> Thread:
        """Reserve one owner and its first input before releasing the child's start gate."""
        owner = self.registry.reserve_owner(edit, previous, identity)
        owned = owner.thread
        initial_input.record_first_input(partial(
            InputDispositions(self.root).record, owner=owned.name, target=owned.name,
            claim_scope=owner.claimed_generation,
        ))
        if previous.process_identity.offline():
            orders = tuple(
                todo
                for todo in self.goals.todos.held_by(owned.incarnation)
                if todo.pending and todo.held().owner_identity == owned.incarnation
            )
            if orders:
                identities = ", ".join(sorted({
                    order.id for todo in orders for order in todo.order.declarations
                }))
                self._announce_restart(owned.name, identities)
        return owned

    def _announce_restart(self, name: str, identities: str) -> None:
        """Publish once after the registry's process reservation commits."""
        RestartNotice().publish(self.messaging, ThreadTarget(name),
                                f"Restarted holding {identities}; continue them from your branch")

    def ensure_owner(
        self, name: str, *, agent_bin: str = NativeArguments.default_binary,
        agent_args: LaunchArguments = InheritedArguments(),
    ) -> Thread:
        thread = self.registry.require_member(name, NativeThread)
        refusal = RelationViolationError("Explicit start is required for a stopped agent.")
        thread.role.require_executable(refusal)
        self.registry.status(thread.name).require_active(str(refusal))
        if thread.process_alive:
            return thread
        with self.launching_owner(
            thread, agent_bin, agent_args, launch_runtime=LaunchRuntime.running(),
        ) as owner:
            return owner

    def start_many(
        self, names: Sequence[str], *, agent_bin: LaunchBinary = ConfiguredBinary(),
        agent_args: LaunchArguments = InheritedArguments(),
    ) -> tuple[OwnerStartResult, ...]:
        """Join each admitted owner-start wave before admitting its successor.

        Unlike a restart, a plain start has no recovery that later starts the owners a failed
        wave left unadmitted, so a failed wave does not cost the waves after it their starts:
        every wave runs. A single failure is then raised as itself; several are raised together
        as an ExceptionGroup that keeps each one."""
        starts = tuple(PreparedOwnerStart.preflight(self, name) for name in names)
        results: list[OwnerStartResult] = []
        failures: list[Exception] = []
        capacity = AgentsSlice.owner_initialization_capacity
        for first in range(0, len(starts), capacity):
            try:
                results.extend(self.launch_waves(
                    starts[first:first + capacity],
                    lambda launches, start: start.launch(self, launches, agent_bin, agent_args),
                ))
            except (
                CommandFailure,
                OSError,
                TimeoutError,
                ValueError,
                RuntimeError,
                ExceptionGroup,
            ) as failure:
                failures.append(failure)
        if len(failures) > 1:
            raise ExceptionGroup(f"{len(failures)} owner start waves failed", failures)
        if failures:
            raise failures[0]
        return tuple(results)

    @cached_property
    def launch_authority(self) -> RootLaunch:
        """This root's launch, derived once per process (RootLaunch.derive).

        The root is the one this lifecycle serves and is never guessed.
        Acquisition verifies the immutable package once; check() still
        refuses a replaced root.
        """
        return RootLaunch.derive(resolve_comms_route(self.root))

    def restart_entrypoint(self, source_binary: str, runtime: LaunchRuntime) -> str:
        """Choose this runtime's reviewed native entrypoint for a private handoff."""
        return self.launch_authority.restart_entrypoint(source_binary, runtime)

    def restart_environment(self, environment: Mapping[str, str], runtime: LaunchRuntime) -> dict[str, str]:
        """Project the launch authority into the target runtime policy."""
        result = runtime.environment(environment)
        # The source owner's root is this launch's; the target derives the rest.
        self.launch_authority.check()
        return result

    def restart_owners(
        self,
        scope: RestartScope = AllOwners(),
        *,
        agent_bin: LaunchBinary = ConfiguredBinary(),
        agent_args: LaunchArguments = InheritedArguments(),
        expected: OwnerRestartSelection | None = None,
        runtime: RestartEnvironment | None = None,
        cutover: OwnerCutover = PreserveOwnerRuntime(),
    ) -> tuple[OwnerRestartResult, ...]:
        """Retain one batch through stop, optional quiet maintenance and launch.

        The declared update runs after every original exits and before any
        replacement launches. It owns its writer
        proof and operation; failure leaves the fenced batch stopped for review.
        """
        from agent_comms.execution.owner_restart import OwnerRestartRequest

        request = OwnerRestartRequest(scope, agent_bin, agent_args, expected, runtime)
        return cutover.restart(self, request)

    def _stop_processes(self, owners: Sequence[tuple[Thread, int]]) -> None:
        """Join independent session retirements; never signal their shared host PID."""
        self._finish_stopped_owners(tuple(item for item in owners if not item[0].process_alive))
        living = tuple(item for item in owners if item[0].process_alive)
        requests = self.stop_requests(living)
        targets = tuple(
            (thread.require_process(), request)
            for (thread, _), request in zip(living, requests, strict=True)
        )
        with ThreadPoolExecutor() as calls:
            tuple(calls.map(
                lambda target: OwnerConnection.exchange(self.root, target[0], target[1]),
                targets,
            ))
        RootHostStore.at(self.root).retire_host()

    def retire_stopping_owner(
        self, name: str, expected_owner: OwnerIdentity, expected_generation: int,
    ) -> None:
        """Complete an already-fenced stop if that exact stopping lease is still held."""
        snapshot = self.registry.snapshot()
        entry = snapshot.entry(name)
        if (
            entry.owner_identity != expected_owner
            or snapshot.claim_generation(name) != expected_generation
            or not entry.status.stopping_items(entry.thread)
        ):
            return
        self.stop_fenced(((entry.thread, expected_generation),))

    def stop_requests(self, owners: Sequence[tuple[Thread, int]]) -> tuple[StopOwnerRuntimeRequest, ...]:
        """Project the fenced originals into the one session retirement operation."""
        if not owners:
            return ()
        snapshot = self.registry.snapshot()
        requests = []
        for thread, generation in owners:
            snapshot.require_stopping_owner(thread, generation)
            requests.append(StopOwnerRuntimeRequest(
                thread=thread.name, owner=snapshot.owner_identity(thread.name),
                claim=ClaimedIdentity(thread.incarnation, generation),
            ))
        return tuple(requests)

    def _stop_selection(self, snapshot: RegistrySnapshot, names: Sequence[str]) -> tuple[Thread, ...]:
        # Resolve aliases before deduplicating. Two names for one live CLI
        # endpoint must never issue two releases.
        targets = tuple({thread.incarnation: thread for thread in map(snapshot.require, names)}.values())
        self.require_independent_stop(snapshot, targets)
        return targets

    def fence_stop(self, *names: str) -> tuple[tuple[Thread, int], ...]:
        """Fence the complete selection in one edit, before any retirement joins.

        An empty selection edits nothing: a retiring host with no owners left reaches here
        while its stopper holds the registry cut, and waiting on that guard would outlast the
        stop's grace and force-kill the host before its own cleanup runs.
        """
        if not names:
            return ()
        with self.registry.store.editing() as edit:
            snapshot = edit.original.snapshot
            owners: list[tuple[Thread, int]] = []
            for thread in self._stop_selection(snapshot, names):
                thread.role.require_executable(
                    RelationViolationError("Only agent threads can be stopped.")
                )
                owners.extend(thread.process_identity.stopped_seen(OwnerStop(edit, thread)))
            stop_phase = self.maintenance.read().selected(
                held=InstallStopped(), granted=OperatorStopped(),
            ).cancellation_phase()
            for thread, generation in owners:
                snapshot.require_stopping_owner(thread, generation)
                edit.document.fence_owner(thread.name, phase=stop_phase)
            edit.commit()
            fenced = edit.original.snapshot
            return tuple((thread, fenced.claim_generation(thread.name)) for thread, _ in owners)

    def stop(self, *names: str) -> None:
        # Check the whole batch before releasing any CLI endpoint. Recheck the
        # native owners under the write lock in fence_stop, where the stop wins.
        selected = self._stop_selection(self.registry.snapshot(), names)
        native = tuple(remaining for thread in selected
                       if (remaining := thread.stop_names(self.registry.release_external)) is not None)
        self.stop_fenced(self.fence_stop(*native))

    def stop_selected_owner(self, name: str, owner: OwnerIdentity) -> RegistrySnapshot:
        """Fence exactly the captured allocation before retiring its native session.

        Only the metadata phase holds the registry lock: a runtime must be able to
        acknowledge its release while the caller joins its retirement.
        """
        with self.registry.store.guarded_write():
            selected = self.registry.snapshot().require_owner_identity(name, owner)
            owners = self.fence_stop(selected.name)
            fenced = self.registry.snapshot()
        if not owners:
            return fenced
        return self.stop_fenced(owners)

    def stop_fenced(self, owners: Sequence[tuple[Thread, int]]) -> RegistrySnapshot:
        """Complete the already-fenced selection and retain its own release snapshot."""
        self._stop_processes(owners)
        completed = self._finish_stopped_owners(owners)
        # Completed per-session retirement, not the early fence, permits settlement.
        RecoveryMonitorCapability.settle_stopped_owners(
            self, tuple(thread for thread, _ in owners))
        return completed

    def require_private_launch(self) -> PrivateNkLaunch:
        """The launch authority of a root that must be private."""
        return self.launch_authority.require_private()

    def require_launch_authority(self) -> RootLaunch:
        """Check this lifecycle's launch authority without reserving a process.

        A preserving restart can check before fencing; each actual process
        reservation rechecks the same declaration after cutover.
        """
        self.launch_authority.check()
        return self.launch_authority

    @contextmanager
    def launching_owner(
        self,
        thread: Thread,
        agent_bin: str,
        agent_args: LaunchArguments = InheritedArguments(),
        *,
        launch_runtime: LaunchRuntime,
        initial_input: LaunchInput = LaunchInput(),
        environment: Mapping[str, str] = INHERITED_ENVIRONMENT,
    ) -> Iterator[Thread]:
        # Retire the predecessor while its released declaration is still stopped.
        # Reserving the replacement PID first destroys that observation.
        RecoveryMonitorCapability.recover_owners(self, (thread,))
        env = dict(environment)
        launch_runtime.require_available()
        env = launch_runtime.environment(env)
        agent_bin = self.require_launch_authority().prepare_owner(thread, agent_bin, launch_runtime)
        env = initial_input.launch(thread.launch()).apply(env)
        env[NativeArguments.binary_key] = agent_bin
        agent_args.apply(env)
        host = RootHostStore.at(self.root).acquire_host(
            launch_runtime,
            (str(launch_runtime.interpreter), "-m", verified_module_name("agent_comms.execution.worker"),
             *LaunchRoot.from_path(self.launch_authority.child_root).arguments()),
            environment=launch_runtime.environment(ThreadLaunch.strip(dict(os.environ))),
            cwd=str(self.root),
            output=partial(OwnerProcessOutput.open, self.root, thread),
            room_for_start=partial(self.registry.storage_rule.room_for_start, thread, self.root),
        )
        with self.registry.store.editing() as edit:
            recorded = RootHostStore.at(self.root).read().host.observed(self.root)
            if recorded != host or not recorded.alive():
                raise RelationViolationError("Worker host retired before owner registration")
            owned = self._register_owner(edit, thread, host, initial_input)
            owner = edit.original.snapshot.owner_identity(owned.name)
        with OwnerConnection.dispatching(self.root, host, StartOwnerRuntimeRequest(
            thread=owned.name, launch=RetainedOwnerLaunch(host, str(launch_runtime.interpreter), env),
            owner=owner,
        )) as response:
            try:
                yield owned
            finally:
                # Even a later launch failure must join every already-dispatched start.
                try:
                    OwnerConnection.reply(response)
                except BaseException as failure:
                    failure.add_note(f"Owner start: {owned.name}")
                    self._stop_half_started(owned.name, failure)
                    raise

    def _stop_half_started(self, name: str, failure: BaseException) -> None:
        """A start the host failed leaves the owner reserved against a live host that holds no
        session for it, so every later start would take it for running. Stopping it is what
        retires that binding without touching the host's other owners."""
        try:
            self.stop(name)
        except (
            CommandFailure,
            OSError,
            TimeoutError,
            ValueError,
            LookupError,
            RuntimeError,
        ) as stopping:
            failure.add_note(f"Stopping the half-started owner failed too: {stopping!r}")

    def _finish_stopped_owners(self, owners: Sequence[tuple[Thread, int]]) -> RegistrySnapshot:
        if not owners:
            return self.registry.snapshot()
        with self.registry.store.editing() as edit:
            snapshot = edit.original.snapshot
            releases = self.releases.read_many(tuple(thread.name for thread, _ in owners))
            retiring = []
            for thread, generation in owners:
                release = releases[thread.name]
                if release.current(snapshot, thread, generation):
                    continue  # The original owner durably acknowledged its own release.
                release.require_stopping_owner(snapshot, thread, generation)
                retiring.append((thread, generation))
                edit.document.unregister(thread.name)
            edit.commit()
            self.releases.record(edit.original.snapshot, retiring)
            return edit.original.snapshot

    def complete_session(
        self, owner: OwnerIdentity, expected: OwnerIdentity, process: ProcessIdentity, before: int,
    ) -> None:
        """Called only after the session's producers, turn and native child have joined."""
        def _commit() -> None:
            with self.registry.store.editing() as edit:
                entry = edit.document.entry(expected.incarnation.name)
                if entry.owner_identity != expected or entry.thread.process_identity != process:
                    raise RelationViolationError("Owner changed before completed session release")
                if owner.incarnation != expected.incarnation or owner.generation > expected.generation:
                    raise RelationViolationError("Completed session names another owner lease")
                original = entry.thread
                original.turn_record.read().require_idle()
                edit.document.unregister(original.name)
                edit.commit()
                self.releases.record_session(edit.original.snapshot, original, before, owner)

        wait_store_lock(_commit)

    def release(self, name: str) -> None:
        """Let the calling participant mark itself stopped without signalling."""
        caller = ThreadLaunch.current().name
        with self.registry.store.editing() as edit:
            owner = edit.document.require(name)
            canonical = owner.name
            if edit.document.require(caller).name != canonical:
                raise RelationViolationError(f"Thread {caller!r} cannot release {canonical!r}.")
            owner.process_identity.require_release_by(ProcessIdentity.capture(os.getpid()))
            before = edit.original.snapshot.claim_generation(canonical)
            edit.document.fence_owner(canonical)
            edit.commit()
            self.releases.record(edit.original.snapshot, ((owner, before),))
