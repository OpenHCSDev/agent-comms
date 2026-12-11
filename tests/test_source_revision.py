"""Citations use fetched Git objects, not whichever source is on disk."""
import shutil
from dataclasses import replace
from pathlib import Path

import pytest

from agent_comms.errors import MissingSourceLine
from agent_comms.nominal.field_codec import OwnerRequestKey
from agent_comms.planning.order_goal_actions import OrderGoalAction
from agent_comms.planning.orders import FixScope
from agent_comms.planning.owner_requests import OwnerRequestId
from agent_comms.planning.problem_findings import (
    FixShape,
    LocatedProblemFinding,
)
from agent_comms.planning.pull_requests import PullRequestHeadRevision
from agent_comms.projects.change_report import (
    CitedRevisions,
    FileLine,
    MainRevision,
    OrderRoots,
    RegisteredRoots,
)
from agent_comms.projects.git_errors import GitCommandError
from agent_comms.projects.repository_name import RepositoryName
from agent_comms.registry.thread_identity import RecordedThreadIncarnation
from agent_comms.storage.recorded_time import RecordedEventTime
from source_revision_fixture import SourceRepository
from test_todos import order


def test_source_creation_does_not_reuse_a_retired_directory(tmp_path):
    first = SourceRepository.create(tmp_path)
    shutil.rmtree(first.checkout.parent)
    replacement = SourceRepository.create(tmp_path)
    replacement.scope().require_references(replacement.roots, MainRevision())
    assert replacement.git(replacement.checkout, 'rev-parse', 'HEAD').strip() == replacement.main_commit


def test_seeded_source_publishes_descendants_and_merges_main_without_replacing_a_pr(tmp_path: Path) -> None:
    files = {
        Path("pyproject.toml"): SourceRepository.package_project("source-package"),
        Path("src/api.py"): 'def old_api() -> str:\n    return "baseline"\n',
    }
    source = SourceRepository.create(tmp_path, baseline_files=files)
    main, feature = source.main_commit, source.branch_commit
    assert source.git(source.checkout, "rev-parse", "HEAD").strip() == main
    assert source.git(source.checkout, "show", f"{main}:owner.py") == source.main_source
    assert source.git(source.checkout, "show", f"{feature}:owner.py") == (
        source.main_source + 'class Member(Parent):\n    pass\n')
    assert source.git(source.checkout, "show", f"{feature}:branch.py") == '@decorated\nclass BranchOnly:\n    pass\n'
    for revision in (main, feature):
        for path, text in files.items():
            assert source.git(source.checkout, "show", f"{revision}:{path}") == text
    assert source.descends(source.checkout, main, feature)
    source.git(source.checkout, "switch", "feature")
    candidate = source.publish_change("Replace the seeded API", *source.write_files({
        Path("src/api.py"): 'def new_api() -> str:\n    return "candidate"\n'}))
    assert source.descends(source.checkout, feature, candidate)
    assert source.git(source.remote_path, "rev-parse", "refs/pull/7/head").strip() == candidate
    source.git(source.checkout, "switch", "main")
    advanced = source.commit_change("Advance main independently", *source.write_files({
        Path("main_only.py"): "advanced = True\n"}))
    source.git(source.checkout, "push", "origin", "main")
    assert source.git(source.remote_path, "rev-parse", "main").strip() == advanced
    assert source.git(source.remote_path, "rev-parse", "refs/pull/7/head").strip() == candidate
    source.git(source.checkout, "switch", "feature")
    source.git(source.checkout, "merge", "--no-edit", "main")
    final = source.publish_change("Publish the merged descendant", *source.write_files({
        Path("src/next.py"): "next_value = 2\n"}))
    for ancestor in (candidate, advanced):
        assert source.descends(source.checkout, ancestor, final)
    assert source.git(source.remote_path, "rev-parse", "refs/pull/7/head").strip() == final
    assert source.git(source.checkout, "show", f"{final}:main_only.py") == "advanced = True\n"


@pytest.mark.parametrize("pull_request", (False, True))
@pytest.mark.parametrize("disk", ("absent", "different"))
def test_recurrence_uses_cited_source_and_retains_its_actual_reader(tmp_path, pull_request, disk):
    source = SourceRepository.create(tmp_path)
    location = FileLine("branch.py" if pull_request else "owner.py", 2)
    expected = "BranchOnly" if pull_request else "Parent"
    declared = replace(order(source), owner=location,
                       pull_requests=(source.link,) if pull_request else ())
    path = source.checkout / location.file
    if disk == "absent":
        path.unlink(missing_ok=True)
    else:
        path.write_text("class WrongDiskOwner:\n    pass\n")
    answers = declared.scope.recurrence_declarations(declared, location, source.checkout)
    assert tuple(answer.name for answer in answers) == (expected, expected)
    assert all(expected in "\n".join(answer.source.lines(source.checkout, location.file))
               for answer in answers)
    assert path.exists() == (disk == "different")
    if path.exists():
        assert "WrongDiskOwner" in path.read_text()


def test_declaration_keeps_the_candidate_that_actually_supplied_its_lines(tmp_path):
    source = SourceRepository.create(tmp_path)
    location = FileLine("new_main.py", 1)
    source.commit_change("Add source after the PR branched", *source.write_files({
        Path(location.file): "class NewMain:\n    pass\n"}))
    source.git(source.checkout, "push", "origin", "main")
    declared = replace(order(source), owner=location, pull_requests=(source.link,))
    (source.checkout / location.file).unlink()
    answer = location.declaration(source.checkout, declared.cited_revision)
    assert answer.name == "NewMain"
    assert answer.source.resolve(source.checkout) == source.main_commit
    assert "NewMain" in "\n".join(answer.source.lines(source.checkout, location.file))


