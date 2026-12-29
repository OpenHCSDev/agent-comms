"""Consolidated general behavioral regression suite (11 modules, 20 tests)."""

import json
import subprocess
import sys
import pytest
from agent_comms_hooks.bounded_waits import BoundedWaits
import stat
from pathlib import Path
from goal_stop_journey import stopped_goal_journey
import pickle
from multiprocessing.reduction import ForkingPickler
from types import MappingProxyType
import agent_comms  # noqa: F401 - registers the view's pickler
from module_layers import Package
from repairs import ImportCycle, ImportHoist
import asyncio
from conftest import await_event_or_task
import os
from contextlib import aclosing
import ast


# --- test_bounded_waits_hook.py ---

def pre_tool_use(command: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "agent_comms_hooks.bounded_waits"],
        input=json.dumps({"session_id": "s", "hook_event_name": "PreToolUse",
                          "transcript_path": "s.jsonl",
                          "tool_name": "Bash", "tool_input": {"command": command}}),
        capture_output=True, text=True, timeout=60,
    )


@pytest.mark.parametrize("command, refused", [
    ("timeout 600 bash -c 'until ! pgrep -f verify; do sleep 5; done'", "pgrep -f"),
    ("until [ -s out.txt ]; do sleep 5; done", "timeout N"),
    ("timeout 60 bash -c 'until [ -s a ]; do sleep 5; done'; until [ -s b ]; do sleep 5; done",
     "timeout N"),
    ("ls; while true; do sleep 5; done", "timeout N"),
    ("bash -c 'until [ -s f ]; do sleep 5; done'", "timeout N"),
    ("timeout 7200 bash -c 'until [ -s f ]; do sleep 5; done'", "timeout N"),
    ("timeout soon bash -c 'until [ -s f ]; do sleep 5; done'", "timeout N"),
    ("timeout 60 bash -c 'while sleep 1 && pgrep -af verify; do :; done'", "pgrep -f"),
    ("timeout 60 bash -c 'until ! /usr/bin/pgrep -f verify; do sleep 5; done'", "pgrep -f"),
    ("VAR=x bash -c 'until [ -s f ]; do sleep 5; done'", "timeout N bash -c"),
    ("/bin/bash -c 'until [ -s f ]; do sleep 5; done'", "timeout N bash -c"),
    ("timeout 60 until [ -s f ]; do sleep 5; done", "timeout N bash -c"),
])
def test_an_unbounded_wait_is_denied(command, refused):
    assert any(refused in reason for reason in BoundedWaits.reasons(command))


@pytest.mark.parametrize("command", [
    'timeout 600 bash -c "until [ -s out.txt ]; do sleep 5; done"',
    "timeout 300 bash -c 'while kill -0 4242; do sleep 5; done'",
    "cat out.txt; timeout 60 bash -c 'until [ -s f ]; do sleep 5; done'",
    "git status",
    'judge back X --roast "slop because it restates while the owner already answers it"',
    'echo "until later"',
    "timeout -k 5 1h bash -c 'until [ -s f ]; do sleep 5; done'",
    """timeout 60 bash -c 'until grep -q "pgrep -f" log; do sleep 5; done'""",
    "timeout 60 bash -c 'until [ -s f ]; do sleep 5; done'; pgrep -f verify",
    "cat > notes.txt <<'EOF'\nwhile true; do sleep 5; done\nEOF",
    "X=1 timeout 60 /bin/bash -c 'until [ -s f ]; do sleep 5; done'",
])
def test_a_bounded_wait_or_plain_command_passes(command):
    assert BoundedWaits.reasons(command) == ()


def test_the_real_hook_command_denies_with_the_reason_and_passes_silently():
    refused = pre_tool_use("until [ -s out.txt ]; do sleep 5; done")
    assert refused.returncode == 0, refused.stderr
    decision = json.loads(refused.stdout)["hookSpecificOutput"]
    assert decision["permissionDecision"] == "deny"
    passed = pre_tool_use("timeout 60 bash -c 'until [ -s f ]; do sleep 5; done'")
    assert (passed.returncode, passed.stdout) == (0, ""), passed.stderr


