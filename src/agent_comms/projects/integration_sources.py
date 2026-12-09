from __future__ import annotations

import re
import tomllib
from abc import abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated, ClassVar

import agent_comms
from agent_comms.cli_verbs.declared_verb import DeclaredOptions
from agent_comms.installer.build_identity import RepositoryCommit
from agent_comms.installer.runtime_resolution import StackSources
from agent_comms.nominal.declared_family import DeclaredFamily
from agent_comms.nominal.field_codec import (
    Argument,
    FieldCodec,
    GitCommitText,
    PathText,
    WireName,
    boundary_decoder,
)
from agent_comms.planning.order_words import VerdictReason
from agent_comms.planning.orders import CarriedHeadVerdict, PullRequests, Todo
from agent_comms.projects.checkouts import DetachedStart
from agent_comms.projects.git_errors import GitCommandError
from agent_comms.projects.git_history import RepositoryReads
from agent_comms.projects.head_review import (
    BaseSide,
    HeadReview,
    HeadSide,
    IntegrationInput,
    IntegrationSource,
    LocalIntegrationSource,
    MergedIntegrationSource,
    OrdinaryInput,
    PullRequestHead,
    Side,
    SourceCheckout,
    UnpromotedHeadReview,
)
from agent_comms.projects.merge_review import MergeHeadReview, PromotedHeadReview
from agent_comms.projects.repo import Repo
from agent_comms.projects.repository_name import RepositoryName
from agent_comms.projects.work_branches import WorkBranches
from agent_comms.team.order import TeamContext
from agent_comms_hooks import ToolRefusedError


class IntegrationFailed(ToolRefusedError):
    pass


@dataclass(frozen=True)
class TestSelection:
    directories: Annotated[tuple[str, ...], WireName("testpaths")]
    patterns: Annotated[tuple[str, ...], WireName("python_files")]

    @classmethod
    def read(cls, checkout: Path) -> TestSelection:
        # Register pytest's built-in declarations without loading project plugins,
        # conftests or collection. Missing options belong to those declarations.
        # Deferred import: pytest isn't shipped in the Android APK, and a top-level
        # import pulls this whole path through load_declarations() on prewarm.
        from _pytest.config import get_config
        defaults = get_config()
        with (checkout / "pyproject.toml").open("rb") as source:
            match tomllib.load(source):
                case {"tool": {"pytest": {"ini_options": {**configuration}}}}:
                    return FieldCodec.decode(
                        cls,
                        {
                            entry.key: configuration.get(
                                entry.key, defaults.getini(entry.key)
                            )
                            for entry in FieldCodec.argument_fields(cls)
                        },
                    )
        raise IntegrationFailed("pyproject.toml requires [tool.pytest.ini_options]")

    def files(self, checkout: Path, changed: tuple[Path, ...]) -> tuple[str, ...]:
        return tuple(
            sorted(
                {
                    str(path)
                    for path in changed
                    if any(path.is_relative_to(root) for root in self.directories or (".",))
                    and any(path.match(pattern) for pattern in self.patterns)
                    and (checkout / path).is_file()
                }
            )
        )


