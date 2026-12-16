import ast
import gc
import json
import weakref
from pathlib import Path

import pytest
from nominal_refactor_advisor.audit.findings import GodFunction

import fixture_git
from agent_comms.planning.phase_evidence_ast import (
    ClassChecks,
    QualifiedName,
    UnreadableEvidenceError,
)
from agent_comms.projects.commit_graph import CheckoutHistory
from agent_comms.planning.nominal_census import NominalCensus
from agent_comms.planning.phase_artifacts import RecordedArtifact
from agent_comms.planning.phase_evidence import (
    AllEvidence,
    ClassDeclared,
    ClassFlagsAbsent,
    ClassRostersAbsent,
    CommitMerged,
    DocumentPatternPresent,
    FunctionDeclared,
    NoAbsenceProbes,
    NoExactCopies,
    NoGodFunction,
    OwnClassChecksAbsent,
    ParentsShared,
    PathsAbsent,
    PatternAbsent,
    PatternPresent,
    RestatedMembersAbsent,
)
from agent_comms.planning.phase_evidence_declarations import (
    MainTree,
    ModuleBindings,
    PhaseEvidence,
    SourceFacts,
)
from agent_comms.planning.plan_phases import (
    FLAG,
    BoardLineLockTextPhase,
    BusDeletionPhase,
    ExternalBoundariesPhase,
    MessagingOwnersPhase,
    ModuleMapPhase,
    OwnedDispatchPhase,
    PlanPhase,
    RostersPhase,
    UnflattenModulesPhase,
)
from agent_comms.planning.plan_reading import PlanReading
from agent_comms.projects.repo import Repo
from agent_comms.projects.repository_name import RepositoryName
from agent_comms.projects.work_branches import WorkBranches

git = fixture_git.run


def test_evidence_reads_origin_main_and_never_the_worktree(tmp_path):
    git(tmp_path, "init", "-q")
    (tmp_path / "src").mkdir()
    (tmp_path / "src/kept.py").write_text("flag = True\n")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-qm", "main")
    sha = git(tmp_path, "rev-parse", "HEAD")
    git(tmp_path, "update-ref", "refs/remotes/origin/main", sha)
    (tmp_path / "src/kept.py").unlink()
    reading = PlanReading((), MainTree.of(
        Repo(checkout=tmp_path, github=RepositoryName.from_wire("OpenHCSDev/agent-comms")), NominalCensus()))

    assert reading.holds(CommitMerged(sha))
    assert reading.holds(PathsAbsent(("src/gone.py",)))
    assert not reading.holds(PathsAbsent(("src/kept.py",)))
    assert reading.holds(PatternPresent("flag = True"))
    assert not reading.holds(PatternAbsent("flag = True"))
    assert reading.holds(PatternAbsent("flag = True", ("src", ":!src/kept.py")))
    assert not reading.holds(AllEvidence((CommitMerged(sha), PathsAbsent(("src/kept.py",)))))


@pytest.mark.parametrize("source", [
    "from agent_comms.messaging.bus import Bus\n",
    "import agent_comms.messaging.bus\n",
    "from agent_comms.messaging import initial_origin\n",
    "from agent_comms.messaging import activity_clocks\n",
    "from agent_comms.messaging_extra import Other\n",
])
def test_messaging_phase_accepts_replacement_package_imports(tmp_path, source):
    reading = main_of(tmp_path, {"src/consumer.py": source})
    assert MessagingOwnersPhase.done(reading)


@pytest.mark.parametrize("path", MessagingOwnersPhase.evidence.paths)
def test_messaging_phase_rejects_a_restored_old_module(tmp_path, path):
    reading = main_of(tmp_path, {path: ""})
    assert not MessagingOwnersPhase.done(reading)