# --- test_cloud_session.py ---

def started(tmp_path: Path, *arguments: str, exit_code: int = 0) -> subprocess.CompletedProcess[str]:
    """A stand-in claude records how it was run; the real one starts a paid session."""
    claude = tmp_path / "claude"
    claude.write_text(
        f"#!{sys.executable}\n"
        "import json, os, sys\n"
        f"Path = {str(tmp_path / 'seen.json')!r}\n"
        "with open(Path, 'w') as seen:\n"
        "    json.dump(dict(argv=sys.argv[1:], terminal=os.isatty(1)), seen)\n"
        "print('View: https://claude.ai/code/session_x')\n"
        f"sys.exit({exit_code})\n")
    claude.chmod(claude.stat().st_mode | stat.S_IXUSR)
    return subprocess.run(
        [sys.executable, "-c", "from agent_comms.cli_bridges.cloud_session import main; main()", *arguments],
        env={"PATH": f"{tmp_path}:/usr/bin:/bin", "PYTHONPATH": ":".join(sys.path)},
        stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30, check=False)


def test_a_session_starts_on_a_terminal_named_for_its_inbox(tmp_path: Path) -> None:
    result = started(tmp_path, "claude-remote-g")
    assert result.returncode == 0, result.stderr
    assert "https://claude.ai/code/session_x" in result.stdout
    seen = json.loads((tmp_path / "seen.json").read_text())
    assert seen == {"argv": ["--cloud", "connect as claude-remote-g", "--name", "claude-remote-g",
                             "--permission-mode", "auto"],
                    "terminal": True}


def test_a_task_follows_connecting(tmp_path: Path) -> None:
    started(tmp_path, "claude-remote-g", "fix the red tests")
    seen = json.loads((tmp_path / "seen.json").read_text())
    assert seen["argv"][1] == "connect as claude-remote-g, then fix the red tests"


def test_a_failed_start_is_said_by_its_exit_code(tmp_path: Path) -> None:
    assert started(tmp_path, "claude-remote-g", exit_code=3).returncode == 3


# --- test_goal_operator_stop.py ---

async def test_install_stop_preserves_goal_and_next_turn(
    tmp_path_factory, native_runtime_package, source_programs,
):
    result = await stopped_goal_journey(
        tmp_path_factory.getbasetemp() / "journey", native_runtime_package, source_programs)
    assert result["child_exited"]
    assert result["provider_posts"] >= 2
    assert result["continued_turn"] != result["stopped_turn"]
    assert result["failed_turn_observations"] == 0


# --- test_heartbeat_subject_family.py ---

def test_every_subject_is_declared_with_the_family() -> None:
    probe = (
        "import sys\n"
        "from agent_comms.team.heartbeat_subjects import HeartbeatSubject\n"
        "assert \"agent_comms.team.standing\" not in sys.modules\n"
        "names = {member.__name__ for member in HeartbeatSubject.members_with(HeartbeatSubject)}\n"
        "assert {\"RequestSubject\", \"PhaseSubject\"} <= names, names\n"
    )
    subprocess.run([sys.executable, "-c", probe], check=True, timeout=60)


# --- test_mappingproxy_pickles.py ---

def test_a_view_round_trips_as_a_view_through_the_pipe_pickler() -> None:
    view = MappingProxyType({"a": MappingProxyType({"b": (1, 2)})})
    received = pickle.loads(bytes(ForkingPickler.dumps(view)))
    assert type(received) is MappingProxyType and type(received["a"]) is MappingProxyType
    assert received == view


# --- test_module_layers_loads.py ---

