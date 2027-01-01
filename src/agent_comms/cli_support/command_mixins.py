"""Shared CLI command mixins and result records for internal CLI verbs."""

from __future__ import annotations

import argparse
import asyncio
import dataclasses
from abc import abstractmethod
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from functools import partial
from itertools import dropwhile
from pathlib import Path
from typing import Annotated, Self

from python_introspect.nominal.field_codec import Argument, FieldCodec, Normalize

from agent_comms.cli_bridges.history import (
    DefaultAddress,
    HarnessAddress,
    History,
    OnlineHistory,
)
from agent_comms.cli_verbs.cli_command import MultipleTargets, TargetCommand
from agent_comms.cli_verbs.cli_commands import WorktreeArgument, _tags
from agent_comms.cli_verbs.cli_result import CliResult
from agent_comms.cli_verbs.cli_verb import CliBus, CliCommand, NamedCliCommand
from agent_comms.cli_verbs.context import ContextCliCommand
from agent_comms.execution.imported_messages import ImportLimits
from agent_comms.execution.input_origin import InputProvenance
from agent_comms.execution.turn_context import ContextManifest
from agent_comms.installer.harness_install import Harness
from agent_comms.messaging.channel_targets import NoChannel, OneChannel, SurroundingChannel
from agent_comms.messaging.message_reference import MessageReference
from agent_comms.projects.checkout_publication import PublishingCheckout
from agent_comms.projects.checkouts import Checkout
from agent_comms.projects.git_history import RepositoryReads
from agent_comms.registry.catalog_document import CatalogAccess
from agent_comms.registry.registry_document import (
    RegistrySnapshot,
    ResolvedChannel,
    ResolvedThread,
)
from agent_comms.registry.thread_results import ImportDirectory, SourceDirectory, ThreadImported
from agent_comms.registry.thread_status import ThreadStatus
from agent_comms.registry.threads import KeptModel, ModelChoice, Thread, ThreadCommandAvailability
from agent_comms.transport.tool_caller import ThreadCaller


class HeldBusWrite:
    """A CLI process's publication waits out maintenance on its own loop, never retrying a
    write; a service's worker thread refuses at the store's write guard instead."""

    def write_when_open[Result](self, comms: CliBus, operation: Callable[[], Result]) -> Result:
        return asyncio.run(comms.bus.when_open(operation))


@dataclass(frozen=True)
class ConstraintPinnedResult(CliResult):
    pin: MessageReference
    source: MessageReference | InputProvenance


@dataclass(frozen=True)
class ConstraintSupersededResult(CliResult):
    supersession: MessageReference


@dataclass(frozen=True)
class ConstraintDroppedResult(CliResult):
    drop: MessageReference


@dataclass(frozen=True, kw_only=True)
class OriginalConstraintPin(WorktreeArgument, CliCommand, declared_name=None):
    """Each pin verb declares its own original source and how the bus pins it."""

    thread: Annotated[str, Argument(flags=("thread",))]


class ContextOptionCliCommand(ContextCliCommand):
    @classmethod
    def add_parser[P: argparse.ArgumentParser](cls, subparsers: argparse._SubParsersAction[P]) -> None:
        """These commands are selected by the context parser's options."""

    @abstractmethod
    def apply(self, ctx: CliBus) -> CliResult:
        """Inspect the context selected at the CLI boundary."""


@dataclass(frozen=True, kw_only=True)
class SelectedContextCliCommand(ContextOptionCliCommand):
    turn: int

    @classmethod
    def context_turn(cls) -> bool:
        return True

    @classmethod
    def selected_arguments(cls, args: argparse.Namespace) -> Self:
        return cls(thread=args.thread, turn=args.turn)

    def manifests(self, ctx: CliBus) -> Iterator[ContextManifest]:
        return dropwhile(
            lambda manifest: not manifest.turn.matches_generation(self.turn),
            super().manifests(ctx),
        )


@dataclass(frozen=True, kw_only=True)
class ConversationLimitsCliCommand(CliCommand):
    """How much of a source conversation an imported Pi session keeps."""

    max_messages: Annotated[int, Argument(flags=("--max-messages",))] = 200
    max_characters: Annotated[int, Argument(flags=("--max-characters",))] = 120000
    max_message_characters: Annotated[int, Argument(flags=("--max-message-characters",))] = 12000

    @property
    def limits(self) -> ImportLimits:
        return ImportLimits(self.max_messages, self.max_characters, self.max_message_characters)


@dataclass(frozen=True, kw_only=True)
class ExactTagCliCommand(TargetCommand, NamedCliCommand):
    @classmethod
    def for_tag(cls, name: str) -> Self:
        return cls(name=name)

    @classmethod
    def channel_bindings(
        cls,
        comms: CliBus,
        resolved: ResolvedChannel,
        *,
        project: Checkout,
        snapshot: RegistrySnapshot,
        catalog: CatalogAccess,
    ) -> tuple[Self, ...]:
        return tuple(cls.for_tag(tag) for tag in resolved.channel.exact_tags())