def test_boundary_evidence_ignores_its_declaration_and_exception_groups(tmp_path):
    git(tmp_path, "init", "-q")
    source = tmp_path / "src" / "boundary.py"
    source.parent.mkdir()
    source.write_text(
        f"evidence = {ExternalBoundariesPhase.evidence!r}\n"
        "try:\n    pass\nexcept ExceptionGroup:\n    raise\n"
    )
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-qm", "boundary")
    sha = git(tmp_path, "rev-parse", "HEAD")
    git(tmp_path, "update-ref", "refs/remotes/origin/main", sha)
    reading = PlanReading((), MainTree.of(
        Repo(checkout=tmp_path, github=RepositoryName.from_wire("OpenHCSDev/agent-comms")), NominalCensus()))
    assert reading.holds(ExternalBoundariesPhase.evidence)

    source.write_text("try:\n    pass\nexcept Exception:\n    raise\n")
    changed = advanced(tmp_path, "broad", reading)
    assert not changed.holds(ExternalBoundariesPhase.evidence)


def test_pattern_evidence_excludes_declared_phase_modules_not_only_base(tmp_path):
    source = Path(__file__).parents[1] / "src/agent_comms/planning"
    reading = main_of(tmp_path, {
        "src/agent_comms/planning/plan_phase_base.py": (source / "plan_phase_base.py").read_text(),
        "src/agent_comms/planning/plan_phases.py": (source / "plan_phases.py").read_text(),
        "src/agent_comms/nominal/field_codec.py": "class FieldCodec:\n    def compact(self):\n        pass\n",
    })
    assert reading.holds(BoardLineLockTextPhase.evidence)
    assert reading.holds(OwnedDispatchPhase.evidence)
    assert reading.holds(UnflattenModulesPhase.evidence)


def test_every_plan_phase_declares_its_plan_and_evidence():
    phases = PlanPhase.members_with(PlanPhase)
    assert phases and all(phase.plan.document.startswith("plans/") for phase in phases)
    assert all(isinstance(phase.phase_evidence(), PhaseEvidence) for phase in phases)


def advanced(checkout, message, reading, paths="."):
    """Commit the checkout's changes as origin/main and read that main afresh."""
    git(checkout, "add", paths)
    git(checkout, "commit", "-qm", message)
    git(checkout, "update-ref", "refs/remotes/origin/main", git(checkout, "rev-parse", "HEAD"))
    return PlanReading((), MainTree.of(reading.main.repo, NominalCensus()))


def main_of(tmp_path, files):
    git(tmp_path, "init", "-q")
    for path, text in files.items():
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_text(text)
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-qm", "main")
    git(tmp_path, "update-ref", "refs/remotes/origin/main", git(tmp_path, "rev-parse", "HEAD"))
    return PlanReading((), MainTree.of(
        Repo(checkout=tmp_path, github=RepositoryName.from_wire("OpenHCSDev/agent-comms")), NominalCensus()))


def test_roster_evidence_keeps_external_abi_and_each_remaining_internal_registry(tmp_path):
    source = Path(__file__).parents[1] / "src/agent_comms"
    reading = main_of(tmp_path, {
        "src/phase_evidence.py": (source / "planning" / "phase_evidence.py").read_text(),
        "src/planning/plan_phases.py": (source / "planning" / "plan_phases.py").read_text(),
        "src/producer.py": "PI_0_85_1_EVENT_KINDS = frozenset({'alpha', 'beta'})\n"
                           "class Runtime:\n    event_kinds = PI_0_85_1_EVENT_KINDS\n",
        "src/unrelated.py": "class OtherOwner:\n    members = {}\n"
                            "def local():\n    types = {}\n",
    })
    assert reading.holds(RostersPhase.evidence)
    for path, remaining in (
        ("src/remaining.py", "THREAD_CAPABILITIES: tuple[type, ...] = (Steers, Compacts)\n"),
        ("src/remaining.py", "class Backend:\n    serves_threads = True\n"),
        ("src/remaining.py", "class Backend:\n    serves_new_threads: ClassVar[bool] = True\n"),
        ("src/agent_comms/installer/probes/carry.py", "class Carry:\n    declared: ClassVar[dict] = {}\n"),
        ("src/agent_comms/registry/registry_privacy.py", "class RegistryPrivacy:\n    kinds = {}\n"),
        ("src/agent_comms/registry/thread_identity.py", "class BirthlessIncarnation:\n    members = {}\n"),
        ("src/agent_comms/cli_bridges/tool_calls.py", "class CliToolArguments:\n    types = {}\n"),
        ("src/agent_comms/execution/pi_events.py", "class PiEvent:\n    _start_phases = {}\n"),
        ("src/agent_comms/execution/pi_events.py", "class PiEvent:\n    _end_events = {}\n"),
    ):
        remaining_file = tmp_path / path
        remaining_file.parent.mkdir(parents=True, exist_ok=True)
        remaining_file.write_text(remaining)
        changed = advanced(tmp_path, "registry", reading)
        assert not changed.holds(RostersPhase.evidence), remaining
        remaining_file.unlink()

    (tmp_path / "src/remaining.py").write_text("class Carry:\n    declared = {}\n")
    changed = advanced(tmp_path, "unrelated same-named class", reading)
    assert changed.holds(RostersPhase.evidence)
    (tmp_path / "src/remaining.py").unlink()