SOURCES = {
    "__init__.py": "",
    "top.py": "",
    "body.py": "",
    "decorator.py": "",
    "default.py": "",
    "checked.py": "",
    "user.py": (
        "from typing import TYPE_CHECKING\n"
        "import importlib\n"
        "from . import top\n"
        "if TYPE_CHECKING:\n"
        "    from . import checked\n"
        "@importlib.import_module('agent_comms.decorator').wrap\n"
        "def f(\n"
        "    x=importlib.import_module('agent_comms.default'),\n"
        "    y=lambda: importlib.import_module('agent_comms.body'),\n"
        "):\n"
        "    from . import body\n"
    ),
}


def test_only_imports_that_run_while_the_module_loads_load_their_target(tmp_path: Path) -> None:
    for name, source in SOURCES.items():
        path = tmp_path / "src" / "agent_comms" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source)
    (tmp_path / "pyproject.toml").write_text('[project.scripts]\nac = "agent_comms.user:main"\n')
    package = Package(tmp_path)
    loads = {
        edge.target: edge.loads for edge in package.imports if edge.source == "agent_comms.user"
    }
    assert loads == {
        "agent_comms.top": True,
        "agent_comms.decorator": True,
        "agent_comms.default": True,
        "agent_comms.checked": False,
        "agent_comms.body": False,
    }


# --- test_repairs.py ---

PACKAGE = {
    "__init__.py": "",
    "leaf.py": "VALUE = 1\n",
    "loop.py": "from .user import used\n\nLOOPED = used\n",
    "user.py": (
        "def used():\n"
        "    from .leaf import VALUE\n"
        "\n"
        "    return VALUE\n"
        "\n"
        "\n"
        "def looped():\n"
        "    from .loop import LOOPED\n"
        "\n"
        "    return LOOPED\n"
    ),
}


def tree(root: Path) -> Path:
    (root / "pyproject.toml").write_text('[project.scripts]\nac = "agent_comms.cli:main"\n')
    for name, source in PACKAGE.items():
        path = root / "src" / "agent_comms" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source)
    return root


def test_a_local_import_moves_up_unless_a_load_time_import_leads_back(tmp_path: Path) -> None:
    repo = tree(tmp_path)
    hoist = ImportHoist(repo, ["src/agent_comms/user.py"])
    diff, changed = hoist.simulation()
    assert changed == 1
    assert "+from .leaf import VALUE" in diff
    assert "-    from .leaf import VALUE" in diff
    assert "-    from .loop import LOOPED" not in diff
    assert hoist.left == {ImportCycle: 1}

    assert ImportHoist(repo, ["src/agent_comms/user.py"]).apply() == ("src/agent_comms/user.py",)
    source = (repo / "src/agent_comms/user.py").read_text()
    assert source.startswith("from .leaf import VALUE\n")
    assert "    from .loop import LOOPED\n" in source
    loaded = subprocess.run(
        [sys.executable, "-c", "import agent_comms.loop, agent_comms.user"],
        cwd=repo,
        env={"PYTHONPATH": str(repo / "src")},
        capture_output=True,
        text=True,
    )
    assert loaded.returncode == 0, loaded.stderr


# --- test_task_event_wait.py ---

async def test_original_task_failure_ends_the_event_wait():
    error = ValueError('original fake failure')

    async def fail():
        raise error

    async with asyncio.timeout(1):
        with pytest.raises(ValueError) as raised:
            await await_event_or_task(asyncio.Event().wait(), asyncio.create_task(fail()))
    assert raised.value is error


async def test_successful_task_without_event_is_a_failed_expectation():
    async def complete():
        return None

    async with asyncio.timeout(1):
        with pytest.raises(AssertionError):
            await await_event_or_task(asyncio.Event().wait(), asyncio.create_task(complete()))


async def test_event_does_not_cancel_its_still_running_producer():
    arrived, release = asyncio.Event(), asyncio.Event()
    arrived.set()
    producer = asyncio.create_task(release.wait())
    try:
        assert await await_event_or_task(arrived.wait(), producer) is True
        assert not producer.done()
    finally:
        release.set()
        await producer


