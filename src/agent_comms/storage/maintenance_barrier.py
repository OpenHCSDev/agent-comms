"""Durable, default-off wire-root maintenance phase.

A one-time upgrade from code lacking this gate must drain those original workers
before it can rely on the phase. Subsequent cutovers set Draining before
fleet drain and clear it only after known-safe publication or abort. The enabled
witness is never removed: a lost/corrupt state denies instead of returning OFF.
"""

from __future__ import annotations

import json
import os
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator, Iterator, Mapping, MutableMapping
from contextlib import AbstractAsyncContextManager, asynccontextmanager, contextmanager
from contextvars import Context, ContextVar
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Annotated, ClassVar, Literal, Self

from agent_comms.coordination.errors import DrainUnavailable
from agent_comms.errors import RelationViolationError
from agent_comms.execution.process_identity import ProcessIdentity
from agent_comms.execution.launch_runtime import LaunchRuntime
from agent_comms.execution.send_outcome import GrantedSend, HeldSend
from agent_comms.nominal.declared_family import DeclaredFamily
from agent_comms.nominal.field_codec import (
    ClaimId,
    FieldCodec,
    MalformedRecord,
    NullMember,
    RecordMember,
    SubclassUnion,
    WireOmitDefault,
)
from agent_comms.nominal.lifecycle import LifecycleState
from agent_comms.storage.file_observation import FileObservation, FileRevision
from agent_comms.storage.locked_store import DurableFile, LockedStore, RegistryFile, WrittenFile
from agent_comms.storage.private_path import PrivateFileRole
from agent_comms.storage.store_files import (
    UNBOUNDED_STORE_READ,
    AtomicFile,
    RegistryLocking,
    StoreLock,
    StoreReadBudget,
)
from agent_comms_hooks import ToolRefusedError


class MaintenanceHeldError(RelationViolationError, ToolRefusedError, DrainUnavailable):
    """The bus is in maintenance: its readers close and wait for READY. A drain that meets
    the hold is unavailable until maintenance ends, never stopped: an install must not fail
    every unit whose inbox drains during its window."""


class MaintenanceNotHeldError(RelationViolationError):
    """Work only this root's maintenance holder may do, attempted by a process that does not
    hold it."""

    @classmethod
    def unheld(cls, change: str) -> MaintenanceNotHeldError:
        return cls(f"{change} needs this root's maintenance hold, and no install holds it: "
                   "only agent-comms install changes it")


class HeldSends:
    @staticmethod
    @contextmanager
    def open(delegate, *args):
        yield HeldSend()

    @staticmethod
    def pending() -> bool: return True

    @staticmethod
    def require_open():
        raise MaintenanceHeldError("Maintenance holds ingress: the bus is under maintenance")

    @staticmethod
    def selected[T](held: T, granted: T) -> T:
        return held


class GrantedSends:
    @staticmethod
    @contextmanager
    def open(delegate, *args):
        if delegate is None:
            yield GrantedSend()
        else:
            with delegate(*args) as outcome:
                yield outcome

    @staticmethod
    def pending() -> bool: return False

    @staticmethod
    def require_open():
        pass

    @staticmethod
    def selected[T](held: T, granted: T) -> T:
        return granted


class MaintenanceTarget(SubclassUnion):
    """A hold without a target grants no additional runtime attachment."""

    def require_capture(self, runtime: LaunchRuntime) -> None:
        raise MaintenanceNotHeldError("Selected input capture needs a retargeted maintenance hold")

    @abstractmethod
    def allows_runtime(self, runtime: LaunchRuntime) -> bool: ...

    @abstractmethod
    def require_drained_writes_open_to(self, state: MaintenanceState,
                                       holder: MaintenanceHolder) -> None:
        """Whether a writer the outgoing owners settle while they drain may still commit."""


@dataclass(frozen=True)
class NoMaintenanceTarget(NullMember, MaintenanceTarget):
    def allows_runtime(self, runtime: LaunchRuntime) -> bool:
        return False

    def require_drained_writes_open_to(self, state: MaintenanceState,
                                       holder: MaintenanceHolder) -> None:
        """Draining owners still settle their own turns."""


