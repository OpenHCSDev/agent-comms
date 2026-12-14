from __future__ import annotations

import asyncio
import json
import re
import sqlite3
import subprocess
import time
from abc import ABC, abstractmethod
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import contextmanager
from contextvars import copy_context
from dataclasses import dataclass, field, fields, replace
from datetime import UTC, datetime
from functools import cached_property, partial
from itertools import batched, islice
from math import ceil
from pathlib import Path
from statistics import median
from subprocess import TimeoutExpired
from types import MappingProxyType, get_original_bases
from typing import Annotated, ClassVar, Self, cast, get_args, get_origin

from metaclass_registry.declared_family import DeclaredFamily

from agent_comms.coordination.session import NativeCapture
from agent_comms.errors import MissingSourceLine, TodoError
from agent_comms.execution.child_outcome import OrderCheckFailedError
from agent_comms.registry.agent_settings import AgentSettings
from agent_comms.registry.workspace_settings import TeamBoardSettings
from agent_comms.execution.child_process import ChildResult
from agent_comms.installer.build_identity import (
    ApplicationTarget,
    RuntimeApplicationTarget,
    BuildIdentity,
    CommitInstallation,
    InstalledBuild,
    RecordedBuildIdentity,
    UnrecordedBuildIdentity,
)
from agent_comms.messaging.bus import BusReader
from agent_comms.messaging.bus_publication import AgentOrigin
from agent_comms.messaging.channel_targets import (
    CommandTarget,
    CommsTag,
    IncarnationThreadTarget,
    NamedTarget,
)
from agent_comms.messaging.message_directions import DirectiveWriter
from agent_comms.messaging.message_reference import MessageReference
from agent_comms.messaging.messages import InfoKind, Message
from agent_comms.messaging.published_bus import PublishedBus
from agent_comms.nominal.field_codec import (
    DefaultNonNull,
    Description,
    DisclosedRecord,
    DisclosureIdentity,
    FieldCodec,
    GitCommitText,
    GoalId,
    HuntId,
    MalformedRecord,
    MessageId,
    NullMember,
    OrderId,
    RecordProblems,
    TaggedRecordMember,
    TaggedUnion,
    ThreadLookup,
    ToolCallId,
    WireOmitDefault,
    WireTransient,
    boundary_decoder,
)
from agent_comms.nominal.lifecycle_capability import LifecycleCapability, Pending
from agent_comms.planning.command import Command
from agent_comms.planning.delivery_evidence import (
    SOURCE_READ_FAILURES,
    BranchPointCheck,
    DeliveryEvidence,
    EvidenceRequirements,
    FileDeliveryEvidence,
    FreshMainCheck,
    NoDeliveryEvidence,
    TodoProblems,
    WorkingEvidence,
)
from agent_comms.planning.goal_work import GoalAssignment, GoalAssignments
from agent_comms.planning.order_checks import CheckedCommit, OrderCheck
from agent_comms.planning.order_phase import OrderPhase, UnplannedPhase
from agent_comms.planning.order_runs import ApplicationOrderRun, NonInstalledRunCompletion, OrderRun
from agent_comms.planning.order_story import ProblemStory, StoryEvent, StoryLine, StorySource
from agent_comms.planning.todo_store_file import TodoStoreFile
from agent_comms.planning.order_words import (
    DirectiveText,
    GrowthReason,
    OrderCorrectionReason,
    PlainText,
    StrikeReason,
    VerdictReason,
)
from agent_comms.planning.owner_requests import (
    OpenRequestState,
    OwnerRequestId,
    RequestAtRevision,
    RequestDirective,
    RequestLink,
    RequestState,
)
from agent_comms.planning.problem_findings import (
    ExpectedProblem,
    FixShape,
    NoOrderDeletion,
    NoSuccessor,
    OrderDeletion,
    ProblemFinding,
    Successor,
    UnlocatedProblemFinding,
)
from agent_comms.planning.problem_number import ProblemNumber
from agent_comms.planning.progress_claims import MergedClaim, ProblemScope, ProgressClaim, WorkingClaim
from agent_comms.planning.progress_readings import (
    DistanceReading,
    DistanceReadings,
    Moving,
    ProgressPoint,
)
from agent_comms.planning.pull_requests import (
    BehindMergeBlock,
    BranchDeliveryMerge,
    ConflictMergeBlock,
    DeliveryMerge,
    FailedCheckMergeBlock,
    MainDeliveryMerge,
    MergeBlock,
    MergedLink,
    MissingReviewMergeBlock,
    PendingCheckMergeBlock,
    PullRequestCommit,
    PullRequestClosurePage,
    PullRequestClosureRow,
    PullRequestHeadRevision,
    PullRequestLink,
    PullRequestUpdatePage,
    RefusedCarryMergeBlock,
    UnmergedDeliveryMerge,
    WaitingMergeBlock,
    _github_time,
)
from agent_comms.planning.todo_refusals import (
    ForeignRequest,
    HolderConsentRequired,
    SharedWorktreeRefusal,
    TeammateOccupied,
    TodoStoreUnwritable,
)
from agent_comms.projects.change_report import (
    CitationProject,
    CitedRevisions,
    CommitRevision,
    Declaration,
    FileLine,
    MainRevision,
    NoSourceReference,
    OrderRoots,
    SourceReference,
    SourceRevision,
    SourceRoots,
    SourceText,
    WorkingTree,
)
from agent_comms.projects.checkouts import Checkout
from agent_comms.projects.git_history import (
    CommitFilter,
    CommitsNaming,
    EveryCommit,
    RepositoryReads,
)
from agent_comms.projects.git_errors import (
    FailedGitCommand,
    SourceReadFailure,
    UnavailableCommitError,
)
from agent_comms.projects.head_review import (
    AcceptedHeadReview,
    HeadReview,
    HeadReviewOrder,
    HeadReviewRelation,
    HeadReviewStatus,
    IntegrationInput,
    MergeArm,
    PreparedHeadReview,
    PullRequestHead,
    ReadPullRequestHead,
    UnpromotedHeadReview,
    UntouchedMergeArm,
)
from agent_comms.projects.remote_transport import RemoteTransportAuthority, SshTransport
from agent_comms.projects.repo import Repo
from agent_comms.projects.repository_name import RepositoryName
from agent_comms.projects.slop import DeclarationDerivation, Slop
from agent_comms.projects.storage_rules import CheckoutAllocation, StorageRule
from agent_comms.transport.tool_denial import StorageDenied
from agent_comms.projects.work_branches import (
    BranchComparison,
    BranchDifference,
    CommitBase,
    SourceGrowth,
    WorkBranchError,
    WorkBranches,
)
from agent_comms.registry.registration import Registration
from agent_comms.registry.registry_document import RegistrySnapshot, TeamProject
from agent_comms.registry.registry_store import RegistryStore
from agent_comms.registry.thread_identity import (
    CoreWatcherIncarnation,
    RecordedThreadIncarnation,
    ThreadIncarnation,
)
from agent_comms.registry.threads import Thread
from agent_comms.storage.recorded_time import EventTime, RecordedEventTime, UnrecordedEventTime
from agent_comms.storage.typed_table import (
    CapturedRows,
    Column,
    DurableStore,
    DurableTables,
    ExpressionIndex,
    ForeignKey,
    Generated,
    Index,
    NoDelete,
    NoUpdate,
    SharedFileTables,
    StoreRows,
    TableReference,
    TextStorage,
    TypedRow,
    TypedTable,
)
from agent_comms.team.rule_file import RuleFile
from agent_comms.transport.tool_result import ToolResult
from agent_comms_hooks import ToolRefusedError


class ProblemGoals(ABC):
    """The goal-owner operations consumed by order transitions."""

    root: Path
    registry: Registration
    bus: PublishedBus

    @property
    @abstractmethod
    def todos(self) -> TodoStore: ...

    @abstractmethod
    def change_problem(self, problem: str, operation: TodoCommand,
                       actor: ThreadIncarnation) -> Todo: ...

    @abstractmethod
    def apply_problem(self, problem: str, operation: TodoCommand) -> Todo: ...

    @abstractmethod
    def send_back(self, problem: str, verdict: SendBackVerdict) -> Todo: ...


class OrderCompletion(DeclaredFamily, affix="Delivery"):
    """A completion request owns one pass over its rules before recording a delivery.

    Recorded delivery values already resolve to themselves. The command's source request
    is a sibling, not a fake checked delivery or an extra validation pass.
    """

    @abstractmethod
    def preparation_problems(self, todo: Todo) -> dict[str, str]: ...

    @abstractmethod
    def resolved_delivery(self, todo: Todo) -> OrderDelivery: ...


class OrderCheckChange(ABC):
    """A prepared criterion change owns whether its source evidence can survive."""

    @abstractmethod
    def replaced(self, order: OpenProblemOrder, correction: CorrectCheckTodo) -> OpenProblemOrder: ...


class UnpreparedOrderCheck(OrderCheckChange):
    def replaced(self, order: OpenProblemOrder, correction: CorrectCheckTodo) -> OpenProblemOrder:
        raise TodoError("Prepare the corrected order check before applying it.")


class PreservedOrderCheck(OrderCheckChange):
    def replaced(self, order: OpenProblemOrder, correction: CorrectCheckTodo) -> OpenProblemOrder:
        return replace(order, check=correction.check)


@dataclass(frozen=True)
class ReopenedOrderCheck(OrderCheckChange):
    publications: tuple[MergedLink, ...]

    def replaced(self, order: OpenProblemOrder, correction: CorrectCheckTodo) -> OpenProblemOrder:
        superseded = {publication.link for publication in self.publications}
        retained = tuple(CorrectMergedLinkTodo(
            expected_revision=correction.expected_revision, actor=correction.actor,
            previous=publication, at=correction.at,
            reason="The prior publication no longer proves this corrected criterion; its source is retained here.",
        ) for publication in self.publications)
        return order.copy_as(
            PendingProblemOrder, check=correction.check,
            pull_requests=tuple(link for link in order.pull_requests if link not in superseded),
            corrections=(*order.corrections, *retained),
        )


class CheckCorrectionSource:
    """Unverified work and report-only answers carry no completed source claim to revoke."""

    async def check_correction(
        self, order: CheckedProblemOrder, check: OrderCheck, checkout_base: Path,
    ) -> OrderCheckChange:
        return PreservedOrderCheck()


class RevalidatedCheckSource(CheckCorrectionSource, ABC):
    @abstractmethod
    async def source_check(self, check: OrderCheck, checkout_base: Path) -> ChildResult: ...

    def superseded_links(self, order: CheckedProblemOrder) -> tuple[MergedLink, ...]:
        return ()

    async def check_correction(
        self, order: CheckedProblemOrder, check: OrderCheck, checkout_base: Path,
    ) -> OrderCheckChange:
        try:
            check.result.require(await self.source_check(check, checkout_base))
        except OrderCheckFailedError:
            return ReopenedOrderCheck(self.superseded_links(order))
        return PreservedOrderCheck()


class CommittedCheckSource(RevalidatedCheckSource):
    @property
    @abstractmethod
    def check_commit(self) -> str: ...

    async def source_check(self, check: OrderCheck, checkout_base: Path) -> ChildResult:
        return await asyncio.to_thread(check.at, self.check_commit, check.directory, checkout_base)

    def publication_links(self, order: CheckedProblemOrder) -> tuple[MergedLink, ...]:
        return tuple(MergedLink(link, self.check_commit) for link in order.pull_requests)


@dataclass(frozen=True, kw_only=True)
class OrderDelivery(CheckCorrectionSource, OrderCompletion, StoryEvent, declared_name=None):
    at: EventTime = field(default_factory=UnrecordedEventTime)

    def preparation_problems(self, todo: Todo) -> dict[str, str]:
        return {}

    def resolved_delivery(self, todo: Todo) -> OrderDelivery:
        return self

    def unobserved(self) -> OrderDelivery:
        """The delivered work without the observations of the proof that recorded it."""
        return replace(self, at=UnrecordedEventTime())

    def reproved(self, delivery: OrderDelivery) -> OrderDelivery:
        if delivery.unobserved() == self.unobserved():
            return delivery
        raise TodoError("The order already records a different delivery.")

    def check_base(self, repo: Path) -> str:
        raise TodoError("This delivery has no source commit to establish a check base.")

    @property
    def installation_commits(self) -> tuple[str, ...]:
        return ()

    def merged_commits(self, repo: Repo) -> tuple[str, ...]:
        return ()

    def check_failed(self, goals: ProblemGoals, todo: Todo, error: OrderCheckFailedError) -> None:
        """The one false-completion writer, shared by every checked delivery."""
        now = time.time()
        spent = (now - todo.order.checked().at.recorded_at("An order")) / 60
        FailedCheckStrike.make(todo, now,
            f"reported done with {self.work} but its order check failed: {error}; "
            f"cost {spent:.1f} minutes").record(goals, todo.id)

    @abstractmethod
    async def verified(
        self, todo: Todo, registry: Registration,
        verified_claims: dict[ProgressClaim, tuple[str, ...]],
    ) -> OrderDelivery: ...

    def closing_artifact(self) -> str:
        raise TodoError("A triage report is not installed application evidence.")

    @property
    def installation_build(self) -> BuildIdentity:
        raise TodoError("A triage report cannot be installed.")

    @property
    def work(self) -> str:
        return "delivered work"

    @property
    def line(self) -> str:
        return self.work

    def story_text(self) -> str:
        return self.work


@dataclass(frozen=True, kw_only=True)
class CheckedDelivery(RevalidatedCheckSource, EvidenceRequirements, OrderDelivery, declared_name=None):
    """Implementation deliveries share source checks and installed-build evidence."""

    evidence: Annotated[DeliveryEvidence, WireOmitDefault()] = field(
        default_factory=NoDeliveryEvidence
    )
    proof_build: Annotated[BuildIdentity, WireOmitDefault()] = field(
        default_factory=UnrecordedBuildIdentity
    )

    def unobserved(self) -> OrderDelivery:
        return replace(self, at=UnrecordedEventTime(), evidence=NoDeliveryEvidence(),
                       proof_build=UnrecordedBuildIdentity())

    def closing_artifact(self) -> str:
        return self.evidence.artifact()

    def preparation_problems(self, todo: Todo) -> dict[str, str]:
        return self.evidence_problems(self.evidence, todo.order.checked().run)

    @property
    def installation_build(self) -> BuildIdentity:
        return self.proof_build

    def require_operation(self) -> None:
        raise TodoError("An operation scope needs an operation delivery, not a source commit.")

    def claim_commits(self) -> tuple[str, ...]:
        """Commits this delivery must prove on origin before its problem may complete."""
        return ()

    def evidence_claims(self) -> tuple[ProgressClaim, ...]:
        """Artifacts this delivery produced that prove it, beyond what the teammate supplied."""
        return ()

    async def verified(
        self, todo: Todo, registry: Registration,
        verified_claims: dict[ProgressClaim, tuple[str, ...]],
    ) -> CheckedDelivery:
        """The order's check and every count its deletion declares run on the delivered source."""
        order = todo.order.checked()
        check = order.check
        for each in (check, *order.deletes.checks):
            each.result.require(await self.source_check(each, registry.storage_rule.checkout_base))
        revision = self.source_revision()
        for line in order.created:
            try:
                await asyncio.to_thread(
                    line.require_exists,
                    order.source_roots(registry.snapshot().team_project),
                    revision)
            except MissingSourceLine as error:
                raise TodoError(f"The order creates {line.to_wire()}; {error}") from error
        return replace(self, at=await self.delivery_time(check),
                       proof_build=await asyncio.to_thread(self.proof_build.recorded))

    def source_revision(self) -> SourceRevision:
        """The tree the delivery's checks ran on."""
        return MainRevision()

    @abstractmethod
    async def delivery_time(self, check): ...


@dataclass(frozen=True, kw_only=True)
class CommitSourceDelivery(CommittedCheckSource, BranchPointCheck, CheckedDelivery, declared_name=None):
    """Shared checked-tree behavior; each wire member owns its delivered source identity."""
    commit: str

    def __post_init__(self) -> None:
        GitCommitText.decode(self.commit)
        GitCommitText.decode(self.delivered)

    @property
    def work_commit(self) -> str:
        return self.delivered

    @property
    @abstractmethod
    def delivered(self) -> str: ...

    @property
    def work(self) -> str:
        return f"delivered commit {self.delivered}"

    @property
    def installation_commits(self) -> tuple[str, ...]:
        return (self.commit,)

    def merged_commits(self, repo: Repo) -> tuple[str, ...]:
        # Called by the joined merge closure, never by the observation frame.
        Repo.require_commits(repo.checkout, repo.remote, self.commit,
                             f"{repo.remote}/{WorkBranches.main}")
        return (self.commit,) if repo.contains(self.commit, f"{repo.remote}/{WorkBranches.main}") else ()

    def check_failed(self, goals: ProblemGoals, todo: Todo, error: OrderCheckFailedError) -> None:
        if self.commit != self.delivered:
            return  # A failed integration check is not evidence that the unit's commit failed.
        super().check_failed(goals, todo, error)

    def source_revision(self) -> SourceRevision:
        return CommitRevision(self.commit)

    @property
    def check_commit(self) -> str:
        return self.commit

    def superseded_links(self, order: CheckedProblemOrder) -> tuple[MergedLink, ...]:
        return tuple(publication
                     for _commit in self.merged_commits(Repo.of(order.check.directory))
                     for publication in self.publication_links(order))

    async def delivery_time(self, check: OrderCheck) -> EventTime:
        return EventTime.capture(float(
            await asyncio.to_thread(Repo.git, check.directory, "show", "-s", "--format=%ct",
                                    self.delivered)))


@dataclass(frozen=True, kw_only=True)
class RecordedCommitDelivery(CommitSourceDelivery, declared_name="commit"):
    """A stored delivery with one commit for both identities; no new writes use this form."""

    @property
    def delivered(self) -> str:
        return self.commit

    async def verified(
        self, todo: Todo, registry: Registration,
        verified_claims: dict[ProgressClaim, tuple[str, ...]],
    ) -> CheckedDelivery:
        raise TodoError("A commit delivery names the teammate's delivered commit and the checked one.")


@dataclass(frozen=True, kw_only=True)
class CommitDelivery(CommitSourceDelivery, declared_name="delivered_commit"):
    """The PR records ``delivered_commit`` as its head and ``commit`` as its merged tree."""
    delivered_commit: str

    @property
    def delivered(self) -> str:
        return self.delivered_commit

    def claim_commits(self) -> tuple[str, ...]:
        return (self.commit,)

    async def verified(
        self, todo: Todo, registry: Registration,
        verified_claims: dict[ProgressClaim, tuple[str, ...]],
    ) -> OrderDelivery:
        branches = verified_claims[MergedClaim(self.commit, ProblemScope(todo.id))]
        merge = await self.merge_state(todo, registry, branches)
        verified = await super().verified(todo, registry, verified_claims)
        return CheckedCommitDelivery(commit=self.commit, delivered_commit=self.delivered,
                                     at=verified.at, evidence=self.evidence, merge=merge,
                                     proof_build=verified.proof_build)

    async def merge_state(
        self, todo: Todo, registry: Registration, branches: tuple[str, ...],
    ) -> DeliveryMerge:
        """Observe integration, not merely publication, at the time of completion.

        The PR's head and merge commit prove both merge styles and name the target.
        Unmerged work checks its exact pushed tree and keeps WorkBranches' open-link policy.
        """
        check = todo.order.checked().check
        requests = await asyncio.to_thread(PullRequests((todo,)).listed,
                                           todo.repository.github, MergedListedPullRequest, todo)
        for request in requests:
            if (merge := request.delivery_merges(self)) is not None:
                return merge
        if self.commit != self.delivered:
            raise TodoError(
                f"No merged pull request links delivered head {self.delivered} "
                f"to checked commit {self.commit}.")
        linked = await asyncio.to_thread(
            WorkBranches(check.directory).read, registry.snapshot())
        sources = tuple(sorted(branch.name for branch in linked
                               if branch.name in branches and branch.linked))
        if not sources:
            raise TodoError(
                f"Delivered commit {self.delivered} is not merged and has no branch linked "
                "to an open PR or issue.")
        return UnmergedDeliveryMerge(sources)


@dataclass(frozen=True, kw_only=True)
class CheckedCommitDelivery(CommitDelivery):
    merge: DeliveryMerge

    def superseded_links(self, order: CheckedProblemOrder) -> tuple[MergedLink, ...]:
        return self.merge.superseded_links(self.publication_links(order))

    @property
    def line(self) -> str:
        return f"{self.work}; {self.merge.line}"


@dataclass(frozen=True, kw_only=True)
class OperationDelivery(WorkingEvidence, FreshMainCheck, CheckedDelivery):
    def require_operation(self) -> None:
        pass

    def evidence_claims(self) -> tuple[ProgressClaim, ...]:
        return (WorkingClaim(self.evidence.artifact()),)

    @property
    def line(self) -> str:
        return "operation checked"

    async def source_check(self, check: OrderCheck, checkout_base: Path) -> ChildResult:
        return await check.run()

    async def delivery_time(self, check):
        return EventTime.capture(time.time())


@dataclass(frozen=True, kw_only=True)
class ReportDelivery(OrderDelivery):
    """The triage answer returned to the teammate, not a claim of implementation."""

    report: str

    def __post_init__(self) -> None:
        if not self.report.strip():
            raise TodoError("report must contain the triage findings")

    @property
    def work(self) -> str:
        return self.report

    async def verified(
        self, todo: Todo, registry: Registration,
        verified_claims: dict[ProgressClaim, tuple[str, ...]],
    ) -> ReportDelivery:
        return replace(self, at=EventTime.capture(time.time()))


class OrderLinks:
    """Order membership is local metadata, independent of fetching forge status."""

    problems: tuple[str, ...]
    orders: tuple[OrderId, ...]

    def belongs_to(self, todo: Todo) -> bool:
        return (todo.id in self.problems
                or any(identity in self.orders for identity in todo.held_order_ids))


@dataclass(frozen=True)
class PullRequestOrders(OrderLinks):
    """The complete local associations for one PR, before any network read."""

    number: int
    problems: tuple[str, ...]
    orders: tuple[OrderId, ...]


@dataclass(frozen=True)
class PullRequestIdentity(HeadReviewStatus):
    """The forge identity shared by listed and linked PR views."""

    number: int
    branch: str
    head: str
    queued: bool = field(default=False, kw_only=True)


@dataclass(frozen=True)
class PullRequest(PullRequestIdentity, OrderLinks, DisclosedRecord, DeclaredFamily, affix="PullRequest"):
    updated_at: float = 0.0
    orders: tuple[OrderId, ...] = ()
    base: str = field(default=WorkBranches.main, kw_only=True)
    problems: tuple[str, ...] = field(default=(), kw_only=True)

    def as_ready(self) -> tuple[PullRequest, ...]:
        return (self,)

    def as_draft(self) -> tuple[PullRequest, ...]:
        return ()

    def head_review_due(self, now: float, due_at: float) -> tuple[float, ...]:
        return () if self.has_head_review or now < due_at else (due_at,)

    def prepare_comparison(self, reader: WorkBranches) -> None:
        reader.prepare_pull_request(self.base, self.head)

    def require_comparison(self, reader: WorkBranches) -> None:
        reader.pull_request_base(self.base, self.head)

    def empty_changes(self, reader: WorkBranches) -> tuple[BranchComparison, ...]:
        compared = reader.pull_request_diff(self.base, self.head)
        return () if compared.paths else (compared,)

    def merged_commits(self, since: float) -> Iterator[str]:
        return iter(())

    def delivery(self, repo: Path, evidence: DeliveryEvidence) -> CommitDelivery:
        raise TodoError(f"Pull request {self.number} is not merged; done checks the merged tree.")

    def delivery_merges(self, delivery: CommitDelivery) -> DeliveryMerge | None:
        return None


class UnmergedPullRequest(PullRequest):
    """An open or closed request has no merge commit or integration time."""

    @classmethod
    def from_listed(cls, row: ListedPullRequest, problems: tuple[str, ...],
                    orders: tuple[OrderId, ...]) -> Self:
        return cls(row.number, row.branch, row.head, row.updated_at, orders,
                   base=row.base, problems=problems, status_contexts=row.status_contexts,
                   queued=row.queued)


class DraftPullRequest(UnmergedPullRequest):
    """A draft promises neither a change nor a reviewable head."""

    def as_ready(self) -> tuple[PullRequest, ...]:
        return ()

    def as_draft(self) -> tuple[PullRequest, ...]:
        return (self,)

    def head_review_due(self, now: float, due_at: float) -> tuple[float, ...]:
        return ()

    def prepare_comparison(self, reader: WorkBranches) -> None:
        """Drafts promise no comparison, matching their empty_changes policy."""

    def require_comparison(self, reader: WorkBranches) -> None:
        """There is no required comparison object for a draft."""

    def empty_changes(self, reader: WorkBranches) -> tuple[BranchComparison, ...]:
        return ()


@dataclass(frozen=True, kw_only=True)
class MergedPullRequest(PullRequest):
    merge: str
    merged_at: float

    def merged_commits(self, since: float) -> Iterator[str]:
        if self.merged_at >= since:
            yield self.merge

    def delivery(self, repo: Path, evidence: DeliveryEvidence) -> CommitDelivery:
        """GitHub owns which pushed head produced the checked merge, for every merge style."""
        WorkBranches(repo).fetch_pull_request(self.number, self.head, self.base)
        return CommitDelivery(commit=self.merge, delivered_commit=self.head, evidence=evidence)

    def delivery_merges(self, delivery: CommitDelivery) -> DeliveryMerge | None:
        if self.head != delivery.delivered:
            return None
        if self.merge != delivery.commit:
            return None
        return (MainDeliveryMerge() if self.base == WorkBranches.main
                else BranchDeliveryMerge(self.base, self.merge))


@dataclass(frozen=True)
class ListedPullRequest(PullRequestIdentity, DeclaredFamily, affix="ListedPullRequest"):
    """The external query row; conversion lives here, never in its consumers."""
    updated: str
    base: str
    reviewable_times: tuple[str, ...] = field(kw_only=True)
    armed_times: tuple[str, ...] = field(default=(), kw_only=True)
    merge_blocks: tuple[MergeBlock, ...] = field(default=(), kw_only=True)
    required_times: tuple[str, ...] = field(default=(), kw_only=True)

    def retained_assignments(self, assignment: Assignment) -> tuple[Assignment, ...]:
        """Open work and merged work awaiting acceptance stay with their recorded holder."""
        return (assignment,)

    def as_unmerged(self) -> tuple[OpenListedPullRequest, ...]:
        return ()

    def stuck(self) -> tuple[MergeBlock, ...]:
        """Blocks on a head whose auto-merge is armed: queued, and going nowhere."""
        return ()

    def landing(self) -> bool:
        """Armed, or carrying the teammate's verdict, with nothing blocking the merge: the
        next install can carry it."""
        return ((bool(self.armed_times) or HeadReview.context in self.status_contexts)
                and not self.merge_blocks)

    def as_merged(self) -> tuple[MergedListedPullRequest, ...]:
        return ()

    def as_closed(self) -> tuple[ClosedListedPullRequest, ...]:
        return ()

    @classmethod
    @abstractmethod
    def picked(cls, row: ListedPullRequest) -> tuple[Self, ...]: ...

    @cached_property
    def updated_at(self) -> float:
        return _github_time(self.updated)

    @cached_property
    def reviewable_at(self) -> float:
        return max(map(_github_time, self.reviewable_times))

    @cached_property
    def opened_at(self) -> float:
        """When this work became a request: its creation, or its head commit if that is older."""
        return min(map(_github_time, self.reviewable_times))

    def review_due(self, now: float, seconds: float) -> tuple[float, ...]:
        due = self.reviewable_at + seconds
        return () if now < due else (due,)

    def parsed(self, problems: tuple[str, ...], orders: tuple[OrderId, ...]) -> PullRequest:
        return UnmergedPullRequest.from_listed(self, problems, orders)


class OpenListedPullRequest(ListedPullRequest, declared_name=None):
    """Any open pull request, ready or draft, selected together by `as_unmerged`."""

    def as_unmerged(self) -> tuple[OpenListedPullRequest, ...]:
        return (self,)

    @classmethod
    def picked(cls, row: ListedPullRequest) -> tuple[OpenListedPullRequest, ...]:
        return row.as_unmerged()


class UnmergedListedPullRequest(OpenListedPullRequest):
    """An open request, selected by its declared member rather than a state string."""

    def stuck(self) -> tuple[MergeBlock, ...]:
        if not self.armed_times:
            return ()
        blocks = self.merge_blocks or (WaitingMergeBlock(max((*self.required_times, *self.armed_times))),)
        return tuple(block for block in blocks if block.since <= time.time())


class DraftListedPullRequest(OpenListedPullRequest):
    """An open draft is selectable but never due for review."""

    def review_due(self, now: float, seconds: float) -> tuple[float, ...]:
        return ()

    def landing(self) -> bool:
        return False

    def parsed(self, problems: tuple[str, ...], orders: tuple[OrderId, ...]) -> DraftPullRequest:
        return DraftPullRequest.from_listed(self, problems, orders)


@dataclass(frozen=True, kw_only=True)
class ClosedListedPullRequest(ListedPullRequest):
    """Closed without merging; never selected as an open request."""

    closed_at: str

    @cached_property
    def closed_time(self) -> float:
        return _github_time(self.closed_at)

    def retained_assignments(self, assignment: Assignment) -> tuple[Assignment, ...]:
        return ()

    def as_closed(self) -> tuple[ClosedListedPullRequest, ...]:
        return (self,)

    @classmethod
    def picked(cls, row: ListedPullRequest) -> tuple[ClosedListedPullRequest, ...]:
        return row.as_closed()


@dataclass(frozen=True, kw_only=True)
class MergedListedPullRequest(ListedPullRequest):
    merge: PullRequestCommit
    merged: str

    def as_merged(self) -> tuple[MergedListedPullRequest, ...]:
        return (self,)

    @classmethod
    def picked(cls, row: ListedPullRequest) -> tuple[MergedListedPullRequest, ...]:
        return row.as_merged()

    def parsed(self, problems: tuple[str, ...], orders: tuple[OrderId, ...]) -> MergedPullRequest:
        return MergedPullRequest(self.number, self.branch, self.head, self.updated_at,
                                 orders, base=self.base,
                                 merge=self.merge.oid, merged_at=_github_time(self.merged),
                                 problems=problems, status_contexts=self.status_contexts)


@dataclass(frozen=True)
class PullRequestRegistration:
    """One source in this read, with its original registration position and derived links."""

    position: int
    todo: Todo

    @cached_property
    def links(self) -> dict[PullRequestLink, tuple[OrderId, ...]]:
        by_link: dict[PullRequestLink, dict[OrderId, None]] = {}
        numbers: dict[RepositoryName, set[int]] = {}
        for order in self.todo.order.declarations:
            for link in order.pull_requests:
                by_link.setdefault(link, {})[order.id] = None
                numbers.setdefault(link.repo, set()).add(link.number)
        return {link: tuple(by_link[link]) for repo, selected in numbers.items()
                for number in selected for link in (PullRequestLink(repo, number),)}

    @cached_property
    def positions(self) -> dict[PullRequestLink, int]:
        return {link: position for position, link in enumerate(self.links)}

    def link_position(self, link: PullRequestLink) -> tuple[int, int]:
        return self.position, self.positions[link]


