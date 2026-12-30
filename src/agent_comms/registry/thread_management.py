from __future__ import annotations

import asyncio
import re
from collections.abc import Callable, Iterable, Sequence
from contextlib import ExitStack
from dataclasses import dataclass, field, fields, replace
from functools import partial
from pathlib import Path
from typing import Self

from agent_comms.execution.agent_backend import AgentBackend, NewThreadBackend, RuntimeLocation
from agent_comms.execution.process_platform import (
    ProcessIdentity,
    ProcessState,
)
from agent_comms.registry.thread_archiver import ThreadArchiver
from agent_comms.cli_bridges.history import GivenAddress, History, OfflineHistory, OnlineHistory
from agent_comms.cli_verbs.cli_commands import ThreadDeleted
from agent_comms.coordination.errors import CoordinationError
from agent_comms.errors import RelationViolationError
from agent_comms.execution.process_identity import NO_PROCESS
from agent_comms.execution.cli_inbox_backend import CliInboxBackend
from agent_comms.execution.imported_messages import ImportLimits
from agent_comms.execution.importing import ImportSnapshot
from agent_comms.execution.launch_runtime import LaunchRuntime
from agent_comms.execution.native_arguments import ConfiguredBinary, ModelProvider, NativeArguments
from agent_comms.execution.native_entries import ImportedSessionWriter
from agent_comms.execution.native_session_reopen import PiSessionId
from agent_comms.execution.owner_lifecycle import (
    LaunchInput,
    OwnerLifecycle,
    TaskLaunchInput,
)
from agent_comms.execution.pi_vocabulary import (
    NoThinkingOverride,
    ServiceTier,
    ThinkingChoice,
    ThinkingLevelField,
)
from agent_comms.execution.session_file import RegistrySessionLocation
from agent_comms.messaging.channel_targets import DeclaredTag
from agent_comms.messaging.message_bus import MessageBus
from agent_comms.messaging.read_basis import ReadAuthority
from agent_comms.planning.goal_waits import GoalWaits
from agent_comms.projects.checkouts import Checkout, LaunchCheckout
from agent_comms.registry.agent_activity import AgentActivity
from agent_comms.registry.agent_settings_store import AgentSettingsStore
from agent_comms.registry.catalog_store import ChannelCatalog
from agent_comms.registry.heartbeat_delivery import HeartbeatDelivery
from agent_comms.registry.native_settings import NativeThreadDefaults
from agent_comms.registry.registration import Registration
from agent_comms.registry.registry_document import RegistrySnapshot
from agent_comms.registry.registry_names import RegistryNames
from agent_comms.registry.registry_store import RegistryEdit
from agent_comms.registry.relationship_store import CollaborationLedger, RelationshipStore
from agent_comms.registry.tag_choice import InheritedTags, TagChoice
from agent_comms.registry.thread_catalog import ThreadCatalog
from agent_comms.registry.thread_identity import (
    AgentThreadRole,
    OwnerIdentity,
    ThreadIncarnation,
    ThreadRole,
)
from agent_comms.registry.thread_model import (
    CatalogSelection,
    DeclaredModel,
    ThreadModel,
    UndeclaredModel,
)
from agent_comms.registry.thread_owned_state import ThreadOwnedState
from agent_comms.registry.thread_results import (
    ImportDirectory,
    ProjectChangeResult,
    RenameThreadResult,
    SourceDirectory,
    ThreadImported,
    ThreadTitleResult,
)
from agent_comms.registry.thread_settings import ContextEditPolicy, ThreadSettings
from agent_comms.registry.thread_status import NoBridgeThreadStatus, StoppedThreadStatus
from agent_comms.registry.thread_text import AnySession, ForkedParent, GivenThreadText, ThreadText
from agent_comms.registry.thread_connection import ThreadConnection
from agent_comms.registry.threads import (
    ForkHistoryReader,
    ExternalThread,
    HarnessModelChoice,
    KeptModel,
    ModelChoice,
    NativeThread,
    NextTurnConfiguration,
    Thread,
)
from agent_comms.registry.view_unread import transcript_read_state
from agent_comms.storage.locked_store import RuntimePatternFile
from agent_comms.transport.tool_declaration import NativeRequestTools
from agent_comms_hooks.process_claim import ClaimHeldError, ProcessSingleton


@dataclass(frozen=True, slots=True)
class RunningSelection(CatalogSelection):
    """What a thread runs: its stored choice, otherwise the model its runtime reports."""
    thread: Thread
    model: ThreadModel = field()
    connection: ThreadConnection

    def admits_live_cli(self, harness: object) -> bool:
        return self.connection.admits_live_cli(harness)

    @property
    def model_preferences(self) -> Thread:
        return self.thread

    def preferred_backend_name(
        self, backend_for_provider: Callable[[type[ModelProvider]], str]
    ) -> str:
        return self.thread.backend.declared_name

    def available_model_picks[Pick](self, picks: Iterable[Pick]) -> tuple[Pick, ...]:
        return self.thread.available_model_picks(picks)

    @property
    def thinking_level(self) -> type[ThinkingChoice]:
        return self.thread.thinking_level

    @property
    def service_tier(self) -> ServiceTier:
        return self.thread.service_tier

    @property
    def context_edit_policy(self) -> ContextEditPolicy:
        return self.thread.context_edit_policy

    @property
    def project_path(self) -> Path:
        return self.thread.project_path


