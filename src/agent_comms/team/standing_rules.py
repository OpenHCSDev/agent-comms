from __future__ import annotations

import argparse
import math
import time
from abc import ABC, abstractmethod
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, fields
from functools import cached_property
from itertools import combinations
from pathlib import Path
from subprocess import TimeoutExpired
from typing import ClassVar, Self

from metaclass_registry.class_fact import ClassFact
from metaclass_registry.declared_family import (
    DeclaredFamily,
    DeclaredFirstMembers,
    RegisteredFamily,
)

from agent_comms.cli_verbs.declared_verb import DeclaredVerb
from agent_comms.coordination.service_passes import (
    FailingPass,
    ServicePasses,
    ServicePassStore,
)
from agent_comms.errors import RejectedEnforcementError, RelationViolationError
from agent_comms.execution.process_identity import ProcessIdentity, ResidentMemory
from agent_comms.execution.root_runtime import RootRuntimeStore
from agent_comms.execution.turn_bound import LastTurns
from agent_comms.execution.turn_digests import (
    InputAnswerRead,
    OrderEditCountRead,
    OrderEditCountReadings,
    TurnDigestRead,
)
from agent_comms.messaging.bus import BusReader
from agent_comms.messaging.channel_targets import ThreadTarget
from agent_comms.messaging.message_reference import MessageReference
from agent_comms.messaging.messages import Message
from agent_comms.nominal.field_codec import (
    DefaultedName,
    DefaultExternalName,
    FieldCodec,
    OrderId,
)
from agent_comms.nominal.text_digest import TextDigest
from agent_comms.planning.goal_management import Goals
from agent_comms.planning.held_orders import HeldOrders
from agent_comms.projects.checkout_allocations import MemoryUse, StorageRule, UnitStorage
from agent_comms.registry.agent_settings import AgentSettings
from agent_comms.planning.orders import (
    ListedPullRequest,
    ClosedHeadReading,
    EditWorkplaces,
    HeadReviewRecord,
    HeadVerdict,
    OrderClaim,
    OrderProgress,
    OwnerRequest,
    PresentCheckout,
    ProgressRead,
    ProgressSource,
    PullRequest,
    StoredClosedHead,
    StoredHeadReview,
    Todo,
    TodoConflict,
    TodoStore,
)
from agent_comms.planning.owner_requests import OwnerRequestId, RequestDirective
from agent_comms.planning.request_reading import RequestWithOrders
from agent_comms.planning.plan_phase_base import PlanPhase
from agent_comms.planning.plan_reading import PlanReading, PlanReadings
from agent_comms.planning.pull_requests import MergeBlock
from agent_comms.projects.git_errors import FailedGitCommand, GitCommandError
from agent_comms.projects.head_review import HeadReviewOrder, PullRequestHead
from agent_comms.projects.repo import Repo
from agent_comms.projects.repository_name import RepositoryName
from agent_comms.projects.work_branches import (
    BranchDifference,
    RepositoryBranch,
    SourceGrowth,
    UnparsedSource,
    WorkBranchError,
)
from agent_comms.registry.registry_document import (
    RegisteredTeamProject,
    RegistrySnapshot,
)
from agent_comms.registry.thread_identity import ThreadIncarnation
from agent_comms.registry.threads import Thread
from agent_comms.storage.recorded_time import EventTime, RecordedEventTime
from agent_comms.task_attachments.owner_notices import OrderNotice
from agent_comms.team.board_actions import BoardActionOffer
from agent_comms.team.heartbeat_subjects import (
    AnswerSubject,
    HeadSubject,
    HeartbeatSubject,
    TeammateSubject,
)
from agent_comms.team.team_service import TeamService
from agent_comms.transcript.transcript_events import TurnDigest
from agent_comms.transport.bus_context import BusContext
from agent_comms.transport.bus_contracts import TeamBusContext


class TeammateEvidence(ABC):
    """The original holder facts consumed by standing-rule scans."""

    thread: Thread
    todos: tuple[Todo, ...]
    frame: HeartbeatFrame

    @abstractmethod
    def merges(self) -> dict[str, OrderProgress]: ...


class ObservedTeammate(ABC):
    """A classified holder supplies its original evidence and readable identities."""

    unit: ThreadIncarnation
    source: TeammateEvidence

    @abstractmethod
    def readable_units(self) -> tuple[ThreadIncarnation, ...]: ...


@dataclass(frozen=True)
class Sign:
    """One occurrence of a degraded signal. Its key is what makes it new: a load round. The
    same occurrence never stops the teammate twice; its line is how it reads now."""

    signal: type[Degradation]
    key: tuple[object, ...]
    line: str = field(compare=False)

    @property
    def mark(self) -> str:
        return self.signal.mark(self.key)


class Degradation(DeclaredFamily, affix="Degradation", discovery_package="agent_comms.team"):
    """One signal that the fleet is getting away from its teammate."""

    @classmethod
    @abstractmethod
    def found(cls, comms: BusContext, frame: HeartbeatFrame) -> tuple[Sign, ...]:
        """How the signal shows now, one sign per occurrence; empty while it does not."""

    @classmethod
    def mark(cls, key: tuple[object, ...]) -> str:
        """One occurrence as text, the same however often it is read."""
        return " ".join((cls.declared_name, *map(str, key)))


class BlocksRelease:
    """A degraded signal the teammate clears this turn, so a chokehold holds its units until
    the signal is gone: a quote is the answer, never the relief."""


class StaleTodoDecision(RejectedEnforcementError):
    """A rule cannot refresh its decision after the row changes."""

    reason: ClassVar[str] = "todo decision is stale"

    def __init__(self, current: Todo) -> None:
        self.current = current
        super().__init__(self.explanation())

    def explanation(self) -> str:
        return f"{self.current.id}: decision is stale at revision {self.current.revision}"


class RepeatedTodoChange(StaleTodoDecision):
    """The one refreshed decision also lost its observed revision."""

    reason: ClassVar[str] = "todo changed again"

    def __init__(self, previous: Todo, current: Todo) -> None:
        self.previous = previous
        super().__init__(current)

    def explanation(self) -> str:
        return (f"{self.previous.id}: revision {self.previous.revision} changed again "
                f"to revision {self.current.revision}")


@dataclass(frozen=True)
class CommandArgumentBinding:
    """One argparse-owned destination in a declaration-derived board command."""

    destination: str
    option: tuple[str, ...]
    missing_positional: str | None

    def bind(self, values: Mapping[str, str]) -> tuple[str, ...]:
        if self.destination in values:
            return (*self.option, values[self.destination])
        return (self.missing_positional,) if self.missing_positional is not None else ()


class ClearingVerb(DeclaredVerb, declared_name=None):
    """A declared action owns the standing rules it clears and the hints they render."""

    clears: ClassVar[tuple[type[StandingRule], ...]] = ()

    def __init_subclass__(cls, **options: object) -> None:
        """A verb names the owed answers it clears; each rule's hint is rendered from them."""
        super().__init_subclass__()
        if "clears" in vars(cls):
            for rule in cls.clears:
                rule.cleared_by(cls)

    @classmethod
    def source_review_hint(cls) -> bool:
        """A generic source-review line may offer this action without carrier evidence."""
        return True

    @classmethod
    def review_allowed(cls, verdicts: tuple[type[HeadVerdict], ...]) -> bool:
        """Ordinary verbs do not select a head verdict."""
        return True

    @ClassFact
    @staticmethod
    def _command_binding_plans(
        cls: type[ClearingVerb],
    ) -> tuple[tuple[CommandArgumentBinding, ...], ...]:
        """The argument relation declared by this verb, derived once per declarations cut.

        Values belong to each rule occurrence and remain live. Parser construction belongs to
        the verb declaration; rebuilding it for every recipient on every heartbeat changes no
        answer and used to dominate the Core worker.
        """
        verbs = argparse.ArgumentParser(prog=cls.tool()).add_subparsers()
        cls.add_parser(verbs)
        plans = []
        for parser in verbs.choices.values():
            placeholder = parser._get_formatter()._format_args
            plans.append(tuple(
                CommandArgumentBinding(
                    destination=action.dest,
                    option=tuple(action.option_strings[:1]),
                    missing_positional=(
                        placeholder(action, action.dest)
                        if action.required and not action.option_strings
                        else None
                    ),
                )
                for action in parser._actions
            ))
        return tuple(plans)

    def resolves_claim(self, unit: str, problem: str) -> bool:
        """Ordinary messages and actions do not judge a delivery claim."""
        return False

    @classmethod
    def command_arguments(cls, values: Mapping[str, str]) -> tuple[tuple[str, ...], ...]:
        """The exact arguments its declared parsers bind from one observed rule.

        A parameter variant with no parser contributes no second binding. Required review
        prose remains the reviewer's, not something the board can manufacture.
        """
        bindings = []
        for plan in cls._command_binding_plans:
            arguments: list[str] = []
            for binding in plan:
                arguments.extend(binding.bind(values))
            bindings.append(tuple(arguments))
        return tuple(bindings)

    @classmethod
    def commands(cls, values: Mapping[str, str]) -> tuple[str, ...]:
        """The declaration-derived command text for non-board CLI readers."""
        return tuple(' '.join((cls.tool(), cls.declared_name, *arguments))
                     for arguments in cls.command_arguments(values))

    @classmethod
    @abstractmethod
    def action_offers(
        cls,
        values: Mapping[str, str],
        observation: TextDigest,
        recipient: ThreadIncarnation,
    ) -> tuple[BoardActionOffer, ...]:
        """Bind this declaration to one observed rule and its board recipient."""


