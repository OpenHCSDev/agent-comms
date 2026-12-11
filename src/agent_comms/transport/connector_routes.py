"""Connector HTTP route bounds and in-flight request tracking."""

from __future__ import annotations

import asyncio
from abc import ABC, abstractmethod
from collections.abc import Mapping
from contextlib import AbstractAsyncContextManager, nullcontext
from dataclasses import dataclass
from types import MappingProxyType
from typing import ClassVar

from agent_comms.transport.connector_profile import OBSERVE_PATH
from agent_comms.transport.provider_login_wire import PROVIDER_LOGIN_PATH


class RouteBound(ABC):
    """Whether a route staying open this long is a defect or its job.

    Measured on 2026-11-08 from this connector's own access lines: POST /mcp answered
    25,836 requests at p50 0.019s, p99 0.287s, p999 0.888s, and the one hang at 6883.222s.
    GET /observe answered 140 at p50 6.823s, p99 2036.403s, up to 2830.038s, because
    staying open is what it is for. One bound over both would call 140 healthy observes
    overdue, so the route owns this and nothing global can.
    """

    __slots__ = ()

    @abstractmethod
    def overdue(self, waited: float) -> bool: ...

    @abstractmethod
    def answering(self, waited: float) -> AbstractAsyncContextManager[object]:
        """Bounds the wait for an answer, never the work: a call stays in self.calls and
        stop_calls still joins it, so a mutation finishes even when the request gives up."""


class BoundedRoute(RouteBound):
    """A route that answers and returns, bounded at 60s.

    Not a tuned number. Over three days and 31,465 POST /mcp samples, seven ran past five
    seconds, the longest healthy one 29.993s, and exactly one passed sixty: the 6883.222s
    hang. So this fails nothing that has ever worked.
    """

    __slots__ = ()
    seconds: ClassVar[float] = 60.0

    def overdue(self, waited: float) -> bool:
        return waited > self.seconds

    def answering(self, waited: float) -> AbstractAsyncContextManager[object]:
        return asyncio.timeout(max(0.0, self.seconds - waited))


class LongLivedRoute(RouteBound):
    """A route whose request is meant to outlive the exchange: an observation or a watch."""

    __slots__ = ()

    def overdue(self, waited: float) -> bool:
        return False

    def answering(self, waited: float) -> AbstractAsyncContextManager[object]:
        return nullcontext()


BOUNDED_ROUTE = BoundedRoute()


LONG_LIVED_ROUTES: Mapping[str, RouteBound] = MappingProxyType(
    {OBSERVE_PATH: LongLivedRoute(), PROVIDER_LOGIN_PATH: LongLivedRoute(),
     "/watch/{ticket}": LongLivedRoute()})


class RequestWait(ABC):
    """How long a running task's request has been unanswered.

    A task the loop reports may be a watch, a tool call or a request handler, and only the
    last has a request behind it. The absent member answers for the others, so the report
    asks one question instead of testing for a missing entry.
    """

    __slots__ = ()

    def waited(self, now: float) -> str:
        return ""


class NoRequest(RequestWait):
    """This task answers no request: a watch, a helper or a tool call."""

    __slots__ = ()


NO_REQUEST = NoRequest()


@dataclass(frozen=True, slots=True, kw_only=True)
class RunningRequest(RequestWait):
    """A request this process accepted and has not answered yet.

    log_route already holds the one fact a hang needs and prints it only once the handler
    ends: on 2026-11-08 a POST /mcp ran 6883 seconds and its access line never appeared, so
    nothing said how long it had been stuck. Carrying it here puts the age beside the phase.
    """

    method: str
    template: str
    started: float
    bound: RouteBound = BOUNDED_ROUTE

    def waited(self, now: float) -> str:
        elapsed = now - self.started
        overdue = " OVERDUE" if self.bound.overdue(elapsed) else ""
        return f"{overdue} {elapsed:.3f}s into {self.method} {self.template},"
