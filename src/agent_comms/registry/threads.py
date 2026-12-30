"""Threads: declaration and persistence owners."""

from __future__ import annotations

import time
from abc import ABC, abstractmethod
from collections.abc import Callable, Container, Mapping
from dataclasses import dataclass, field, fields, replace
from functools import cached_property
from pathlib import Path
from typing import Annotated, ClassVar, Protocol

from metaclass_registry.declared_family import DeclaredFamily

from agent_comms.errors import RelationViolationError
from agent_comms.execution.agent_backend import AgentBackend, NewThreadBackend, RuntimeLocation
from agent_comms.execution.process_identity import NoProcess
from agent_comms.execution.cli_inbox_backend import CliInboxBackend
from agent_comms.execution.process_platform import ProcessIdentity, ProcessState
from agent_comms.execution.thread_launch import ThreadLaunch, ThreadLaunchSource
from agent_comms.execution.native_arguments import SelectedModel
from agent_comms.execution.pi_vocabulary import (
    NoThinkingOverride,
    ServiceTier,
    ThinkingChoice,
    ThinkingLevelField,
)
from agent_comms.execution.session_file import NoSessionFile, SessionFile
from agent_comms.execution.turn_lease import (
    FinishedTurn,
    NoTurnRecord,
    StoredTurnRecord,
    TurnDeclaration,
    TurnLease,
    TurnLeaseFence,
    TurnRecord,
    TurnState,
)
from agent_comms.execution.turn_phase import CancellingPhase, TurnPhase
from agent_comms.messaging.channel_sources import ChannelMemberSource
from agent_comms.messaging.channel_targets import DeclaredTag, PersonalChannelTarget, Tag
from agent_comms.messaging.routing import InstallResume, NoInstallResume
from python_introspect.nominal.field_codec import (
    Argument,
    Catalog,
    FieldCodec,
    NullMember,
    RegistrationPolicy,
    SingleFieldValue,
    SubclassUnion,
    WireOmitDefault,
    WireRequired,
)
from agent_comms.nominal.field_codec import PresenceExclude, TurnId
from python_introspect.nominal.lifecycle import LifecycleState
from python_introspect.nominal.lifecycle_capability import Executing
from python_introspect.nominal.registration_inheritance import (
    InheritApplied,
    InheritEmpty,
    InheritPrevious,
    RegistrationInheritance,
)
from agent_comms.planning.goal_control import GoalFailureOwner
from agent_comms.planning.goal_mutation import GoalFork
from agent_comms.planning.goals import GoalConsentRequired, GoalDeclaration, NoGoal
from agent_comms.planning.task_scope import TaskScope
from agent_comms.projects.checkouts import Checkout
from agent_comms.registry.activity import ObservedActivity
from agent_comms.registry.agent_settings_wire import (
    ContextEditSetting,
    ModelSetting,
    ServiceTierSetting,
    ThinkingSetting,
)
from agent_comms.registry.cli_identity import CliIdentity, UnreportedCliIdentity
from agent_comms.registry.model_access import UnsupportedCliModelAccess
from agent_comms.registry.heartbeat_delivery import (
    HeartbeatDelivery,
    OffHeartbeatDelivery,
)
from agent_comms.registry.presence_reads import PresenceThread, TaggedThreadSource
from agent_comms.registry.task_owner import TaskOwner
from agent_comms.registry.thread_creation import (
    CreationSeconds,
    CreationTime,
    GeneratedCreationTime,
)
from agent_comms.registry.thread_identity import (
    AgentThreadRole,
    ObservedTurn,
    OfferedTools,
    OwnerIdentity,
    ThreadIncarnation,
    ThreadIncarnationRecord,
    ThreadRole,
    TurnFence,
    TurnIdentity,
    UnobservedTools,
)
from agent_comms.execution.runtime_info import RuntimeInfo
from agent_comms.registry.thread_connection import CliConnection, NativeConnection, ThreadConnection
from agent_comms.registry.thread_model import (
    CatalogSelection,
    CliInboxSelection,
    CliInboxThreadModel,
    DeclaredModel,
    HarnessSelection,
    HarnessThreadModel,
    ModelSelection,
    NativeModelText,
    ThreadModel,
    UnselectedModel,
)
from agent_comms.registry.thread_presentation import (
    BusHeldThreadOwnerBinding,
    ThreadOwnerBinding,
    ThreadPresentation,
    UnavailableThreadOwnerBinding,
)
from agent_comms.registry.thread_reads import ThreadCheckoutSource, ThreadOwnerSource
from agent_comms.registry.thread_settings import (
    CliInboxSettings,
    ContextEditPolicy,
    ThreadConfig,
    ThreadSettings,
)
from agent_comms.registry.thread_status import ServiceThreadStatus, ThreadStatus
from agent_comms.registry.thread_storage import (
    AssignedStorageRoots,
    ThreadStorage,
    UnassignedThreadStorage,
)
from agent_comms.registry.thread_text import (
    NoParent,
    NoThreadText,
    ThreadParent,
    ThreadText,
)
from agent_comms.storage.locked_store import DurableFile, PatternFile
from agent_comms_hooks import ToolRefusedError


class ThreadCommandAvailability:
    @classmethod
    def available_for(cls, status: ThreadStatus, *, process: ProcessState) -> bool:
        return True

    @classmethod
    def available_for_thread(cls, thread: Thread, status: ThreadStatus) -> bool:
        return cls.available_for(status, process=thread.process_identity)


class NativeOwnerCommand(ThreadCommandAvailability):
    @classmethod
    def available_for_thread(cls, thread: Thread, status: ThreadStatus) -> bool:
        return thread.native_command_available(cls, status)


class ExternalOwnerCommand(ThreadCommandAvailability):
    @classmethod
    def available_for_thread(cls, thread: Thread, status: ThreadStatus) -> bool:
        return thread.external_command_available(cls, status)


class ConfigurableThreadCommand(ThreadCommandAvailability):
    """A configuration command available to native Pi threads and independent CLI-inbox threads."""

    @classmethod
    def available_for_thread(cls, thread: Thread, status: ThreadStatus) -> bool:
        return thread.configurable_command_available(cls, status)


class ForkableThreadCommand(ThreadCommandAvailability):
    """A fork command available on any independent thread whose backend supports forking."""

    @classmethod
    def available_for_thread(cls, thread: Thread, status: ThreadStatus) -> bool:
        return thread.fork_command_available(cls, status)


class InheritThreadBackend(RegistrationInheritance[type[AgentBackend]]):
    """Keep a thread's native backend across re-registrations; switch cleanly across execution kinds."""

    @classmethod
    def apply(
        cls, incoming: type[AgentBackend], previous: type[AgentBackend],
    ) -> type[AgentBackend]:
        return incoming.registered_over(previous)


class OwnerLifecycleControl(ThreadCommandAvailability):
    @classmethod
    def available_for(cls, status: ThreadStatus, *, process: ProcessState) -> bool:
        return status.allows_owner_control()


class StartOwnerControl(OwnerLifecycleControl):
    @classmethod
    def available_for(cls, status: ThreadStatus, *, process: ProcessState) -> bool:
        return status.allows_owner_start(process=process)


class ArchiveOwnerControl(OwnerLifecycleControl):
    @classmethod
    def available_for(cls, status: ThreadStatus, *, process: ProcessState) -> bool:
        return bool(status.stopped_items(status))


class ConversationPreparation[T](ABC):
    @abstractmethod
    def native(self) -> T: ...

    @abstractmethod
    def external(self) -> T: ...