class IntegrationCheckout(SourceCheckout):
    """The existing checkout owner owns combination and its changed-file selection."""

    def require_editable(self) -> None:
        if not (self.path / ".git").is_file():
            raise IntegrationFailed("Integration requires an isolated Git worktree, not main")
        if self.path == Path(agent_comms.__file__).resolve().parents[2]:
            raise IntegrationFailed("The integration tree cannot replace its running source")
        actual = Path(Repo.git(self.path, "rev-parse", "--show-toplevel").strip()).resolve()
        if actual != self.path:
            raise IntegrationFailed(f"Git selected {actual}, not the requested {self.path}")
        if held := self.held_work():
            raise IntegrationFailed(f"Integration preserves this dirty checkout:\n{held}")

    def fresh_main(self) -> str:
        self.require_editable()
        Repo.git(self.path, "fetch", "origin", timeout=300)
        return Repo.git(self.path, "rev-parse", f"origin/{WorkBranches.main}").strip()

    @classmethod
    def create(cls, repository: Repo, path: Path, commit: str) -> IntegrationCheckout:
        if path.exists():
            raise IntegrationFailed(f"Preserve existing qualification checkout: {path}")
        repository.acquire(commit)
        path.parent.mkdir(parents=True, exist_ok=True)
        created = cls.add(repository.checkout, path, DetachedStart(commit))
        created.require_editable()
        return created

    @classmethod
    def materialize(
        cls, source: IntegrationSource, repository: Repo, path: Path
    ) -> IntegrationCheckout:
        checkout = cls.create(repository, path, source.candidate_commit)
        source.prepare_candidate(checkout)
        return checkout

    def owned_repository(self, context: TeamContext) -> Repo:
        """Check this actor's actual allocation before creating source output or writing Git."""
        repository = Repo.of(self.path)
        owner = context.comms.registry.require(context.actor_name)
        context.comms.registry.storage_rule.require_owned_checkout(
            owner, repository.checkout, repository.github, RepositoryReads())
        snapshot = context.comms.registry.snapshot()
        snapshot.team_project.require_scope(snapshot, context.actor_identity, repository.github)
        return repository

    def publication_branch(self) -> str:
        """First publication and recovery require an isolated attached non-main branch."""
        self.require_editable()
        branches = WorkBranches(self.path).head.checked_branch()
        if len(branches) != 1 or branches[0] == WorkBranches.main:
            raise IntegrationFailed("First publication requires an isolated attached non-main branch")
        (branch,) = branches
        return branch

    def include(self, head: PullRequestHead) -> None:
        """Fetch exactly the captured member; Git, not a patch heuristic, combines it."""
        Repo.git(self.path, "fetch", "origin", f"refs/pull/{head.pr}/head", timeout=300)
        fetched = Repo.git(self.path, "rev-parse", "FETCH_HEAD").strip()
        if fetched != head.head:
            raise IntegrationFailed(f"#{head.pr} moved while fetching; capture its new head")
        self.merge_revision(head.head)

    def merge_revision(self, commit: str) -> None:
        """The integration checkout owns merging and conflict cleanup for members and main."""
        try:
            Repo.git(self.path, "merge", "--no-ff", "--no-edit", commit, timeout=300)
        except GitCommandError:
            if Repo.answers(self.path, "rev-parse", "-q", "--verify", "MERGE_HEAD"):
                Repo.git(self.path, "merge", "--abort")
            raise

    def prepare_main(self, base: str) -> None:
        """Ordinary preparation preserves its candidate; recapture can integrate main."""

    def combine_sources(self, base: str, heads: tuple[PullRequestHead, ...]) -> str:
        """Checking preserves every source member, including when their merge conflicts."""
        self.require_editable()
        Repo.git(self.path, "switch", "--detach", base)
        for head in heads:
            self.include(head)
        self.update_submodules()
        return Repo.git(self.path, "rev-parse", "HEAD^{tree}").strip()

    def combine(self, base: str, heads: tuple[PullRequestHead, ...]) -> tuple[PullRequestHead, ...]:
        self.require_editable()
        Repo.git(self.path, "switch", "--detach", base)
        combined = []
        for head in heads:
            current = head.current()
            if not HeadReview.accepted(current.repo, current.head):
                raise IntegrationFailed(f"#{head.pr} no longer has an accepted head review")
            try:
                self.include(current)
            except GitCommandError as error:
                print(f"MERGE REFUSED #{head.pr} {current.head}: {error}", flush=True)
            else:
                combined.append(current)
                print(f"COMBINED #{head.pr} {current.head}", flush=True)
        return tuple(combined)

    def test_files(self, base: str, heads: tuple[PullRequestHead, ...]) -> tuple[str, ...]:
        changed = tuple(
            Path(path)
            for head in heads
            for path in Repo.git(
                self.path, "diff", "--name-only", "-z", "--diff-filter=AMR", f"{base}...{head.head}"
            ).split("\0")
        )
        return TestSelection.read(self.path).files(self.path, changed)


@dataclass(frozen=True)
class RecaptureCheckout(IntegrationCheckout):
    """Integrate current main only after the shared source preparation checks."""

    context: TeamContext
    primary: Todo

    def prepare_main(self, base: str) -> None:
        self.owned_repository(self.context)
        current = self.context.comms.goals.todos.get(self.primary.id)
        current.require_assignee(self.context.actor_identity, self.primary.held().generation)
        self.merge_revision(base)