class PullRequests(RepositoryReads):
    """Forge facts and repository reads shared within one board read."""

    # Pull requests per GraphQL request. Each one asks for up to 100 check runs and whether
    # each is required, and GitHub's gateway gives up on the whole request around ten
    # seconds in. Measured 2026-11-08 on openhcs's older pages: 100 failed every time, 50
    # took up to 6.1 s, 25 took up to 4.8 s.
    query_batch: ClassVar[int] = 25

    def __init__(self, todos: Sequence[Todo] = ()) -> None:
        super().__init__()
        self._read: dict[tuple[RepositoryName, int], Future[dict[tuple[RepositoryName, int], ListedPullRequest]]] = {}
        self._open: dict[RepositoryName, tuple[int, ...]] = {}
        self._worktrees: dict[Path, Mapping[str, tuple[str, ...]]] = {}
        self._todos: dict[str, PullRequestRegistration] = {}
        self._linked: dict[RepositoryName, dict[int, dict[int, PullRequestRegistration]]] = {}
        self._orders: dict[OrderId, dict[PullRequestLink, dict[int, PullRequestRegistration]]] = {}
        self.register(todos)

    def register(self, todos: Sequence[Todo]) -> Self:
        """Register a frame's orders while preserving this read's existing GitHub facts."""
        for todo in todos:
            previous = self._todos.get(todo.id)
            if previous is not None and previous.todo is todo:
                continue
            if previous is not None:
                for link, orders in previous.links.items():
                    del self._linked[link.repo][link.number][previous.position]
                    if not self._linked[link.repo][link.number]:
                        del self._linked[link.repo][link.number]
                    if not self._linked[link.repo]:
                        del self._linked[link.repo]
                    for order in orders:
                        del self._orders[order][link][previous.position]
                        if not self._orders[order][link]:
                            del self._orders[order][link]
                        if not self._orders[order]:
                            del self._orders[order]
            current = PullRequestRegistration(
                previous.position if previous is not None else len(self._todos), todo)
            self._todos[todo.id] = current
            for link, orders in current.links.items():
                self._linked.setdefault(link.repo, {}).setdefault(link.number, {})[current.position] = current
                for order in orders:
                    self._orders.setdefault(order, {}).setdefault(link, {})[current.position] = current
        return self

    def retained_assignments(self, todo: Todo, assignment: Assignment) -> tuple[Assignment, ...]:
        """An explicit closure releases work; missing forge links do not retire its author."""
        numbers = tuple(row.number for row in self.associations(todo.repo, todo)
                        if todo.id in row.problems)
        if not numbers:
            return (assignment,)
        return tuple(dict.fromkeys(
            retained for row in self.rows(todo.repo, numbers)
            for retained in row.retained_assignments(assignment)))

    def merged_delivery(self, todo: Todo, repo: Path, evidence: DeliveryEvidence) -> CommitDelivery:
        """Read the newest merged PR linked to this order in its checked repository."""
        source = todo.repository.github
        for request in self.listed(source, MergedListedPullRequest, todo):
            return request.delivery(repo, evidence)
        raise TodoError(
            f"{todo.id} has no merged pull request; link it with `order pr` and merge it.")

    def open_for(self, todo: Todo) -> tuple[PullRequest, ...]:
        """The open requests linked to this order, newest first."""
        return self.listed(todo.repo, UnmergedListedPullRequest, todo)

    def updated_since(self, repo: RepositoryName, since: float) -> tuple[ListedPullRequest, ...]:
        """Observe close, reopen and merge through the existing metadata decoder."""
        stamp = datetime.fromtimestamp(since, UTC).strftime('%Y-%m-%dT%H:%M:%SZ')
        pending: tuple[tuple[str, ...], ...] = ((),)
        owner, name = repo.key
        rows: list[ListedPullRequest] = []
        while pending:
            cursor, *remaining = pending
            after = f', after: {json.dumps(cursor[0])}' if cursor else ''
            query = (f'query {{ repository(owner: {json.dumps(owner)}, '
                     f'name: {json.dumps(name)}) {{ pullRequests('
                     'orderBy: {field: UPDATED_AT, direction: DESC}, first: 100'
                     f'{after}) {{ pageInfo {{ hasNextPage endCursor }} nodes {{ '
                     'number updated: updatedAt } } } }')
            found = repo.graphql(query, '--jq',
                '.data.repository.pullRequests as $page | '
                f'{{rows: [$page.nodes[] | select(.updated >= {json.dumps(stamp)})], '
                'page_info: ($page.pageInfo '
                f'| .hasNextPage = (.hasNextPage and ($page.nodes[-1].updated >= {json.dumps(stamp)})))}}')
            if found.returncode:
                raise WorkBranchError(found.stderr.strip() or f'Pull request updates in {repo.to_wire()} could not be read.')
            page = FieldCodec.decode(PullRequestUpdatePage, FieldCodec.parse(found.stdout))
            rows.extend(self.rows(repo, tuple(row.number for row in page.rows)))
            pending = (*remaining, *page.page_info.following)
        return tuple(rows)

    def closed_updates_since(self, repo: RepositoryName, since: float) -> tuple[PullRequestClosureRow, ...]:
        """Read scalar close/reopen/merge updates in one GraphQL query per page, without check rollups."""
        stamp = datetime.fromtimestamp(since, UTC).strftime('%Y-%m-%dT%H:%M:%SZ')
        pending: tuple[tuple[str, ...], ...] = ((),)
        owner, name = repo.key
        rows: list[PullRequestClosureRow] = []
        while pending:
            cursor, *remaining = pending
            after = f', after: {json.dumps(cursor[0])}' if cursor else ''
            query = (f'query {{ repository(owner: {json.dumps(owner)}, '
                     f'name: {json.dumps(name)}) {{ pullRequests('
                     'orderBy: {field: UPDATED_AT, direction: DESC}, first: 100'
                     f'{after}) {{ pageInfo {{ hasNextPage endCursor }} nodes {{ '
                     'number state headRefOid closedAt updated: updatedAt } } } }')
            found = repo.graphql(query, '--jq',
                '.data.repository.pullRequests as $page | '
                f'{{rows: [$page.nodes[] | select(.updated >= {json.dumps(stamp)}) | '
                'if .state == "CLOSED" and .headRefOid != null and .closedAt != null then '
                '{kind: "closed_unmerged", number: .number, updated: .updated, '
                'head: .headRefOid, closed_at: .closedAt} '
                'else {kind: "open_or_merged", number: .number, updated: .updated} end], '
                'page_info: ($page.pageInfo '
                '| .hasNextPage = (.hasNextPage and (($page.nodes | length) > 0) '
                f'and ($page.nodes[-1].updated >= {json.dumps(stamp)})))}}')
            if found.returncode:
                raise WorkBranchError(found.stderr.strip() or f'Pull request updates in {repo.to_wire()} could not be read.')
            page = FieldCodec.decode(PullRequestClosurePage, FieldCodec.parse(found.stdout))
            rows.extend(page.rows)
            pending = (*remaining, *page.page_info.following)
        return tuple(rows)

    def claimed_heads(self, todo: Todo) -> Iterator[tuple[OrderClaim, PullRequest]]:
        """Join the current claim to its open PR in this same GitHub read."""
        for claim in todo.order.owed_claims():
            for request in self.open_for(todo):
                if request.number == claim.pull_request.number:
                    yield claim, request

    def linked(self, repo: RepositoryName) -> dict[int, list[Todo]]:
        return {link.number: [row.todo for row in sorted(
                    self._linked[repo][link.number].values(), key=lambda row: row.position)]
                for link in sorted((PullRequestLink(repo, number)
                                    for number in self._linked.get(repo, ())),
                                   key=self.link_position)}

    def link_position(self, link: PullRequestLink) -> tuple[int, int]:
        candidates = self._linked[link.repo][link.number]
        first = candidates[min(candidates)]
        return first.link_position(link)

    def associations(self, repo: RepositoryName, todo: Todo) -> tuple[PullRequestOrders, ...]:
        """Select by problem or historical order identity before joining shared PR sources."""
        self.register((todo,))
        links = {link for link in self._todos[todo.id].links if link.repo == repo}
        # With every candidate directly linked, history cannot add an answer.
        if len(links) < len(self._linked.get(repo, ())):
            for identity in todo.held_order_ids:
                links.update(self._orders.get(identity, ()))
        selected = sorted((link for link in links if link.repo == repo), key=self.link_position)
        return tuple(PullRequestOrders(
            link.number, tuple(row.todo.id for row in candidates),
            tuple(dict.fromkeys(order for row in candidates for order in row.links[link])))
            for link in selected
            for candidates in (sorted(self._linked[link.repo][link.number].values(), key=lambda row: row.position),))

    @staticmethod
    def linked_among(todos: Iterable[Todo], repo: RepositoryName) -> dict[int, list[Todo]]:
        """The requests in ``repo`` that these orders link, with the orders linking each."""
        linked: dict[int, list[Todo]] = {}
        for candidate in todos:
            for number in {link.number for order in candidate.order.declarations
                           for link in order.pull_requests
                           if link.repo == repo}:
                linked.setdefault(number, []).append(candidate)
        return linked

    def acquire(self, repo: RepositoryName, numbers: tuple[int, ...]) -> None:
        """Capture each missing batch once; its readers retain its exact result or failure."""
        missing = tuple(number for number in dict.fromkeys(numbers)
                        if (repo, number) not in self._read)
        for batch in batched(missing, self.query_batch):
            captured: Future[dict[tuple[RepositoryName, int], ListedPullRequest]] = Future()
            self._read.update(((repo, number), captured) for number in batch)
            try:
                captured.set_result({(repo, row.number): row for row in self.query(repo, batch)})
            except WorkBranchError as error:
                captured.set_exception(error)
            except BaseException as error:
                captured.set_exception(error)
                raise

    def rows(self, repo: RepositoryName, numbers: tuple[int, ...]) -> tuple[ListedPullRequest, ...]:
        self.acquire(repo, numbers)
        return tuple(self._read[repo, number].result()[repo, number] for number in numbers)

    def prepare_repository(self, repo: RepositoryName) -> None:
        """Discover open requests, then capture registered closed links in bounded batches.

        An unread linked batch stays unread for only its consumers in this frame. Open
        discovery still raises here; an individual row raises its original batch failure
        when requested. A new read owns a new acquisition, never a silent retry.
        """
        self.open(repo)
        self.acquire(repo, tuple(self._linked.get(repo, ())))

    def open(self, repo: RepositoryName) -> tuple[UnmergedListedPullRequest, ...]:
        """Discover orderless open identities, then use the same metadata owner as linked PRs."""
        if repo not in self._open:
            result = repo.rest("pulls", "--paginate", "--jq", ".[].number")
            if result.returncode:
                raise TodoError(result.stderr.strip() or "Open pull requests could not be read.")
            self._open[repo] = tuple(FieldCodec.decode(int, FieldCodec.parse(line))
                                     for line in result.stdout.splitlines())
        return tuple(picked for row in self.rows(repo, self._open[repo])
                     for picked in row.as_unmerged())

    def read_open(self, repos: Iterable[RepositoryName]) -> None:
        """Each repository's forge round side by side: every call waits on the network and writes
        only its own repository's keys, so one after another only adds their waits."""
        with ThreadPoolExecutor() as calls:
            tuple(calls.map(lambda repo: copy_context().run(self.prepare_repository, repo),
                            dict.fromkeys(repos)))

    def worktrees(self, repository: Repo) -> Mapping[str, tuple[str, ...]]:
        """One canonical local checkout's retained listing, not its forge namesake's."""
        checkout = Checkout(repository.checkout).resolved().path
        if checkout not in self._worktrees:
            self._worktrees[checkout] = WorkBranches(
                checkout, reads=self,
            ).read_checkout().branch_worktrees()
        return self._worktrees[checkout]

    def working_on(self, goals: ProblemGoals, repo: RepositoryName,
                   row: ListedPullRequest) -> tuple[ThreadIncarnation, ...]:
        """The registered threads with the request's branch checked out: who is working on it
        when no order says so. One worktree read per local checkout in this frame."""
        snapshot = goals.registry.snapshot()
        repository = Repo.selected(snapshot.team_project.require().repos, repo.to_wire())
        reader = WorkBranches(repository.checkout, reads=self)
        return tuple(dict.fromkeys(
            snapshot.require(name).incarnation
            for checkout in reader.checkouts(snapshot, row.branch, self.worktrees(repository))
            for name in checkout.working()))

    def carry_reviews(self, goals: ProblemGoals, repo: RepositoryName) -> None:
        """Advance the frame's forge facts only after the existing verdict posts its carry."""
        project = goals.registry.snapshot().team_project.require()
        repository = Repo.selected(project.repos, repo.to_wire())
        reader = WorkBranches(repository.checkout, reads=self)
        for row in self.open(repo):
            if not row.has_head_review:
                current = ReadPullRequestHead(repo, row.number, row.head, base=row.base)
                with goals.todos.snapshot() as db:
                    reviews = StoredHeadReview.latest_for_pull_request(db, current)
                for review in reviews:
                    try:
                        carried = review.verdict.carry(goals, review, current, reader)
                    except ToolRefusedError as refused:
                        # One repository's forge refusal is that head's alarm, not every board's.
                        self._read[repo, row.number].result()[repo, row.number] = replace(row, merge_blocks=(
                            *row.merge_blocks, RefusedCarryMergeBlock(row.updated, str(refused))))
                        break
                    if carried:
                        self._read[repo, row.number].result()[repo, row.number] = replace(
                            row, status_contexts=(*row.status_contexts, HeadReview.context))

    def listed(self, repo: RepositoryName, kind: type[ListedPullRequest],
               todo: Todo) -> tuple[PullRequest, ...]:
        linked = {row.number: row for row in self.associations(repo, todo)}
        requests = tuple(picked.parsed(
            linked[picked.number].problems, linked[picked.number].orders)
            for row in self.rows(repo, tuple(linked)) for picked in kind.picked(row))
        return tuple(sorted((request for request in requests if request.belongs_to(todo)),
                            key=lambda request: request.updated_at, reverse=True))

    def query(self, repo: RepositoryName,
              numbers: tuple[int, ...]) -> tuple[ListedPullRequest, ...]:
        """GitHub's rows for these numbers: the one forge read in this frame."""
        selections = [
            f'p{number}: pullRequest(number: {number}) {{ number branch: headRefName '
            'head: headRefOid base: baseRefName draft: isDraft closed merge: mergeCommit { oid } '
            'merged: mergedAt closed_at: closedAt updated: updatedAt created: createdAt '
            'ready_events: timelineItems(itemTypes: [READY_FOR_REVIEW_EVENT], last: 1) '
            '{ nodes { ... on ReadyForReviewEvent { createdAt } } } '
            'auto: autoMergeRequest { enabledAt } merge_state: mergeStateStatus queued: isInMergeQueue '
            'head_statuses: commits(last: 1) { nodes { commit { committedDate status { contexts { context state } } '
            'statusCheckRollup { contexts(first: 100) { nodes { '
            f'... on CheckRun {{ name conclusion completedAt isRequired(pullRequestNumber: {number}) }} '
            f'... on StatusContext {{ context state createdAt isRequired(pullRequestNumber: {number}) }} '
            '} } } } } } }'
            for number in numbers]
        query = (f'query {{ repository(owner: {json.dumps(repo.owner)}, '
                 f'name: {json.dumps(repo.name)}) {{ {" ".join(selections)} }} }}')
        listed = repo.graphql(
            query,
            "--jq", '.data.repository | map_values((if .merged == null then '
            '(if .closed then '
            f'del(.merge,.merged) + {{kind: "{ClosedListedPullRequest.declared_name}"}} else '
            '(if .draft then '
            f'del(.merge,.merged,.closed_at) + {{kind: "{DraftListedPullRequest.declared_name}"}} else '
            f'del(.merge,.merged,.closed_at) + {{kind: "{UnmergedListedPullRequest.declared_name}"}} end) end) else '
            f'del(.closed_at) + {{kind: "{MergedListedPullRequest.declared_name}"}} end) '
            '| .updated as $updated | . + {status_contexts: [.head_statuses.nodes[].commit.status.contexts[]?.context], '
            'reviewable_times: [.created, .head_statuses.nodes[].commit.committedDate, '
            '.ready_events.nodes[].createdAt], '
            'armed_times: [.auto.enabledAt? // empty], '
            'required_times: [.head_statuses.nodes[].commit.statusCheckRollup.contexts.nodes[]? '
            '| select(.isRequired) | (.completedAt // .createdAt // empty)], '
            # A required check run once per workflow suite fails once per run: one block per name.
            'merge_blocks: (([.head_statuses.nodes[].commit.statusCheckRollup.contexts.nodes[]? '
            '| select(.isRequired) | (.conclusion // .state) as $c '
            '| (if (["FAILURE","TIMED_OUT","CANCELLED","ACTION_REQUIRED","STARTUP_FAILURE","ERROR"] '
            f'| index($c)) then {{kind: "{FailedCheckMergeBlock.declared_name}", '
            'at: (.completedAt // .createdAt)} '
            f'elif $c == null or $c == "PENDING" then {{kind: "{PendingCheckMergeBlock.declared_name}", '
            'at: (.createdAt // $updated)} else empty end) + {name: (.name // .context)}] '
            '| group_by(.name) | map(min_by(.at))) '
            f'+ [select(.merge_state == "DIRTY") | {{kind: "{ConflictMergeBlock.declared_name}", '
            'at: .updated}] '
            f'+ [select(.merge_state == "BEHIND") | {{kind: "{BehindMergeBlock.declared_name}", at: .updated}}] '
            '+ [select(.merge_state == "BLOCKED") '
            f'| select([.head_statuses.nodes[].commit.status.contexts[]? | select(.context == "{HeadReview.context}" and .state == "SUCCESS")] | length == 0) '
            f'| {{kind: "{MissingReviewMergeBlock.declared_name}", at: .updated}}])}} '
            '| del(.draft,.closed,.created,.head_statuses,.ready_events,.auto,.merge_state))')
        if listed.returncode:
            raise WorkBranchError(
                listed.stderr.strip() or f"GitHub order lookup in {repo.to_wire()} failed.")
        return tuple(FieldCodec.decode(
            dict[str, ListedPullRequest], FieldCodec.parse(listed.stdout)).values())


@dataclass(frozen=True)
class ProgressCheckout(DeclaredFamily, affix="Checkout"):
    """The local history available when an order's progress is captured."""
    path: Path

    @abstractmethod
    def commits(self, selected: CommitFilter, refs: tuple[str, ...],
                *excluded: str) -> Iterator[ProgressPoint]: ...

    @abstractmethod
    def references(self, storage: StorageRule, owner: Thread) -> tuple[str, ...]: ...

    @abstractmethod
    def readings(self, source: ProgressSource, refs: tuple[str, ...]) -> DistanceReadings: ...

    @abstractmethod
    def pushes(self, selected: CommitFilter) -> Iterator[tuple[str, float]]: ...

    def require_read(self) -> None:
        """A retired checkout needs no local read; present and unread ones decide."""

    def remote_refs(self) -> tuple[str, ...]:
        """Every published remote reference this history holds; a retired checkout has none."""
        return ()

    def unpublished_commits(self, todo: Todo, refs: tuple[str, ...]) -> tuple[ProgressPoint, ...]:
        """Problem commits no remote reference reaches."""
        return self.read_commits(todo, refs, *self.remote_refs())

    def read_commits(self, todo: Todo, refs: tuple[str, ...],
                     *excluded: str) -> tuple[ProgressPoint, ...]:
        """Consume this capture's selected refs inside its checkout failure boundary."""
        points = (
            *self.checked_commits(todo.order.checked(), refs, *excluded),
            *self.commits(todo.named_commits, refs, *excluded),
        )
        return tuple(sorted({point.sha: point for point in points}.values(),
                            key=lambda point: point.at, reverse=True)[:1])

    def checked_commits(self, order: CheckedProblemOrder, refs: tuple[str, ...],
                        *excluded: str) -> Iterator[ProgressPoint]:
        return iter(())

    def published(self, selected: CommitFilter) -> Iterator[ProgressPoint]:
        return iter(())


class EmptyProgressCheckout(ProgressCheckout, declared_name=None):
    """A progress checkout without readable local git references."""

    def references(self, storage: StorageRule, owner: Thread) -> tuple[str, ...]:
        return ()


class MissingCheckout(EmptyProgressCheckout):
    """A retired checkout contributes no local history, not a failed Git read."""

    def commits(self, selected: CommitFilter, refs: tuple[str, ...],
                *excluded: str) -> Iterator[ProgressPoint]:
        return iter(())

    def readings(self, source: ProgressSource, refs: tuple[str, ...]) -> DistanceReadings:
        return DistanceReadings()

    def pushes(self, selected: CommitFilter) -> Iterator[tuple[str, float]]:
        return iter(())


@dataclass(frozen=True)
class UnreadCheckout(EmptyProgressCheckout):
    """A failed source read is data, never a missing checkout or no progress."""

    reason: str

    def require_read(self) -> None:
        raise WorkBranchError(self.reason)

    def commits(self, selected: CommitFilter, refs: tuple[str, ...],
                *excluded: str) -> Iterator[ProgressPoint]:
        raise WorkBranchError(self.reason)

    def readings(self, source: ProgressSource, refs: tuple[str, ...]) -> DistanceReadings:
        raise WorkBranchError(self.reason)

    def pushes(self, selected: CommitFilter) -> Iterator[tuple[str, float]]:
        raise WorkBranchError(self.reason)


@dataclass(frozen=True)
class PresentCheckout(ProgressCheckout):
    reads: RepositoryReads = field(default_factory=RepositoryReads, compare=False, repr=False,
                                   kw_only=True)
    default_reference: ClassVar[str] = f"refs/remotes/{Repo.remote}/HEAD"

    @property
    def default_refs(self) -> tuple[str, ...]:
        return (self.default_reference,) if self.default_reference in self.origin_refs else ()

    @cached_property
    def head(self) -> str:
        return self.branches.head.revision()

    def require_read(self) -> None:
        self.head

    def remote_refs(self) -> tuple[str, ...]:
        return self.branches.history.references("refs/remotes/")

    @cached_property
    def origin_refs(self) -> tuple[str, ...]:
        return self.branches.history.references(f"refs/remotes/{Repo.remote}/")

    @cached_property
    def origin_pushes(self) -> tuple[tuple[str, float], ...]:
        """Each push to a retained origin reference, as its commit and push time.

        Git walks only the origin references' reflogs; `--all` also walked every
        worktree HEAD, note and PR fetch to throw them away, ten times the work."""
        if not self.origin_refs:
            return ()
        pushes = []
        for row in Repo.git(self.path, "reflog", "show", "--date=unix", "--grep-reflog=update by push",
                            "--format=%gD%x09%H", *self.origin_refs).splitlines():
            selector, sha = row.split("\t")
            pushes.append((sha, float(selector.rsplit("@{", 1)[1].removesuffix("}"))))
        return tuple(pushes)

    @cached_property
    def branches(self) -> WorkBranches:
        """One Git branch reader for this checkout during the progress frame."""
        return WorkBranches(self.path, reads=self.reads)

    @cached_property
    def check_notes(self) -> dict[str, tuple[CheckedCommit, ...]]:
        """The stored check results read so far, by commit."""
        return {}

    def stored(self, sha: str) -> tuple[CheckedCommit, ...]:
        if sha not in self.check_notes:
            self.check_notes[sha] = CheckedCommit.stored(self.path, sha)
        return self.check_notes[sha]

    def references(self, storage: StorageRule, owner: Thread) -> tuple[str, ...]:
        owned = tuple(f"refs/heads/{branch}"
                      for branch, paths in self.branches.worktrees().items()
                      if any(storage.owns_present_checkout(owner, checkout, self.reads)
                             for checkout in map(Path, paths)))
        return (*owned, *self.origin_refs)

    def commits(self, selected: CommitFilter, refs: tuple[str, ...],
                *excluded: str) -> Iterator[ProgressPoint]:
        """Newest problem commit across owned branches and retained origin references."""
        for commit in self.branches.history.commits(refs, *excluded, selected=selected):
            yield ProgressPoint(commit.sha, commit.at)
            return

    def checked_commits(self, order: CheckedProblemOrder, refs: tuple[str, ...],
                        *excluded: str) -> Iterator[ProgressPoint]:
        """A recorded check links a head even without a problem token in its title."""
        return (point for point in self.commits(EveryCommit(), refs, *excluded)
                if order.check.recorded_among(self.stored(point.sha)))

    def published(self, selected: CommitFilter) -> Iterator[ProgressPoint]:
        return self.commits(selected, self.origin_refs, *self.default_refs)

    @cached_property
    def edits(self) -> tuple[float, ...]:
        """When each uncommitted change in this checkout was last written; a deletion has none."""
        return self.branches.read_checkout().uncommitted_edits()

    def readings(self, source: ProgressSource, refs: tuple[str, ...]) -> DistanceReadings:
        """Read bounded recorded results; an absent remote default supplies no invented base."""
        if not self.default_refs:
            return DistanceReadings()
        readings: list[DistanceReading] = []
        for tip in self.read_commits(source.todo, refs, *self.default_refs):
            bases = self.branches.history.merge_base(tip.sha, self.default_reference)
            if not bases:
                raise WorkBranchError(f"Unrelated progress and main in {self.path}")
            base = bases[0]
            commits = [ProgressPoint(commit.sha, commit.at) for commit in islice(
                self.branches.history.commits((tip.sha,), base, first_parent=True),
                DistanceReadings.window)]
            points = [ProgressPoint(base, source.since), *reversed(commits)][-DistanceReadings.window:]
            readings.extend(reading for point in points for reading in self.recorded_distances(
                source.todo.order.checked(), base, point))
        return DistanceReadings(tuple(readings))

    def recorded_distances(self, order: CheckedProblemOrder, base: str,
                           point: ProgressPoint) -> Iterator[DistanceReading]:
        """Read the check run result; without a recorded result the distance is unknown."""
        for run in order.check.recorded_among(self.stored(point.sha)):
            touched = self.branches.changed(base, point.sha)
            yield DistanceReading(point.at, order.check.result.distance(run).plus(
                order.untouched(touched)), order.check.command)

    def pushes(self, selected: CommitFilter) -> Iterator[tuple[str, float]]:
        """Retained origin commits prove publication; their push reflog supplies its clock."""
        published = {point.sha for point in self.published(selected)}
        return ((sha, at) for sha, at in self.origin_pushes if sha in published)


class CheckoutReads(RepositoryReads):
    """Share repository histories and distinct worktree readers within one frame."""

    def __init__(self) -> None:
        super().__init__()
        self._checkouts: dict[Path, PresentCheckout] = {}
        self._branch_mains: dict[RepositoryName, str] = {}
        self._branch_facts: dict[Path, BranchDifference] = {}
        self._conflicts: dict[tuple[str, str], tuple[str, ...]] = {}

    def checkout(self, path: Path) -> PresentCheckout:
        """This read's one reader of the checkout at path."""
        path = path.resolve()
        return self._checkouts.setdefault(path, PresentCheckout(path, reads=self))

    def progress_checkout(self, path: Path) -> ProgressCheckout:
        """The checkout at path, or a retired one that holds no history: this read alone
        turns the filesystem's answer into the progress family."""
        if Checkout.git_roots(path):
            return self.checkout(path)
        return MissingCheckout(path)


    def branch_difference(self, path: Path) -> BranchDifference:
        """All consumers share each branch read and one main commit per repository."""
        path = path.resolve()
        if path not in self._branch_facts:
            reader = self.checkout(path).branches
            repository = RepositoryName(*reader.repository)
            if repository not in self._branch_mains:
                self._branch_mains[repository] = reader.origin_main
            self._branch_facts[path] = reader.difference(self._branch_mains[repository])
        return self._branch_facts[path]

    @property
    def captured_branch_paths(self) -> frozenset[Path]:
        """Captured branch membership, including worktrees retired since this cut."""
        return frozenset(self._branch_facts)

    def require_branch_difference(self, path: Path) -> BranchDifference:
        """Consume this cut's required branch input without opening another Git read."""
        path = path.resolve()
        if path not in self._branch_facts:
            raise WorkBranchError(f"Unprepared branch difference in {path}")
        return self._branch_facts[path]

    def branch_conflicts(self, checkout: Path, left: str, right: str) -> tuple[str, ...]:
        """The paths two commits cannot merge, read once per pair in this cut; a merge has
        no direction, so either order names the same answer."""
        pair = (min(left, right), max(left, right))
        if pair not in self._conflicts:
            self._conflicts[pair] = Repo.merge_conflicts(checkout, *pair)
        return self._conflicts[pair]

    def require_branch_conflicts(self, left: str, right: str) -> tuple[str, ...]:
        """Consume this cut's prepared merge answer without opening another Git read."""
        pair = (min(left, right), max(left, right))
        if pair not in self._conflicts:
            raise WorkBranchError(f"Unprepared merge of {left} and {right}")
        return self._conflicts[pair]


class ProgressRead(PullRequests, CheckoutReads):
    """One read of order progress: its GitHub facts and its checkouts' Git facts."""

    @classmethod
    def retaining(cls, previous: ProgressRead) -> Self:
        """Retain closed forge rows, advance identities and reacquire open check state."""
        refreshed = super().retaining(previous)
        refreshed._worktrees = {
            path: worktrees
            for path, worktrees in previous._worktrees.items()
            if path in refreshed._worktree_histories
            and refreshed._worktree_histories[path]
            is previous._worktree_histories.get(path)
        }
        refreshed._read = {
            identity: captured
            for identity, captured in previous._read.items()
            if captured.done() and captured.exception() is None
        }
        refreshed._open = dict(previous._open)
        refreshed._forge_at = time.time()
        repositories = tuple(dict.fromkeys((*previous._open, *previous._linked)))
        for repository in repositories:
            delta = PullRequests()
            changed = delta.updated_since(repository, previous._forge_at)
            changed_numbers = {row.number for row in changed}
            opened = set(refreshed._open.get(repository, ()))
            for row in changed:
                refreshed._read[repository, row.number] = delta._read[repository, row.number]
                if row.as_unmerged():
                    opened.add(row.number)
                else:
                    opened.discard(row.number)
            for number in opened - changed_numbers:
                refreshed._read.pop((repository, number), None)
            refreshed._open[repository] = tuple(sorted(opened))
        return refreshed

    def __init__(self, todos: Sequence[Todo] = ()) -> None:
        super().__init__(todos)
        self._progress: dict[str, OrderProgress] = {}
        self._forge_at = time.time()

    def unread(self, todos: Iterable[Todo], error: Exception) -> None:
        for todo in todos:
            directory = todo.order.checked().check.directory
            self._progress[todo.id] = UnreadProgress(f"Source read in {directory}: {error}")

    def progress(self, held: Sequence[Todo], registry: Registration, *,
                 snapshot: RegistrySnapshot | None = None) -> dict[str, OrderProgress]:
        """Each held order's progress, read once per frame however many readers ask."""
        self.register(held)
        for todo in held:
            if todo.id not in self._progress:
                self._progress[todo.id] = OrderProgress.read(
                    todo, registry, self, snapshot=snapshot,
                )
        return {todo.id: self._progress[todo.id] for todo in held}


@dataclass(frozen=True)
class PullRequestSource:
    """The forge facts of one order: its linked pull requests, read without any holder."""

    todo: Todo
    pulls: ProgressRead
    verified_commits: tuple[str, ...] = field(default=(), kw_only=True)

    @property
    def since(self) -> float:
        return self.todo.order.checked().at.recorded_at("An order")

    def requests(self, kind: type[ListedPullRequest]) -> list[PullRequest]:
        """Explicit PR references survive checkout removal or branch reuse."""
        return list(self.pulls.listed(self.todo.repo, kind, self.todo))


@dataclass(frozen=True)
class ProgressSource(PullRequestSource):
    """Problem progress across owned worktrees, shared Git history and retained PR identities."""

    checkout: ProgressCheckout
    committed: tuple[ProgressPoint, ...] = ()
    unpublished_commits: tuple[ProgressPoint, ...] = ()
    recorded_readings: DistanceReadings = DistanceReadings()
    worktrees: tuple[PresentCheckout, ...] = ()

    @classmethod
    def of(cls, todo: Todo, registry: Registration, pulls: ProgressRead, *,
           snapshot: RegistrySnapshot | None = None) -> Self:
        owner = (
            snapshot.require(todo.held().owner)
            if snapshot is not None
            else registry.require(todo.held().owner)
        )
        storage = registry.storage_rule
        owned = storage.checkout_paths(owner, pulls)
        candidates = (todo.order.checked().check.directory, *owned)
        path = next(iter(Checkout.git_roots(*candidates)), next(iter(owned), candidates[0]))
        checkout = pulls.progress_checkout(path)
        worktrees = tuple(pulls.checkout(path) for path in Checkout.git_roots(*owned))
        try:
            return cls.capture(todo, pulls, checkout, worktrees, storage, owner)
        except SOURCE_READ_FAILURES as failure:
            return cls(todo, pulls, UnreadCheckout(path, str(failure)), worktrees=worktrees)

    @classmethod
    def capture(cls, todo: Todo, pulls: ProgressRead, checkout: ProgressCheckout,
                worktrees: tuple[PresentCheckout, ...], storage: StorageRule,
                owner: Thread) -> Self:
        """Select owned refs once, then consume their logs within this capture."""
        checkout.require_read()
        refs = checkout.references(storage, owner)
        return cls.from_refs(todo, pulls, checkout, worktrees, refs)

    @classmethod
    def from_refs(cls, todo: Todo, pulls: ProgressRead, checkout: ProgressCheckout,
                  worktrees: tuple[PresentCheckout, ...], refs: tuple[str, ...]) -> Self:
        return cls(todo, pulls, checkout, committed=checkout.read_commits(todo, refs),
                   worktrees=worktrees)

    def commits(self) -> Iterator[ProgressPoint]:
        """Card rendering consumes captured points, never retained Git ref names."""
        self.checkout.require_read()
        return iter(self.committed)

    def published(self) -> Iterator[ProgressPoint]:
        return self.checkout.published(self.todo.named_commits)

    @cached_property
    def pushes(self) -> tuple[PushedProgress, ...]:
        return tuple(PushedProgress(sha[:9], at=at)
                     for sha, at in self.checkout.pushes(self.todo.named_commits))

    @cached_property
    def edited_at(self) -> tuple[float, ...]:
        """The newest uncommitted change in the holder's own checkouts: work no commit shows yet."""
        edited = tuple(edited for worktree in self.worktrees for edited in worktree.edits)
        return () if not edited else (max(edited),)

    @cached_property
    def moved_at(self) -> float:
        return max((self.since, *(commit.at for commit in self.commits()),
                    *(push.at for push in self.pushes), *self.edited_at))

    def readings(self) -> DistanceReadings:
        """Progress observation does not run the order's Check."""
        return self.recorded_readings


class MeasuredProgressSource(ProgressSource):
    """The board captures filtered commits and distances in the same failure boundary."""

    @classmethod
    def from_refs(cls, todo: Todo, pulls: ProgressRead, checkout: ProgressCheckout,
                  worktrees: tuple[PresentCheckout, ...], refs: tuple[str, ...]) -> Self:
        source = super().from_refs(todo, pulls, checkout, worktrees, refs)
        return replace(source,
                       unpublished_commits=checkout.unpublished_commits(todo, refs),
                       recorded_readings=checkout.readings(source, refs))


@dataclass(frozen=True)
class OrderProgress(DisclosedRecord, DeclaredFamily, affix="Progress"):
    """Where an order's work stands, derived on each read from its unit's checkout and PRs.

    Never stored: the checkout and GitHub are its owners."""

    @classmethod
    def read(cls, todo: Todo, registry: Registration, pulls: ProgressRead, *,
             snapshot: RegistrySnapshot | None = None) -> OrderProgress:
        """The first found member by its declared precedence; with none found, no commit yet."""
        return cls.from_source(MeasuredProgressSource.of(
            todo, registry, pulls, snapshot=snapshot,
        ))

    @classmethod
    def from_source(cls, source: ProgressSource) -> OrderProgress:
        members = cls.members_with(FoundProgress)
        try:
            source.checkout.require_read()
            return next((progress for member in members
                         for progress in member.observations(source)), NoCommitProgress())
        except SOURCE_READ_FAILURES as unread:
            return UnreadProgress(str(unread))

    def require_read(self) -> None:
        """A normal progress answer has no acquisition failure."""

    def unjudged(self, edits: Callable[[], int]) -> int:
        """A readable checkout counts its edits."""
        return edits()

    def readable_paths(self, paths: tuple[Path, ...]) -> tuple[Path, ...]:
        """These source roots may still qualify edit ownership in this progress cut."""
        return paths

    @property
    @abstractmethod
    def state(self) -> str: ...

    @property
    def line(self) -> str:
        return self.state + self.distance_readings().trend.projection

    def distance_readings(self) -> DistanceReadings:
        """The order's distance readings; progress that read no commit has none."""
        return DistanceReadings()

    def uncommitted_before(self, timestamp: float) -> tuple[float, ...]:
        """Only selected uncommitted progress can owe publication of an old edit."""
        return ()

    def waiting_on_install(self, todo: Todo) -> tuple[Todo, ...]:
        """The held order this progress leaves waiting on the fleet's install."""
        return ()

    def for_verdict(self) -> bool:
        return True

    def missing_merges(self, source: ProgressSource) -> tuple[MergedProgress, ...]:
        """Linked merges this progress incorrectly reports as no commit."""
        return ()

    def select_judgeable(self, read):
        """Include this order edit read only when the progress still admits a verdict."""
        return (replace(read, progress=self),)


@dataclass(frozen=True)
class FoundProgress(OrderProgress):
    """A state read finds in the checkout or on GitHub; the first declaration found wins."""

    @classmethod
    @abstractmethod
    def found(cls, source: ProgressSource) -> Iterator[Self]:
        """Each member of this class the source holds."""

    @classmethod
    def observations(cls, source: ProgressSource) -> Iterator[Self]:
        return cls.found(source)


@dataclass(frozen=True)
class NoCommitProgress(OrderProgress):
    def missing_merges(self, source: ProgressSource) -> tuple[MergedProgress, ...]:
        return tuple(MergedProgress.found(source))

    @property
    def state(self) -> str:
        return "no commit since the order"


@dataclass(frozen=True)
class UnreadProgress(OrderProgress):
    reason: str

    def require_read(self) -> None:
        raise WorkBranchError(self.reason)

    def unjudged(self, edits: Callable[[], int]) -> int:
        """The holder's card reports this checkout; a count must not fail the whole pass."""
        return 0

    def readable_paths(self, paths: tuple[Path, ...]) -> tuple[Path, ...]:
        return ()

    @property
    def state(self) -> str:
        return f"progress unread: {self.reason}"


class GitProgress(Moving, FoundProgress, declared_name=None):
    """Found progress whose activity includes the checkout's commits and pushes."""

    @classmethod
    def observations(cls, source: ProgressSource) -> Iterator[Self]:
        return (replace(progress, at=max(progress.at, source.moved_at))
                for progress in cls.found(source))


@dataclass(frozen=True)
class MergedProgress(FoundProgress):
    """The forge proves a linked merge; the order's run owns what still needs doing."""
    sha: str

    @classmethod
    def found(cls, source: PullRequestSource) -> Iterator[Self]:
        """Merged only once every linked request has merged; one still open holds the order."""
        commits = (() if source.requests(UnmergedListedPullRequest) else (
            *source.verified_commits,
            *(sha for pr in source.requests(MergedListedPullRequest)
              for sha in pr.merged_commits(source.since)),
        ))
        return (cls(sha) for sha in commits)

    @property
    def state(self) -> str:
        return f"merged as {self.sha[:9]}"

    def waiting_on_install(self, todo: Todo) -> tuple[Todo, ...]:
        return (todo,)

    def for_verdict(self) -> bool:
        return False

    def select_judgeable(self, read):
        return ()


@dataclass(frozen=True)
class OpenPrProgress(GitProgress):
    number: int
    head: str

    @classmethod
    def found(cls, source: ProgressSource) -> Iterator[Self]:
        return (cls(pr.number, pr.head[:9], at=pr.updated_at,
                    readings=source.readings()) for pr in source.requests(UnmergedListedPullRequest))

    @property
    def state(self) -> str:
        return f"PR #{self.number} open at {self.head}"


@dataclass(frozen=True)
class CommittedProgress(GitProgress):
    sha: str

    @classmethod
    def found(cls, source: ProgressSource) -> Iterator[Self]:
        return (cls(commit.sha[:9], at=commit.at, readings=source.readings())
                for commit in source.unpublished_commits)

    @property
    def state(self) -> str:
        return f"committed {self.sha} at {RecordedEventTime(self.at).clock()}, not pushed"


