"""Record, list and complete independent owner requests.

Every request keeps its own id and serving orders. Completing one request never
replaces the teammate's current goal or another request.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import partial
from typing import Annotated

from agent_comms.messaging.bus_write import HeldBusWrite
from agent_comms.nominal import field_codec
from agent_comms.planning.orders import OwnerRequest, Todo
from agent_comms.planning.owner_requests import OwnerRequestId
from agent_comms.team.order import OrderActionResult, Reasoned, Team, TeamVerb


@dataclass(frozen=True)
class RequestIdResult(OrderActionResult, declared_name=None):
    request: OwnerRequestId


class RecordedRequestResult(RequestIdResult):
    def lines(self) -> tuple[str, ...]:
        return (self.request.value,)


class CompletedRequestResult(RequestIdResult):
    def lines(self) -> tuple[str, ...]:
        return (f"{self.request.value} done",)


@dataclass(frozen=True)
class RequestWithOrders:
    request: OwnerRequest
    orders: tuple[Todo, ...]

    def lines(self) -> tuple[str, ...]:
        return (
            f"{self.request.id.value} {self.request.text}",
            *(f"  {todo.id} review {todo.review_at.clock()}: {todo.text}" for todo in self.orders),
        )


@dataclass(frozen=True)
class ListedRequestsResult(OrderActionResult):
    requests: tuple[RequestWithOrders, ...]

    def lines(self) -> tuple[str, ...]:
        return tuple(line for request in self.requests for line in request.lines()) or ("No open request.",)


class RequestVerb(TeamVerb):
    """A verb of `request`."""


class RequestMutation(HeldBusWrite, RequestVerb, declared_name=None):
    """Request mutations use the same bus writer as orders and directives."""

    def apply(self, ctx: Team) -> OrderActionResult:
        return self.write_when_open(ctx.comms, partial(super().apply, ctx))


@dataclass(frozen=True, kw_only=True)
class RequestAddVerb(RequestMutation, declared_name="add"):
    help = "record an owner request; prints its id"
    text: Annotated[str, field_codec.Argument(flags=("text",))]

    def run(self, ctx: Team) -> OrderActionResult:
        actor = ctx.comms.registry.require(self.who(ctx)).acting_identity
        request = ctx.comms.goals.todos.add_request(actor, self.text)
        return RecordedRequestResult(request.id)


@dataclass(frozen=True, kw_only=True)
class RequestCompleteVerb(Reasoned, RequestMutation, declared_name="complete"):
    help = "close a request; refused while an order serving it is pending"
    id: Annotated[OwnerRequestId, field_codec.Argument(flags=("id",))]

    def run(self, ctx: Team) -> OrderActionResult:
        actor = ctx.comms.registry.require(self.who(ctx)).acting_identity
        ctx.comms.goals.todos.complete_request(actor, self.id, self.why)
        return CompletedRequestResult(self.id)


class RequestListVerb(RequestVerb, declared_name="list"):
    help = "every open request and its pending orders"

    def run(self, ctx: Team) -> OrderActionResult:
        actor = ctx.comms.registry.require(self.who(ctx)).acting_identity
        store = ctx.comms.goals.todos
        return ListedRequestsResult(tuple(
            RequestWithOrders(request, store.serving_orders(request.id))
            for request in store.open_requests(actor)
        ))


def main(a: list[str], ctx: Team) -> None:
    RequestVerb.parse(a).apply(ctx)