@dataclass(frozen=True, slots=True, kw_only=True)
class NewThreadSpec(ThreadSettings):
    """Prepare the session, then register the thread under its registry lock."""

    name: str
    project: LaunchCheckout
    model: ThreadModel = field()
    thinking_level: ThinkingLevelField = field()
    task: LaunchInput = field(default_factory=LaunchInput)
    tags: TagChoice = InheritedTags()

    @classmethod
    def from_task(cls, *, task: str = "", **values) -> NewThreadSpec:
        return cls(task=TaskLaunchInput(task) if task else LaunchInput(), **values)

    def declaration(self) -> Thread:
        backend = AgentBackend.for_provider(self.model.native(NativeArguments(())).provider_type)
        return NativeThread(
            name=self.name, task=self.task.thread_text(), tags=self.tags.for_new(),
            worktree=self.project, backend=backend, **ThreadSettings.field_values(self),
        )

    def declare(self, threads: ThreadManagement, pi_bin: str, runtime: LaunchRuntime) -> Thread:
        project = self.project.path
        thread = self.declaration()
        threads.registry.require_declaration_available(thread)
        location = thread.runtime.new_location(threads.root, project)
        saved = RegistrySessionLocation.from_path(location.read_key, threads.root)
        return threads.registry.declare(replace(thread, session_file=saved))

    def declare_cli_inbox(self, threads: ThreadManagement) -> ExternalThread:
        thread = ExternalThread(
            name=self.name,
            tags=self.tags.for_new(),
            worktree=self.project,
            task=self.task.thread_text(),
        )
        threads.registry.require_declaration_available(thread, NoBridgeThreadStatus())
        return ExternalThread.stored(threads.registry.declare(thread, NoBridgeThreadStatus()))


@dataclass(frozen=True, slots=True, kw_only=True)
class ForkSpec(NewThreadSpec):
    """A fork differs only in its parent-derived source and inherited settings."""

    parent: str

    def _parent(self, threads: ThreadManagement) -> Thread:
        parent = threads.registry.require(self.parent)
        if not parent.independent_threads():
            raise RelationViolationError(
                f"Thread {parent.name!r} is a subagent; only independent threads can be forked."
            )
        parent.backend.require_forkable(parent)
        return parent

    def declare(self, threads: ThreadManagement, pi_bin: str, runtime: LaunchRuntime) -> Thread:
        parent = self._parent(threads)
        child = self.declaration()

        def inherited(current: Thread) -> Thread:
            return replace(child, parent=ForkedParent(current.name),
                           tags=self.tags.for_child(DeclaredTag.for_child(current.tags)))

        threads.registry.require_declaration_available(inherited(parent))
        # The parent link is display provenance, not model context. A different
        # backend must load the retained conversation in its own session format.
        if child.backend.declared_name == parent.backend.declared_name:
            location = asyncio.run(parent.backend.fork(parent, pi_bin, runtime, threads.root))
        else:
            location = threads.imported_fork_location(threads.fork_history(parent), child)
        saved = RegistrySessionLocation.from_path(location.read_key, threads.root)
        return threads.registry.declare_child(
            parent, lambda current: replace(inherited(current), session_file=saved),
        )

    def declare_cli_inbox(self, threads: ThreadManagement) -> ExternalThread:
        parent = self._parent(threads)

        def prepare(current: Thread) -> ExternalThread:
            return ExternalThread(
                name=self.name,
                tags=self.tags.for_child(DeclaredTag.for_child(current.tags)),
                worktree=self.project,
                task=self.task.thread_text(),
                parent=ForkedParent(current.name),
            )

        threads.registry.require_declaration_available(prepare(parent), NoBridgeThreadStatus())
        return ExternalThread.stored(
            threads.registry.declare_child(parent, prepare, status=NoBridgeThreadStatus())
        )


class ThreadDeletionClaim(ProcessSingleton, RuntimePatternFile):
    """One cleanup controller per recorded participant; unrelated deletions remain independent."""

    filename = ".thread-delete-{lookup}.lock"

    @classmethod
    def for_thread(cls, root: Path, thread: Thread) -> Self:
        return cls(cls.path_in(root, lookup=thread.incarnation.require_recorded().lookup))