class StandingRule(
    DefaultedName, DeclaredFirstMembers, RegisteredFamily,
    affix="StandingRule", discovery_package="agent_comms.team",
):
    @classmethod
    @abstractmethod
    def scan_observed(cls, comms: BusContext,
                      observed: Sequence[ObservedTeammate], frame: HeartbeatFrame) -> tuple[Self, ...]: ...

    @abstractmethod
    def line(self) -> str: ...

    @abstractmethod
    def broke_after(self, after: float) -> bool: ...

    clearing_verbs: ClassVar[tuple[type[ClearingVerb], ...]] = ()

    @classmethod
    def _acquire_named_declarations(cls, name: object) -> None:
        super()._acquire_named_declarations(name)
        cls.family_root._compared_declared_members

    @classmethod
    def _member_declarations(cls) -> tuple[type[DeclaredFamily], ...]:
        """Discovery completes the declarations: each rule's observation comparison
        compiles then, so a compared field with no codec owner refuses before any
        heartbeat keys an observation."""
        return cls._compared_members

    @ClassFact
    @staticmethod
    def _compared_declared_members(cls: type[StandingRule]) -> tuple[type[DeclaredFamily], ...]:
        """Validate the currently declared rules once, and again when membership changes."""
        members = tuple(dict.values(cls.__registry__))
        if members:
            FieldCodec.compile_comparison(members[0], *members[1:])
        return members

    @ClassFact
    @staticmethod
    def _compared_members(cls: type[StandingRule]) -> tuple[type[DeclaredFamily], ...]:
        """Discover the package and validate the acquired declarations once per cut."""
        super(StandingRule, cls)._member_declarations()
        return cls.family_root._compared_declared_members

    @classmethod
    def team_disposes(cls) -> bool:
        return True

    @classmethod
    def is_urgent(cls) -> bool:
        return False

    @classmethod
    def is_owner_flagged(cls) -> bool:
        return False

    @classmethod
    def disposes_subjects(cls, subjects: tuple[HeartbeatSubject, ...]) -> bool:
        """A teammate verb can dispose of this rule only through its declared subjects."""
        return cls.team_disposes() and bool(subjects)

    _declared_clearing_verbs: ClassVar[dict[type[StandingRule], tuple[type[ClearingVerb], ...]]] = {}

    @classmethod
    def cleared_by(cls, verb: type[ClearingVerb]) -> None:
        """A verb declaring that it clears this rule joins the action its line prints."""
        updated = (*StandingRule._declared_clearing_verbs.get(cls, ()), verb)
        StandingRule._declared_clearing_verbs[cls] = updated
        cls.clearing_verbs = updated

    def command_values(self) -> Mapping[str, str]:
        """The verb arguments this line knows, by argument name."""
        return {}

    def review_allowed(self, verb: type[ClearingVerb]) -> bool:
        """Ordinary lines retain every verb that declares it clears them."""
        return True

    def undecided(self, store: TodoStore) -> bool:
        """Whether no recorded decision answers this line; only a head verdict can."""
        return True

    def clearing_actions(self) -> tuple[type[ClearingVerb], ...]:
        """The declared actions applicable to this rule, before presentation compacts them."""
        verbs = dict.fromkeys(
            member
            for parent in type(self).__mro__
            for family in StandingRule._declared_clearing_verbs.get(parent, ())
            for member in family.members_with(family)
        )
        return tuple(verb for verb in verbs if self.review_allowed(verb))

    def action_offers(
        self,
        recipient: ThreadIncarnation | None,
        *,
        observation: TextDigest | None = None,
    ) -> tuple[BoardActionOffer, ...]:
        """The applicable declarations with this observation's exact arguments and recipient."""
        values = self.command_values()
        observation = observation if observation is not None else self.observation_key()
        return tuple(offer
                     for verb in self.clearing_actions()
                     for offer in verb.action_offers(values, observation, recipient))

    def attention_items(self) -> tuple[StandingRule, ...]:
        return (self,)

    @classmethod
    def alarm_pings[P](cls, ping: P) -> tuple[P, ...]:
        return (ping,)

    def subjects(self) -> tuple[HeartbeatSubject, ...]:
        """What a recorded action must touch to dispose of this rule's heartbeat line; a rule
        about nothing a verb can act on clears only when its condition does."""
        return ()

    def named_threads(self) -> tuple[ThreadIncarnation, ...]:
        """The threads this line waits on or is about, which may differ from what disposes of
        it: a row naming only stopped threads waits below the board, not on it."""
        return tuple(dict.fromkeys(
            thread for subject in self.subjects() for thread in subject.threads()))

    def rejected_line(self, error: RejectedEnforcementError) -> str:
        return f"Not applied ({error.explanation()}): {self.line()}"

    def enforce(self, comms: BusContext) -> None:
        """What Core does itself when this rule breaks; a rule that only reports does nothing."""

    def redecided(self, comms: BusContext, current: Todo) -> tuple[StandingRule, ...]:
        """Rules without a Todo decision cannot refresh one."""
        raise StaleTodoDecision(current)

    @staticmethod
    def enforce_all(
        comms: BusContext,
        rules: Iterable[StandingRule],
    ) -> Mapping[StandingRule, RejectedEnforcementError]:
        rejected: dict[StandingRule, RejectedEnforcementError] = {}
        for rule in rules:
            try:
                try:
                    rule.enforce(comms)
                except TodoConflict as conflict:
                    fresh = rule.redecided(comms, conflict.current)
                    try:
                        for decided in fresh:
                            decided.enforce(comms)
                    except TodoConflict as changed:
                        raise RepeatedTodoChange(conflict.current, changed.current) from changed
            except RejectedEnforcementError as error:
                rejected[rule] = error
        return rejected

    def comparison_values(self) -> tuple[object, ...]:
        """The declaration's equality fields, excluding presentation and live readers."""
        return tuple(getattr(self, item.name) for item in fields(self) if item.compare)

    def observation_key(self) -> TextDigest:
        """Stable content identity of this occurrence, never a digest of age or wording.

        Python's hash changes across processes. The codec gives the comparison
        values their declared encoding; the class's own name distinguishes siblings
        even when they deliberately have no public StandingRule registration.
        """
        return TextDigest(FieldCodec.comparison_digest((type(self), self.comparison_values())))

    @classmethod
    def scan_owner(cls) -> type[StandingRule]:
        """The nearest class declaring FamilyScan owns the scan its members share; any other
        rule scans independently."""
        return next((owner for owner in cls.__mro__ if FamilyScan in owner.__bases__), cls)

    @classmethod
    def scan_owners(cls) -> tuple[type[StandingRule], ...]:
        return tuple(dict.fromkeys(rule.scan_owner() for rule in cls.members_with(cls)))

    @classmethod
    def prepare(cls, comms: BusContext, holds: HeldOrders,
                pulls: ProgressRead, *, snapshot: RegistrySnapshot | None = None) -> None:
        """Rules acquire nothing unless their scan owner declares an input effect."""

    @classmethod
    def prepare_all(cls, comms: BusContext, holds: HeldOrders,
                    pulls: ProgressRead, *, snapshot: RegistrySnapshot | None = None) -> None:
        for owner in cls.scan_owners():
            owner.prepare(comms, holds, pulls, snapshot=snapshot)

    @classmethod
    def broken(cls, comms: BusContext, after: float = 0.0, *,
               observed: Sequence[ObservedTeammate], frame: HeartbeatFrame) -> tuple[StandingRule, ...]:
        """Read each owner once against the supplied frame and its one progress reader."""
        return tuple(active for owner in cls.scan_owners()
                     for rule in owner.scan_observed(comms, observed, frame)
                     for active in rule.attention_items()
                     if active.broke_after(after))


class SubjectsStandingRule(StandingRule, declared_name=None):
    """Shared subjects override beneath StandingRule."""

    def subjects(self) -> tuple[HeartbeatSubject, ...]:
        return (HeadSubject(self.request),)


class UrgentStandingRule(StandingRule, declared_name=None):
    """Alarm lines that lead the board."""

    @classmethod
    def is_urgent(cls) -> bool:
        return True


class OwnerFlaggedStandingRule(StandingRule, declared_name=None):
    """Alarm lines carrying Tristan's own unanswered request."""

    @classmethod
    def is_owner_flagged(cls) -> bool:
        return True


class NoVerbDisposes:
    """No teammate verb disposes of this line, so it never goes on the board."""

    @classmethod
    def team_disposes(cls) -> bool:
        return False


class NonScanningRule:
    """Mixin for a standing rule member that never emits findings during observed scans."""

    __slots__ = ()

    @classmethod
    def scan_observed(cls, comms: BusContext,
                      observed: Sequence[ObservedTeammate], frame: HeartbeatFrame) -> tuple[Self, ...]:
        return ()


@dataclass(frozen=True)
class RetiredStandingRule(NonScanningRule, NoVerbDisposes, DefaultExternalName, StandingRule):
    """The rule a delivered heartbeat notice names after its declaration was deleted. Its line
    is history: it scans nothing, is never urgent, and no verb disposes of it, so it is never
    on the board. Deleting a rule therefore never makes a stored notice undecodable."""

    def line(self) -> str:
        return "A standing rule deleted since this notice was recorded."

    def broke_after(self, after: float) -> bool:
        return False


