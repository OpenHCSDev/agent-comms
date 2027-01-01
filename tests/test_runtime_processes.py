"""A fake runtimes tree with real applications; observations never signal them."""

import os
import subprocess
import sys
from contextlib import ExitStack
from pathlib import Path

from python_introspect.nominal.field_codec import FieldCodec

from agent_comms.execution.child_process import SpawnedProcess
from agent_comms.execution.launch_runtime import LaunchRuntime
from agent_comms.execution.process_platform import (
    ProcessIdentity,
    ProcessPlatform,
)
from agent_comms.execution.runtime_processes import (
    RuntimeProcesses,
    RuntimeProcessOutcome,
    UnreadableRuntimeProcess,
    UnretiredRuntimeProcess,
)
from agent_comms.installer.native_build_inputs import DetachedChildStdio


def stop(child):
    if child.poll() is None:
        child.terminate()
    child.wait(timeout=10)


def test_runtime_process_family(tmp_path, monkeypatch):
    runtimes = tmp_path / "runtimes"
    old, target = (LaunchRuntime(runtimes / name / "bin/python") for name in ("old", "target"))
    for runtime in (old, target):
        runtime.interpreter.parent.mkdir(parents=True)
        runtime.interpreter.symlink_to(sys.executable)
        configuration = Path(sys.prefix) / "pyvenv.cfg"
        if configuration.is_file():
            (runtime.prefix / "pyvenv.cfg").symlink_to(configuration)
            (runtime.prefix / "lib").symlink_to(Path(sys.prefix) / "lib", target_is_directory=True)
    with ExitStack() as cleanup:
        children = []
        for runtime in (old, target):
            child = SpawnedProcess.launch((
                str(runtime.interpreter), str(Path(__file__).with_name("runtime_process_sleeper.py")),
            )).process
            cleanup.callback(stop, child)
            children.append(child)
        assert not RuntimeProcesses.observe(target).outcomes
        # Its old-runtime parent is ours; sibling old-runtime applications are not.
        with SpawnedProcess.launch(
            (str(old.interpreter), str(Path(__file__).with_name("runtime_process_parent.py")),
             str(target.interpreter)),
            stdio=DetachedChildStdio(stdout=subprocess.PIPE, stderr=subprocess.PIPE),
            env=LaunchRuntime.running().child_environment(os.environ),
        ).process as observer_parent:
            observed, errors = observer_parent.communicate(timeout=30)
            assert observer_parent.returncode == 0, errors.decode(errors="replace")
        snapshot = FieldCodec.decode(RuntimeProcesses, FieldCodec.parse(observed.decode()))
        (outcome,) = snapshot.outcomes
        assert isinstance(outcome, UnretiredRuntimeProcess)
        assert outcome.process.pid != observer_parent.pid
        assert outcome.process == ProcessIdentity.capture(children[0].pid)
        assert outcome.process.prefix == old.prefix
        assert outcome.process.application.process == ProcessIdentity.capture(os.getpid())
        assert outcome.process.application.name == ProcessPlatform.current().process_name(os.getpid())
        # Resolving the interpreter would collapse both runtimes onto the shared Python.
        assert old.interpreter.resolve() == target.interpreter.resolve()
        assert str(children[0].pid) in outcome.line()
        assert outcome.process.application.describe() in outcome.line()
        # Neither discovery nor rendering gains the right to terminate an application.
        assert all(child.poll() is None for child in children)
        decoded = FieldCodec.decode(RuntimeProcesses, FieldCodec.encode(snapshot))
        assert decoded == snapshot
        assert decoded.lines() == (outcome.line(),)
        assert FieldCodec.decode(RuntimeProcessOutcome, FieldCodec.encode(outcome)) == outcome
        stop(children[0])  # Only its actual launcher closes this child.
        assert not RuntimeProcesses.observe(target).outcomes
        assert children[1].poll() is None

    # A named process whose command line cannot be read is not silently discarded.
    proc = tmp_path / "proc"
    entry = proc / str(os.getpid())
    entry.mkdir(parents=True)

    def denied_arguments(platform, process):
        raise PermissionError("process command line denied")

    with monkeypatch.context() as denied:
        denied.setattr(type(ProcessPlatform.current()), "arguments", denied_arguments)
        (unknown,) = RuntimeProcesses.observe(target, proc).outcomes
    assert isinstance(unknown, UnreadableRuntimeProcess)
    assert unknown.pid == os.getpid()
    assert str(unknown.pid) in unknown.line()
    assert unknown.reason
    assert FieldCodec.decode(RuntimeProcessOutcome, FieldCodec.encode(unknown)) == unknown