def test_main_tree_grep_uses_the_same_repository_tree_as_its_module_reader(tmp_path):
    dependency = tmp_path / "dependency"
    dependency.mkdir()
    main_of(dependency, {"src/debt.py": "class Carry:\n    declared = {}\n"})
    checkout = tmp_path / "owner"
    checkout.mkdir()
    reading = main_of(checkout, {"src/owner.py": "class OtherOwner:\n    members = {}\n"})
    git(checkout, "-c", "protocol.file.allow=always", "submodule", "add", "-q",
        str(dependency), "src/dependency")
    git(checkout, "commit", "-qam", "dependency")
    git(checkout, "update-ref", "refs/remotes/origin/main", git(checkout, "rev-parse", "HEAD"))
    git(checkout, "config", "submodule.recurse", "true")
    # The recorded submodule commit holds a matching line, so main's own grep must skip it.
    # Read in the submodule itself: git 2.56 refuses to recurse into one while grepping a
    # superproject commit ("unable to read tree"), and that refusal is not what this checks.
    recorded = git(checkout, "rev-parse", "HEAD:src/dependency").strip()
    assert git(checkout / "src/dependency", "grep", "-n", "-e", "declared", recorded, "--", "src")
    current = PlanReading((), MainTree.of(reading.main.repo, NominalCensus()))
    assert current.holds(RostersPhase.evidence)
    assert not current.main.matching_lines(r"declared", ("src",))
    assert len(tuple(current.main.modules(("src",)))) == 1


@pytest.mark.parametrize("paths", [
    ("src",), ("src/kept.py",), ("src/nested",), ("src", "src2"), ("src2/kept.py", "src/kept.py"),
    ("src/nested.py",), ("gone",),
])
def test_modules_answer_the_listing_git_gives_for_their_paths(tmp_path, paths):
    """A directory named like a module, and a sibling sharing a path's prefix, are not modules."""
    main = main_of(tmp_path, {
        "src/kept.py": "kept = 1\n", "src/nested/inner.py": "inner = 1\n",
        "src/nested.py/held.py": "held = 1\n", "src/notes.md": "notes\n", "src2/kept.py": "other = 1\n",
    }).main
    listed = git(tmp_path, "ls-tree", "-r", "--name-only", main.commit, "--", *paths).splitlines()
    assert [module.file_path for module in main.modules(paths)] == [
        name for name in listed if name.endswith(".py")]


def test_named_declarations_parse_only_their_paths_and_stop_after_a_match(tmp_path: Path) -> None:
    main = main_of(tmp_path, {
        "src/owner.py": "class Owner:\n    pass\n",
        "src/z_unrelated.py": "not valid Python !\n",
        "tests/first.py": "def wanted():\n    pass\n",
        "tests/z_unneeded.py": "not valid Python !\n",
    }).main
    assert ClassDeclared("Owner", ("src/owner.py",)).read(main)
    assert {path for _, path in main.bindings} == {"src/owner.py"}
    assert FunctionDeclared("wanted", ("tests",)).read(main)
    assert {path for roots, path in main.bindings if roots == ("tests",)} == {"tests/first.py"}