@dataclass(frozen=True, kw_only=True)
class HomeCheckoutCliCommand(CliCommand):
    """Publication commands select a target without moving the caller's editing project."""

    caller: Annotated[
        ThreadCaller,
        Normalize(FieldCodec.encode),
        Argument(flags=("--from",), options={"type": ThreadCaller}),
    ]
    checkout: Annotated[
        PublishingCheckout,
        Argument(
            flags=("--checkout",),
            options={"help": "Physical publication checkout of the selected project's repository"},
        ),
    ]

    def home(self, ctx: CliBus) -> tuple[Thread, PublishingCheckout]:
        thread = ctx.registry.require(self.caller.own_thread())
        rule = ctx.registry.storage_rule
        reads = RepositoryReads()
        repository = reads.repository(self.checkout.path).github
        source = rule.reused_checkout(thread, repository, thread.worktree.path, reads)
        checkout = self.checkout.qualified_for(Checkout(source))
        rule.require_destination(thread, checkout.path)
        return thread, checkout


@dataclass(frozen=True, kw_only=True)
class ImportingCliCommand(ConversationLimitsCliCommand):
    """Where an imported thread works and how much of its source conversation it keeps."""

    worktree: Annotated[
        ImportDirectory,
        Argument(
            flags=("--worktree",), options={"help": "Override the source project directory"}
        ),
    ] = SourceDirectory()
    model: Annotated[
        ModelChoice,
        Argument(
            flags=("--model",),
            options={"help": "Target Pi provider/model; not inferred from foreign model IDs"},
        ),
    ] = KeptModel()
    tags: Annotated[
        frozenset[str],
        Normalize(_tags),
        Argument(flags=("--tags",)),
    ] = dataclasses.field(default_factory=frozenset)

    def imported(self, ctx: CliBus, history: History, name: str) -> ThreadImported:
        return ctx.threads.import_thread(
            history,
            name=name,
            worktree=self.worktree,
            model=self.model,
            tags=self.tags,
            limits=self.limits,
        )


@dataclass(frozen=True, kw_only=True)
class ThreadBoundCliCommand(ThreadCommandAvailability, TargetCommand):
    @classmethod
    def thread_bindings(
        cls,
        comms: CliBus,
        thread: Thread,
        status: ThreadStatus,
        channel: SurroundingChannel,
        *,
        catalog: CatalogAccess,
    ) -> tuple[Self, ...]:
        return (cls.thread_binding(thread),) if cls.available_for_thread(thread, status) else ()

    @classmethod
    @abstractmethod
    def thread_binding(cls, thread: Thread) -> Self: ...


class DirectThreadCliCommand(ThreadBoundCliCommand, declared_name=None):
    """Thread-bound CLI commands whose binding carries only the thread name."""

    @classmethod
    def thread_binding(cls, thread: Thread) -> Self:
        return cls(name=thread.name)


@dataclass(frozen=True, kw_only=True)
class NamedThreadCliCommand(DirectThreadCliCommand, NamedCliCommand):
    @classmethod
    def channel_members(cls, resolved: ResolvedChannel) -> tuple[ResolvedThread, ...]:
        return ()

    @classmethod
    def channel_bindings(
        cls,
        comms: CliBus,
        resolved: ResolvedChannel,
        *,
        project: Checkout,
        snapshot: RegistrySnapshot,
        catalog: CatalogAccess,
    ) -> tuple[Self, ...]:
        return tuple(
            bound
            for member in cls.channel_members(resolved)
            for bound in cls.thread_bindings(
                comms,
                member.thread,
                member.status,
                OneChannel(resolved.channel.name),
                catalog=catalog,
            )
        )


class PublishingCliCommand(HeldBusWrite, CliCommand, declared_name=None):
    """Wait for maintenance to clear before running a CLI publication."""

    def apply(self, ctx: CliBus) -> CliResult:
        return self.write_when_open(ctx, partial(self.publish, ctx))

    @abstractmethod
    def publish(self, ctx: CliBus) -> CliResult: ...


@dataclass(frozen=True, kw_only=True)
class RunningSessionCliCommand(CliCommand):
    """A session a running harness holds, asked for by the harness's own id."""

    harness: Annotated[type[Harness], Argument(flags=("--harness",))]
    thread: Annotated[
        str,
        Argument(
            flags=("--thread",), options={"help": "The harness's own session or thread id"}
        ),
    ]
    address: Annotated[
        HarnessAddress,
        Argument(
            flags=("--address",),
            options={"help": "Codex app-server socket, or OpenCode server URL"},
        ),
    ] = DefaultAddress()

    def history(self, directory: Path) -> OnlineHistory:
        return OnlineHistory.running(self.harness, self.thread, self.address, directory)


@dataclass(frozen=True, kw_only=True)
class TargetArguments(CliCommand):
    project: Annotated[Checkout, Argument(flags=("--project",))]
    channel: Annotated[SurroundingChannel, Argument(flags=("--channel",))] = NoChannel()
    target: Annotated[
        tuple[str, ...],
        Normalize(list),
        Argument(flags=("--target", "--targets"), options={"nargs": "+"}),
    ] = dataclasses.field(default_factory=tuple)


@dataclass(frozen=True, kw_only=True)
class ThreadLifecycleCliCommand(MultipleTargets, NamedThreadCliCommand):
    @classmethod
    def channel_members(cls, resolved: ResolvedChannel) -> tuple[ResolvedThread, ...]:
        return resolved.members