@dataclass(frozen=True)
class TargetRuntime(LaunchRuntime, RecordMember, MaintenanceTarget):
    def allows_runtime(self, runtime: LaunchRuntime) -> bool:
        return self.prefix == runtime.prefix

    def require_capture(self, runtime: LaunchRuntime) -> None:
        if not self.allows_runtime(runtime):
            raise MaintenanceNotHeldError("Selected input capture needs the held target runtime")

    def require_drained_writes_open_to(self, state: MaintenanceState,
                                       holder: MaintenanceHolder) -> None:
        """Retargeted once the outgoing runtime has stopped its owners: from then on only
        the install's holder writes."""
        state.require_open_to(holder)


class MaintenancePhase(DeclaredFamily, LifecycleState, affix="Phase"):
    new_sends = running_sends = HeldSends

    @classmethod
    def target_after(cls, target: MaintenanceTarget) -> MaintenanceTarget:
        return target

    @classmethod
    def holder_dead(cls, state: MaintenanceState) -> bool:
        return not state.operator.alive()

    @classmethod
    def hold_for(cls, barrier: MaintenanceBarrier, state: MaintenanceStatus,
                 operator: MaintenanceOperator) -> MaintenanceState:
        raise MaintenanceHeldError('Another maintenance operation holds this root')

    @classmethod
    def release_for(cls, barrier: MaintenanceBarrier, state: MaintenanceStatus,
                    operator: MaintenanceOperator) -> MaintenanceStatus:
        """End ``operator``'s hold on this root."""
        return barrier.clear(cls.hold_for(barrier, state, operator))

    @classmethod
    def require_held_by(cls, state: MaintenanceState, holder: MaintenanceHolder,
                       change: str) -> None:
        if not holder.holds(state.nonce):
            raise MaintenanceNotHeldError(
                f"{change} needs this root's maintenance hold; another process holds it")

    @classmethod
    def send_new(cls, delegate, *args):
        return cls.new_sends.open(delegate, *args)

    @classmethod
    def send_running(cls, delegate, *args):
        return cls.running_sends.open(delegate, *args)


class DrainingPhase(MaintenancePhase):
    running_sends = GrantedSends

    @classmethod
    def hold_for(cls, barrier: MaintenanceBarrier, state: MaintenanceState,
                 operator: MaintenanceOperator) -> MaintenanceState:
        if state.operator != operator:
            raise MaintenanceHeldError('Another maintenance operation holds this root')
        return state

    @classmethod
    def successors(cls):
        # A wire-compatible cutover clears directly; format migrations may
        # proceed through Paused and Installing before they become READY.
        return (PausedPhase, ReadyPhase)


class PausedPhase(MaintenancePhase):
    @classmethod
    def successors(cls):
        return (InstallingPhase,)


class InstallingPhase(MaintenancePhase):
    @classmethod
    def successors(cls):
        return (ReadyPhase,)


class ReadyPhase(MaintenancePhase):
    new_sends = running_sends = GrantedSends

    @classmethod
    def require_held_by(cls, state: MaintenanceState, holder: MaintenanceHolder,
                       change: str) -> None:
        raise MaintenanceNotHeldError.unheld(change)

    @classmethod
    def target_after(cls, target: MaintenanceTarget) -> MaintenanceTarget:
        return NoMaintenanceTarget()

    @classmethod
    def holder_dead(cls, state: MaintenanceState) -> bool:
        return False

    @classmethod
    def hold_for(cls, barrier: MaintenanceBarrier, state: MaintenanceStatus,
                 operator: MaintenanceOperator) -> MaintenanceState:
        return barrier.begin(operator)

    @classmethod
    def release_for(cls, barrier: MaintenanceBarrier, state: MaintenanceStatus,
                    operator: MaintenanceOperator) -> MaintenanceStatus:
        """Nothing is held, so nothing is left to end."""
        return state

    @classmethod
    def successors(cls):
        return (DrainingPhase,)


class DeadHolderReleasedPhase(ReadyPhase):
    """The stored operator is the dead incarnation whose hold this record released."""


# The holding operation hands its nonce to its own child processes through this variable.
HOLDER_NONCE = "AGENT_COMMS_MAINTENANCE_HOLDER"


class MaintenanceSelection(ABC):
    """A selected request claim or a view of the process's inherited environment."""

    @abstractmethod
    def resolved(self) -> MaintenanceHolder: ...


class InheritedMaintenanceSelection(MaintenanceSelection):
    def resolved(self) -> MaintenanceHolder:
        return MaintenanceHolder.from_environment(os.environ)