def test_following_reading_reuses_only_unchanged_blob_facts(tmp_path: Path) -> None:
    reading = main_of(tmp_path, {
        "src/kept.py": "class Kept:\n    pass\n",
        "src/changed.py": "class Before:\n    pass\n",
        "src/deleted.py": "class Deleted:\n    pass\n",
    })
    assert not ClassDeclared("Missing").read(reading.main)
    assert reading.main.bindings == {}  # no module spells it, so none was parsed
    assert all(ClassDeclared(name).read(reading.main) for name in ("Kept", "Before", "Deleted"))
    held = dict(reading.main.bindings)
    assert set(held) == {(("src",), f"src/{name}.py") for name in ("kept", "changed", "deleted")}
    (tmp_path / "src/changed.py").write_text("class After:\n    pass\n")
    (tmp_path / "src/deleted.py").unlink()
    git(tmp_path, "add", "src")
    git(tmp_path, "commit", "-qm", "replace and delete declarations")
    git(tmp_path, "update-ref", "refs/remotes/origin/main", git(tmp_path, "rev-parse", "HEAD"))
    following = reading.following((), MainTree.of(reading.main.repo, NominalCensus()))
    assert following.main.bindings is not reading.main.bindings
    assert reading.main.bindings == held
    assert following.main.bindings == {(("src",), "src/kept.py"): held[("src",), "src/kept.py"]}
    assert following.main.bindings[("src",), "src/kept.py"] is held[("src",), "src/kept.py"]
    assert not ClassDeclared("Before").read(following.main)
    assert not ClassDeclared("Deleted").read(following.main)
    assert ClassDeclared("After").read(following.main)
    assert ClassDeclared("Before").read(reading.main)


def test_source_checks_release_their_method_and_comparison_nodes() -> None:
    module = ast.parse("class Value:\n    def __eq__(self, other):\n"
                       "        if not isinstance(other, Value):\n"
                       "            return NotImplemented\n"
                       "        return self.key == other.key\n")
    methods = [weakref.ref(node) for node in ast.walk(module)
               if isinstance(node, (ast.FunctionDef, ast.Call))]
    checks = ClassChecks()
    checks.visit(module)
    assert checks.checked == []  # the comparison refusal is a guard, never a recorded check
    del module
    gc.collect()
    assert all(method() is None for method in methods)


def test_module_binding_facts_do_not_retain_the_source_nodes() -> None:
    module = ast.parse("class Parent:\n    flag = True\n"
                       "    def method(self):\n        return 1\n"
                       "class Child(Parent):\n    values = (Parent, *OTHERS)\n")
    syntax = [weakref.ref(node) for node in ast.walk(module)
              if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.Assign))]
    bindings = ModuleBindings("src/owner.py", QualifiedName.of("owner"), QualifiedName(()),
                              blob="source-node-lifetime")
    bindings.visit(module)
    assert bindings.classes
    del module
    gc.collect()
    assert all(node() is None for node in syntax)


def test_changed_paths_between_commits_and_of_a_commit_against_itself(tmp_path):
    first = main_of(tmp_path, {"src/kept.py": "kept = 1\n"}).main.commit
    (tmp_path / "src/kept.py").write_text("kept = 2\n")
    git(tmp_path, "commit", "-qam", "next")
    second = git(tmp_path, "rev-parse", "HEAD")
    branches = WorkBranches(tmp_path)
    assert branches.changed(first, second) == {"src/kept.py"}
    assert branches.changed(second, second) == frozenset()


def test_bus_deletion_evidence_reads_uses_without_matching_its_own_declaration(tmp_path):
    reading = main_of(tmp_path, {
        "src/phase.py": "from agent_comms.planning.phase_evidence import BusStorageAbsent\n"
                        "evidence = BusStorageAbsent()\n"
                        "# Delete bus.jsonl and bus_meta once the carry is accepted.\n"
                        "def documentation():\n    'bus.jsonl'\n",
    })
    assert reading.holds(BusDeletionPhase.evidence)
    # Every production spelling found during the owner trace must make the phase fail.
    for source in (
        "class WireLog:\n    pass\n",
        "def has_private_wire_fields(value):\n    return False\n",
        "from somewhere.wire_log import WireLog\n",
        "from somewhere.wire_log import another_name\n",
        "def use(owner):\n    return owner._wire_lock_path\n",
        "def use(owner):\n    return owner / 'wire'\n",
        "def use(owner):\n    return owner.with_name('wire')\n",
        "def use(owner):\n    return owner.joinpath('wire')\n",
        "def use(owner):\n    return owner / 'bus.jsonl'\n",
        "def use(owner):\n    return owner / 'bus_meta.json'\n",
    ):
        (tmp_path / "src/uses.py").write_text(source)
        changed = advanced(tmp_path, "use", reading)
        assert not changed.holds(BusDeletionPhase.evidence), source