@dataclass(frozen=True)
class PushedProgress(CommittedProgress):
    """Pushed past the default branch, with no PR naming the order yet."""

    @classmethod
    def found(cls, source: ProgressSource) -> Iterator[Self]:
        moves = (*source.published(),
                 *(ProgressPoint(push.sha, push.at) for push in source.pushes))
        return (cls(move.sha[:9], at=move.at, readings=source.readings())
                for move in sorted(moves, key=lambda move: move.at, reverse=True)[:1])

    @property
    def state(self) -> str:
        return f"pushed {self.sha} at {RecordedEventTime(self.at).clock()}, no PR"


@dataclass(frozen=True)
class EditingProgress(Moving, NoCommitProgress, FoundProgress):
    """Uncommitted changes in the holder's own checkout: work is moving, nothing is delivered."""

    @classmethod
    def found(cls, source: ProgressSource) -> Iterator[Self]:
        return (cls(at=edited) for edited in source.edited_at)

    @property
    def state(self) -> str:
        return f"uncommitted edits at {RecordedEventTime(self.at).clock()}, no commit"

    def uncommitted_before(self, timestamp: float) -> tuple[float, ...]:
        return (self.at,) if self.at < timestamp else ()


class OwnsInstalledLine:
    """An order state whose own ``line`` is final without consulting the current installed build."""

    def installed_line(self, installed: InstalledBuild) -> str:
        """The board's line, read against the build its one read resolved."""
        return self.line


class UnclosedByMerge:
    """An order state that an observed PR merge does not close."""

    def closed_by_merge(
        self, todo: Todo, pulls: ProgressRead, checkout_base: Path
    ) -> tuple[Todo, ...]:
        return ()


@dataclass(frozen=True, kw_only=True)
class ProblemOrder(
    LifecycleCapability,
    DeclaredFamily,
    StorySource,
    affix="ProblemOrder",
):
    """A problem's order state; an unassigned finding is not a fabricated order."""

    @property
    def line(self) -> str:
        return "No order"

    @abstractmethod
    def installed_line(self, installed: InstalledBuild) -> str: ...

    @abstractmethod
    def closed_by_merge(
        self, todo: Todo, pulls: ProgressRead, checkout_base: Path
    ) -> tuple[Todo, ...]: ...

    def owed_claims(self) -> tuple[OrderClaim, ...]:
        """Claims that still await the teammate's verdict."""
        return ()

    def check_base(self, repo: Path) -> str:
        raise TodoError("This problem has no active checked order.")

    def occupies_holder(self) -> bool:
        """Whether this order still has work for the unit holding it."""
        return True

    def corrected(self, correction: CorrectOrderTodo) -> ProblemOrder:
        raise TodoError("Only an active checked order takes a correction.")

    def reopening(self) -> OrderCheckChange:
        raise TodoError("Only a recorded merged completion can be reopened.")

    finding: Annotated[ProblemFinding, WireOmitDefault()] = field(
        default_factory=UnlocatedProblemFinding
    )

    def source_repositories(self) -> tuple[RepositoryName, ...]:
        return tuple(dict.fromkeys(repository for declaration in self.declarations
                                   for repository in declaration.source_repositories()))

    @property
    def declarations(self) -> tuple[CheckedProblemOrder, ...]:
        return ()

    @property
    def pull_requests(self) -> tuple[PullRequestLink, ...]:
        """The pull requests this order's work holds; an unchecked order holds none."""
        return ()

    def holds_head(self, request: PullRequestHead) -> bool:
        return False

    def reissued(self, at: float) -> PendingProblemOrder:
        """This order sent again at ``at`` to a new owner, its first-call window kept."""
        raise TodoError("Only an undelivered order can change owner.")

    def checked(self) -> CheckedProblemOrder:
        raise TodoError("This problem has no checked order.")

    @property
    def phase(self) -> type[OrderPhase]:
        return UnplannedPhase

    def for_phase(self, phase: type[OrderPhase]) -> ProblemOrder:
        raise TodoError("Only a checked order can declare a plan phase.")

    @property
    def accepted(self) -> bool:
        return False

    def require_transfer(self, todo: Todo) -> None:
        raise TodoError("This problem cannot receive another order.")

    def require_reassignment(self, todo: Todo, proposed: Assignment) -> None:
        """Every reassignment is a transfer unless the order state says otherwise."""
        self.require_transfer(todo)

    def require_close(self):
        raise TodoError("Closing requires recorded installed application evidence.")

    def require_installation(self) -> None:
        raise TodoError("Check the delivered order before recording installation.")

    def require_withdrawal(self) -> None:
        raise TodoError("Only an open order can be withdrawn.")

    def withdrawals(self, todo: Todo) -> tuple[str, ...]:
        return ()

    def waiting_on_install(self, todo: Todo, read: dict[str, OrderProgress]) -> tuple[Todo, ...]:
        return ()

    def writes_source(self, todo: Todo, read: dict[str, OrderProgress]) -> bool:
        """Whether its holder's branch still owes source: no order outside delivery does."""
        return False

    def awaits_holder_run(self) -> bool:
        """Whether this order's next action belongs to its holder's application run."""
        return False

    def team_claims(self) -> tuple[OrderClaim, ...]:
        return ()

    def closing_artifact(self) -> str:
        raise TodoError("Only a delivered order has closing evidence.")

    def orphan_clearing(self, todo: Todo) -> str:
        """What clears this order once its holder is no longer registered."""
        return (f"no live teammate can deliver it; send it to a live teammate with `order send UNIT "
                f"ORDER.json` naming {todo.id}, or retire it with `order withdraw {todo.id}`")

    def linked(self, order: PendingProblemOrder) -> PendingProblemOrder:
        raise TodoError("This problem already has an order; drop it before linking another.")

    def folded(self, into: str, why: str) -> ProblemOrder:
        if self.items_with(Pending, self):
            raise TodoError("The problem has open orders; link or drop them first.")
        return FoldedProblemOrder(original=self, into=into, why=why)

    def blocks_incoming(self, todo):
        """Report whether this order occupies its holder against an uncovered incoming work item."""
        return (todo,)


class TransferableProblemOrder:
    """An order state that may still be transferred to another teammate."""

    def require_transfer(self, todo: Todo) -> None:
        """Delivery stage does not own unfinished work. The assignment command checks
        holder consent, receiver consent and the exact recorded revision.
        """


@dataclass(frozen=True, kw_only=True)
class UnorderedProblemOrder(OwnsInstalledLine, UnclosedByMerge, TransferableProblemOrder, ProblemOrder):

    def instructions(self, todo: Todo) -> str:
        return "\n".join((f"Problem: {todo.id}: {todo.text}",
                          *self.finding.instructions(), "No order"))

    def linked(self, order: PendingProblemOrder) -> PendingProblemOrder:
        return replace(order, finding=self.finding)


@dataclass(frozen=True, kw_only=True)
class FoldedProblemOrder(OwnsInstalledLine, UnclosedByMerge, ProblemOrder):
    original: ProblemOrder
    into: str
    why: str
    line: ClassVar[str] = "Folded"

    @property
    def phase(self) -> type[OrderPhase]:
        return self.original.phase

    @property
    def declarations(self) -> tuple[CheckedProblemOrder, ...]:
        return self.original.declarations

    def withdrawals(self, todo: Todo) -> tuple[str, ...]:
        return (f"{todo.id} folded into {self.into}: {self.why}",)

    def story(self) -> tuple[StoryLine, ...]:
        return self.original.story()


class DeliverySource(EvidenceRequirements, DeclaredFamily, affix="DeliverySource"):
    """The command's decoded source, before a commit reference is resolved in its repository."""

    @abstractmethod
    def delivery(self, todo: Todo, repo: Path, evidence: DeliveryEvidence) -> CheckedDelivery: ...

    def require_report(self) -> None:
        raise TodoError("Triage returns --seen REPORT, not a commit or operation.")


@dataclass(frozen=True)
class SourceCompletion(OrderCompletion, declared_name=None):
    """The command's undecided source and evidence; only the resolved delivery is recorded."""

    source: DeliverySource
    screenshot: str
    seen: str

    @cached_property
    def evidence(self) -> DeliveryEvidence:
        path = self.seen or self.screenshot
        return FileDeliveryEvidence(path) if path else NoDeliveryEvidence()

    def preparation_problems(self, todo: Todo) -> dict[str, str]:
        order = todo.order.checked()
        return order.scope.completion_problems(order.run, self)

    def resolved_delivery(self, todo: Todo) -> OrderDelivery:
        order = todo.order.checked()
        delivery: OrderDelivery = order.scope.delivery(todo, order.check.directory, self)
        return delivery


@dataclass(frozen=True)
class OrderScope[Delivery: OrderDelivery](DeclaredFamily, affix="Scope"):
    """What the teammate authorizes, including the delivery type at its boundary."""

    delivery_class: ClassVar[type[OrderDelivery]]

    def __init_subclass__(cls, **options):
        super().__init_subclass__(**options)
        cls.delivery_class = next(
            get_args(base)[0]
            for owner in cls.__mro__
            for base in get_original_bases(owner)
            if get_origin(base) is OrderScope
        )

    def edit_boundaries(
        self, rule: StorageRule, owner: Thread, todo: Todo,
        generation: GoalId, reads: RepositoryReads,
    ) -> frozenset[Path]:
        return frozenset()

    def source_locations(self) -> tuple[FileLine, ...]:
        """Non-authoring scopes add no implementation locations."""
        return ()

    def prepare_authority(self) -> None:
        """Local source and ordinary operation scopes carry no transport to validate."""

    def remote_authorities(self) -> tuple[RemoteTransportAuthority, ...]:
        """Local source and ordinary operation scopes grant no remote receiver writes."""
        return ()

    def require_references(self, roots: SourceRoots, revision: SourceRevision) -> None:
        """Triage has no implementation declarations to validate."""

    def recurrence_declarations(
        self, order: CheckedProblemOrder, where: FileLine, root: Path,
    ) -> tuple[Declaration, ...]:
        """Triage measures what nobody has diagnosed yet, so it has no restated fact to name."""
        return ()

    @abstractmethod
    def instructions(self, problem: str) -> tuple[str, ...]: ...

    def required_claims(
        self, delivery: Delivery, claims: tuple[ProgressClaim, ...], problem: str,
    ) -> tuple[ProgressClaim, ...]:
        """What proves this delivery: what the teammate supplied, the artifact it produced, and
        the commit it merged. A merged commit's claim is scoped to the problem that merged it,
        so the scope is built here, from the problem this order already names."""
        return (*claims, *delivery.evidence_claims(),
                *(MergedClaim(commit, ProblemScope(problem))
                  for commit in delivery.claim_commits()))

    @abstractmethod
    def completion_problems(self, run: OrderRun, request: SourceCompletion) -> dict[str, str]: ...

    @abstractmethod
    def delivery(self, todo: Todo, repo: Path, request: SourceCompletion) -> Delivery: ...

    @abstractmethod
    def completed(self, todo: Todo, delivery: Delivery) -> Todo: ...


class TriageScope(OrderScope[ReportDelivery]):
    def completion_problems(self, run: OrderRun, request: SourceCompletion) -> dict[str, str]:
        problems: dict[str, str] = {}
        with RecordProblems.collecting(problems, '--op', 'omit --op for a triage report'):
            request.source.require_report()
        screenshot = ({'--screenshot': 'Triage returns a report; fix: use --seen REPORT, not --screenshot.'}
                      if request.screenshot else {})
        seen = {} if request.seen else {'--seen': 'A triage order needs a report; fix: supply --seen REPORT.'}
        return problems | screenshot | seen

    def delivery(self, todo: Todo, repo: Path, request: SourceCompletion) -> ReportDelivery:
        return ReportDelivery(report=Path(request.seen).read_text())

    def instructions(self, problem: str) -> tuple[str, ...]:
        return ("Scope: triage; classify and report only. Do not edit source or deliver commits.",
                "Return the report to your teammate; do not open an implementation PR.")

    def required_claims(
        self, delivery: ReportDelivery, claims: tuple[ProgressClaim, ...], problem: str,
    ) -> tuple[ProgressClaim, ...]:
        del delivery, problem
        if claims:
            raise TodoError(
                "scope triage returns its report directly, not progress claims")
        return ()

    def completed(self, todo: Todo, delivery: ReportDelivery) -> Todo:
        todo.order.checked().run.require_closing(delivery.report)
        order = todo.order.checked().copy_as(ReportedProblemOrder, delivery=delivery)
        return DoneTodoState.closed(todo, order)


class CheckedWorkScope(OrderScope[CheckedDelivery], declared_name=None):
    """Checked delivery and completion shared by source fixes and bounded operations."""

    def completion_problems(self, run: OrderRun, request: SourceCompletion) -> dict[str, str]:
        return request.source.evidence_problems(request.evidence, run)

    def delivery(self, todo: Todo, repo: Path, request: SourceCompletion) -> CheckedDelivery:
        return request.source.delivery(todo, repo, request.evidence)

    def required_claims(
        self, delivery: CheckedDelivery, claims: tuple[ProgressClaim, ...], problem: str,
    ) -> tuple[ProgressClaim, ...]:
        """The delivery is the claim: its merged commit and artifact are assembled first, and
        only then must the completed set stand on one. Checking the caller's tuple instead made
        every ordinary fix completion call itself an unverifiable report."""
        required = super().required_claims(delivery, claims, problem)
        ProgressClaim.require_claimed(required, "delivered")
        return required

    def completed(self, todo: Todo, delivery: CheckedDelivery) -> Todo:
        return replace(todo, order=todo.order.delivered(delivery), revision=todo.revision + 1)


@dataclass(frozen=True)
class FixScope(CheckedWorkScope):
    shape: FixShape

    def edit_boundaries(
        self, rule: StorageRule, owner: Thread, todo: Todo,
        generation: GoalId, reads: RepositoryReads,
    ) -> frozenset[Path]:
        return rule.edit_boundaries(owner, todo.id, todo.repo,
                                    todo.order.source_repositories(), generation, reads)

    def source_locations(self) -> tuple[FileLine, ...]:
        return (*self.shape.parents, *self.shape.members)

    def require_references(self, roots: SourceRoots, revision: SourceRevision) -> None:
        self.shape.require_references(roots, revision)

    def recurrence_declarations(
        self, order: CheckedProblemOrder, where: FileLine, root: Path,
    ) -> tuple[Declaration, ...]:
        source = order.cited_revision
        return (order.owner.declaration(root, source), where.declaration(root, source))

    def instructions(self, problem: str) -> tuple[str, ...]:
        return ("Scope: " + self.declared_name, "Parents: " + ", ".join(p.to_wire() for p in self.shape.parents),
                "Members: " + ", ".join(m.to_wire() for m in self.shape.members),
                f"Open the PR with agent-comms-team order pr {problem} "
                "--title '<title>' --body-file <file>; Core records its link on this order.",
                "Record the teammate's delivery claim in Core before waiting for the teammate's "
                "verdict; a chat report does not change the order.")


@dataclass(frozen=True)
class OperationScope(CheckedWorkScope):
    """One named supported operation, not a source-authoring assignment."""
    operation: PlainText
    targets: tuple[Path, ...]

    def __post_init__(self) -> None:
        if not self.targets or any(not path.is_absolute() for path in self.targets):
            raise TodoError("An operation scope needs its exact absolute target paths.")

    def instructions(self, problem: str) -> tuple[str, ...]:
        return (
            "Scope: operation; " + self.operation.text,
            "Targets: " + ", ".join(str(path) for path in self.targets),
            "Use the supported operation and its own checks; this scope grants no source edits or direct live writes.",
            "Deliver --op with the retained check artifact; do not invent a source finding or installed evidence.",
        )

    def required_claims(
        self, delivery: CheckedDelivery, claims: tuple[ProgressClaim, ...], problem: str,
    ) -> tuple[ProgressClaim, ...]:
        delivery.require_operation()
        return super().required_claims(delivery, claims, problem)


@dataclass(frozen=True)
class RemoteOperationScope(OperationScope, RemoteTransportAuthority):
    """A non-authoring operation bound to reviewed SSH inputs and receiver roots."""

    transport: SshTransport

    def __post_init__(self) -> None:
        super().__post_init__()
        if any(len(path.parts) == 1 or '..' in path.parts for path in self.targets):
            raise TodoError(
                'Remote operation roots must exclude filesystem root and parent traversal.')

    def prepare_authority(self) -> None:
        asyncio.run(self.transport.require_configuration())

    def remote_authorities(self) -> tuple[RemoteTransportAuthority, ...]:
        return (self,)

    def instructions(self, problem: str) -> tuple[str, ...]:
        return (
            *self.transport.instructions(),
            *super().instructions(problem),
        )


@dataclass(frozen=True)
class RemoteCommandOperationScope(RemoteOperationScope):
    """Exact reviewed command bodies, executed by the existing bound SSH transport."""

    commands: frozenset[str]

    def __post_init__(self) -> None:
        super().__post_init__()
        if not self.commands or any(not command.strip() for command in self.commands):
            raise TodoError('Remote execution needs its actual nonempty command bodies.')

    def admits_command(self, host: str, command: str) -> bool:
        return host == self.transport.alias and command in self.commands

    def require_command(self, host: str, command: str, shell: tuple[str, ...], cwd: Path) -> None:
        if not self.admits_command(host, command):
            raise TodoError('Remote command differs from this operation declaration.')
        self.transport.require_shell(shell, cwd)

    def instructions(self, problem: str) -> tuple[str, ...]:
        return (
            *super().instructions(problem),
            'Remote command bodies (exact match; receiver roots do not sandbox these commands):',
            *sorted(self.commands),
        )


@dataclass(frozen=True)
class RequirementChangeScope(FixScope):
    """Edit to meet a changed requirement, not repair a previously required guarantee.

    The explanation records what the owner changed. Source checks, checks on
    the completed work and delivery are the same as for a fix.
    """

    change: PlainText

    def recurrence_declarations(
        self, order: CheckedProblemOrder, where: FileLine, root: Path,
    ) -> tuple[Declaration, ...]:
        return ()

    def instructions(self, problem: str) -> tuple[str, ...]:
        return (*super().instructions(problem), "Changed requirement: " + self.change.text)


@dataclass(frozen=True, kw_only=True)
class CheckedProblemOrder(CheckCorrectionSource, ProblemOrder, declared_name=None):
    """A checked order keeps its actual body, check and source location."""

    def require_linkable(self) -> None:
        """An order still taking work accepts another pull request."""

    def prepare_link(self, link: PullRequestLink) -> PullRequestAdoption:
        if link in self.pull_requests:
            return NewWorkPullRequestAdoption()
        return self.unrecorded_link(link)

    def unrecorded_link(self, link: PullRequestLink) -> PullRequestAdoption:
        return NewWorkPullRequestAdoption()

    def linked_to(self, link: PullRequestLink) -> Self:
        return replace(self, pull_requests=(*self.pull_requests, link))

    def unlinked(self, link: PullRequestLink) -> Self:
        """This order without ``link``; its state, id, check, run, edits and times stay."""
        if link not in self.pull_requests:
            raise TodoError(f"Order {self.id} does not link {link.url}; read it again.")
        return replace(self, pull_requests=tuple(
            kept for kept in self.pull_requests if kept != link))

    @property
    def installation_commits(self) -> tuple[str, ...]:
        return ()

    @property
    def installation_build(self) -> BuildIdentity:
        return RecordedBuildIdentity.installed()

    def installation(self) -> CommitInstallation:
        return self.installation_build.installation(
            self.installation_commits, self.check.directory
        )

    def require_installation(self) -> None:
        self.installation().require()

    def reviewed(self, works: str, artifact: str) -> ProblemOrder:
        raise TodoError("Source review completion requires a checked delivery.")

    def claimed(self, claim: OrderClaim) -> ClaimedProblemOrder:
        raise TodoError("Only a pending order can be claimed by its holder.")

    def review_verdicts(self) -> tuple[type[HeadVerdict], ...]:
        """Any order that holds a head takes a decision on it, or a reviewer's mark first."""
        return (
            ReviewedHeadVerdict,
            QualifiedHeadVerdict,
            RejectedHeadVerdict,
            UnderReviewHeadVerdict,
        )

    def under_review(self, record: OrderHeadReviewRecord) -> CheckedProblemOrder:
        """Only a claim owes a delivery verdict; elsewhere the head record is the whole mark."""
        return self

    def sent_back(self, reason: StrikeReason) -> CheckedProblemOrder:
        return self

    def in_declarations(self, declarations: tuple[Declaration, ...], root: Path) -> bool:
        return (any(declaration.holds(self.owner, root) for declaration in declarations)
                or self.finding.in_declarations(declarations, root))

    def recurs_within(
        self, declarations: tuple[Declaration, ...], root: Path, now: float,
    ) -> bool:
        return (self.at.since(now - 7 * 86400)
                and self.at.recorded_at("An earlier order") <= now
                and self.in_declarations(declarations, root))

    def checked(self) -> CheckedProblemOrder:
        return self

    @property
    def correction_source(self) -> CheckCorrectionSource:
        return self

    async def corrected_check(self, check: OrderCheck, checkout_base: Path) -> OrderCheckChange:
        return await self.correction_source.check_correction(self, check, checkout_base)

    @cached_property
    def cited_revision(self) -> SourceRevision:
        return CitedRevisions((*map(PullRequestHeadRevision, self.pull_requests), MainRevision()))

    def source_roots(self, project: TeamProject) -> SourceRoots:
        return OrderRoots(self.check.directory, project)

    def source_repositories(self) -> tuple[RepositoryName, ...]:
        """Companions are declared by qualified locations or explicit PR links."""
        locations = (self.owner, *self.finding.source_locations(), *self.scope.source_locations())
        return tuple(dict.fromkeys((
            *(link.repo for link in self.pull_requests),
            *(repository for location in locations
              for repository in location.repository.named_repositories()),
        )))

    def require_references(self, project: TeamProject) -> None:
        roots, revision = self.source_roots(project), self.cited_revision
        self.owner.require_exists(roots, revision)
        self.finding.require_references(roots, revision)
        self.scope.require_references(roots, revision)

    def check_refusals(self, worktrees: Path) -> str | None:
        """Send and correction use the check owner's clean-main acceptance rule."""
        try:
            with MalformedRecord.refusing('order.check'):
                self.require_writable()
                if self.check.directory.is_dir():
                    self.require_check_acceptance(self.check, worktrees)
        except MalformedRecord as error:
            return f'order.check: {error}; fix: supply a focused measurable command'
        return None

    def require_check_acceptance(self, check: OrderCheck, worktrees: Path) -> None:
        repo = check.directory
        Repo.git(repo, 'fetch', '-q', Repo.remote, 'main')
        check.require_acceptance(self.check_base(repo), worktrees)

    def require_wording(self) -> None:
        """Check fresh order prose, never reinterpret stored history or shell commands."""
        for text in (*self.edits, *self.banned, self.report, *self.run.instructions()):
            DirectiveText.require(text)

    def story(self) -> tuple[StoryLine, ...]:
        return (StoryLine(self.at, f"Ordered {self.id}: {self.owner.to_wire()}"),)

    @property
    def declarations(self) -> tuple[CheckedProblemOrder, ...]:
        return (self,)

    id: OrderId
    pull_requests: Annotated[tuple[PullRequestLink, ...], WireOmitDefault()] = ()
    owner: FileLine
    scope: OrderScope
    check: OrderCheck
    edits: tuple[str, ...]
    banned: tuple[str, ...]
    report: str
    at: EventTime
    first_call_deadline: EventTime
    corrections: Annotated[tuple[CorrectOrderTodo, ...], WireOmitDefault()] = ()
    run: OrderRun
    deletes: Annotated[OrderDeletion, WireOmitDefault()] = field(
        default_factory=NoOrderDeletion
    )
    serves: Annotated[type[OrderPhase], WireOmitDefault()] = UnplannedPhase
    created: Annotated[tuple[FileLine, ...], WireOmitDefault()] = ()

    def holds_head(self, request: PullRequestHead) -> bool:
        return PullRequestLink(request.repo, request.pr) in self.pull_requests

    def bound_in(self, project: CitationProject) -> Self:
        """This order with its check bound where it enters, from the CLI or a connector tool."""
        return replace(self, check=self.check.bound_in(project))

    @property
    def phase(self) -> type[OrderPhase]:
        return self.serves

    def for_phase(self, phase: type[OrderPhase]) -> CheckedProblemOrder:
        return replace(self, serves=phase)

    def __post_init__(self):
        problems = []
        if not self.edits or not self.banned:
            problems.append("edits and banned: fix: supply nonempty arrays of actions")
        if any(not text.strip() for text in (self.id, self.report, *self.edits, *self.banned)):
            problems.append("order text is empty; fix: supply nonempty id, report and actions")
        for check in (lambda: self.at.require_recorded("An order"),
                      lambda: self.first_call_deadline.require_recorded("A first-call deadline")):
            try:
                with MalformedRecord.refusing('order time'):
                    check()
            except MalformedRecord as error:
                problems.append(str(error))
        if problems:
            raise TodoError("\n".join(problems))

    NAMED_FILE: ClassVar[re.Pattern] = re.compile(r"([\w./-]+\.\w+):\d+")

    def require_transfer(self, todo: Todo) -> None:
        raise TodoError("Only an undelivered order can change owner.")

    def require_writable(self) -> None:
        for check in (self.check, *self.deletes.checks):
            check.require_writable()

    def delivery_rates(self) -> Iterator[tuple[str, float]]:
        """Undelivered orders provide no observed delivery duration."""
        return iter(())

    def untouched(self, touched: Collection[str]) -> int:
        """The numbered edits naming a file:line where ``touched`` changed none of those files."""
        def changed(name: str) -> bool:
            return any(path.endswith(name.lstrip("/")) or name.endswith("/" + path)
                       for path in touched)
        return sum(1 for edit in self.edits
                   if (named := self.NAMED_FILE.findall(edit)) and not any(map(changed, named)))

    def copy_as[Kind: ProblemOrder](self, kind: type[Kind], **evidence) -> Kind:
        return kind(**{item.name: getattr(self, item.name) for item in fields(kind)
                       if item.name not in evidence}, **evidence)

    def merged(self, sha: str) -> MergedProblemOrder:
        return self.copy_as(MergedProblemOrder, sha=sha)

    def closed_by_merge(
        self, todo: Todo, pulls: ProgressRead, checkout_base: Path
    ) -> tuple[Todo, ...]:
        try:
            repo = todo.repository
        except FailedGitCommand:
            return ()
        source = PullRequestSource(todo, pulls)
        return tuple(self.run.after_merge(todo, merged)
                     for merged in self.observed_merges(repo, source))

    def observed_merges(
        self, repo: Repo, source: PullRequestSource
    ) -> tuple[MergedProblemOrder, ...]:
        candidates = tuple(MergedProgress.found(source))
        checkout = source.pulls.checkout(repo.checkout)
        history = checkout.branches.history
        contained: set[str] = set()
        unresolved: list[MergedProgress] = []
        for merged in candidates:
            try:
                if history.contains(merged.sha, checkout.head):
                    contained.add(merged.sha)
            except UnavailableCommitError:
                unresolved.append(merged)
        if unresolved:
            Repo.require_commits(
                repo.checkout, repo.remote, *(merged.sha for merged in unresolved)
            )
            contained.update(
                merged.sha for merged in unresolved
                if repo.contains(merged.sha, checkout.head)
            )
        return tuple(self.merged(merged.sha) for merged in candidates
                     if merged.sha in contained)

    def open_pull_request(self, todo: Todo, source: Repo, title: str, body: str,
                          store: TodoStore, actor: ThreadIncarnation) -> PullRequestLink:
        """Create once; retain and return its nominal identity, never reparse our own URL."""
        todo.require_actor(actor, todo.held().generation)
        self.require_linkable()
        RecordPullRequest.require_repository(store.registry_cut().team_project,
                                             todo, source.github)
        created = subprocess.run(
            ("gh", "pr", "create", "--draft", "-R", source.github.to_wire(),
             "--title", title, "--body-file", "-"),
            input=body,
            cwd=source.checkout,
            capture_output=True, text=True, timeout=60)
        if created.returncode:
            raise TodoError(created.stderr.strip() or "Order pull request creation failed.")
        url = created.stdout.strip()
        try:
            link = PullRequestLink.created(source.github, url)
            store.apply(todo.id, RecordPullRequest.for_order(todo, actor, link))
        except (ValueError, TodoError, subprocess.SubprocessError) as error:
            raise TodoError(f"Created {url}, but recording its link failed: {error}. "
                             "Use order pr --existing; do not create another PR.") from error
        return link

    def work_instructions(self) -> tuple[str, ...]:
        return (f"Owner: {self.owner.to_wire()}",
                f"Check: {self.check.directory} :: {self.check.command}",
                *self.deletes.instructions(), *self.run.instructions(),
                *(f"{n}. {edit}" for n, edit in enumerate(self.edits, 1)),
                "Banned: " + "; ".join(self.banned), "Report: " + self.report,
                RuleFile.order_line())

    def instructions(self, todo):
        return "\n".join((f"Problem: {todo.id}: {todo.text}", *self.finding.instructions(),
            f"Order: {self.id}", *self.scope.instructions(todo.id),
            *self.work_instructions()))

    @property
    def delivered_type(self) -> type[DeliveredProblemOrder]:
        return DeliveredProblemOrder

    def delivered(self, delivery: CheckedDelivery):
        delivery.at.require_delivery()
        return self.copy_as(self.delivered_type, delivery=delivery)

    def installed(self, works: str, artifact: str, build: BuildIdentity) -> ProblemOrder:
        raise TodoError("Check the delivered order before recording installation.")

    def require_delivery(self, order_id: OrderId) -> None:
        raise TodoError("Only an open order can be delivered.")

    def require_checked(self, problem: str) -> None:
        """An installed claim stands on this order's recorded check result."""
        raise TodoError(f"An installed claim needs the recorded check result of {problem}; "
                         "its order has none.")

    def withdrawn(self, previous: Assignment, why: str, superseded_by: Successor) -> ProblemOrder:
        self.require_withdrawal()
        return self.copy_as(WithdrawnProblemOrder, previous=previous, why=why,
                            superseded_by=superseded_by)


@dataclass(frozen=True, kw_only=True)
class OpenProblemOrder(TransferableProblemOrder, CheckedProblemOrder, declared_name=None):
    """An active order keeps corrections and accepts its checked delivery by identity."""

    def corrected(self, correction: CorrectOrderTodo) -> OpenProblemOrder:
        return correction.corrected(self)

    def merged_link(self, link: PullRequestLink) -> MergedLink:
        """The merge this order recorded through ``link``; an unmerged order recorded none."""
        raise TodoError(f"Order {self.id} records no merge to take back.")

    def unmerged(self, link: PullRequestLink) -> OpenProblemOrder:
        raise TodoError(f"Order {self.id} records no merge to take back.")

    def require_delivery(self, order_id: OrderId) -> None:
        if self.id != order_id:
            raise TodoError("The order changed; refresh its state before delivering it.")

    def require_withdrawal(self) -> None:
        """Any open order can be retired with its reason, delivered or not: a delivered order
        whose holder is gone and whose run will never come otherwise sits on the board forever
        (2026-11-02: about 45 such orders hid the team's real state)."""


@dataclass(frozen=True, kw_only=True)
class AwaitingInstallationProblemOrder(OpenProblemOrder, declared_name=None):

    @property
    @abstractmethod
    def installed_type(self) -> type[InstalledEvidence]:
        """The installed member retaining this order's required evidence."""

    def installed(self, works: str, artifact: str, build: BuildIdentity) -> InstalledEvidence:
        self.run.require_closing(works)
        return self.copy_as(
            self.installed_type, works=works, artifact=artifact, application_build=build,
        )

    def waiting_on_install(self, todo: Todo, read: dict[str, OrderProgress]) -> tuple[Todo, ...]:
        return (todo,)

    def occupies_holder(self) -> bool:
        return False

    def orphan_clearing(self, todo: Todo) -> str:
        return (f"its work is done and waits on install; once installed, close it with "
                f"`order close {todo.id} --works WHAT-RAN --artifact FILE`")

    def blocks_incoming(self, todo):
        return ()


@dataclass(frozen=True, kw_only=True)
class MergedOrderBase(CommittedCheckSource, AwaitingInstallationProblemOrder, declared_name=None):
    """Shared merge identity and installation-line behavior for merged orders."""
    sha: str

    @property
    def check_commit(self) -> str:
        return self.sha

    def superseded_links(self, order: CheckedProblemOrder) -> tuple[MergedLink, ...]:
        return self.publication_links(order)

    def check_base(self, repo: Path) -> str:
        return f'{self.sha}^1'

    @property
    def line(self) -> str:
        return self.run.merged_line(f"at {self.sha[:9]}")

    def installed_line(self, installed: InstalledBuild) -> str:
        """The installed build, not the merge, says whether the install is still owed."""
        return self.run.merged_line(
            installed.containing(self.installation_commits, self.check.directory).merged_state)

    def closed_in(self, todo: Todo) -> Todo:
        return DoneTodoState.closed(todo, self)

    def unrecorded_link(self, link: PullRequestLink) -> PullRequestAdoption:
        repository = Repo.of(self.check.directory)
        if link.repo != repository.github:
            raise TodoError("A late link must name the repository of the observed merge.")
        merged = tuple(
            request for row in ProgressRead().query(link.repo, (link.number,))
            for request in row.as_merged()
        )
        if len(merged) != 1 or not repository.contains(merged[0].merge.oid, self.sha):
            raise TodoError("A late link must already be merged into the order's observed source.")
        return ObservedPullRequestAdoption(self, link)

    def require_linkable(self) -> None:
        raise TodoError(f"Order {self.id} merged as {self.sha[:9]}; its pull requests are closed. "
                         "Ask the teammate for a send-back before opening or linking another PR.")

    def merged_link(self, link: PullRequestLink) -> MergedLink:
        return MergedLink(link, self.unlinked(link).sha)

    def unmerged(self, link: PullRequestLink) -> PendingProblemOrder:
        """Pending again under its own id, check, run, edits and times, without ``link``."""
        return self.unlinked(link).copy_as(PendingProblemOrder)

    def reopening(self) -> OrderCheckChange:
        """Retain earlier publications as corrections, not fresh completion claims."""
        return ReopenedOrderCheck(tuple(self.merged_link(link) for link in self.pull_requests))

    def waiting_in(self, todo: Todo) -> Todo:
        return (todo if todo.order == self
                else replace(todo, order=self, revision=todo.revision + 1))

    def closed_by_merge(
        self, todo: Todo, pulls: ProgressRead, checkout_base: Path
    ) -> tuple[Todo, ...]:
        return (self.run.after_merge(todo, self),)

    def observed_merges(
        self, repo: Repo, source: PullRequestSource
    ) -> tuple[MergedProblemOrder, ...]:
        return (self,)

    def require_close(self) -> None:
        self.run.require_merge_close()

    def awaits_holder_run(self) -> bool:
        # This is current installation state, not validation of an older proof.
        return InstalledBuild.read().containing(
            self.installation_commits, self.check.directory,
        ).awaits_holder(self.run)

    @property
    def installation_commits(self) -> tuple[str, ...]:
        return (self.sha,)

    @property
    def delivered_type(self) -> type[MergedDeliveredProblemOrder]:
        return MergedDeliveredProblemOrder

    @property
    def installed_type(self) -> type[InstalledMergedProblemOrder]:
        return InstalledMergedProblemOrder

    def closing_artifact(self) -> str:
        raise TodoError("A merged order records no delivered run; pass --artifact FILE "
                         "showing the run on the installed build.")