class FamilyScan(StandingRule, declared_name=None):
    """The class naming this among its bases owns one scan its members share: a member its
    scan selects is never scanned a second time."""


class CoreActsStandingRule(NoVerbDisposes, StandingRule, declared_name=None):
    """Core's own enforce acts on this line, so no teammate verb disposes of it and it locks none."""


class IndependentStandingRule(StandingRule, declared_name=None):
    """A rule whose source read does not consume the unit observation frame."""

    @classmethod
    @abstractmethod
    def violations(cls, comms: BusContext, *,
                   snapshot: RegistrySnapshot | None = None) -> tuple[Self, ...]: ...

    @classmethod
    def scan_observed(cls, comms: BusContext,
                      observed: Sequence[ObservedTeammate], frame: HeartbeatFrame) -> tuple[Self, ...]:
        return cls.violations(comms, snapshot=frame.snapshot)


class UndatedStandingRule(StandingRule, declared_name=None):
    """A rule that cannot say when its condition began: it is broken on every read."""

    def broke_after(self, after: float) -> bool:
        return True


class UndatedIndependentStandingRule(IndependentStandingRule, UndatedStandingRule, declared_name=None):
    """Composes IndependentStandingRule, UndatedStandingRule."""


class UndatedFamilyScan(UndatedStandingRule, FamilyScan, declared_name=None):
    """An undated standing rule whose family shares one scan across its members."""


@dataclass(frozen=True)
class StorageViolation(UndatedFamilyScan, declared_name=None):
    """One family scan shares each held unit's storage snapshot between its violations."""

    storage: UnitStorage

    @classmethod
    def scan_observed(cls, comms: BusContext,
                      observed: Sequence[ObservedTeammate], frame: HeartbeatFrame) -> tuple[Self, ...]:
        # Storage reads the filesystem, not the git source an unreadable card failed on:
        # a unit whose declared home is gone is that card and a missing home.
        held = frame.holders
        return cls.for_teammates(comms, (state.unit for state in observed if state.unit in held),
                                 frame.pulls, snapshot=frame.snapshot)

    @classmethod
    def for_teammates(cls, comms: BusContext, units: Iterable[ThreadIncarnation],
                      reads: ProgressRead, *,
                      snapshot: RegistrySnapshot | None = None) -> tuple[Self, ...]:
        registry = comms.registry
        snapshot = snapshot if snapshot is not None else registry.snapshot()
        members = cls.members_with(cls)
        found: list[Self] = []
        for unit in sorted(set(units), key=lambda unit: unit.name):
            thread = snapshot.require(unit.name)
            if thread.incarnation != unit:
                raise ValueError("Observed teammate incarnation changed")
            storage = UnitStorage.read(registry.storage_rule, thread, reads)
            found.extend(member(storage) for member in members if member.violated(storage))
        return tuple(found)

    @classmethod
    @abstractmethod
    def violated(cls, storage: UnitStorage) -> bool: ...


class StorageHomeMissing(StorageViolation):
    @classmethod
    def violated(cls, storage: UnitStorage) -> bool:
        return storage.missing_home

    def line(self) -> str:
        return (f'{self.storage.unit.name} declared home {self.storage.home.path} is missing.'
                f' who deleted it? -> restore the home checkout')


@dataclass(frozen=True)
class LostTools(UndatedStandingRule):
    thread: ThreadIncarnation
    changes: tuple[str, ...]

    @classmethod
    def scan_observed(cls, comms: BusContext,
                      observed: Sequence[ObservedTeammate], frame: HeartbeatFrame) -> tuple[Self, ...]:
        found = []
        for unit in observed:
            thread = unit.source.thread
            changes = thread.lost_tools()
            if changes:
                found.append(cls(thread=thread.incarnation, changes=changes))
        return tuple(found)

    def line(self) -> str:
        return (f"RESTORE {self.thread.name} lost tools: {'; '.join(self.changes)}."
                " who took them, and why? -> restore its required tools")


@dataclass(frozen=True)
class HolderBranch:
    """A holder's branch difference; two of them may write the same files in parallel."""

    todo: Todo
    holder: ThreadIncarnation
    difference: BranchDifference

    @staticmethod
    def touching[Branch: HolderBranch](
        branches: Sequence[Branch],
    ) -> Iterator[tuple[Branch, Branch]]:
        """Each pair of branches writing a common file of one repository, once. Indexing by
        (repository, file) selects them; any other pair cannot conflict, and a pair on one
        branch or under one holder that does conflict is still a conflict to resolve."""
        sharing: dict[tuple[RepositoryName, str], list[int]] = {}
        for position, branch in enumerate(branches):
            for path in branch.difference.files:
                sharing.setdefault((branch.difference.repository, path), []).append(position)
        pairs = dict.fromkeys(pair for group in sharing.values() for pair in combinations(group, 2))
        return ((branches[left], branches[right]) for left, right in pairs)


@dataclass(frozen=True)
class PreparedBranch(HolderBranch):
    """One held order's captured branch difference, before the cut, in its repository."""

    repository: Path


@dataclass(frozen=True)
class HeldBranch(HolderBranch):
    """One order still writing source, joined to its own allocated checkout. Only the branch
    difference and publication are captured from that worktree before observation; its unit
    may retire it mid-frame. Later PR comparisons use the order's repository, which outlives
    the worktree, never its possibly different local branch/upstream configuration."""

    worktree: Path
    repository: PresentCheckout = field(compare=False, repr=False)
    source: TeammateEvidence = field(compare=False, repr=False)
    queued: bool = field(compare=False)

    @property
    def problem(self) -> str:
        return self.todo.id


@dataclass(frozen=True)
class HolderLine(StandingRule, declared_name=None):
    """A rule about one holder's order: a recorded action reaching the holder disposes its line."""

    holder: ThreadIncarnation

    def subjects(self) -> tuple[HeartbeatSubject, ...]:
        return (TeammateSubject(self.holder),)


@dataclass(frozen=True)
class HolderProblemLine(HolderLine, declared_name=None):
    """A rule about the board problem a holder is working."""

    problem: str


@dataclass(frozen=True)
class HeldOrderLine(HolderProblemLine, declared_name=None):
    """A rule about the order a holder holds for its problem."""

    order: OrderId


@dataclass(frozen=True)
class HeadRule(StandingRule, declared_name=None):
    """A rule about one pull request head: the head a line names and a verdict answers."""

    request: PullRequestHead


class HeadLine(SubjectsStandingRule, HeadRule, declared_name=None):
    """A rule about one pull request head: a verdict recorded on that head disposes its line."""


class HeldBranchRule(HolderProblemLine, UndatedFamilyScan, declared_name=None):
    """Branch rules share the heartbeat's existing progress frame and one scan."""

    @classmethod
    def prepare(cls, comms: BusContext, holds: HeldOrders,
                pulls: ProgressRead, *, snapshot: RegistrySnapshot | None = None) -> None:
        storage = comms.registry.storage_rule
        prepared: list[PreparedBranch] = []
        for held in holds.live:
            todo = held.todo
            directory = todo.order.checked().check.directory
            try:
                reader = pulls.checkout(directory).branches
                for pull in pulls.open_for(todo):
                    pull.prepare_comparison(reader)
                path = storage.order_checkout(storage.roots_of(held.holder), todo.id)
                if path.is_dir():
                    pulls.checkout(path).branches.prepare_upstreams()
                    prepared.append(PreparedBranch(
                        todo=todo, holder=held.holder.incarnation,
                        difference=pulls.branch_difference(path),
                        repository=pulls.checkout(directory).path))
            except (OSError, GitCommandError,
                    WorkBranchError, TimeoutExpired) as error:
                pulls.unread((todo,), error)
        for member in cls.members_with(cls):
            member.prepare_captured(tuple(prepared), pulls)

    @classmethod
    def prepare_captured(cls, prepared: tuple[PreparedBranch, ...], pulls: ProgressRead) -> None:
        """A member that needs more than each branch's own difference reads it here, before
        the cut; its scan consumes only what this captured."""

    @classmethod
    def scan_observed(cls, comms: BusContext,
                      observed: Sequence[ObservedTeammate], frame: HeartbeatFrame) -> tuple[Self, ...]:
        storage = comms.registry.storage_rule
        captured = frame.pulls.captured_branch_paths
        branches = []
        for state in observed:
            merges = state.source.merges()
            writing = frozenset(todo.id for todo in state.source.todos
                                if todo.order.writes_source(todo, merges))
            for unit in state.readable_units():
                for held in frame.live:
                    todo = held.todo
                    if held.holder.incarnation == unit and todo.id in writing:
                        path = storage.order_checkout(storage.roots_of(held.holder), todo.id)
                        if path.resolve() in captured:
                            branches.append(HeldBranch(
                                todo, unit, frame.pulls.require_branch_difference(path), path,
                                frame.pulls.checkout(todo.order.checked().check.directory),
                                state.source,
                                any(request.queued for request in frame.pulls.open_for(todo)),
                            ))
        ordered = tuple(sorted(branches, key=lambda held: (
            held.difference.repository.to_wire(), held.difference.branch,
            held.holder.require_recorded().lookup, held.problem,
        )))
        return tuple(rule for member in cls.members_with(cls) for rule in member.derive(ordered))

    @classmethod
    @abstractmethod
    def derive(cls, branches: tuple[HeldBranch, ...]) -> tuple[Self, ...]: ...