def test_source_shape_evidence_reads_declarations_on_main(tmp_path):
    copy = "    def __init__(self, path):\n        self.path = path\n"
    reading = main_of(tmp_path, {
        "src/a.py": "class Store:\n" + copy + "\nclass Child(Store):\n    pass\n",
        "src/b.py": "class Other:\n" + copy.replace("path", "root") + "\n"
                    "def long():\n" + "    x = 1\n" * GodFunction.threshold() + "\n"
                    "def probe(other):\n    return other.value is None\n"
                    "def check(value):\n    return isinstance(value, (int, Store))\n",
        "src/caps.py": "class Shared:\n    pass\n\nclass Lonely:\n    pass\n",
        "src/members.py": "from caps import Shared, Lonely\n"
                          "class One(Shared):\n    pass\nclass Two(Shared, Lonely):\n    pass\n",
    })

    assert not reading.holds(NoExactCopies(("__init__",), ("src/a.py", "src/b.py")))
    assert reading.holds(NoExactCopies(("__init__",), ("src/a.py",)))
    assert not reading.holds(NoGodFunction("src/b.py", "long"))
    assert reading.holds(NoGodFunction("src/b.py", "check"))
    assert not reading.holds(NoAbsenceProbes(("src/b.py",)))
    assert reading.holds(NoAbsenceProbes(("src/a.py",)))
    assert not reading.holds(OwnClassChecksAbsent())
    assert not reading.holds(ParentsShared(paths=("src/caps.py",)))
    assert reading.holds(ParentsShared(names=("Shared",)))
    assert not reading.holds(ParentsShared(names=("Missing",)))


@pytest.mark.parametrize(("source", "allowed"), (
    ("class Value:\n"
     "    def __eq__(self, other):\n"
     "        if not isinstance(other, Value):\n"
     "            return NotImplemented\n"
     "        return self.key == other.key\n", True),
    ("class Value:\n"
     "    def __lt__(self, other):\n"
     "        if not isinstance(other, Value):\n"
     "            return NotImplemented\n"
     "        return isinstance(self.key, Value)\n", False),
    ("class Value:\n"
     "    def __eq__(self, other):\n"
     "        if not isinstance(other, Value):\n"
     "            return False\n", False),
    ("NotImplemented = False\n"
     "class Value:\n"
     "    def __eq__(self, other):\n"
     "        if not isinstance(other, Value):\n"
     "            return NotImplemented\n", False),
    ("class Value:\n"
     "    def __eq__(self, other):\n"
     "        NotImplemented = False\n"
     "        if not isinstance(other, Value):\n"
     "            return NotImplemented\n", False),
    ("class Value:\n"
     "    def __eq__(self, other):\n"
     "        if not isinstance(self.key, Value):\n"
     "            return NotImplemented\n", False),
    ("class Value: pass\n"
     "def __eq__(self, other):\n"
     "    if not isinstance(other, Value):\n"
     "        return NotImplemented\n", False),
    ("class Value:\n"
     "    def __hash__(self):\n"
     "        if not isinstance(self, Value):\n"
     "            return NotImplemented\n", False),
))
def test_only_foreign_comparison_refusal_exempts_an_owned_type_check(source, allowed):
    facts = SourceFacts.of("value.py", "blob", ast.parse(source))
    assert (not facts.owned(facts.declared)) is allowed