# --- test_team_context.py ---

def test_importing_order_with_empty_home_reads_no_config_and_opens_no_store(tmp_path):
    environment = {key: value for key, value in os.environ.items()
                   if not key.startswith(('AGENT_COMMS_', 'PI_COMMS_', 'PI_NATIVE_'))}
    environment['HOME'] = str(tmp_path)
    result = subprocess.run([sys.executable, '-B', '-c', '''
import os
import sys
from pathlib import Path

def no_runtime_files(event, arguments):
    if event == 'sqlite3.connect' and arguments[0] != ':memory:':
        raise AssertionError('import opened a database')
    if event in {'open', 'os.listdir', 'os.scandir'}:
        path = arguments[0]
        if isinstance(path, (str, bytes)) and Path(os.fsdecode(path)).is_relative_to(Path.home()):
            raise AssertionError('import opened a runtime file or read configuration')

sys.addaudithook(no_runtime_files)
import agent_comms.team.order
'''], env=environment, capture_output=True, text=True, timeout=20)
    assert result.returncode == 0, result.stderr
    assert not tuple(tmp_path.iterdir())


# --- test_thread_watch.py ---

async def test_watch_emits_startup_unread_then_arrival_and_leaves_untaken_unread(wired):
    first = wired.messaging.send("PR111", "fixer", "already unread").message

    async with aclosing(wired.watch("fixer")) as watcher:
        initial = await asyncio.wait_for(anext(watcher), timeout=3)
        assert initial.message_id == first.message_id

        # The consumer awaits one arrival, without polling the inbox or wire.
        arrival = asyncio.create_task(anext(watcher))
        try:
            second = wired.messaging.send("PR111", "fixer", "new arrival").message
            emitted = await asyncio.wait_for(arrival, timeout=3)
            assert emitted.message_id == second.message_id
        finally:
            if not arrival.done():
                arrival.cancel()
                await asyncio.gather(arrival, return_exceptions=True)

        third = wired.messaging.send("PR111", "fixer", "not taken").message
        # Closing here never advances the iterator to the third message.

    unread = {message.message_id for message in wired.bus.inbox("fixer").page.messages}
    # Watching records nothing: what it emitted stays as unread as what it never reached.
    assert {first.message_id, third.message_id} <= unread


# --- test_wire_lock_scopes.py ---

SOURCE_ROOT = Path("src/agent_comms")


def _called_name(expression: ast.expr) -> str:
    if not isinstance(expression, ast.Call):
        return ""
    function = expression.func
    if isinstance(function, ast.Name):
        return function.id
    if isinstance(function, ast.Attribute):
        return function.attr
    return ""


def _wire_scopes(tree: ast.AST):
    for node in ast.walk(tree):
        if not isinstance(node, (ast.With, ast.AsyncWith)):
            continue
        if any(_called_name(item.context_expr) == "_async_store_lock"
               for item in node.items):
            yield node


def _await_lines(statements: list[ast.stmt]) -> tuple[int, ...]:
    return tuple(
        child.lineno
        for statement in statements
        for child in ast.walk(statement)
        if isinstance(child, ast.Await)
    )


