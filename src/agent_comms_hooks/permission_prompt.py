"""Claude Code's permission prompts and AskUserQuestion, put to the person on the bus.

Claude Code runs this hook only when it would show a prompt, so a call that asks nothing is
never slowed. The terminal prompt stays up while the hook waits: whichever answer comes first
decides, and a hook that answers nothing (a timeout, a withdrawal, a session with no bus)
leaves the decision to the terminal.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from typing import ClassVar

from agent_comms_hooks import SessionFailure
from agent_comms_hooks.watch import SessionHookProgram


class PermissionPrompt(SessionHookProgram):
    events = ("PermissionRequest",)
    reply_wait: ClassVar[float] = 600
    """Claude Code's bound on this hook, and so how long it waits for the resident session.
    The person's own time is the question's, which Core ends well before this."""

    @classmethod
    def hook(cls, command: str) -> dict[str, object]:
        return {**super().hook(command), "timeout": int(cls.reply_wait)}

    headless_entrypoint: ClassVar[str] = "sdk"
    """Claude Code's `CLAUDE_CODE_ENTRYPOINT` prefix for -p and SDK sessions."""

    @classmethod
    def main(cls) -> None:
        """A headless session shows no prompt and would block for the person's whole time:
        it never asks."""
        if not os.environ.get("CLAUDE_CODE_ENTRYPOINT", "").startswith(cls.headless_entrypoint):
            super().main()

    @classmethod
    def absent(cls, record: Mapping[str, object], error: SessionFailure) -> None:
        """With its bridge down nobody can put the question to the person: the terminal decides."""
