"""Run a picked harness with the variables its picker had, read from a file.

tmux gives a new session its server's environment, so the picker's values must reach the
session some other way, and never as command arguments: a tmux client's arguments, and a
server's for its whole life, are readable by every user. The picker writes the declared
variables to a file only it can read; this reads it, deletes it, and execs the harness.
"""

import json
import os
import sys


def main() -> None:
    path, *command = sys.argv[1:]
    with open(path) as declared:
        variables: dict[str, str | None] = json.load(declared)
    os.unlink(path)
    environment = {**os.environ, **{name: value for name, value in variables.items() if value is not None}}
    for name in (name for name, value in variables.items() if value is None):
        environment.pop(name, None)
    os.execvpe(command[0], command, environment)


if __name__ == "__main__":
    main()