def _violations(sources: dict[str, str]):
    trees = {
        filename: ast.parse(source, filename=filename)
        for filename, source in sources.items()
    }
    functions = tuple(
        function
        for tree in trees.values()
        for function in ast.walk(tree)
        if isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef))
    )
    yielding_lock_managers = {
        function.name
        for function in functions
        if any(any(isinstance(child, (ast.Yield, ast.YieldFrom))
                    for child in ast.walk(scope))
               for scope in _wire_scopes(function))
    }
    while True:
        inherited = {
            function.name
            for function in functions
            if any(
                isinstance(scope, ast.AsyncWith)
                and any(_called_name(item.context_expr) in yielding_lock_managers
                        for item in scope.items)
                and any(isinstance(child, (ast.Yield, ast.YieldFrom))
                        for child in ast.walk(scope))
                for scope in ast.walk(function)
            )
        }
        if inherited <= yielding_lock_managers:
            break
        yielding_lock_managers.update(inherited)
    violations = []
    for filename, tree in trees.items():
        for scope in _wire_scopes(tree):
            if awaits := _await_lines(scope.body):
                violations.append((filename, scope.lineno, awaits))
        for scope in ast.walk(tree):
            if not isinstance(scope, ast.AsyncWith):
                continue
            if not any(_called_name(item.context_expr) in yielding_lock_managers
                       for item in scope.items):
                continue
            if awaits := _await_lines(scope.body):
                violations.append((filename, scope.lineno, awaits))
    return violations


def test_no_wire_lock_scope_or_yielded_caller_contains_await():
    sources = {
        str(path): path.read_text()
        for path in SOURCE_ROOT.rglob("*.py")
    }
    assert sources
    assert not _violations(sources)


def test_yielded_lock_managers_are_derived_from_declarations():
    sources = {
        "manager.py": """
async def borrowed():
    async with _async_store_lock(path):
        yield
""",
        "wrapper.py": """
async def relayed():
    async with borrowed():
        yield
""",
        "caller.py": """
async def use():
    async with relayed():
        await suspended()
""",
    }
    assert _violations(sources) == [("caller.py", 3, (4,))]


def _calls(node: ast.AST, names: set[str]) -> tuple[int, ...]:
    return tuple(
        call.lineno
        for call in ast.walk(node)
        if isinstance(call, ast.Call) and _called_name(call) in names
    )