class MaintenanceHolder(SubclassUnion, MaintenanceSelection):
    """One request's maintenance claim, or its process's inherited claim outside requests."""

    _selected: ClassVar[ContextVar[MaintenanceSelection]] = ContextVar(
        "maintenance_holder", default=InheritedMaintenanceSelection())

    def resolved(self) -> MaintenanceHolder:
        return self

    @abstractmethod
    def holds(self, nonce: ClaimId) -> bool: ...

    @abstractmethod
    def exported(self, environment: MutableMapping[str, str]) -> None: ...

    def request_text(self) -> str:
        """The holder a probe request carries; older workers decode empty as no holder."""
        return ""

    @classmethod
    def current(cls) -> MaintenanceHolder:
        return cls._selected.get().resolved()

    @classmethod
    def from_environment(cls, environment: Mapping[str, str]) -> MaintenanceHolder:
        """Decode the process's maintenance authority at its environment boundary.

        An empty value is the old-runtime spelling of no holder (interpreter_operation.py:326).
        """
        text = environment.get(HOLDER_NONCE)
        if not text:
            return NoMaintenanceHolder()
        return MaintenanceClaimHolder(FieldCodec.decode(ClaimId, text))

    @contextmanager
    def selected(self) -> Iterator[Self]:
        """A resident host's concurrent requests never borrow another request's claim."""
        token = self._selected.set(self)
        try:
            yield self
        finally:
            self._selected.reset(token)

    @classmethod
    def in_context(cls, context: Context) -> Context:
        """Carry this request's claim across a joined executor boundary."""
        context.run(cls._selected.set, cls.current())
        return context

    @staticmethod
    def outside(environment: Mapping[str, str]) -> dict[str, str]:
        """``environment`` as a child that outlives holds starts with it: it takes each
        request's holder from the request, never from its launch."""
        child = dict(environment)
        child.pop(HOLDER_NONCE, None)
        return child

    @contextmanager
    def acting(self) -> Iterator[Self]:
        """This process, and every child it starts, acts as this holder while the block
        lasts, restoring its previous holder afterward."""
        previous = MaintenanceHolder.from_environment(os.environ)
        with self.selected():
            self.exported(os.environ)
            try:
                yield self
            finally:
                previous.exported(os.environ)


@dataclass(frozen=True)
class NoMaintenanceHolder(NullMember, MaintenanceHolder):
    def holds(self, nonce: ClaimId) -> bool:
        return False

    def exported(self, environment: MutableMapping[str, str]) -> None:
        environment.pop(HOLDER_NONCE, None)


@dataclass(frozen=True)
class MaintenanceClaimHolder(RecordMember, MaintenanceHolder):
    nonce: ClaimId

    def holds(self, nonce: ClaimId) -> bool:
        return nonce == self.nonce

    def exported(self, environment: MutableMapping[str, str]) -> None:
        environment[HOLDER_NONCE] = self.request_text()

    def request_text(self) -> str:
        return str(self.nonce)


class MaintenanceStatus:
    """Absent witness is READY; stored phases derive from their record."""

    phase = ReadyPhase
    generation = 0

    @property
    def turn_pending(self) -> bool:
        return self.phase.new_sends.pending()

    def allows_runtime(self, runtime: LaunchRuntime) -> bool:
        return False

    def observed(self, barrier: MaintenanceBarrier) -> MaintenanceStatus:
        return self

    async def observed_async(self, barrier: MaintenanceBarrier) -> MaintenanceStatus:
        return self

    def require_open(self) -> None:
        self.phase.new_sends.require_open()

    def selected[T](self, *, held: T, granted: T) -> T:
        """The caller's answer for this phase's ingress; the barrier names no caller's facts."""
        return self.phase.new_sends.selected(held, granted)

    def require_open_to(self, holder: MaintenanceHolder) -> None:
        """Open, or held by ``holder``: the operation holding maintenance still runs its own reads."""
        self.require_open()

    def require_drained_writes_open_to(self, holder: MaintenanceHolder) -> None:
        self.require_open_to(holder)

    def require_held_by(self, holder: MaintenanceHolder, change: str) -> None:
        """``change`` runs only in the process holding this root's maintenance: a root that
        never enabled maintenance has no holder."""
        raise MaintenanceNotHeldError.unheld(change)

    def require_capture(self, runtime: LaunchRuntime) -> MaintenanceState:
        raise MaintenanceNotHeldError.unheld("Selected input capture")