@dataclass(frozen=True, kw_only=True)
class DeliverableProblemOrder(OwnsInstalledLine, FreshMainCheck, OpenProblemOrder, declared_name=None):
    """Pending work and a holder's claim both await the teammate's delivery verdict."""

    def writes_source(self, todo: Todo, read: dict[str, OrderProgress]) -> bool:
        """Until its PR merges; a merged order's proof run writes no source."""
        return read[todo.id].for_verdict()

    def sent_back(self, reason: StrikeReason) -> PendingProblemOrder:
        return self.fresh_order(time.time(), (*self.edits, reason.text))

    def fresh_order(self, at: float, edits: tuple[str, ...]) -> PendingProblemOrder:
        window = (self.first_call_deadline.recorded_at("A first-call deadline")
                  - self.at.recorded_at("An order"))
        return self.copy_as(
            PendingProblemOrder, id=OrderId.mint(), at=RecordedEventTime(at),
            first_call_deadline=RecordedEventTime(at + window), edits=edits,
        )

    def closed_by_merge(
        self, todo: Todo, pulls: ProgressRead, checkout_base: Path
    ) -> tuple[Todo, ...]:
        """An undelivered order whose check already passes on fresh main is already fixed:
        it merges at that main commit, never reissued.
        """
        merged = super().closed_by_merge(todo, pulls, checkout_base)
        if merged:
            return merged
        repo = self.check.directory
        try:
            main = Repo.git(
                repo, "rev-parse", f"{FreshMainCheck.check_base(self, repo)}^{{commit}}"
            ).strip()
        except FailedGitCommand:
            return ()
        ran = self.check.at(main, self.check.directory, checkout_base)
        try:
            self.check.result.require(ran)
        except (OrderCheckFailedError, ValueError):
            return ()
        source = PullRequestSource(todo, pulls, verified_commits=(main,))
        return tuple(self.run.after_merge(todo, merged)
                     for merged in self.observed_merges(todo.repository, source))


@dataclass(frozen=True, kw_only=True)
class PendingProblemOrder(Pending, DeliverableProblemOrder):
    id: OrderId = field(default_factory=OrderId.mint)
    at: EventTime = field(default_factory=lambda: RecordedEventTime(time.time()))
    first_call_deadline: EventTime = field(
        default_factory=lambda: RecordedEventTime(time.time() + 120))

    def carrying(self, links: Iterable[PullRequestLink]) -> Self:
        """This order holding the problem's pull requests too, so its cites stand on their heads."""
        carried = tuple(link for link in dict.fromkeys(links) if link not in self.pull_requests)
        return replace(self, pull_requests=(*self.pull_requests, *carried)) if carried else self

    def reissued(self, at: float) -> PendingProblemOrder:
        return self.fresh_order(at, self.edits)

    def claimed(self, claim: OrderClaim) -> ClaimedProblemOrder:
        return self.carrying((claim.pull_request,)).copy_as(ClaimedProblemOrder, claim=claim)

    line: ClassVar[str] = "Open"

    def waiting_on_install(self, todo: Todo, read: dict[str, OrderProgress]) -> tuple[Todo, ...]:
        """An undelivered order waits on install once its PR merged."""
        return read[todo.id].waiting_on_install(todo)


@dataclass(frozen=True, kw_only=True)
class ReopenedProblemOrder(UnclosedByMerge, PendingProblemOrder):
    """Partial publications stay work until their requested review is recorded."""


@dataclass(frozen=True, kw_only=True)
class DroppedProblemOrder(UnorderedProblemOrder, CheckedProblemOrder):
    replacing_message: str
    line: ClassVar[str] = "Dropped for a newer order"


class ClaimReviewer(DeclaredFamily, affix="ClaimReviewer"):
    """Who receives a claim, separately from who consented to its assignment."""

    @abstractmethod
    def identity(self, todo: Todo) -> ThreadIncarnation: ...

    def target(self, todo: Todo) -> IncarnationThreadTarget:
        return IncarnationThreadTarget(self.identity(todo))


@dataclass(frozen=True)
class AssignedClaimReviewer(ClaimReviewer):
    def identity(self, todo: Todo) -> ThreadIncarnation:
        return todo.held().consent.assigned_reviewer(todo)


@dataclass(frozen=True)
class SelectedClaimReviewer(ClaimReviewer):
    incarnation: ThreadIncarnation

    def identity(self, todo: Todo) -> ThreadIncarnation:
        return self.incarnation


@dataclass(frozen=True)
class OrderClaim:
    """The holder's assertion, not the teammate's verified delivery."""

    pull_request: PullRequestLink
    head: Annotated[str, GitCommitText]
    message: Message
    reviewer: Annotated[ClaimReviewer, WireOmitDefault()] = AssignedClaimReviewer()

    def __post_init__(self) -> None:
        GitCommitText.decode(self.head)
        if not self.message.body.strip():
            raise TodoError("A delivery claim needs its report text.")

    def moved_by(self, claim: OrderClaim) -> bool:
        """Whether ``claim`` is this delivery pushed again: its own pull request, a new head."""
        return claim.pull_request == self.pull_request and claim.head != self.head

    def resumed_by(
        self, pull_request: PullRequestLink, head: str, report: str,
        reviewer: ClaimReviewer = AssignedClaimReviewer(),
    ) -> bool:
        """Only the identical deliver call resumes this claim's publication."""
        return (self.pull_request, self.head, self.message.body, self.reviewer) == (
            pull_request, head, report, reviewer)

    def request(self) -> PullRequestHead:
        return PullRequestHead(self.pull_request.repo, self.pull_request.number, self.head)

    @classmethod
    def for_order(
        cls, todo: Todo, actor: ThreadIncarnation, pull_request: PullRequestLink, head: str,
        report: str, answers: tuple[MessageReference, ...], *,
        reviewer: ClaimReviewer = AssignedClaimReviewer(),
    ) -> OrderClaim:
        return cls(
            pull_request, head,
            Message(actor.name, reviewer.identity(todo).name, report, InfoKind, answers=answers),
            reviewer=reviewer,
        )


@dataclass(frozen=True, kw_only=True)
class ClaimedOrderBase(BranchPointCheck, DeliverableProblemOrder, declared_name=None):
    claim: OrderClaim

    @property
    def line(self) -> str:
        return "Claimed by the teammate, waiting on the teammate's verdict"

    @property
    def work_commit(self) -> str:
        return self.claim.head

    def check_base(self, repo: Path) -> str:
        WorkBranches(repo).fetch_pull_request(self.claim.pull_request.number, self.claim.head)
        return super().check_base(repo)

    def team_claims(self) -> tuple[OrderClaim, ...]:
        return (self.claim,)

    def claimed(self, claim: OrderClaim) -> ClaimedProblemOrder:
        """The holder pushed again: the claim follows its pull request to the new head, so the
        verdict lands on what is there now. On 2026-11-10 P1446's claim froze on its first head
        after three more commits landed, and the board kept asking for a verdict on code
        nobody was shipping."""
        if not self.claim.moved_by(claim):
            raise TodoError("Only a pending order can be claimed by its holder; a claimed one "
                            "takes only a new head of its own pull request, "
                            f"{self.claim.pull_request}.")
        return replace(self, claim=claim)

    def closed_by_merge(
        self, todo: Todo, pulls: ProgressRead, checkout_base: Path
    ) -> tuple[Todo, ...]:
        merged = super().closed_by_merge(todo, pulls, checkout_base)
        if merged:
            return merged
        if any(
            request.number == self.claim.pull_request.number
            for request in pulls.listed(todo.repo, ClosedListedPullRequest, todo)
        ):
            return (
                replace(
                    todo, order=self.fresh_order(time.time(), self.edits),
                    revision=todo.revision + 1,
                ),
            )
        return ()

    def under_review(self, record: OrderHeadReviewRecord) -> ReviewingProblemOrder:
        return self.copy_as(ReviewingProblemOrder, review=record)


@dataclass(frozen=True, kw_only=True)
class ClaimedProblemOrder(ClaimedOrderBase):
    def owed_claims(self) -> tuple[OrderClaim, ...]:
        return (self.claim,)


@dataclass(frozen=True, kw_only=True)
class ReviewingProblemOrder(ClaimedOrderBase):
    """A claim carrying its latest linked head review, pending or decided."""

    review: OrderHeadReviewRecord

    @property
    def line(self) -> str:
        return self.review.verdict.description(
            self.review.actor.name,
            f"#{self.review.request.pr} at {self.review.request.head[:9]}",
        )

    @property
    def work_commit(self) -> str:
        return self.review.request.head


@dataclass(frozen=True, kw_only=True)
class MergedProblemOrder(MergedOrderBase):
    """The checked order installed by a merge, with its actual merge identity."""

    def require_checked(self, problem: str) -> None:
        for recorded in self.check.recorded(self.check_commit, self.check.directory):
            self.check.result.require(recorded)
            return
        super().require_checked(problem)


@dataclass(frozen=True, kw_only=True)
class DeliveredOrderBase(AwaitingInstallationProblemOrder, declared_name=None):
    delivery: OrderDelivery

    @property
    def correction_source(self) -> CheckCorrectionSource:
        return self.delivery

    def check_base(self, repo: Path) -> str:
        return self.delivery.check_base(repo)

    @property
    def line(self) -> str:
        """Without a build to ask, this says what was delivered and claims nothing about
        whether it is installed; ``installed_line`` is the reading that knows."""
        return f"Delivered: {self.delivery.line}"

    def installed_line(self, installed: InstalledBuild) -> str:
        """The installed build, not this order, says whether the install is still owed.

        Both halves already had owners and this line used neither: the delivery owns which
        commits it installs (OrderDelivery.installation_commits) and each CommitInstallation
        member owns the words for its answer (merged_state). Spelling "waiting on install"
        here instead told Tristan's board that P42 and P48 awaited an install whose commits
        were already in the running build."""
        answer = installed.containing(self.installation_commits, self.check.directory)
        return f"{self.line}, {answer.merged_state}"

    def delivery_rates(self) -> Iterator[tuple[str, float]]:
        yield self.id, (
            self.delivery.at.recorded_at("A delivery") - self.at.recorded_at("An order")
        ) / len(self.edits)

    def story(self) -> tuple[StoryLine, ...]:
        return (*super().story(), *self.delivery.story())

    def reviewed(self, works: str, artifact: str) -> ProblemOrder:
        self.run.require_closing(works)
        self.run.require_artifact(artifact)
        return self.copy_as(ReviewedProblemOrder, works=works, artifact=artifact)

    def delivered(self, delivery):
        return replace(self, delivery=self.delivery.reproved(delivery))

    def closing_artifact(self) -> str:
        return self.delivery.closing_artifact()

    @property
    def installation_commits(self) -> tuple[str, ...]:
        return self.delivery.installation_commits

    @property
    def installation_build(self) -> BuildIdentity:
        return self.delivery.installation_build

    def merged(self, sha: str) -> MergedProblemOrder:
        return self.copy_as(MergedDeliveredProblemOrder, sha=sha)

    @property
    def installed_type(self) -> type[InstalledProblemOrder]:
        return InstalledProblemOrder

    def require_checked(self, problem: str) -> None:
        """The delivery passed the order's check, so its result is recorded."""


@dataclass(frozen=True, kw_only=True)
class DeliveredProblemOrder(DeliveredOrderBase):
    def observed_merges(
        self, repo: Repo, source: PullRequestSource
    ) -> tuple[MergedProblemOrder, ...]:
        return super().observed_merges(repo, replace(
            source, verified_commits=(*source.verified_commits, *self.delivery.merged_commits(repo)),
        ))


@dataclass(frozen=True, kw_only=True)
class MergedDeliveredProblemOrder(DeliveredProblemOrder, MergedOrderBase):
    """The observed merge keeps its already checked delivery."""

    # Installation follows the observed merge and current build, not a pre-merge delivery proof.
    installation_commits = MergedOrderBase.installation_commits
    installation_build = MergedOrderBase.installation_build

    @property
    def installed_type(self) -> type[InstalledMergedDeliveredProblemOrder]:
        return InstalledMergedDeliveredProblemOrder


@dataclass(frozen=True, kw_only=True)
class OwesNoInstall(OwnsInstalledLine):
    """An order that owes no installation: it reports its own line, closes as it is and waits on no build."""

    def require_close(self) -> None:
        pass

    def waiting_on_install(self, todo: Todo, read: dict[str, OrderProgress]) -> tuple[Todo, ...]:
        return ()


@dataclass(frozen=True, kw_only=True)
class ReportedProblemOrder(OwesNoInstall, DeliveredOrderBase):
    """A triage answer is complete when returned, with no fictitious installation."""

    delivery: ReportDelivery
    line: ClassVar[str] = "Report returned"

    def observed_merges(
        self, repo: Repo, source: PullRequestSource
    ) -> tuple[MergedProblemOrder, ...]:
        return ()


@dataclass(frozen=True, kw_only=True)
class CompletedRunEvidence(OwesNoInstall, CheckedProblemOrder, declared_name=None):
    """Recorded completion evidence, shared by source review and installed runs."""
    works: str
    artifact: str
    @property
    def accepted(self) -> bool:
        return True

    def __post_init__(self) -> None:
        super().__post_init__()
        if not self.works.strip() or not self.artifact.strip():
            raise TodoError("Describe what worked and name its artifact file.")


@dataclass(frozen=True, kw_only=True)
class InstalledEvidence(CompletedRunEvidence, declared_name=None):
    """Actual installed application evidence, independent of later builds."""
    line: ClassVar[str] = "Installed"
    application_build: Annotated[BuildIdentity, WireOmitDefault()] = field(
        default_factory=UnrecordedBuildIdentity,
    )

    @property
    def installation_build(self) -> BuildIdentity:
        return self.application_build

    def installation(self) -> CommitInstallation:
        return self.application_build.require_application().containing(
            self.installation_commits, self.check.directory,
        )

    def installed(self, works: str, artifact: str, build: BuildIdentity) -> Self:
        if (works, artifact, build) != (self.works, self.artifact, self.application_build):
            raise TodoError("The order already records different installed evidence.")
        return self


@dataclass(frozen=True, kw_only=True)
class InstalledProblemOrder(InstalledEvidence, DeliveredProblemOrder):
    def merged(self, sha: str) -> MergedProblemOrder:
        return self.copy_as(InstalledMergedDeliveredProblemOrder, sha=sha)


@dataclass(frozen=True, kw_only=True)
class InstalledMergedProblemOrder(InstalledEvidence, MergedProblemOrder):
    """The installed merge and the recorded run share the same evidence behavior."""

    @property
    def delivered_type(self) -> type[InstalledMergedDeliveredProblemOrder]:
        return InstalledMergedDeliveredProblemOrder


@dataclass(frozen=True, kw_only=True)
class InstalledMergedDeliveredProblemOrder(
    InstalledProblemOrder, InstalledMergedProblemOrder, MergedDeliveredProblemOrder,
):
    """The installed merge retains its checked delivery and recorded run."""


@dataclass(frozen=True, kw_only=True)
class ReviewedEvidence(CompletedRunEvidence, declared_name=None):
    """Source-backed review evidence makes no installation claim."""
    line: ClassVar[str] = "Reviewed, not installed"

    def reviewed(self, works: str, artifact: str) -> Self:
        if (works, artifact) != (self.works, self.artifact):
            raise TodoError("The order already records different review evidence.")
        return self


@dataclass(frozen=True, kw_only=True)
class ReviewedProblemOrder(ReviewedEvidence, DeliveredProblemOrder):
    def merged(self, sha: str) -> MergedProblemOrder:
        return self.copy_as(ReviewedMergedDeliveredProblemOrder, sha=sha)


@dataclass(frozen=True, kw_only=True)
class ReviewedMergedDeliveredProblemOrder(ReviewedProblemOrder, MergedDeliveredProblemOrder):
    """An observed merge keeps its source review without becoming installed."""


@dataclass(frozen=True)
class MeasuredReview:
    """When the teammate first reviews an order, from a snapshot's distinct delivered-order
    observations; never another duration store, never a due time shown to the unit."""

    rates: tuple[float, ...]

    @classmethod
    def read(cls, store: TodoStore) -> MeasuredReview:
        rates = {
            identity: rate
            for todo in store._select("1", ())
            for order in todo.order_history
            for identity, rate in order.delivery_rates()
        }
        return cls(tuple(rates.values()))

    @cached_property
    def seconds_per_edit(self) -> float:
        return median(self.rates)

    @property
    def summary(self) -> str:
        if not self.rates:
            return "Measured median: unavailable (0 delivered orders); minimum 2 minutes"
        return (f"Measured median: {self.seconds_per_edit:g} seconds per edit "
                f"from {len(self.rates)} delivered orders")

    def review_at(self, order: CheckedProblemOrder) -> RecordedEventTime:
        seconds = self.seconds_per_edit * len(order.edits) if self.rates else 0
        at = order.at.recorded_at("An order")
        return RecordedEventTime(ceil((at + max(120, seconds)) / 60) * 60)


@dataclass(frozen=True, kw_only=True)
class WithdrawnProblemOrder(OwnsInstalledLine, CheckedProblemOrder):
    """An order the team retired with its reason, delivered or not; it strikes no one, and its
    history keeps whatever it delivered."""

    previous: Assignment
    why: str
    superseded_by: Annotated[Successor, WireOmitDefault()] = NoSuccessor()
    line: ClassVar[str] = "Withdrawn"

    def recurs_within(
        self, declarations: tuple[Declaration, ...], root: Path, now: float,
    ) -> bool:
        return False

    def require_close(self) -> None:
        """Retiring an erroneous order does not claim installed work."""

    def withdrawals(self, todo: Todo) -> tuple[str, ...]:
        return (f"{todo.id}: order {self.id} withdrawn from {self.previous.owner}, "
                f"no strike: {self.why}{self.superseded_by.withdrawal_note()}",)


@dataclass(frozen=True)
class Hunt(DeclaredFamily, affix="Hunt"):
    where: FileLine
    why: str
    at: EventTime

    def __post_init__(self):
        if len(self.why.split()) < 10:
            raise TodoError("Describe the inspected code and verdict in ten or more words.")
        self.at.require_recorded("A hunt")

    def require_maintainer(self, store: TodoStore, actor: ThreadIncarnation) -> None:
        """Validate source references before recording shared inspection evidence."""


@dataclass(frozen=True)
class CleanHunt(Hunt):
    pass


@dataclass(frozen=True)
class OrderedHunt(Hunt):
    sent: str

    def require_maintainer(self, store: TodoStore, actor: ThreadIncarnation) -> None:
        super().require_maintainer(store, actor)
        if not any(todo.id == self.sent
                   for todo in store.held_orders()):
            raise TodoError("The hunt must name a current shared order.")


class TodoStoreRows(StoreRows):
    """The tables of TodoStore; each row declares itself one."""


@dataclass(frozen=True)
class HuntRecord(TodoStoreRows, TypedTable):
    id: Annotated[HuntId, Column(primary_key=True)]
    teammate: Annotated[ThreadIncarnation, Column(index=True)]
    hunt: Hunt


class ClaimPublicationUnavailable(TodoError):  # noqa: N818 - domain-specific refusal outcome
    """The Todo saved a delivery claim and its publication could not be completed; the bus
    may or may not already hold the original."""

    def __init__(self, problem: str, claim: OrderClaim) -> None:
        self.problem = problem
        self.claim = claim
        super().__init__(
            f"{problem}'s claim of {claim.head} (message {claim.message.message_id}) is saved, "
            "but its publication to the teammate could not be completed. Repeat the same "
            "comms_order_deliver call, with the same pull request, head and report: it "
            "publishes the claim once, or returns the original if it is already on the bus.")


class NotWorkMaintainer(TodoError):
    """The caller has neither shared maintenance nor this holder's representation."""

    def __init__(self, current: Todo, actor: ThreadIncarnation) -> None:
        self.current = current
        self.actor = actor
        super().__init__(
            f"{actor.name} cannot maintain {current.id}; "
            "use an independent colleague or the current holder's bound caller."
        )


class TodoHolder(ABC):
    """Current, released and absent holders own their assignment behaviour."""

    def record_review(self, goals: ProblemGoals, current: Todo,
                      operation: RecordOrderHeadVerdict) -> None:
        goals.todos.apply(current.id, operation.prepare(goals, current))

    def held(self, current: Todo) -> Assignment:
        raise TodoError(f"{current.id} has no open order.")

    @abstractmethod
    def previous_assignment(self) -> Assignment: ...

    def strike_count(self, facts: StoryFacts) -> int:
        return sum(count.total for count in facts.strike_totals)

    def owned_by(self, actor: ThreadIncarnation, generation: GoalId) -> bool:
        return False

    def represented_by(self, actor: ThreadIncarnation) -> bool:
        return False

    def require_release(self, actor: ThreadIncarnation, current: Todo,
                        snapshot: RegistrySnapshot) -> None:
        """Unheld work has no current holder whose consent could be bypassed."""

    def proposed_assignment(self, proposed: Assignment) -> Assignment:
        return proposed

    @abstractmethod
    def require_trace(self, owner: str, traced: SourceReference) -> None: ...

    def successor(self, proposed: Assignment, current: Todo) -> Assignment:
        return proposed

    def current_assignments(self) -> tuple[Assignment, ...]:
        return ()

    def last_known(self, history: TodoHistory, problem: str) -> TodoHolder:
        return next(iter(history.events(problem, ReleaseTodo, limit=1, descending=True)), self)

    def retained_assignments(self, current: Todo, pulls: PullRequests) -> tuple[Assignment, ...]:
        return ()

    def restored(self, current: Todo) -> Todo:
        """A current or absent holder has no released assignment to restore."""
        return current

    def after_void(self, voided: Todo) -> Todo:
        """A void changes no holder unless the holder state was made by the voided strikes."""
        return voided


class NoTodoHolder(TodoHolder):
    def previous_assignment(self) -> Assignment:
        raise TodoError("Problem has no previous holder.")

    def require_trace(self, owner: str, traced: SourceReference) -> None:
        pass


class HolderConsent(ABC):
    """Where an assignment came from, which decides whether its holder must be free for it."""

    @abstractmethod
    def require(self, incoming: IncomingWork, db: sqlite3.Connection, unit: ThreadIncarnation,
                snapshot: RegistrySnapshot) -> None: ...

    @abstractmethod
    def answered(self, todo: Todo) -> tuple[MessageId, ...]:
        """The order message a delivery of this work answers."""

    @abstractmethod
    def assigned_reviewer(self, todo: Todo) -> ThreadIncarnation:
        """Who reviews a delivery when the deliver call names nobody."""


class HandedWork(HolderConsent):
    """Work a colleague hands over: a busy holder refuses it unless it belongs to held work."""

    def require(self, incoming: IncomingWork, db: sqlite3.Connection, unit: ThreadIncarnation,
                snapshot: RegistrySnapshot) -> None:
        incoming.require_free(db, unit, snapshot)

    def answered(self, todo: Todo) -> tuple[MessageId, ...]:
        return (todo.latest_message.message_id,)

    def assigned_reviewer(self, todo: Todo) -> ThreadIncarnation:
        return todo.held().parent_identity


class SelfFiledWork(HolderConsent):
    """Work the holder files for itself beside what it holds: filing it is the consent, so
    every PR it has in flight can have its board row."""

    def require(self, incoming: IncomingWork, db: sqlite3.Connection, unit: ThreadIncarnation,
                snapshot: RegistrySnapshot) -> None:
        pass

    def answered(self, todo: Todo) -> tuple[MessageId, ...]:
        """Nobody sent this order, so its delivery answers no message."""
        return ()

    def assigned_reviewer(self, todo: Todo) -> ThreadIncarnation:
        """The assigner is the holder, and nobody reviews their own delivery."""
        raise TodoError(f"{todo.id} is self-filed: name its reviewer with `reviewer` "
                        "(an independent teammate's name and birth).")


@dataclass(frozen=True)
class IncomingWork:
    """The problems one order hands a unit, decided together under one Todo transaction.

    Its group is the problems the command names and any problem already held under the same
    order, so work inside it joins or replaces that order and anything else is other work.
    Only the command carries the group; no record stores it."""

    problems: frozenset[str]
    orders: frozenset[OrderId]

    def covers(self, todo: Todo) -> bool:
        return todo.id in self.problems or any(
            declared.id in self.orders for declared in todo.order.declarations)

    def require_free(self, db: sqlite3.Connection, unit: ThreadIncarnation,
                     snapshot: RegistrySnapshot) -> None:
        """The one busy-unit decision, under this transaction and its registry cut.

        An open order that occupies the unit refuses unrelated work a colleague hands it
        unless ``team_board.allow_parallel_orders`` is enabled in Settings; work the unit
        files for itself never asks (SelfFiledWork).
        Assignment owns consent for changing the work already inside this group.
        Creator and previous assigner confer no rank. Work waiting only on install
        holds no unit, as ProblemOrder.occupies_holder answers."""
        row = db.execute("PRAGMA database_list").fetchone()
        db_file = Path(row[2]) if row and row[2] else None
        board_settings = (
            AgentSettings.at(db_file.parent).team_board_for()
            if db_file is not None and db_file.parent.is_dir()
            else TeamBoardSettings()
        )
        if board_settings.allow_parallel_orders:
            return
        held = TransactionTodoHistory(db).attach(TodoStore.held_in(db, '1', (), unit=unit))
        if other := tuple(_item for todo in held for _item in todo.order.blocks_incoming(todo) if not self.covers(todo)):
            raise TeammateOccupied(
                f"{unit.name} already holds orders "
                + ", ".join(f"{todo.id} (assigned by {todo.held().parent})" for todo in other)
                + f"; running teammates holding no order: {self.idle(db, snapshot) or 'none'}")

    def idle(self, db: sqlite3.Connection, snapshot: RegistrySnapshot) -> str:
        """Running candidates with no occupying order, including the requesting colleague."""
        occupied = {thread.name for todo in TodoStore._open(db, "assignment IS NOT NULL", ())
                    if todo.order.occupies_holder()
                    for thread in todo.held().holder_in(snapshot)}
        return ", ".join(sorted(
            candidate.name
            for thread in snapshot.active_threads(snapshot.active_candidates())
            if thread.name not in occupied
            for candidate in thread.order_candidates()))


@dataclass(frozen=True, slots=True)
class Assignment(TodoHolder):
    owner: str
    owner_created: float
    parent: str
    parent_created: float
    generation: GoalId
    previous_owners: Annotated[
        tuple[ThreadIncarnation, ...], WireOmitDefault()
    ] = ()

    @classmethod
    def of(
        cls, owner: ThreadIncarnation, parent: ThreadIncarnation, generation: GoalId
    ) -> Assignment:
        return cls(owner.name, owner.wire_birth, parent.name, parent.wire_birth, generation)

    @classmethod
    def sql_field(cls, name: str) -> str:
        """Queries use the codec's declared wire key, not another record shape."""
        return f"json_extract({{assignment}}, '$.{FieldCodec.record_key(cls, name)}')"

    def __post_init__(self) -> None:
        _text(self.owner, "Thread name", 128)
        _text(self.parent, "Thread name", 128)
        try:
            self.owner_identity.require_recorded()
        except ValueError as error:
            raise TodoError("Assignment requires a recorded owner incarnation") from error

    @property
    def owner_identity(self) -> ThreadIncarnation:
        return RecordedThreadIncarnation(self.owner, self.owner_created)

    def holder_in(self, snapshot: RegistrySnapshot) -> tuple[Thread, ...]:
        """The registered thread born as this hold's recorded holder; empty once that thread
        was deleted or registered again under a new birth."""
        return snapshot.threads_for(self.owner_identity.require_recorded())

    def running_holders(self, snapshot: RegistrySnapshot) -> tuple[Thread, ...]:
        """A retained assignment follows its live incarnation, never a reused name."""
        return tuple(owner for owner in self.holder_in(snapshot) if owner.process_alive)

    def require_receiving_work(self, actor: ThreadIncarnation, snapshot: RegistrySnapshot) -> None:
        """The fresh receiver supplies both work availability and goal consent."""
        owner = snapshot.born(self.owner_identity.require_recorded().lookup)
        owner.work_state.require_assignment()
        owner.goal.require_work(actor, owner)

    def require_available_in(self, db: sqlite3.Connection, problem: str, incoming: IncomingWork,
                             snapshot: RegistrySnapshot, workplaces: EditWorkplaces) -> None:
        """Compare prepared physical edit ownership; launch/check paths confer no occupancy."""
        proposed = workplaces.orders[problem]
        prepared = proposed.held()
        if (self.owner_identity, self.generation) != (prepared.owner_identity, prepared.generation):
            raise TodoConflict(proposed)
        workplaces.require_owner(proposed, snapshot)
        self.consent.require(incoming, db, self.owner_identity, snapshot)
        worktrees = workplaces.roots_for(problem)
        for held in TodoStore._open(db, "assignment IS NOT NULL", ()):
            previous = held.held()
            if held.id in incoming.problems or previous.owner_identity == self.owner_identity:
                continue
            workplaces.require_current(held, snapshot)
            for shared in worktrees.intersection(workplaces.roots_for(held.id)):
                raise SharedWorktreeRefusal(
                    problem, held.id, self.owner_identity, previous.owner_identity, shared
                )

    @property
    def consent(self) -> HolderConsent:
        """Where this work came from, decided once from who assigned it to whom."""
        if self.parent_identity == self.owner_identity:
            return SelfFiledWork()
        return HandedWork()

    @property
    def parent_identity(self) -> ThreadIncarnation:
        """The acting assigner: teammate, registered fork, or watcher; not Todo.creator."""
        return ThreadIncarnation.from_wire({"name": self.parent, "created_at": self.parent_created})

    def held(self, current: Todo) -> Assignment:
        return self

    def proposed_assignment(self, proposed: Assignment) -> Assignment:
        return replace(proposed, previous_owners=self.previous_owners)

    def current_assignments(self) -> tuple[Assignment, ...]:
        return (self,)

    def last_known(self, history: TodoHistory, problem: str) -> TodoHolder:
        return self

    def strike_count(self, facts: StoryFacts) -> int:
        return facts.strike_count(self.owner_identity)

    def owned_by(self, actor: ThreadIncarnation, generation: GoalId) -> bool:
        return (self.owner_identity, self.generation) == (actor, generation)

    def represented_by(self, actor: ThreadIncarnation) -> bool:
        return actor.represents(self.owner_identity)

    def require_release(self, actor: ThreadIncarnation, current: Todo,
                        snapshot: RegistrySnapshot) -> None:
        """Only the recorded holder's still-current goal and status can require consent.
        Clearing or replacing that goal leaves its old assignment free to take over.
        """
        current.require_assignment(self)
        for holder in self.holder_in(snapshot):
            holder.goal.matching(self.generation).require_hold_consent(
                partial(snapshot.status(holder.name).require_hold_consent,
                        partial(self.require_consent, actor, current)))

    def require_consent(self, actor: ThreadIncarnation, current: Todo) -> None:
        if not self.represented_by(actor):
            raise HolderConsentRequired(
                f"{current.id} is held by {self.owner} under goal {self.generation}; "
                f"{actor.name} cannot release or replace that assignment without its holder.")

    def require_trace(self, owner: str, traced: SourceReference) -> None:
        owners = {self.owner, *(previous.name for previous in self.previous_owners)}
        if owner != self.owner and len(owners) >= 2:
            traced.require(f"This problem has had {sorted(owners)}; read the failing path "
                           "and pass --traced PATH:LINE.")

    def previous_assignment(self) -> Assignment:
        """The current holder supplies its own assignment for retirement."""
        return self

    def record_review(self, goals: ProblemGoals, current: Todo,
                      operation: RecordOrderHeadVerdict) -> None:
        """Review the retained order without revising its holder's current goal."""
        operation.prepare(goals, current).record(goals, current.id)

    def successor(self, proposed: Assignment, current: Todo) -> Assignment:
        if self.generation == proposed.generation and self.owner_identity != proposed.owner_identity:
            raise TodoConflict(current)
        return self.handed_to(proposed)

    def handed_to(self, proposed: Assignment) -> Assignment:
        previous = self.previous_owners
        if self.owner_identity != proposed.owner_identity:
            previous = (*previous, self.owner_identity)
        return replace(proposed, previous_owners=previous)


class TodoState(DeclaredFamily, affix="TodoState"):

    @classmethod
    def open_entries(cls, todo: Todo) -> tuple[Todo, ...]:
        return ()

    @classmethod
    def open_names(cls) -> tuple[str, ...]:
        return tuple(member.declared_name for member in cls.members_with(OpenTodo))

    @classmethod
    def require_open(cls, current: Todo) -> None:
        pass

    @classmethod
    def prepare_change(cls, goals, current):
        pass

    @classmethod
    def assign(cls, current: Todo, proposed: Assignment, traced: SourceReference,
               actor: ThreadIncarnation) -> Todo:
        raise TodoConflict(current)

    @classmethod
    def reopened(cls, current: Todo, command: ReopenTodo) -> Todo:
        raise TodoError(f"{current.id} is not a completed problem to reopen.")

    @classmethod
    def change(cls, current: Todo, command: ChangeTodoState) -> Todo:
        return command.state.decide(current, command)

    @classmethod
    def decide(cls, current: Todo, command: ChangeTodoState) -> Todo:
        current.require_actor(command.actor, command.generation)
        return (
            current
            if cls is current.state
            else replace(current, state=cls, revision=current.revision + 1)
        )


class OpenTodo(TodoState, declared_name=None):
    __slots__ = ()

    @classmethod
    def open_entries(cls, todo: Todo) -> tuple[Todo, ...]:
        return (todo,)


class OpenTodoState(OpenTodo):

    @classmethod
    def assign(cls, current, proposed, traced, actor):
        return current.assigned(proposed, traced, actor)


class BlockedTodoState(OpenTodo):

    pass


class DoneTodoState(TodoState):

    @classmethod
    def require_open(cls, current: Todo) -> None:
        raise TodoError(f"{current.id} is done; a strike or hunt is recorded on an open problem.")

    @classmethod
    def prepare_change(cls, goals, current):
        current.order.require_close()

    @classmethod
    def change(cls, current, command):
        raise TodoConflict(current)

    @classmethod
    def decide(cls, current, command):
        current.require_maintainer(command.actor)
        return cls.closed(current, current.order)

    @classmethod
    def closed(cls, current: Todo, order: ProblemOrder) -> Todo:
        order.require_close()
        return replace(current, state=cls, order=order, assignment=None,
                       revision=current.revision + 1)

    @classmethod
    def reopened(cls, current: Todo, command: ReopenTodo) -> Todo:
        return replace(current, state=OpenTodoState, assignment=command.previous,
                       order=command.corrected_order(current.order.checked()),
                       revision=current.revision + 1)


type DirectedTodo = Todo


@dataclass(frozen=True)
class TodoCommand(Command[DirectedTodo, DirectedTodo], DeclaredFamily, StorySource,
                  affix="TodoOperation"):
    expected_revision: int

    def __post_init__(self) -> None:
        if FieldCodec.decode(int, self.expected_revision) <= 0:
            raise TodoError("Todo operation requires a positive exact revision")

    def prepare(self, goals: ProblemGoals, current: Todo) -> Self:
        return self

    def proposed_work(self, store: TodoStore, problem: str) -> tuple[Todo, ...]:
        """Only assignment members prepare an incoming allocation boundary."""
        return ()

    def record(self, goals: ProblemGoals, problem: str) -> Todo:
        """Write this operation; publish its effects only after the canonical row was written."""
        changed = goals.apply_problem(problem, self)
        self.after_record(goals, changed)
        return changed

    def after_record(self, goals: ProblemGoals, changed: Todo) -> None:
        """Most operations have no automatic public effect."""

    def validate(self, db: sqlite3.Connection, current: Todo, store: TodoStore) -> None:
        """Validate related records inside the operation's write transaction."""

    def write(self, db: sqlite3.Connection, current: Todo, store: TodoStore) -> Todo:
        """The operation owns its related writes in the Todo transaction."""
        result = self.apply(current)
        if result != current:
            self.validate(db, current, store)
            self.archive_order(db, current, result.order)
            events = self.history_events(current)
            for event in (*events, *self.assignment_events(current, result, events)):
                StoredOrderStory.append(db, current.id, event)
            result.upsert(db)
            for pending in result.order.items_with(DeliverableProblemOrder, result):
                for request in pending.request.existing_ids():
                    for assignment in pending.current_holder.current_assignments():
                        record = OwnerRequest.require(db, id=request)
                        joined = record.with_contributor(assignment.owner_identity)
                        if joined != record:
                            joined.upsert(db)
        return result

    def archive_order(self, db: sqlite3.Connection, current: Todo, following: ProblemOrder) -> None:
        StoredOrderStory.archive(db, current, following)

    def assignment_events(
        self, current: Todo, following: Todo, events: Sequence[TodoCommand],
    ) -> tuple[ReleaseTodo, ...]:
        return ()

    def remembers_assignment(self, assignment: Assignment) -> bool:
        return False

    def apply(self, current: Todo) -> Todo:
        self.require_current(current)
        return self.changed(current)

    def require_current(self, current: Todo) -> None:
        current.require_revision(self.expected_revision)

    @abstractmethod
    def changed(self, current: Todo) -> Todo: ...