@dataclass(frozen=True, kw_only=True)
class CiRunner(DeclaredOptions):
    """The runner a CI job owns, given on its command line; CI artifacts stay under it."""

    root: Annotated[
        Path,
        PathText,
        Argument(flags=("--runner-root",), options={"help": "the runner's private temporary root"}),
    ]


@dataclass(frozen=True)
class TestedSources(DeclaredFamily, affix="Sources"):
    """The actual tested Git graph and forge carrier, not a supplied source roster.

    Event-specific ancestry and current-main rules live on their event declarations.
    These transient values never enter Core's live records or authorize a review.
    """

    repository: Repo
    tested: str
    carrier: PullRequestHead
    runner: CiRunner = field(kw_only=True, compare=False)
    resolve_option: ClassVar[str] = "--resolve-ci-inputs"
    revalidate_option: ClassVar[str] = "--revalidate-ci-inputs"
    merge_option: ClassVar[str] = "--check-merge-inputs"

    @classmethod
    def options(cls) -> tuple[str, ...]:
        return cls.resolve_option, cls.revalidate_option, cls.merge_option

    @property
    def parents(self) -> tuple[str, ...]:
        return WorkBranches(self.repository.checkout).commit_parents(self.tested)

    @property
    def baseline(self) -> str:
        if len(self.parents) != 2:
            raise IntegrationFailed("The tested comparison requires an actual two-parent merge")
        return self.parents[0]

    @property
    def tree(self) -> str:
        return Repo.git(self.repository.checkout, "rev-parse", f"{self.tested}^{{tree}}").strip()

    @classmethod
    @abstractmethod
    def resolve(
        cls, repository: Repo, tested: str, document: object, *, runner: CiRunner
    ) -> TestedSources:
        """Decode this foreign event once and prove its relationship to the tested Git graph."""

    def require_carrier(self) -> None:
        current = self.carrier.current()
        if current.base != WorkBranches.main:
            raise IntegrationFailed("The tested carrier no longer targets main")

    def main_commits(self, inputs: IntegrationInput) -> dict[RepositoryName, str]:
        return {source.repository: source.baseline.commit for source in inputs.sources}

    def require_local_candidate(self, inputs: IntegrationInput) -> None:
        inputs.require_local_candidate(self.repository, self.carrier)

    def require_current_mains(
        self, inputs: IntegrationInput, repositories: tuple[Repo, ...]
    ) -> None:
        mains = self.main_commits(inputs)
        for source in inputs.pinned_sources(self.repository.github):
            repository = Repo.selected(repositories, source.repository.to_wire())
            if not self.main_is_current(repository, mains[source.repository]):
                raise IntegrationFailed(f"{source.repository.to_wire()} main moved; recapture")

    def main_is_current(self, repository: Repo, captured: str) -> bool:
        """Whether the repository's live main is still the main these inputs captured."""
        return IntegrationSource.main_head(repository) == captured

    def require_merge_review(self, repositories: tuple[Repo, ...]) -> IntegrationInput:
        """Source computation precedes promotion; its exact combined proof is still required."""
        return MergeHeadReview.require_combined(self.carrier, repositories)

    def publish_merge_review(self) -> None:
        """Only the validated merge-group event projects permission onto its tested SHA."""

    def withdraw_merge_review(self) -> None:
        """A failed group projection withdraws its permission; ordinary source checks post
        nothing."""

    def check_merge_inputs(self, directory: Path) -> IntegrationInput:
        """The required hosted check uses the same typed carrier proof as native promotion."""
        self.withdraw_merge_review()
        inputs = self.materialize(directory)
        repositories = tuple(
            Repo.of(BaseSide.checkout(directory, source.repository)) for source in inputs.sources
        )
        for carrier in inputs.carriers():
            if self.require_merge_review(repositories) != carrier:
                raise IntegrationFailed("The hosted input changed after source materialization")
            try:
                self.publish_merge_review()
                if self.require_merge_review(repositories) != carrier:
                    raise IntegrationFailed("The hosted input changed during review publication")
            except ToolRefusedError, GitCommandError:
                self.withdraw_merge_review()
                raise
        print(f"#{self.carrier.pr} {self.carrier.head} combined={inputs.combined}; "
              f"inputs {inputs.digest}", flush=True)
        return inputs

    def materialize(self, directory: Path) -> IntegrationInput:
        """Capture once from Git/forge, then use these same exact checkouts for every consumer."""
        if not directory.is_relative_to(self.runner.root.resolve()):
            raise IntegrationFailed(
                "CI source artifacts belong under the runner's private temporary root"
            )
        directory.mkdir(parents=True, exist_ok=False)
        payload = IntegrationInput.from_message(
            WorkBranches(self.repository.checkout).commit_message(self.carrier.head)
        )
        urls = StackSources.source_urls(self.repository, self.baseline, self.tested)
        companions: list[Repo] = []
        for name, url in sorted(urls.items(), key=lambda item: item[0].key):
            checkout = directory / "repositories" / Path(*name.key)
            checkout.parent.mkdir(parents=True, exist_ok=True)
            Repo.git(
                self.repository.checkout, "clone", "--no-checkout", url, str(checkout), timeout=300
            )
            repository = Repo.of(checkout)
            if repository.github != name:
                raise IntegrationFailed("A declared source clone has a different actual Git origin")
            companions.append(repository)
        repositories = (self.repository, *companions)
        if payload:
            (inputs,) = payload
        else:
            sources: list[IntegrationSource] = [
                LocalIntegrationSource(
                    RepositoryCommit(self.repository.github, self.baseline),
                    (self.carrier,),
                    self.tree,
                )
            ]
            for repository in companions:
                commit = IntegrationSource.main_head(repository)
                repository.acquire(commit)
                tree = Repo.git(repository.checkout, "rev-parse", f"{commit}^{{tree}}").strip()
                sources.append(
                    MergedIntegrationSource(RepositoryCommit(repository.github, commit), (), tree)
                )
            inputs = OrdinaryInput(tuple(sorted(sources, key=lambda source: source.repository.key)))
        self.validate(inputs, repositories)
        for source in inputs.sources:
            repository = Repo.selected(tuple(repositories), source.repository.to_wire())
            IntegrationCheckout.create(
                repository, BaseSide.checkout(directory, source.repository), source.baseline.commit
            )
            source.materialize_head(
                repository,
                HeadSide.checkout(directory, source.repository),
                self.tested,
                IntegrationCheckout,
            )
            for side in Side.sides():
                side.require_materialized(directory, source)
                checkout = side.checkout(directory, source.repository)
                print(
                    f"SOURCE {side.declared_name} {source.repository.to_wire()} "
                    f"{Repo.git(checkout, 'rev-parse', 'HEAD').strip()} {checkout}",
                    flush=True,
                )
        self.validate(inputs, repositories)
        inputs.write(directory)
        print(
            f"CI INPUT {inputs.digest}; source computation only, no review or merge permission",
            flush=True,
        )
        return inputs

    def revalidate(self, directory: Path) -> IntegrationInput:
        inputs = IntegrationInput.at(directory)
        repositories = []
        for source in inputs.sources:
            for side in Side.sides():
                side.require_materialized(directory, source)
            repositories.append(Repo.of(BaseSide.checkout(directory, source.repository)))
        self.validate(inputs, tuple(repositories))
        print(f"CI INPUT REVALIDATED {inputs.digest}; no verdict posted", flush=True)
        return inputs

    def validate(self, inputs: IntegrationInput, repositories: tuple[Repo, ...]) -> None:
        """Re-run at job exit: source checks compute, but never publish a verdict."""
        self.require_carrier()
        local = inputs.local
        local.require_origin(self.repository)
        if local.baseline.commit != self.baseline or local.candidate_tree != self.tree:
            raise IntegrationFailed(
                "Tested base/tree differs from the frozen source input; recapture"
            )
        inputs.require_repositories(
            StackSources.declared_repositories(self.repository, self.baseline, self.tested)
        )
        payload = IntegrationInput.from_message(
            WorkBranches(self.repository.checkout).commit_message(self.carrier.head)
        )
        if payload:
            if payload != (inputs,):
                raise IntegrationFailed("The tested carrier and materialized input disagree")
            inputs.require_carrier(self.repository, self.carrier)
            StackSources.require_carrier_contract(
                self.repository,
                local.baseline.commit,
                self.carrier.head,
                {source.repository for source in inputs.sources},
            )
        else:
            for source in inputs.sources:
                source.require_ordinary(self.carrier)
        self.require_current_mains(inputs, repositories)
        self.require_local_candidate(inputs)
        for source in inputs.companions:
            source.require_candidate(
                Repo.selected(repositories, source.repository.to_wire()), self.carrier
            )
        inputs.require_substantive(repositories)