@dataclass(frozen=True)
class RepositoryBranchRule(RepositoryBranch, HeldBranchRule, declared_name=None):
    """A rule about one named branch of a held order's repository."""


@dataclass(frozen=True)
class HeldOrderBranchRule(HeldOrderLine, HeldBranchRule, declared_name=None):
    """A branch rule that names the held order it is about."""


@dataclass(frozen=True)
class BranchBehindMain(CoreActsStandingRule, RepositoryBranchRule):
    """Outstanding branch changes need a new base when main passes them. Core tells
    the holder directly; an empty historical checkout owes no new publication."""

    behind: int = field(compare=False)

    def enforce(self, comms: BusContext) -> None:
        # Retain the registry's alias/birth decision through publication. A departed
        # holder belongs to HolderGone, never to a new participant reusing its name.
        # The notice is sent after the snapshot's shared lock is released.
        with comms.registry.store.current_snapshot() as cut:
            names = tuple(holder.name
                          for holder in cut.snapshot.threads_for(self.holder.require_recorded())
                          if cut.snapshot.status(holder.name).publish_heartbeat(
                              lambda: True, False))
        for name in names:
            OrderNotice().publish(comms.messaging, ThreadTarget(name), (
                f"{self.branch} is {self.behind} commits behind main. Rebase your branch"
                " onto origin/main now, retain main's moves and deletions, resolve every"
                " conflict yourself, push with --force-with-lease, and keep working; a"
                " stale tree turns your next push into everyone's conflict."))

    @classmethod
    def derive(cls, branches: tuple[HeldBranch, ...]) -> tuple[Self, ...]:
        return tuple(cls(problem=held.problem, holder=held.holder,
                         repository=held.difference.repository,
                         branch=held.difference.branch, behind=held.difference.behind)
                     for held in branches if held.difference.needs_rebase and not held.queued)

    def line(self) -> str:
        return (f"REBASE {self.repository.to_wire()}:{self.branch} ({self.holder.name} {self.problem}) is"
                f" {self.behind} commits behind main. building on a stale tree"
                " for fun? -> rebase your branch onto origin/main")


@dataclass(frozen=True)
class BranchGrowth(RepositoryBranchRule):
    """A held branch's source growth needs an explanation in its verdict."""

    growth: SourceGrowth = field(compare=False)

    @classmethod
    def derive(cls, branches: tuple[HeldBranch, ...]) -> tuple[Self, ...]:
        return tuple(
            cls(problem=held.problem, holder=held.holder,
                repository=held.difference.repository,
                branch=held.difference.branch, growth=held.difference.growth)
            for held in branches if held.difference.growth.exceeds
        )

    def line(self) -> str:
        return (
            f"SHRINK {self.repository.to_wire()}:{self.branch} ({self.holder.name} {self.problem}) grows"
            f" src by {self.growth.total} code lines, limit {self.growth.limit}. is all of it"
            " necessary, or is it slop? -> the verdict states why the growth is necessary, or the"
            " slop is deleted"
        )


@dataclass(frozen=True)
class UnparsedBranch(RepositoryBranchRule):
    """A held branch pushed src that Python cannot parse; its growth cannot be counted."""

    unparsed: tuple[UnparsedSource, ...] = field(compare=False)

    @classmethod
    def derive(cls, branches: tuple[HeldBranch, ...]) -> tuple[Self, ...]:
        return tuple(
            cls(problem=held.problem, holder=held.holder,
                repository=held.difference.repository,
                branch=held.difference.branch, unparsed=held.difference.growth.unparsed)
            for held in branches if held.difference.growth.unparsed
        )

    def line(self) -> str:
        return (
            f"UNPARSED {self.repository.to_wire()}:{self.branch} ({self.holder.name} {self.problem})"
            f" pushed src that does not parse: {', '.join(u.listing() for u in self.unparsed)}."
            " conflict markers pushed? -> fix the file and push"
        )


@dataclass(frozen=True)
class ConflictingBranches(RepositoryBranchRule):
    """Two held branches that Git cannot merge: one row per pair, only for a real conflict.

    Two branches touching the same file is ordinary parallel work; the row exists only
    when ``git merge-tree`` of their heads conflicts, and merging one into the other clears
    it, so no row asks a question nothing can answer."""

    other_problem: str
    other_holder: ThreadIncarnation
    other_branch: str
    paths: tuple[str, ...] = field(compare=False)

    @classmethod
    def prepare_captured(cls, prepared: tuple[PreparedBranch, ...], pulls: ProgressRead) -> None:
        for first, second in HolderBranch.touching(prepared):
            pulls.branch_conflicts(first.repository, first.difference.head, second.difference.head)

    @classmethod
    def derive(cls, branches: tuple[HeldBranch, ...]) -> tuple[Self, ...]:
        return tuple(
            cls(problem=first.problem, holder=first.holder, branch=first.difference.branch,
                other_problem=second.problem, other_holder=second.holder,
                other_branch=second.difference.branch, repository=first.difference.repository,
                paths=conflicts)
            for first, second in HolderBranch.touching(branches)
            if (conflicts := first.source.frame.pulls.require_branch_conflicts(
                first.difference.head, second.difference.head))
        )

    def line(self) -> str:
        return (f"CONFLICT {self.holder.name} {self.problem} ({self.branch}) and"
                f" {self.other_holder.name} {self.other_problem} ({self.other_branch}) do not merge"
                f" in {self.repository.to_wire()}: {', '.join(self.paths)}. -> merge one into the"
                " other and resolve")


@dataclass(frozen=True)
class DatedStandingRule(StandingRule, declared_name=None):
    """A rule that says when its condition began: it is broken on the reads after that."""

    @abstractmethod
    def began(self) -> float: ...

    def broke_after(self, after: float) -> bool:
        return self.began() >= after


class SinceDatedStandingRule(DatedStandingRule, declared_name=None):
    """A dated standing rule whose start timestamp is stored in self.since."""

    def began(self) -> float:
        return self.since


@dataclass(frozen=True)
class OwedAnswer(IndependentStandingRule, FamilyScan, declared_name=None):
    """A question or delivery awaiting the teammate; each member owns what clears it
    and which actions it prevents while it waits."""

    message: Message

    def questions_for(self, unit: ThreadIncarnation) -> tuple[Message, ...]:
        """Only a unit's question belongs on that unit's observation."""
        return ()

    def subjects(self) -> tuple[HeartbeatSubject, ...]:
        return (AnswerSubject(self.message.message_id),)

    @property
    def cited(self) -> str:
        """The owed message as the heartbeat and the gate name it."""
        return f"{self.message.seq}:{self.message.message_id}"

    @classmethod
    @abstractmethod
    def read_open(cls, source: BusReader, snapshot: RegistrySnapshot,
                  held: Mapping[ThreadIncarnation, Sequence[Todo]], debtors: tuple[Thread, ...],
                  requests: Mapping[ThreadIncarnation, Sequence[OwnerRequest]]) -> tuple[Self, ...]:
        """This member's debts for the selected actors on one bus cut."""

    @abstractmethod
    def clearing_action(self) -> str:
        """The action that clears this member's debt, printed by the refusing verb."""

    def due(self, now: float) -> bool:
        return True

    def source_valid_until(self) -> float:
        """Exclusive clock boundary where this opened answer needs its source read again.

        Most answer sources change only with their stored revision.  A member whose source
        membership also changes with time exposes that semantic boundary itself; the retained
        family cut must not reproduce subtype knowledge to keep the read correct.
        """
        return math.inf

    @classmethod
    def violations(cls, comms: BusContext, *,
                   snapshot: RegistrySnapshot | None = None) -> tuple[Self, ...]:
        """Every live teammate's due debts, with shared team debts read once."""
        now = time.time()
        snapshot = snapshot if snapshot is not None else comms.registry.snapshot()
        owners = tuple(teammate.incarnation for teammate in
                       TeamService.teammates(snapshot, comms.goals))
        return tuple(rule for rule in cls.read_scan(
            comms, owners, HeldOrders.of(comms.goals.todos, snapshot),
        )
                     if rule.due(now))

    @classmethod
    def scan_observed(cls, comms: BusContext,
                      observed: Sequence[ObservedTeammate], frame: HeartbeatFrame) -> tuple[Self, ...]:
        now = time.time()
        return tuple(rule for rule in frame.answers if isinstance(rule, cls) and rule.due(now))

    @classmethod
    def opened(cls, comms: BusContext, owner: ThreadIncarnation) -> tuple[Self, ...]:
        return cls.read_scan(comms, (owner,), comms.goals.held_orders())

    @classmethod
    def read_scan(cls, comms: TeamBusContext, owners: tuple[ThreadIncarnation, ...],
                  scan: HeldOrders) -> tuple[Self, ...]:
        owners = tuple(dict.fromkeys(owners))
        if not owners:
            return ()
        # Every actor and private transcript read belongs to this registry/privacy cut.
        cut = comms.registry.store.snapshot_with_authority()
        snapshot = cut.snapshot
        threads = tuple(snapshot.require(owner.name) for owner in owners)
        for owner, thread in zip(owners, threads):
            if thread.incarnation != owner:
                raise RelationViolationError(
                    f"Answer owner {owner.name} changed incarnation; read the current owner before retrying")
        by_actor = comms.goals.todos.open_requests_by(tuple(thread.acting_identity for thread in threads))
        # Maintaining another owner's work does not make its private directives ours.
        requests = {thread.incarnation: by_actor[thread.acting_identity] for thread in threads}
        with comms.bus.bus.reading() as source:
            opened = tuple(rule for member in cls.members_with(cls)
                           for rule in member.read_open(
                               source, snapshot, scan.holders, threads, requests))
        readers = {thread.incarnation: thread for thread in threads}
        questions: dict[ThreadIncarnation, dict[MessageReference, None]] = {}
        for rule in opened:
            for answerer in rule.session_readers():
                references = questions.setdefault(answerer, {})
                references.update(dict.fromkeys(rule.session_questions()))
        answered = {
            answerer: InputAnswerRead(comms.root, readers[answerer], tuple(references), cut.privacy).read()
            for answerer, references in questions.items()
        }
        return tuple(rule for rule in opened if rule.undecided(comms.goals.todos)
                     and not rule.answered_in_session(answered))

    def session_questions(self) -> tuple[MessageReference, ...]:
        """Ordinary owed answers still require their existing bus answer relation."""
        return ()

    def session_readers(self) -> tuple[ThreadIncarnation, ...]:
        """Ordinary bus debts need no private transcript reader."""
        return ()

    def answered_in_session(
        self, answered: Mapping[ThreadIncarnation, frozenset[MessageReference]],
    ) -> bool:
        """Only this debt's actual reader can supply its private answer evidence."""
        questions = self.session_questions()
        return bool(questions) and any(
            all(question in answered[reader] for question in questions)
            for reader in self.session_readers()
        )

    def answered_by(self, named: tuple[Message, ...]) -> bool:
        """Whether an action naming these open messages answers this one."""
        return any(message.message_id == self.message.message_id for message in named)

    def blocks(self, reached: frozenset[str], action: ClearingVerb,
               answered: tuple[OwedAnswer, ...]) -> bool:
        """An owed message refuses only an action that answers nothing: an answer to any open
        message is progress and is never refused, so the others it leaves owed only warn."""
        return not answered

    def answered_in(self) -> tuple[str, ...]:
        """The threads a reply must reach to answer this debt by naming it; none when a reply
        cannot clear it."""
        return ()

    def asked_by(self, reached: frozenset[str]) -> bool:
        """Whether one of these threads asked it, so a reply reaching them answers it unnamed."""
        return False

    def misaddressed(self, named: tuple[Message, ...], reached: frozenset[str]) -> str:
        """Why naming this debt in an action that reaches only these threads would record an
        answer its asker never receives; empty when it would not."""
        return ""