@dataclass(frozen=True)
class ThreadWorkState(DeclaredFamily, LifecycleState, affix="ThreadWorkState"):
    """Order availability belongs to the thread, independently of process presence."""

    @classmethod
    def successors(cls) -> tuple[type[LifecycleState], ...]:
        return ThreadWorkState.members_with(ThreadWorkState)

    @abstractmethod
    def candidates(self, thread: Thread) -> tuple[Thread, ...]: ...

    @abstractmethod
    def require_assignment(self) -> None: ...


class ReadyThreadWorkState(ThreadWorkState):
    def candidates(self, thread: Thread) -> tuple[Thread, ...]:
        return (thread,)

    def require_assignment(self) -> None:
        pass


class ParkedThreadWorkState(ThreadWorkState):
    def candidates(self, thread: Thread) -> tuple[Thread, ...]:
        return ()

    def require_assignment(self) -> None:
        raise RelationViolationError(
            "The teammate parked this thread; resume it before assigning work."
        )


class NextTurnSetting(ABC):
    """One next-turn setting a configuration request either sets or keeps."""

    @abstractmethod
    def configured(self, thread: Thread) -> Thread: ...


class KeptSetting(NextTurnSetting):
    """The request leaves the thread's current value in place."""

    def configured(self, thread: Thread) -> Thread:
        return thread


class ThreadConfigurationTarget(Protocol):
    def set_thread_configuration(
        self, original: Thread, configuration: NextTurnConfiguration,
    ) -> Thread: ...

    def fork_for_model_switch(
        self, original: Thread, configuration: NextTurnConfiguration,
    ) -> NativeThread: ...

    def leave_model_for(self, original: Thread, following: ThreadModel) -> None: ...

    def start_model_harness(self, model: HarnessModelChoice, thread: Thread) -> None: ...

    def switch_to_cli_inbox(self, name: str) -> ExternalThread: ...

    def switch_to_native(self, name: str) -> NativeThread: ...

    def set_cli_inbox_configuration(
        self, original: Thread, model: ThreadModel, configuration: NextTurnConfiguration,
    ) -> ExternalThread: ...


class OwnerAuthority(ABC):
    """What an owner-only effect asks of the request it serves: whether the owner made it."""

    @abstractmethod
    def require_human(self) -> None: ...


class ShellAuthority(OwnerAuthority):
    """A command line: any agent with a shell runs one, so it never stands for the owner."""

    def require_human(self) -> None:
        raise RelationViolationError(
            "A CLI harness session starts only from the owner's pick in the app.")


class ModelChoice(NextTurnSetting, SubclassUnion, ModelSelection, affix="Model"):
    def require_model_change(self, thread: Thread) -> None:
        """Native and kept choices apply to any independent thread (forking CLI-inbox threads)."""

    def require_model_launch(self, authority: OwnerAuthority) -> None:
        """Only a pick that launches a session asks for launch authority."""

    @abstractmethod
    def apply_to_thread(
        self, threads: ThreadConfigurationTarget, original: Thread, configuration: NextTurnConfiguration,
    ) -> Thread: ...

    def apply_for(
        self, authority: OwnerAuthority, threads: ThreadConfigurationTarget,
        original: Thread, configuration: NextTurnConfiguration,
    ) -> Thread:
        """Apply this pick for the request ``authority`` describes; only a pick that starts a
        session, spending the owner's usage, asks it anything."""
        self.require_model_change(original)
        self.require_model_launch(authority)
        return self.apply_to_thread(threads, original, configuration)


class ChosenModel(NativeModelText, ModelChoice):
    __slots__ = ()

    def __init__(self, text: str) -> None:
        """A choice the owner cannot launch is refused here, not at the next wake."""
        super().__init__(text)
        SelectedModel.decode(self.text)

    def configured(self, thread: Thread) -> Thread:
        target_backend = thread.backend.configured_for(SelectedModel.decode(self.text).provider_type)
        if target_backend is not thread.backend:
            return replace(
                thread,
                model=DeclaredModel(self.text),
                backend=target_backend,
                session_file=NoSessionFile(),
            )
        return replace(thread, model=DeclaredModel(self.text))

    def apply_to_thread(
        self, threads: ThreadConfigurationTarget, original: Thread, configuration: NextTurnConfiguration,
    ) -> Thread:
        return original.apply_chosen_model(threads, configuration)


class CliInboxModelConfiguration(ModelChoice, declared_name=None):
    """Move a thread onto its CLI inbox with the selected model."""

    __slots__ = ()

    def require_model_change(self, thread: Thread) -> None:
        thread.require_model_pick()

    @abstractmethod
    def stored(self, original: Thread) -> ThreadModel:
        """The model this selection keeps on the CLI inbox."""

    def apply_to_thread(
        self, threads: ThreadConfigurationTarget, original: Thread, configuration: NextTurnConfiguration,
    ) -> Thread:
        configuration.require_cli_inbox(original.name)
        stored = self.stored(original)
        threads.leave_model_for(original, stored)
        return threads.set_cli_inbox_configuration(
            original.apply_cli_inbox(threads), stored, configuration)


class CliInboxModelChoice(CliInboxSelection, CliInboxModelConfiguration):
    """Selecting plain CLI inbox keeps the native model for switching back."""

    __slots__ = ()

    def configured(self, thread: Thread) -> Thread:
        return replace(thread, model=CliInboxThreadModel())

    def stored(self, original: Thread) -> ThreadModel:
        return original.model.on_plain_cli_inbox()


class HarnessModelChoice(HarnessSelection, CliInboxModelConfiguration):
    """Picking a CLI harness's model: the thread moves onto the CLI inbox (keeping its identity),
    records the harness's model, and the harness starts a session on it as that thread."""

    __slots__ = ()

    def configured(self, thread: Thread) -> Thread:
        return replace(thread, model=HarnessThreadModel(self.text))

    def require_model_launch(self, authority: OwnerAuthority) -> None:
        authority.require_human()
        self.harness.require_startable()

    def stored(self, original: Thread) -> ThreadModel:
        return HarnessThreadModel(self.text)

    def apply_to_thread(
        self, threads: ThreadConfigurationTarget, original: Thread, configuration: NextTurnConfiguration,
    ) -> Thread:
        """A thread on another provider forks, as a native pick across providers does, and
        the harness starts as the fork; a thread on this harness, or on none, moves."""
        moving = (threads.fork_for_model_switch(original, configuration)
                  if self.crosses_provider_from(original.model) else original)
        moved = super().apply_to_thread(threads, moving, configuration)
        threads.start_model_harness(self, moved)
        return moved


class KeptModel(UnselectedModel, KeptSetting, ModelChoice):
    __slots__ = ()

    def apply_to_thread(
        self, threads: ThreadConfigurationTarget, original: Thread, configuration: NextTurnConfiguration,
    ) -> Thread:
        return original.apply_kept_model(threads, configuration)


class ServiceTierChoice(NextTurnSetting, SubclassUnion, affix="ServiceTier"):
    def require_kept(self, refusal: Exception) -> None:
        """A thread whose CLI picks its own provider tier takes none: asking raises ``refusal``."""
        raise refusal


@dataclass(frozen=True, slots=True)
class ChosenServiceTier(SingleFieldValue, ServiceTierChoice):
    tier: ServiceTier

    def configured(self, thread: Thread) -> Thread:
        return replace(thread, service_tier=self.tier)


@dataclass(frozen=True, slots=True)
class KeptServiceTier(NullMember, KeptSetting, ServiceTierChoice):
    def require_kept(self, refusal: Exception) -> None:
        pass


class ContextEditChoice(NextTurnSetting, SubclassUnion, affix="ContextEdit"):
    pass