def test_cleanup_evidence_counts_restated_members_and_class_rosters(tmp_path):
    reading = main_of(tmp_path, {
        "src/base.py": "from dataclasses import dataclass\n"
                       "class Base:\n    kind = 'base'\n    __slots__ = ()\n"
                       "    def answer(self):\n        return 1\n"
                       "@dataclass\nclass Record:\n    items: tuple = ()\n"
                       "class Plain:\n    items: tuple = ()\n",
        "src/other.py": "class Base:\n    kind = 'base'\n",
        "src/child.py": "from dataclasses import dataclass\nimport base\n"
                        "from other import Base as Copy\n"
                        "class Child(base.Base):\n    kind = 'base'\n    __slots__ = ()\n"
                        "    def answer(self):\n        return 1\n"
                        "class Other(base.Base):\n    kind = 'other'\n"
                        "    def answer(self):\n        return 2\n"
                        "@dataclass\nclass Narrow(base.Record):\n    items: tuple = ()\n"
                        "@dataclass\nclass Field(base.Plain):\n    items: tuple = ()\n"
                        "class Twin(Copy):\n    kind = 'base'\n"
                        "ROSTER = (Child, Other)\nMIXED = (Child, int)\n"
                        "ERRORS = (OSError, base.Base, Other)\nMORE = (int, *ROSTER)\n"
                        "class Phase:\n    after = (Child, Other)\n    rows = (Child, Narrow)\n",
    })
    restated = RestatedMembersAbsent()
    rosters = ClassRostersAbsent(families=(PlanPhase,))

    assert list(restated.restatements(reading.main)) == [
        "src/child.py:5 Child.kind", "src/child.py:7 Child.answer",
        "src/child.py:15 Narrow.items", "src/child.py:20 Twin.kind",
    ]
    assert list(rosters.rosters(reading.main)) == [
        "src/child.py:21 ROSTER", "src/child.py:23 ERRORS", "src/child.py:24 MORE",
        "src/child.py:26 Phase.after", "src/child.py:27 Phase.rows",
    ]
    assert not reading.holds(restated)
    assert not reading.holds(rosters)


@pytest.mark.parametrize(("value", "roster"), (
    ("(A, B)", True),
    ("[A, B]", True),
    ("{A, B}", True),
    ("(values.A, values.B)", True),
    ("wrap((A, B))", True),
    ("wrap([A, B])", True),
    ("outer(inner((A, B)))", False),
    ("wrap(OTHER)", False),
    ("wrap((A, B), 1)", False),
    ("(*OTHER,)", True),
    ("(*values.OTHER,)", False),
    ("((A, B),)", False),
))
def test_roster_expression_answers_preserve_admitted_syntax(
    tmp_path: Path, value: str, roster: bool,
) -> None:
    main = main_of(tmp_path, {
        "src/values.py": "class A:\n    pass\nclass B:\n    pass\nOTHER = (A, B)\n",
        "src/rosters.py": "import values\nfrom values import A, B\nOTHER = (A, B)\n"
                          f"VALUE = {value}\n",
    }).main
    assert len(tuple(ClassRostersAbsent().rosters(main))) == 2 + int(roster)


def test_roster_relation_is_exempt_only_below_the_family_by_qualified_name(tmp_path):
    family = PlanPhase.__module__
    reading = main_of(tmp_path, {
        f"src/{family.replace('.', '/')}.py": "class PlanPhase:\n    pass\n",
        "src/decoy.py": "class PlanPhase:\n    pass\n",
        "src/phases.py": f"from {family} import PlanPhase\n"
                         "from decoy import PlanPhase as Spoofed\n"
                         "class A:\n    pass\nclass B:\n    pass\n"
                         "class Real(PlanPhase):\n    after = (A, B)\n"
                         "class Deeper(Real):\n    after = (A, B)\n"
                         "class Unrelated:\n    after = (A, B)\n"
                         "class Spoof(Spoofed):\n    after = (A, B)\n",
    })

    assert list(ClassRostersAbsent(families=(PlanPhase,)).rosters(reading.main)) == [
        "src/phases.py:12 Unrelated.after", "src/phases.py:14 Spoof.after",
    ]