@dataclass(frozen=True)
class TeamInputs(HeldOrders):
    """The live hold cut and acquired inputs that observation must not reopen."""

    pulls: ProgressRead
    plan: PlanReading
    open_orders: tuple[Todo, ...]
    snapshot: RegistrySnapshot = field(compare=False, repr=False)
    edit_count_readings: OrderEditCountReadings = field(compare=False, repr=False)

    @classmethod
    def prepare(cls, comms: BusContext, project: RegisteredTeamProject, pulls: ProgressRead,
                plans: PlanReadings, edit_count_readings: OrderEditCountReadings, *,
                snapshot: RegistrySnapshot | None = None) -> Self:
        snapshot = snapshot if snapshot is not None else comms.registry.snapshot()
        open_orders = comms.goals.todos.board()
        holds = HeldOrders.from_open_orders(open_orders, snapshot)
        pulls.register(holds.todos)
        repositories = project.repository_names()
        pulls.read_open(repositories)
        repository = Repo.declaring(project.repos, PlanPhase.__module__)
        plan = plans.prepare_reading(
            repository,
            comms.goals.todos.board_history(),
            tuple(phase.phase_evidence() for phase in PlanPhase.members_with(PlanPhase)),
            history=pulls.checkout(repository.checkout).branches.history,
        )
        StandingRule.prepare_all(comms, holds, pulls, snapshot=snapshot)
        return cls(
            holds.live, holds.orphaned, pulls, plan, open_orders, snapshot,
            edit_count_readings,
        )


@dataclass(frozen=True)
class HeartbeatFrame(TeamInputs):
    """One beat's observed answers, sharing its already prepared hold/forge/plan inputs."""

    answers: tuple[OwedAnswer, ...]
    closed: ClosedHeadReading
    head_reviews: Mapping[PullRequestHead, tuple[HeadReviewRecord, ...]]
    workplaces: Mapping[ThreadIncarnation, EditWorkplaces]
    review_timers: tuple[tuple[Todo, RecordedEventTime], ...]
    requests: tuple[RequestWithOrders, ...] = field(default=(), kw_only=True)
    recent: ClassVar[LastTurns] = LastTurns(2)

    @cached_property
    def _turns(self) -> dict[ThreadIncarnation, tuple[TurnDigest, ...]]:
        return {}

    @cached_property
    def _edit_counts(self) -> dict[str, int]:
        return {}

    def turns_for(self, comms: BusContext, thread: Thread) -> tuple[TurnDigest, ...]:
        """Read only the recent window; order edits have their own bounded source queries."""
        identity = thread.incarnation
        if identity not in self._turns:
            self._turns[identity] = TurnDigestRead(
                comms.root, thread, self.recent).read().turns
        return self._turns[identity]

    def recent_turns(self, comms: BusContext, thread: Thread) -> tuple[TurnDigest, ...]:
        return self.recent.take(self.turns_for(comms, thread))

    def edit_counts(self, comms: BusContext) -> Mapping[str, int]:
        """Count through each source's own query; retain the answer within this frame."""
        reads = tuple(OrderEditCountRead.judgeable(
                comms.root,
                self.live,
                self.pulls.progress(
                    self.todos, comms.registry, snapshot=self.snapshot,
                ),
                self.workplaces))
        self._edit_counts.update(self.edit_count_readings.read_all(
            read for read in reads if read.todo.id not in self._edit_counts
        ))
        for todo in self.todos:
            self._edit_counts.setdefault(todo.id, 0)
        return self._edit_counts

    @classmethod
    def capture(
        cls,
        comms: BusContext,
        inputs: TeamInputs,
        plans: PlanReadings,
        *,
        answers: tuple[OwedAnswer, ...] | None = None,
        snapshot: RegistrySnapshot | None = None,
    ) -> Self:
        """One team board: every teammate's owed answers, never one lead's."""
        snapshot = snapshot if snapshot is not None else inputs.snapshot
        project = snapshot.team_project.require()
        todo_store = comms.goals.todos
        with todo_store.snapshot() as db:
            closed = StoredClosedHead.current(db, project.repository_names())
            reviews = StoredHeadReview.head_reviews_among(
                db, (head.request for head in closed.lost))
        plan = plans.observe_reading(inputs.plan,
            tuple(phase.phase_evidence() for phase in PlanPhase.members_with(PlanPhase)))
        return cls(
            live=inputs.live,
            orphaned=inputs.orphaned,
            pulls=inputs.pulls,
            plan=plan,
            open_orders=inputs.open_orders,
            requests=RequestWithOrders.board(todo_store),
            snapshot=snapshot,
            edit_count_readings=inputs.edit_count_readings,
            answers=answers if answers is not None else tuple({
                answer.observation_key(): answer
                for answer in OwedAnswer.read_scan(comms, tuple(
                    teammate.incarnation
                    for teammate in TeamService.teammates(snapshot, comms.goals)
                ), inputs)
            }.values()),
            closed=closed,
            head_reviews=reviews,
            workplaces=EditWorkplaces.capture(
                comms.goals, snapshot, inputs.holders, inputs.pulls,
            ),
            review_timers=TodoStore.timers_up_in(
                inputs.todos,
                time.time(),
                inputs.pulls.progress(
                    inputs.todos, comms.registry, snapshot=snapshot,
                ),
            ),
        )


@dataclass(frozen=True)
class ReasonedStandingRule(StandingRule, declared_name=None):
    """A rule broken at most once, saying why in its declared line."""

    why: str = field(compare=False)
    text: ClassVar[str]

    @classmethod
    @abstractmethod
    def reason(cls, comms: BusContext, frame: HeartbeatFrame) -> str | None: ...

    @classmethod
    def found(cls, why: str, comms: BusContext,
              observed: Sequence[ObservedTeammate], frame: HeartbeatFrame) -> Self:
        return cls(why=why)

    @classmethod
    def scan_observed(cls, comms: BusContext,
                      observed: Sequence[ObservedTeammate], frame: HeartbeatFrame) -> tuple[Self, ...]:
        why = cls.reason(comms, frame)
        return (cls.found(why, comms, observed, frame),) if why else ()

    def line(self) -> str:
        return self.text.format(why=self.why)


@dataclass(frozen=True)
class HeldOrderDue(HeldOrderLine, DatedStandingRule, declared_name=None):
    """Each held order supplies one dated condition; the rule owns its wording."""

    since: EventTime

    @classmethod
    def scan_observed(cls, comms: BusContext,
                      observed: Sequence[ObservedTeammate], frame: HeartbeatFrame) -> tuple[Self, ...]:
        """Conditions read the frame's own progress facts, never a second forge read."""
        return tuple(cls(problem=todo.id, holder=todo.held().owner_identity,
                         order=todo.order.checked().id, since=due)
                     for todo, due in cls.conditions(comms, frame))

    @classmethod
    @abstractmethod
    def conditions(
        cls, comms: BusContext, frame: HeartbeatFrame,
    ) -> Iterable[tuple[Todo, EventTime]]: ...

    def began(self) -> float:
        return self.since.recorded_at("An order alarm")