@dataclass(frozen=True, slots=True)
class ChosenContextEdit(SingleFieldValue, ContextEditChoice):
    policy: ContextEditPolicy

    def configured(self, thread: Thread) -> Thread:
        return replace(thread, context_edit_policy=self.policy)


@dataclass(frozen=True, slots=True)
class KeptContextEdit(NullMember, KeptSetting, ContextEditChoice):
    pass


@dataclass(frozen=True, kw_only=True)
class NextTurnConfiguration:
    """The stored settings one request sets or keeps for the next turn."""

    model: Annotated[
        ModelChoice, Catalog(ModelSetting), Argument(flags=("--model",))
    ] = KeptModel()
    thinking_level: Annotated[
        ThinkingLevelField, Catalog(ThinkingSetting),
        Argument(flags=("--thinking",)),
    ] = NoThinkingOverride
    service_tier: Annotated[
        ServiceTierChoice, Catalog(ServiceTierSetting),
        Argument(flags=("--service-tier",)),
    ] = KeptServiceTier()
    context_edit_policy: Annotated[
        ContextEditChoice, Catalog(ContextEditSetting),
        Argument(flags=("--context-edit-policy",)),
    ] = KeptContextEdit()

    def configured(self, thread: Thread) -> Thread:
        self.model.require_model_change(thread)
        thought = replace(thread, thinking_level=self.thinking_level.applied(thread.thinking_level))
        configured = self.service_tier.configured(self.model.configured(thought))
        return self.context_edit_policy.configured(configured)

    def require_cli_inbox(self, name: str) -> None:
        """A CLI inbox thread's CLI picks its own thinking level and provider tier, so a request
        naming either is refused with that reason instead of being dropped."""
        self.thinking_level.require_kept(RelationViolationError(
            f"{name!r} runs on a CLI inbox, whose CLI picks its own thinking level; "
            "set it in that CLI, or switch the thread to a native model first."))
        self.service_tier.require_kept(RelationViolationError(
            f"{name!r} runs on a CLI inbox, whose CLI picks its own provider tier; "
            "set it in that CLI, or switch the thread to a native model first."))

    def cli_inbox_configured(self, thread: ExternalThread, model: ThreadModel) -> ExternalThread:
        """The settings a CLI inbox thread keeps: its model and its context edits."""
        return self.context_edit_policy.configured(replace(thread, model=model))


@dataclass(frozen=True, kw_only=True)
class ThreadProvenance(TaggedThreadSource):
    """Recorded thread identity, without permission to own a process or start a turn."""

    name: str = field(kw_only=False)
    tags: Annotated[frozenset[str], RegistrationPolicy(InheritEmpty)] = field(kw_only=False)
    worktree: Checkout = field(kw_only=False)
    created_at: Annotated[CreationTime, CreationSeconds, WireRequired()]
    session_file: Annotated[SessionFile, RegistrationPolicy(InheritApplied)] = field(
        default_factory=NoSessionFile
    )
    title: Annotated[ThreadText, RegistrationPolicy(InheritApplied)] = field(
        default_factory=NoThreadText
    )
    backend: Annotated[
        type[AgentBackend], WireOmitDefault(), RegistrationPolicy(InheritThreadBackend)
    ] = field(default_factory=NewThreadBackend.selected)

    def answering_binding(self, lease: ThreadOwnerBinding) -> ThreadOwnerBinding:
        """Who answers this thread's owner reads and requests, given its registry lease: the
        lease itself (a live native runtime, or nobody), unless the thread kind says otherwise."""
        return lease

    @cached_property
    def runtime(self) -> RuntimeLocation:
        """The codec decoded both stored fields; their record owns this binding."""
        return self.session_file.location(self.backend)

    @cached_property
    def writable_runtime(self) -> RuntimeLocation:
        """The runtime a launch writes; a copied bus refuses a harness transcript."""
        return self.session_file.writable_location(self.backend)

    @property
    def display_title(self) -> str:
        return self.title.otherwise(self.name)

    @staticmethod
    def require_name(name: str) -> None:
        allowed = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_")
        if not name or not set(name) <= allowed:
            raise ValueError(f"Thread name {name!r} must be alphanumeric with hyphens/underscores.")

    def __post_init__(self) -> None:
        object.__setattr__(self, "created_at", FieldCodec.decode(
            Annotated[CreationTime, CreationSeconds], self.created_at))
        self.require_name(self.incarnation.name)
        for tag in self.tags:
            Tag.validate(tag)

    @staticmethod
    def capture(thread: ThreadProvenance) -> ThreadProvenance:
        """Freeze only determining provenance from the original typed declaration."""
        return ThreadProvenance(
            **{
                item.name: getattr(thread, item.name)
                for item in fields(ThreadProvenance)
                if item.init
            }
        )

    @cached_property
    def incarnation(self) -> ThreadIncarnation:
        """The declaration's birth member, created once and shared by its readers."""
        return ThreadIncarnationRecord(self.name, self.created_at.to_wire()).incarnation()

    @property
    def acting_identity(self) -> ThreadIncarnation:
        """Provenance alone grants no work authority or parent representation."""
        return self.incarnation

    def displayed_recipient_effect(
        self, reads, message, snapshot, document=None
    ) -> tuple[ThreadIncarnation, ...]:
        return reads.displayed_incarnation(message, self.incarnation, snapshot, document=document)


class ThreadCatalogFile(DurableFile, PatternFile):
    """The catalog's path declaration, usable without importing the registry reader."""

    __slots__ = ()
    filename: ClassVar[str] = "native-sessions/{lookup}/comms-catalog.json"