@dataclass(frozen=True)
class ProblemCommand:
    """One command addressed to one problem's Todo."""
    problem: str
    operation: TodoCommand

    def write(self, db: sqlite3.Connection, store: TodoStore) -> None:
        """This command inside the caller's Todo transaction, on the problem's current row."""
        self.operation.write(db, store._current(db, self.problem), store)


@dataclass(frozen=True)
class JudgedCall(ProblemCommand):
    """One verdict on one tool call of the order a problem holds."""
    problem: Annotated[str, Description("Problem ID that holds the judged tool call"),
                       DefaultNonNull()]
    operation: Annotated[ToolCallVerdict, Description("Verdict on that tool call"),
                         DefaultNonNull()]


@dataclass
class TodoBatch:
    """Verdicts written together: the Todo-only ones in one transaction, then each one
    that writes beyond the Todo store on its own owner path, in that order."""
    together: list[JudgedCall] = field(default_factory=list)
    alone: list[JudgedCall] = field(default_factory=list)

    def ordered(self) -> tuple[JudgedCall, ...]:
        return (*self.together, *self.alone)

    def record(self, goals: ProblemGoals) -> tuple[Todo, ...]:
        written = goals.todos.apply_together(self.together)
        for call, changed in zip(self.together, written):
            call.operation.after_record(goals, changed)
        return (*written, *(call.operation.record(goals, call.problem) for call in self.alone))


class RecordsAssignmentHistory:
    """An authored transition records the exact hold it removes, once."""

    actor: ThreadIncarnation

    def assignment_events(
        self, current: Todo, following: Todo, events: Sequence[TodoCommand],
    ) -> tuple[ReleaseTodo, ...]:
        return tuple(
            ReleaseTodo(current.revision, self.actor, assignment, StrikeReason(
                "The assignment ended and its original owner and Goal remain in this history."))
            for assignment in current.current_holder.current_assignments()
            if not following.current_holder.owned_by(assignment.owner_identity, assignment.generation)
            and not any(event.remembers_assignment(assignment) for event in events)
        )


class TodoOperation(RecordsAssignmentHistory, TodoCommand, declared_name=None):
    """Commands the ordinary teammate's tools accept."""

    def authored_by(self, actor: ThreadIncarnation) -> Self:
        return replace(self, actor=actor)


class ChangedWorkPreview(TodoCommand, declared_name=None):
    """Preview changed work before its atomic write."""

    def proposed_work(self, store: TodoStore, problem: str) -> tuple[Todo, ...]:
        return (self.apply(store.get(problem)),)


@dataclass(frozen=True)
class ReleasesHold(RecordsAssignmentHistory, TodoCommand, declared_name=None):
    """Changing held work needs its holder's consent, decided in the write transaction against
    the registry cut it commits under."""

    actor: ThreadIncarnation

    def validate(self, db: sqlite3.Connection, current: Todo, store: TodoStore) -> None:
        super().validate(db, current, store)
        self.require_hold_release(current, store.registry_cut())

    def require_hold_release(self, current: Todo, snapshot: RegistrySnapshot) -> None:
        current.current_holder.require_release(self.actor, current, snapshot)


@dataclass(frozen=True)
class AssignTodo(ReleasesHold, TodoOperation):
    """The order's teammate gives the problem to a unit.

    Its group is every problem the same order assigns in this Todo transaction; a command
    sent alone has only its own. The group is command input and is never recorded."""

    proposed: Assignment
    review_at: EventTime
    order: PendingProblemOrder | MergedProblemOrder
    request: OwnerRequestId
    traced: Annotated[FileLine | NoSourceReference, WireOmitDefault()] = NoSourceReference()
    group: Annotated[frozenset[str], WireTransient()] = frozenset()

    @classmethod
    def by(cls, actor: ThreadIncarnation, expected_revision: int, owner: ThreadIncarnation,
           generation: GoalId, review_at: EventTime,
           order: PendingProblemOrder | MergedProblemOrder,
           request: OwnerRequestId, traced: FileLine | NoSourceReference,
           group: frozenset[str]) -> AssignTodo:
        """The one place the typed actor and the assignment's recorded assigner are made."""
        return cls(expected_revision, actor, Assignment.of(owner, actor, generation),
                   review_at, order, request, traced, group)

    def authored_by(self, actor: ThreadIncarnation) -> Self:
        return replace(self, actor=actor, proposed=replace(self.proposed,
                       parent=actor.name, parent_created=actor.wire_birth))

    def moves_hold(self, current: Todo, proposed: Assignment) -> bool:
        """A corrected order to the holder already doing this problem under the same goal keeps
        that hold; only a new holder or goal moves it. The requester corrects its own order:
        the holder cannot serve that request, so asking it would leave no one able to."""
        return not current.current_holder.owned_by(proposed.owner_identity, proposed.generation)

    def require_hold_release(self, current: Todo, snapshot: RegistrySnapshot) -> None:
        """Moving work uses its current hold's consent; correcting the same hold keeps
        the original maintainer check. An orphaned hold needs no retired creator's approval.
        """
        if self.moves_hold(current, current.proposed_assignment(self.proposed)):
            super().require_hold_release(current, snapshot)
        else:
            current.require_maintainer(self.actor)

    def require_receiving_work(
        self, current: Todo, proposed: Assignment, snapshot: RegistrySnapshot,
    ) -> None:
        """Only an assignment that moves the hold asks the receiver's goal."""
        if self.moves_hold(current, proposed):
            proposed.require_receiving_work(self.actor, snapshot)

    def proposed_work(self, store: TodoStore, problem: str) -> tuple[Todo, ...]:
        """The preview judges the revision the sender read, first, as the write does: a stale
        request conflicts before any consent is asked of a holder it never saw."""
        current = store.get(problem)
        self.require_current(current)
        proposed = current.proposed_assignment(self.proposed)
        snapshot = store.registry_cut()
        self.require_hold_release(current, snapshot)
        self.require_receiving_work(current, proposed, snapshot)
        return (replace(current, assignment=proposed, order=self.order),)

    def validate(self, db: sqlite3.Connection, current: Todo, store: TodoStore) -> None:
        super().validate(db, current, store)
        snapshot = store.registry_cut()
        proposed = current.proposed_assignment(self.proposed)
        self.require_receiving_work(current, proposed, snapshot)
        proposed.require_available_in(
            db, current.id, IncomingWork(
                self.group | {current.id}, frozenset({self.order.id})),
            snapshot, store.prepared_edits())
        OwnerRequest.require(db, id=self.request).require_open(self.actor)

    def apply(self, current: Todo) -> Todo:
        self.review_at.require_recorded("A review time")
        proposed = current.proposed_assignment(self.proposed)
        if (current.assignment, current.review_at, current.order, current.request) == (
                proposed, self.review_at, self.order, self.request):
            return current
        return super(AssignTodo, replace(self, proposed=proposed)).apply(current)

    def changed(self, current: Todo) -> Todo:
        if self.order != current.order:
            self.order.require_wording()
            self.order.require_writable()
        assigned = (current if current.assignment == self.proposed
                    else current.state.assign(current, self.proposed, self.traced, self.actor))
        return replace(assigned, review_at=self.review_at,
                       order=self.order,
                       request=self.request,
                       revision=current.revision + 1)


@dataclass(frozen=True)
class CitedEvidence:
    evidence: Annotated[tuple[FileLine, ...], WireOmitDefault()] = field(
        default=(), kw_only=True)

    def require_evidence(self, goals: ProblemGoals, current: Todo) -> None:
        order = current.order.checked()
        self.require_cited(
            order.source_roots(goals.registry.snapshot().team_project),
            order.cited_revision)

    def require_cited(self, roots: SourceRoots, source: SourceText) -> None:
        if not self.evidence:
            raise TodoError("A strike needs a checkable file:line, not a board row or goal text.")
        for cited in self.evidence:
            cited.require_exists(roots, source)


@dataclass(frozen=True)
class CitedStrike(CitedEvidence, TodoOperation, declared_name=None):
    def prepare(self, goals: ProblemGoals, current: Todo) -> Self:
        self.require_evidence(goals, current)
        return self


@dataclass(frozen=True)
class StrikeTodo(CitedStrike, StoryEvent):
    actor: ThreadIncarnation
    previous: Assignment
    reason: str
    at: EventTime = field(default_factory=lambda: EventTime.capture(time.time()))

    def prepare(self, goals: ProblemGoals, current: Todo) -> Self:
        current.state.require_open(current)
        DirectiveText.require(self.reason)
        return super().prepare(goals, current)

    def changed(self, current: Todo) -> Todo:
        current.require_maintainer(self.actor)
        current.require_previous_assignment(self.previous)
        _text(self.reason, "Strike reason", 2000)
        StrikeReason(self.reason)
        if not self.history_events(current):
            return current
        return self.recorded(replace(current, revision=current.revision + 1))

    def history_events(self, current: Todo) -> tuple[Self, ...]:
        return () if any(self.repeats(recorded) for recorded in self.prior_strikes(current)) else super().history_events(current)

    def recorded(self, struck: Todo) -> Todo:
        return struck

    def notice(self, changed: Todo) -> str:
        count = changed.strikes_against(self.previous.owner_identity)
        return f"Core strike {count} on {changed.id}: {self.previous.owner} {self.reason}"

    def story_text(self) -> str:
        return f"{self.actor.name} struck {self.previous.owner}: {self.reason}"

    def prior_strikes(self, current: Todo) -> tuple[StrikeTodo, ...]:
        return ()

    def matches_failed_check(self, strike: FailedCheckStrike) -> bool:
        return False

    def repeats(self, recorded: StrikeTodo) -> bool:
        return False


@dataclass(frozen=True)
class SendBackStrike(StrikeTodo):
    """One send-back is one miss: the verdicts of one judging call share its recorded moment,
    so every edit after the first repeats that call's strike and the order is sent back once;
    a later call with the same words is a second miss and a second strike."""

    def prior_strikes(self, current: Todo) -> tuple[StrikeTodo, ...]:
        return current.live_strikes()

    def repeats(self, recorded: StrikeTodo) -> bool:
        return recorded.previous.owner_identity == self.previous.owner_identity and recorded.at == self.at

    def recorded(self, struck: Todo) -> Todo:
        order = struck.order.checked().sent_back(StrikeReason(self.reason))
        return replace(super().recorded(struck), order=order)


@dataclass(frozen=True, kw_only=True)
class FailedCheckStrike(StrikeTodo):
    """DeliverTodo records a failed order check at the check boundary, before rejecting done;
    once per order and holder, in the existing strike history."""

    order_id: OrderId

    def notice(self, changed: Todo) -> str:
        return f"{super().notice(changed)}; order {self.order_id}"

    @classmethod
    def make(cls, todo: Todo, now: float, reason: str) -> Self:
        return cls(todo.revision, CoreWatcherIncarnation.watcher(), todo.holder_state.previous_assignment(), reason,
                   RecordedEventTime(now), order_id=todo.order.checked().id,
                   evidence=(todo.order.checked().owner,))

    def prior_strikes(self, current: Todo) -> tuple[StrikeTodo, ...]:
        # A void is not permission to repeat this same automatic failure on every pass.
        return current.history.events(current.id, FailedCheckStrike)

    def matches_failed_check(self, strike: FailedCheckStrike) -> bool:
        return (self.order_id == strike.order_id
                and self.previous.owner_identity == strike.previous.owner_identity)

    def repeats(self, recorded: StrikeTodo) -> bool:
        return recorded.matches_failed_check(self)

    def after_record(self, goals: ProblemGoals, changed: Todo) -> None:
        if changed.revision == self.expected_revision:
            return
        line = self.notice(changed)
        goals.bus.publisher.publish_ordinary(
            Message(sender=changed.creator, target=CommsTag.channel(), body=line,
                    type=InfoKind),
            destination=CommandTarget.named(CommsTag.channel()), origin=AgentOrigin())


class PublicationConversation(TaggedUnion, affix="Conversation"):
    """Where a public notice belongs, independently of whom it mentions or answers."""

    @abstractmethod
    def target(self, goals: ProblemGoals, actor: ThreadIncarnation) -> NamedTarget: ...


@dataclass(frozen=True)
class TeamConversation(TaggedRecordMember, PublicationConversation):
    """An explicitly team-wide notice, such as a public strike."""

    def target(self, goals: ProblemGoals, actor: ThreadIncarnation) -> NamedTarget:
        return CommandTarget.named(CommsTag.channel())


@dataclass(frozen=True)
class MissingConversation(TaggedRecordMember, PublicationConversation):
    def target(self, goals: ProblemGoals, actor: ThreadIncarnation) -> NamedTarget:
        raise TodoError(
            "Self-order publication needs its original conversation. Set the order file's "
            "conversation to {kind: original, source: {seq: N, message_id: ID}} using a "
            "received original; --answers records a reply and is not an origin."
        )


@dataclass(frozen=True)
class OriginalConversation(TaggedRecordMember, PublicationConversation):
    source: MessageReference

    def target(self, goals: ProblemGoals, actor: ThreadIncarnation) -> NamedTarget:
        originals = goals.bus.bus.deliveries_for_references((self.source,))
        if len(originals) != 1:
            raise TodoError(f"Original conversation {self.source.name} is not recorded")
        original, = originals
        snapshot = goals.registry.snapshot()
        actor.require_current(snapshot)
        receivers = tuple(owner for owner in actor.represented_owners
                          if original.includes_lookup(owner.require_recorded().lookup))
        if not receivers:
            raise TodoError(
                f"{actor.name} did not receive original conversation {self.source.name}"
            )
        message = original.message
        return CommandTarget.named(CommandTarget.named(message.target).conversation(
            message.sender, snapshot.canonical_name(receivers[0].name), snapshot.canonical_name))


@dataclass(frozen=True)
class VerdictAudience:
    """The threads a send is for; a send reaching many threads wakes no thread outside it."""
    threads: tuple[str, ...]
    conversation: PublicationConversation = TeamConversation()

    @classmethod
    def of(cls, unit: str, todo: Todo) -> VerdictAudience:
        """The order records its teammate; a request lookup adds no authority."""
        return cls(tuple(dict.fromkeys((unit, todo.creator))))

    def target_from(self, goals: ProblemGoals, actor: ThreadIncarnation,
                    snapshot: RegistrySnapshot) -> NamedTarget:
        """One other thread is addressed directly; other notices use their declared conversation."""
        if len(self.threads) == 1 and not actor.matches_recorded_name(self.threads[0], snapshot):
            return CommandTarget.named(self.threads[0])
        return self.conversation.target(goals, actor)

    def deliveries(self, goals: ProblemGoals, actor: ThreadIncarnation, text: str) -> tuple[tuple[NamedTarget, str], ...]:
        """Keep the public verdict and directly notify named threads outside its actual reach."""
        sender = actor.name
        snapshot = goals.registry.snapshot()
        target = self.target_from(goals, actor, snapshot)
        _, _, recipients = target.initial_delivery(
            sender, Message(sender=sender, target=target.name, body=text, type=InfoKind),
            snapshot, goals.bus.require_channel)
        reached = {sender, *recipients, *target.direct_names}
        named = tuple(name for named in dict.fromkeys(
            name for target_name in self.threads
            for name in CommandTarget.named(snapshot.canonical_name(target_name)).direct_names)
            for name in snapshot.status(named).publish_heartbeat(lambda: (named,), ()))
        return ((target, target.addressed(tuple(name for name in named if name in reached), text)),
                *((CommandTarget.named(name), text) for name in named if name not in reached))

    def publish(self, goals: ProblemGoals, actor: ThreadIncarnation, text: str) -> None:
        for target, body in self.deliveries(goals, actor, text):
            goals.bus.publisher.publish_ordinary(
                Message(sender=actor.name, target=target.name, body=body, type=InfoKind),
                destination=target, origin=AgentOrigin(),
            )


@dataclass(frozen=True)
class OrderVerdict(TodoCommand, StoryEvent, declared_name=None):
    """The teammate's verdict on one tool call the holder made for its order, kept on the order."""

    audience: ClassVar[type[VerdictAudience]] = VerdictAudience
    actor: ThreadIncarnation
    previous: Assignment
    at: EventTime = field(default_factory=lambda: EventTime.capture(time.time()), kw_only=True)

    def story_text(self) -> str:
        return f"{self.actor.name} judged {self.previous.owner}: {self.line}"

    def staged(self, batch: TodoBatch, call: JudgedCall) -> None:
        """A Todo-only verdict joins the batch's one write transaction."""
        batch.together.append(call)

    def judged_calls(self) -> tuple[ToolCallId, ...]:
        """The holder's tool calls this verdict judges by identity."""
        return ()

    @classmethod
    def latest(cls, todo: Todo) -> tuple[Self, ...]:
        return todo.history.events(todo.id, cls, limit=1, descending=True)

    def judged(self, current: Todo) -> Todo:
        return current

    @property
    @abstractmethod
    def line(self) -> str: ...

    def require_current(self, current: Todo) -> None:
        # A verdict's time bounds which edits it judges, so the write refuses one it cannot date.
        self.at.require_recorded("A verdict")
        super().require_current(current)

    def changed(self, current: Todo) -> Todo:
        current.require_assignment(self.previous)
        judged = self.judged(current)
        return replace(judged, revision=current.revision + 1)


@dataclass(frozen=True)
class ToolCallVerdict(OrderVerdict, TodoOperation, declared_name=None):
    tool_call_id: ToolCallId

    def judged_calls(self) -> tuple[ToolCallId, ...]:
        return (self.tool_call_id,)

    def story_text(self) -> str:
        return f"{super().story_text()}; tool call {self.tool_call_id}"

    def require_current(self, current: Todo) -> None:
        current.require_maintainer(self.actor)
        if self.tool_call_id in current.judged_calls:
            raise TodoError(f"Tool call {self.tool_call_id} already has a verdict on {current.id}.")
        super().require_current(current)


@dataclass(frozen=True)
class OrderQuote:
    quote: str
    flag: ClassVar[str] = '--serves'
    least_words: ClassVar[int] = 4
    rule: ClassVar[str] = f"Quote {least_words}+ words of the order this verdict carries out."

    def word_refusal(self) -> str | None:
        """Whitespace-separated words, so a dotted or CamelCase name counts as one word; the
        count needs no order text, so a verdict reports it beside its other argument refusals."""
        quoted = " ".join(self.quote.split())
        if len(quoted.split()) < self.least_words:
            return f"{self.flag} {quoted!r} is {len(quoted.split())} words. {self.rule}"
        return None

    def require_quote(self, text: str) -> None:
        if (refused := self.word_refusal()) is not None:
            raise TodoError(refused)
        quoted = " ".join(self.quote.split())
        if quoted not in " ".join(text.split()):
            raise TodoError(f"--serves {quoted!r} is not in the order. {self.rule} Copy consecutive words.")


@dataclass(frozen=True)
class QuotedVerdict(OrderQuote, OrderVerdict, declared_name=None):
    def story_text(self) -> str:
        return f'{super().story_text()}; quoted: "{self.quote}"'

    def judged(self, current: Todo) -> Todo:
        self.require_quote(current.order.instructions(current))
        return current


@dataclass(frozen=True)
class AcceptedVerdict(QuotedVerdict, ToolCallVerdict):
    """The tool call carries out the order clause it quotes."""
    line = "Accepted"
    branch_rule: ClassVar[str] = (
        "Added branches need --no-owner explaining the missing owner with an absolute file:line.")

    @classmethod
    def require_branches(cls, added: int, no_owner: str | None) -> None:
        if added <= 0:
            return
        if not (no_owner and no_owner.strip() and re.search(r'/\S+:\d+', no_owner)):
            raise TodoError(cls.branch_rule)


@dataclass(frozen=True)
class HeadVerdict(HeadReview, declared_name=None):
    """One decision on a PR head, independent of whether an order holds it."""

    preparation_field: ClassVar[str] = '--head'
    preparation_fix: ClassVar[str] = 'supply the current PR head SHA with --head'
    @classmethod
    def accepted_for_order_review(cls) -> bool:
        return False

    def current_head(self, request: PullRequestHead) -> ReadPullRequestHead:
        """Source decisions accept the exact current head before or after merge."""
        return request.for_review()

    @classmethod
    def require_ok(cls, request: PullRequestHead) -> None:
        """The teammate's admin merge needs this exact head's recorded ok, nothing more."""
        raise TodoError(f'{request.repo.to_wire()}#{request.pr} at {request.head} has no recorded ok verdict.')

    @contextmanager
    def recording(self, request: PullRequestHead, reviewer: str, subject: str) -> Iterator[None]:
        """Withdraw both old permissions before the write; publish its decision once after it."""
        UnpromotedHeadReview().post(request.repo, request.head, reviewer, subject)
        UnderReviewHeadVerdict().post(request.repo, request.head, reviewer, subject)
        yield
        self.publish_recorded(request, reviewer, subject)

    def publish_recorded(self, request: PullRequestHead, reviewer: str, subject: str) -> None:
        """The reviewing mark already withdrew source permission; no second pending mark."""

    def reviewed(self, goals: ProblemGoals, request: PullRequestHead, prepared: PreparedHeadReview,
                 reviewer: ThreadIncarnation, order: HeadReviewOrder) -> HeadReviewed:
        request = replace(request, head=prepared.current.head)
        with self.recording(request, reviewer.name, prepared.subject):
            recorded = order.record_review(goals, request, self, reviewer)
            self.after_record(goals, recorded)
        return HeadReviewed(recorded, self.landing(prepared.current))

    def landing(self, current: ReadPullRequestHead) -> MergeArm:
        """Source verdicts never request merge; native explicit promotion owns enqueueing."""
        return UntouchedMergeArm()

    def subject(self, goals: ProblemGoals, request: ReadPullRequestHead) -> str:
        """What the published status names; acceptance also measures what the head grows."""
        return f"#{request.pr}"

    def after_record(self, goals: ProblemGoals, record: HeadReviewRecord) -> None:
        """A rejection wakes its linked holder after the write; acceptance needs no directive."""

    def prepare_order(self, goals: ProblemGoals, current: Todo, link: OrderLink) -> None:
        """Acceptance needs the quoted order; rejection also needs source evidence."""

    def judge_order(self, current: Todo, record: OrderHeadReviewRecord) -> Todo:
        return current

    def settles_edits(self, record: HeadReviewRecord, began: float) -> float:
        """Edits before this cut are judged by the head; only a decision judges them."""
        return began

    def decides(self) -> bool:
        """Whether this record answers the head: a reviewing mark still owes the verdict."""
        return False

    def supersedes(self) -> bool:
        """A review does not authorize dropping unlanded patches."""
        return False

    def carry(self, goals: ProblemGoals, record: HeadReviewRecord, current: ReadPullRequestHead,
              reader: WorkBranches) -> bool:
        """A pending or rejected review never grants a new head acceptance."""
        return False

    def order_events(self, record: OrderHeadReviewRecord, revision: int) -> tuple[StrikeTodo, ...]:
        return ()


@dataclass(frozen=True)
class DecidedHeadVerdict(HeadVerdict, declared_name=None):
    """A decision on the record says why, on GitHub and in Core."""

    reason: VerdictReason
    verb: ClassVar[str]

    def publish_recorded(self, request: PullRequestHead, reviewer: str, subject: str) -> None:
        self.post(request.repo, request.head, reviewer, subject)

    def settles_edits(self, record: HeadReviewRecord, began: float) -> float:
        return record.at.latest_with(began)

    def decides(self) -> bool:
        return True

    def description(self, reviewer: str, subject: str) -> str:
        return f"{self.verb} by {reviewer} on {subject}: {self.reason.text}"


class OrderReviewHeadVerdict(HeadVerdict, declared_name=None):
    """A head verdict accepted for order review."""

    def judge_order(self, current: Todo, record: OrderHeadReviewRecord) -> Todo:
        return replace(current, order=current.order.checked().under_review(record))

    @classmethod
    def accepted_for_order_review(cls) -> bool:
        return True


@dataclass(frozen=True)
class QualifiedHeadVerdict(OrderReviewHeadVerdict, DecidedHeadVerdict):
    """A reviewed source stage, without permission to promote the whole change."""

    state = "pending"
    verb = "Qualified"


@dataclass(frozen=True)
class ReviewedHeadVerdict(
    OrderReviewHeadVerdict,
    DecidedHeadVerdict,
    AcceptedHeadReview,
):
    """Accept an exact source for combination, never enqueue its individual PR."""

    verb = "Accepted"
    preparation_field = GrowthReason.option
    preparation_fix = (f"repeat {GrowthReason.option} 'PATH REASON' for each growing source file; "
                       f'each reason names its file in {GrowthReason.least_words}+ words')

    def carry(self, goals: ProblemGoals, record: HeadReviewRecord, current: ReadPullRequestHead,
              reader: WorkBranches) -> bool:
        try:
            reader.prepare_pull_request(current.base, record.request.head)
            reader.prepare_pull_request(current.base, current.head)
            reviewed_change = record.request.change_identity(reader, current.base)
            current_change = current.change_identity(reader, current.base)
        except (SourceReadFailure, TimeoutExpired):
            return False
        if reviewed_change != current_change:
            return False
        verdict = CarriedHeadVerdict(self.reason, record.request)
        carried = replace(record, request=replace(record.request, head=current.head),
                          verdict=verdict, at=RecordedEventTime(time.time()))
        with verdict.recording(current, record.actor.name, f"#{current.pr}"):
            goals.todos.record_head(carried)
        return True

    @classmethod
    def grown(cls, reason: VerdictReason, growth: GrowthReason) -> ReviewedHeadVerdict:
        return GrownHeadVerdict(reason, growth)

    def subject(self, goals: ProblemGoals, request: ReadPullRequestHead) -> str:
        project = goals.registry.snapshot().team_project.require()
        growth = WorkBranches(Repo.selected(project.repos, request.repo.to_wire()).checkout
                              ).reviewed_growth(request.pr, request.head, request.base)
        growth.require_parsed()
        self.require_growth(growth)
        return f"#{request.pr} (src {growth.total:+d})"

    def require_growth(self, growth: SourceGrowth) -> None:
        if growth.exceeds:
            raise TodoError(f"Source grows {growth.total:+d} code lines (limit {growth.limit}): "
                            f"{growth.listing()}. Delete the slop or accept with --growth.")

    @classmethod
    def require_ok(cls, request: PullRequestHead) -> None:
        pass


@dataclass(frozen=True)
class CarriedHeadVerdict(ReviewedHeadVerdict):
    """The original acceptance follows its unchanged patch, not a new review."""

    source: PullRequestHead

    @contextmanager
    def recording(self, request: PullRequestHead, reviewer: str, subject: str) -> Iterator[None]:
        """Publish the unchanged-source carry first; a refused status records nothing in Core."""
        self.publish_recorded(request, reviewer, subject)
        yield

    def description(self, reviewer: str, subject: str) -> str:
        return f"carried from {self.source.head[:9]}: same change"


@dataclass(frozen=True)
class ExplainedGrowth:
    """Source review and combined promotion share the same explicit growth contract."""

    growth: GrowthReason

    def require_growth(self, growth: SourceGrowth) -> None:
        if unnamed := [path for path in growth.growing()
                       if not self.growth.names(path)]:
            raise TodoError(f"--growth names no reason for {', '.join(unnamed)} "
                            f"({growth.listing()}).")


@dataclass(frozen=True)
class GrownHeadVerdict(ExplainedGrowth, ReviewedHeadVerdict):
    """Acceptance of a source whose growth the reviewer explains file by file."""


@dataclass(frozen=True)
class RejectedHeadVerdict(OrderReviewHeadVerdict, DecidedHeadVerdict):
    reason: StrikeReason
    state = "failure"
    verb = "Sent back"

    def after_record(self, goals: ProblemGoals, record: HeadReviewRecord) -> None:
        record.order.rejected(goals, record)

    def prepare_order(self, goals: ProblemGoals, current: Todo, link: OrderLink) -> None:
        link.require_evidence(goals, current)

    def judge_order(self, current: Todo, record: OrderHeadReviewRecord) -> Todo:
        return SendBackStrike(current.revision, record.actor, record.order.previous,
                              self.reason.text, record.at,
                              evidence=record.order.evidence).apply(current)

    def order_events(self, record: OrderHeadReviewRecord, revision: int) -> tuple[StrikeTodo, ...]:
        return (SendBackStrike(revision, record.actor, record.order.previous,
                               self.reason.text, record.at, evidence=record.order.evidence),)


class DiscardedHeadVerdict(DecidedHeadVerdict, declared_name=None):
    """The teammate explicitly gives up this exact head; a closed PR's lost commits take
    their recorded reason from here."""

    state = "failure"

    def supersedes(self) -> bool:
        return True

    def current_head(self, request: PullRequestHead) -> ReadPullRequestHead:
        return request.closed_or_open()


@dataclass(frozen=True)
class SupersededHeadVerdict(DiscardedHeadVerdict):
    """This head is given up in favor of recorded replacement work."""

    replacement: str
    verb = "Superseded"

    def description(self, reviewer: str, subject: str) -> str:
        return f"{super().description(reviewer, subject)} (replaced by {self.replacement})"


@dataclass(frozen=True)
class AbandonedHeadVerdict(DiscardedHeadVerdict):
    """This head is given up on purpose and nothing replaces it; the reason says why."""

    verb = "Abandoned"


@dataclass(frozen=True)
class UnrecordedHeadVerdict(HeadVerdict, declared_name=None):
    """No decision is recorded on this exact head."""


class UnderReviewHeadVerdict(OrderReviewHeadVerdict):
    state = "pending"

    def description(self, reviewer: str, subject: str) -> str:
        return f"Under review by {reviewer} on {subject}"


class HeadOrderLink(HeadReviewRelation, declared_name=None):
    """The historical order relationship of a recorded head decision."""

    @abstractmethod
    def rejected(self, goals: ProblemGoals, record: HeadReviewRecord) -> None: ...


@dataclass(frozen=True)
class NoHeadOrder(HeadReviewOrder, HeadOrderLink):
    def accepted_orderless_sources(self, record: HeadReviewRecord) -> tuple[PullRequestHead, ...]:
        return record.verdict.accepted_orderless_sources(record)

    def rejected(self, goals: ProblemGoals, record: HeadReviewRecord) -> None:
        """There is no holder to strike or wake."""

    def record_review(self, goals: ProblemGoals, request: PullRequestHead, verdict: HeadVerdict,
                      actor: ThreadIncarnation) -> HeadReviewRecord:
        record = HeadReviewRecord(request, actor, RecordedEventTime(time.time()), verdict, self)
        goals.todos.record_head(record)
        return record


@dataclass(frozen=True)
class ProblemLink(CitedEvidence, HeadOrderLink, declared_name=None):
    """A head decision tied to the problem whose holder it reaches."""
    problem: str
    previous: Assignment

    def rejected(self, goals: ProblemGoals, record: HeadReviewRecord) -> None:
        audience = VerdictAudience.of(self.previous.owner, goals.todos.get(self.problem))
        audience.publish(goals, record.actor,
                         f"{self.problem}: {record.verdict.description(record.actor.name, f'#{record.request.pr}')}")


@dataclass(frozen=True)
class ProblemHeadReview(OrderQuote, ProblemLink):
    """A problem association without an observed order ID remains an honest partial fact."""


@dataclass(frozen=True)
class OrderLink(ProblemLink, declared_name=None):
    """The exact order a head decision changes."""
    order_id: OrderId

    def require_quote(self, text: str) -> None:
        """A reading or rejection carries no quoted clause; OrderQuote supplies acceptance's."""

    def require_current(self, current: Todo) -> None:
        current.require_previous_assignment(self.previous)
        if current.id != self.problem or current.order.checked().id != self.order_id:
            raise TodoConflict(current)


@dataclass(frozen=True)
class UnquotedHeadReview(OrderLink):
    """Reading or rejecting a head carries out no clause of the order, so it quotes none."""

    @classmethod
    def of(cls, todo: Todo, evidence: tuple[FileLine, ...] = ()) -> Self:
        return cls(problem=todo.id, order_id=todo.order.checked().id,
                   previous=todo.holder_state.previous_assignment(), evidence=evidence)


@dataclass(frozen=True)
class LinkedHeadReview(OrderQuote, OrderLink):
    """An accepted head quotes the clause of the order it carries out."""

    @classmethod
    def of(cls, todo: Todo, quote: str, evidence: tuple[FileLine, ...] = ()) -> Self:
        return cls(quote=quote, problem=todo.id, order_id=todo.order.checked().id,
                   previous=todo.holder_state.previous_assignment(), evidence=evidence)


@dataclass(frozen=True)
class OrderHeadReview(HeadReviewOrder):
    expected_revision: int
    link: OrderLink

    @classmethod
    def for_request(cls, todos: Sequence[Todo], request: PullRequestHead,
                    link: Callable[[Todo], OrderLink], problem: str = "") -> HeadReviewOrder:
        """The verb constructs its relationship from the same open orders the board reads."""
        holding = cls.holding(todos, request)
        linked = tuple(todo for todo in holding if not problem or todo.id == problem)
        if not linked and not problem:
            return NoHeadOrder()
        if len(linked) != 1:
            refusal = (f"{problem} does not hold this pull request." if not linked
                       else 'More than one order holds this pull request.')
            choices = ', '.join(todo.id for todo in holding) or 'none currently holds this PR'
            problems = MalformedRecord(refusal).located(
                '--problem', f'select a holding problem: {choices}; omit --problem for a unique order')
            # An unresolved link cannot authenticate or write, but its quote can still fail.
            for todo in linked or holding:
                with RecordProblems.collecting(problems, OrderQuote.flag, OrderQuote.rule):
                    link(todo).require_quote(todo.order.checked().instructions(todo))
            return RefusedHeadOrder(problems)
        todo, = linked
        return cls(todo.revision, link(todo))

    def prepared(self, goals: ProblemGoals, problems: dict[str, str]) -> tuple[HeadReviewOrder, ...]:
        current = goals.todos.get(self.link.problem)
        with RecordProblems.collecting(problems, OrderQuote.flag, OrderQuote.rule):
            self.link.require_quote(current.order.checked().instructions(current))
        return (self,)

    def require_reviewer(self, goals: ProblemGoals, request: PullRequestHead,
                         actor: ThreadIncarnation) -> None:
        super().require_reviewer(goals, request, actor)
        self.link.require_current(goals.todos.get(self.link.problem))

    def record_review(self, goals: ProblemGoals, request: PullRequestHead, verdict: HeadVerdict,
                      actor: ThreadIncarnation) -> OrderHeadReviewRecord:
        record = OrderHeadReviewRecord(request, actor, RecordedEventTime(time.time()), verdict, self.link)
        operation = RecordOrderHeadVerdict(self.expected_revision, record)
        current = goals.todos.get(self.link.problem)
        current.holder_state.record_review(goals, current, operation)
        return record


@dataclass(frozen=True)
class RefusedHeadOrder(HeadReviewOrder, declared_name=None):
    """A failed CLI selection refuses admission with its collected local diagnostics.

    It is not a wire member, cannot authenticate and can never become a stored review.
    """

    problems: dict[str, str]

    def require_reviewer(self, goals: ProblemGoals, request: PullRequestHead,
                         actor: ThreadIncarnation) -> None:
        raise TodoProblems(self.problems)

    def record_review(self, goals: ProblemGoals, request: PullRequestHead, verdict: HeadVerdict,
                      actor: ThreadIncarnation) -> HeadReviewRecord:
        raise TodoProblems(self.problems)


@dataclass(frozen=True)
class HeadReviewRecord:
    request: PullRequestHead
    actor: ThreadIncarnation
    at: EventTime
    verdict: HeadVerdict
    order: HeadOrderLink


@dataclass(frozen=True)
class OrderHeadReviewRecord(HeadReviewRecord):
    order: OrderLink


@dataclass(frozen=True)
class HeadReviewed(ToolResult):
    record: HeadReviewRecord
    merge: MergeArm