class HeadReviewRule(HeadRule, declared_name=None):
    """A head verdict can answer this rule's review request."""

    @staticmethod
    def decided(store: TodoStore, request: PullRequestHead) -> bool:
        """A recorded verdict on exactly this head answers it; a reviewing mark still owes one."""
        return any(review.verdict.decides() for review in StoredHeadReview.head_reviews(store, request))

    def undecided(self, store: TodoStore) -> bool:
        return not self.decided(store, self.request)

    def review_allowed(self, verb: type[ClearingVerb]) -> bool:
        return verb.source_review_hint()


@dataclass(frozen=True)
class HeadReviewCommands(HeadReviewRule, declared_name=None):
    """A review head supplies the common arguments accepted by the judge."""

    def command_values(self) -> Mapping[str, str]:
        return {"repo": self.request.repo.to_wire(), "pr": str(self.request.pr),
                "head": self.request.head}


@dataclass(frozen=True)
class OrderHeadReviewCommands(HeadReviewCommands, declared_name=None):
    """A linked review carries exactly the order whose verdict permissions it prints."""

    todo: Todo = field(kw_only=True, compare=False)

    def review_allowed(self, verb: type[ClearingVerb]) -> bool:
        return (super().review_allowed(verb)
                and verb.review_allowed(self.todo.order.checked().review_verdicts()))

    def command_values(self) -> Mapping[str, str]:
        return {**super().command_values(), "problem": self.todo.id}


class ReviewTimerUp(HeldOrderDue, FamilyScan):
    """The timer owns the request and wake; the unit's ReviewDue row owns its display."""

    @classmethod
    def alarm_pings[P](cls, ping: P) -> tuple[P, ...]:
        return ()

    @classmethod
    def conditions(cls, comms: BusContext, frame: HeartbeatFrame) -> Iterable[tuple[Todo, EventTime]]:
        return frame.review_timers

    @classmethod
    def scan_observed(cls, comms: BusContext,
                      observed: Sequence[ObservedTeammate], frame: HeartbeatFrame) -> tuple[ReviewTimerUp, ...]:
        rules: list[ReviewTimerUp] = []
        for todo, due in cls.conditions(comms, frame):
            for request in frame.pulls.open_for(todo)[:1]:
                head = PullRequestHead(todo.repo, request.number, request.head)
                if todo.order.holds_head(head):
                    rules.append(HeadReviewTimerUp(
                        problem=todo.id, holder=todo.held().owner_identity,
                        order=todo.order.checked().id, since=due, request=head, todo=todo))
                    break
            else:
                rules.append(ReviewTimerUp(problem=todo.id, holder=todo.held().owner_identity,
                                          order=todo.order.checked().id, since=due))
        return tuple(rules)

    def line(self) -> str:
        return (f"READ {self.holder.name}'s timer on {self.problem} is up ({self.since.clock()}, order"
                f" {self.order}). what did it actually do? -> read its diff and judge it")


@dataclass(frozen=True)
class HeadReviewTimerUp(OrderHeadReviewCommands, ReviewTimerUp):
    """A timer with a current PR head offers only that order's accepted verdicts."""


class DueAtDatedStandingRule(DatedStandingRule, declared_name=None):
    """A dated standing rule whose start timestamp is stored in self.due_at."""

    def began(self) -> float:
        return self.due_at


@dataclass(frozen=True)
class DeliveredHeadReview(HeldOrderLine, DueAtDatedStandingRule):
    """A recorded delivery waits on a review of its current ready PR head."""

    repo: RepositoryName
    pr: int
    head: str
    due_at: float
    minutes: ClassVar[float] = 5

    @classmethod
    def for_head(
        cls, problem: str, holder: ThreadIncarnation, order: OrderId, claim: OrderClaim,
        request: PullRequest, now: float,
    ) -> tuple[Self, ...]:
        due_at = claim.message.timestamp + cls.minutes * 60
        return tuple(cls(problem=problem, holder=holder, order=order,
                         repo=claim.pull_request.repo, pr=request.number,
                         head=request.head, due_at=due)
                     for due in request.head_review_due(now, due_at))

    @classmethod
    def scan_observed(
        cls, comms: BusContext, observed: Sequence[ObservedTeammate], frame: HeartbeatFrame,
    ) -> tuple[Self, ...]:
        now = time.time()
        return tuple(
            rule
            for todo in frame.todos
            for claim, request in frame.pulls.claimed_heads(todo)
            for rule in cls.for_head(
                todo.id, todo.held().owner_identity, todo.order.checked().id,
                claim, request, now,
            )
        )

    def subjects(self) -> tuple[HeartbeatSubject, ...]:
        return (*super().subjects(), HeadSubject(PullRequestHead(self.repo, self.pr, self.head)))

    def line(self) -> str:
        return (f"JUDGE {self.holder.name} delivered {self.repo.to_wire()}#{self.pr} {self.head[:9]}"
                f" ({self.problem}, order {self.order}). you read it yet?"
                f" -> judge ok/back --pr {self.pr} --head {self.head}")


@dataclass(frozen=True)
class UnreviewedHead(
    HeadLine,
    HeadReviewCommands,
    DueAtDatedStandingRule,
    declared_name=None,
):
    """One ready head waiting too long for a decision; a reviewing mark is not one."""
    due_at: float
    seconds: ClassVar[int] = 10 * 60

    @classmethod
    def scan_observed(cls, comms: BusContext,
                      observed: Sequence[ObservedTeammate], frame: HeartbeatFrame) -> tuple[Self, ...]:
        return cls.scan_reviews(
            comms.goals, frame.pulls,
            open_orders=frame.open_orders, snapshot=frame.snapshot,
        )

    @classmethod
    def scan_reviews(cls, goals: Goals, pulls: ProgressRead, *,
                     open_orders: Sequence[Todo] | None = None,
                     snapshot: RegistrySnapshot | None = None) -> tuple[Self, ...]:
        now = time.time()
        snapshot = snapshot if snapshot is not None else goals.registry.snapshot()
        todos = goals.todos.board() if open_orders is None else open_orders
        return tuple(
            rule
            for repo in snapshot.team_project.repository_names()
            for row in pulls.open(repo)
            for due in row.review_due(now, cls.seconds)
            for request in (PullRequestHead(repo, row.number, row.head),)
            if not cls.decided(goals.todos, request)
            for rule in cls.for_head(request, due, todos)
        )

    @classmethod
    @abstractmethod
    def for_head(cls, request: PullRequestHead, due: float, todos: Sequence[Todo]) -> tuple[Self, ...]:
        return (cls(request=request, due_at=due),)

    def line(self) -> str:
        return (f"JUDGE {self.request.repo.to_wire()}#{self.request.pr} {self.request.head[:9]} is sitting"
                f" there unjudged. you read it yet?")


@dataclass(frozen=True)
class LinkedUnreviewedHead(OrderHeadReviewCommands, UnreviewedHead):
    """An overdue linked head remains visible without preventing unrelated recovery work."""

    @classmethod
    def for_head(cls, request: PullRequestHead, due: float, todos: Sequence[Todo]) -> tuple[Self, ...]:
        return tuple(cls(request=request, due_at=due, todo=todo)
                     for todo in HeadReviewOrder.holding(todos, request))


@dataclass(frozen=True)
class OrderlessUnreviewedHead(UnreviewedHead):
    """A head no held order links: a board line that refuses nobody's orders."""

    @classmethod
    def scan_pulls(cls, goals: Goals, pulls: ProgressRead, *,
                   open_orders: Sequence[Todo] | None = None,
                   snapshot: RegistrySnapshot | None = None) -> tuple[Self, ...]:
        if not AgentSettings.at(goals.root).team_board_for().flag_unordered_prs:
            return ()
        return super().scan_pulls(goals, pulls, open_orders=open_orders, snapshot=snapshot)

    @classmethod
    def for_head(cls, request: PullRequestHead, due: float, todos: Sequence[Todo]) -> tuple[Self, ...]:
        return () if HeadReviewOrder.holding(todos, request) else super().for_head(request, due, todos)


@dataclass(frozen=True)
class StuckMerge(HeadLine, DatedStandingRule):
    """An armed head GitHub will not merge: approved, queued and going nowhere. One line per
    head, naming every block on it."""
    blocks: tuple[MergeBlock, ...] = field(compare=False)
    holders: tuple[ThreadIncarnation, ...] = field(default=(), compare=False)

    @classmethod
    def scan_observed(cls, comms: BusContext,
                      observed: Sequence[ObservedTeammate], frame: HeartbeatFrame) -> tuple[Self, ...]:
        return cls.scan_pulls(comms.goals, frame.pulls, snapshot=frame.snapshot)

    @classmethod
    def scan_pulls(cls, goals: Goals, pulls: ProgressRead, *,
                   snapshot: RegistrySnapshot | None = None) -> tuple[Self, ...]:
        snapshot = snapshot if snapshot is not None else goals.registry.snapshot()
        return tuple(
            cls(request=PullRequestHead(repo, row.number, row.head), blocks=blocks,
                holders=tuple(dict.fromkeys((
                    *(held.owner_identity
                      for todo in pulls.linked(repo).get(row.number, ())
                      for held in todo.current_holder.current_assignments()),
                    *pulls.working_on(goals, repo, row)))))
            for repo in snapshot.team_project.repository_names()
            for row in pulls.open(repo)
            for blocks in (row.stuck(),) if blocks
        )

    def began(self) -> float:
        return min(block.since for block in self.blocks)

    def line(self) -> str:
        return (f"UNSTICK {self.request.repo.to_wire()}#{self.request.pr} {self.request.head[:9]} has"
                f" auto-merge armed but {'; '.join(block.what() for block in self.blocks)}. who's fixing it?"
                f" -> {'; '.join(block.remedy() for block in self.blocks)}"
                + (f" at {', '.join(holder.name for holder in self.holders)}" if self.holders else ""))