@dataclass(frozen=True, slots=True)
class Thread(
    ThreadSettings,
    ThreadProvenance,
    CatalogSelection,
    DeclaredFamily,
    TaskOwner,
    GoalFailureOwner,
    ChannelMemberSource,
    PresenceThread,
    ThreadLaunchSource,
    affix='Thread',
):
    """Declares one agent thread's identity and provenance; each member is how it executes.

    The registration owns transport intent; presence does not imply an RPC.
    """

    family_discriminator: ClassVar[str] = "execution"
    # What a refusal says when an operation needs this member and the thread is another.
    required_refusal: ClassVar[str] = "This thread does not have the execution this needs."

    @property
    def acting_identity(self) -> ThreadIncarnation:
        """Only independent executors maintain shared work; children bind at tool entry."""
        return next((peer.incarnation.require_recorded().as_colleague()
                     for peer in self.role.independent_threads(self)), self.incarnation)

    parent: ThreadParent = field(default_factory=NoParent)
    work_state: Annotated[
        ThreadWorkState, RegistrationPolicy(InheritPrevious), WireOmitDefault()
    ] = field(default_factory=ReadyThreadWorkState, kw_only=True)
    heartbeat_delivery: Annotated[
        type[HeartbeatDelivery], RegistrationPolicy(InheritPrevious), WireOmitDefault()
    ] = field(default=OffHeartbeatDelivery, kw_only=True)
    task: ThreadText = field(default_factory=NoThreadText)
    process_identity: Annotated[
        ProcessState, RegistrationPolicy(InheritApplied), PresenceExclude()
    ] = field(
        default_factory=NoProcess
    )
    goal: Annotated[GoalDeclaration, RegistrationPolicy(GoalDeclaration)] = (
        field(default_factory=NoGoal)
    )
    created_at: Annotated[CreationTime, CreationSeconds, WireRequired()] = field(
        default_factory=GeneratedCreationTime.now, kw_only=True
    )
    storage_roots: Annotated[
        ThreadStorage, AssignedStorageRoots, RegistrationPolicy(InheritPrevious), WireRequired()
    ] = field(default_factory=UnassignedThreadStorage, kw_only=True)
    # Projects this conversation ran in before its current one: a saved session
    # resumes from them and a started turn finishes in one of them.
    earlier_projects: Annotated[
        tuple[Checkout, ...],
        RegistrationPolicy(InheritPrevious),
        WireOmitDefault(),
    ] = field(default=(), kw_only=True)
    auto_title_pending: Annotated[bool, RegistrationPolicy(InheritPrevious)] = (
        False
    )
    # The project changed during a turn, and no turn has started in it yet.
    # The next turn start clears this; an idle owner starts that turn itself.
    project_resume_due: Annotated[
        bool, RegistrationPolicy(InheritPrevious), WireOmitDefault()
    ] = False
    # An install interrupted a running turn; the next turn start clears this,
    # and an idle owner resumes with its preserved reply routing (or yields to
    # an active goal when the interrupted turn was autonomous).
    install_resume: Annotated[
        InstallResume, RegistrationPolicy(InheritPrevious), WireOmitDefault()
    ] = field(default_factory=NoInstallResume)
    role: Annotated[type[ThreadRole], RegistrationPolicy(ThreadRole)] = (
        AgentThreadRole
    )
    turn_record: TurnRecord = field(default_factory=NoTurnRecord)
    channel_scope_generation: int = 0
    turn_generation: int = 0
    offered: Annotated[OfferedTools, WireOmitDefault()] = field(
        default_factory=UnobservedTools, kw_only=True
    )
    offered_before_restart: Annotated[OfferedTools, WireOmitDefault()] = field(
        default_factory=UnobservedTools, kw_only=True
    )

    def goal_turn_execution(self, source, turns):
        """Native threads read their stored turn record; external CLIs override with live activity."""
        return self.turn_record.read_in(turns).execution(source)

    def goal_runnable_execution(self, source):
        """Native runnable goals wait for the native scheduler; external CLIs report live work."""
        return source.native_runnable()

    def observing_tools(self, offered: OfferedTools) -> Thread:
        """Fill this incarnation; observations cannot manufacture a restart."""
        if self.offered == offered or not self.offered.filled_by(offered):
            return self
        return replace(self, offered=offered)

    def lost_tools(self) -> tuple[str, ...]:
        return self.offered.changes_from(self.offered_before_restart)

    def restarted_tools(self) -> Thread:
        """A new owner incarnation starts unobserved over the last real record."""
        return replace(self, offered=UnobservedTools(),
                       offered_before_restart=self.offered.restarted_over(self.offered_before_restart))

    def has_forkable_history(self, reader: ForkHistoryReader) -> bool:
        del reader
        if not self.runtime.is_resumable():
            return False
        path = Path(self.runtime.path)
        if not path.is_file():
            return False
        lines = path.read_text(errors="replace").splitlines()
        return sum(1 for line in lines if line.strip()) > 1

    def fork_history(self, reader, limits):
        """Read this source through the owner of its conversation format."""
        return reader.native_fork_history(self, limits)

    def inherited_history(self, registry, visited):
        if self.name in visited:
            return
        visited.add(self.name)
        for name in self.parent.names():
            parent = registry.require(name)
            for location, view in parent.runtime.history_locations(parent, registry, visited):
                yield location, location.view_from_fork(view, self.incarnation.wire_birth)

    def contains_worktree(self, worktree: Checkout, rule: ThreadCheckoutSource[Thread]) -> bool:
        """A project this conversation ran in, or this unit's physical home and extra checkouts."""
        return self.ran_in(worktree) or worktree.resolved().path in rule.checkouts_of(self)

    def displayed_recipient_effect(
        self, reads, message, snapshot, document=None
    ) -> tuple[ThreadIncarnation, ...]:
        return self.role.displayed_recipient_effect(reads, message, self, snapshot, document)

    @cached_property
    def project_path(self) -> Path:
        """The physical current project, resolved once for this immutable snapshot."""
        return self.worktree.resolved().path

    @property
    def home_checkouts(self) -> tuple[Path, ...]:
        """The current project when it is a Git checkout; a unit that has not yet run
        `agent-comms checkout add` from a plain directory such as its home holds none."""
        return Checkout.git_roots(self.project_path)

    @cached_property
    def project_paths(self) -> frozenset[Path]:
        return frozenset({self.project_path, *(project.resolved().path for project in self.earlier_projects)})

    def ran_in(self, worktree: Checkout) -> bool:
        """The current project or one this conversation moved away from."""
        return worktree.resolved().path in self.project_paths

    def relocated_checkout(self, source: Checkout, destination: Checkout) -> Thread:
        """Replace only references to a physically relocated checkout; keep turn/history facts."""
        original = source.resolved()
        return replace(
            self,
            worktree=destination if self.worktree.resolved() == original else self.worktree,
            earlier_projects=tuple(destination if project.resolved() == original else project
                                   for project in self.earlier_projects),
        )

    def moved_to_project(self, project: Checkout) -> Thread:
        """A running turn finishes where it started and owes one turn in the new project."""
        earlier = self.worktree.resolved()
        current = project.resolved()
        return replace(
            self, worktree=current,
            earlier_projects=tuple(dict.fromkeys(
                path for path in (*self.earlier_projects, earlier) if path != current
            )),
            project_resume_due=self.project_resume_due or self.executing,
        )

    def continues_running_project(self, original: Thread) -> bool:
        """A selected next project does not move this exact turn's execution directory."""
        return self.worktree == original.worktree or (
            self.project_resume_due
            and self.turn_lease == original.require_turn_lease()
            and self.ran_in(original.worktree)
        )

    @property
    def accepts_following_input(self) -> bool:
        """A changed project needs a fresh native turn, not the old child's inbox."""
        return not self.project_resume_due and self.turn_state.active.phase.accepts_followup()

    @property
    def owes_project_resume(self) -> bool:
        """Idle with the resume still due; a turn for the active goal is that turn."""
        return self.project_resume_due and not self.executing and not self.goal.accepts_following_handoff()

    @property
    def owes_install_resume(self) -> bool:
        """Idle after an install interrupted a running turn; autonomous turns yield to active goals."""
        return self.install_resume.owes_resume(
            executing=self.executing,
            goal_resumes=self.goal.accepts_following_handoff(),
        )

    @property
    def turn_state(self) -> TurnState:
        return self.turn_record.state()

    def restart_candidates(self, status: ThreadStatus) -> tuple[Thread, ...]:
        return ()

    def teammate(self) -> str:
        """The teammate whose turn this thread works in: its board, its authority and its
        requests. An independent session is its own."""
        return self.name

    def claim_background_notice[T](self, claim: Callable[[], tuple[T, ...]]) -> tuple[T, ...]:
        """External harnesses receive completion through their declared inbox transport."""
        return claim()

    def prepare_conversation[T](self, preparation: ConversationPreparation[T]) -> T:
        return preparation.external()

    def native_command_available(self, command: type[ThreadCommandAvailability],
                                 status: ThreadStatus) -> bool:
        return False

    def external_command_available(self, command: type[ThreadCommandAvailability],
                                   status: ThreadStatus) -> bool:
        return False

    def registered_status(self, requested: ThreadStatus) -> ThreadStatus:
        """The lifecycle a registration installs; Core launched this owner."""
        return requested

    def withdrawn(self) -> Thread:
        """Unregistered: no session runs anywhere, so the row keeps no process binding."""
        return replace(self, process_identity=NoProcess())

    def order_candidates(self) -> tuple[Thread, ...]:
        """Ready executors with a free goal slot; idle time is not consent to replace work."""
        return tuple(candidate for executor in self.role.executor(self)
                     for ready in self.work_state.candidates(executor)
                     for candidate in ready.goal.work_candidates(ready))

    def channel_recipients(self) -> tuple[Thread, ...]:
        """The thread receives channel messages independently of its parent."""
        return (self,)

    def independent_threads(self) -> tuple[Thread, ...]:
        """An independent session owns its actions, regardless of its fork ancestry;
        only an executable role contributes one."""
        return self.role.executor(self)

    def nesting_parents(self) -> tuple[str, ...]:
        """The threads this one is listed under, inside their branch, instead of at the top
        of a channel. A session of its own is listed at the top."""
        return ()

    def own_channels(self) -> tuple[str, ...]:
        """The thread's own channel, ``##name``: where it, the subagents working in its turns
        and the person talk."""
        return (PersonalChannelTarget.address(self.name),)

    def personal_channels(self) -> frozenset[str]:
        """Its own channel, and the own channel of every thread it works under."""
        return frozenset(self.own_channels()) | frozenset(
            PersonalChannelTarget.address(name) for name in self.nesting_parents())

    def require_heads_children(self) -> None:
        """An independent thread can head children of its own."""

    def require_reachable(self, status: ThreadStatus) -> None:
        """A direct message reaches this thread only while it is visible."""
        status.require_visible()

    def nested_in(self, present: Container[str]) -> bool:
        """Whether a thread listed in ``present`` draws this one in its branch. A child whose
        parents are all gone (archived, forgotten, renamed away) stays at the top, never
        nowhere."""
        return any(parent in present for parent in self.nesting_parents())

    def forks(self) -> tuple[Thread, ...]:
        """The thread when it is a fork working inside its teammate's turn."""
        return ()

    def owner_binding(self, snapshot: ThreadOwnerSource[Thread]) -> ThreadOwnerBinding:
        return UnavailableThreadOwnerBinding()

    def presentation(self, status: ThreadStatus, ordinary: ThreadPresentation,
                     binding: ThreadOwnerBinding) -> ThreadPresentation:
        return ordinary

    def holds_activity(self, status: ThreadStatus) -> bool:
        """An executing native turn keeps its last activity current."""
        return self.executing

    def project_activity(self, activity: ObservedActivity,
                         turns: Mapping[StoredTurnRecord, TurnDeclaration]) -> ObservedActivity:
        """External participants report their own activity events."""
        return activity

    @classmethod
    def stored[Kind: Thread](cls: type[Kind], thread: ThreadProvenance) -> Kind:
        """The one narrowing of a stored declaration to the member an operation needs: a
        registry holds threads as stored data, so their member is tested here, once."""
        if isinstance(thread, cls):
            return thread
        raise RelationViolationError(cls.required_refusal)

    def redeclared_child(self, execution: type[SubagentThread]) -> Thread:
        """This thread named again as a child; it keeps the execution it was declared with."""
        return execution.stored(self)

    def same_execution(self, other: Thread) -> bool:
        """Two declarations of one member; the class is the execution's identity."""
        return type(self) is type(other)

    def as_member(self, member: type[Thread], **changes: object) -> Thread:
        """Carry shared declarations; the new execution owns its own defaults."""
        # Inherited fields share a declaration. A redeclared field (e.g. the
        # execution backend) is a new choice even when its name is the same.
        source = frozenset(fields(self))
        shared = {
            plan.name: plan.current(self)
            for plan in FieldCodec.field_plans(member)
            if plan.declared.init and plan.declared in source
        }
        return FieldCodec.construct(member, shared | changes)

    def require_goal_assignment(self, actor: ThreadIncarnation) -> None:
        if not actor.represents(self.incarnation):
            raise GoalConsentRequired(self, actor)

    def require_restart_owner(self, status) -> None:
        if not self.restart_candidates(status):
            raise RelationViolationError("Restart requires another live owner")

    def launch(self) -> ThreadLaunch:
        """The launch environment this thread's owner process carries."""
        return ThreadLaunch.from_thread(self)

    def catalog_path(self, root: Path) -> Path:
        return ThreadCatalogFile.path_in(root, lookup=self.incarnation.require_recorded().lookup)

    def native_session_directory(self, root: Path) -> Path:
        return self.catalog_path(root).parent

    def __post_init__(self) -> None:
        super(Thread, self).__post_init__()
        self.incarnation.require_recorded()  # Archives may lack a birth; live threads may not.
        self.process_identity.require_held_by(self.role)
        if not 0 <= self.channel_scope_generation < 1 << 63:
            raise ValueError("Channel scope generation must be a nonnegative 63-bit integer.")
        if not 0 <= self.turn_generation < 1 << 63:
            raise ValueError("Turn generation must be an exact nonnegative 63-bit integer.")
        self.turn_record.require_generation(self.turn_generation)
        if self.parent.named(self.name):
            raise RelationViolationError(f"Thread {self.name!r} cannot be its own parent.")

    def require_original_project(self, original: Thread) -> None:
        if (self.incarnation, self.worktree) != (original.incarnation, original.worktree):
            raise RelationViolationError("Thread project changed before publication")

    def require_original_model_configuration(self, original: Thread) -> None:
        self.require_original_project(original)
        changed = any((
            self.model != original.model,
            self.thinking_level != original.thinking_level,
            self.service_tier != original.service_tier,
        ))
        if changed:
            raise RelationViolationError("Thread configuration changed before publication")

    def initialized_native_configuration(
        self, *, model: ThreadModel, thinking_level: type[ThinkingChoice],
    ) -> Thread:
        """The native producer may fill unset fields, never replace a selection."""
        return replace(
            self,
            model=self.model.applied(model),
            thinking_level=self.thinking_level.observed(thinking_level),
        )

    @property
    def process_alive(self) -> bool:
        return self.process_identity.alive()

    def stop_names(self, release_external: Callable[[str], None]) -> str | None:
        """The names this thread leaves to the ordinary stop: an agent's owner is fenced and
        its runtime retires it."""
        return self.name

    def same_local_process(self, process: ProcessIdentity) -> bool:
        return self.process_identity == process

    def require_local_process(self, process: ProcessIdentity) -> None:
        self.role.require_executable(RelationViolationError("A human thread owns no local process"))
        if not self.same_local_process(process):
            raise RelationViolationError("live owner is not the current process incarnation")

    def owned_by(self, owner: OwnerIdentity, generation: int, process: ProcessIdentity) -> bool:
        """Whether ``owner`` is this thread's lease at ``generation``, held by ``process``."""
        return owner == OwnerIdentity(self.incarnation, generation) and self.same_local_process(process)

    def require_owned_by(self, owner: OwnerIdentity, generation: int, process: ProcessIdentity) -> None:
        if owner.incarnation != self.incarnation:
            raise RelationViolationError("Thread incarnation changed during owner attachment")
        if owner.generation != generation:
            raise RelationViolationError("Owner lease changed during attachment")
        self.require_local_process(process)

    def require_restartable(self) -> None:
        """Idle, or wedged: its turn wrote nothing to its transcript for too long."""
        self.turn_record.read().require_restartable(self.runtime.last_written())

    def require_process(self) -> ProcessIdentity:
        self.role.require_executable(
            RelationViolationError(f"Thread {self.name!r} is human; it owns no process")
        )
        return self.process_identity.require(f"Thread {self.name!r} has no owner process")

    def require_idle(self) -> None:
        if self.executing:
            raise RelationViolationError("live owner already has an active turn")

    def require_publication_turn(self, claim_generation: Callable[[], int], turn_id: TurnId) -> None:
        self.turn_record.read().require_current(claim_generation(), self.turn_generation)
        self.turn_record.read().require_turn(turn_id)

    def require_turn(self, turn_id: TurnId, claim_scope: int) -> None:
        if not self.turn_lease.attests(claim_scope, turn_id):
            raise RelationViolationError("live owner does not hold the requested turn")

    @property
    def task_scope(self) -> TaskScope:
        return TaskScope.for_goal(self.worktree, self.goal)

    def continuation_goal(self, original: Thread) -> GoalDeclaration:
        """The current active goal still belongs to this captured project/goal."""
        if self.worktree != original.worktree:
            return NoGoal()
        return original.goal.active().continued_by(self.goal.active())

    def same_launch(self, other: Thread) -> bool:
        """Whether both records describe one process serving one saved session with one model setting.

        Something read from the running agent under one record still describes the
        other only when this holds. Titles, tags, goals and turns do not change it.
        """
        def launch(thread: Thread):
            return (thread.incarnation, thread.process_identity, thread.role, thread.runtime,
                    thread.worktree, type(thread), thread.model, thread.thinking_level,
                    thread.context_edit_policy)
        return launch(self) == launch(other)

    def same_transcript_source(self, other: Thread) -> bool:
        """Whether two declarations select the same thread-owned transcript source.

        Parent ancestry is a registry relation and is compared by ``RegistrySnapshot``;
        this member owns the typed declaration that selects each relation's runtime.
        Goal, turn, process and presence changes repaint a presentation but do not select
        another transcript.
        """
        return (
            type(self), self.incarnation, self.runtime
        ) == (
            type(other), other.incarnation, other.runtime
        )

    def same_turn(self, other: Thread) -> bool:
        """Compare captured references and epochs, including captures made while idle.

        Reading the mutable turn files again could make two revoked leases look
        equal. The saved references and registry generations retain their fence.
        """
        return (
            self.turn_record == other.turn_record
            and self.turn_generation == other.turn_generation
        )

    def apart_from_turn(self) -> Thread:
        """Everything recorded about this thread except which turn it is on.

        Claiming or finishing a turn moves the two fields ``same_turn`` compares and nothing
        else here, so two captures that agree on this are the same thread whichever turn each
        was taken in."""
        return replace(self, turn_record=NoTurnRecord(), turn_generation=0)

    def without_turn(self, *, phase: TurnPhase = CancellingPhase()) -> Thread:
        """Drop the reference; the registry transaction owns revoking the record."""
        return replace(
            self,
            turn_record=self.turn_record.released(),
            install_resume=self.install_resume.or_interrupted(
                self.turn_record.interrupted_resume(phase)
            ),
        )

    def without_process(self) -> Thread:
        """This record in another root: its turn and process stay with the root it came from."""
        return replace(self.without_turn(), process_identity=NoProcess())

    def preserve_registration_history(self, previous: Thread) -> Thread:
        """Metadata writers cannot forge channel scope or reset a finished turn."""
        scope = previous.channel_scope_generation
        if self.tags != previous.tags:
            if scope >= (1 << 63) - 1:
                raise RelationViolationError("Channel scope generation exhausted")
            scope += 1
        result = replace(self, created_at=previous.created_at, channel_scope_generation=scope,
                         offered=previous.offered,
                         offered_before_restart=previous.offered_before_restart)
        if self.turn_generation != previous.turn_generation:
            result = replace(
                result, turn_generation=previous.turn_generation, turn_record=previous.turn_record,
            )
        return result

    def for_claim(self, name: str) -> Thread:
        """Assign an allocated name, retaining the creation value's allocation policy."""
        return replace(self, name=name)

    def for_registration(self, canonical_name: str, previous: Thread | None = None) -> Thread:
        """Resolve metadata once from its field declarations, retaining exact identity.

        Executor and turn authority are not metadata. The creation value retains
        its own allocation policy across replacements.
        """
        inherited = (
            {
                plan.name: directive.value.apply(getattr(self, plan.name), getattr(previous, plan.name))
                for plan in FieldCodec.field_plans(type(self))
                for directive in RegistrationPolicy.single(plan.annotation)
            }
            if previous is not None
            else {}
        )
        resolved = replace(self, name=canonical_name, **inherited)
        return self if resolved == self else resolved

    @property
    def turn_lease(self) -> TurnLease:
        """Read this record's exact turn once; no phase is cached on the thread."""
        return self.turn_record.lease(self.incarnation, self.process_identity, self.turn_generation)

    def require_turn_lease(self) -> TurnLeaseFence:
        return self.turn_lease.require(RelationViolationError("An authorized original turn is required"))

    def has_authored_turn(self, identity: TurnIdentity, turn: TurnId) -> bool:
        return self.turn_lease.authored(identity, turn)

    def has_observed_task_turn(self, identity: TurnIdentity, turn: TurnId) -> bool:
        """Check whether a task record can refer to this thread's current or preceding turn.

        Reject a different thread registration. During a turn, accept its exact
        ID and generation or the immediately preceding generation. When idle,
        require a matching generation and a recorded finished turn.
        Neither starting nor finishing a turn proves a subtask was completed.
        """
        if identity.incarnation != self.incarnation:
            return False
        return self.turn_lease.observes_task_turn(
            identity, turn,
            idle=identity.generation == self.turn_generation
            and self.turn_record == FinishedTurn(turn))

    @property
    def turn_identity(self) -> TurnIdentity:
        """The turn generation this thread's registry entry currently names."""
        return TurnIdentity(self.incarnation, self.turn_generation)

    def observed_turn(self, claim_scope: int) -> ObservedTurn:
        """Passive current/last-completed witness; never a begin-turn grant."""
        return self.turn_state.active.observed_turn(
            self.turn_state.finished, self.turn_identity, claim_scope,
        )

    def latest_idle_turn(self, fence: TurnFence, claim_scope: int) -> bool:
        """Only the exact latest completed turn can release a dependency."""
        return not self.executing and self.observed_turn(claim_scope) == fence

    @property
    def is_fork(self) -> bool:
        return self.parent.is_forked()

    def turn_started_by(self, updated_at_ms: int) -> bool:
        """Read the original start only when this decision needs it."""
        return self.turn_record.read().started_by(updated_at_ms)

    @property
    def executing(self) -> bool:
        return bool(self.turn_record.items_with(Executing, self))

    def as_external_endpoint(self, channels: frozenset[str]) -> ExternalThread:
        """Join ``channels`` on an independent external CLI endpoint; refuse other thread kinds."""
        raise RelationViolationError(
            f"{self.name!r} is a {type(self).__name__} thread, not a CLI endpoint."
        )

    def to_wire(self) -> dict[str, object]:
        """Schema-derived projection at a JSON boundary, not a hand-maintained mirror."""
        return FieldCodec.encode(self)

    def configurable_command_available(
        self, command: type[ThreadCommandAvailability], status: ThreadStatus,
    ) -> bool:
        return False

    def fork_command_available(
        self, command: type[ThreadCommandAvailability], status: ThreadStatus,
    ) -> bool:
        return False

    def catalog_model(self, observed: ThreadModel) -> ThreadModel:
        return self.model.applied(observed)

    def running_model(self, observed: ThreadModel, default: ThreadModel) -> ThreadModel:
        """The model this thread runs now: the one it is configured with, else the one its
        runtime reported, else Core's default."""
        return self.model.applied(observed.applied(default))

    def connection(
        self, status: ThreadStatus, info: RuntimeInfo, default: ThreadModel, owner: OwnerIdentity,
    ) -> ThreadConnection:
        """What runs this thread and how, from one captured registry owner."""
        return NativeConnection(
            self.running_model(info.model, default), self.process_identity,
            status.display_label(), self.backend, owner=owner)

    def left_native_runtime(
        self,
        options: NativeRuntimeRetirement,
        previous_backend: type[AgentBackend] | None = None,
    ) -> None:
        """After its owner's own pick: retire if the pick moved the thread to another backend."""
        if previous_backend is not None and self.backend is not previous_backend:
            options.schedule_retire_after_switch()

    def apply_chosen_model(
        self, threads: ThreadConfigurationTarget, configuration: NextTurnConfiguration,
    ) -> Thread:
        if configuration.model.crosses_provider_from(self.model):
            return threads.fork_for_model_switch(self, configuration)
        return threads.set_thread_configuration(self, configuration)

    def apply_kept_model(
        self, threads: ThreadConfigurationTarget, configuration: NextTurnConfiguration,
    ) -> Thread:
        return threads.set_thread_configuration(self, configuration)

    def apply_cli_inbox(self, threads: ThreadConfigurationTarget) -> Thread:
        return threads.switch_to_cli_inbox(self.name)

    def settle_answered_remote_deliveries(self, answers, caller, committed):
        """Settle answered remote deliveries when an external thread replies."""
        pass

    config_type: ClassVar[type[ThreadConfig]] = ThreadConfig
    tab_kind_label: ClassVar[str] = "Thread"

    def thread_config(self) -> ThreadConfig:
        """Concrete inherited config dataclass owned by this thread kind."""
        return ThreadConfig(
            model=self.model,
            context_edit_policy=self.context_edit_policy,
        )

    def join_forking_caller(self, join_child: Callable[[], None]) -> None:
        """How a connector ForkingCaller binds onto this already-registered thread."""
        del join_child
        raise ToolRefusedError(
            f"Thread {self.name!r} is not an independent CLI-inbox thread."
        )

    def can_stop_turn(self, runtime: RuntimeInfo) -> bool:
        """Native threads always support cancelling their active turn."""
        del runtime
        return True

    def require_external_cancel_harness(self):
        raise ValueError("Stop needs the selected CLI thread.")

