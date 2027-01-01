"""A harness's own requests to the person (a permission, a question form), put on the bus and
answered back to the harness: one owner for every harness that asks, whatever carries its reply."""

from __future__ import annotations

import asyncio
import logging
from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import ClassVar, Self

from aiohttp import ClientError, ClientResponseError
from python_introspect.nominal.async_types import UnitTask

from agent_comms.coordination.errors import CommandFailure
from agent_comms.execution.process_platform import ProcessIdentity
from agent_comms.execution.questions import (
    ChoiceRequest,
    PermissionOptionId,
    PermissionQuestion,
    Question,
    QuestionOption,
)
from agent_comms.registry.thread_identity import ThreadIncarnation
from agent_comms.transport.asked_questions import AskedQuestions, AskingCall


class AsksPerson[Reply](ChoiceRequest[Reply]):
    """One request a harness puts to the person. The person's answer becomes the harness's
    reply; nothing answered is the reply that sends nothing, so the harness's own prompt decides."""

    kind: ClassVar[str]

    @property
    @abstractmethod
    def key(self) -> str | int:
        """The harness's id for the request: what its reply names, and what settles ours."""

    @abstractmethod
    def question(self) -> Question: ...

    def call(self) -> AskingCall:
        return AskingCall(tool=self.kind, tool_input={'requestID': self.key})

    def choice(self, option_id: PermissionOptionId) -> Reply:
        """A request that offers no options takes any choice as nothing answered."""
        return self.cancelled()


class OnceOrReject[Reply](AsksPerson[Reply]):
    """May the harness do this? The person allows it once or rejects it; never for good,
    which is the harness's own decision to offer, not one tap's to take."""

    allow: ClassVar[PermissionOptionId] = PermissionOptionId('allow-once')
    reject: ClassVar[PermissionOptionId] = PermissionOptionId('reject')

    @property
    @abstractmethod
    def title(self) -> str: ...

    @property
    @abstractmethod
    def body(self) -> str:
        """Everything the harness said about what it wants to do."""

    @abstractmethod
    def allowed(self) -> Reply: ...

    @abstractmethod
    def rejected(self) -> Reply: ...

    def question(self) -> Question:
        return PermissionQuestion(
            title=self.title, body=self.body, call_id=str(self.key),
            options=(
                QuestionOption.allow_once(self.allow),
                QuestionOption.reject_once(self.reject, "Reject"),
            ),
        )

    def choice(self, option_id: PermissionOptionId) -> Reply:
        return self.allowed() if option_id == self.allow else self.rejected()


class HarnessQuestions[Reply](ABC):
    """Who puts a harness's requests to the person for one stream of its events."""

    @abstractmethod
    def ask(self, request: AsksPerson[Reply]) -> None: ...

    @abstractmethod
    def withdraw(self, key: str | int) -> None:
        """Settled in the harness itself: nothing is asked any more."""


class IgnoredQuestions[Reply](HarnessQuestions[Reply]):
    """A stream that only replays history puts nothing to anyone."""

    def ask(self, request: AsksPerson[Reply]) -> None: ...

    def withdraw(self, key: str | int) -> None: ...


@dataclass(eq=False)
class QuestionsOnBus[Reply](HarnessQuestions[Reply]):
    """Puts a harness's requests to the person on the bus and delivers the answer back, for
    one stream. Each request waits in its own task, kept under the harness's request id, so
    the stream keeps reading and the harness settling a request ends exactly that wait. The
    waits end with the stream: a reconnect starts a new one, and nothing waits on a dead
    connection."""

    questions: AskedQuestions
    thread: Callable[[], ThreadIncarnation]
    deliver: Callable[[Reply], Awaitable[None]]
    failed: Callable[[str], Awaitable[None]]
    waiting: dict[str | int, UnitTask] = field(default_factory=dict)

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        pending = tuple(self.waiting.values())
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)

    def ask(self, request: AsksPerson[Reply]) -> None:
        task = asyncio.create_task(self.answered(request))
        self.waiting[request.key] = task
        task.add_done_callback(lambda _: self.waiting.pop(request.key, None))

    def withdraw(self, key: str | int) -> None:
        if (task := self.waiting.get(key)) is not None:
            task.cancel()

    async def answered(self, request: AsksPerson[Reply]) -> None:
        try:
            recorded = asyncio.ensure_future(asyncio.to_thread(
                self.questions.ask, self.thread(), request.call(), request.question(),
                ProcessIdentity.current()))
            try:
                answer = await asyncio.to_thread(self.questions.await_answer, await asyncio.shield(recorded))
            except asyncio.CancelledError:
                # Settled in the harness or the stream ended, maybe before the question was even
                # stored: it goes once it is, and its waiting thread wakes to the withdrawal.
                await asyncio.to_thread(self.questions.withdraw, await recorded)
                raise
            await self.deliver(answer.answer(request))
            return
        except ClientResponseError as error:
            # The exception repr includes request headers, which can contain credentials.
            reason = f"HTTP {error.status}"
        except ClientError as error:
            reason = type(error).__name__
        except (
            CommandFailure,
            OSError,
            TimeoutError,
            ValueError,
            RuntimeError,
            LookupError,
        ) as error:
            logging.getLogger(__name__).debug("Harness question %s failed: %s", request.key, error)
            reason = repr(error)
        await self.failed(f"Could not complete {request.kind} request {request.key}: {reason}")