@dataclass(eq=False, repr=False)
class ThreadManagement(ThreadArchiver, ForkHistoryReader):
    root: Path
    registry: Registration
    bus: MessageBus
    catalog: ChannelCatalog
    agents: AgentActivity
    owners: OwnerLifecycle
    ledger: CollaborationLedger

    def has_external_fork_history(self, name: str) -> bool:
        return bool(self.agents.agent_info_of(name).cli_session)

    def fork_history(self, parent: Thread, limits: ImportLimits = ImportLimits()) -> ImportSnapshot:
        return parent.fork_history(self, limits)

    def native_fork_history(self, parent: Thread, limits: ImportLimits) -> ImportSnapshot:
        history = OfflineHistory.stored(
            parent.runtime.history_harness(), Path(parent.runtime.path), AnySession(),
        )
        return history.portable(limits)

    def external_fork_history(self, parent: ExternalThread, limits: ImportLimits) -> ImportSnapshot:
        observation = self.agents.agent_info_of(parent.name)
        if not observation.cli_session:
            raise ValueError(f"{parent.name!r} has not reported its harness session to import")
        history = OnlineHistory.running(
            parent.cli_identity.require_harness(), observation.cli_session,
            GivenAddress(observation.cli_turn.source_address()), parent.project_path,
        )
        return history.portable(limits)

    def imported_fork_location(self, snapshot: ImportSnapshot, child: Thread) -> RuntimeLocation:
        location = child.backend.new_location(self.root, child.project_path)
        location.import_conversation(snapshot, child.project_path)
        return location

    @classmethod
    def captured_model_kind(cls) -> type[CapturedModelThreads]:
        return CapturedModelThreads

    def for_model_owner(self, owner: OwnerIdentity) -> CapturedModelThreads:
        """Apply one request against the connection it captured, not a later reader."""
        return self.captured_model_kind()(
            **{declared.name: getattr(self, declared.name) for declared in fields(ThreadManagement)},
            owner=owner,
        )

    def require_model_owner(self, snapshot: RegistrySnapshot, name: str) -> None:
        """This controller has no captured-connection precondition; bound members check it."""

    def model_owner_changed(self, snapshot: RegistrySnapshot, name: str) -> None:
        """Carry a request's own committed transition into its next operation."""

    def leave_model_for(self, original: Thread, following: ThreadModel) -> None:
        with self.registry.store.editing() as edit:
            self.require_model_owner(edit.original.snapshot, original.name)
            original.model.leaves_for(following, original.name)

    def start_model_harness(self, model: HarnessModelChoice, thread: Thread) -> None:
        with self.registry.store.editing() as edit:
            self.require_model_owner(edit.original.snapshot, thread.name)
            model.harness.start(thread.name, model.model_id, thread.worktree.path)

    def import_thread(
        self,
        history: History,
        *,
        name: str,
        worktree: ImportDirectory = SourceDirectory(),
        model: ModelChoice = KeptModel(),
        tags: frozenset[str] = frozenset(),
        limits: ImportLimits = ImportLimits(),
    ) -> ThreadImported:
        """Import a stopped, resumable thread from any harness session, not its executor."""
        snapshot = history.imported(limits)
        directory = worktree.project(snapshot)
        if not directory:
            raise ValueError("The source has no project directory; supply --worktree.")
        project = Path(directory).expanduser().resolve()
        if not project.is_dir():
            raise ValueError("The imported project does not exist locally; supply --worktree.")
        session_path = ImportedSessionWriter.path_in(self.root, session_id=PiSessionId.fresh())
        thread = model.configured(NativeThread(
            name,
            tags,
            Checkout(project),
            session_file=RegistrySessionLocation.from_path(session_path, self.root),
            title=snapshot.title))
        self.registry.snapshot().require_fresh_name(name)
        self.registry.require_declaration_available(thread, StoppedThreadStatus())
        with ImportedSessionWriter.preparing(session_path, snapshot, project) as publish:
            with self.registry.store.editing() as edit:
                edit.document.require_fresh_name(name)
                publish()
                try:
                    self.registry._declare_in(edit, thread, StoppedThreadStatus())
                except (OSError, ValueError, CoordinationError):
                    if name in self.registry:
                        edit.document.remove(name)
                        edit.commit()
                    session_path.unlink(missing_ok=True)
                    raise
        return ThreadImported.of(name, session_path, snapshot)

    def rehome_thread(
        self, history: History, *, name: str, limits: ImportLimits = ImportLimits(),
    ) -> ThreadImported:
        """Move an external unit onto native Pi on its existing declaration.

        The birth (``created_at``), goal, orders, storage roots and inbox cursor stay;
        only the execution and the session change. The harness's own bridge is retired
        first, so one inbox never has two deliverers.
        """
        snapshot = history.imported(limits)
        session_path = ImportedSessionWriter.path_in(self.root, session_id=PiSessionId.fresh())
        selected = self.registry.snapshot()
        original = selected.require_member(name, ExternalThread)
        with ImportedSessionWriter.preparing(session_path, snapshot, original.worktree.path) as publish:
            with self.registry.store.editing() as edit:
                current = edit.document.require(name)
                if not edit.original.snapshot.same_thread(current, selected, original):
                    raise RelationViolationError("External owner changed while preparing its native session.")
                rehomed = current.as_member(
                    NativeThread, backend=NewThreadBackend.selected(), process_identity=NO_PROCESS,
                    session_file=RegistrySessionLocation.from_path(session_path, self.root),
                )
                self.registry.require_declaration_available(rehomed, StoppedThreadStatus())
                publish()
                bridge = snapshot.harness.retire_session(snapshot.source_id)
                try:
                    self.registry._declare_in(edit, rehomed, StoppedThreadStatus())
                except (OSError, ValueError, CoordinationError, RelationViolationError):
                    bridge.restore()
                    session_path.unlink(missing_ok=True)
                    raise
        return ThreadImported.of(name, session_path, snapshot)

    def switch_to_cli_inbox(self, name: str) -> ExternalThread:
        """Switch a native Pi thread onto a CLI inbox without changing its identity.

        The birth (``created_at``), aliases, tags, goal, orders, storage roots, inbox
        cursor and saved Pi ``session_file`` all stay. Any running native Pi process is
        stopped first so one inbox never has two deliverers.
        """
        selected = self.registry.snapshot()
        original = selected.require_member(name, NativeThread)
        selected.status(original.name).require_visible(
            f"Thread {original.name!r} is not visible; restore it before switching execution."
        )
        self.stop_owner_for_switch(original.name)
        with self.registry.store.editing() as edit:
            self.require_model_owner(edit.original.snapshot, original.name)
            current = edit.document.require(original.name)
            if current.incarnation != original.incarnation:
                raise RelationViolationError("Thread changed while switching to CLI inbox.")
            NativeThread.stored(current)
            switched = current.without_turn().as_member(
                ExternalThread, backend=CliInboxBackend, process_identity=NO_PROCESS,
            )
            self.registry.require_declaration_available(switched, NoBridgeThreadStatus())
            self.registry._declare_in(edit, switched, NoBridgeThreadStatus())
            self.model_owner_changed(edit.original.snapshot, original.name)
            return ExternalThread.stored(edit.document.require(original.name))

    def stop_owner_for_switch(self, name: str) -> None:
        """Stop the native owner first, so one inbox never has two deliverers."""
        self.owners.stop(name)

    def for_running_owner(self) -> RunningOwnerThreads:
        """These threads as the running owner of one of them changes it."""
        return RunningOwnerThreads(**{declared.name: getattr(self, declared.name) for declared in fields(self)})

    def switch_to_native(self, name: str) -> NativeThread:
        """Switch an independent CLI-inbox thread onto native Pi without changing its identity.

        Reuses its saved Pi ``session_file`` when one is already present, or allocates a
        fresh bus session location otherwise. Any live CLI bridge or inbox watch is
        released first so one inbox never has two deliverers.
        """
        selected = self.registry.snapshot()
        original = selected.require_member(name, ExternalThread)
        if not original.independent_threads():
            raise RelationViolationError(
                f"Thread {original.name!r} is a subagent; only independent threads can switch to native Pi."
            )
        selected.status(original.name).require_visible(
            f"Thread {original.name!r} is not visible; restore it before switching execution."
        )
        self.owners.stop(original.name)
        with self.registry.store.editing() as edit:
            current = edit.document.require(original.name)
            if current.incarnation != original.incarnation:
                raise RelationViolationError("Thread changed while switching to native Pi.")
            ExternalThread.stored(current)
            native_backend = AgentBackend.for_provider(
                current.model.native(NativeArguments(())).provider_type,
            )
            prior = current.session_file.location(native_backend)
            session_file = (
                current.session_file
                if prior.is_resumable()
                else RegistrySessionLocation.from_path(
                    native_backend.new_location(self.root, current.worktree.path).read_key,
                    self.root,
                )
            )
            switched = current.without_turn().as_member(
                NativeThread, backend=native_backend, process_identity=NO_PROCESS,
                session_file=session_file,
            )
            self.registry.require_declaration_available(switched, StoppedThreadStatus())
            self.registry._declare_in(edit, switched, StoppedThreadStatus())
            return NativeThread.stored(edit.document.require(original.name))

    def claim_thread(
        self,
        wanted: str,
        *,
        tags: frozenset[str],
        worktree: Checkout,
        process: ProcessState = NO_PROCESS,
        model: ThreadModel = UndeclaredModel(),
        thinking_level: type[ThinkingChoice] = NoThinkingOverride,
        auto_title_pending: bool = False,
        role: type[ThreadRole] = AgentThreadRole,
    ) -> Thread:
        """Atomically register a unique thread; its inbox starts at its creation."""
        thread = NativeThread(
            name=RegistryNames.thread_slug(wanted),
            tags=tags,
            worktree=worktree,
            process_identity=process,
            model=model,
            thinking_level=thinking_level,
            auto_title_pending=auto_title_pending,
            role=role)
        return self.registry._claim_unlocked(thread)

    @staticmethod
    def _require_nonempty_name(display_name: str) -> str:
        cleaned = display_name.strip()
        if not cleaned:
            raise ValueError("Thread name cannot be empty.")
        return cleaned

    @staticmethod
    def _require_managed_thread(
        edit: RegistryEdit, original: ThreadIncarnation, owner: ProcessIdentity, action: str
    ) -> Thread:
        thread = edit.document.require(original.name)
        if thread.incarnation != original:
            raise RelationViolationError(f"Thread incarnation changed before {action}")
        if thread.process_identity != owner:
            raise RelationViolationError(
                f"Process {owner.pid} does not own thread {thread.name!r}."
            )
        return thread

    def rename_self(self, display_name: str, *, caller: ReadAuthority) -> RenameThreadResult:
        """Rename the bound caller's own thread to the display name it was given.

        The identity is that text's slug, exactly as creation and the managed rename
        already claim one, and the title is the text itself. A caller naming a topic and
        a human labelling a thread therefore mean the same thing by the same input.
        """
        cleaned = self._require_nonempty_name(display_name)
        with self.registry.store.editing() as edit:
            name = caller.own_thread()
            if edit.document.require(name).auto_title_pending:
                self.require_concise_title(cleaned)
            return self._rename_thread_in(
                edit, name, RegistryNames.thread_slug(cleaned),
                title=GivenThreadText(cleaned))

    def set_project(self, target_thread: ThreadIncarnation, path: str) -> ProjectChangeResult:
        """Move the captured thread's project, never a later occupant of its name."""
        if not path.strip():
            raise ValueError("Project path cannot be empty.")
        original = self.registry.require(target_thread.name)
        if original.incarnation != target_thread:
            raise RelationViolationError("Thread incarnation changed before project selection")
        target = Path(path).expanduser()
        if not target.is_absolute():
            target = original.worktree.path / target
        try:
            target = target.resolve(strict=True)
        except (OSError, RuntimeError) as error:
            raise ValueError(f"Cannot open project directory: {target}") from error
        if not target.is_dir():
            raise ValueError(f"Project path is not a directory: {target}")
        project = Checkout(target)

        def move(current: Thread) -> Thread:
            current.require_original_project(original)
            return current if current.project_path == target else current.moved_to_project(project)

        updated = self.registry.update_member(original.name, Thread, move)
        previous, current = str(original.project_path), str(updated.project_path)
        return ProjectChangeResult(
            previous=previous, current=current, changed=current != previous, thread=updated.name)

    def rename_thread(self, name: str, display_name: str) -> RenameThreadResult:
        """Rename a thread from a CLI or UI target action; fail loud on name collisions."""
        cleaned = self._require_nonempty_name(display_name)
        with self.registry.store.editing() as edit:
            thread = edit.document.require(name)
            new_name = RegistryNames.thread_slug(cleaned)
            return self._rename_thread_in(
                edit, thread.name, new_name, title=GivenThreadText(cleaned)
            )

    def sync_harness_rename(
        self, name: str, display_name: str, *, initial_only: bool = False
    ) -> RenameThreadResult | None:
        """Adopt a session rename reported by the underlying harness without echoing it back."""
        cleaned = display_name.strip()
        if not cleaned:
            return None
        with self.registry.store.editing() as edit:
            thread = edit.document.require(name)
            if initial_only and not thread.auto_title_pending:
                return None
            if thread.display_title == cleaned:
                return None
            claimed = edit.document.claim_display_name(cleaned, owner=thread.name)
            if thread.name == claimed.name and thread.display_title == claimed.title:
                return None
            return self._rename_thread_in(
                edit,
                thread.name,
                claimed.name,
                title=GivenThreadText(claimed.title),
            )

    def rename_managed_thread(
        self, original: ThreadIncarnation, display_name: str, *, owner: ProcessIdentity
    ) -> RenameThreadResult:
        """Rename only the captured thread while its process still owns it."""
        cleaned = self._require_nonempty_name(display_name)
        with self.registry.store.editing() as edit:
            thread = self._require_managed_thread(edit, original, owner, "rename")
            claimed = edit.document.claim_display_name(cleaned, owner=thread.name)
            return self._rename_thread_in(
                edit, thread.name, claimed.name, title=GivenThreadText(claimed.title)
            )

    def set_own_title(self, title: str, *, caller: ReadAuthority) -> ThreadTitleResult:
        """Correct the bound caller's own display title, leaving its identity alone.

        A thread imported from another harness carries that session's title and no turn
        revisits it, because import never sets ``auto_title_pending``. The party that can
        see a stale title is the thread itself, so this takes the caller's own authority
        exactly as ``rename_self`` does; a teammate could not correct its own label under
        the process-owner proof the managed rename requires.
        """
        cleaned = self._require_nonempty_name(title)
        with self.registry.store.editing() as edit:
            name = caller.own_thread()
            edit.document.status(name).require_self_rename()
            thread = edit.document.require(name)
            self.require_concise_title(cleaned)
            self._write_title(edit, thread.name, GivenThreadText(cleaned))
            edit.commit()
            return ThreadTitleResult(thread.name, cleaned)

    def set_managed_title(
        self, original: ThreadIncarnation, title: str, *, owner: ProcessIdentity
    ) -> ThreadTitleResult:
        """Correct the captured thread's display title from its UI, proving its process."""
        cleaned = self._require_nonempty_name(title)
        with self.registry.store.editing() as edit:
            thread = self._require_managed_thread(edit, original, owner, "retitle")
            self.require_concise_title(cleaned)
            self._write_title(edit, thread.name, GivenThreadText(cleaned))
            edit.commit()
            return ThreadTitleResult(thread.name, cleaned)

    @staticmethod
    def require_concise_title(title: str) -> None:
        """A title is rendered where a name is, so it carries the name's bound.

        The bound is unconditional here. ``rename_self`` applies it only while
        ``auto_title_pending``, and that flag is false for every imported thread, so
        inheriting that condition would leave the one path this bound exists to protect
        with no validation at all.

        Words are counted in either shape the label arrives in: the spaces a display
        name uses and the ``-``/``_`` a slug uses. Counting only the separators let a
        seven-word spaced title through, which is the shape this now accepts.
        """
        if len(title) > 48 or len(re.findall(r"[^\s_-]+", title)) > 6:
            raise ValueError("Choose a concise topic title: at most 6 words and 48 characters.")

    def _rename_thread_in(
        self,
        edit: RegistryEdit,
        name: str,
        new_name: str,
        *,
        title: ThreadText,
    ) -> RenameThreadResult:
        previous, current = edit.document.rename(name, new_name)
        self._write_title(edit, current, title)
        edit.commit()
        changed = previous != current
        if changed:
            edit.released.append(partial(self._rename_stores, previous, current))
        return RenameThreadResult(previous, current, changed)

    def _write_title(self, edit: RegistryEdit, name: str, title: ThreadText) -> None:
        """Write the label its operation chose, applied to whatever the thread already
        carried, and clear the one flag that lets a turn choose it later."""
        for text in title.texts():
            edit.document.require_name_available(RegistryNames.thread_slug(text), owner=name)
        thread = edit.document.require(name)
        titled = replace(thread, auto_title_pending=False, title=title.applied(thread.title))
        if titled != thread:
            self.registry._commit_registration(edit, edit.document.prepare_registration(
                titled, edit.document.status(name), new_owner=False))

    def _rename_stores(self, previous: str, current: str) -> None:
        self.agents.activity.rename_thread(previous, current)
        self.agents.runtime_info.rename_thread(previous, current)
        self.ledger.rename_thread(previous, current)
        AgentSettingsStore.at(self.root).rename_thread(previous, current)
        self.catalog.change(lambda document: document.rename_thread(previous, current))

    def heartbeat(self, name: str) -> None:
        self.registry.heartbeat(name)

    def set_heartbeat_delivery(self, name: str, delivery: type[HeartbeatDelivery]) -> Thread:
        """Apply immediately without changing membership, process, goal or model settings."""
        return self.registry.update_member(name, Thread, lambda thread: replace(thread, heartbeat_delivery=delivery))

    def _configure_member[Kind: Thread](
        self, original: Thread, kind: type[Kind], configure: Callable[[Kind], Thread],
    ) -> Thread:
        with self.registry.store.editing() as edit:
            self.require_model_owner(edit.original.snapshot, original.name)
            updated = self.registry.commit_member(edit, original.name, kind, configure)
            ThreadCatalog.publish(updated, self.root)
            return updated

    def set_thread_configuration(
        self, original: Thread, configuration: NextTurnConfiguration,
    ) -> Thread:
        """Publish next-turn settings together against their acquired declaration.

        Progress and goals belong to the current document. A changed selection
        or project invalidates the native settings result acquired by the caller.
        """
        def configure(thread: NativeThread) -> Thread:
            thread.require_original_model_configuration(original)
            updated = configuration.configured(thread)
            if updated.backend is not thread.backend:
                fresh = updated.backend.new_location(self.root, updated.worktree.path)
                return replace(
                    updated,
                    session_file=RegistrySessionLocation.from_path(fresh.read_key, self.root),
                )
            return updated

        updated = self._configure_member(original, NativeThread, configure)
        if updated.backend is not original.backend:
            self.stop_owner_for_switch(original.name)
        return updated

    def set_cli_inbox_configuration(
        self, original: Thread, model: ThreadModel, configuration: NextTurnConfiguration,
    ) -> ExternalThread:
        """Record the model a CLI-inbox thread's harness runs and the settings a CLI inbox
        keeps; the inbox and identity stay."""
        return self._configure_member(
            original,
            ExternalThread,
            lambda thread: configuration.cli_inbox_configured(thread, model),
        )

    def fork_for_model_switch(
        self, original: Thread, configuration: NextTurnConfiguration,
    ) -> NativeThread:
        """Convert a cross-provider model switch into a forked child thread.

        Preserves the parent thread's original provider, model, and session file
        untouched, while declaring a forked child ``NativeThread`` carrying
        ``ForkedParent(original.name)``, inherited child tags, the target provider's
        backend, and a fresh session location.
        """
        if not original.independent_threads():
            raise RelationViolationError(
                f"Thread {original.name!r} is a subagent; only independent threads can fork "
                "on cross-provider model switch."
            )
        target_provider = configuration.model.provider_name()
        if target_provider is None:
            raise ValueError(
                "Cross-provider model fork requires a provider-qualified model selection."
            )
        snapshots = (self.fork_history(original),) if original.has_forkable_history(self) else ()
        base_slug = RegistryNames.thread_slug(f"{original.name}-{target_provider}")
        with self.registry.store.editing() as edit:
            self.require_model_owner(edit.original.snapshot, original.name)
            current = edit.document.require(original.name)
            if current.incarnation != original.incarnation:
                raise RelationViolationError(
                    f"Thread {original.name!r} changed while forking for model switch."
                )
            fork_name = base_slug
            suffix = 2
            while fork_name in edit.document:
                fork_name = f"{base_slug}-{suffix}"
                suffix += 1
            seed = NativeThread(
                name=fork_name,
                tags=DeclaredTag.for_child(current.tags),
                worktree=current.worktree,
                parent=ForkedParent(current.name),
                model=UndeclaredModel(),
                thinking_level=current.thinking_level,
                service_tier=current.service_tier,
                context_edit_policy=current.context_edit_policy,
            )
            configured = configuration.configured(seed)
            child = configured
            for snapshot in snapshots:
                fresh = self.imported_fork_location(snapshot, configured)
                saved = RegistrySessionLocation.from_path(fresh.read_key, self.root)
                child = replace(configured, session_file=saved)
            self.registry.require_declaration_available(child, StoppedThreadStatus())
            forked = NativeThread.stored(
                self.registry._declare_in(edit, child, StoppedThreadStatus())
            )
            self.model_owner_changed(edit.original.snapshot, forked.name)
            ThreadCatalog.publish(forked, self.root)
            return forked

    def native_launch_arguments(
        self, thread: Thread, arguments: NativeArguments, package: Path,
    ) -> tuple[str, ...]:
        """Publish the current catalog before launching an extension that consumes it."""
        selection = self.running_selection(thread.name)
        arguments = selection.model.native(arguments).with_thinking(selection.thinking_level)
        if not arguments.loads(NativeRequestTools.native_extension(package)):
            return arguments.argv
        return (
            *arguments.argv,
            *ThreadCatalog.launch_flags(thread, self.root),
        )

    def initialize_native_configuration(
        self, name: str, *, model: ThreadModel, thinking_level: type[ThinkingChoice],
    ) -> Thread:
        """Persist one first-known producer observation through its declaration."""
        return self.registry.update_member(name, Thread, lambda thread: thread.initialized_native_configuration(model=model, thinking_level=thinking_level))

    def running_selection(self, name: str) -> RunningSelection:
        snapshot = self.registry.snapshot()
        thread = snapshot.require(name)
        info = self.agents.agent_info_of(thread.name)
        return RunningSelection(
            thread, thread.catalog_model(info.model),
            thread.connection(snapshot.status(name), info, NativeThreadDefaults.model,
                              snapshot.owner_identity(name)),
        )

    def resolve_thread_model(
        self, name: str, default: DeclaredModel = NativeThreadDefaults.model,
    ) -> str:
        """The running model, otherwise the declared default."""
        return self.running_selection(name).model.otherwise(default.text)

    def connection(self, name: str) -> ThreadConnection:
        """What runs the thread now and how: the one current-model fact every frontend reads."""
        return self.running_selection(name).connection

    def attach_session(
        self, original: Thread, source_path: str, *, process: ProcessState,
    ) -> Thread:
        """Read Pi state first, then publish its model under the registry lock."""
        path = Path(source_path).expanduser().resolve()
        location = original.backend.location_type(str(path))
        saved_model = location.saved_model if path.is_file() else UndeclaredModel()
        attached = replace(
            original.initialized_native_configuration(
                model=saved_model, thinking_level=NoThinkingOverride,
            ),
            process_identity=process,
            session_file=RegistrySessionLocation.from_path(location.read_key, self.root),
        )
        return self.registry.replace_original(original, attached)

    @property
    def thread_owned_states(self) -> tuple[ThreadOwnedState, ...]:
        """Every store whose rows end with a thread declaration."""
        states = (
            self.agents.activity,
            self.agents.runtime_info,
            self.ledger,
            self.catalog,
            self.owners.releases,
            self.bus.reads,
            transcript_read_state(self.bus.reads.path),
            GoalWaits(self.root),
            RelationshipStore.at(self.root),
            AgentSettingsStore.at(self.root),
        )
        ThreadOwnedState.require_complete(states)
        return states

    def delete(self, name: str) -> ThreadDeleted:
        """Permanently delete one stopped or archived thread."""
        return self._delete_originals((self.registry.require(name),))[0]

    def _delete_originals(self, originals: Sequence[Thread]) -> tuple[ThreadDeleted, ...]:
        """Remove stopped declarations and everything they own.

        The bus, goal history and uncertain-input records are the record and
        stay; their readers resolve a removed name as a deleted thread. Every
        refusal happens before the registry withdraws input permission.
        """
        with ExitStack() as cleanup:
            for original in originals:
                try:
                    cleanup.enter_context(
                        ThreadDeletionClaim.for_thread(self.root, original).claimed())
                except ClaimHeldError as error:
                    raise RelationViolationError(
                        f"Thread {original.name!r} already has a permanent-deletion controller.") from error
            states = self.thread_owned_states
            sessions = {}
            for original in originals:
                if original.process_alive:
                    raise RelationViolationError(
                        f"Thread {original.name!r} still has a live process; stop it first."
                    )
                sessions[original.name] = original.session_file.location(original.backend).storage_files()
                for files in sessions[original.name]:
                    files.require_unreferenced()
            with self.registry.store.editing() as edit:
                edit.document.require_originals(originals)
                for original in originals:
                    if not edit.document.require(original.name).same_launch(original):
                        raise RelationViolationError("Thread session changed while preparing permanent deletion.")
                edit.document.begin_delete_originals(originals)
                edit.commit()
            for state in states:
                state.remove_threads(originals)
            for original in originals:
                original.model.leaves_for(UndeclaredModel(), original.name)
            # A failure from here leaves a Deleting declaration to retry, not orphans.
            freed = {name: sum(item.delete() for item in files) for name, files in sessions.items()}
            detached = self.registry.remove_originals(originals)
            return tuple(
                ThreadDeleted(original.name, freed.get(original.name, 0), detached[original.name])
                for original in originals
            )

    def create(self, spec: NewThreadSpec) -> Thread:
        """Prepare and register the thread: native Pi launches its owner, CLI inbox waits for a bridge."""
        return spec.model.create_thread(
            spec, self, self._create_native, self._create_cli_inbox,
        )

    def _create_native(self, spec: NewThreadSpec) -> Thread:
        resolved_bin = ConfiguredBinary().configured()
        runtime = LaunchRuntime.running()
        child = spec.declare(self, resolved_bin, runtime)
        # A failed launch cannot erase a declaration another starter reserved,
        # nor erase the first input if reservation committed before the failure.
        with self.owners.launching_owner(
            child, resolved_bin, initial_input=spec.task, launch_runtime=runtime,
        ) as owner:
            return owner

    def _create_cli_inbox(self, spec: NewThreadSpec) -> ExternalThread:
        return spec.declare_cli_inbox(self)