class NativeThread(Thread):
    __slots__ = ()
    required_refusal = "This participant checks its CLI inbox; it has no native prompt transport."
    config_type: ClassVar[type[ThreadConfig]] = ThreadSettings
    tab_kind_label: ClassVar[str] = "Native"

    def thread_config(self) -> ThreadSettings:
        return ThreadSettings(
            model=self.model,
            thinking_level=self.thinking_level,
            service_tier=self.service_tier,
            context_edit_policy=self.context_edit_policy,
        )

    def native_command_available(self, command: type[ThreadCommandAvailability],
                                 status: ThreadStatus) -> bool:
        return command.available_for(status, process=self.process_identity)

    def configurable_command_available(
        self, command: type[ThreadCommandAvailability], status: ThreadStatus,
    ) -> bool:
        return self.native_command_available(command, status)

    def fork_command_available(
        self, command: type[ThreadCommandAvailability], status: ThreadStatus,
    ) -> bool:
        return self.backend.is_forkable() and self.native_command_available(command, status)

    def restart_candidates(self, status: ThreadStatus) -> tuple[Thread, ...]:
        if self.process_identity.runs_here():
            return ()
        return status.restart_candidates(self)

    def claim_background_notice[T](self, claim: Callable[[], tuple[T, ...]]) -> tuple[T, ...]:
        """The native input owner consumes task records; no completion chat is published."""
        return ()

    def prepare_conversation[T](self, preparation: ConversationPreparation[T]) -> T:
        return preparation.native()

    def owner_binding(self, snapshot: ThreadOwnerSource[Thread]) -> ThreadOwnerBinding:
        return snapshot.status(self.name).native_owner_binding(snapshot, self)

    def presentation(self, status: ThreadStatus, ordinary: ThreadPresentation,
                     binding: ThreadOwnerBinding) -> ThreadPresentation:
        return status.native_presentation(self.process_identity, ordinary, binding)

    def project_activity(self, activity: ObservedActivity,
                         turns: Mapping[StoredTurnRecord, TurnDeclaration]) -> ObservedActivity:
        """A running native owner displays its current turn phase."""
        return self.turn_record.read_in(turns).project_activity(activity)

    def join_forking_caller(self, join_child: Callable[[], None]) -> None:
        self.backend.join_forking_caller(self, join_child)