def test_declared_evidence_reads_declarations_not_their_spelling(tmp_path):
    main = main_of(tmp_path, {
        'src/agent_comms/transport/tools/served.py': "TEXT = 'class Ghost(Base):'\n"
                                    "# class Phantom(Base):\n"
                                    "class Real:\n    def compact(self):\n"
                                    "        def inner():\n            pass\n",
        "src/other.py": "class Elsewhere:\n    pass\n",
        "tests/test_x.py": "def test_it():\n    pass\n",
    }).main

    assert ClassDeclared("Real", ("src/agent_comms",)).read(main)
    assert not ClassDeclared("Ghost").read(main)
    assert not ClassDeclared("Phantom").read(main)
    assert not ClassDeclared("Elsewhere", ("src/agent_comms",)).read(main)
    assert ClassDeclared("Elsewhere").read(main)
    assert FunctionDeclared("compact", ('src/agent_comms/transport/tools/served.py',)).read(main)
    assert not FunctionDeclared("inner").read(main)
    assert not FunctionDeclared("Real").read(main)
    assert FunctionDeclared("test_it", ("tests",)).read(main)


def test_lifecycle_flags_count_class_bodies_not_locals(tmp_path):
    local = "def stage():\n    complete = False\n    complete = True\n"
    reading = main_of(tmp_path, {"src/local.py": local})
    assert reading.holds(ClassFlagsAbsent(r"^\s+(complete|active)" + FLAG))

    flagged = main_of(tmp_path, {"src/flag.py": "class Status:\n    active: ClassVar[bool] = False\n"
                                                 "class Scope:\n    complete: bool = True\n"})
    assert not flagged.holds(ClassFlagsAbsent(r"^\s+(complete|active)" + FLAG))
    assert flagged.holds(ClassFlagsAbsent(r"^\s+(complete)" + FLAG))

    # A transcript quoting a flag is prose, not a module: never parsed, never counted.
    quoted = main_of(tmp_path, {"src/log.md": "I’ll check it.\n    complete = True\n"})
    assert quoted.holds(ClassFlagsAbsent(r"^\s+(complete)" + FLAG))


def test_main_evidence_reads_once_per_commit_and_unknown_is_reported(tmp_path):
    reading = main_of(tmp_path, {"src/a.py": "x = 1\n"})
    reads = []

    class Counted(PatternPresent):
        def read(self, main):
            reads.append(main.commit)
            return super().read(main)

    counted = Counted("x = 1")
    assert reading.holds(counted)
    again = reading.following((), reading.main)
    assert again.holds(counted)
    assert len(reads) == 1

    class Unreadable(PatternPresent):
        def read(self, main):
            raise UnreadableEvidenceError("GitHub is down")

    unreadable = Unreadable("x")
    assert not reading.holds(unreadable)
    assert reading.describe(unreadable).startswith("unknown (GitHub is down)")
    assert unreadable not in reading.following((), reading.main).reads


def test_retained_readings_keep_commit_views_and_refresh_history(tmp_path, monkeypatch):
    from agent_comms.planning.nominal_census import NominalPlanReadings
    from agent_comms.planning.plan_reading import RetainedPlanReadings
    from agent_comms.projects.checkouts import Checkout

    class Readings(RetainedPlanReadings, NominalPlanReadings):
        pass

    initial = main_of(tmp_path, {"src/a.py": "class First: pass\n"})
    repo = initial.main.repo
    listings = []
    tree_objects = Repo.tree_objects

    def listed(*args, **kwargs):
        listings.append(args[1])
        return tree_objects(*args, **kwargs)

    monkeypatch.setattr(Repo, "tree_objects", listed)
    evidence_reads = []

    class PerPass(PatternPresent):
        def read(self, main):
            evidence_reads.append(main.commit)
            return super().read(main)

        def retained(self, previous, current):
            return False

    live = PerPass("First")
    readings = Readings()
    readings.begin_pass()
    first = readings.observed(repo, (), CheckoutHistory.capture(Checkout(repo.checkout)))
    selection = first.main.selected(("src",))
    assert first.main.missing(("src/a.py", "gone.py")) == (False, True)
    assert first.holds(ClassDeclared("First"))
    assert first.holds(live)
    readings.finish_pass()
    readings.begin_pass()
    history = CheckoutHistory.capture(Checkout(repo.checkout))
    second = readings.observed(repo, (), history)
    assert second.main.history is history
    assert second.main.selected(("src",)) is selection
    assert second.holds(ClassDeclared("First"))
    assert second.holds(live)
    assert len(evidence_reads) == 2
    assert second.main.missing(("src/a.py", "gone.py")) == (False, True)
    assert len(listings) == 2
    another_history = CheckoutHistory.capture(Checkout(repo.checkout))
    assert readings.observed(repo, (), another_history).main.history is another_history
    readings.finish_pass()

    (repo.checkout / "src/a.py").write_text("class Second: pass\n")
    git(repo.checkout, "add", ".")
    git(repo.checkout, "commit", "-qm", "new source")
    git(repo.checkout, "update-ref", "refs/remotes/origin/main", git(repo.checkout, "rev-parse", "HEAD"))
    readings.begin_pass()
    changed = readings.observed(repo, (), CheckoutHistory.capture(Checkout(repo.checkout)))
    assert changed.main.selected(("src",)) != selection
    assert changed.holds(ClassDeclared("Second"))
    assert not changed.holds(ClassDeclared("First"))
    assert first.holds(ClassDeclared("First"))
    assert first.main.selected(("src",)) == selection


