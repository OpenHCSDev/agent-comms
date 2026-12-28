"""Completed tool calls are judged and reminded by the resident session owner."""

from agent_comms_hooks import GateHooks
from agent_comms_hooks.watch import SessionHookProgram


class ReminderProgram(SessionHookProgram):
    events = ("PostToolUse",)
    family = GateHooks


if __name__ == "__main__":
    ReminderProgram.main()