@dataclass(eq=False, repr=False, kw_only=True)
class CapturedModelThreads(ThreadManagement):
    """The existing model operations, fenced to one captured connection allocation."""

    owner: OwnerIdentity

    def require_model_owner(self, snapshot: RegistrySnapshot, name: str) -> None:
        snapshot.require_owner_identity(name, self.owner)

    def model_owner_changed(self, snapshot: RegistrySnapshot, name: str) -> None:
        self.owner = snapshot.owner_identity(name)

    def stop_owner_for_switch(self, name: str) -> None:
        stopped = self.owners.stop_selected_owner(name, self.owner)
        self.model_owner_changed(stopped, name)

    def for_running_owner(self) -> CapturedRunningModelThreads:
        return CapturedRunningModelThreads(
            **{declared.name: getattr(self, declared.name) for declared in fields(self)})


class RunningOwnerThreads(ThreadManagement):
    """The thread management a native owner uses on its own thread. A switch onto a CLI inbox
    never stops that owner from inside: it replies first, then closes its runtime
    (``Thread.left_native_runtime``)."""

    @classmethod
    def captured_model_kind(cls) -> type[CapturedRunningModelThreads]:
        return CapturedRunningModelThreads

    def stop_owner_for_switch(self, name: str) -> None:
        pass


class CapturedRunningModelThreads(RunningOwnerThreads, CapturedModelThreads):
    """Fence the pick while preserving a native owner's reply-before-retirement behavior."""
