"""Process entrypoint for the idle-owner restart queue watcher.

Kept separate from ``restart_queue`` so ``python -m`` never loads that module as
``__main__`` and double-registers its ``DeclaredFamily`` and ``TypedTable`` types.
"""

from agent_comms.execution.restart_queue import main

if __name__ == "__main__":
    main()