def test_module_map_requires_artifacts_not_a_prose_completion_marker(tmp_path):
    reading = main_of(tmp_path, {
        ModuleMapPhase.plan.document: "- P0 measured: 1 modules, 1 lines\n",
    })
    assert not reading.holds(ModuleMapPhase.evidence)


def test_recorded_artifact_reads_the_recorded_contents_on_main(tmp_path):
    path = "docs/scan.json"
    manifest = "docs/manifest.json"
    reading = main_of(tmp_path, {path: '{"complete": true}\n'})
    blob = reading.main.files[path]
    (tmp_path / manifest).write_text(json.dumps({path: blob}))
    recorded = advanced(tmp_path, "record evidence", reading)
    evidence = RecordedArtifact(manifest, path)
    assert recorded.holds(evidence)

    (tmp_path / path).write_text('{"complete": false}\n')
    assert evidence.read(recorded.main)
    replaced = advanced(tmp_path, "replace evidence", recorded)
    assert not replaced.holds(evidence)

    (tmp_path / path).unlink()
    removed = advanced(tmp_path, "remove evidence", replaced)
    assert not removed.holds(evidence)


@pytest.mark.parametrize("contents", [None, {}])
def test_recorded_artifact_requires_a_manifest_entry(tmp_path, contents):
    path = "docs/scan.json"
    manifest = "docs/manifest.json"
    files = {path: '{"complete": true}\n'}
    if contents is not None:
        files[manifest] = json.dumps(contents)
    reading = main_of(tmp_path, files)
    assert not reading.holds(RecordedArtifact(manifest, path))


@pytest.mark.parametrize("contents", ["not json", '{"docs/scan.json": 4}'])
def test_malformed_artifact_manifest_is_reported_as_unreadable(tmp_path, contents):
    manifest = "docs/manifest.json"
    reading = main_of(tmp_path, {manifest: contents})
    evidence = RecordedArtifact(manifest, "docs/scan.json")
    assert not reading.holds(evidence)
    assert "Invalid artifact manifest" in reading.describe(evidence)


def test_document_landing_evidence_reads_main_without_counting_quoted_source(tmp_path):
    document = "plans/OWNER-ASKS-PLAN.md"
    landing = "- page_quarter_scroll landed: OpenHCSDev/toad@" + "a" * 40
    reading = main_of(tmp_path, {document: landing + "\n", "src/example.md": "guarded_read()\n"})
    evidence = DocumentPatternPresent(r"^- page_quarter_scroll landed: OpenHCSDev/toad@[0-9a-f]{40}$", (document,))
    (tmp_path / document).write_text("changed worktree\n")
    assert reading.holds(evidence)
    assert reading.holds(PatternAbsent(r"guarded_read\("))
    assert not reading.holds(DocumentPatternPresent("missing landing", (document,)))
    git(tmp_path, "add", document)
    git(tmp_path, "commit", "-qm", "remove landing")
    git(tmp_path, "update-ref", "refs/remotes/origin/main", git(tmp_path, "rev-parse", "HEAD"))
    assert not PlanReading((), MainTree.of(reading.main.repo, NominalCensus())).holds(evidence)
