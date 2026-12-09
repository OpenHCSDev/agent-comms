"""Runtime-owned annotation work borrows original observations after commit."""

from __future__ import annotations

import asyncio
import os
from functools import partial

from acp.schema import SessionInfoUpdate

from agent_comms.comms import Comms
from agent_comms.coordination.coordinator import Coordination
from agent_comms.coordination.database import CoordinationStore
from agent_comms.coordination.tables.annotations import SpanAnnotationsRow
from agent_comms.coordination.working_memory_annotations import (
    PreviouslyRequestedAnnotation,
    WorkingMemoryAnnotations,
)
from agent_comms.execution.acp_extension import ContextAnnotatedUpdate
from agent_comms.execution.annotation_disclosure import DisclosureWithheld
from agent_comms.execution.session_updates import encode_updates
from agent_comms.execution.working_memory_disclosure import DisclosureState
from agent_comms.messaging.working_memory_policy import AnnotationPolicy
from agent_comms.transport.runtime_server import RuntimeServer
from agent_comms.working_memory.working_memory_labels import QuestionVersion
from agent_comms.working_memory.working_memory_questions import KindQuestion
from agent_comms.working_memory.working_memory_requests import (
    AnnotationBudgetExhausted,
    DisclosureRequest,
    FailedAnnotationOutcome,
)


class AnnotationWorker:
    def __init__(self, comms: Comms, runtime: RuntimeServer, policy: AnnotationPolicy):
        self.comms, self.runtime, self.policy = comms, runtime, policy
        self.tasks: set[asyncio.Task] = set()

    def observe(self, session_id, manifest, values):
        self.policy.observe(self, session_id, manifest, values)

    def start(self, policy, session_id, manifest, values):
        sessions = self.runtime.agent.sessions
        publish = partial(self.runtime.publish_update, session_id=session_id,
            _expected_client=sessions.client, _expected_thread=sessions.require(session_id),
            _expected_sockets=frozenset(self.runtime.clients.get(session_id, ())))
        task = self.runtime.background(self.run(policy, publish, manifest, values))
        self.tasks.add(task)
        task.add_done_callback(self.retired)

    def retired(self, task):
        self.tasks.discard(task)

    async def close(self):
        tasks = tuple(self.tasks)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def store(self, operation):
        return await Coordination.run_async(CoordinationStore.path_in(self.comms.root),
                                            lambda store: operation(store.annotations))

    async def answer(self, policy, manifest, segment, span, question):
        grant, rules = await Coordination.run_worker(
            partial(policy.acquire, self.comms, manifest.thread))
        grant.require_segment(segment)
        version = QuestionVersion.current(question, rules)
        rows = await Coordination.run_worker(partial(WorkingMemoryAnnotations.labels,
            self.comms.registry.store.coordinator_reader, span, version, grant.classifier))
        if rows:
            return SpanAnnotationsRow.effective(rows)
        state = DisclosureState.capture(segment, span, question, rules)
        request = DisclosureRequest.capture(span, grant.classifier, question, state, policy.source)
        api_key = os.environ.get("OPENROUTER_API_KEY", "")
        if not api_key:
            raise ValueError("Approved annotation route has no configured credential")
        # Reservation is durable before the first external byte. Cancellation
        # or process loss leaves Submitted intact; no subsequent run resends it.
        original = await self.store(lambda owner: owner.reserve(request, grant))
        try:
            response, label = await grant.classifier.classifier.classify(request, api_key)
        except FailedAnnotationOutcome.caught_errors() as error:
            await self.store(lambda owner: owner.fail(
                original, FailedAnnotationOutcome.for_error(type(error))))
            raise
        await self.store(lambda owner: owner.complete(original, response, label))
        return label

    async def run(self, policy, publish, manifest, values):
        labels = []
        for segment in values:
            for span in segment.public_spans():
                try:
                    label = await self.answer(policy, manifest, segment, span, KindQuestion)
                    labels.append(label)
                    for question in label.answer.follow_ups():
                        labels.append(await self.answer(policy, manifest, segment, span, question))
                except AnnotationBudgetExhausted:
                    break
                except (PreviouslyRequestedAnnotation, DisclosureWithheld):
                    # Withheld or unsettled requests have no inferred label.
                    continue
        if labels:
            await publish(update=SessionInfoUpdate(session_update="session_info_update",
                field_meta=encode_updates(ContextAnnotatedUpdate(manifest, tuple(labels)))))