@dataclass(frozen=True, kw_only=True)
class ExternalThread(UnsupportedCliModelAccess, Thread):
    __slots__ = ()
    cli_identity: CliIdentity = UnreportedCliIdentity()
    required_refusal = (
        "Only an external CLI can publish a bridge process. "
        "Switch this thread to a CLI inbox with comms_cli_inbox first."
    )
    config_type: ClassVar[type[ThreadConfig]] = CliInboxSettings
    tab_kind_label: ClassVar[str] = "CLI Inbox"
    backend: Annotated[
        type[AgentBackend], WireOmitDefault(), RegistrationPolicy(InheritThreadBackend)
    ] = CliInboxBackend

    def thread_config(self) -> CliInboxSettings:
        return CliInboxSettings(
            model=self.model,
            context_edit_policy=self.context_edit_policy,
        )

    def external_command_available(self, command: type[ThreadCommandAvailability],
                                   status: ThreadStatus) -> bool:
        return bool(self.independent_threads()) and command.available_for(
            status, process=self.process_identity)

    def configurable_command_available(
        self, command: type[ThreadCommandAvailability], status: ThreadStatus,
    ) -> bool:
        return self.external_command_available(command, status)

    def fork_command_available(
        self, command: type[ThreadCommandAvailability], status: ThreadStatus,
    ) -> bool:
        return self.backend.is_forkable() and self.external_command_available(command, status)

    def catalog_model(self, observed: ThreadModel) -> ThreadModel:
        return self.model.on_cli_inbox()

    def running_model(self, observed: ThreadModel, default: ThreadModel) -> ThreadModel:
        """The model the CLI's bridge reported (naming its harness), else the CLI pick."""
        return observed.applied(self.catalog_model(observed))

    def connection(
        self, status: ThreadStatus, info: RuntimeInfo, default: ThreadModel, owner: OwnerIdentity,
    ) -> ThreadConnection:
        return CliConnection(
            self.running_model(info.model, default), self.process_identity,
            status.display_label(), self.cli_identity,
            info.cli_session, info.cli_directory, owner=owner)

    def left_native_runtime(
        self,
        options: NativeRuntimeRetirement,
        previous_backend: type[AgentBackend] | None = None,
    ) -> None:
        """A thread its owner just moved onto a CLI inbox no longer runs on that runtime."""
        del previous_backend
        options.schedule_retire_after_switch()

    def can_stop_turn(self, runtime: RuntimeInfo) -> bool:
        """A CLI-inbox thread can be stopped only when its bridge offered an interruptible turn."""
        return runtime.cli_turn.is_interruptible()

    def apply_chosen_model(
        self, threads: ThreadConfigurationTarget, configuration: NextTurnConfiguration,
    ) -> Thread:
        return threads.fork_for_model_switch(self, configuration)

    def apply_kept_model(
        self, threads: ThreadConfigurationTarget, configuration: NextTurnConfiguration,
    ) -> Thread:
        configuration.require_cli_inbox(self.name)
        return threads.set_cli_inbox_configuration(self, self.model, configuration)

    def apply_cli_inbox(self, threads: ThreadConfigurationTarget) -> Thread:
        return self

    def withdrawn(self) -> Thread:
        """The CLI bridge owns its binding and releases it as that process leaves
        (Registration.external_process); unregistering never frees the endpoint for a
        second bridge while the first still reads."""
        return self

    def serving_its_own_session(self) -> ExternalThread:
        """What this thread is once a process of its own serves it."""
        return self

    def as_external_endpoint(self, channels: frozenset[str]) -> ExternalThread:
        return self if channels <= self.tags else replace(self, tags=self.tags | channels)

    def stop_names(self, release_external: Callable[[str], None]) -> str | None:
        """No owner runtime serves an external endpoint (only RuntimeServer binds the socket a
        stop request dials, and no CLI bridge or inbox watch runs one), so fencing it would
        strand it: its holder's binding is released instead."""
        return self.process_identity.held_external_stop(
            lambda: release_external(self.name), self.name)

    def redeclared_child(self, execution: type[SubagentThread]) -> Thread:
        """A child that came to serve its own session keeps its name on its parent's grant;
        the caller's parent check, not the execution, says whose name it is."""
        return self

    def registered_status(self, requested: ThreadStatus) -> ThreadStatus:
        return requested.external_registered(self, time.time())

    def answering_binding(self, lease: ThreadOwnerBinding) -> ThreadOwnerBinding:
        """No native runtime serves a CLI; the bus holds its goal and wakes it."""
        return BusHeldThreadOwnerBinding()

    def goal_turn_execution(self, source, turns):
        """External CLIs report live work through observed activity rather than native turn records."""
        del turns
        return source.external_turn_execution()

    def goal_runnable_execution(self, source):
        return source.external_turn_execution()

    def presentation(self, status: ThreadStatus, ordinary: ThreadPresentation,
                     binding: ThreadOwnerBinding) -> ThreadPresentation:
        return status.external_presentation(self.process_identity, ordinary)

    def holds_activity(self, status: ThreadStatus) -> bool:
        """A reading bridge reports when work ends; elapsed time cannot declare it idle."""
        return bool(status.receiving_items(status))

    def settle_answered_remote_deliveries(self, answers, caller, committed):
        caller._settle_answered_remote_deliveries(self, answers, committed.timestamp)

    def join_forking_caller(self, join_child: Callable[[], None]) -> None:
        """An independent CLI-inbox thread binds under any connector grant, regardless of
        which grant originally created it."""
        del join_child

    def has_forkable_history(self, reader: ForkHistoryReader) -> bool:
        return reader.has_external_fork_history(self.name)

    def fork_history(self, reader, limits):
        return reader.external_fork_history(self, limits)

    def require_external_cancel_harness(self):
        return self.cli_identity.require_harness()