@dataclass(frozen=True)
class StoredCommitPatch(TodoStoreRows, TypedTable):
    """A commit's immutable fingerprints, including the empty-commit result."""
    commit: Annotated[str, GitCommitText, Column(primary_key=True)]
    patches: frozenset[str]

    @classmethod
    def prepare(cls, store: TodoStore, reader: WorkBranches, commits: tuple[str, ...],
                known: dict[str, Self]) -> tuple[Self, ...]:
        needed = tuple(commit for commit in dict.fromkeys(commits) if commit not in known)
        if needed:
            with store.snapshot() as db:
                known.update(
                    (row.commit, row)
                    for row in cls.select_keys(db, tuple({"commit": commit} for commit in needed))
                )
            missing = tuple(commit for commit in needed if commit not in known)
            if missing:
                known.update((commit, cls(commit, patches))
                             for commit, patches in reader.prepare_patch_ids(missing).items())
        return tuple(known[commit] for commit in commits)


@dataclass(frozen=True)
class StoredMainPatch(TodoStoreRows, TypedTable):
    repo: Annotated[RepositoryName, Column(primary_key=True)]
    patch: Annotated[str, Column(primary_key=True)]

    @classmethod
    def present_patches(
        cls, db: sqlite3.Connection, repo: RepositoryName, patches: Iterable[str],
    ) -> frozenset[str]:
        """Which of `patches` already exist on `repo`'s indexed main, via batched IN probes."""
        wanted = tuple(dict.fromkeys(patches))
        if not wanted:
            return frozenset()
        present: set[str] = set()
        limit = max(1, db.getlimit(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER) - 2)
        for chunk in batched(wanted, limit):
            placeholders = ",".join("?" for _ in chunk)
            present.update(
                row.patch
                for row in cls.select(
                    db,
                    repo=repo,
                    where=f"{{patch}} IN ({placeholders})",
                    parameters=chunk,
                )
            )
        return frozenset(present)

    @classmethod
    def contains_all(cls, db: sqlite3.Connection, repo: RepositoryName,
                     patches: Iterable[str]) -> bool:
        wanted = frozenset(patches)
        return not wanted or len(cls.present_patches(db, repo, wanted)) == len(wanted)


@dataclass(frozen=True)
class StoredHeadDiff(TodoStoreRows, TypedTable):
    """One whole diff per immutable merge-base/head pair, not per heartbeat."""
    base: Annotated[str, GitCommitText, Column(primary_key=True)]
    head: Annotated[str, GitCommitText, Column(primary_key=True)]
    patches: frozenset[str]
    commits: tuple[str, ...]

    @classmethod
    def prepare(cls, store: TodoStore, reader: WorkBranches, base: str, head: str) -> Self:
        with store.snapshot() as db:
            for row in cls.select(db, base=base, head=head):
                return row
        return cls(base, head, reader.prepare_whole_patch_ids(base, head),
                   reader.commits_since(head, base))


@dataclass(frozen=True)
class StoredClosedRepository(TodoStoreRows, TypedTable):
    repo: Annotated[RepositoryName, Column(primary_key=True)]
    main: Annotated[str, GitCommitText]
    observed_at: float

    dropped_fields = ('oldest',)


@dataclass(frozen=True)
class StoredClosedHead(TodoStoreRows, TypedTable):
    """A committed forge observation and its prepared Git answer."""
    request: Annotated[PullRequestHead, Column(primary_key=True)]
    base: CommitBase
    closed_at: float
    missing: tuple[str, ...]

    repo: ClassVar[Generated] = Generated(
        RepositoryName, Column(generated=f"{{request}} -> '$.{FieldCodec.record_key(PullRequestHead, 'repo')}'"),
    )
    pr: ClassVar[Generated] = Generated(
        int, Column(generated=f"json_extract({{request}}, '$.{FieldCodec.record_key(PullRequestHead, 'pr')}')"),
    )
    missing_where: ClassVar[str] = 'json_array_length({missing}) > 0'
    indexes = (Index(("repo", "pr")), Index(("repo",), where=missing_where))

    @classmethod
    def current(cls, db: sqlite3.Connection, repos: Iterable[RepositoryName]) -> ClosedHeadReading:
        """Lost heads of every scanned repository; a repository with no progress row has not
        completed its first closed-PR scan, which is its own state, never "nothing lost"."""
        lost: list[StoredClosedHead] = []
        unscanned: list[RepositoryName] = []
        for repo in repos:
            if StoredClosedRepository.select(db, repo=repo):
                lost.extend(cls.select(db, repo=repo, where=cls.missing_where))
            else:
                unscanned.append(repo)
        return ClosedHeadReading(tuple(lost), tuple(unscanned))


@dataclass(frozen=True)
class ClosedHeadReading:
    """One read of the closed-PR store: lost heads of scanned repositories, and the
    repositories whose first scan has not completed."""

    lost: tuple[StoredClosedHead, ...]
    unscanned: tuple[RepositoryName, ...]


@dataclass(frozen=True)
class StoredHeadReview(TodoStoreRows, TypedTable):
    seq: Annotated[int, Column(primary_key=True, auto_increment=True)]
    record: HeadReviewRecord

    request: ClassVar[Generated] = Generated(
        PullRequestHead, Column(generated=f"json_extract({{record}}, '$.{FieldCodec.record_key(HeadReviewRecord, 'request')}')"),
    )
    problem: ClassVar[Generated] = Generated(
        str, Column(generated=f"json_extract({{record}}, '$.{FieldCodec.record_key(HeadReviewRecord, 'order')}.{FieldCodec.record_key(OrderLink, 'problem')}')", nullable=True),
    )
    order_id: ClassVar[Generated] = Generated(
        OrderId, Column(generated=f"json_extract({{record}}, '$.{FieldCodec.record_key(HeadReviewRecord, 'order')}.{FieldCodec.record_key(OrderLink, 'order_id')}')", nullable=True),
    )
    pull_request_index: ClassVar[ExpressionIndex] = ExpressionIndex((
        f"{{request}} -> '$.{FieldCodec.record_key(PullRequestHead, 'repo')}'",
        f"json_extract({{request}}, '$.{FieldCodec.record_key(PullRequestHead, 'pr')}')",
    ))
    indexes = (Index(("request", "seq")), Index(("problem", "order_id", "seq")),
               pull_request_index)

    @classmethod
    def head_reviews(cls, store: TodoStore, request: PullRequestHead) -> tuple[HeadReviewRecord, ...]:
        """An indexed exact-head lookup, newest committed verdict first."""
        with store.snapshot() as db:
            return cls.head_reviews_among(db, (request,))[request]

    @classmethod
    def accepted_orderless_sources(cls, store: TodoStore,
                                   requests: Iterable[PullRequestHead]) -> tuple[PullRequestHead, ...]:
        """One exact-head snapshot; the saved relationship owns orderless source authority."""
        with store.snapshot() as db:
            reviewed = cls.head_reviews_among(db, requests)
            return tuple(source for records in reviewed.values() for record in records
                         for source in record.order.accepted_orderless_sources(record))

    @classmethod
    def current_verdict(cls, store: TodoStore, request: PullRequestHead) -> type[HeadVerdict]:
        """The newest committed verdict on this exact head, or the unrecorded one."""
        reviews = cls.head_reviews(store, request)
        return type(reviews[0].verdict) if reviews else UnrecordedHeadVerdict

    @classmethod
    def head_reviews_among(cls, db: sqlite3.Connection, requests: Iterable[PullRequestHead]) -> dict[PullRequestHead, tuple[HeadReviewRecord, ...]]:
        """The caller's snapshot owns one indexed batch of exact-head decisions."""
        selected = tuple(dict.fromkeys(requests))
        by_identity: dict[PullRequestHead, tuple[HeadReviewRecord, ...]] = {
            request.identity: () for request in selected
        }
        table = f'"{cls.declared_name}"'
        for requested in cls.requested_keys(
            db, tuple({"request": identity} for identity in by_identity),
        ):
            rows = cls.iterate(db.execute(
                f"WITH {requested.values} "
                f"SELECT {cls.qualified(*cls.column_projection())} {requested.join} "
                f"WHERE {table}.\"seq\"=(SELECT MAX(latest.\"seq\") FROM {table} latest "
                f"WHERE latest.\"request\" IS {table}.\"request\")",
                requested.bindings,
            ))
            for row in rows:
                by_identity[row.record.request.identity] = (row.record,)
        return {request: by_identity[request.identity] for request in selected}

    @classmethod
    def latest_for_pull_request(
        cls, db: sqlite3.Connection, request: PullRequestHead,
    ) -> tuple[HeadReviewRecord, ...]:
        """The access path and its predicate share this row's declared expression index."""
        return tuple(row.record for row in cls.select(
            db, where=" AND ".join(f"{term}=?" for term in cls.pull_request_index.terms),
            parameters=(FieldCodec.compact(FieldCodec.encode(request.repo)), request.pr),
            order_by=("seq",), descending=True, limit=1,
        ))


@dataclass(frozen=True)
class RecordOrderHeadVerdict(TodoCommand):
    """The order change and its head record share the existing Todo write transaction."""
    review: OrderHeadReviewRecord

    def prepare(self, goals: ProblemGoals, current: Todo) -> Self:
        self.review.order.require_current(current)
        if not current.order.checked().holds_head(self.review.request):
            raise TodoError("The reviewed pull request is not linked to this order.")
        if not type(self.review.verdict).accepted_for_order_review():
            allowed = current.order.checked().review_verdicts()
            raise TodoError("This order takes head verdicts: " + ", ".join(
                member.declared_name for member in allowed))
        self.review.verdict.prepare_order(goals, current, self.review.order)
        return self

    def changed(self, current: Todo) -> Todo:
        self.review.order.require_current(current)
        judged = self.review.verdict.judge_order(current, self.review)
        return replace(judged, revision=current.revision + 1)

    def implied_strikes(self) -> tuple[StrikeTodo, ...]:
        return self.review.verdict.order_events(self.review, self.expected_revision)

    def write(self, db: sqlite3.Connection, current: Todo, store: TodoStore) -> Todo:
        changed = super().write(db, current, store)
        StoredHeadReview.insert_values(db, record=self.review)
        return changed


@dataclass(frozen=True)
class PeerAcceptedVerdict(AcceptedVerdict):
    peer: MessageId

    def prepare(self, goals, current):
        message = goals.bus.bus.lookup_message(self.peer)
        if (message.sender == self.actor.name or
                (message.target != current.holder and
                 current.holder not in {mention.thread for mention in message.mentions})):
            raise TodoError("--peer must name another sender's message to this teammate.")
        self.require_quote(message.body)
        return self

    def judged(self, current: Todo) -> Todo:
        # prepare checked the quote against its retained peer message, not our order.
        return current


@dataclass(frozen=True)
class SupersededVerdict(ToolCallVerdict):
    replacement: str
    reason: str
    line = "Superseded"

    def story_text(self) -> str:
        return f"{super().story_text()} by {self.replacement}: {self.reason}"

    def prepare(self, goals, current):
        replacing = [todo for todo in goals.todos.held_orders() if todo.id == self.replacement]
        if not replacing:
            raise TodoError('The replacing problem is not held for this teammate.')
        if any(todo.holder == current.holder for todo in replacing):
            raise TodoError(
                'The replacing order went to the same teammate; judge its edits ok or back.')
        if len(self.reason.split()) < 6:
            raise TodoError('Say why this edit was replaced in 6+ words.')
        return self


@dataclass(frozen=True)
class WaivedVerdict(ToolCallVerdict):
    """An emergency release takes the edit out of the unjudged count without judging it: no
    approval, no strike, and every later edit counts again."""

    line = "Waived by an emergency release"


@dataclass(frozen=True)
class EditVerdict(ToolCallVerdict, declared_name=None):
    """A verdict on a file edit: the edited path names the registered repository it was made
    in, whichever repository the order's check names."""
    path: str = field(kw_only=True)

    def edited(self, goals: ProblemGoals, current: Todo) -> tuple[Repo, Path]:
        """The repository the edit belongs to and the checkout it was made in: the holder's
        allocation of that repository for this problem, or the repository's own checkout."""
        rule = goals.registry.storage_rule
        roots = rule.roots_of(goals.registry.require(self.previous.owner))
        edited = Path(self.path).absolute()
        for repo in goals.registry.snapshot().team_project.require().repos:
            fresh = (rule.order_checkout(roots, current.id) if repo.github == current.repo
                     else rule.repository_checkout(roots, current.id, repo.github))
            allocated = rule.reused_checkout(goals.registry.require(self.previous.owner),
                                             repo.github, fresh, RepositoryReads())
            for checkout in (allocated, repo.checkout.absolute()):
                if edited.is_relative_to(checkout):
                    return repo, checkout
        raise TodoError(f"Edit {self.tool_call_id} at {self.path} is in no checkout of a "
                        f"registered repository for {current.id}.")


@dataclass(frozen=True)
class GitSettledVerdict(EditVerdict, declared_name=None):
    """Git answers at judge time that no reviewable copy of the edit is left; the teammate
    supplies only the edit Core recorded."""
    added: tuple[str, ...] = field(kw_only=True)

    def prepare(self, goals: ProblemGoals, current: Todo) -> Self:
        lines = tuple(text.strip() for text in self.added if len(text.strip()) >= 4)
        if not lines:
            raise TodoError("An edit that adds no line cannot be settled by git; judge it ok or back.")
        self.refuse_held(self.edited(goals, current)[0], lines)
        return self

    @abstractmethod
    def refuse_held(self, repo: Repo, lines: tuple[str, ...]) -> None: ...

    def refuse(self, holder: str) -> None:
        raise TodoError(f"Edit {self.tool_call_id} is still on {holder}; judge it ok or back.")


@dataclass(frozen=True)
class RewrittenVerdict(GitSettledVerdict):
    """A later pushed commit holds none of the lines the edit added, so the head review of
    that commit judges what replaced it."""
    commit: str = field(kw_only=True)
    reason: str = field(kw_only=True)
    line = "Rewritten: no added line survives a later pushed commit"

    def story_text(self) -> str:
        return f"{super().story_text()} at {self.commit}: {self.reason}"

    def refuse_held(self, repo: Repo, lines: tuple[str, ...]) -> None:
        checkout = repo.checkout
        if not repo.has_commit(self.commit):
            raise TodoError(f"Commit {self.commit} is not in {repo.github.to_wire()}, where the edit "
                            "was made.")
        if not Repo.git(checkout, "branch", "-r", "--contains", self.commit).strip():
            raise TodoError(
                f"Commit {self.commit} is on no remote branch; push it before judging edits rewritten.")
        patterns = [arg for line in lines for arg in ("-e", line)]
        found = Repo.grep(checkout, "-l", "-F", *patterns, self.commit,
                          "--", f":(glob)**/{Path(self.path).name}")
        if found:
            self.refuse(found[0])


@dataclass(frozen=True)
class DroppedVerdict(GitSettledVerdict):
    """The unit discarded the edit: no branch, remote branch or worktree of its repository holds it."""
    line = "Dropped: on no branch, remote branch or worktree"

    def refuse_held(self, repo: Repo, lines: tuple[str, ...]) -> None:
        """Refuse while any place still holds every added line: the file on disk, then any
        branch, remote branch or worktree HEAD of the repository."""
        checkout = repo.checkout
        target = Path(self.path)
        if target.is_file() and all(line in target.read_text(errors="replace") for line in lines):
            self.refuse(str(target))
        history = RepositoryReads().history_for(Checkout(checkout))
        refs = tuple(reference.commit for reference in history.refs.values())
        heads = tuple(sha for head in history.heads.values() for sha in head.required())
        patterns = [arg for line in lines for arg in ("-e", line)]
        found = Repo.grep(checkout, "-l", "-F", "--all-match", *patterns,
                                *sorted({*refs, *heads}), "--", f":(glob)**/{target.name}")
        if found:
            self.refuse(found[0].split(":", 1)[0])


@dataclass(frozen=True)
class SendBackVerdict(ToolCallVerdict, CitedStrike):
    """The tool call goes back; the same write strikes the holder and revises the order Goal."""
    reason: StrikeReason

    @property
    def line(self) -> str:
        return f"Sent back: {self.reason.text}"

    def implied_strikes(self) -> tuple[StrikeTodo, ...]:
        return (self.strike(self.expected_revision),)

    def strike(self, revision: int) -> SendBackStrike:
        return SendBackStrike(revision, self.actor, self.previous, self.reason.text,
                              self.at, evidence=self.evidence)

    def story_text(self) -> str:
        return f"{super().story_text()} (strike recorded)"

    def judged(self, current: Todo) -> Todo:
        return self.strike(current.revision).apply(current)

    def staged(self, batch: TodoBatch, call: JudgedCall) -> None:
        """A send-back revises the holder's Goal and posts, so it records after the transaction."""
        batch.alone.append(call)

    def record(self, goals: ProblemGoals, problem: str) -> Todo:
        changed = goals.send_back(problem, self)
        self.audience.of(self.previous.owner, changed).publish(
            goals, self.actor, f"{changed.id}: {self.story_text()}",
        )
        return changed


@dataclass(frozen=True)
class EditSendBackVerdict(SendBackVerdict, EditVerdict):
    """A send-back of a file edit cites lines in the checkout the edit was made in, as it
    stands on disk."""

    def prepare(self, goals: ProblemGoals, current: Todo) -> Self:
        self.require_cited(
            OrderRoots(self.edited(goals, current)[1], goals.registry.snapshot().team_project),
            WorkingTree())
        return self


@dataclass(frozen=True)
class VoidStrikeTodo(TodoOperation, StoryEvent):
    """The teammate takes back a strike recorded in error; the strike stays on the record."""
    actor: ThreadIncarnation
    strike: StrikeTodo
    reason: str
    at: EventTime = field(default_factory=lambda: EventTime.capture(time.time()))

    def story_text(self) -> str:
        return (f"{self.actor.name} voided a strike against {self.strike.previous.owner}: "
                f"{self.reason}")

    def strikes_voided(self) -> tuple[StrikeTodo, ...]:
        return (self.strike,)

    def changed(self, current: Todo) -> Todo:
        current.require_maintainer(self.actor)
        if self.strike not in current.live_strikes():
            raise TodoConflict(current)
        _text(self.reason, "Void reason", 2000)
        StrikeReason(self.reason)
        return replace(current, revision=current.revision + 1)

    def write(self, db: sqlite3.Connection, current: Todo, store: TodoStore) -> Todo:
        """Restore only after the append makes the void visible to the strike aggregate."""
        result = super().write(db, current, store)
        restored = result.holder_state.after_void(result)
        restored.upsert(db)
        return restored


@dataclass(frozen=True)
class ReleaseTodo(ReleasesHold, TodoOperation, StoryEvent, TodoHolder):
    """The teammate takes an open problem off its unit; the order and its strikes stay."""

    def remembers_assignment(self, assignment: Assignment) -> bool:
        return self.previous == assignment

    def previous_assignment(self) -> Assignment:
        """The release keeps the assignment of the holder it removed."""
        return self.previous

    def proposed_assignment(self, proposed: Assignment) -> Assignment:
        return self.previous.handed_to(proposed)

    def require_trace(self, owner: str, traced: SourceReference) -> None:
        self.previous.require_trace(owner, traced)

    def story_text(self) -> str:
        return f"{self.actor.name} released {self.previous.owner}: {self.reason.text}"
    actor: ThreadIncarnation
    previous: Assignment
    reason: StrikeReason
    at: EventTime = field(default_factory=lambda: EventTime.capture(time.time()))

    def changed(self, current: Todo) -> Todo:
        current.require_assignment(self.previous)
        return replace(current, assignment=None, revision=current.revision + 1)

    def retained_assignments(self, current: Todo, pulls: PullRequests) -> tuple[Assignment, ...]:
        return pulls.retained_assignments(current, self.previous)

    def restored(self, current: Todo) -> Todo:
        """Unstrike and the watcher restore this recorded assignment through the same write."""
        return replace(current, assignment=self.previous)


@dataclass(frozen=True)
class LeaveRequestTodo(ReleaseTodo):
    """Leaving a shared request releases only this contribution, without reviving it later."""

    def retained_assignments(self, current: Todo, pulls: PullRequests) -> tuple[Assignment, ...]:
        return ()

    def restored(self, current: Todo) -> Todo:
        return current


@dataclass(frozen=True)
class RestoreHolderTodo(TodoCommand):
    """Restore released work without reissuing its order or replacing the unit's goal."""
    actor: ThreadIncarnation
    previous: Assignment

    def proposed_work(self, store: TodoStore, problem: str) -> tuple[Todo, ...]:
        return (replace(store.get(problem), assignment=self.previous),)

    def validate(self, db: sqlite3.Connection, current: Todo, store: TodoStore) -> None:
        snapshot = store.registry_cut()
        if not self.previous.running_holders(snapshot):
            raise TodoConflict(current)
        self.previous.require_available_in(db, current.id, IncomingWork(
            frozenset({current.id}),
            frozenset(declared.id for declared in current.order.declarations)), snapshot,
            store.prepared_edits())

    def changed(self, current: Todo) -> Todo:
        current.require_maintainer(self.actor)
        current.state.require_open(current)
        current.require_previous_assignment(self.previous)
        restored = current.holder_state.restored(current)
        return (replace(restored, revision=current.revision + 1)
                if restored != current else current)


@dataclass(frozen=True)
class ReviewedOrderRun(NonInstalledRunCompletion, ApplicationOrderRun):
    """The requested source-backed review, not execution of an unwritten backend."""

    label: ClassVar[str] = "Reviewed when:"

    def holder_runs(self) -> bool:
        return False

    def merged_line(self, state: str) -> str:
        return f"{OrderRun.merged_line(self, state)}, awaiting review"


@dataclass(frozen=True, kw_only=True)
class CheckCorrection:
    """An order's replacement check, how it was prepared, why it changed and when."""

    check: OrderCheck
    preparation: Annotated[OrderCheckChange, WireTransient()] = field(
        default_factory=UnpreparedOrderCheck, kw_only=True, compare=False, repr=False,
    )


@dataclass(frozen=True, kw_only=True)
class ReopenTodo(
    CheckCorrection, ChangedWorkPreview, RestoreHolderTodo, TodoOperation, StoryEvent,
):
    """Correct mistaken completion without replacing the original work or goal."""

    review: ReviewedOrderRun
    reason: str
    at: EventTime = field(default_factory=lambda: EventTime.capture(time.time()), kw_only=True)

    def prepare(self, goals: ProblemGoals, current: Todo) -> Self:
        self.require_current(current)
        OrderCorrectionReason(self.reason)
        preparation = current.order.reopening()
        self.check.require_directory()
        self.check.require_writable()
        return replace(self, preparation=preparation)

    def corrected_order(self, order: CheckedProblemOrder) -> OpenProblemOrder:
        correction = CorrectCheckTodo(
            expected_revision=self.expected_revision, actor=self.actor, reason=self.reason,
            previous=order.check, check=self.check, at=self.at, preparation=self.preparation,
        )
        return order.corrected(correction).copy_as(ReopenedProblemOrder, run=self.review)

    def validate(self, db: sqlite3.Connection, current: Todo, store: TodoStore) -> None:
        super().validate(db, current, store)
        owner = store.registry_cut().born(self.previous.owner_identity.require_recorded().lookup)
        owner.goal.matching(self.previous.generation).require_active()

    def changed(self, current: Todo) -> Todo:
        current.require_previous_assignment(self.previous)
        replace(current, assignment=self.previous).require_maintainer(self.actor)
        return current.state.reopened(current, self)

    def archive_order(self, db: sqlite3.Connection, current: Todo, following: ProblemOrder) -> None:
        """This correction retains a completed publication under the same order id."""
        StoredOrderStory.append(db, current.id, current.order.checked())

    def story_text(self) -> str:
        return f"{self.actor.name} reopened completed work for {self.previous.owner}: {self.reason}"


@dataclass(frozen=True)
class CorrectOrderTodo(TodoOperation, declared_name=None):
    """The teammate replaces a wrong part of an open order.

    The order keeps its id, holder, review timer and strikes; a correction is not a resend."""
    actor: ThreadIncarnation
    reason: str
    previous: object
    at: EventTime = field(default_factory=lambda: EventTime.capture(time.time()), kw_only=True)

    def prepare(self, goals: ProblemGoals, current: Todo) -> Self:
        OrderCorrectionReason(self.reason)
        return self

    def changed(self, current: Todo) -> Todo:
        current.require_maintainer(self.actor)
        current.state.require_open(current)
        _text(self.reason, "Correction reason", 2000)
        return replace(current, order=current.order.corrected(self), revision=current.revision + 1)

    def corrected(self, order: OpenProblemOrder) -> OpenProblemOrder:
        if self.previous != self.part(order):
            raise TodoError("The corrected part changed since it was read; read it again.")
        replaced = self.replaced(order)
        return replace(replaced, corrections=(*replaced.corrections, self))

    @abstractmethod
    def part(self, order: OpenProblemOrder) -> object:
        """The order's current value of the part this correction replaces."""

    @abstractmethod
    def replaced(self, order: OpenProblemOrder) -> OpenProblemOrder:
        """The order with this correction's part replaced; its state may change with it."""


@dataclass(frozen=True, kw_only=True)
class CorrectCheckTodo(CheckCorrection, CorrectOrderTodo):
    """The teammate replaces a wrong check of an open order."""
    previous: OrderCheck

    def prepare(self, goals: ProblemGoals, current: Todo) -> Self:
        self.check.require_directory()
        checkout_base = goals.registry.storage_rule.checkout_base
        order = current.order.checked()
        order.require_check_acceptance(self.check, checkout_base)
        prepared = asyncio.run(order.corrected_check(self.check, checkout_base))
        return replace(super().prepare(goals, current), preparation=prepared)

    def part(self, order: OpenProblemOrder) -> OrderCheck:
        return order.check

    def replaced(self, order: OpenProblemOrder) -> OpenProblemOrder:
        self.check.require_writable()
        return self.preparation.replaced(order, self)


@dataclass(frozen=True)
class CorrectRunTodo(CorrectOrderTodo):
    """The teammate replaces the run that closes an open order, e.g. one naming deleted code."""
    previous: OrderRun
    run: OrderRun

    def part(self, order: OpenProblemOrder) -> OrderRun:
        return order.run

    def replaced(self, order: OpenProblemOrder) -> OpenProblemOrder:
        return replace(order, run=self.run)


@dataclass(frozen=True)
class CorrectOperationScopeTodo(ChangedWorkPreview, CorrectOrderTodo):
    """Correct a non-authoring assignment without granting a source edit."""
    previous: OrderScope
    scope: OperationScope

    def part(self, order: OpenProblemOrder) -> OrderScope:
        return order.scope

    def replaced(self, order: OpenProblemOrder) -> OpenProblemOrder:
        return replace(order, scope=self.scope)


@dataclass(frozen=True)
class CorrectRequestTodo(TodoOperation):
    """Restore an open problem to an explicitly named request of its creator."""
    actor: ThreadIncarnation
    previous: RequestLink
    request: OwnerRequestId
    reason: str

    def __post_init__(self) -> None:
        super().__post_init__()
        OrderCorrectionReason(self.reason)

    def require_current(self, current: Todo) -> None:
        super().require_current(current)
        current.require_maintainer(self.actor)
        current.state.require_open(current)
        if current.request != self.previous:
            raise TodoConflict(current)

    def validate(self, db: sqlite3.Connection, current: Todo, store: TodoStore) -> None:
        super().validate(db, current, store)
        OwnerRequest.require(db, id=self.request).require_open(current.creator_identity)

    def changed(self, current: Todo) -> Todo:
        self.require_current(current)
        return replace(current, request=self.request, revision=current.revision + 1)

    def story_text(self) -> str:
        return f"{self.actor.name} corrected the owner request to {self.request.value}: {self.reason}"


@dataclass(frozen=True)
class CorrectMergedLinkTodo(CorrectOrderTodo):
    """Withdraw a publication that no longer establishes this order's completion.

    This includes an unrelated prerequisite and a source superseded by a corrected criterion.
    Its merge identity remains in the correction; the order keeps its own id, check, run,
    edits and times. Other linked pull requests stay available to the forge observer."""
    previous: MergedLink

    def part(self, order: OpenProblemOrder) -> MergedLink:
        return order.merged_link(self.previous.link)

    def replaced(self, order: OpenProblemOrder) -> OpenProblemOrder:
        return order.unmerged(self.previous.link)


@dataclass(frozen=True)
class CorrectLinkTodo(CorrectOrderTodo):
    """The teammate takes a pull request off an open order that never held its work, such as
    another order's pull request recorded by a mistaken claim. The order keeps its state, holder,
    review timer, strikes and every other link; a later send carries only the links left."""
    previous: tuple[PullRequestLink, ...]
    link: PullRequestLink

    def part(self, order: OpenProblemOrder) -> tuple[PullRequestLink, ...]:
        return order.pull_requests

    def replaced(self, order: OpenProblemOrder) -> OpenProblemOrder:
        """A merged order's links are closed; CorrectMergedLinkTodo takes its merge back."""
        order.require_linkable()
        return order.unlinked(self.link)


@dataclass(frozen=True)
class WordingCorrection(TodoOperation, StoryEvent):
    """Core's answer to a published unit message whose words hide what happened; no strike."""
    message_id: MessageId
    words: tuple[str, ...]
    at: EventTime = field(kw_only=True)

    def story_text(self) -> str:
        return f"Wording corrected on {self.message_id}: {', '.join(self.words)}"

    def authored_by(self, actor: ThreadIncarnation) -> Self:
        return self

    def changed(self, current: Todo) -> Todo:
        return replace(current, revision=current.revision + 1)


@dataclass(frozen=True)
class OrderMessage(TodoOperation, StoryEvent):
    """The bus message the teammate sent this order in; a verdict citing it lands here."""
    actor: ThreadIncarnation
    message_id: MessageId
    at: EventTime = field(kw_only=True)

    def story_text(self) -> str:
        return f"{self.actor.name} sent order message {self.message_id}"

    def changed(self, current: Todo) -> Todo:
        current.require_maintainer(self.actor)
        return replace(current, revision=current.revision + 1)


class PullRequestAdoption(ABC):
    """Why recording this existing link is admitted at the current work stage."""

    @abstractmethod
    def require(self, order: CheckedProblemOrder, link: PullRequestLink) -> None: ...


class NewWorkPullRequestAdoption(PullRequestAdoption):
    def require(self, order: CheckedProblemOrder, link: PullRequestLink) -> None:
        order.require_linkable()


@dataclass(frozen=True)
class ObservedPullRequestAdoption(PullRequestAdoption):
    order: CheckedProblemOrder
    link: PullRequestLink

    def require(self, order: CheckedProblemOrder, link: PullRequestLink) -> None:
        if (order, link) != (self.order, self.link):
            raise TodoError("The observed pull request belongs to another order or link.")


@dataclass(frozen=True)
class RecordPullRequest(TodoCommand):
    actor: ThreadIncarnation
    link: PullRequestLink
    generation: GoalId
    adoption: Annotated[PullRequestAdoption, WireTransient()] = field(
        default_factory=NewWorkPullRequestAdoption, kw_only=True, compare=False, repr=False,
    )

    @classmethod
    def for_order(cls, todo: Todo, actor: ThreadIncarnation, link: PullRequestLink) -> Self:
        """Creation and adoption derive the same revision and hold from the actual order."""
        return cls(todo.revision, actor, link, todo.held().generation,
                   adoption=todo.order.checked().prepare_link(link))

    def prepare(self, goals: ProblemGoals, current: Todo) -> Self:
        self.require_current(current)
        return replace(self, adoption=current.order.checked().prepare_link(self.link))

    def validate(self, db: sqlite3.Connection, current: Todo, store: TodoStore) -> None:
        """A companion link is checked against the registered project under the write."""
        self.require_repository(store.registry_cut().team_project, current, self.link.repo)

    @staticmethod
    def require_repository(project: TeamProject, todo: Todo, repository: RepositoryName) -> None:
        """Creation preflight and the stored link share the project's repository rule."""
        if repository not in project.linkable(todo.repo):
            raise TodoError(f"{repository.to_wire()} is not a repository of this team's "
                            f"project; {todo.id} links only registered repositories.")

    def changed(self, current: Todo) -> Todo:
        current.require_actor(self.actor, self.generation)
        order = current.order.checked()
        if self.link in order.pull_requests:
            return current
        self.adoption.require(order, self.link)
        current.state.require_open(current)
        return replace(current, revision=current.revision + 1, order=order.linked_to(self.link))


@dataclass(frozen=True)
class ServeTodo(TodoOperation):
    """The teammate names the plan phase an open order serves; it keeps its id and holder."""
    actor: ThreadIncarnation
    serves: type[OrderPhase]

    def changed(self, current: Todo) -> Todo:
        current.require_maintainer(self.actor)
        return replace(current, order=current.order.for_phase(self.serves),
                       revision=current.revision + 1)


@dataclass(frozen=True)
class ClaimOrder(TodoCommand):
    """Only the holder records a claim; its answer is published from the retained value."""

    actor: ThreadIncarnation
    generation: GoalId
    claim: OrderClaim

    def record(self, goals: ProblemGoals, problem: str) -> Todo:
        """Retain the publication's actual address before saving its content identity."""
        with NativeCapture(goals.bus) as boundary:
            current = goals.todos.get(problem)
            target = self.claim.reviewer.target(current)
            target.require_publication(
                self.claim.message, boundary.registry, goals.bus.require_channel)
            message = replace(
                self.claim.message,
                sender=boundary.registry.canonical_name(self.claim.message.sender),
                target=target.selected_name(boundary.registry),
            )
            prepared = replace(self, claim=replace(self.claim, message=message))
            with boundary.registry_cut.current():
                return super(ClaimOrder, prepared).record(goals, problem)

    def changed(self, current: Todo) -> Todo:
        current.state.require_open(current)
        current.require_assignee(self.actor, self.generation)
        order = current.order.checked().claimed(self.claim)
        return replace(current, order=order, revision=current.revision + 1)

    def after_record(self, goals: ProblemGoals, changed: Todo) -> None:
        """A storage refusal after the Todo committed leaves the claim saved with its
        publication unresolved; a record the bus committed before its completion failed
        stays CommittedMessageError, which carries that original."""
        try:
            goals.bus.publisher.publish_ordinary(
                self.claim.message, destination=self.claim.reviewer.target(changed),
                origin=AgentOrigin())
        except (OSError, sqlite3.Error) as error:
            raise ClaimPublicationUnavailable(changed.id, self.claim) from error


class ResumeClaimOrder(ClaimOrder):
    """The identical deliver call publishes the order's current claim again, from its frozen
    addresses; nothing is claimed again and the Todo is not written.

    In the Todo transaction it requires the expected revision, the open state, the holder's
    birth and generation, and this exact claim among the order's current claims, so a claim
    replaced or reissued since the call read it, or never retained, refuses before any
    publication. A sender or teammate whose address changed since the claim was retained
    refuses too: following a renamed or reused thread name would change who it is from or to."""

    def record(self, goals: ProblemGoals, problem: str) -> Todo:
        with NativeCapture(goals.bus) as boundary:
            current = goals.todos.get(problem)
            target = self.claim.reviewer.target(current)
            target.require_publication(
                self.claim.message, boundary.registry, goals.bus.require_channel)
            retained = (self.claim.message.sender, self.claim.message.target)
            current_addresses = (boundary.registry.canonical_name(self.claim.message.sender),
                                 target.selected_name(boundary.registry))
            if current_addresses != retained:
                raise TodoError(
                    f"{problem}'s retained claim was addressed {retained[0]} -> {retained[1]}, "
                    f"now {current_addresses[0]} -> {current_addresses[1]}; it is not resent "
                    "under another identity.")
            with boundary.registry_cut.current():
                return super(ClaimOrder, self).record(goals, problem)

    def changed(self, current: Todo) -> Todo:
        current.state.require_open(current)
        current.require_assignee(self.actor, self.generation)
        if self.claim not in current.order.team_claims():
            raise TodoError(
                f"{current.id} does not hold the claim of {self.claim.head} "
                f"(message {self.claim.message.message_id}); nothing is published.")
        return current