def _yields(function: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    return any(isinstance(node, (ast.Yield, ast.YieldFrom)) for node in ast.walk(function))


def _acquires_flock(function: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    for call in ast.walk(function):
        if not isinstance(call, ast.Call) or _called_name(call) != "flock":
            continue
        flags = (node for argument in call.args[1:] for node in ast.walk(argument))
        if not any(isinstance(node, ast.Attribute) and node.attr == "LOCK_UN" for node in flags):
            return True
    return False


def _starts_write_transaction(function: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    for call in ast.walk(function):
        if (
            isinstance(call, ast.Call)
            and isinstance(call.func, ast.Attribute)
            and call.func.attr == "execute"
            and call.args
            and isinstance(call.args[0], ast.Constant)
            and call.args[0].value in {"BEGIN IMMEDIATE", "BEGIN EXCLUSIVE"}
        ):
            return True
    return False


def _borrowed_contexts(function: ast.FunctionDef | ast.AsyncFunctionDef):
    for node in ast.walk(function):
        if isinstance(node, (ast.With, ast.AsyncWith)):
            yield from (item.context_expr for item in node.items)
        elif isinstance(node, ast.Call) and _called_name(node) == "enter_context" and node.args:
            yield node.args[0]


def _yielding_wrappers(
    functions: tuple[ast.FunctionDef | ast.AsyncFunctionDef, ...], managers: set[str]
) -> set[str]:
    return {
        function.name
        for function in functions
        if _yields(function)
        and any(_calls(context, managers) for context in _borrowed_contexts(function))
    }


def _derived_managers(
    functions: tuple[ast.FunctionDef | ast.AsyncFunctionDef, ...], direct: set[str]
) -> set[str]:
    managers = set(direct)
    while True:
        inherited = _yielding_wrappers(functions, managers)
        if inherited <= managers:
            return managers
        managers.update(inherited)


def _file_lock_managers(
    functions: tuple[ast.FunctionDef | ast.AsyncFunctionDef, ...],
) -> set[str]:
    physical = {function.name for function in functions if _acquires_flock(function)}
    direct = {
        function.name
        for function in functions
        if _yields(function)
        and (_acquires_flock(function) or any(_calls(function, physical)))
    }
    return _derived_managers(functions, direct)


def _write_transaction_managers(
    functions: tuple[ast.FunctionDef | ast.AsyncFunctionDef, ...],
) -> set[str]:
    direct = {
        function.name
        for function in functions
        if _yields(function) and _starts_write_transaction(function)
    }
    return _derived_managers(functions, direct)


def _exit_stack_name(item: ast.withitem) -> str | None:
    if _called_name(item.context_expr) != "ExitStack" or not isinstance(item.optional_vars, ast.Name):
        return None
    return item.optional_vars.id


def _entered_context(call: ast.Call, stack_name: str) -> ast.expr | None:
    function = call.func
    if (
        not isinstance(function, ast.Attribute)
        or function.attr != "enter_context"
        or not isinstance(function.value, ast.Name)
        or function.value.id != stack_name
        or not call.args
    ):
        return None
    return call.args[0]


def _sql_file_lock_violations(sources: dict[str, str]):
    trees = {
        filename: ast.parse(source, filename=filename)
        for filename, source in sources.items()
    }
    functions = tuple(
        function
        for tree in trees.values()
        for function in ast.walk(tree)
        if isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef))
    )
    file_locks = _file_lock_managers(functions)
    transactions = _write_transaction_managers(functions)
    violations: dict[tuple[str, int], set[int]] = {}

    def record(filename: str, transaction_line: int, lock_lines: tuple[int, ...]) -> None:
        if lock_lines:
            violations.setdefault((filename, transaction_line), set()).update(lock_lines)

    for filename, tree in trees.items():
        for scope in ast.walk(tree):
            if not isinstance(scope, (ast.With, ast.AsyncWith)):
                continue
            for index, item in enumerate(scope.items):
                transaction_lines = _calls(item.context_expr, transactions)
                if not transaction_lines:
                    continue
                later = tuple(other.context_expr for other in scope.items[index + 1:]) + tuple(scope.body)
                lock_lines = tuple(
                    line for node in later for line in _calls(node, file_locks)
                )
                for transaction_line in transaction_lines:
                    record(filename, transaction_line, lock_lines)

            for item in scope.items:
                stack_name = _exit_stack_name(item)
                if stack_name is None:
                    continue
                active_transactions: list[int] = []
                calls = sorted(
                    (call for statement in scope.body for call in ast.walk(statement)
                     if isinstance(call, ast.Call)),
                    key=lambda call: (call.lineno, call.col_offset),
                )
                for call in calls:
                    entered = _entered_context(call, stack_name)
                    if entered is None:
                        continue
                    lock_lines = _calls(entered, file_locks)
                    for transaction_line in active_transactions:
                        record(filename, transaction_line, lock_lines)
                    active_transactions.extend(_calls(entered, transactions))

    return [
        (filename, transaction_line, tuple(sorted(lock_lines)))
        for (filename, transaction_line), lock_lines in sorted(violations.items())
    ]


def test_no_file_lock_is_acquired_inside_a_write_transaction():
    sources = {
        str(path): path.read_text()
        for path in SOURCE_ROOT.rglob("*.py")
    }
    assert sources
    assert not _sql_file_lock_violations(sources)


def test_sql_file_lock_gate_derives_context_managers_from_declarations():
    sources = {
        "manager.py": """def physical_lock():
    fcntl.flock(fd, fcntl.LOCK_EX)
    yield

def relayed_lock():
    with physical_lock():
        yield
""",
        "transaction.py": """def transaction():
    db.execute(\"BEGIN IMMEDIATE\")
    yield db
""",
        "nested.py": """def use():
    with transaction():
        with relayed_lock():
            pass
""",
        "exit_stack.py": """def use():
    with ExitStack() as ownership:
        ownership.enter_context(transaction())
        ownership.enter_context(relayed_lock())
""",
    }
    assert _sql_file_lock_violations(sources) == [
        ("exit_stack.py", 3, (4,)),
        ("nested.py", 2, (3,)),
    ]


