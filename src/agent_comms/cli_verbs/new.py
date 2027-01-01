from __future__ import annotations

import asyncio
from collections.abc import Iterable
from dataclasses import dataclass, fields
from pathlib import Path
from typing import Annotated, ClassVar, Self

from python_introspect.nominal.field_codec import (
    Argument,
    EditorFormat,
    FieldCodec,
    Multiline,
    Normalize,
)

from agent_comms.cli_verbs.cli_command import CreatesThread, TargetActionCommand
from agent_comms.cli_verbs.cli_commands import NameArgument, ThreadCreatedResult, _tag_choice_text
from agent_comms.cli_verbs.cli_verb import CliBus
from agent_comms.cli_verbs.model_context import ModelContextArguments
from agent_comms.execution.config_options import ConfigOptions
from agent_comms.projects.checkout_changes import prepare_thread_checkout
from agent_comms.projects.checkout_changes_wire import CurrentCheckoutWorktreeMode, WorktreeMode
from agent_comms.projects.checkouts import Checkout
from agent_comms.registry.agent_settings import AgentSettings
from agent_comms.registry.native_settings import NativeThreadDefaults
from agent_comms.registry.tag_choice import InheritedTags, TagChoice
from agent_comms.registry.thread_management import NewThreadSpec
from agent_comms.registry.thread_model import CatalogSelection
from agent_comms.registry.thread_settings import ThreadSettings


@dataclass(frozen=True, kw_only=True)
class CreateThreadCliCommand(
    ModelContextArguments, ThreadSettings, CreatesThread, NameArgument, CatalogSelection,
    TargetActionCommand[ThreadCreatedResult],
    declared_name=None,
):
    spec_type: ClassVar[type[NewThreadSpec]] = NewThreadSpec
    task: Annotated[
        str, Multiline(), Argument(flags=("--task",))
    ] = ""
    tags: Annotated[
        TagChoice,
        EditorFormat(FieldCodec.encode),
        Normalize(_tag_choice_text),
        Argument(flags=("--tags",)),
    ] = InheritedTags()
    project: Annotated[
        Checkout,
        Argument(flags=("--project",)),
    ]
    worktree_mode: Annotated[
        type[WorktreeMode],
        Argument(flags=("--worktree-mode",)),
    ] = CurrentCheckoutWorktreeMode
    model: FieldCodec.field_annotation(ThreadSettings, "model") = NativeThreadDefaults.model
    thinking_level: FieldCodec.field_annotation(ThreadSettings, "thinking_level") = NativeThreadDefaults.thinking_level

    @property
    def project_path(self) -> Path:
        return self.project.path

    def cli_inbox_picks[Pick](self, picks: Iterable[Pick]) -> tuple[Pick, ...]:
        return self.available_model_picks(picks)

    def apply(self, ctx: CliBus) -> ThreadCreatedResult:
        options = ConfigOptions.for_route(ctx.route)
        asyncio.run(options.validate(self))
        self.apply_model_context(options.launch.configuration, self.model)
        checkout = prepare_thread_checkout(
            ctx, self.project.path, self.name, self.worktree_mode
        )
        spec = self.spec_type.from_task(**{
            **{item.name: getattr(self, item.name) for item in fields(self.spec_type)},
            'project': checkout,
        })
        child = ctx.threads.create(spec)
        return ThreadCreatedResult(child.name, child.process_identity)


@dataclass(frozen=True, kw_only=True)
class NewThreadCliCommand(CreateThreadCliCommand, declared_name="new"):
    help = "Create a new thread"
    menu_label = "New thread"

    @classmethod
    def project_bindings(cls, comms: CliBus, project: Checkout) -> tuple[Self, ...]:
        defaults = (
            AgentSettings.at(comms.root).thread_defaults_for(project.path)
            if comms is not None
            else NativeThreadDefaults()
        )
        return (cls(name='', project=project, **ThreadSettings.field_values(defaults)),)
