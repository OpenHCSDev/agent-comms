"""Run a picked harness with the variables its picker had, read from a file. It runs as a
script (`python -I session_environment.py`), so it needs nothing from the pane's environment.

tmux gives a new session its server's environment, so the picker's values must reach the
session some other way, and never as command arguments: a tmux client's arguments, and a
server's for its whole life, are readable by every user. The picker writes the declared
variables to a file only it can read; this reads it, deletes it, and execs the harness with
those and tmux's own pane variables, and nothing the tmux server happens to carry.
"""

import json
import os
import sys

# What tmux itself sets in a pane: the terminal it emulates and the pane's own address.
TMUX_VARIABLES = ("TERM", "COLORTERM", "TERM_PROGRAM", "TERM_PROGRAM_VERSION", "TMUX", "TMUX_PANE")


def main() -> None:
    path, *command = sys.argv[1:]
    with open(path) as declared:
        variables: dict[str, str] = json.load(declared)
    os.unlink(path)
    environment = {
        **{name: os.environ[name] for name in TMUX_VARIABLES if name in os.environ},
        **variables,
    }
    os.execvpe(command[0], command, environment)


if __name__ == "__main__":
    main()
