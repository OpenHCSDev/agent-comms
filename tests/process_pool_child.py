"""A real pool parent with an owned, TERM-defiant interpreter tree."""
import os
import sys
from pathlib import Path

from agent_comms.execution.child_process import ForkedProcessPool, SpawnedProcess
from agent_comms.execution.process_identity import ProcessName
from process_tree_fixture import TREE

if __name__ == "__main__":
    with ForkedProcessPool(2, ProcessName("ac-test-pool")) as pool:
        pool.submit(SpawnedProcess.run, (sys.executable, "-c", TREE, sys.argv[1]),
                    timeout=60, cwd=Path.cwd(), env=dict(os.environ)).result()