class PullRequestSources(TestedSources, declared_name="pull_request"):
    @classmethod
    @boundary_decoder
    def resolve(
        cls, repository: Repo, tested: str, document: object, *, runner: CiRunner
    ) -> TestedSources:
        match document:
            case {"number": int(number), "pull_request": {"head": {"sha": str(head)}}}:
                graph = cls(
                    repository,
                    tested,
                    PullRequestHead(repository.github, number, head),
                    runner=runner,
                )
            case _:
                raise IntegrationFailed("Malformed pull_request source event")
        if graph.parents != (graph.baseline, graph.carrier.head):
            raise IntegrationFailed("The tested second parent is not the event's exact PR head")
        graph.require_carrier()
        return graph

    def require_current_mains(
        self, inputs: IntegrationInput, repositories: tuple[Repo, ...]
    ) -> None:
        """A pull request is measured against the bases its inputs captured; a later main
        is the merge group's to prove, so a busy main never fails the PR's own checks."""


class MergeGroupSources(TestedSources, declared_name="merge_group"):
    def main_is_current(self, repository: Repo, captured: str) -> bool:
        """A stacked group is built on the group ahead of it, not on main: its base_sha (resolve
        proved it is this graph's baseline) is that group's queue commit, which GitHub lands on
        main first. So this repository's live main need only lie under the base; a main that
        moved anywhere else is still refused. Another repository's main is the captured one.
        Every stacked entry failed here once max_entries_to_build went to 5 (2026-11-06, queue
        runs 1694, 1695 and 1699: "main moved; recapture")."""
        live = IntegrationSource.main_head(repository)
        return live == captured or (
            repository.github == self.repository.github
            and Repo.descends(repository.checkout, live, captured)
        )

    def require_merge_review(self, repositories: tuple[Repo, ...]) -> IntegrationInput:
        return MergeHeadReview.require_merge(self.carrier, repositories)

    def publish_merge_review(self) -> None:
        """GitHub evaluates required contexts on the actual tested group, not the PR head.

        The event has already proved the exact base, carrier, member decisions and tree.
        Carry those decisions through the existing nominal status owners; no new verdict
        is saved, and an ordinary PR never publishes a merge-group result.
        """
        CarriedHeadVerdict(
            VerdictReason(
                "The validated merge group preserves this promoted carrier"
                " and its exact reviewed sources"
            ),
            self.carrier,
        ).post(self.carrier.repo, self.tested, "merge-group proof", f"#{self.carrier.pr}")
        # Source posting leaves the group's permission pending until current carrier
        # permission succeeds.
        MergeHeadReview.require_permission(self.carrier)
        PromotedHeadReview().post(
            self.carrier.repo, self.tested, "merge-group proof", f"#{self.carrier.pr}"
        )

    def withdraw_merge_review(self) -> None:
        UnpromotedHeadReview().post(
            self.carrier.repo, self.tested, "merge-group proof", f"#{self.carrier.pr}"
        )

    @classmethod
    @boundary_decoder
    def resolve(
        cls, repository: Repo, tested: str, document: object, *, runner: CiRunner
    ) -> TestedSources:
        match document:
            case {
                "merge_group": {
                    "head_sha": str(head),
                    "base_sha": str(base),
                    "head_ref": str(reference),
                }
            }:
                # This is GitHub's queue protocol (also used by review-verdict), not a
                # branch-name guess about which independent repositories belong together.
                queued = re.search(r"/pr-([0-9]+)-", reference)
                if queued is None:
                    raise IntegrationFailed("No actual queued carrier in this merge-group event")
                if head != tested:
                    raise IntegrationFailed("The merge-group event names another tested head")
                carrier = PullRequestHead.at(repository.github, int(queued[1]))
                graph = cls(
                    repository,
                    tested,
                    PullRequestHead(carrier.repo, carrier.pr, carrier.head),
                    runner=runner,
                )
            case _:
                raise IntegrationFailed("Malformed merge_group source event")
        if graph.baseline != base or not Repo.descends(
            repository.checkout, graph.carrier.head, tested
        ):
            raise IntegrationFailed(
                "The tested queue graph does not contain its exact current carrier"
            )
        graph.require_carrier()
        return graph


