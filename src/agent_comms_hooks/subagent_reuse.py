"""Claude Code's Agent tool asks the resident session first: a subagent it can resume goes first."""

from agent_comms_hooks import ClaudeToolHookProgram, PermissionHookProgram
from agent_comms_hooks.watch import SessionHookProgram


class SubagentReuseGuard(SessionHookProgram, ClaudeToolHookProgram, PermissionHookProgram):
    """Refuses a new subagent while one of the same type sits idle and resumable."""

    events = ("PreToolUse",)
    tool = "Agent"


if __name__ == "__main__":
    SubagentReuseGuard.main()