@dataclass(frozen=True, eq=False)
class MaintenanceOperator(ProcessIdentity, declared_name=None):
    """A hold belongs to this exact process, using the existing identity codec."""

    @classmethod
    def current(cls) -> Self:
        identity = ProcessIdentity.capture(os.getpid())
        return cls(identity.pid, identity.start_time)


class NoMaintenanceWitness(NullMember):
    """An absent file, not a malformed or incomplete enabled witness."""

    def read_state(self, state: MaintenanceState | NoMaintenanceWitness, root: Path) -> MaintenanceStatus:
        return state.without_marker()

    def without_marker(self) -> MaintenanceStatus:
        return MaintenanceStatus()

    def require_marker(self, marker: MaintenanceMarker, root: Path) -> MaintenanceState:
        raise RelationViolationError("Maintenance witness incomplete; new turns held")

    def applied_to(self, state: MaintenanceState) -> MaintenanceState:
        return state


class MaintenanceWitness:
    """Private witness decoding shared by the marker, state and target declarations."""

    @classmethod
    def observe_file(cls, path: Path) -> Self | NoMaintenanceWitness:
        try:
            source = PrivateFileRole.stream(
                path, RelationViolationError("Maintenance witness is not private and regular"))
        except FileNotFoundError:
            return NoMaintenanceWitness()
        except OSError as error:
            raise RelationViolationError("Maintenance witness is inaccessible") from error
        try:
            with source:
                if os.fstat(source.fileno()).st_size > 4096:
                    raise RelationViolationError(
                        "Maintenance witness is not private and regular")
                return FieldCodec.decode(cls, FieldCodec.parse(source.read()))
        except (OSError, MalformedRecord) as error:
            raise RelationViolationError("Maintenance witness is invalid") from error


@dataclass(frozen=True, kw_only=True)
class MaintenanceMarker(DurableFile, MaintenanceWitness):
    filename = ".maintenance-enabled"
    version: Literal[2]
    root: str
    generation: int

    def __post_init__(self):
        if not 0 < self.generation < 1 << 63:
            raise ValueError("Maintenance generation is outside its allocation domain")

    def read_state(self, state: MaintenanceState | NoMaintenanceWitness, root: Path) -> MaintenanceStatus:
        held = state.require_marker(self, root)
        return HoldTarget.observe_file(HoldTarget.path_in(root)).applied_to(held)


@dataclass(frozen=True, kw_only=True)
class MaintenanceState(MaintenanceMarker, MaintenanceStatus):
    filename = ".maintenance-state"
    operator: MaintenanceOperator
    nonce: ClaimId
    phase: type[MaintenancePhase]
    target: Annotated[MaintenanceTarget, WireOmitDefault()] = field(
        default_factory=NoMaintenanceTarget
    )

    def allows_runtime(self, runtime: LaunchRuntime) -> bool:
        return self.target.allows_runtime(runtime)

    def observed(self, barrier: MaintenanceBarrier) -> MaintenanceStatus:
        if self.phase.holder_dead(self):
            return barrier.release_dead(self)
        return self

    async def observed_async(self, barrier: MaintenanceBarrier) -> MaintenanceStatus:
        if self.phase.holder_dead(self):
            return await barrier.release_dead_async(self)
        return self

    def without_marker(self) -> MaintenanceStatus:
        raise RelationViolationError("Maintenance witness incomplete; new turns held")

    def require_marker(self, marker: MaintenanceMarker, root: Path) -> MaintenanceState:
        if (
            marker
            != MaintenanceMarker(
                version=self.version, root=str(root.resolve()), generation=self.generation
            )
            or self.root != marker.root
        ):
            raise RelationViolationError("Maintenance witness inconsistent; new turns held")
        return self

    @contextmanager
    def holding(self) -> Iterator[Self]:
        """This process, and every child it starts, acts as this hold's holder while the
        block lasts."""
        with MaintenanceClaimHolder(self.nonce).acting():
            yield self

    def successor(self, phase: type[MaintenancePhase], nonce: ClaimId) -> MaintenanceState:
        if not self.phase().may_become(phase()):
            raise ValueError('Maintenance transition requires a valid expected successor')
        return self.in_phase(phase, nonce)

    def in_phase(self, phase: type[MaintenancePhase], nonce: ClaimId) -> MaintenanceState:
        """Ordinary and dead-holder transitions share the phase's target lifetime."""
        return self.advanced(nonce, phase=phase, target=phase.target_after(self.target))

    def advanced(self, nonce: ClaimId, **changes: object) -> MaintenanceState:
        """Every rewrite of a hold takes the next generation and a fresh nonce."""
        return replace(self, generation=self.generation + 1, nonce=nonce, **changes)

    def require_open_to(self, holder: MaintenanceHolder) -> None:
        if not holder.holds(self.nonce):
            self.require_open()

    def require_drained_writes_open_to(self, holder: MaintenanceHolder) -> None:
        self.target.require_drained_writes_open_to(self, holder)

    def require_held_by(self, holder: MaintenanceHolder, change: str) -> None:
        self.phase.require_held_by(self, holder, change)

    def require_capture(self, runtime: LaunchRuntime) -> MaintenanceState:
        self.require_held_by(MaintenanceHolder.current(), "Selected input capture")
        self.target.require_capture(runtime)
        return self

    def require_draining(self) -> None:
        if self.phase is not DrainingPhase:
            raise ValueError('Only an acquired draining phase can be cleared')