@dataclass(frozen=True)
class DeliverTodo(TodoOperation, declared_name=None):
    """Internal delivery command; the order-done tool owns its wire boundary and claims."""

    actor: ThreadIncarnation
    delivery: OrderDelivery
    order_id: OrderId
    verified_claims: Annotated[dict[ProgressClaim, tuple[str, ...]], WireTransient()] = field(
        default_factory=dict, kw_only=True, repr=False, compare=False,
    )

    def require_current(self, current: Todo) -> None:
        super().require_current(current)
        current.require_maintainer(self.actor)
        current.state.require_open(current)
        current.order.require_delivery(self.order_id)

    def prepare(self, goals, current):
        self.require_current(current)
        verified = self.delivery.verified(current, goals.registry, self.verified_claims)
        try:
            delivered = asyncio.run(verified)
        except OrderCheckFailedError as error:
            self.delivery.check_failed(goals, current, error)
            raise
        return replace(self, delivery=delivered)

    def changed(self, current: Todo) -> Todo:
        self.delivery.at.require_delivery()
        return current.order.checked().scope.completed(current, self.delivery)


@dataclass(frozen=True)
class CloseOrderTodo(TodoOperation, declared_name=None):
    """The teammate records the order's terminal state and closes its problem in one revision."""
    actor: ThreadIncarnation

    @abstractmethod
    def closed(self, current: Todo) -> ProblemOrder: ...

    def require_current(self, current: Todo) -> None:
        super().require_current(current)
        current.require_maintainer(self.actor)

    def changed(self, current: Todo) -> Todo:
        return DoneTodoState.closed(current, self.closed(current))


@dataclass(frozen=True)
class ObservedRunTodo(CloseOrderTodo, declared_name=None):
    """Capture the selected application target once, before recording its run."""
    works: str
    artifact: str
    target: Annotated[ApplicationTarget, WireOmitDefault()] = field(
        default_factory=RuntimeApplicationTarget, kw_only=True,
    )
    application_build: Annotated[BuildIdentity, WireTransient()] = field(
        default_factory=UnrecordedBuildIdentity, kw_only=True,
    )

    def observe_application(self, current: Todo) -> BuildIdentity:
        return self.target.observe(current.repository)

    def prepare(self, goals: ProblemGoals, current: Todo) -> Self:
        self.require_current(current)
        if not Path(self.artifact).is_file():
            raise TodoError("Retain the requested run artifact before closing.")
        return replace(self, application_build=self.observe_application(current))


@dataclass(frozen=True)
class RecordRunTodo(ObservedRunTodo):
    """The declared run selects source review or installed application evidence."""

    def observe_application(self, current: Todo) -> BuildIdentity:
        return current.order.checked().run.observe_application(self.target, current.repository)

    def closed(self, current: Todo) -> ProblemOrder:
        order = current.order.checked()
        return order.run.complete(order, self.works, self.artifact, self.application_build)


@dataclass(frozen=True)
class InstallTodo(ObservedRunTodo):
    def closed(self, current: Todo) -> ProblemOrder:
        order = current.order.checked()
        self.application_build.require_application().containing(
            order.installation_commits, order.check.directory,
        ).require()
        return order.installed(self.works, self.artifact, self.application_build)


@dataclass(frozen=True)
class WithdrawTodo(ReleasesHold, CloseOrderTodo):
    """An open order retired with its reason leaves its problem with no strike. The order
    already records who held it; the caller names only the order and why."""
    why: str
    superseded_by: Successor = NoSuccessor()

    def closed(self, current: Todo) -> ProblemOrder:
        order = current.order.withdrawn(
            current.holder_state.previous_assignment(), self.why, self.superseded_by)
        _text(self.why, "Withdrawal reason", 2000)
        return order


@dataclass(frozen=True)
class ChangeTodoState(TodoOperation):
    state: type[TodoState]
    actor: ThreadIncarnation
    generation: GoalId | None

    def prepare(self, goals, current):
        self.state.prepare_change(goals, current)
        return self

    def changed(self, current: Todo) -> Todo:
        return current.state.change(current, self)


@dataclass(frozen=True, slots=True)
class OwnerRequest(
    TodoStoreRows,
    TypedTable,
    SharedFileTables,
    DurableTables,
    DisclosedRecord,
):
    """One original ask and its participation, independent of any current turn goal."""

    indexes = (
        Index(("teammate_created_at", "state", "created_at")),
        Index(("state", "created_at", "id")),
    )

    id: Annotated[OwnerRequestId, DisclosureIdentity(), Column(primary_key=True, storage=TextStorage)]
    teammate: RecordedThreadIncarnation
    teammate_created_at: ClassVar[Generated] = Generated(
        float, Column(generated="json_extract({teammate}, '$.created_at')"),
    )
    text: str
    state: RequestState = OpenRequestState()
    directives: tuple[RequestDirective, ...] = ()
    created_at: float = field(default_factory=time.time)
    contributors: tuple[RecordedThreadIncarnation, ...] = ()
    """People who joined beyond an individual order; serving orders also contribute their actors."""

    def __post_init__(self) -> None:
        if not self.text.strip():
            raise TodoError("An owner request needs its text.")

    @classmethod
    def new(cls, requester: ThreadIncarnation, text: str) -> Self:
        return cls(OwnerRequestId.new(), requester.require_recorded(), text)

    def with_contributor(self, actor: ThreadIncarnation) -> Self:
        """Join the ask without replacing its recipient, another goal, or any serving order."""
        self.state.require_open(self.id)
        return replace(self, contributors=tuple(dict.fromkeys((
            *self.contributors, actor.require_recorded(),
        ))))

    def without_contributor(self, actor: ThreadIncarnation) -> Self:
        """An empty roster leaves the request open, with its original directives and outcome."""
        self.state.require_open(self.id)
        identity = actor.require_recorded()
        return replace(self, contributors=tuple(
            contributor for contributor in self.contributors if contributor != identity
        ))

    def require_maintainer(self, actor: ThreadIncarnation) -> None:
        if not any(actor.acts_for(member) for member in (self.teammate, *self.contributors)):
            raise ForeignRequest(f"Request {self.id.value} is outside this actor's work scope.")

    def require_open(self, actor: ThreadIncarnation) -> OpenRequestState:
        self.require_maintainer(actor)
        return self.state.require_open(self.id)

    def at_revision(self, directives: tuple[RequestDirective, ...]) -> RequestAtRevision:
        if self.directives[:len(directives)] != directives:
            raise TodoError(f"Request {self.id.value} history is not a recorded directive prefix.")
        return RequestAtRevision(self.id, len(directives))

    def directive_messages(
        self, source: BusReader, recipient: ThreadLookup,
    ) -> tuple[tuple[RequestDirective, Message], ...]:
        """A committed answer survives its representative's rename or retirement.

        Receipt and response authority is checked when the answer is published,
        not reconstructed from whichever authors are in a channel at read time.
        """
        references = source.unanswered_references(tuple(directive.seq for directive in self.directives))
        unreceived = frozenset(source.unreceived((recipient,), references))
        unanswered = {reference.seq for reference in references if reference not in unreceived}
        return tuple((directive, directive.original(source)) for directive in self.directives
                     if directive.seq in unanswered)


@dataclass(frozen=True, slots=True)
class Todo(TodoStoreRows, TypedTable, GoalAssignment):
    unit_index: ClassVar[ExpressionIndex] = ExpressionIndex((
        Assignment.sql_field('owner_created'), '{state}',
    ))
    problem_index: ClassVar[ExpressionIndex] = ExpressionIndex((ProblemNumber.sql_number('{id}'),))
    serving_request: ClassVar[str] = (
        f'json_extract("order",\'$.{ProblemOrder.family_discriminator}\') '
        f'IN {DeliverableProblemOrder.sql_choices()}'
    )
    indexes = (Index(("creator", "creator_created", "state")), Index(("state",)),
               unit_index, problem_index, Index(("request",)),
               Index(("request",), where=serving_request))

    id: Annotated[str, Column(primary_key=True)]
    repo: Annotated[RepositoryName, Column(storage=TextStorage)]
    text: str
    creator: str
    creator_created: float
    state: type[TodoState]
    revision: Annotated[int, Column(check="revision>0")]
    request: Annotated[
        RequestLink, Column(storage=TextStorage, nullable=True, references=TableReference(OwnerRequest, ("id",))),
    ]
    assignment: Assignment | None
    order: ProblemOrder
    review_at: EventTime = field(default_factory=UnrecordedEventTime)
    """When the teammate next reviews the held order; the unit is never shown it."""
    history: Annotated[TodoHistory, WireTransient()] = field(
        default_factory=lambda: TodoHistory(), compare=False, repr=False,
    )

    @classmethod
    def capture_rows(cls, db: sqlite3.Connection, where: str, parameters: tuple) -> CapturedRows[Todo]:
        return cls.capture(db.execute(
            f"SELECT * FROM {cls.declared_name} WHERE {cls._sql(where)} ORDER BY rowid",
            parameters))

    @property
    def repository(self) -> Repo:
        """The check's checkout owns its origin; the problem keeps its separate home."""
        return Repo.of(self.order.checked().check.directory)

    @property
    def judged_calls(self) -> tuple[ToolCallId, ...]:
        return self.history.facts_for(self.id).judged_calls

    def goal_summary(self) -> str:
        """One-line objective naming this problem and its defect."""
        return f"{self.id}: {self.text}"

    def goal_instructions(self) -> tuple[str, ...]:
        """The original pending order contributes one instruction, every other order none."""
        return tuple(item.order.instructions(item)
                     for item in self.order.items_with(Pending, self))

    def progress_line(self) -> str:
        return " · ".join((f"{self.id}: {self.state.display_label()}", f"Order: {self.order.line}",
                           *(verdict.line for verdict in OrderVerdict.latest(self))))

    @property
    def order_history(self) -> tuple[CheckedProblemOrder, ...]:
        return (*self.history.events(self.id, CheckedProblemOrder), *self.order.declarations)

    def recurrence(
        self, declarations: tuple[Declaration, ...], root: Path, now: float,
    ) -> str | None:
        recent = tuple(order for order in self.order_history
                       if order.recurs_within(declarations, root, now))
        if not recent:
            return None
        previous = max(recent, key=lambda order: order.at.chronology())
        age = now - previous.at.recorded_at("An earlier order")
        finding = ''.join(f'; {line}' for line in previous.finding.instructions())
        return f'{self.id}: {previous.owner.to_wire()} ({age:.0f}s old){finding}'

    @property
    def held_order_ids(self) -> tuple[OrderId, ...]:
        return (*self.history.facts_for(self.id).order_ids, *(order.id for order in self.order.declarations))

    @property
    def first_ordered_at(self) -> float:
        return min((self.order.checked().at.recorded_at("An order"),
                    *self.history.facts_for(self.id).ordered_at))

    @property
    def named_commits(self) -> CommitFilter:
        return CommitsNaming(self.id)

    @classmethod
    def ordered(cls, todo_id: str, repo: RepositoryName, text: str, creator: ThreadIncarnation,
                assignment: Assignment, review_at: EventTime,
                order: PendingProblemOrder | MergedProblemOrder,
                request: OwnerRequestId) -> Todo:
        _text(todo_id, "Todo ID", 128)
        _text(text, "Todo text", 2000)
        review_at.require_recorded("A review time")
        return cls(todo_id, repo, text, creator.name, creator.wire_birth, OpenTodoState,
                   1, request, assignment, order, review_at)

    @property
    def pending(self):
        return bool(self.order.items_with(Pending, self))

    def story_sources(self) -> tuple[StorySource, ...]:
        events = self.history.sources(self.id)
        implied = frozenset(strike for event in events for strike in event.implied_strikes())
        return (self.order, *(event for event in events if event not in implied))

    def story(self) -> ProblemStory:
        events = tuple(sorted(
            (event for source in self.story_sources() for event in source.story()),
            key=lambda event: event.at.chronology(),
        ))
        return ProblemStory(self.id, self.order.line, events)

    @property
    def review_window(self) -> float:
        """The measured time from the order to its first review; each later review is one more."""
        return (self.review_at.recorded_at("A review time")
                - self.order.checked().at.recorded_at("An order"))

    def timer_up(self, now: float) -> RecordedEventTime | None:
        """The review round an undelivered order is in at ``now``. Like an item timer it comes
        back every window until the order is delivered; no round strikes or moves anyone."""
        first = self.review_at.recorded_at("A review time")
        if not self.pending or now < first:
            return None
        rounds = (now - first) // self.review_window
        return RecordedEventTime(first + rounds * self.review_window)

    @property
    def handed_out_on_release(self) -> bool:
        """Whoever released this row last says whether an idle unit gets it unasked."""
        return any(actor.hands_out_released_work()
                   for actor in self.history.facts_for(self.id).release_actors)

    def reissued_review(self, at: float) -> EventTime:
        """A reissued order keeps its measured window from its reissue time."""
        return RecordedEventTime(at + self.review_window)

    @property
    def creator_identity(self) -> ThreadIncarnation:
        return RecordedThreadIncarnation(self.creator, self.creator_created)

    @property
    def holder(self) -> str | None:
        """The unit holding this problem; None once it is closed or released."""
        return next((held.owner for held in self.current_holder.current_assignments()), None)

    @property
    @boundary_decoder
    def current_holder(self) -> TodoHolder:
        """Current assignment is row state; board reads never open its story."""
        if self.assignment is not None:
            return self.assignment
        return NoTodoHolder()

    @property
    def holder_state(self) -> TodoHolder:
        """Reassignment may consult the last release, not the whole release history."""
        return self.current_holder.last_known(self.history, self.id)

    def held(self) -> Assignment:
        """The open order's assignment; a problem nobody holds has no order work."""
        return self.current_holder.held(self)

    @property
    def strike_count(self) -> int:
        return self.current_holder.strike_count(self.history.facts_for(self.id))

    def live_strikes(self) -> tuple[StrikeTodo, ...]:
        """The live strike records, newest first; scalar counts use the aggregate."""
        return self.history.live_strikes(self.id)

    def struck_on_order(self, unit: ThreadIncarnation) -> bool:
        """A live strike on ``unit`` recorded since the current order was sent; a send-back that
        replaces this order is that same miss, so it counts no second strike."""
        since = self.order.at.recorded_at("An order")
        return any(count.owner_identity == unit and count.latest.since(since)
                   for count in self.history.facts_for(self.id).strike_totals)

    def strikes_against(self, unit: ThreadIncarnation) -> int:
        """The live strikes recorded against ``unit`` on this Todo."""
        return self.history.facts_for(self.id).strike_count(unit)

    def require_result(self, result: Todo) -> None:
        if self != result:
            raise TodoConflict(self)

    def require_revision(self, expected: int) -> None:
        if self.revision != expected:
            raise TodoConflict(self)

    def require_assignment(self, expected: Assignment | None) -> None:
        if self.assignment != expected:
            raise TodoConflict(self)

    def require_previous_assignment(self, expected: Assignment) -> None:
        if self.holder_state.previous_assignment() != expected:
            raise TodoConflict(self)

    @boundary_decoder
    def require_assignee(self, actor: ThreadIncarnation, generation: GoalId | None) -> None:
        if generation is None or not self.current_holder.owned_by(actor, generation):
            raise TodoConflict(self)

    def proposed_assignment(self, proposed: Assignment) -> Assignment:
        return self.holder_state.proposed_assignment(proposed)

    def assigned(self, proposed: Assignment, traced: SourceReference,
                 actor: ThreadIncarnation) -> Todo:
        self.order.require_reassignment(self, proposed)
        holder = self.holder_state
        holder.require_trace(proposed.owner, traced)
        proposed = holder.successor(proposed, self)
        return replace(self, assignment=proposed, revision=self.revision + 1)

    @property
    def latest_message(self) -> OrderMessage:
        messages = self.history.events(self.id, OrderMessage, limit=1, descending=True)
        if not messages:
            raise TodoError(f"{self.holder} holds {self.id}, but no order message was recorded.")
        return messages[0]

    def require_fold(self, target: Todo, why: str) -> None:
        self.state.require_open(self)
        target.state.require_open(target)
        if self.id == target.id:
            raise TodoError("Fold needs two different open problems.")
        if len(why.split()) < 8:
            raise TodoError("Say why they are the same problem in 8+ words.")
        self.order.folded(target.id, why)

    def require_maintainer(self, actor: ThreadIncarnation) -> None:
        if not (actor.acts_for(self.creator_identity)
                or self.current_holder.represented_by(actor)):
            raise NotWorkMaintainer(self, actor)

    def require_actor(self, actor: ThreadIncarnation, generation: GoalId | None) -> None:
        if not actor.acts_for(self.creator_identity):
            self.require_assignee(actor, generation)

    def require_same_creation(self, proposed: Todo) -> None:
        self.require_result(
            replace(
                self,
                id=proposed.id,
                repo=proposed.repo,
                text=proposed.text,
                creator=proposed.creator,
                creator_created=proposed.creator_created,
                request=proposed.request,
                review_at=proposed.review_at,
                order=proposed.order,
            )
        )


class TodoConflict(TodoError):
    """The expected revision, assignee or generation is no longer current."""

    def __init__(self, current: Todo) -> None:
        self.current = current
        owner = current.assignment.owner if current.assignment else "unassigned"
        super().__init__(f"Todo {current.id} changed (revision {current.revision}, owner {owner}).")


def _text(value: str, label: str, limit: int) -> str:
    if type(value) is not str or not value.strip() or len(value) > limit:
        raise TodoError(f"{label} must be nonempty and at most {limit} characters.")
    return value


def _thread(thread: Thread) -> ThreadIncarnation:
    thread.role.require_executable(
        TodoError("Assignments require an executable registered thread snapshot.")
    )
    thread.work_state.require_assignment()
    return _participant(thread)


def _participant(thread: Thread) -> ThreadIncarnation:
    _text(thread.name, "Thread name", 128)
    try:
        thread.incarnation.require_recorded()
    except ValueError as error:
        raise TodoError("Creator requires a recorded incarnation") from error
    return thread.incarnation


@dataclass(frozen=True)
class ProblemAllocation(TodoStoreRows, TypedTable):
    """Only issued, unsent numbers; creating a Todo removes its allocation row.

    SQLite's sequence remembers issuance, while Todo.id owns every created identity.
    """

    number: Annotated[int, Column(primary_key=True, auto_increment=True)]
    renamed_from = ("problem_number",)

    @classmethod
    def reserve(cls, db: sqlite3.Connection, text: str) -> ProblemNumber:
        try:
            problem = ProblemNumber.parse(text)
        except ValueError as error:
            raise TodoError(f'Malformed problem ID: {text!r}') from error
        return cls.issue(db, problem)

    @classmethod
    def issue(cls, db: sqlite3.Connection, problem: ProblemNumber) -> ProblemNumber:
        cls(problem.number).insert(db)
        return problem

    @classmethod
    def allocate(cls, db: sqlite3.Connection) -> ProblemNumber:
        number, = db.execute(
            f'SELECT max(COALESCE((SELECT max({Todo.problem_index.term_sql(Todo)}) '
            f'FROM "{Todo.declared_name}"), 0), '
            'COALESCE((SELECT seq FROM sqlite_sequence WHERE name=?), 0)) + 1',
            (cls.declared_name,)).fetchone()
        return cls.issue(db, ProblemNumber(number))


@dataclass(frozen=True, kw_only=True)
class StrikeTotal(Assignment):
    total: int
    latest: EventTime


@dataclass(frozen=True)
class StoryFacts(TypedRow):
    """One disposable aggregate per problem, not another persisted board."""

    problem: str
    last_seq: int = 0
    strike_totals: tuple[StrikeTotal, ...] = ()
    order_ids: tuple[OrderId, ...] = ()
    ordered_at: tuple[float, ...] = ()
    judged_calls: tuple[ToolCallId, ...] = ()
    send_backs: tuple[float, ...] = ()
    release_actors: tuple[ThreadIncarnation, ...] = ()
    previous_holders: tuple[Assignment, ...] = ()

    def strike_count(self, unit: ThreadIncarnation) -> int:
        return sum(count.total for count in self.strike_totals if count.owner_identity == unit)

    @classmethod
    def by_problem(cls, problems: Iterable[str], rows: Iterable[Self]) -> dict[str, Self]:
        return {**{problem: cls(problem) for problem in problems},
                **{fact.problem: fact for fact in rows}}


@dataclass(frozen=True, slots=True)
class NoVoidedStrike(NullMember):
    """This story event does not void another strike."""


@dataclass(frozen=True)
class StoredOrderStory(TodoStoreRows, NoUpdate, NoDelete, TypedTable):
    """One append-only event. Scalar queries derive from these generated columns."""

    seq: Annotated[int, Column(primary_key=True, auto_increment=True)]
    problem: Annotated[str, Column(index=True)]
    event: TodoCommand | CheckedProblemOrder
    voids: Annotated[int | NoVoidedStrike, Column(index=True)] = field(default_factory=NoVoidedStrike)
    kind: ClassVar[Generated] = Generated(
        str, Column(generated=f"json_extract({{event}}, '$.{TodoCommand.family_discriminator}')"),
    )
    call_id: ClassVar[Generated] = Generated(ToolCallId, Column(nullable=True, generated=
        f"json_extract({{event}}, '$.{FieldCodec.record_key(ToolCallVerdict, 'tool_call_id')}')"))
    order_id: ClassVar[Generated] = Generated(OrderId, Column(nullable=True, generated=
        f"json_extract({{event}}, '$.{FieldCodec.record_key(CheckedProblemOrder, 'id')}')"))
    event_at: ClassVar[Generated] = Generated(float, Column(nullable=True, generated=
        f"json_extract({{event}}, '$.{FieldCodec.record_key(StrikeTodo, 'at')}"
        f".{FieldCodec.record_key(RecordedEventTime, 'at')}')"))
    strike_owner: ClassVar[Generated] = Generated(str, Column(nullable=True, generated=
        f"json_extract({{event}}, '$.{FieldCodec.record_key(StrikeTodo, 'previous')}"
        f".{FieldCodec.record_key(Assignment, 'owner')}')"))
    strike_created: ClassVar[Generated] = Generated(float, Column(nullable=True, generated=
        f"json_extract({{event}}, '$.{FieldCodec.record_key(StrikeTodo, 'previous')}"
        f".{FieldCodec.record_key(Assignment, 'owner_created')}')"))
    strike_assignment: ClassVar[Generated] = Generated(Assignment, Column(nullable=True, generated=
        f"json_extract({{event}}, '$.{FieldCodec.record_key(StrikeTodo, 'previous')}')"))
    actor: ClassVar[Generated] = Generated(ThreadIncarnation, Column(nullable=True, generated=
        f"json_extract({{event}}, '$.{FieldCodec.record_key(ReleaseTodo, 'actor')}')"))
    assignment_goal: ClassVar[str] = (
        f"json_extract({{strike_assignment}}, '$.{FieldCodec.record_key(Assignment, 'generation')}')"
    )
    assignment_index: ClassVar[ExpressionIndex] = ExpressionIndex((
        "{strike_created}", assignment_goal, "{problem}",
    ))
    indexes = (Index(("problem", "kind", "seq")), assignment_index)

    @classmethod
    def references(cls) -> tuple[ForeignKey, ...]:
        return (ForeignKey(cls, ("seq",), ("voids",)),)

    @classmethod
    def append(cls, db: sqlite3.Connection, problem: str,
               event: TodoCommand | CheckedProblemOrder) -> None:
        voids = next((cls.strike_seq(db, problem, strike) for strike in event.strikes_voided()),
                     NoVoidedStrike())
        cls.insert_values(db, problem=problem, event=event, voids=voids)

    @classmethod
    def strike_seq(cls, db: sqlite3.Connection, problem: str, strike: StrikeTodo) -> int:
        for row in cls.select(db, problem=problem, where=f"{{kind}} IN {StrikeTodo.sql_choices()}",
                              order_by=("seq",), descending=True):
            if row.event == strike:
                return row.seq
        raise TodoError(f"{problem}: the strike being voided has no stored event.")

    @classmethod
    def archive(cls, db: sqlite3.Connection, current: Todo, following: ProblemOrder) -> None:
        retained = {order.id for order in following.declarations}
        for order in current.order.declarations:
            if order.id not in retained and not cls.count(db, problem=current.id, order_id=order.id):
                cls.append(db, current.id, order)

    @classmethod
    def events_as[Event: TodoCommand | CheckedProblemOrder](
        cls, db: sqlite3.Connection, problem: str, member: type[Event], *,
        before: int, limit: int = -1, descending: bool = False,
    ) -> tuple[Event, ...]:
        return tuple(cast(Event, row.event) for row in cls.select(
            db, problem=problem, where=f"{{kind}} IN {member.sql_choices()} AND {{seq}}<=?",
            parameters=(before,), order_by=("seq",), descending=descending, limit=limit))

    @classmethod
    def live_strike_predicate(cls, source: str, before: str) -> str:
        """A strike exists at the snapshot bound and has no void at that same bound."""
        return (
            f"{source}.{{kind}} IN {StrikeTodo.sql_choices()} AND {source}.{{seq}}<={before} "
            f"AND NOT EXISTS (SELECT 1 FROM {cls.declared_name} v "
            f"WHERE v.{{voids}}={source}.{{seq}} AND v.{{seq}}<={before})"
        )

    @classmethod
    def live_strikes(cls, db: sqlite3.Connection, problem: str, *,
                     before: int) -> tuple[StrikeTodo, ...]:
        return tuple(cast(StrikeTodo, row.event) for row in cls.select(
            db, problem=problem, where=cls.live_strike_predicate(cls.declared_name, "?"),
            parameters=(before, before), order_by=("seq",), descending=True))

    @classmethod
    def bound_for(cls, db: sqlite3.Connection, problem: str) -> int:
        (bound,) = db.execute(cls._sql(
            f"SELECT COALESCE(max({{seq}}),0) FROM {cls.declared_name} WHERE {{problem}}=?"),
            (problem,)).fetchone()
        return FieldCodec.decode(int, bound)

    @classmethod
    def captured_facts_for(cls, db: sqlite3.Connection, problems: tuple[str, ...]) -> CapturedRows[StoryFacts]:
        """Copy one aggregate result per listing, without decoding under the snapshot."""
        if not problems:
            return CapturedRows(StoryFacts, StoryFacts.columns(), ())
        slots = ','.join('?' for _ in problems)
        total = FieldCodec.record_key(StrikeTotal, "total")
        latest = FieldCodec.record_key(StrikeTotal, "latest")
        query = cls._sql(f"""
            WITH selected AS (
                SELECT problem, seq, kind, call_id, order_id, event_at, strike_owner,
                    strike_created, strike_assignment, actor,
                    json_extract({{event}}, '$.{FieldCodec.record_key(StrikeTodo, 'at')}') event_time
                FROM {cls.declared_name} WHERE {{problem}} IN ({slots})
            ), live AS (
                SELECT s.problem, s.strike_assignment, count(*) total,
                    json_extract(json_group_array(json(s.event_time) ORDER BY s.event_at DESC, s.seq DESC), '$[0]') latest
                FROM selected s
                WHERE {cls.live_strike_predicate('s', '(SELECT max(seq) FROM selected)')}
                GROUP BY s.problem, s.strike_owner, s.strike_created
            ), counts AS (
                SELECT problem, json_group_array(json_patch(json(strike_assignment), json_object(
                    '{total}', total, '{latest}', json(latest)))) strike_totals
                FROM live GROUP BY problem
            ), releases AS (
                SELECT problem, actor, max(seq),
                    json_group_array(DISTINCT json(strike_assignment)) previous_holders FROM selected
                WHERE kind IN {ReleaseTodo.sql_choices()} GROUP BY problem
            ), facts AS (
                SELECT problem, max(seq) last_seq,
                    json_group_array(order_id ORDER BY seq DESC) FILTER (WHERE order_id IS NOT NULL) order_ids,
                    json_group_array(event_at) FILTER (WHERE kind IN {CheckedProblemOrder.sql_choices()}
                        AND event_at IS NOT NULL) ordered_at,
                    json_group_array(call_id ORDER BY seq DESC) FILTER (WHERE call_id IS NOT NULL) judged_calls,
                    json_group_array(event_at ORDER BY seq DESC) FILTER (WHERE kind IN {SendBackVerdict.sql_choices()}
                        AND event_at IS NOT NULL) send_backs
                FROM selected GROUP BY problem
            )
            SELECT f.problem, f.last_seq, COALESCE(c.strike_totals, '[]') strike_totals,
                f.order_ids, f.ordered_at, f.judged_calls, f.send_backs,
                COALESCE(r.previous_holders, '[]') previous_holders,
                json_group_array(json(r.actor)) FILTER (WHERE r.actor IS NOT NULL) release_actors
            FROM facts f LEFT JOIN counts c ON c.problem=f.problem
            LEFT JOIN releases r ON r.problem=f.problem GROUP BY f.problem
        """)
        return StoryFacts.capture(db.execute(query, problems))


@dataclass(frozen=True)
class MaintainsWork(TodoCommand, declared_name=None):
    """Shared maintenance of a problem: the actor must work within the problem's request."""

    actor: ThreadIncarnation

    def validate(self, db: sqlite3.Connection, current: Todo, store: TodoStore) -> None:
        current.require_maintainer(self.actor)
        super().validate(db, current, store)


@dataclass(frozen=True)
class DropTodo(ReleasesHold):
    """A newer live order to the same holder replaces an older one, without a strike."""

    actor: ThreadIncarnation
    newer: ExpectedProblem
    replacing_message: MessageId

    def validate(self, db: sqlite3.Connection, current: Todo, store: TodoStore) -> None:
        super().validate(db, current, store)
        store._current(db, self.newer.problem).require_revision(self.newer.expected_revision)

    def changed(self, current: Todo) -> Todo:
        return replace(
            current, assignment=None, revision=current.revision + 1,
            order=current.order.copy_as(DroppedProblemOrder, replacing_message=self.replacing_message))

    def history_events(self, current: Todo) -> tuple[ReleaseTodo, ...]:
        return (ReleaseTodo(current.revision, self.actor, current.held(), StrikeReason(
            f"Order {current.id} replaced by newer {self.newer.problem} without a strike.")),)


@dataclass(frozen=True)
class FoldSourceTodo(MaintainsWork, ReleasesHold):
    """A problem folded into another closes with the reason they are one problem."""

    actor: ThreadIncarnation
    into: ExpectedProblem
    why: str

    def validate(self, db: sqlite3.Connection, current: Todo, store: TodoStore) -> None:
        super().validate(db, current, store)
        target = store._current(db, self.into.problem)
        target.require_revision(self.into.expected_revision)
        current.require_fold(target, self.why)

    def changed(self, current: Todo) -> Todo:
        return replace(current, state=DoneTodoState, assignment=None, revision=current.revision + 1,
                       order=current.order.folded(self.into.problem, self.why))


@dataclass(frozen=True)
class FoldTargetTodo(MaintainsWork, ReleasesHold):
    """The problem a fold lands in keeps the folded problem's text."""

    actor: ThreadIncarnation
    source: str
    source_text: str

    def changed(self, current: Todo) -> Todo:
        return replace(current, text=f"{current.text} [+{self.source}: {self.source_text}]",
                       revision=current.revision + 1)


@dataclass(frozen=True)
class LinkTodo(MaintainsWork, ReleasesHold):
    """A problem takes over the order its holder already has, with that order's history."""

    actor: ThreadIncarnation
    sent: Todo
    unit: str

    def require_hold_release(self, current: Todo, snapshot: RegistrySnapshot) -> None:
        """Both holds change: the order's own holder and the problem's."""
        super().require_hold_release(current, snapshot)
        self.sent.current_holder.require_release(self.actor, self.sent, snapshot)

    def validate(self, db: sqlite3.Connection, current: Todo, store: TodoStore) -> None:
        store._current(db, self.sent.id).require_result(self.sent)
        super().validate(db, current, store)

    def changed(self, current: Todo) -> Todo:
        current.state.require_open(current)
        if current.holder not in (None, self.unit):
            raise TodoError(f"{current.id} is already held by {current.holder}")
        return replace(current, order=current.order.linked(self.sent.order),
                       assignment=self.sent.held(), request=self.sent.request,
                       review_at=self.sent.review_at, revision=current.revision + 1)

    def write(self, db: sqlite3.Connection, current: Todo, store: TodoStore) -> Todo:
        """The linked problem also carries the order's declarations and messages."""
        result = super().write(db, current, store)
        source = store._current(db, self.sent.id)
        for event in (*source.history.events(source.id, CheckedProblemOrder),
                      *source.history.events(source.id, OrderMessage)):
            StoredOrderStory.insert_values(db, problem=current.id, event=event)
        return result


class TodoHistory:
    """Shared history queries; a board snapshot overrides only its aggregate lookup."""

    def phases_checked(
        self, teammates: frozenset[ThreadIncarnation],
    ) -> dict[type[OrderPhase], float]:
        """The latest checked declaration per phase, including declarations retained by folds.

        Decode the recursive order envelope in SQL, then aggregate only checked declarations;
        no unrelated JSON object or unbounded Python order history participates.
        """
        serves = f"""json_extract(value, '$.{FieldCodec.record_key(CheckedProblemOrder, 'serves')}')"""
        at = (f"""json_extract(value, '$.{FieldCodec.record_key(CheckedProblemOrder, 'at')}"""
              f""".{FieldCodec.record_key(RecordedEventTime, 'at')}')""")
        if not teammates:
            return {}
        creators = ", ".join("(?, ?)" for _ in teammates)
        with self.snapshot() as db:
            rows = db.execute(
                f'WITH RECURSIVE declarations(value) AS ('
                f'SELECT "order" FROM {Todo.declared_name} '
                f'WHERE (creator, creator_created) IN (VALUES {creators}) '
                f'UNION ALL SELECT json_extract(value, '
                f"'$.{FieldCodec.record_key(FoldedProblemOrder, 'original')}') "
                f'FROM declarations WHERE json_extract(value, '
                f"'$.{ProblemOrder.family_discriminator}')='{FoldedProblemOrder.declared_name}') "
                f"SELECT COALESCE({serves}, ?), MAX({at}) FROM declarations "
                f"WHERE json_extract(value, '$.{ProblemOrder.family_discriminator}') "
                f"IN {CheckedProblemOrder.sql_choices()} AND {at} IS NOT NULL GROUP BY 1",
                tuple(value for teammate in teammates
                      for value in (teammate.name, teammate.wire_birth))
                + (FieldCodec.encode(UnplannedPhase),)).fetchall()
        return {FieldCodec.decode(type[OrderPhase], phase): at for phase, at in rows}

    def attach(self, rows: Iterable[Todo]) -> tuple[Todo, ...]:
        return tuple(replace(todo, history=self) for todo in rows)

    @contextmanager
    def snapshot(self) -> Iterator[sqlite3.Connection]:
        raise TodoError("Order history requires a Todo loaded from its store.")
        yield

    def facts_for(self, problem: str) -> StoryFacts:
        with self.snapshot() as db:
            facts = StoredOrderStory.captured_facts_for(db, (problem,))
        return StoryFacts.by_problem((problem,), facts)[problem]

    def bound_for(self, problem: str) -> int:
        with self.snapshot() as db:
            return StoredOrderStory.bound_for(db, problem)

    def events[Event: TodoCommand | CheckedProblemOrder](
        self, problem: str, member: type[Event], *, limit: int = -1, descending: bool = False,
    ) -> tuple[Event, ...]:
        with self.snapshot() as db:
            return StoredOrderStory.events_as(db, problem, member, before=self.bound_for(problem),
                                              limit=limit, descending=descending)

    def sources(self, problem: str) -> tuple[TodoCommand | CheckedProblemOrder, ...]:
        with self.snapshot() as db:
            return tuple(row.event for row in StoredOrderStory.select(
                db, problem=problem, where="{seq}<=?", parameters=(self.bound_for(problem),),
                order_by=("seq",), descending=True))

    def live_strikes(self, problem: str) -> tuple[StrikeTodo, ...]:
        with self.snapshot() as db:
            return StoredOrderStory.live_strikes(db, problem, before=self.bound_for(problem))


@dataclass(frozen=True)
class TransactionTodoHistory(TodoHistory):
    """Use the caller's snapshot: no nested connection or premature commit."""

    db: sqlite3.Connection

    @contextmanager
    def snapshot(self) -> Iterator[sqlite3.Connection]:
        yield self.db


