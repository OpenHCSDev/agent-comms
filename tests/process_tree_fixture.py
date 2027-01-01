"""A real child and TERM-defiant grandchild, shared by process lifetime checks."""
from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from pathlib import Path

from python_introspect.nominal.field_codec import FieldCodec

from agent_comms.execution.process_platform import ProcessIdentity

TREE = """import subprocess,sys,os,time,json
from pathlib import Path
from agent_comms.execution.child_process import ProcessIdentity
from python_introspect.nominal.field_codec import FieldCodec
grandchild = ('import signal,time,sys; '
              'stop = signal.SIGBREAK if sys.platform=="win32" else signal.SIGTERM; '
              'signal.signal(stop, signal.SIG_IGN); print("ready",flush=True); time.sleep(60)')
child=subprocess.Popen([sys.executable,'-c',grandchild],stdout=subprocess.PIPE)
assert child.stdout.readline()==b'ready\\n'
identities=[FieldCodec.encode(ProcessIdentity.capture(p)) for p in (os.getpid(),child.pid)]
Path(sys.argv[1]).write_text(json.dumps(identities))
print('tree ready',flush=True)
time.sleep(60)
"""


def identities(path: Path) -> tuple[ProcessIdentity, ...]:
    return tuple(FieldCodec.decode(ProcessIdentity, row) for row in json.loads(path.read_text()))


async def ready(path: Path, alive: Callable[[], bool]) -> None:
    """Until the tree announces itself at the path, failing the moment its writer exits;
    pytest-timeout owns the budget."""
    while not path.exists():
        assert alive(), f"the writer of {path.name} exited before announcing"
        await asyncio.sleep(0.01)