@dataclass(frozen=True, kw_only=True)
class HoldTarget(DurableFile, MaintenanceWitness):
    """The runtime a hold lets through, kept beside the witness. Only runtimes that know targets
    read this file, so the witness keeps the shape every runtime that may still observe,
    restore or recover this root reads. It applies only to the witness write that stamped it:
    an interrupted write leaves no target, the closed side."""

    filename = ".maintenance-target"
    generation: int
    nonce: ClaimId
    target: MaintenanceTarget

    def applied_to(self, state: MaintenanceState) -> MaintenanceState:
        if (self.generation, self.nonce) != (state.generation, state.nonce):
            return state
        return replace(state, target=self.target)


class FreshIngress:
    """A new operation checks the root's existing witness before entering stores."""

    __slots__ = ()

    @classmethod
    def require_entry_open(cls, root: Path) -> None:
        MaintenanceBarrier(RegistryFile.path_in(root)).assert_open_unlocked()


class MaintenanceIngress(ABC):
    @abstractmethod
    def ingress_async(self) -> AbstractAsyncContextManager[MaintenanceStatus]: ...


class UncoordinatedIngress(MaintenanceIngress):
    @asynccontextmanager
    async def ingress_async(self) -> AsyncIterator[MaintenanceStatus]:
        yield MaintenanceStatus()


UNCOORDINATED_INGRESS = UncoordinatedIngress()