class MainSources(TestedSources, declared_name="push"):
    @staticmethod
    def merged_carrier(repository: Repo, tested: str) -> PullRequestHead:
        response = repository.github.rest(f"commits/{tested}/pulls", "--jq", "map(.number)")
        if response.returncode:
            raise IntegrationFailed(
                response.stderr.strip() or "Cannot read main's merged PR provenance"
            )
        numbers = FieldCodec.decode(tuple[int, ...], FieldCodec.parse(response.stdout))
        parents = WorkBranches(repository.checkout).commit_parents(tested)
        if len(parents) != 2:
            raise IntegrationFailed("Main cache requires the actual two-parent merged PR")
        rows = tuple(
            row
            for row in PullRequests().rows(repository.github, numbers)
            if row.base == WorkBranches.main
            and row.head == parents[1]
            and any(merged.merge.oid == tested for merged in row.as_merged())
        )
        if len(rows) != 1:
            raise IntegrationFailed(
                "Main cache requires one actual merged PR; direct/ambiguous commits refuse"
            )
        (row,) = rows
        return PullRequestHead(repository.github, row.number, row.head)

    @classmethod
    @boundary_decoder
    def resolve(
        cls, repository: Repo, tested: str, document: object, *, runner: CiRunner
    ) -> TestedSources:
        match document:
            case {"ref": str(reference), "after": str(after)} if after == tested:
                if reference != f"refs/heads/{WorkBranches.main}":
                    raise IntegrationFailed("Main cache requires the actual main push event")
                graph = cls(
                    repository,
                    tested,
                    cls.merged_carrier(repository, tested),
                    runner=runner,
                )
            case _:
                raise IntegrationFailed("Main cache requires the actual main push event")
        if graph.parents != (graph.baseline, graph.carrier.head):
            raise IntegrationFailed(
                "Main cache supports the actual two-parent merged PR, not a guessed cut"
            )
        return graph

    def require_carrier(self) -> None:
        if self.merged_carrier(self.repository, self.tested) != self.carrier:
            raise IntegrationFailed("Main's uniquely identified merged carrier changed")

    def main_commits(self, inputs: IntegrationInput) -> dict[RepositoryName, str]:
        return {**super().main_commits(inputs), self.repository.github: self.tested}

    def require_local_candidate(self, inputs: IntegrationInput) -> None:
        """Main owns the transition from exact open sources to exact merged ancestry."""
        source = inputs.local
        source.require_ancestry(self.repository, self.tested)
        for head in (head for head in source.heads if not head.same_pull_request(self.carrier)):
            rows = tuple(
                row
                for row in PullRequests().rows(head.repo, (head.pr,))
                if row.head == head.head and row.base == WorkBranches.main
            )
            # Inclusion belongs to Git. An open/closed badge cannot undo a commit that
            # the actual merged carrier contains, nor can it substitute for that proof.
            if len(rows) != 1 or not Repo.descends(
                self.repository.checkout, head.head, self.tested
            ):
                raise IntegrationFailed(
                    f"#{head.pr} is not the exact captured source merged into this main"
                )


@dataclass(frozen=True, kw_only=True)
class CiEvent(CiRunner):
    """The forge event a CI job tests, given on its command line beside its runner."""

    repository: Annotated[RepositoryName, Argument(options={"help": "the event's OWNER/REPO"})]
    tested: Annotated[
        str, GitCommitText, Argument(flags=("--tested-commit",), options={"help": "the tested SHA"})
    ]
    event: Annotated[
        type[TestedSources],
        Argument(flags=("--event-name",), options={"help": "the forge event's name"}),
    ]
    document: Annotated[
        Path, PathText, Argument(flags=("--event-path",), options={"help": "the event's JSON"})
    ]

    def sources(self, checkout: Path) -> TestedSources:
        """Decode the event document once against the checkout CI actually tests."""
        repository = Repo.of(checkout)
        if self.repository != repository.github:
            raise IntegrationFailed("The runner checkout origin is not the actual event repository")
        if self.tested != Repo.git(checkout, "rev-parse", "HEAD^{commit}").strip():
            raise IntegrationFailed("The runner checkout is not the event's actual tested SHA")
        return self.event.resolve(
            repository, self.tested, FieldCodec.parse(self.document.read_text()), runner=self
        )