class OwnerRequestStore(DurableStore):
    """Request lifetime and serving-work queries share the store's transaction."""

    def add_request(self, requester: ThreadIncarnation, text: str) -> OwnerRequest:
        request = OwnerRequest.new(requester, text)
        with self.writing() as db:
            request.insert(db)
        return request

    def owner_request(self, request: OwnerRequestId) -> OwnerRequest:
        with self.snapshot() as db:
            return OwnerRequest.require(db, id=request)

    def request_snapshot(self, request: OwnerRequestId) -> tuple[OwnerRequest, tuple[Todo, ...]]:
        """The original ask and its complete work history from one transaction."""
        with self.snapshot() as db:
            return OwnerRequest.require(db, id=request), tuple(Todo.stream(db, request=request))

    def request_board(self) -> tuple[tuple[OwnerRequest, tuple[Todo, ...]], ...]:
        """Every open ask, including those with no people or next action.

        Two bounded queries share a snapshot. Closed order history is read on demand,
        never rescanned on the heartbeat's display path.
        """
        with self.snapshot() as db:
            requests = tuple(OwnerRequest.stream(
                db, state=OpenRequestState(), order_by=self._OPEN_REQUEST_ORDER,
            ))
            work: dict[OwnerRequestId, list[Todo]] = {request.id: [] for request in requests}
            for todo in Todo.stream(db, where=Todo.serving_request):
                for request in todo.request.existing_ids():
                    if request in work:
                        work[request].append(todo)
            return tuple((request, tuple(work[request.id])) for request in requests)

    _OPEN_REQUEST_ORDER: ClassVar[tuple[str, ...]] = ("created_at", "id")

    def open_requests(
        self, teammate: ThreadIncarnation, *, limit: int = -1, descending: bool = True,
    ) -> tuple[OwnerRequest, ...]:
        with self.snapshot() as db:
            requests = (
                request for request in OwnerRequest.stream(
                    db, state=OpenRequestState(),
                    order_by=self._OPEN_REQUEST_ORDER, descending=descending,
                ) if teammate.acts_for(request.teammate)
            )
            return tuple(islice(requests, None if limit < 0 else limit))

    def open_requests_by(
        self, teammates: tuple[ThreadIncarnation, ...],
    ) -> dict[ThreadIncarnation, tuple[OwnerRequest, ...]]:
        """One request read, with each actor's existing maintenance authority preserved."""
        found: dict[ThreadIncarnation, list[OwnerRequest]] = {teammate: [] for teammate in teammates}
        if found:
            with self.snapshot() as db:
                for request in OwnerRequest.stream(
                        db, state=OpenRequestState(), order_by=self._OPEN_REQUEST_ORDER, descending=True):
                    for teammate, requests in found.items():
                        if teammate.acts_for(request.teammate):
                            requests.append(request)
        return {teammate: tuple(requests) for teammate, requests in found.items()}

    def open_requests_of(self, teammates: tuple[ThreadIncarnation, ...]) -> tuple[OwnerRequest, ...]:
        """The open requests any of these teammates acts for, each once."""
        with self.snapshot() as db:
            return tuple(
                request for request in OwnerRequest.stream(
                    db, state=OpenRequestState(), order_by=self._OPEN_REQUEST_ORDER, descending=True)
                if any(teammate.acts_for(request.teammate) for teammate in teammates))

    def requesters(self) -> tuple[ThreadIncarnation, ...]:
        """Each owner an open request waits on, once: read from the requests, never by asking
        every thread the registry has ever held."""
        with self.snapshot() as db:
            return tuple(dict.fromkeys(
                request.teammate for request in OwnerRequest.stream(db, state=OpenRequestState())))

    def record_directive(self, request: OwnerRequestId, directive: RequestDirective) -> None:
        with self.writing() as db:
            current = OwnerRequest.require(db, id=request)
            current.state.require_open(current.id)
            replace(current, directives=(*current.directives, directive)).upsert(db)

    def join_request(self, actor: ThreadIncarnation, request: OwnerRequestId) -> OwnerRequest:
        """Participation is nonexclusive; joining never takes a colleague's order or goal."""
        with self.writing() as db:
            joined = OwnerRequest.require(db, id=request).with_contributor(actor)
            joined.upsert(db)
        return joined

    def complete_request(
        self, actor: ThreadIncarnation, request: OwnerRequestId, reason: str,
    ) -> OwnerRequest:
        with self.writing() as db:
            current = OwnerRequest.require(db, id=request)
            state = current.require_open(actor)
            completed = replace(current, state=state.complete(
                request, TransactionTodoHistory(db).attach(
                    Todo.capture_rows(db, *self._serving(request))), reason,
            ))
            completed.upsert(db)
        return completed

    @staticmethod
    def _serving(request: OwnerRequestId) -> tuple[str, tuple]:
        return f'request=? AND ({Todo.serving_request})', (FieldCodec.encode(request),)

    def serving_orders(self, request: OwnerRequestId) -> tuple[Todo, ...]:
        """Pending work and unaccepted claims, through the request's partial index."""
        return self._select(*self._serving(request))

    def for_request(self, request: OwnerRequestId) -> tuple[Todo, ...]:
        """Every order that served this independent request, open or done."""
        return self._select('request=?', (FieldCodec.encode(request),))

    def _select(self, where: str, parameters: tuple, *,
                reader: Callable[[sqlite3.Connection, str, tuple], CapturedRows[Todo]] = Todo.capture_rows,
                ) -> tuple[Todo, ...]:
        """Capture selected rows and their aggregates together;
        decode after releasing the snapshot."""
        if not self.path.exists():
            return ()
        with self.snapshot() as db:
            selected = reader(db, where, parameters)
            facts = StoredOrderStory.captured_facts_for(db, selected.column('id', str))
        return self._board(tuple(selected), facts)

    def _board(self, rows: tuple[Todo, ...], facts: CapturedRows[StoryFacts]) -> tuple[Todo, ...]:
        return BoardTodoHistory(self.root, MappingProxyType(
            StoryFacts.by_problem((todo.id for todo in rows), facts))).attach(rows)

    def _snapshot_rows(self, db: sqlite3.Connection, rows: tuple[Todo, ...]) -> tuple[Todo, ...]:
        return self._board(rows, StoredOrderStory.captured_facts_for(
            db, tuple(todo.id for todo in rows)))


@dataclass(frozen=True)
class RecordMergedTodo(RecordsAssignmentHistory, TodoCommand, declared_name=None):
    """Persist an observed merge through the same history write as authored changes."""

    following: Todo
    actor: ThreadIncarnation = field(default_factory=CoreWatcherIncarnation.watcher)

    def changed(self, current: Todo) -> Todo:
        return self.following


@dataclass(frozen=True, slots=True)
class TodoStore(OwnerRequestStore, TodoHistory, GoalAssignments, DirectiveWriter, TodoStoreFile):
    """One row owns a concrete order's state and delivery binding; its request owns participation.

    Assignment identity and revision deduplicate known operations. An uncertain
    input is not permission to replay it; inspect its original retained result.
    This store never launches a child.
    """

    def registry_cut(self) -> RegistrySnapshot:
        """The registry this store's writes commit under: holders, goals and their status."""
        return RegistryStore.at(self.root).snapshot()

    root: Path
    tables = TodoStoreRows

    @contextmanager
    def writing(self) -> Iterator[sqlite3.Connection]:
        """Decode the current registry before SQL, retaining its cut through assignment writes.

        Rows read in the transaction read history through its connection; a conflict
        leaving it carries its row detached while that connection is still open."""
        try:
            with (RegistryStore.at(self.root).current_snapshot(),
                  super(TodoStore, self).writing() as connection):
                try:
                    yield connection
                except TodoConflict as conflict:
                    raise TodoConflict(self._snapshot_rows(connection, (conflict.current,))[0]) from conflict
        except sqlite3.Error as error:
            raise TodoStoreUnwritable(
                f"{self.path}: {type(error).__name__}: {error}"
            ) from error

    def preparing_edits(self, proposed: tuple[Todo, ...]) -> TodoStore:
        """Prepare incoming authority and physical allocations outside the write transaction."""
        if not proposed:
            return self
        for todo in proposed:
            todo.order.checked().scope.prepare_authority()
        snapshot = self.registry_cut()
        held = self.held_orders()
        workplaces = EditWorkplaces.for_assignment(self.root, snapshot, held, proposed,
                                                   AssignedBoundaryRead(RepositoryReads()))
        return PreparedTodoStore(self.root, workplaces)

    def prepared_edits(self) -> EditWorkplaces:
        raise TodoError('Assignment allocation evidence was not prepared before the write.')

    def allocate_problem(self) -> str:
        with self.writing() as db:
            return str(ProblemAllocation.allocate(db))

    def record_hunt(self, actor: ThreadIncarnation, hunt: Hunt) -> HuntRecord:
        hunt.require_maintainer(self, actor)
        recorded = HuntRecord(HuntId.mint(), actor, hunt)
        with self.writing() as db:
            recorded.upsert(db)
        return recorded

    def hunts(self) -> tuple[Hunt, ...]:
        """Every hunt the team recorded: hunts belong to the team, not to whoever ran them."""
        with self.snapshot() as db:
            return tuple(record.hunt for record in HuntRecord.select(db))

    def resolve_order(self, actor: ThreadIncarnation, unit: str, problem: str) -> Todo:
        found = self._select('id=?', (problem,), reader=self._open)
        if (len(found) != 1
                or found[0].holder_state.previous_assignment().owner != unit):
            raise TodoError(f'{unit} holds no order on {problem}')
        found[0].require_maintainer(actor)
        return found[0]

    def drop(self, actor: ThreadIncarnation, unit: str, problem: str, by: str) -> Todo:
        old = self.resolve_order(actor, unit, problem)
        newer = self.resolve_order(actor, unit, by)
        if not old.pending or not newer.pending or newer.order.at.at <= old.order.at.at:
            raise TodoError('Only a live newer order to the same teammate replaces an old one.')
        return self.apply_together((ProblemCommand(old.id, DropTodo(
            old.revision, actor, ExpectedProblem(newer.id, newer.revision),
            newer.latest_message.message_id)),))[0]

    def fold(self, actor: ThreadIncarnation, problem: str, into: str, why: str) -> None:
        source, target = self.get(problem), self.get(into)
        self.apply_together((
            ProblemCommand(source.id, FoldSourceTodo(
                source.revision, actor, ExpectedProblem(target.id, target.revision), why)),
            ProblemCommand(target.id, FoldTargetTodo(target.revision, actor, source.id, source.text)),
        ))

    def link(
        self, actor: ThreadIncarnation, problem: str, unit: str, held_problem: str
    ) -> None:
        sent = self.resolve_order(actor, unit, held_problem)
        target = self.get(problem)
        self.apply_together((ProblemCommand(target.id, LinkTodo(target.revision, actor, sent, unit)),))

    @staticmethod
    def _open(db: sqlite3.Connection, where: str, parameters: tuple,
              state: type[TodoState] = TodoState) -> CapturedRows[Todo]:
        states = state.open_names()
        selected = ','.join('?' for state in states)
        return Todo.capture_rows(db, f"state IN ({selected}) AND ({where})", (*states, *parameters))

    @classmethod
    def held_in(cls, db: sqlite3.Connection, where: str, parameters: tuple,
                *, unit: ThreadIncarnation) -> CapturedRows[Todo]:
        """The one open-unit query, used by every reader and writer."""
        terms = Todo.unit_index.terms[:-1]
        match = f"({', '.join(terms)})=({','.join('?' for term in terms)})"
        return cls._open(db, f'{match} AND ({where})',
                         (unit.wire_birth, *parameters))

    @classmethod
    def goal_members_in(
        cls, db: sqlite3.Connection, where: str, parameters: tuple, *,
        unit: ThreadIncarnation, goal: GoalId,
    ) -> CapturedRows[Todo]:
        """Both keys match one current assignment or one recorded release."""
        historical = StoredOrderStory._sql(
            f"SELECT {{problem}} FROM {StoredOrderStory.declared_name} "
            f"WHERE {{kind}} IN {ReleaseTodo.sql_choices()} AND {{strike_created}}=? "
            f"AND {StoredOrderStory.assignment_goal}=?"
        )
        current = (f"{Assignment.sql_field('owner_created')}=? AND "
                   f"{Assignment.sql_field('generation')}=?")
        return Todo.capture_rows(
            db, f"(({current}) OR {{id}} IN ({historical})) AND ({where})",
            (unit.wire_birth, goal, unit.wire_birth, goal, *parameters),
        )

    @classmethod
    def _one(cls, rows: tuple[Todo, ...], todo_id: str) -> Todo:
        if not rows:
            raise TodoError(f"Unknown todo: {todo_id}.")
        return rows[0]

    @classmethod
    def _current(cls, db: sqlite3.Connection, todo_id: str) -> Todo:
        return cls._one(TransactionTodoHistory(db).attach(
            Todo.capture_rows(db, "id=?", (todo_id,))), todo_id)

    def for_order(self, order_id: OrderId) -> tuple[Todo, ...]:
        """A sent order can cover several linked problems; its ID is not a Todo key."""
        rows = self._for_orders((order_id,))
        if not rows:
            raise TodoError(f"Unknown saved order: {order_id!r}")
        return rows

    def related_problems(self, problem: Todo) -> tuple[Todo, ...]:
        """Reissued orders retain the earlier declaration that linked their problem rows."""
        return self._for_orders(problem.held_order_ids)

    def _for_orders(self, identities: tuple[OrderId, ...]) -> tuple[Todo, ...]:
        """Find declarations in current orders and their stored history without decoding events."""
        slots = ','.join('?' for _ in identities)
        return self._select(
            f'EXISTS (SELECT 1 FROM json_tree("order") AS declaration '
            f"WHERE declaration.key='id' AND declaration.value IN ({slots})) "
            f'OR EXISTS (SELECT 1 FROM {StoredOrderStory.declared_name} AS declaration '
            f'WHERE declaration.problem={Todo.declared_name}.id '
            f'AND declaration.kind IN {CheckedProblemOrder.sql_choices()} '
            f"AND json_extract(declaration.event,'$.id') IN ({slots}))",
            (*identities, *identities))

    def get(self, todo_id: str) -> Todo:
        _text(todo_id, "Todo ID", 128)
        return self._one(self._select("id=?", (todo_id,)), todo_id)

    def list(self, repo: RepositoryName) -> tuple[Todo, ...]:
        return self._select("repo=?", (repo.to_wire(),))

    def for_goal(self, owner: ThreadIncarnation, goal_id: GoalId) -> tuple[Todo, ...]:
        return self._select(Assignment.sql_field('generation') + '=?', (goal_id,),
                            reader=partial(self.held_in, unit=owner))

    def closed_for_goal(self, owner: ThreadIncarnation, goal_id: GoalId) -> tuple[Todo, ...]:
        """Every problem this Goal once assigned, closed ones included.

        A finished Goal owns the problems it delivered; asking only for open ones made a
        completed Goal look like one that was never assigned anything.
        """
        return self._select(
            "1", (), reader=partial(self.goal_members_in, unit=owner, goal=goal_id),
        )

    def require_input_sources(self, inputs: IntegrationInput) -> None:
        """Current Todo links or an exact saved accepted orderless decision own each source."""
        todos = self.board()
        approved = set(StoredHeadReview.accepted_orderless_sources(
            self, (head for source in inputs.sources for head in source.heads)))
        for source in inputs.sources:
            linked = PullRequests.linked_among(todos, source.repository)
            for head in source.heads:
                owners = linked.get(head.pr, ())
                if len(owners) > 1 or not (owners or head in approved):
                    raise TodoError(
                        f"{head.repo.to_wire()}#{head.pr} has neither unique Todo"
                        " nor saved accepted orderless source")

    def held_orders(self, *, state: type[TodoState] = TodoState) -> tuple[Todo, ...]:
        """Held work across the shared board, optionally within a declared state family."""
        return self._select("assignment IS NOT NULL", (),
                            reader=partial(self._open, state=state))

    def reassignable(self) -> tuple[Todo, ...]:
        """Work Core released after its objective strikes; never a teammate's released backlog.
        No clock releases work: a held order stays held until its teammate moves it."""
        return tuple(todo for todo in self._select("assignment IS NULL", (),
                     reader=partial(self._open, state=OpenTodoState))
                     if todo.pending and todo.handed_out_on_release)

    def record_merges(self, completed: tuple[Todo, ...]) -> None:
        """Record only merge changes whose observed revision still holds."""
        if not completed:
            return
        with self.writing() as db:
            for result in completed:
                current = self._current(db, result.id)
                if current.revision + 1 == result.revision:
                    RecordMergedTodo(current.revision, result).write(db, current, self)

    def holds_pending(self, owner: ThreadIncarnation) -> bool:
        """Whether a problem assigned to owner pends, under any generation; its Goal stays open."""
        return any(todo.pending for todo in self._select(
            '1', (), reader=partial(self.held_in, unit=owner)))

    def board(self) -> tuple[Todo, ...]:
        """Every open order on the bus: one board, whichever teammate wrote the order."""
        return self._select("1", (), reader=self._open)

    @staticmethod
    def timers_up_in(held: Sequence[Todo], now: float,
                     progress: Mapping[str, OrderProgress]) -> tuple[tuple[Todo, RecordedEventTime], ...]:
        """Review rounds from this read's orders and PR facts, excluding installation waits."""
        return tuple((todo, up) for todo in held
                     if (up := todo.timer_up(now)) is not None
                     and not todo.order.waiting_on_install(todo, progress))

    def held_by(self, unit: ThreadIncarnation) -> tuple[Todo, ...]:
        """One holder's shared work, independently of historical creators."""
        return self._select('1', (), reader=partial(self.held_in, unit=unit))

    def require_recurrence_declaration(
        self, order: CheckedProblemOrder, where: FileLine, root: Path,
        slop: tuple[Slop, ...], now: float,
    ) -> None:
        declarations = order.scope.recurrence_declarations(order, where, root)
        if not declarations:
            return
        previous = tuple(line for todo in self.list(Repo.of(root).github)
                         if (line := todo.recurrence(declarations, root, now)) is not None)
        if not previous:
            return
        rejected = []
        for item in slop:
            reason = item.derive.recurrence_refusal(item.by.line, where, root)
            if not reason:
                return
            rejected.append(f"slop {item.pattern} at {item.at.to_wire()}: {reason}")
        raise TodoError('\n'.join((*previous,
            'the same declaration broke again, name the fact written in more than one place '
            'and the declaration that replaces the copies.',
            DeclarationDerivation.requirement(declarations[1]), *rejected)))

    def board_history(self) -> tuple[Todo, ...]:
        return self._select("1", ())


    def board_teammates(self) -> frozenset[ThreadIncarnation]:
        """Everyone who holds or held an order, by birth, so a renamed holder stays one unit."""
        return frozenset(
            assignment.owner_identity for todo in self.board_history()
            for assignment in (*todo.current_holder.current_assignments(),
                               *todo.history.facts_for(todo.id).previous_holders))

    def create(
        self,
        todo_id: str,
        repo: RepositoryName,
        text: str,
        *,
        creator: Thread,
        owner: Thread,
        assigner: ThreadIncarnation,
        generation: GoalId,
        review_at: EventTime,
        order: PendingProblemOrder,
        request: OwnerRequestId,
    ) -> Todo:
        number = ProblemNumber.parse(todo_id)
        identity, assignee = _participant(creator), _thread(owner)
        assignment = Assignment.of(assignee, assigner, generation)
        assignment.require_receiving_work(assigner, self.registry_cut())
        DirectiveText.require(text)
        order.require_wording()
        order.require_writable()
        proposed = Todo.ordered(
            todo_id, repo, text, identity, assignment, review_at, order, request)
        prepared = self.preparing_edits((proposed,))
        with prepared.writing() as db:
            snapshot = self.registry_cut()
            proposed.held().require_receiving_work(assigner, snapshot)
            proposed.held().require_available_in(
                db, todo_id, IncomingWork(frozenset({todo_id}), frozenset({order.id})),
                snapshot, prepared.prepared_edits())
            request_record = OwnerRequest.require(db, id=request)
            request_record.require_open(creator.acting_identity)
            proposed.insert_if_absent(db)
            current = self._current(db, todo_id)
            current.require_same_creation(proposed)
            current.require_assignment(proposed.assignment)
            request_record.with_contributor(assignee).upsert(db)
            ProblemAllocation.delete(db, number=number.number)
            return self._snapshot_rows(db, (current,))[0]

    def leave_request(
        self, actor: ThreadIncarnation, request: OwnerRequestId, reason: StrikeReason,
    ) -> OwnerRequest:
        """Release only this person's serving orders and participation, atomically.

        Completed orders and outstanding actions keep their request link. Neither the
        last departure nor a reply completes the ask.
        """
        with self.writing() as db:
            current = OwnerRequest.require(db, id=request)
            following = current.without_contributor(actor)
            identity = actor.require_recorded()
            orders = TransactionTodoHistory(db).attach(Todo.capture_rows(db, *self._serving(request)))
            for todo in orders:
                for assignment in todo.current_holder.current_assignments():
                    if assignment.owner_identity == identity:
                        LeaveRequestTodo(todo.revision, actor, assignment, reason).write(db, todo, self)
            following.upsert(db)
        return following

    def record_head(self, record: HeadReviewRecord) -> None:
        with self.writing() as db:
            StoredHeadReview.insert_values(db, record=record)

    def recorded_head_review(self, actor: RecordedThreadIncarnation) -> bool:
        """Whether this actor recorded any head verdict: the record keeps the actor's own
        birth, a fork's included, so a fork's verdicts are its record in Core."""
        actor_key = FieldCodec.record_key(HeadReviewRecord, 'actor')
        birth_key = FieldCodec.record_key(RecordedThreadIncarnation, 'created_at')
        with self.snapshot() as db:
            return StoredHeadReview.exists(
                db, where=f"json_extract({{record}}, '$.{actor_key}.{birth_key}') = ?",
                parameters=(actor.created_at,))

    def unjudged_since(self, todo: Todo) -> float:
        """The problem's work starts at its first order; a send-back reissues the order but
        judges none of the edits before it, so only a decided head review moves the cut."""
        with self.snapshot() as db:
            reviews = StoredHeadReview.select(db, problem=todo.id)
        began = min(order.at.recorded_at("An order") for order in todo.order_history)
        return max((began, *(row.record.verdict.settles_edits(row.record, began)
                             for row in reviews)))

    def apply(self, todo_id: str, command: TodoCommand) -> Todo:
        return self.apply_together((ProblemCommand(todo_id, command),))[0]

    def apply_together(self, commands: Sequence[ProblemCommand]) -> tuple[Todo, ...]:
        """Write the commands under one Todo transaction, in order: each validates against
        the rows the commands before it wrote, and any refusal writes none of them."""
        proposed = tuple(todo for command in commands
                         for todo in command.operation.proposed_work(self, command.problem))
        prepared = self.preparing_edits(proposed)
        with prepared.writing() as db:
            for command in commands:
                command.write(db, prepared)
            return self._snapshot_rows(
                db, tuple(self._current(db, command.problem) for command in commands))

    def correct(
        self, unit: ThreadIncarnation, message_id: MessageId, text: str,
    ) -> tuple[Todo, ...]:
        """Correct every open order the unit holds when its published text uses jargon."""
        if not self.path.exists() or not (words := tuple(PlainText.found(text))):
            return ()
        with self.writing() as db:
            held = TransactionTodoHistory(db).attach(self.held_in(db, '1', (), unit=unit))
            at = EventTime.capture(time.time())
            corrected = tuple(WordingCorrection(todo.revision, message_id, words, at=at).write(db, todo, self)
                              for todo in held)
            return self._snapshot_rows(db, corrected)

    def fire(
        self, unit: ThreadIncarnation, actor: ThreadIncarnation, reason: StrikeReason,
    ) -> tuple[Todo, ...]:
        """Release this holder's shared work with its consent in one transaction."""
        with self.writing() as db:
            held = tuple((todo, todo.held()) for todo in TransactionTodoHistory(db).attach(
                self.held_in(db, '1', (), unit=unit)))
            if not held:
                raise TodoError(f"{unit} holds no open problem.")
            released = tuple(ReleaseTodo(todo.revision, actor, assignment, reason).write(db, todo, self)
                             for todo, assignment in held)
            return self._snapshot_rows(db, released)

    def assign(
        self,
        problems: Sequence[ExpectedProblem],
        *,
        owner: Thread,
        assigner: ThreadIncarnation,
        generation: GoalId,
        request: OwnerRequestId,
        review_at: EventTime,
        order: PendingProblemOrder,
        traced: FileLine | NoSourceReference = NoSourceReference(),
    ) -> tuple[Todo, ...]:
        """One order gives every listed problem to the unit under one Todo transaction."""
        group = frozenset(expected.problem for expected in problems)
        return self.apply_together(tuple(
            ProblemCommand(expected.problem, AssignTodo.by(
                assigner, expected.expected_revision, _thread(owner), generation, review_at,
                order, request, traced, group))
            for expected in problems))


@dataclass(frozen=True)
class BoundaryRead(ABC):
    """How one held order's edit boundaries are read, and what an unreadable checkout means.

    `reads` is the operation's one cut of every checkout it reads: the heartbeat's frame
    passes its own, so each order's boundaries never re-list a worktree the pass listed."""

    reads: RepositoryReads

    @abstractmethod
    def boundaries(self, rule: StorageRule, owner: Thread, todo: Todo,
                   generation: GoalId) -> frozenset[Path]: ...


class AssignedBoundaryRead(BoundaryRead):
    """Assigning work selects a checkout, so unreadable historical work refuses: it is never
    discarded or allocated around."""

    def boundaries(self, rule: StorageRule, owner: Thread, todo: Todo,
                   generation: GoalId) -> frozenset[Path]:
        return todo.order.checked().scope.edit_boundaries(
            rule, owner, todo, generation, self.reads)


class ObservedBoundaryRead(AssignedBoundaryRead):
    """The heartbeat reads every unit: one unit's unreadable checkout is that unit's own
    Unreadable state, never a failed pass for every other unit (2026-10-21 10:08)."""

    def boundaries(self, rule: StorageRule, owner: Thread, todo: Todo,
                   generation: GoalId) -> frozenset[Path]:
        try:
            return super().boundaries(rule, owner, todo, generation)
        except (FailedGitCommand, StorageDenied):
            # Git or storage preflight refused the checkout; a timeout or launch failure still fails loud.
            return frozenset()


@dataclass(frozen=True)
class EditWorkplaces:
    """Allocation edit ownership plus retained edit-review evidence, captured for one operation.

    Review-only check/PR sources preserve original calls; they never grant source writes.
    Zero or multiple review candidates never select a held order. Records stay put.
    """

    rule: StorageRule
    owners: Mapping[ThreadIncarnation, Thread]
    allocated: Mapping[Path, frozenset[str]]
    orders: Mapping[str, Todo] = field(default_factory=dict, kw_only=True)
    review_sources: Mapping[Path, frozenset[str]] = field(default_factory=dict, kw_only=True)

    @staticmethod
    def owner_threads(snapshot: RegistrySnapshot) -> dict[ThreadIncarnation, Thread]:
        return {thread.incarnation: thread for thread in snapshot.threads.values()}

    @classmethod
    def for_assignment(cls, root: Path, snapshot: RegistrySnapshot, held: tuple[Todo, ...],
                       proposed: tuple[Todo, ...], reading: BoundaryRead) -> Self:
        """Capture declared physical boundaries without forge reads or a Todo write lock."""
        rule = StorageRule.load(root)
        orders = {todo.id: todo for todo in (*held, *proposed)}
        allocated: dict[Path, set[str]] = {}
        for todo in orders.values():
            for assignment in todo.current_holder.current_assignments():
                for owner in assignment.holder_in(snapshot):
                    for path in reading.boundaries(rule, owner, todo, assignment.generation):
                        allocated.setdefault(path, set()).add(todo.id)
        return cls(rule, cls.owner_threads(snapshot),
                   {path: frozenset(problems) for path, problems in allocated.items()},
                   orders=orders)

    def roots_for(self, problem: str) -> frozenset[Path]:
        return frozenset(path for path, problems in self.allocated.items() if problem in problems)

    def require_owner(self, todo: Todo, snapshot: RegistrySnapshot) -> None:
        assignment = todo.held()
        before = frozenset((thread.incarnation, self.rule.roots_of(thread))
                           for thread in self.owners.values()
                           if thread.incarnation == assignment.owner_identity)
        after = frozenset((thread.incarnation, self.rule.roots_of(thread))
                          for thread in assignment.holder_in(snapshot))
        if not before or before != after:
            raise TodoConflict(todo)

    def require_current(self, todo: Todo, snapshot: RegistrySnapshot) -> None:
        if todo.id not in self.orders:
            raise TodoConflict(todo)
        todo.require_result(self.orders[todo.id])
        if self.roots_for(todo.id):
            self.require_owner(todo, snapshot)

    @classmethod
    def capture(cls, goals: ProblemGoals, snapshot: RegistrySnapshot, holders: Mapping[ThreadIncarnation, Sequence[Todo]],
                pulls: ProgressRead
                ) -> dict[ThreadIncarnation, EditWorkplaces]:
        """Acquire source/forge facts once, then match edits without Git or network calls."""
        todos = tuple(todo for owned in holders.values() for todo in owned)
        if not todos:
            return {}
        prepared = cls.for_assignment(goals.root, snapshot, todos, (),
                                      ObservedBoundaryRead(pulls))
        repositories = snapshot.team_project.require().repos
        registered = frozenset(repo.github for repo in repositories)
        rule = prepared.rule
        declared = {todo.id: todo.order.source_repositories() for todo in prepared.orders.values()}
        trees: dict[RepositoryName, dict[str, tuple[str, ...]]] = {}
        for repo in repositories:
            branches = trees.setdefault(repo.github, {})
            try:
                listing = pulls.worktrees(repo)
            except SOURCE_READ_FAILURES as error:
                # Only orders on this repository go unread.
                pulls.unread((todo for todo in todos
                              if repo.github in (todo.repo, *declared[todo.id])), error)
                continue
            for branch, worktrees in listing.items():
                branches[branch] = (*branches.get(branch, ()), *worktrees)
        listed = {Path(path) for branches in trees.values()
                  for worktrees in branches.values() for path in worktrees}
        explicit = {order.check.directory for todo in todos
                    for order in todo.order.declarations}
        links = tuple(dict.fromkeys(link for todo in todos
                                    for order in todo.order.declarations
                                    for link in order.pull_requests))
        requests = {link: row
                    for repo in repositories
                    for row in pulls.rows(repo.github, tuple(
                        link.number for link in links if link.repo == repo.github))
                    for link in links if link.repo == repo.github and link.number == row.number}
        progress = pulls.progress(todos, goals.registry, snapshot=snapshot)
        source_orders: dict[Path, dict[str, Todo]] = {}
        for todo in todos:
            paths = {order.check.directory for order in todo.order.declarations}
            paths.update(prepared.roots_for(todo.id))
            paths.update(Path(path) for order in todo.order.declarations
                         for link in order.pull_requests if link in requests
                         for path in trees[link.repo].get(requests[link].branch, ()))
            for path in paths:
                source_orders.setdefault(path, {})[todo.id] = todo
        # Qualify only captured Git roots, never nearest parents of individual events.
        # An alias cannot manufacture another problem allocation around the same source.
        present = Checkout.git_roots(*listed, *source_orders)
        actual: dict[Path, Repo] = {}
        for path in present:
            affected = source_orders.get(path, {})
            readable: tuple[Path, ...] = (path,) if affected else ()
            for todo in affected.values():
                readable = progress[todo.id].readable_paths(readable)
            for source in readable:
                if source.is_absolute() and Checkout(source).resolved().path == source:
                    try:
                        repository = pulls.repository(source)
                        if repository.github in registered:
                            # A declared source can be a separate clone. Qualify its own
                            # worktree facts within the same per-source failure boundary.
                            extra = (pulls.worktrees(repository)
                                     if source in explicit - listed else {})
                            actual[source] = repository
                            branches = trees[repository.github]
                            for branch, worktrees in extra.items():
                                if str(source) in worktrees:
                                    branches[branch] = (*branches.get(branch, ()), str(source))
                    except SOURCE_READ_FAILURES as error:
                        pulls.unread(affected.values(), error)
        owners = prepared.owners
        # The allocation cut is the only problem ownership map. Qualify its source
        # identity once; absent Git never enables a generic check-root fallback.
        allocated = {
            path: frozenset(
                problem for problem in problems if path in actual
                for assignment in prepared.orders[problem].current_holder.current_assignments()
                for owner in assignment.holder_in(snapshot)
                for allocation in CheckoutAllocation.for_path(rule, owner, path)
                if actual[path].github in allocation.source_repositories(
                    prepared.orders[problem].repo, declared[problem])
                and allocation.owns_declared(rule, owner, path, actual[path].github, pulls))
            for path, problems in prepared.allocated.items()
        }
        workplaces: dict[ThreadIncarnation, EditWorkplaces] = {}
        for holder, owned in holders.items():
            sources: dict[Path, set[str]] = {}
            for todo in owned:
                linked = tuple(link for order in todo.order.declarations
                               for link in order.pull_requests)
                for order in todo.order.declarations:
                    path = order.check.directory
                    # Explicit pre-PR source is valid only for its primary actual repository,
                    # and ceases being a generic workplace once that source has a PR link.
                    if (path in actual and actual[path].github == todo.repo
                            and not any(link.repo == todo.repo for link in linked)):
                        sources.setdefault(path, set()).add(todo.id)
                for link in linked:
                    if link not in requests:
                        continue  # Unregistered repositories cannot qualify a source boundary.
                    for worktree_path in trees[link.repo].get(requests[link].branch, ()):
                        root = Path(worktree_path)
                        if root in actual and actual[root].github == link.repo:
                            sources.setdefault(root, set()).add(todo.id)
            workplaces[holder] = cls(rule, owners, allocated, review_sources={
                path: frozenset(problems) for path, problems in sources.items()})
        return workplaces

    @cached_property
    def owners_by_allocation(self) -> Mapping[str, tuple[Thread, ...]]:
        """The captured owners under each checkout allocation name, derived once per capture:
        a boundary names its allocation, so no edit walks every registered thread."""
        owners: dict[str, list[Thread]] = {}
        for thread in self.owners.values():
            owners.setdefault(self.rule.roots_of(thread).allocation_name, []).append(thread)
        return {name: tuple(threads) for name, threads in owners.items()}

    def allocating(self, boundary: Path) -> Iterator[Thread]:
        """Owners whose order-checkout prefix ``<allocation>--`` starts the boundary's name."""
        for name in self.rule.allocation_names(boundary):
            yield from self.owners_by_allocation.get(name, ())

    def problems_for(self, path: str) -> frozenset[str]:
        original = Path(path)
        if not original.is_absolute():
            return frozenset()
        # Resolve the edited path once, not its missing leaf with Git. Lexical membership
        # rejects aliases into a checkout; resolved membership rejects symlink escapes.
        resolved = original.resolve()
        parts = (original.relative_to(self.rule.checkout_base).parts
                 if original.is_relative_to(self.rule.checkout_base) else ())
        boundary = self.rule.checkout_base.joinpath(*parts[:1])
        reserved = boundary in self.allocated or CheckoutAllocation.path_reserves_boundary(
            self.rule, self.allocating(boundary), boundary)
        # Even a missing/released/unknown allocation reserves its lexical boundary. Only
        # captured actual Git identity may supply an owner; absence never enables spill.
        candidates = ({boundary: self.allocated.get(boundary, frozenset())}
                      if reserved else self.review_sources)
        return frozenset(problem for root, problems in candidates.items()
                         if original.is_relative_to(root) and resolved.is_relative_to(root)
                         for problem in problems)


@dataclass(frozen=True, slots=True)
class PreparedTodoStore(TodoStore):
    """One mutation's immutable allocation cut, not another persisted edit ownership authority."""

    workplaces: EditWorkplaces

    def prepared_edits(self) -> EditWorkplaces:
        return self.workplaces


@dataclass(frozen=True, slots=True)
class BoardTodoHistory(TodoStore):
    """One read's immutable aggregates; explicit story requests still use the store."""

    facts: Mapping[str, StoryFacts]

    def facts_for(self, problem: str) -> StoryFacts:
        return self.facts[problem]

    def bound_for(self, problem: str) -> int:
        return self.facts[problem].last_seq
