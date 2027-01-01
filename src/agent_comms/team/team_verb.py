"""Base teammate verb, result and action-offer types shared across team CLI and native tools.

Kept free of ``agent_comms.team.order`` and installer/NRA modules so native tool
declarations (``agent_comms.transport.tools.request_commands``) can load inside the
shipped Android/Qt closure without pulling host-only packages.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Annotated, Self

from metaclass_registry.declared_family import DeclaredFamily
from python_introspect.nominal.field_codec import Argument, FieldCodec, Normalize
from python_introspect.nominal.text_digest import TextDigest

from agent_comms.errors import RelationViolationError
from agent_comms.installer.reporting import ReportPublication
from agent_comms.planning.delivery_evidence import TodoProblems
from agent_comms.registry.thread_identity import ThreadIncarnation
from agent_comms.team.board_actions import BoardActionApplied, BoardActionOffer
from agent_comms.team.standing_rules import ClearingVerb
from agent_comms.team.team_comms import TeamComms
from agent_comms.transport.tool_caller import ForkCaller, NoThreadCaller, PeerCaller


class TeamExecutionContext(ABC):
    """Nominal execution context contract for ``TeamVerb`` implementations."""

    actor: ForkCaller | PeerCaller | NoThreadCaller

    @property
    @abstractmethod
    def comms(self) -> TeamComms: ...

    @property
    @abstractmethod
    def actor_name(self) -> str: ...

    @property
    @abstractmethod
    def actor_identity(self) -> ThreadIncarnation: ...

    @abstractmethod
    def with_actor(self, actor: ForkCaller | PeerCaller | NoThreadCaller) -> Self: ...


class OrderActionIdentity(
    DeclaredFamily, affix="OrderActionIdentity", discovery_package="agent_comms.team"
):
    """One typed identity an order action affected or attempted."""

    @abstractmethod
    def text(self) -> str: ...


class OrderActionResult(ReportPublication, DeclaredFamily, affix="OrderActionResult"):
    """One unmistakable outcome from the shared teammate-verb boundary."""

    def with_notes(self, notes: tuple[str, ...]) -> OrderActionResult:
        return self


@dataclass(frozen=True)
class AppliedOrderAction(OrderActionResult):
    verb: type[TeamVerb]
    identity: tuple[OrderActionIdentity, ...]
    notes: tuple[str, ...] = ()

    def lines(self) -> tuple[str, ...]:
        detail = " ".join(identity.text() for identity in self.identity) or "completed"
        return (f"APPLIED {self.verb.declared_name}: {detail}", *self.notes)

    def with_notes(self, notes: tuple[str, ...]) -> AppliedOrderAction:
        return replace(self, notes=(*self.notes, *notes))


@dataclass(frozen=True)
class ReadOrderAction(OrderActionResult):
    """An attempted action that changed nothing, with its declared target identity."""

    verb: type[TeamVerb]
    identity: tuple[OrderActionIdentity, ...]

    def lines(self) -> tuple[str, ...]:
        detail = " ".join(identity.text() for identity in self.identity)
        return (f"NO CHANGE {self.verb.declared_name}: {detail}",)


@dataclass(frozen=True, kw_only=True)
class Reasoned:
    """A verb that records why the teammate acted."""

    why: Annotated[str, Argument(flags=("--why",))]


@dataclass(frozen=True, kw_only=True)
class TeamVerb(ClearingVerb, affix="Verb", discovery_package="agent_comms.team"):
    """One teammate verb: its options are its fields, its parser comes from them, and run acts."""

    fork: Annotated[
        ForkCaller | NoThreadCaller,
        Normalize(FieldCodec.encode),
        Argument(
            flags=("--fork",), options={
                "type": ForkCaller,
                "help": "acting thread; only an in-turn child acts for its parent",
            }
        ),
    ] = NoThreadCaller()
    acting_as: Annotated[
        PeerCaller | NoThreadCaller,
        Normalize(FieldCodec.encode),
        Argument(
            flags=("--as",),
            options={
                "type": PeerCaller,
                "help": "your own independent teammate name, regardless of channel tags",
            },
        ),
    ] = NoThreadCaller()

    @property
    def actor(self) -> ForkCaller | PeerCaller | NoThreadCaller:
        """A fork acts for the teammate; a peer teammate acts as itself."""
        return self.fork.acting_caller(self.acting_as)

    def __post_init__(self) -> None:
        if problems := self.argument_problems():
            raise TodoProblems(problems)

    def argument_problems(self) -> dict[str, str]:
        """Members add their cross-field rules; FieldCodec owns their field rules."""
        return {}

    def who(self, ctx: TeamExecutionContext) -> str:
        return ctx.actor_name

    def acting[Context: TeamExecutionContext](self, ctx: Context) -> Context:
        """The verb acts as the teammate its arguments name, else as the one its context holds."""
        return ctx.with_actor(self.actor.acting_caller(ctx.actor))

    def apply(self, ctx: TeamExecutionContext) -> OrderActionResult:
        ctx = self.acting(ctx)
        ctx.actor.rejoin(ctx.comms)
        return self.present(self.act(ctx))

    @staticmethod
    def present(result: OrderActionResult) -> OrderActionResult:
        for line in result.lines():
            print(line)
        return result

    def act(self, ctx: TeamExecutionContext) -> OrderActionResult:
        return self.run(ctx)

    def applied(self, *identity: OrderActionIdentity) -> AppliedOrderAction:
        """Build this declared member's result from identities its own code supplies."""
        return AppliedOrderAction(type(self), tuple(identity))

    def unchanged(self, *identity: OrderActionIdentity) -> ReadOrderAction:
        """Name the attempted member and targets when no state changed."""
        return ReadOrderAction(type(self), tuple(identity))

    @classmethod
    def action_offers(
        cls,
        values: Mapping[str, str],
        observation: TextDigest,
        recipient: ThreadIncarnation | None,
    ) -> tuple[BoardActionOffer, ...]:
        return tuple(
            TeamVerbActionOffer(cls, arguments, observation, recipient)
            for arguments in cls.command_arguments(values)
        )

    @classmethod
    def execute_board_action(
        cls, root: Path, actor: str, arguments: tuple[str, ...]
    ) -> BoardActionApplied:
        action = cls.parse((cls.declared_name, *arguments))
        if type(action) is not cls:
            raise RelationViolationError("The board action declaration changed")
        result = action.run_on_root(root, PeerCaller(actor))
        return BoardActionApplied(result.lines())

    @abstractmethod
    def run_on_root(self, root: Path, actor: PeerCaller) -> OrderActionResult: ...

    @abstractmethod
    def run(self, ctx: TeamExecutionContext) -> OrderActionResult: ...


@dataclass(frozen=True)
class TeamVerbActionOffer(BoardActionOffer):
    """A teammate verb with every argument supplied by one current rule observation."""

    verb: type[TeamVerb]
    arguments: tuple[str, ...]
    observation: TextDigest
    recipient: ThreadIncarnation | None = None

    @property
    def label(self) -> str:
        return self.verb.help

    @property
    def words(self) -> tuple[str, ...]:
        return (self.verb.tool(), self.verb.declared_name, *self.arguments)

    def execute(self, root: Path, actor: str) -> BoardActionApplied:
        return self.verb.execute_board_action(root, actor, self.arguments)
