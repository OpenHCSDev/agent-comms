"""Thread registration and authority transactions over their determining document."""

from __future__ import annotations

from collections.abc import Callable, Container, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import replace
from functools import cached_property
from pathlib import Path
from typing import Concatenate

from agent_comms.errors import RelationViolationError
from agent_comms.execution.input_ingress import InputRegistration
from agent_comms.execution.native_input_owner import RegistryOwner
from agent_comms.execution.process_identity import NoProcess
from agent_comms.execution.process_platform import ProcessIdentity
from agent_comms.execution.selected.owner_source import RegistryOwnerSource
from agent_comms.execution.turn_lease import TurnCompletion, TurnLeaseFence
from agent_comms.messaging.channel_targets import DeclaredTag
from agent_comms.messaging.routing import NoTurnRouting, Routing
from agent_comms.nominal.field_codec import ThreadLookup, TurnId
from agent_comms.planning.goal_history import GoalHistoryEntry, GoalHistoryStore
from agent_comms.planning.goal_mutation import GoalFork
from agent_comms.planning.goal_scope import AllGoals, GoalScope
from agent_comms.projects.checkouts import Checkout, CheckoutTransfer
from agent_comms.projects.repo import Repo, RepositorySelection
from agent_comms.projects.repository_name import RepositoryName
from agent_comms.registry.catalog_store import ChannelCatalog
from agent_comms.registry.cli_identity import CliIdentity, UnreportedCliIdentity
from agent_comms.registry.presence_reads import ActivityRegistration
from agent_comms.registry.registration_change import RegistrationChange
from agent_comms.registry.registry_document import (
    FoundProjectThread,
    ProjectThreadSelection,
    RegistryDocument,
    RegistrySnapshot,
    TeamProject,
)
from agent_comms.registry.registry_store import RegistryEdit, RegistryEntryRevision, RegistryStore
from agent_comms.registry.thread_identity import (
    GenerationCounter,
    ThreadIncarnation,
    UserThreadRole,
)
from agent_comms.registry.thread_reads import CheckoutSelectionRule, StorageRuleLoader
from agent_comms.registry.thread_status import (
    ConnectedThreadStatus,
    NoBridgeThreadStatus,
    ProcessThreadStatus,
    ThreadStatus,
)
from agent_comms.registry.thread_text import ForkedParent, SubagentRole
from agent_comms.registry.threads import ExternalThread, NativeThread, SubagentThread, Thread
from agent_comms.team.config import KeptRepos

_DEFAULT_PRESENCE = ProcessThreadStatus()


_DEFAULT_INITIAL_REPOS: RepositorySelection = KeptRepos()


