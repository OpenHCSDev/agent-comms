from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable, Iterable
from contextlib import ExitStack
from dataclasses import dataclass, replace
from functools import partial

from metaclass_registry.mro_dispatch import MroDispatch, handles

from agent_comms.execution import agent_events as events
from agent_comms.comms import Comms
from agent_comms.coordination.database import CoordinationStore
from agent_comms.coordination.tables.harness_deliveries import HarnessDelivery
from agent_comms.coordination.work import CoordinationWork
from agent_comms.execution.acp_extension import LiveQueueScope, TranscriptChangedUpdate
from agent_comms.execution.acp_failure import NativeTurnOutcome
from agent_comms.execution.agent_event_updates import RoutedTurnEventConsumer, TurnEventConsumer
from agent_comms.execution.agent_events import ProviderUsage, ToolEnd
from agent_comms.execution.diagnostics import record_terminal_failure
from agent_comms.execution.native_turn_context import ContextObserved
from agent_comms.execution.publication_measurements import PublicationMeasurements
from agent_comms.execution.request_diagnostics import record_request_progress
from agent_comms.execution.runtime_observations import AgentEventConsumer
from agent_comms.execution.runtime_observations import AgentInfo
from agent_comms.execution.selected.triage import SelectedTriage
from agent_comms.execution.reported_turn import ReportedTurn
from agent_comms.execution.transcript_sources import TranscriptCursor
from agent_comms.execution.turn_failure import ModelRequestFailed, NoTurnFailure, TurnFailure
from agent_comms.execution.turn_input_source import OriginalTurnInput
from agent_comms.execution.turn_lease import TurnLeaseFence, TurnState
from agent_comms.execution.turn_phase import NativePhaseChanged, PublishingPhase
from agent_comms.execution.turn_terminal import TurnTerminal
from agent_comms.messaging.channel_targets import CommandTarget
from agent_comms.messaging.message_reference import MessageReference
from agent_comms.messaging.messages import AlertKind, ConversationRole, Message, NoticeRole
from agent_comms.messaging.routing import Routing, TurnRouting
from agent_comms.messaging.send_result import SendResult
from agent_comms.nominal.field_codec import AcpSessionId
from agent_comms.registry.thread_identity import ClaimedIdentity
from agent_comms.registry.threads import Thread
from agent_comms.transcript.transcript_updates import TurnTranscriptUpdate


class ProgressTurn(ABC):
    terminal: TurnTerminal
    routing: TurnRouting
    resumed_routing: Routing
    original: OriginalTurnInput
    checkpoint: TranscriptCursor

    @property
    @abstractmethod
    def thread(self) -> Thread: ...

    @property
    @abstractmethod
    def turn_lease(self) -> TurnLeaseFence: ...

    @property
    @abstractmethod
    def reply_targets(self) -> tuple[str, ...]: ...

    @abstractmethod
    async def attach_native_session(self, session_file: str) -> None: ...


class ProgressGoalAccount(ABC):
    __slots__ = ()

    @abstractmethod
    def provider_usage(self, event: ProviderUsage) -> None: ...

    @abstractmethod
    def tool_ended(self, event: ToolEnd) -> None: ...


@dataclass(kw_only=True)
class TurnEventPublication(MroDispatch):
    sync_goal_execution: Callable[[AcpSessionId], Awaitable[None]]
    session_id: AcpSessionId
    @handles(events.InputStarted, events.Done)
    async def sync_goals(self, event: events.InputStarted) -> None:
        await self.sync_goal_execution(self.session_id)




