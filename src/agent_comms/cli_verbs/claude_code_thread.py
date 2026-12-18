"""Move a thread onto Claude Code: its bus transcript becomes a Claude Code session in its
worktree, and the thread becomes a CLI inbox a Claude Code bridge binds, keeping its name, goal,
orders and inbox."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Annotated

from agent_comms.cli_support.command_mixins import ConversationLimitsCliCommand
from agent_comms.cli_support.command_mixins import NamedThreadCliCommand
from agent_comms.cli_verbs.cli_result import CliResult
from agent_comms.cli_verbs.cli_verb import CliBus
from agent_comms.execution.claude_session_file import ClaudeSessionFile
from agent_comms.installer.harness_install import Harness
from agent_comms.nominal.field_codec import Argument
from agent_comms.execution.thread_history_import import bus_transcript_import_snapshot



@dataclass(frozen=True, kw_only=True)
class ClaudeCodeThreadMoved(CliResult):
    thread: str
    session_id: str
    session_file: str
    messages_imported: int
    resume: str
    connect: str


@dataclass(frozen=True, kw_only=True)
class ClaudeCodeThreadCliCommand(
    NamedThreadCliCommand, ConversationLimitsCliCommand, declared_name="claude-code-thread",
):
    help = ("Move a thread onto Claude Code: write its bus transcript as a Claude Code session in "
            "its worktree and make it a CLI inbox, keeping its name, goal, orders and inbox")
    harness: Annotated[
        type[Harness],
        Argument(flags=("--harness",), options={"help": "The harness that ran the thread"}),
    ]

    def apply(self, ctx: CliBus) -> ClaudeCodeThreadMoved:
        thread = ctx.registry.require(self.name)
        worktree = Path(thread.worktree)
        snapshot = bus_transcript_import_snapshot(ctx.transcripts, self.name, 
            self.harness, worktree, self.limits)
        session = ClaudeSessionFile.fresh(worktree)
        written = snapshot.claude_code_session(session)
        thread.apply_cli_inbox(ctx.threads)
        return ClaudeCodeThreadMoved(
            thread=self.name, session_id=session.session_id, session_file=str(written),
            messages_imported=snapshot.imported_messages,
            resume=f"cd {worktree} && claude-comms --resume {session.session_id}",
            connect=(f"agent-comms-claude-bridge connect --bus-thread {self.name} "
                     f"--session {session.session_id}"),
        )