class MaintenanceBarrier(MaintenanceIngress):
    """One root's phase owner; writer and readers use the same durable witness.

    Phase transitions and input permission use the registry's existing lock.
    This is cooperative same-UID maintenance control, not authority over old code
    or hostile clients.
    """

    def __init__(self, registry_path: Path):
        self.registry_path = Path(registry_path)
        self.marker_path = MaintenanceMarker.path_in(self.registry_path.parent)
        self.state_path = MaintenanceState.path_in(self.registry_path.parent)
        self.target_path = HoldTarget.path_in(self.registry_path.parent)
        self.observations: dict[tuple[FileObservation, ...], MaintenanceStatus] = {}

    @property
    def witness_paths(self) -> tuple[Path, ...]:
        return self.marker_path, self.state_path, self.target_path

    def _current_unlocked(self) -> MaintenanceStatus:
        """Reuse an unchanged witness, never a timed permission or a writable mirror.

        All three physical revisions matter: loss/corruption of a companion
        must still refuse even if the generation marker itself did not move.
        Checks remain under the registry lock that excludes publication.
        """
        revision = tuple(FileRevision.capture(path, follow_symlinks=False) for path in self.witness_paths)
        if revision not in self.observations:
            status = self._read_witness()
            if revision != tuple(FileRevision.capture(path, follow_symlinks=False) for path in self.witness_paths):
                raise RelationViolationError("Maintenance witness changed during observation")
            self.observations = {revision: status}
        return self.observations[revision]

    def _read_witness(self) -> MaintenanceStatus:
        """Decode one changed paired witness; incomplete publication always refuses."""
        marker = MaintenanceMarker.observe_file(self.marker_path)
        state = MaintenanceState.observe_file(self.state_path)
        return marker.read_state(state, self.registry_path.parent)

    def current_unlocked(self) -> MaintenanceStatus:
        return self._current_unlocked().observed(self)

    def _release_dead_unlocked(self, expected: MaintenanceState) -> MaintenanceStatus:
        current = self._current_unlocked()
        if current != expected:
            return current
        self._write_unlocked(expected.in_phase(DeadHolderReleasedPhase, ClaimId.mint()))
        raise MaintenanceHeldError(
            f"Maintenance released dead holder pid={expected.operator.pid} "
            f"start_time={expected.operator.start_time}; ingress reopened"
        )

    def release_dead(self, expected: MaintenanceState) -> MaintenanceStatus:
        # Registry acquisition serializes maintenance writes. Observation releases
        # a dead holder before borrowing a shared registry input scope.
        with RegistryLocking.write_guard(self.registry_path):
            return self._release_dead_unlocked(expected)

    async def release_dead_async(self, expected: MaintenanceState) -> MaintenanceStatus:
        async with RegistryLocking.write_guard_async(self.registry_path):
            return self._release_dead_unlocked(expected)

    def assert_open_unlocked(self) -> MaintenanceStatus:
        hold = self.current_unlocked()
        hold.require_open_to(MaintenanceHolder.current())
        return hold

    def assert_drained_writes_open_unlocked(self) -> None:
        """A carried file its draining owners settle refuses every other writer once retargeted."""
        self.current_unlocked().require_drained_writes_open_to(MaintenanceHolder.current())

    def read(self) -> MaintenanceStatus:
        return self.current_unlocked()

    @contextmanager
    def capturing(self, runtime: LaunchRuntime) -> Iterator[MaintenanceState]:
        """Borrow a current retargeted hold; never acquire, refresh or rewrite it."""
        held = self.read().require_capture(runtime)
        yield held
        if self.read().require_capture(runtime) != held:
            raise MaintenanceNotHeldError("Maintenance changed during selected input capture")

    def held_by(self, operator: MaintenanceOperator) -> MaintenanceState:
        """``operator``'s hold as the root records it now, in whatever phase it is in."""
        state = self.read()
        return state.phase.hold_for(self, state, operator)

    def released_by(self, operator: MaintenanceOperator) -> MaintenanceStatus:
        """End ``operator``'s hold as the root records it now; an open root stays open."""
        state = self.read()
        return state.phase.release_for(self, state, operator)

    def _write_unlocked(self, hold: MaintenanceState) -> None:
        marker = MaintenanceMarker(version=hold.version, root=hold.root,
                                   generation=hold.generation)
        hold.require_marker(marker, self.registry_path.parent)
        marker_text = json.dumps(FieldCodec.encode(marker), sort_keys=True)
        # The witness never carries the target: a rollback restores the outgoing runtime,
        # which reads the witness strictly and has no target field.
        state_text = json.dumps(FieldCodec.encode(replace(hold, target=NoMaintenanceTarget())),
                                sort_keys=True)
        target_text = json.dumps(FieldCodec.encode(HoldTarget(
            generation=hold.generation, nonce=hold.nonce, target=hold.target)), sort_keys=True)
        # The target leads, stamped for this write; the marker leads the state so an
        # interrupted replacement still holds new turns.
        AtomicFile(self.target_path).write_text(target_text)
        AtomicFile(self.marker_path).write_text(marker_text)
        AtomicFile(self.state_path).write_text(state_text)

    def begin(self, operator: MaintenanceOperator) -> MaintenanceState:
        """Hold new turns before fleet drain; an uncertain write stays closed. A wait past
        5 s names the registry's holders in the install's log."""
        with RegistryLocking.write_guard(self.registry_path):
            current = self._current_unlocked()
            # A successor takes an abandoned hold without briefly reopening
            # ingress or making the owner repeat its install command.
            if not current.phase.holder_dead(current):
                current.require_open()
            hold = MaintenanceState(version=2, root=str(self.registry_path.parent.resolve()),
                                    generation=current.generation + 1, operator=operator,
                                    nonce=ClaimId.mint(), phase=DrainingPhase)
            self._write_unlocked(hold)
            return hold

    def retarget(self, expected: MaintenanceState, runtime: LaunchRuntime) -> MaintenanceState:
        """Transfer a drained hold to the runtime that stops its outgoing readers."""
        with RegistryLocking.write_guard(self.registry_path):
            self.require_draining_unlocked(expected)
            hold = expected.advanced(ClaimId.mint(), target=TargetRuntime(runtime.interpreter))
            self._write_unlocked(hold)
            return hold

    def _advance_unlocked(self, expected: MaintenanceState,
                          phase: type[MaintenancePhase]) -> MaintenanceState:
        if self.current_unlocked() != expected:
            raise RelationViolationError('Maintenance generation/operator changed')
        hold = expected.successor(phase, ClaimId.mint())
        self._write_unlocked(hold)
        return hold

    def advance(self, expected: MaintenanceState,
                phase: type[MaintenancePhase]) -> MaintenanceState:
        with RegistryLocking.write_guard(self.registry_path):
            return self._advance_unlocked(expected, phase)

    def clear(self, expected: MaintenanceState) -> MaintenanceState:
        """Finish a known-safe drain or abort; never infer safety from an error."""
        expected.require_draining()
        return self.advance(expected, ReadyPhase)

    def require_draining_unlocked(self, expected: MaintenanceState) -> None:
        """Require this cutover's captured phase under the registry lock."""
        expected.require_draining()
        if self.current_unlocked() != expected:
            raise RelationViolationError(
                'Maintenance generation/operator changed'
            )

    @contextmanager
    def allow_input(self) -> Iterator[MaintenanceStatus]:
        """Check input permission under its registry authority, never around a Bus write."""
        self.current_unlocked()
        with RegistryLocking.read_guard(self.registry_path):
            status = self._current_unlocked()
            status.require_open_to(MaintenanceHolder.current())
            yield status

    @asynccontextmanager
    async def ingress_async(self) -> AsyncIterator[MaintenanceStatus]:
        """Acquire the same ingress gate without blocking a native event loop.

        The borrower writes synchronously, then releases before waiting for
        pipe drain or a native response.
        """
        await self._current_unlocked().observed_async(self)
        async with RegistryLocking.read_guard_async(self.registry_path):
            yield self._current_unlocked()


