"""Shared requests keep their original ask, contributors, serving work and outcome."""

from __future__ import annotations

from abc import abstractmethod
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Annotated

from python_introspect.nominal import field_codec

from agent_comms.cli_support.command_mixins import HeldBusWrite
from agent_comms.planning.order_words import StrikeReason
from agent_comms.planning.owner_requests import OwnerRequestId
from agent_comms.planning.request_reading import RequestWithOrders
from agent_comms.registry.thread_identity import ThreadIncarnation
from agent_comms.team.team_comms import TeamComms, team_wire
from agent_comms.team.team_verb import (
    OrderActionResult,
    Reasoned,
    TeamExecutionContext,
    TeamVerb,
)
from agent_comms.transport.tool_caller import PeerCaller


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
class ListedRequestsResult(OrderActionResult):
    requests: tuple[RequestWithOrders, ...]

    def lines(self) -> tuple[str, ...]:
        return tuple(line for request in self.requests for line in request.lines()) or ("No open request.",)


class RequestVerb(TeamVerb, affix="Verb"):
    """One operation family shared by CLI and native tools; the caller supplies its actor."""

    def run_on_root(self, root: Path, actor: PeerCaller) -> OrderActionResult:
        comms = team_wire(root)
        acting = self.actor.acting_caller(actor)
        acting.rejoin(comms)
        return self.present(self.execute(comms, acting.identity(comms)))

    def run(self, ctx: TeamExecutionContext) -> OrderActionResult:
        return self.execute(ctx.comms, ctx.actor_identity)

    def execute(self, comms: TeamComms, actor: ThreadIncarnation) -> OrderActionResult:
        return self.perform(comms, actor)

    @abstractmethod
    def perform(self, comms: TeamComms, actor: ThreadIncarnation) -> OrderActionResult: ...


@dataclass(frozen=True, kw_only=True)
class SelectedRequest(RequestVerb, declared_name=None):
    id: Annotated[OwnerRequestId, field_codec.Argument(flags=("id",))]

    def result(self, comms: TeamComms) -> ListedRequestsResult:
        return ListedRequestsResult((RequestWithOrders.for_request(comms.goals.todos, self.id),))


class RequestMutation(HeldBusWrite, RequestVerb, declared_name=None):
    """Both entry surfaces use the existing bus writer for request changes."""

    def execute(self, comms: TeamComms, actor: ThreadIncarnation) -> OrderActionResult:
        return self.write_when_open(comms, partial(super().execute, comms, actor))


@dataclass(frozen=True, kw_only=True)
class RequestAddVerb(RequestMutation, declared_name="add"):
    help = "record an owner request; prints its id"
    text: Annotated[str, field_codec.Argument(flags=("text",))]

    def perform(self, comms: TeamComms, actor: ThreadIncarnation) -> OrderActionResult:
        request = comms.goals.todos.add_request(actor, self.text)
        return RecordedRequestResult(request.id)


@dataclass(frozen=True, kw_only=True)
class RequestCompleteVerb(Reasoned, RequestMutation, SelectedRequest, declared_name="complete"):
    help = "record the request's outcome after its serving orders are complete"

    def perform(self, comms: TeamComms, actor: ThreadIncarnation) -> OrderActionResult:
        comms.goals.todos.complete_request(actor, self.id, self.why)
        return CompletedRequestResult(self.id)


class RequestShowVerb(SelectedRequest, declared_name="show"):
    help = "read the original ask, contributors, all serving work and its outcome"

    def perform(self, comms: TeamComms, actor: ThreadIncarnation) -> OrderActionResult:
        return self.result(comms)


class RequestJoinVerb(RequestMutation, SelectedRequest, declared_name="join"):
    help = "join a shared request without taking anyone's order or goal"

    def perform(self, comms: TeamComms, actor: ThreadIncarnation) -> OrderActionResult:
        comms.goals.todos.join_request(actor, self.id)
        return self.result(comms)


@dataclass(frozen=True, kw_only=True)
class RequestLeaveVerb(Reasoned, RequestMutation, SelectedRequest, declared_name="leave"):
    help = "leave your contribution; retain the original ask and outstanding actions"

    def perform(self, comms: TeamComms, actor: ThreadIncarnation) -> OrderActionResult:
        comms.goals.todos.leave_request(actor, self.id, StrikeReason(self.why))
        return self.result(comms)


class RequestListVerb(RequestVerb, declared_name="list"):
    help = "every open shared request, including those needing a next action"

    def perform(self, comms: TeamComms, actor: ThreadIncarnation) -> OrderActionResult:
        return ListedRequestsResult(RequestWithOrders.board(comms.goals.todos))


def main(a: list[str], ctx: TeamExecutionContext) -> None:
    RequestVerb.parse(a).apply(ctx)