class Registration(
    Container[str],
    InputRegistration[Thread],
    ActivityRegistration[Thread, NativeThread, RegistrySnapshot, CheckoutSelectionRule, Routing, TurnLeaseFence, TurnCompletion],
):
    """Own registration transactions; never borrow a Comms or facade's state."""

    def __init__(self, store_path: Path):
        self._store = RegistryStore(store_path)

    @property
    def store(self) -> RegistryStore:
        return self._store

    @cached_property
    def storage_rule(self) -> CheckoutSelectionRule:
        return StorageRuleLoader.active().load(self.store.path.parent)

    def register(
        self,
        thread: Thread,
        status: ThreadStatus = _DEFAULT_PRESENCE,
        *,
        new_owner: bool = False,
    ) -> None:
        with self.store.editing() as edit:
            change = edit.document.prepare_registration(thread, status, new_owner=new_owner)
            self._commit_registration(edit, change)

    def update_member[Kind: Thread](
        self, name: str, kind: type[Kind], change: Callable[[Kind], Thread],
    ) -> Thread:
        """Transform the current declaration, narrowed to the member the change needs inside
        the same transaction, through its normal registration rules."""
        with self.store.editing() as edit:
            return self.commit_member(edit, name, kind, change)

    def commit_member[Kind: Thread](
        self, edit: RegistryEdit, name: str, kind: type[Kind], change: Callable[[Kind], Thread],
    ) -> Thread:
        """Transform the current declaration within an active registry edit transaction."""
        current = edit.document.require_member(name, kind)
        changed = change(current)
        if changed != current:
            return self._commit_registration(edit, edit.document.prepare_registration(
                changed, edit.document.status(current.name), new_owner=False,
            )).thread
        return current

    def select_checkout(
        self, owner: ThreadIncarnation, repository: RepositoryName, path: Path,
    ) -> Path:
        """Change only this incarnation's repository choice, under the registry writer."""
        path = path.expanduser().absolute()
        with self.store.editing() as edit:
            edit.document.select_checkout(owner, self.storage_rule, repository, path)
            edit.commit()
        return path

    def retire_checkout_selection(self, owner: ThreadIncarnation, path: Path) -> None:
        """Clear a retired checkout from its owner's recorded selections under the registry lock."""
        path = path.expanduser().absolute()
        with self.store.editing() as edit:
            current = edit.document.require(owner.name)
            updated = edit.document.unselect_checkout(owner, self.storage_rule, path)
            if updated != current:
                edit.commit()

    def adopt_checkout(
        self, original: Thread, source: Path, repository: Repo,
        require_target: Callable[[], None],
    ) -> Path:
        """Hand a retired owner's exact allocation to a live holder without moving either."""
        with self.store.editing() as edit:
            current = edit.document.require(original.name)
            if current.incarnation != original.incarnation:
                raise RelationViolationError("Checkout recipient changed before adoption")
            require_target()
            if repository not in edit.document.team_project.require().repos:
                raise RelationViolationError("Registered repository changed before adoption")
            rule = self.storage_rule
            rule.require_physical_allocation(source)
            if source == repository.checkout.resolve() or not (source / '.git').is_file():
                raise RelationViolationError("Only an isolated linked checkout can be adopted")
            owners = tuple(thread for thread in edit.document.threads.values()
                           if rule.owns_present_checkout(thread, source))
            if len(owners) != 1:
                raise RelationViolationError("Checkout needs exactly one current allocation owner")
            previous, = owners
            if previous.incarnation == current.incarnation:
                raise RelationViolationError("Recipient already owns this checkout")
            edit.document.status(previous.name).require_checkout_adoption()
            if previous.process_alive:
                raise RelationViolationError("Checkout source owner still has a live process")
            rule.require_transfer_source(previous, source, edit.document.threads.values(), repository)
            require_target()
            # Both declarations commit together. Neither session nor project path changes.
            edit.document.threads[previous.name] = replace(previous,
                storage_roots=rule.roots_of(previous).releasing(source))
            edit.document.threads[current.name] = replace(current,
                storage_roots=rule.roots_of(current).adopting(repository.github, source))
            edit.commit()
        return source

    def transfer_checkout(
        self, original: Thread, source: Checkout, destination: Path, repository: Repo,
        require_target: Callable[[], None],
    ) -> CheckoutTransfer:
        """Move a stopped caller's tree and publish its changed paths in one owner boundary."""
        with self.store.editing() as edit:
            current = edit.document.require(original.name)
            if current != original:
                raise RelationViolationError('Caller changed before checkout transfer')
            edit.document.status(current.name).require_stopped()
            require_target()
            if repository not in edit.document.team_project.require().repos:
                raise RelationViolationError('Registered repository changed before checkout transfer')
            rule = self.storage_rule
            if not rule.owns_checkout(current, destination, repository.github):
                raise RelationViolationError('Target is not the caller\'s declared checkout')
            if not source.path.exists() and destination.exists():
                # No move to replay. Only recognize the caller's current physical allocation,
                # never an occupied destination while the original tree still exists.
                rule.require_completed_transfer(
                    current, source.path, destination, edit.document.threads.values(), repository)
                return CheckoutTransfer(source=source.path, destination=destination,
                    branch=Repo.git(destination, 'rev-parse', '--abbrev-ref', 'HEAD').strip(),
                    head=Repo.git(destination, 'rev-parse', 'HEAD').strip())
            # A child working in its parent's tree is part of that allocation: it stops and
            # moves with the parent instead of counting as a foreign owner.
            sharing = tuple(child for child in edit.document.threads.children(current.name)
                            if child.worktree.resolved() == source.resolved())
            for child in sharing:
                edit.document.status(child.name).require_stopped()
            rule.require_transfer_source(
                current, source.path,
                (thread for thread in edit.document.threads.values() if thread not in sharing),
                repository)
            with source.relocating(destination) as transfer:
                require_target()
                for moved in (current, *sharing):
                    change = edit.document.prepare_registration(
                        moved.relocated_checkout(source, Checkout(destination)),
                        edit.document.status(moved.name), new_owner=False)
                    self._commit_registration(edit, replace(change, thread=replace(
                        change.thread, storage_roots=rule.roots_of(moved).relocated(
                            source.path, destination))))
                return transfer

    def replace_original(self, original: Thread, replacement: Thread) -> Thread:
        """Publish a prepared declaration only against its complete original value."""
        with self.store.editing() as edit:
            if edit.document.require(original.name) != original:
                raise RelationViolationError("Original thread changed before native source publication")
            return self._commit_registration(edit, edit.document.prepare_registration(
                replacement, _DEFAULT_PRESENCE, new_owner=False,
            )).thread

    def claim_user(self, worktree: Checkout) -> Thread:
        """Allocate one human identity, rechecking the acquired namespace."""
        with self.store.editing() as edit:
            def create() -> Thread:
                thread = NativeThread(edit.document.claim_name("user"), frozenset(), worktree,
                                role=UserThreadRole)
                return self._commit_registration(edit, edit.document.prepare_registration(
                    thread, _DEFAULT_PRESENCE, new_owner=False,
                )).thread

            return edit.document.user_thread().or_create(create)

    def declare_child(
        self,
        original: Thread,
        prepare: Callable[[Thread], Thread],
        *,
        status: ThreadStatus = _DEFAULT_PRESENCE,
    ) -> Thread:
        """Publish a prepared fork only while its original parent's source is current."""
        with self.store.editing() as edit:
            current = edit.document.require(original.name)
            current.backend.require_forkable(current)
            child = prepare(current)
            if (current.incarnation, current.runtime) != (original.incarnation, original.runtime):
                raise RelationViolationError(
                    f"Parent thread {original.name!r} changed its saved session during the fork; "
                    f"the created fork {child.runtime} was not registered."
                )
            return self._declare_in(edit, child, status)

    def register_child(
        self, name: str, parent_name: str, execution: type[SubagentThread], goals: GoalFork[Thread, goals.GoalDeclaration],
    ) -> Thread:
        """Declare or resume one named child of `parent_name` under the registry's lock."""
        with self.store.editing() as edit:
            return self._child_in(edit, name, edit.document.require(parent_name), execution, goals)

    def claim_slot(self, parent_name: str, role: SubagentRole, goals: GoalFork[Thread, goals.GoalDeclaration]) -> Thread:
        """Seat a subagent in the first vacant slot of its role under `parent_name`; a slot it
        takes over keeps its bus history, so the new occupant reads what the last one did."""
        with self.store.editing() as edit:
            parent = edit.document.require(parent_name)
            name = next(slot for slot in role.slot_names(parent.name)
                        if not edit.document.taken(slot) or edit.document.status(slot).is_vacant())
            return self._child_in(edit, name, parent, SubagentThread, goals)

    def _child_in(
        self, edit: RegistryEdit, name: str, parent: Thread,
        execution: type[SubagentThread], goals: GoalFork[Thread, goals.GoalDeclaration],
    ) -> Thread:
        if edit.document.canonical_name(name) != name:
            raise RelationViolationError(f"Child thread {name!r} is an alias.")
        parent.require_heads_children()
        if edit.document.taken(name):
            existing = edit.document.require(name).redeclared_child(execution)
            if not existing.parent.named(parent.name):
                raise RelationViolationError(f"Thread {name!r} is not a child of {parent.name!r}.")
            return self._declare_in(edit, existing, _DEFAULT_PRESENCE)
        child = execution.child_of(parent, execution(name, frozenset(), parent.worktree,
            parent=ForkedParent(parent.name), model=parent.model,
            thinking_level=parent.thinking_level, service_tier=parent.service_tier))
        return self._declare_in(edit, child, _DEFAULT_PRESENCE,
            prepare_goal=execution.child_goal(goals, parent))

    def register_bound_thread(
        self, name: str, channel_source: str, worktree: Checkout,
    ) -> Thread:
        """Bind a new independent endpoint with inherited channels, not delegated authority."""
        with self.store.editing() as edit:
            if edit.document.taken(name):
                return self._declare_in(edit, edit.document.require(name), _DEFAULT_PRESENCE)
            source = edit.document.require(channel_source)
            thread = ExternalThread(
                name, DeclaredTag.for_child(source.tags), worktree)
            return self._declare_in(edit, thread, _DEFAULT_PRESENCE)

    def reserve_owner(self, edit: RegistryEdit, original: Thread, process: ProcessIdentity) -> RegistryOwner:
        """Reserve one process against the exact stopped launch it prepared.

        The caller's RegistryEdit joins the host check, reservation and first
        input in one transaction. Concurrent starters cannot replace each other's
        reservation; unrelated metadata comes from this current document.
        """
        current = edit.document.require_member(original.name, NativeThread)
        if not current.same_launch(original):
            raise RelationViolationError("Owner launch changed before process reservation.")
        if current.process_alive:
            raise RelationViolationError("Thread already has a live owner process.")
        edit.document.status(current.name).require_visible(
            "Only visible agent threads can be started.")
        owned = replace(current.without_turn(), process_identity=process)
        change = self._commit_registration(edit, edit.document.prepare_registration(
            owned, _DEFAULT_PRESENCE, new_owner=True))
        return RegistryOwner(
            thread=edit.document.require_member(change.thread.name, NativeThread),
            claimed_generation=edit.document.entry(change.thread.name).claimed_generation,
        )

    @contextmanager
    def external_process(
        self, name: str, process: ProcessIdentity, *, status: ThreadStatus = ConnectedThreadStatus(),
        cli_identity: CliIdentity = UnreportedCliIdentity(),
    ):
        """The CLI bridge owns its registered endpoint until that same process leaves."""
        with self.store.editing() as edit:
            thread = edit.document.require_member(name, ExternalThread)
            if thread.process_alive and thread.process_identity != process:
                raise RelationViolationError("Another live process owns this CLI endpoint.")
            bound = replace(thread.serving_its_own_session(),
                            process_identity=process, cli_identity=cli_identity)
            self._commit_registration(edit, edit.document.prepare_registration(
                bound, status, new_owner=True))
            owner = edit.document.entry(bound.name).owner_identity
        try:
            yield owner.incarnation
        finally:
            with self.store.editing() as edit:
                entry = edit.document.entry_if_present(owner.incarnation.name)
                if entry is not None and entry.owned_by(owner, process):
                    self._released(edit, edit.document.require_member(entry.thread.name, ExternalThread))

    def release_external(self, name: str) -> None:
        """Stop a CLI endpoint on the bus: its holder's binding is released here, exactly as
        that holder's own exit releases it, so the stop is finished whether or not the holder
        is still there to notice. A holder that is still there sees its binding gone and leaves."""
        with self.store.editing() as edit:
            self._released(edit, edit.document.require_member(name, ExternalThread))

    def _released(self, edit: RegistryEdit, thread: ExternalThread) -> None:
        self._commit_registration(edit, edit.document.prepare_registration(
            replace(thread, process_identity=NoProcess(), cli_identity=UnreportedCliIdentity()),
            NoBridgeThreadStatus(), new_owner=False))

    def attach_native_session(self, original: RegistryOwner, session_file: str) -> RegistryOwner:
        """Publish an observed native source under its original executable lease.

        Registry permission checks own the determining facts. A changing progress
        phase is retained from the locked document, not compared to an old view.
        Native session identity and context proof remain with their producers.
        """
        with self.store.editing() as edit:
            return self._attach_native_session(edit, original, session_file)

    def claim_fresh_session(self, participant: RegistryOwnerSource[RegistryOwner]) -> agent_backend.RuntimeLocation:
        """Create and record the first session while the registry owns its selection.

        An execution captured before the first claim joins the recorded session;
        its process, incarnation, claim and turn must still pass the source fence.
        agent_backend.RuntimeLocation.new_location already retains saved locations and creates
        only for UnstartedRuntime, so selection has no second absence test here.
        """
        original = participant.owner
        with self.store.editing() as edit:
            current = edit.document.require(original.thread.name)
            joined = replace(original, thread=replace(
                original.thread, session_file=original.thread.session_file.applied(current.session_file)))
            current = joined.require_source_snapshot(edit.original.snapshot)
            location = current.writable_runtime.new_location(
                self.store.path.parent, original.thread.worktree.path)
            participant.owner = self._attach_native_session(edit, joined, location.path)
            return participant.owner.thread.writable_runtime

    def _attach_native_session(
        self, edit: RegistryEdit, original: RegistryOwner, session_file: str,
    ) -> RegistryOwner:
        change = edit.prepare_native_source(original, session_file)
        change = self._commit_registration(edit, change)
        # The document owns the next turn's selection. Publishing an
        # observed source must not rewrite this authorized turn's settings.
        observed = replace(edit.document.require_member(change.thread.name, NativeThread),
            worktree=original.thread.worktree, model=original.thread.model,
            thinking_level=original.thread.thinking_level)
        return replace(original, thread=observed)

    def declare(self, thread: Thread, status: ThreadStatus = _DEFAULT_PRESENCE) -> Thread:
        """Operational declaration and channel provenance use one locked current owner.

        Internal register remains exact state replacement; worker/public declaration
        preserves omitted provenance and a current executor before applying the same
        registration effects. No pre-read can authorize a stale owner replacement.
        """
        with self.store.editing() as edit:
            return self._declare_in(edit, thread, status)

    def _claim_unlocked(self, thread: Thread) -> Thread:
        """The caller holds inbox authority; namespace allocation stays registry-owned."""
        with self.store.editing() as edit:
            requested = thread.for_claim(edit.document.claim_name(thread.name))
            return self._declare_in(edit, requested, _DEFAULT_PRESENCE)

    @staticmethod
    def _prepare_declaration(document, channels, thread: Thread, status: ThreadStatus):
        """Derive one declaration after checking its complete namespace."""
        change = document.prepare_declaration(thread, status)
        for tag in change.thread.tags - channels.tags:
            channels.require_available_tag_name(tag)
        return change

    def require_declaration_available(
        self, thread: Thread, status: ThreadStatus = _DEFAULT_PRESENCE,
    ) -> None:
        """Refuse a known-invalid declaration before its producer performs side effects."""
        catalog = ChannelCatalog.at(self.store.path.parent)
        document, channels = self.store.read_pair(catalog)
        self._prepare_declaration(document, channels, thread, status)

    def _declare_in(
        self, edit: RegistryEdit, thread: Thread, status: ThreadStatus = _DEFAULT_PRESENCE,
        *, prepare_goal: Callable[[Thread], goals.GoalDeclaration] = lambda prepared: prepared.goal,
    ) -> Thread:
        catalog = ChannelCatalog.at(self.store.path.parent)

        def declare(channels: catalog_document.CatalogDocument) -> Thread:
            change = self._prepare_declaration(edit.document, channels, thread, status)
            change = replace(change, thread=replace(change.thread, goal=prepare_goal(change.thread)))
            result = self._commit_registration(edit, change).thread
            channels.remember_tags(result.tags)
            return result

        return catalog.change(declare)

    def _commit_registration(self, edit: RegistryEdit, change: RegistrationChange) -> RegistrationChange:
        """Every registration commits here, after inheritance kept a redeclared thread's
        roots; the registry assigns a new thread its storage roots in this one place."""
        change.prepare_participant(self.store)
        thread = change.thread
        change = replace(change, thread=replace(
            thread, storage_roots=thread.storage_roots.assigned(self.storage_rule, thread.name)))
        before = change.prior_goal
        history = None
        intent = None
        if before != change.thread.goal:
            history = GoalHistoryStore(self.store.path)
            intent = history.begin(change.thread.incarnation.wire_birth, before, change.thread.goal)
        change.apply(edit.document)
        edit.commit()
        if history is not None and intent:
            history.commit(intent)
        return change

    @staticmethod
    def changing[**P, R](operation: Callable[Concatenate[RegistryDocument, P], R]) -> Callable[
        Concatenate[Registration, P], R]:
        def change(self: Registration, /, *args: P.args, **kwargs: P.kwargs) -> R:
            with self.store.editing() as edit:
                result = operation(edit.document, *args, **kwargs)
                edit.commit()
                return result
        return change

    def restore_stopped(self, source: RegistrySnapshot, names: Sequence[str]) -> tuple[str, ...]:
        with self.store.editing() as edit:
            restored = edit.restore_stopped(source, names)
            edit.commit()
            return restored

    rename = changing(RegistryDocument.rename)
    set_work_state = changing(RegistryDocument.set_work_state)
    observe_offered_tools = changing(RegistryDocument.observe_offered_tools)
    set_team_project = changing(RegistryDocument.set_team_project)
    _write_team_project = changing(RegistryDocument.configure_team_project)

    def configure_team_project(
        self,
        repositories: RepositorySelection,
        *,
        initial: RepositorySelection = _DEFAULT_INITIAL_REPOS,
    ) -> TeamProject:
        current = self.snapshot().team_project
        if current.reconfigured(repositories).initialized(initial) == current:
            return current
        return self._write_team_project(repositories, initial=initial)

    unregister = changing(RegistryDocument.unregister)
    archive = changing(RegistryDocument.archive)
    begin_delete = changing(RegistryDocument.begin_delete)
    remove = changing(RegistryDocument.remove)
    remove_originals = changing(RegistryDocument.remove_originals)
    heartbeat = changing(RegistryDocument.heartbeat)
    release_turn = changing(RegistryDocument.release_turn)

    def live_owner_with_claim(self, name: str) -> tuple[NativeThread, int]:
        """Read the stored process input generation, independent of metadata revisions."""
        owner = RegistryOwner.capture_local(self.snapshot(), name)
        return owner.thread, owner.claimed_generation

    def lease_live_turn_with_claim(
        self, expected: Thread, turn_id: TurnId, *, expected_generation: int
    ) -> tuple[NativeThread, int]:
        """Claim a turn against the input generation, allowing unrelated metadata changes."""
        generation = GenerationCounter.require_positive(expected_generation)
        with self.store.editing() as edit:
            owner = RegistryOwner.capture_local(edit.original.snapshot, expected.name)
            owner.require_claim(expected, generation)
            leased, _ = edit.lease_turn(owner.thread, turn_id, NoTurnRouting())
            edit.commit()
            return leased, generation

    def lease_local_turn(
        self, name: str, turn_id: TurnId, *, routing: Routing = NoTurnRouting()
    ) -> tuple[NativeThread, int]:
        """Atomic local begin-turn, never reviving a stopped or replaced owner."""
        with self.store.editing() as edit:
            owner = RegistryOwner.capture_local(edit.original.snapshot, name)
            owner.thread.turn_record.read().require_idle()
            result = edit.lease_turn(owner.thread, turn_id, routing)
            edit.commit()
            return result

    @staticmethod
    def reading[**P, R](operation: Callable[Concatenate[RegistryDocument, P], R]) -> Callable[
        Concatenate[Registration, P], R]:
        def read(self: Registration, /, *args: P.args, **kwargs: P.kwargs) -> R:
            return operation(self.store.read(), *args, **kwargs)
        return read

    canonical_name = reading(RegistryDocument.canonical_name)
    last_seen = reading(RegistryDocument.seen_at)
    require = reading(RegistryDocument.require)
    require_member = reading(RegistryDocument.require_member)
    status = reading(RegistryDocument.status)
    user_thread = reading(RegistryDocument.user_thread)

    def goal_history(
        self, name: str, scope: GoalScope = AllGoals()
    ) -> tuple[GoalHistoryEntry, ...]:
        """Read this owner's recorded transitions without waiting on a registry writer;
        goal history's own transaction settles what the snapshot already shows."""
        thread = self.store.observed_entry(name).thread
        return GoalHistoryStore(self.store.path).history(
            thread.incarnation.wire_birth, thread.goal, scope
        )

    def session_thread(
        self, project_path: Path, preferred: str,
    ) -> ProjectThreadSelection:
        """Select an unbound project's preferred name or sole declared ACP thread. Paths
        resolve here, on Core's host, whose filesystem they name; a snapshot elsewhere never
        resolves them. Preferred names keep their precedence, including non-ACP threads."""
        snapshot = self.store.read()
        project = Path(project_path).expanduser().resolve()
        located = tuple(t for t in snapshot.threads.values() if t.project_path == project)
        selected = snapshot.canonical_name(preferred)
        for thread in located:
            if thread.name == selected:
                return FoundProjectThread(thread)
        return ProjectThreadSelection.from_threads(tuple(
            member for thread in located for member in thread.role.acp_thread(thread)))

    def all_threads(self) -> Mapping[str, Thread]:
        return dict(self.store.read().threads)

    def schema_paths(self) -> frozenset[Path]:
        """Every SQLite file a registered thread's runtime keeps beside its saved session."""
        return frozenset(
            path for thread in self.all_threads().values()
            for files in thread.runtime.storage_files() for path in files.schema_paths
        )

    def entry(self, name: str) -> RegistryEntryRevision:
        """This thread's registry entry and the revision it was read from.

        Other threads' declarations are not decoded.
        """
        return self.store.read_entry(name)

    def require_lookup(self, lookup: ThreadLookup) -> Thread:
        """Resolve a recorded birth, refusing a missing reader by its lookup."""
        return self.snapshot().born(lookup)

    def snapshot(self) -> RegistrySnapshot:
        """Read related declarations and statuses from exactly one store revision."""
        return self.store.snapshot()

    def active_threads(self) -> Mapping[str, Thread]:
        document = self.store.read()
        return {thread.name: thread
                for thread in document.active_threads(document.active_candidates())}

    def peers(self, exclude: str) -> Sequence[str]:
        document = self.store.read()
        exclude = document.canonical_name(exclude)
        return [name for name in document.threads if name != exclude]

    def __contains__(self, name: str) -> bool:
        return name in self.store.read()


from agent_comms.execution import agent_backend
from agent_comms.planning import goals
from agent_comms.registry import catalog_document