class NativeRuntimeRetirement(ABC):
    @abstractmethod
    def schedule_retire_after_switch(self) -> None: ...


class ForkHistoryReader(ABC):
    @abstractmethod
    def has_external_fork_history(self, name: str) -> bool: ...


class ServiceThread(Thread):
    """A platform publisher has neither a prompt executor nor a CLI bridge."""

    __slots__ = ()
    tab_kind_label: ClassVar[str] = "Service"

    def registered_status(self, requested: ThreadStatus) -> ThreadStatus:
        return ServiceThreadStatus()

    def channel_recipients(self) -> tuple[Thread, ...]:
        return ()


@dataclass(frozen=True, kw_only=True)
class SubagentThread(ExternalThread, declared_name="subagent_execution"):
    """A child working inside its parent session's turn: it reads its CLI inbox, holds no
    order and has no independent card, and starts with inherited channel membership."""

    __slots__ = ()
    required_refusal = "This thread is not a declared subagent."
    tab_kind_label: ClassVar[str] = "Subagent"

    def serving_its_own_session(self) -> ExternalThread:
        """A child works inside its parent's turn and never binds a process of its own, so one
        that does is an independent session: execution owns independence, and the parent stays
        as provenance. Connector names and hook forks both start here."""
        return ExternalThread(**{
            declared.name: getattr(self, declared.name)
            for declared in fields(self) if declared.init
        })

    def registered_status(self, requested: ThreadStatus) -> ThreadStatus:
        return requested

    def order_candidates(self) -> tuple[Thread, ...]:
        """A child works inside its parent's turn and never holds an order."""
        return ()

    def independent_threads(self) -> tuple[Thread, ...]:
        """A genuine in-turn child acts through its parent, not as another session."""
        return ()

    def nesting_parents(self) -> tuple[str, ...]:
        """A child working inside its parent's turn is listed under that parent."""
        return self.parent.names()

    def join_forking_caller(self, join_child: Callable[[], None]) -> None:
        """An in-turn child stays bound to its spawning parent's grant."""
        join_child()

    as_external_endpoint = Thread.as_external_endpoint

    def teammate(self) -> str:
        """A genuine in-turn child works inside its parent's turn."""
        parent, = self.parent.names()
        return parent

    def require_heads_children(self) -> None:
        """A child working inside its parent's turn is terminal: it starts no children."""
        raise RelationViolationError(
            f"{self.name} is a subagent working inside {self.teammate()}'s turn; a subagent"
            " starts no subagents of its own.")

    @classmethod
    def child_of(cls, parent: Thread, child: Thread) -> Thread:
        return replace(child, tags=DeclaredTag.for_child(parent.tags))

    @classmethod
    def child_goal(
        cls, goals: GoalFork[Thread, GoalDeclaration], parent: Thread,
    ) -> Callable[[Thread], GoalDeclaration]:
        return lambda prepared: prepared.goal