@dataclass(frozen=True)
class IdlePullRequest(HeadLine, DatedStandingRule):
    """An open head, draft or ready, going nowhere outside the merge queue: unmoved for the
    idle window, or blocked by a conflict or a red required check. Armed heads are
    StuckMerge's; every other open request linked to one of this teammate's orders is a
    board item. Another teammate's requests share the repositories, never this board; a
    request no open order links is OrderlessPullRequest's."""
    holders: tuple[ThreadIncarnation, ...] = field(compare=False)
    blocks: tuple[MergeBlock, ...] = field(compare=False)
    moved: float = field(compare=False)
    seconds: ClassVar[int] = 30 * 60
    tag: ClassVar[str] = "IDLE"
    unheld: ClassVar[str] = "no live holder"
    unowned: ClassVar[str] = "land or supersede it"

    @classmethod
    def scan_observed(cls, comms: BusContext,
                      observed: Sequence[ObservedTeammate], frame: HeartbeatFrame) -> tuple[Self, ...]:
        return cls.scan_pulls(
            comms.goals, frame.pulls, frame.todos, frame.open_orders,
            snapshot=frame.snapshot,
        )

    @classmethod
    def _scan_unarmed(cls, pulls: ProgressRead, repos: Iterable[RepositoryName],
                      build: Callable[[RepositoryName, ListedPullRequest], Self | None]) -> tuple[Self, ...]:
        now = time.time()
        return tuple(
            rule for repo in repos for row in pulls.open(repo)
            if not row.armed_times and (rule := build(repo, row)) is not None and rule.began() <= now
        )

    @classmethod
    def scan_pulls(cls, goals: Goals, pulls: ProgressRead,
                   held: Sequence[Todo], ordered: Sequence[Todo], *,
                   snapshot: RegistrySnapshot | None = None) -> tuple[Self, ...]:
        """Holders are the live holds whose orders link the request, as the HUD cards read;
        the teammate's orders' links own which requests are its fleet's."""
        snapshot = snapshot if snapshot is not None else goals.registry.snapshot()
        repos = snapshot.team_project.repository_names()
        linked = {repo: pulls.linked_among(ordered, repo) for repo in repos}
        holders: dict[tuple[RepositoryName, int], tuple[ThreadIncarnation, ...]] = {}
        for todo in held:
            for request in pulls.open_for(todo):
                key = (todo.repo, request.number)
                holders[key] = (*holders.get(key, ()), todo.held().owner_identity)
        return cls._scan_unarmed(pulls, repos, lambda repo, row: (
            cls._from_pull(repo, row, holders.get((repo, row.number), ()))
            if row.number in linked[repo] else None
        ))

    @classmethod
    def _from_pull(cls, repo: RepositoryName, row: ListedPullRequest,
                   holders: tuple[ThreadIncarnation, ...], **extra) -> Self:
        return cls(request=PullRequestHead(repo, row.number, row.head),
                   holders=holders, blocks=row.merge_blocks, moved=row.reviewable_at, **extra)

    def began(self) -> float:
        return min((*(block.since for block in self.blocks), self.moved + self.seconds))

    def subjects(self) -> tuple[HeartbeatSubject, ...]:
        """A verdict on the head or an order to its holder disposes of the line."""
        return (*super().subjects(), *(TeammateSubject(holder) for holder in self.holders))

    def unheld_actions(self, remedies: tuple[str, ...]) -> tuple[str, ...]:
        """With nobody holding the branch, its remedies say what to do; with none, the default."""
        return remedies or (self.unowned,)

    def _head_prefix(self) -> str:
        held = ", ".join(holder.name for holder in self.holders) or self.unheld
        return f"{self.tag} {self.request.repo.to_wire()}#{self.request.pr} {self.request.head[:9]} ({held}):"

    def line(self) -> str:
        why = "; ".join(block.what() for block in self.blocks) or "head unmoved"
        remedies = tuple(block.remedy() for block in self.blocks)
        actions = ((*remedies, *(f"order {holder.name}" for holder in self.holders))
                   if self.holders else self.unheld_actions(remedies))
        return (f"{self._head_prefix()} {why}, unchanged since {RecordedEventTime(self.moved).stamp()}."
                f" who owns it, or are we pretending it doesn't exist? -> {'; '.join(actions)}")


@dataclass(frozen=True)
class OrderlessPullRequest(IdlePullRequest):
    """An open head that no open order links, from any teammate: work done outside the order
    system, which no holder line would ever show. Its blocks and the threads working in a
    checkout of its branch go on the board, so a red required check reaches whoever is working
    on it. A head another teammate's orders link stays on that teammate's board, and an
    armed head is StuckMerge's."""

    tag: ClassVar[str] = "UNORDERED"
    unheld: ClassVar[str] = "no order, and no registered thread has its branch checked out"
    unowned: ClassVar[str] = "order its author or close it with a reason"

    def unheld_actions(self, remedies: tuple[str, ...]) -> tuple[str, ...]:
        """A remedy "at its owner" names no one here: work outside the orders that nobody
        holds needs its author ordered first."""
        return (self.unowned,)

    @classmethod
    def scan_observed(cls, comms: BusContext,
                      observed: Sequence[ObservedTeammate], frame: HeartbeatFrame) -> tuple[Self, ...]:
        return cls.scan_orderless(
            comms.goals, frame.pulls,
            open_orders=frame.open_orders, snapshot=frame.snapshot,
        )

    @classmethod
    def scan_orderless(cls, goals: Goals, pulls: ProgressRead, *,
                       open_orders: Sequence[Todo] | None = None,
                       snapshot: RegistrySnapshot | None = None) -> tuple[Self, ...]:
        if not AgentSettings.at(goals.root).team_board_for().flag_unordered_prs:
            return ()
        orders = goals.todos.board() if open_orders is None else open_orders
        snapshot = snapshot if snapshot is not None else goals.registry.snapshot()
        repos = snapshot.team_project.repository_names()
        linked = {repo: pulls.linked_among(orders, repo) for repo in repos}
        return cls._scan_unarmed(pulls, repos, lambda repo, row: (
            cls._from_pull(repo, row, pulls.working_on(goals, repo, row))
            if row.number not in linked[repo] else None
        ))


@dataclass(frozen=True)
class ChurningPullRequest(IdlePullRequest):
    """An open head whose required checks are red a day after the request opened, however
    often it moves. Each push restarts the idle window, so a request that keeps changing and
    never goes green looked busy forever (2026-11-03: Toad #1389 stayed red for four days and
    grew to 140 files while its holder pushed every hour, and no line named it)."""

    opened: float = field(compare=False, kw_only=True)
    seconds: ClassVar[int] = 24 * 60 * 60
    tag: ClassVar[str] = "CHURNING"
    unheld: ClassVar[str] = "nobody has its branch checked out"
    unowned: ClassVar[str] = "land what is green or split it"

    @classmethod
    def scan_observed(cls, comms: BusContext,
                      observed: Sequence[ObservedTeammate], frame: HeartbeatFrame) -> tuple[Self, ...]:
        return cls._scan_unarmed(
            frame.pulls, frame.snapshot.team_project.repository_names(),
            lambda repo, row: cls._from_pull(
                repo, row, frame.pulls.working_on(comms.goals, repo, row), opened=row.opened_at,
            ),
        )

    def began(self) -> float:
        return self.opened + self.seconds if any(block.red_description() for block in self.blocks) else math.inf

    def line(self) -> str:
        red = "; ".join(desc for block in self.blocks for desc in block.red_description())
        return (f"{self._head_prefix()} opened {RecordedEventTime(self.opened).stamp()} and still red: {red}."
                f" busy isn't landing. -> {self.unowned}")


@dataclass(frozen=True)
class HuntDue(ReasonedStandingRule, SinceDatedStandingRule, FamilyScan):
    """Its scan picks the located member when a hot file is known; the members share it."""

    since: float
    seconds: ClassVar[int] = 900

    @classmethod
    def hunted(cls, comms: BusContext) -> float:
        return max((hunt.at.recorded_at("A hunt") for hunt in comms.goals.todos.hunts()), default=0)

    @classmethod
    def reason(cls, comms: BusContext, frame: HeartbeatFrame) -> str | None:
        age = time.time() - cls.hunted(comms)
        return f"no hunt in the last {cls.seconds // 60} min" if age > cls.seconds else None

    @classmethod
    def found(cls, why: str, comms: BusContext,
              observed: Sequence[ObservedTeammate], frame: HeartbeatFrame) -> HuntDue:
        since = cls.hunted(comms) + cls.seconds
        readable = {unit for state in observed for unit in state.readable_units()}
        todos = tuple(todo for todo in frame.todos
                      if todo.held().owner_identity in readable)
        return next((LocatedHuntDue(why=why, since=since, where=path)
                     for path in cls.next_hunt(
                         comms, todos,
                         registered=frame.snapshot.team_project.unique_repositories())),
                    cls(why=why, since=since))

    @classmethod
    def next_hunt(cls, comms: BusContext, todos: Iterable[Todo], *,
                  registered: Iterable[Repo] = ()) -> tuple[str, ...]:
        """Least recently hunted hot file in the held orders' declared check repositories."""
        hunted: dict[str, float] = {}
        for hunt in comms.goals.todos.hunts():
            hunted[hunt.where.file] = max(hunted.get(hunt.where.file, 0),
                                          hunt.at.recorded_at("A hunt"))
        known = {
            repo.github: repo
            for repo in (registered or comms.registry.snapshot().team_project.unique_repositories())
        }
        repos: set[Repo] = set()
        for todo in todos:
            if todo.repo in known:
                repos.add(known[todo.repo])
                continue
            try:
                repos.add(todo.repository)
            except FailedGitCommand:
                continue
        candidates: list[str] = []
        for repo in repos:
            try:
                log = repo.git(repo.checkout, 'log', f'{repo.remote}/main', '--since=7.days',
                               '--name-only', '--format=', '--', repo.source)
            except FailedGitCommand:
                continue
            churn = Counter(str((repo.checkout / name).resolve())
                            for name in log.splitlines()
                            if name.endswith('.py') and (repo.checkout / name).is_file())
            candidates.extend(path for path, _ in churn.most_common(15))
        return tuple(sorted(set(candidates), key=lambda path: (hunted.get(path, 0), path)))[:1]

    def line(self) -> str:
        return ("HUNT nothing hot found in any held order's production source. so what's slow?"
                " -> hunt it and order the fix this wake")