class TurnProgress(AgentEventConsumer[Comms]):
    def __init__(
        self,
        *,
        comms: Comms,
        sessions,
        inputs,
        effects,
        runtime,
        session_id: AcpSessionId,
        turn: ProgressTurn,
        finish_event,
        goals: ProgressGoalAccount,
        sync_goals: Callable[[AcpSessionId], Awaitable[None]],
    ):
        self._comms = comms
        self.sessions, self.inputs, self.effects = sessions, inputs, effects
        self.runtime = runtime
        self.session_id, self.turn = session_id, turn
        self.finish_event, self.goals = finish_event, goals
        self.reply_parts: list[str] = []
        self.delivered_origins: dict[int, Message] = {
            origin.seq: origin for origin in self.origins if origin.seq > 0
        }
        self.terminal_error: events.Error | None = None
        self.terminal_failure: TurnFailure = NoTurnFailure()
        self.publication_measurements = PublicationMeasurements()
        route = self.routing.reply
        self.consumer = (
            RoutedTurnEventConsumer(effects, session_id, runtime, self.turn_lease.turn_id, route)
            if route else TurnEventConsumer(effects, session_id, runtime, self.turn_lease.turn_id)
        )
        self.publication = TurnEventPublication(
            sync_goal_execution=sync_goals,
            session_id=session_id,
        )
        self.transcript_sink = self.thread.backend.turn_transcript_sink(
            self.comms.root,
            self.thread.incarnation,
            self.turn_lease.turn_id,
            tuple(dict.fromkeys((
                *self.turn.resumed_routing.requests,
                *(origin.reference for origin in self.origins if origin.seq > 0),
            ))),
        )

    @property
    def thread(self):
        return self.turn.thread

    @property
    def turn_lease(self):
        return self.turn.turn_lease

    @property
    def routing(self):
        return self.turn.routing

    @property
    def original(self):
        return self.turn.original

    @property
    def checkpoint(self):
        return self.turn.checkpoint

    @property
    def origins(self):
        return self.original.origins

    @property
    def _live_reply_origins(self) -> tuple[Message, ...]:
        """Initial turn origins plus steered origins whose policy claims a live reply route."""
        return (
            *self.origins,
            *(
                origin
                for origin in self.delivered_origins.values()
                if origin.sender != self.thread_name
                and origin.role.response_policy(origin).claims_live_reply_target_for(
                    origin, self.thread_name
                )
            ),
        )

    @property
    def active_reply_targets(self) -> tuple[str, ...]:
        """Initial turn reply targets plus directly addressed human messages steered into this turn."""
        return tuple(dict.fromkeys((
            *self.turn.reply_targets,
            *(origin.exact_reply_target for origin in self._live_reply_origins),
        )))

    @property
    def progress_reply_targets(self) -> tuple[str, ...]:
        """Reply targets whose sender role hears intermediate progress (humans, never agent peers)."""
        return tuple(dict.fromkeys(
            target
            for origin in self._live_reply_origins
            for target in origin.sender_role.live_reply_targets(origin)
        ))

    @handles(ContextObserved)
    async def observe_context(self, event):
        await CoordinationWork.run_worker(partial(
            self.comms.registry.observe_offered_tools,
            self.thread.incarnation, event.context.offered_tools,
        ))
        manifest = await event.record(self.comms.contexts, self.thread, self.turn_lease)
        self.runtime.agent.annotations.observe(self.session_id, manifest, event.context.values)

    @property
    def thread_name(self) -> str:
        return self.sessions.require(self.session_id)

    async def record_failure(self, failure: TurnFailure) -> events.Done:
        await self.consume(events.Done(text=failure.text, ok=False, failure=failure))
        return self.turn.terminal.require_reported()

    async def report_failure(self, error: Exception, kind: type[TurnFailure]) -> NativeTurnOutcome:
        """Attempt existing ACP error publication once without hiding the original fault."""
        return await self.turn.terminal.report_failure(self, error, kind)


    @handles(events.SteeringInterrupted)
    async def steering_interrupted(self, event: events.SteeringInterrupted) -> None:
        self.reply_parts.clear()

    @handles(events.InputRefused)
    async def input_refused(self, event: events.InputRefused) -> None:
        await event.apply_to(self.inputs, self.session_id)

    @handles(events.ProviderUsage)
    async def provider_usage(self, event: events.ProviderUsage) -> None:
        await CoordinationWork.run_worker(partial(self.goals.provider_usage, event))

    @handles(events.Thinking)
    async def thinking(self, event: events.Thinking) -> None:
        await self.transcript_sink.on_thinking(event.text or "")

    @handles(events.Chunk)
    async def chunk(self, event: events.Chunk) -> None:
        if self.active_reply_targets:
            self.reply_parts.append(event.text)
        await self.transcript_sink.on_chunk(event.text)

    @handles(events.CommittedProgress)
    async def committed_progress(self, event: events.CommittedProgress) -> None:
        await self.report_sends(await CoordinationWork.run_worker(partial(self.publish_progress, event.text)))

    async def report_sends(self, results: Iterable[SendResult]) -> None:
        for result in results:
            for text in result.notices:
                await self.consume(events.Notice(text=text))

    @staticmethod
    def _filter_publishable_targets(targets: tuple[str, ...], text: str) -> tuple[str, ...]:
        if SelectedTriage.suppresses_channel_reply(text):
            return tuple(
                kept
                for target in targets
                for kept in CommandTarget.named(target).keep_on_ignore(target)
            )
        return targets

    def _suppressed_settled_channels(self, targets: tuple[str, ...]) -> frozenset[str]:
        """Return channel targets whose turn origins were all explicitly settled not_answering."""
        by_target: dict[str, set[MessageReference]] = {}
        for target in targets:
            for channel in CommandTarget.named(target).settle_unanswered(target):
                refs = {
                    origin.reference
                    for origin in (*self.origins, *self.delivered_origins.values())
                    if origin.sender != self.thread_name and origin.exact_reply_target == channel
                }
                refs.update(self._resumed_answers_for(channel))
                if refs:
                    by_target[channel] = refs
        if not by_target:
            return frozenset()
        lookup = self.thread.incarnation.require_recorded().lookup
        keys = tuple(
            (lookup, ref)
            for ref in dict.fromkeys(ref for refs in by_target.values() for ref in refs)
        )
        with CoordinationStore.read_snapshot(CoordinationStore.path_in(self.comms.root)) as db:
            rows = HarnessDelivery.for_recipients(db, keys)
        ignored_refs = frozenset(
            ref for row in rows for ref in row.monitor.ignored_references(row.reference)
        )
        return frozenset(
            channel for channel, refs in by_target.items() if refs <= ignored_refs
        )

    def _publishable_reply_targets(self, text: str) -> tuple[str, ...]:
        if not text.strip():
            return ()
        targets = self._filter_publishable_targets(self.active_reply_targets, text)
        if not targets:
            return ()
        suppressed = self._suppressed_settled_channels(targets)
        return tuple(target for target in targets if target not in suppressed)

    def _publishable_progress_targets(self, text: str) -> tuple[str, ...]:
        if not text.strip():
            return ()
        return self._filter_publishable_targets(self.progress_reply_targets, text)

    def _is_suppressed_channel_ignore(self, text: str) -> bool:
        """True when text is a channel triage IGNORE suppressed from every active reply target."""
        return bool(
            self.active_reply_targets
            and SelectedTriage.suppresses_channel_reply(text)
            and not self._publishable_reply_targets(text)
        )

    def publish_progress(self, progress: str) -> tuple[SendResult, ...]:
        """Join the committed notice and consume its streamed text together."""
        results: tuple[SendResult, ...] = ()
        if not progress.strip() or self._is_suppressed_channel_ignore(progress):
            self.reply_parts.clear()
            self.transcript_sink.discard_reply()
            self._settle_unanswered_channel_origins()
            return ()
        if self.active_reply_targets:
            if progress and "".join(self.reply_parts) == progress:
                # Committed assistant text before tool work or steer handling. Only sender
                # roles that hear each reply (humans) receive intermediate progress; agent
                # peers receive only the turn's final answer.
                results = tuple(self.comms.messaging.send(
                    self.thread_name,
                    target,
                    progress,
                    role=CommandTarget.named(target).progress_reply_role(self),
                ) for target in self._publishable_progress_targets(progress))
                self.reply_parts.clear()
        if progress:
            self.transcript_sink.on_committed_progress(
                progress, tuple(result.message.reference for result in results)
            )
        return results

    @staticmethod
    def dm_progress_role() -> NoticeRole:
        return NoticeRole()

    @staticmethod
    def channel_progress_role() -> ConversationRole:
        return ConversationRole()

    @handles(events.Error)
    async def error(self, event: events.Error) -> object:
        # Raw terminal evidence resolves the later Done; it is not itself a
        # publishable completed outcome. It also names the failure a turn
        # ending without a result keeps, so no caller re-derives it.
        self.terminal_error = event
        self.terminal_failure = ModelRequestFailed.from_diagnostics(
            event.text, event.diagnostics)
        return self.DISCARD

    @handles(events.Done)
    async def done(self, event: events.Done) -> events.Done:
        sent = await CoordinationWork.run_worker(
            partial(self.inputs.dispositions.in_turn, self.turn_lease.turn_id))
        keys = tuple(sent.rows)
        document = await CoordinationWork.run_worker(partial(
            self.inputs.dispositions.read, (*keys, *self.original.keys),
        ))
        unknown_attempts = not document.all_started(keys)
        if event.ok is True and unknown_attempts:
            # A final assistant stop can prove the original turn,
            # not an ACKed follow-up lacking its own user start.
            event = replace(
                event,
                ok=False,
                text=("An identified follow-up input was not started; inspect local diagnostics."),
            )
        event = self.turn.terminal.reported(event)
        event = event.resolve(
            self.terminal_error, partial(self.original.failed_outcome, document=document),
        )
        # Retain the resolved outcome before transport publication. If delivery
        # throws, failure handling must not classify or resolve it a second time.
        self.turn.terminal = event
        return event

    @handles(events.InputStarted)
    async def input_started(self, event: events.InputStarted) -> None:
        captured = event.captured(self.inputs, self.session_id)
        row = await captured.started(
            self.inputs, self.session_id,
            LiveQueueScope(session_id=self.session_id, claimed_identity=ClaimedIdentity(
                self.turn_lease.identity.incarnation,
                self.turn_lease.claimed_generation,
            ), owner=self.thread.require_process()),
        )
        refs = tuple(origin.reference for origin in captured.origins if origin.seq > 0)
        for origin in captured.origins:
            if origin.seq > 0:
                self.delivered_origins[origin.seq] = origin
        if refs:
            await self.transcript_sink.on_delivered(refs)
        else:
            for display in captured.display_for(row).present():
                await self.transcript_sink.on_user_input(
                    display.spelled_by.encode(display), row.native_id,
                )
        await CoordinationWork.run_worker(partial(
            self.thread.backend.acknowledge_turn_inputs, self.comms, self.thread, captured.origins,
        ))

    async def before_native_metadata(self, event: AgentInfo) -> None:
        await event.session_file.attach(self.turn.attach_native_session)

    async def after_native_metadata(self, event: AgentInfo) -> None:
        await self.sessions.observe_native_configuration(self.session_id, self.thread_name, event)

    @handles(events.ToolStart)
    async def tool_started(self, event: events.ToolStart) -> None:
        await self.transcript_sink.on_tool_start(event)

    @handles(events.ToolEnd)
    async def tool_ended(self, event: events.ToolEnd) -> None:
        await self.transcript_sink.on_tool_end(event)
        await self.sessions.sync_identity(self.session_id)
        await CoordinationWork.run_worker(partial(self.goals.tool_ended, event))
        if event.ok is True:
            await CoordinationWork.run_worker(self._sync_published_goal_permission)

    def _sync_published_goal_permission(self) -> None:
        owner = self.comms.registry.snapshot().threads.get(self.thread_name)
        if owner is not None and owner.goal.reports_turn(ReportedTurn(self.turn_lease.turn_id)):
            self.original.goal_permission.published(owner.goal)

    async def transition(self, phase) -> None:
        states = await CoordinationWork.run_worker(partial(
            self.comms.agents.transition_turn, self.turn_lease, phase
        ))
        await self.emit_turn_effects(states)

    async def emit_turn_effects(self, states: Iterable[TurnState]) -> None:
        for state in states:
            with self.publication_measurements.measuring():
                await self.consumer.dispatch(TurnTranscriptUpdate(state=state))

    @handles(NativePhaseChanged)
    async def native_phase(self, event: NativePhaseChanged) -> None:
        states = await CoordinationWork.run_worker(partial(
            self.comms.agents.observe_native_phase, self.turn_lease, event.phase
        ))
        await self.emit_turn_effects(states)

    def record_request_progress(self, progress, native_process) -> None:
        record_request_progress(self.comms.root, self.turn_lease, progress,
                                native_process=native_process,
                                publication=self.publication_measurements)

    @handles(events.StreamSettled)
    async def stream_settled(self, event: events.StreamSettled) -> None:
        await self.transition(PublishingPhase())
        self.finish_event.set()

    async def consume(self, event: events.AgentEvent) -> None:
        publication = await self.dispatch(event)
        if publication is None:
            return
        with self.publication_measurements.measuring():
            published = await self.consumer.dispatch(publication)
        # ACP publication may replace Done with its notification acknowledgement;
        # terminal consumers retain that exact completed outcome.
        published.retain_terminal(self.turn)
        await self.publication.dispatch(published)

    def publish_success(self) -> tuple[SendResult, ...]:
        """Join each acquired original send before releasing the turn lease."""
        published: list[SendResult] = []

        def record_publication() -> None:
            published_refs = tuple(result.message.reference for result in published)
            self.transcript_sink.on_finish(published_refs)
            self.comms.transcripts.record_turn_publication(
                lease=self.turn_lease,
                checkpoint=self.checkpoint,
                routing=self.routing,
                published=published_refs,
            )

        with ExitStack() as publications:
            publications.callback(record_publication)
            if self.reply_parts:
                reply = "".join(self.reply_parts)
                targets = self._publishable_reply_targets(reply)
                if not targets:
                    self.transcript_sink.discard_reply()
                else:
                    for target in targets:
                        published.append(self.comms.messaging.send(
                            self.thread_name,
                            target,
                            reply,
                            answers=self._resumed_answers_for(target),
                        ))
        self._settle_unanswered_channel_origins()
        self.comms.agents.recover_completed_turn(self.turn_lease, self.thread.backend)
        return tuple(published)

    def _resumed_answers_for(self, target: str) -> tuple[MessageReference, ...]:
        requests = self.turn.resumed_routing.requests
        if not requests:
            return ()
        return self.comms.bus.bus.answering(
            requests, CommandTarget.named(target), self.comms.registry.snapshot()
        )

    def _settle_unanswered_channel_origins(self) -> None:
        """Settle channel messages delivered to this turn that received no reply as Not answering."""
        resumed = (
            tuple(
                record.message
                for record in self.comms.bus.bus.messages_for_references(
                    self.turn.resumed_routing.requests
                )
            )
            if self.turn.resumed_routing.requests
            else ()
        )
        origins = {origin.seq: origin for origin in (*resumed, *self.delivered_origins.values())}
        channel_origins = tuple(
            settled
            for origin in origins.values()
            if origin.sender != self.thread_name
            for settled in CommandTarget.named(origin.target).settle_unanswered(origin)
        )
        if not channel_origins:
            return
        lookup = self.thread.incarnation.require_recorded().lookup
        answered_seqs = frozenset(
            reply.original
            for reply in self.comms.bus.bus.recipient_replies(
                tuple((lookup, origin.reference) for origin in channel_origins)
            )
        )
        unanswered = tuple(
            origin for origin in channel_origins if origin.seq not in answered_seqs
        )
        if unanswered:
            self.thread.backend.ignore_turn_inputs(self.comms, self.thread, unanswered)

    def publish_checkpoint(self, terminal: events.Done) -> tuple[SendResult, ...]:
        """Close terminal publication and its original read before ACP delivery."""
        if terminal.ok:
            return self.publish_success()
        else:
            self.transcript_sink.on_abort()
            # Streamed chunks were provisional. A failed or missing terminal
            # result cannot turn them into a completed wire reply. Keep the
            # failure notice non-waking, including for human reply targets.
            notice_targets = tuple(
                dict.fromkeys(
                    (*self.active_reply_targets,)
                    + tuple(
                        origin.exact_reply_target
                        for origin in self.origins
                        if origin.sender != self.thread_name
                    )
                )
            )
            diagnostic = record_terminal_failure(
                self.comms.root,
                subject=self.turn_lease.turn_id,
                thread=self.thread_name,
                failure=terminal.turn_failure,
                measurements=terminal.diagnostic,
                sequences=(),
            )
            results = []
            for target in notice_targets:
                prefix = (
                    "Request failed" if target in self.turn.reply_targets else "Delivery failed"
                )
                results.append(self.comms.messaging.send(
                    self.thread_name,
                    target,
                    f"{prefix}: {terminal.text} "
                    f"No automatic retry. [Open diagnostic]({diagnostic.as_uri()})",
                    AlertKind,
                    role=NoticeRole(),
                ))
            return tuple(results)

    async def publish_result(self):
        terminal = await self.turn.terminal.prepare_publication(self)
        # Cancellation must join original sends, their annotation and the
        # checkpoint before OwnedTurn can settle or release its lease.
        await self.report_sends(await CoordinationWork.run_worker(
            partial(self.publish_checkpoint, terminal)
        ))
        checkpoint = await CoordinationWork.run_worker(partial(
            self.comms.transcripts.transcript_checkpoint, self.thread_name))
        await self.runtime.publish_facts(
            TranscriptChangedUpdate(checkpoint), session_id=self.session_id,
        )
        terminal.outcome.raise_if_failed()