@dataclass(frozen=True, kw_only=True)
class ForkThread(SubagentThread, declared_name="fork_execution"):
    """An SDK child borrows its bound parent's context and records its own fork goal.

    Any independent parent can declare it; the stored execution identity stays stable. It is a
    member of its parent's conversations (its parent's own channel and every channel its tags
    reach), so their posts land in its own inbox, as any member's do; it has no channel of its
    own, and once archived it is in none.
    """

    __slots__ = ()
    required_refusal = "This thread is not a declared teammate fork."
    tab_kind_label: ClassVar[str] = "Fork"

    def forks(self) -> tuple[Thread, ...]:
        return (self,)

    def own_channels(self) -> tuple[str, ...]:
        """A fork is terminal: it talks in its parent's own channel and has none of its own."""
        return ()

    def require_reachable(self, status: ThreadStatus) -> None:
        """A fork is archived once its subagent finished: its harness can no longer pass
        anything to it, and its parent session is who can act on the message."""
        status.require_visible(
            f"{self.name} is a subagent of {self.teammate()} and it has finished,"
            f" so it takes no more input. Message {self.teammate()}.")

    @classmethod
    def child_of(cls, parent: Thread, child: Thread) -> Thread:
        """A fork acts for its teammate, so it carries every tag the teammate carries,
        #teammates included: it is seen where its teammate is."""
        return replace(child, tags=parent.tags)

    @classmethod
    def child_goal(
        cls, goals: GoalFork[Thread, GoalDeclaration], parent: Thread,
    ) -> Callable[[Thread], GoalDeclaration]:
        return lambda prepared: goals.fork_goal(parent, prepared)



# Register lightweight runtime declarations before AgentBackend.seal(); heavy
# served backend modules replace these slots on demand via ServesDeclaration.
from agent_comms.execution import backend_declarations  # noqa: E402, F401


# Thread's backend field is the lookup boundary. Declare both implementations
# after the record graph, then reject incomplete declarations before any lookup.
# noqa: E402, F401

# noqa: E402, F401

AgentBackend.seal()