class CarriedFile(DurableFile, WrittenFile):
    """A file every installation carries; its kind declares which writers maintenance refuses,
    so the install's carry check never charges another writer's change."""

    __slots__ = ()

    @classmethod
    def require_maintenance_open_at(cls, path: Path) -> None:
        """Refuse the writers this kind's maintenance policy holds out of ``path``."""
        maintenance_at = cls.maintenance_at(path)
        cls._require_maintenance_open_at_step(path, maintenance_at)

    @classmethod
    @abstractmethod
    def _require_maintenance_open_at_step(cls, path: Path, maintenance_at) -> None:
        ...

    @classmethod
    def maintenance_at(cls, path: Path) -> MaintenanceBarrier:
        return MaintenanceBarrier(RegistryFile.path_in(cls.bus_root(path)))

    def require_maintenance_open(self) -> None:
        self.require_maintenance_open_at(self.path)


class HolderWrittenFile(CarriedFile):
    """While maintenance runs, only its holder writes this file."""

    __slots__ = ()

    @classmethod
    def _require_maintenance_open_at_step(cls, path: Path, maintenance_at) -> None:
        maintenance_at.assert_open_unlocked()


class DrainSettledFile(CarriedFile):
    """Stopping owners settle their turns in this file: past the drain only the install's
    holder commits."""

    __slots__ = ()

    @classmethod
    def _require_maintenance_open_at_step(cls, path: Path, maintenance_at) -> None:
        maintenance_at.assert_drained_writes_open_unlocked()


class CarriedDocument[T](LockedStore[T], HolderWrittenFile, declared_name=None):
    """A JSON document every installation carries, replaced only through its own write."""

    __slots__ = ()

    @classmethod
    @contextmanager
    def write_guard(
        cls, path: Path, *, read_budget: StoreReadBudget = UNBOUNDED_STORE_READ,
    ) -> Iterator[StoreLock]:
        """Refuse before an editor can prepare changes under this document's lock."""
        with super().write_guard(path, read_budget=read_budget) as lock:
            cls.require_maintenance_open_at(path)
            yield lock

    @classmethod
    @asynccontextmanager
    async def write_guard_async(
        cls, path: Path, *, read_budget: StoreReadBudget = UNBOUNDED_STORE_READ,
    ) -> AsyncIterator[StoreLock]:
        async with super().write_guard_async(path, read_budget=read_budget) as lock:
            cls.require_maintenance_open_at(path)
            yield lock