def test_main_revision_refuses_branch_lines_and_ignores_dirty_disk(tmp_path):
    source = SourceRepository.create(tmp_path)
    (source.checkout / 'owner.py').write_text('disk-only\n' * 100)
    revision = MainRevision()
    FileLine('owner.py', 2).require_class(source.roots, revision)
    for missing in (FileLine('owner.py', 4), FileLine('branch.py', 2)):
        with pytest.raises(MissingSourceLine, match='does not exist'):
            missing.require_exists(source.roots, revision)
    # All citations in one validation share the fetched commit, not a moving ref.
    source.git(source.remote_path, 'update-ref', 'refs/heads/main', source.branch_commit)
    with pytest.raises(MissingSourceLine):
        FileLine('owner.py', 4).require_exists(source.roots, revision)
    FileLine('owner.py', 4).require_class(source.roots, MainRevision())


def test_pull_request_revision_accepts_branch_only_source_without_checkout(tmp_path):
    source = SourceRepository.create(tmp_path)
    (source.checkout / 'branch.py').write_text('')
    revision = PullRequestHeadRevision(source.link)
    location = FileLine('branch.py', 2)
    location.require_exists(source.roots, revision)
    location.require_class(source.roots, revision)
    assert source.git(source.checkout, 'rev-parse', 'HEAD').strip() == source.main_commit
    assert source.git(source.checkout, 'rev-parse', 'refs/agent-comms/cited/7').strip() == source.branch_commit
    # An absent remote PR fails its fetch; it is never silently checked at main.
    with pytest.raises(GitCommandError, match='remote ref'):
        location.require_exists(source.roots,
            PullRequestHeadRevision(replace(source.link, number=404)))


def test_order_derives_its_only_source_revision_from_its_pull_request(tmp_path):
    source = SourceRepository.create(tmp_path / 'cited-source')
    declaration = order(source)
    location = FileLine('branch.py', 2)
    declaration = replace(declaration, owner=location, finding=LocatedProblemFinding(location),
        scope=FixScope(FixShape(parents=(location,), members=())), pull_requests=(source.link,))
    action = OrderGoalAction(
        problem="P1",
        order=declaration,
        request=OwnerRequestId(OwnerRequestKey.mint()),
        review_at=RecordedEventTime(1000),
        expected_revision=1,
        assigner=RecordedThreadIncarnation("colleague", 1.0),
    )
    action.require_sendable(source.project)
    with pytest.raises(MissingSourceLine):
        replace(action, order=replace(declaration, pull_requests=())).require_sendable(source.project)


def test_cited_revisions_accept_a_line_from_the_held_head_or_main(tmp_path):
    source = SourceRepository.create(tmp_path)
    revision = CitedRevisions((PullRequestHeadRevision(source.link), MainRevision()))
    for location in (FileLine('branch.py', 2), FileLine('owner.py', 2)):
        location.require_exists(source.roots, revision)
        location.require_class(source.roots, revision)
    with pytest.raises(MissingSourceLine, match='does not exist'):
        FileLine('owner.py', 400).require_exists(source.roots, revision)


def test_a_replacement_order_carries_the_problem_pull_requests_once(tmp_path):
    source = SourceRepository.create(tmp_path / 'cited-source')
    declaration = order(source)
    carried = declaration.carrying((source.link, source.link))
    assert carried.pull_requests == (source.link,)
    assert carried.carrying((source.link,)) is carried
    assert isinstance(carried.cited_revision, CitedRevisions)


def test_a_citation_names_its_repository_only_when_it_is_registered(tmp_path):
    source = SourceRepository.create(tmp_path / 'order')
    other = SourceRepository.create(tmp_path / 'other', RepositoryName.from_wire('example/other'))
    both = OrderRoots(source.checkout, replace(source.project, repos=(source, other)))
    cited = FileLine.from_wire('example/other:owner.py:2')
    assert cited.to_wire() == 'example/other:owner.py:2'
    # In prose a registered prefix is the repository; a revision prefix is not part of the citation.
    assert FileLine.scan('owner at Example/Other:owner.py:2, shown by origin/main:branch.py:2 '
                         'and HEAD~1:branch.py:3', both.project) == (
        cited, FileLine('branch.py', 2), FileLine('branch.py', 3))
    # The order's pull request belongs to the order's repository; the other repository's
    # main still answers the citation.
    revision = CitedRevisions((PullRequestHeadRevision(source.link), MainRevision()))
    cited.require_class(both, revision)
    with pytest.raises(MissingSourceLine, match='does not exist'):
        FileLine.from_wire('example/other:branch.py:2').require_exists(both, revision)
    # An unregistered repository still needs registration, not a runtime installation.
    with pytest.raises(ValueError, match='Register the checkout before selecting it'):
        cited.require_exists(source.roots, revision)
    # With no order behind it, an unqualified citation needs a single registered repository.
    FileLine('owner.py', 2).require_exists(RegisteredRoots(source.project), MainRevision())
    with pytest.raises(ValueError, match='cite it as owner/name:FILE:LINE'):
        FileLine('owner.py', 2).require_exists(RegisteredRoots(both.project), MainRevision())
    cited.require_exists(RegisteredRoots(both.project), MainRevision())