@dataclass(frozen=True)
class LocatedHuntDue(HuntDue):
    """The hunt line naming its hot file, selected by HuntDue's scan rather than a second one."""

    where: str

    def line(self) -> str:
        return f"HUNT {self.where} is hot and nobody's on it. why? -> order the fix this wake"


@dataclass(frozen=True)
class DirectiveUnacted(OwnerFlaggedStandingRule, OwedAnswer, DatedStandingRule):
    """An owner directive recorded on an open request, past its deadline with no order since."""

    request: OwnerRequestId
    directive: RequestDirective
    answerer: ThreadIncarnation

    def session_questions(self) -> tuple[MessageReference, ...]:
        return (self.message.reference,)

    def session_readers(self) -> tuple[ThreadIncarnation, ...]:
        return (self.answerer,)

    def named_threads(self) -> tuple[ThreadIncarnation, ...]:
        return tuple(dict.fromkeys((*super().named_threads(), self.answerer)))

    @classmethod
    def read_open(cls, source: BusReader, snapshot: RegistrySnapshot,
                  held: Mapping[ThreadIncarnation, Sequence[Todo]], debtors: tuple[Thread, ...],
                  requests: Mapping[ThreadIncarnation, Sequence[OwnerRequest]]) -> tuple[Self, ...]:
        """Each private directive stays with its frozen recipient, not its request maintainer."""
        return tuple(
            cls(message=original, request=request.id, directive=directive,
                answerer=debtor.incarnation)
            for debtor in debtors
            for request in requests[debtor.incarnation]
            for directive, original in request.directive_messages(
                source, debtor.incarnation.require_recorded().lookup)
        )

    def answered_in(self) -> tuple[str, ...]:
        return (self.message.sender,)

    def clearing_action(self) -> str:
        return (f"Order its next step with --answers {self.message.message_id}, reply to "
                f"{self.message.sender} on the bus with it, or mark request {self.request.value} done.")

    def due(self, now: float) -> bool:
        return self.directive.deadline < now

    def began(self) -> float:
        return self.directive.deadline

    def line(self) -> str:
        return (
            f"ACT {self.answerer.name}'s owner directive {self.cited}"
            f" on request {self.request.value} was due"
            f" {self.directive.due_time}. didn't we already have a plan due then?"
            " -> order its next step or mark the request done"
        )


@dataclass(frozen=True)
class ServicePassFailing(
    FailingPass,
    IndependentStandingRule,
    SinceDatedStandingRule,
    FamilyScan,
):
    """A Core service watch whose newest pass failed; the connector's log reaches nobody."""

    watch: str
    error: str = field(compare=False)
    failed_at: float = field(compare=False)

    @classmethod
    def violations(cls, comms: BusContext, *,
                   snapshot: RegistrySnapshot | None = None) -> tuple[Self, ...]:
        return cls.from_passes(ServicePassStore.at(comms.root).read())

    @classmethod
    def from_passes(cls, passes: ServicePasses) -> tuple[Self, ...]:
        return tuple(cls(watch=watch, since=failed.since, error=failed.error,
                         failed_at=failed.failed_at)
                     for watch, failed in sorted(passes.failing.items()))

    def line(self) -> str:
        return self.failure_line(self.watch)


@dataclass(frozen=True)
class BoardDisagrees(UndatedStandingRule):
    """An open order reads as no commit despite its linked pull request having merged."""

    problem: str
    order: OrderId
    merge: str

    @classmethod
    def scan_observed(cls, comms: BusContext,
                      observed: Sequence[ObservedTeammate], frame: HeartbeatFrame) -> tuple[Self, ...]:
        progress = frame.pulls.progress(
            frame.todos, comms.registry, snapshot=frame.snapshot,
        )
        return tuple(
            cls(problem=todo.id, order=todo.order.checked().id, merge=merged.sha)
            for todo in frame.todos
            for merged in progress[todo.id].missing_merges(
                ProgressSource.of(
                    todo, comms.registry, frame.pulls, snapshot=frame.snapshot,
                ),
            )
        )

    def line(self) -> str:
        return (
            f"REPAIR the board reads no commit for {self.problem} order {self.order}, but its linked PR"
            f" merged as {self.merge[:9]}. why guess when git has the answer?"
            " -> repair the progress read this wake"
        )


@dataclass(frozen=True)
class HostMemoryHigh(UndatedIndependentStandingRule):
    """A shared control host which has exceeded its measured regression budget."""

    process: ProcessIdentity
    memory: ResidentMemory = field(compare=False)
    rule: StorageRule = field(compare=False)
    owners: int
    fleet_resident: int = field(compare=False)

    @classmethod
    def violations(cls, comms: BusContext, *,
                   snapshot: RegistrySnapshot | None = None) -> tuple[Self, ...]:
        try:
            runtime = RootRuntimeStore.at(comms.root).read()
        except FileNotFoundError:
            return ()  # A root which never launched a worker has no host memory.
        process = runtime.host.observed(comms.root)
        if not process.alive():
            return ()
        try:
            identity = process.require()
            memory = identity.memory(comms.registry.storage_rule.proc)
        except ProcessLookupError:
            return ()
        rule = comms.registry.storage_rule
        snapshot = snapshot if snapshot is not None else comms.registry.snapshot()
        owners = sum(thread.process_identity == identity
                     for thread in snapshot.threads.values())
        fleet = sum(row.resident for row in ResidentMemory.tree(identity, rule.proc).values())
        exceeded = rule.host_memory_exceeded(memory) or fleet > rule.team_memory_budget(owners)
        return (cls(identity, memory, rule, owners, fleet),) if exceeded else ()

    def line(self) -> str:
        return (
            f"RAM shared Python host {self.process.pid} exceeds its "
            f"{self.rule.host_memory_bytes / 2**20:.0f} MiB host or "
            f"{self.rule.team_memory_budget(self.owners) / 2**20:.0f} MiB team budget "
            f"for {self.owners} owners -> inspect comms_resources and fix the growing owner"
        )


@dataclass(frozen=True)
class MemoryLow(UndatedIndependentStandingRule):
    """Under the memory threshold a cleanup owner is due, told what holds the memory."""

    rule: StorageRule
    memory: MemoryUse = field(compare=False)

    @classmethod
    def violations(cls, comms: BusContext, *,
                   snapshot: RegistrySnapshot | None = None) -> tuple[Self, ...]:
        rule = comms.registry.storage_rule
        memory = rule.memory()
        return (cls(rule=rule, memory=memory),) if rule.memory_due(memory) else ()

    def line(self) -> str:
        return (
            f"FREE memory is below the {self.rule.memory_gib:g} GiB cleanup threshold; "
            f"pytest temp dirs idle over {self.rule.idle_minutes:g} min may be reclaimable. "
            "who's cleaning up? -> inspect comms_resources and put one cleanup owner on it"
        )


@dataclass(frozen=True)
class DiskLow(UndatedIndependentStandingRule, FamilyScan):
    """Under the cleanup threshold a cleanup owner is due; under the floor nothing allocates."""

    rule: StorageRule
    free_gib: float = field(compare=False)

    @classmethod
    def violations(cls, comms: BusContext, *,
                   snapshot: RegistrySnapshot | None = None) -> tuple[DiskLow, ...]:
        rule = comms.registry.storage_rule
        free = rule.free_gib()
        member = DiskFloorLow if rule.below_floor(free) else cls
        return (member(rule=rule, free_gib=free),) if rule.cleanup_due(free) else ()

    def floor_warning(self) -> str:
        return ""

    def line(self) -> str:
        return (
            f"FREE space on {self.rule.volume} is below the {self.rule.cleanup_gib:g} GiB"
            f" cleanup threshold{self.floor_warning()}. who's cleaning up?"
            " -> inspect comms_resources and put one cleanup owner on it"
        )


@dataclass(frozen=True)
class DiskFloorLow(DiskLow):
    """The allocation-floor warning, selected by DiskLow rather than a second rule scan."""

    def floor_warning(self) -> str:
        return f"; under the {self.rule.floor_gib:g} GiB floor nothing allocates"
