"""Claude Code system-record subtype events."""

from __future__ import annotations

import logging

from pydantic import Field

from agent_comms.cli_bridges.claude_session_state import ClaudeSession, TimedRecord
from agent_comms.cli_bridges.cli_protocol import BeginsHistory, TaggedWire, WireHeader
from agent_comms.cli_bridges.runtime_updates import AllTurnsEnded, RuntimeUpdate
from agent_comms.transcript.transcript_events import NoticeTranscript


class SubtypeHeader(WireHeader):
    type: str = Field(alias='subtype')


class SystemEvent(TaggedWire, affix=""):
    header = SubtypeHeader

    @classmethod
    def undeclared_tag(cls, tag: str) -> str:
        """Claude Code extends this family without telling us, so a subtype this build does
        not declare reads as the unmodelled notice rather than refusing the record."""
        logging.info('Claude Code wrote system subtype %r, which this build does not model', tag)
        return UnmodelledSystemEvent.tag()

    def ends_turn(self) -> bool:
        return False

    def updates(self, session: ClaudeSession) -> tuple[RuntimeUpdate, ...]:
        return ()

    def begins_history(self) -> bool:
        return False

    def compacted_at(self) -> tuple[float, ...]:
        return ()


class BridgeStatus(SystemEvent, declared_name='bridge_status'):
    """The remote-control banner and link, not a conversation or turn update."""

    content: str
    url: str


class TurnDuration(SystemEvent, declared_name='turn_duration'):

    def ends_turn(self) -> bool:
        return True

    def updates(self, session: ClaudeSession) -> tuple[RuntimeUpdate, ...]:
        return session.retired(AllTurnsEnded())


class CompactBoundary(BeginsHistory, SystemEvent, TimedRecord, declared_name='compact_boundary'):
    """Claude compacts inside a turn or between two, so the boundary opens the turn its notice
    belongs to, exactly as a prompt does; the summary record after it joins that turn."""

    def updates(self, session: ClaudeSession) -> tuple[RuntimeUpdate, ...]:
        session.open_turn(self)
        return session.finished(self.uuid, (NoticeTranscript('Context compacted', timestamp=self.timestamp, position=self.position),))

    def compacted_at(self) -> tuple[float, ...]:
        return (self.timestamp,)


class StopHookSummary(SystemEvent, declared_name='stop_hook_summary'):
    """A cloud session writes no turn_duration (0 against 17 of these in claude-remote-d), so this
    is the only end of its turn. A hook with output usually continues the turn: in one local
    session, 73 of 121 such summaries were followed by more of the assistant, and 2 of 109 without
    output were."""

    has_output: bool = Field(default=True, alias='hasOutput')

    def ends_turn(self) -> bool:
        return not self.has_output

    def updates(self, session: ClaudeSession) -> tuple[RuntimeUpdate, ...]:
        return session.retired(AllTurnsEnded()) if self.ends_turn() else ()


class Informational(SystemEvent, declared_name='informational'):
    pass


class ScheduledTaskFire(SystemEvent, declared_name='scheduled_task_fire'):
    pass


class LocalCommand(SystemEvent, declared_name='local_command'):
    pass


class AwaySummary(SystemEvent, declared_name='away_summary'):
    pass


class AgentsKilled(SystemEvent, declared_name='agents_killed'):
    pass


class ModelRefusalNoFallback(SystemEvent, declared_name='model_refusal_no_fallback'):
    pass


class ModelRefusalFallback(SystemEvent, declared_name='model_refusal_fallback'):
    """Claude Code's notice that a model's safeguards refused a request and it is retrying on
    the fallback model. It delivers nothing and ends no turn; undeclared, its first record
    stopped claude-laptop's bridge on 2026-11-08, and every restart died on the same line."""


class ApiError(SystemEvent, declared_name='api_error'):
    """Claude Code's notice that it is retrying a failed API request (a 529 overload, say). It
    delivers nothing and ends no turn; undeclared, its first record stopped claude-b-ui's watch
    on 2026-11-06 at 19:53Z."""


class UnmodelledSystemEvent(SystemEvent, declared_name='unmodelled'):
    """A notice from a newer Claude Code than this build models.

    Claude Code owns this vocabulary and adds to it whenever it likes, and twice in two days
    an undeclared subtype took a whole session's delivery down rather than costing one unread
    notice: api_error stopped claude-b-ui's watch on 2026-11-06, and model_refusal_fallback
    stopped this bridge on 2026-11-08 on every single reconnect. A notice nobody acts on must
    not be able to do that, so SystemEvent answers TaggedWire.undeclared_tag with this member.

    It inherits every default: delivers nothing, ends no turn, begins no history. A subtype we
    do want behaviour from is still declared on its own, and until someone declares it this
    one keeps the session alive instead of waiting for a release.
    """
