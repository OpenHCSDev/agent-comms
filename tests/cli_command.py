"""The command lines run in this process: their real parsers, dispatch and exit codes, without
an interpreter's start and Core's imports for every invocation.

A test about the process itself (its identity, signals, environment read at import, or two
holders racing for one lock) launches the real command instead.
"""

import subprocess
import sys
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from unittest.mock import patch

from agent_comms import cli
from agent_comms.team import cli as team_cli


def core(*argv: str) -> subprocess.CompletedProcess[str]:
    """``agent-comms ARGV``."""
    output, error = StringIO(), StringIO()
    with redirect_stdout(output), redirect_stderr(error):
        code = cli.main(['--json', *argv])
    return subprocess.CompletedProcess(argv, code, output.getvalue(), error.getvalue())


def core_process(*argv: str) -> subprocess.CompletedProcess[str]:
    """Run the real Core process when testing launch-environment independence."""
    return subprocess.run(
        (sys.executable, '-m', cli.__name__, '--json', *argv),
        capture_output=True, text=True, timeout=60,
    )


def team(*argv: str) -> subprocess.CompletedProcess[str]:
    """``agent-comms-team ARGV``, which reads its arguments from sys.argv."""
    argv = ('agent-comms-team', *argv)
    output, error = StringIO(), StringIO()
    code = 0
    with patch.object(sys, 'argv', list(argv)), redirect_stdout(output), redirect_stderr(error):
        try:
            team_cli.main()
        except SystemExit as exited:
            # CPython prints a non-integer SystemExit value and returns 1.
            if isinstance(exited.code, str):
                print(exited.code, file=error)
                code = 1
            else:
                code = exited.code or 0
    return subprocess.CompletedProcess(argv, code, output.getvalue(), error.getvalue())
