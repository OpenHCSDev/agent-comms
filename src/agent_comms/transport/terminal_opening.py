"""Typed native terminal openings; the Core chooses every command and environment."""

from __future__ import annotations

from abc import abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated

from aiohttp import web

from agent_comms.execution.config_options import ConfigOptions
from agent_comms.execution.login import LoginInvocation
from agent_comms.execution.native_arguments import ModelProvider
from agent_comms.execution.provider_account import (
    DEFAULT_PROVIDER_ACCOUNT,
    LoginAction,
    ProviderAccount,
    SignInAction,
)
from agent_comms.execution.shell_launch import ShellLaunch
from python_introspect.nominal.field_codec import (
    AbsolutePathText,
    FieldCodec,
    TaggedRecordMember,
    TaggedUnion,
)
from agent_comms.transport.terminal_session import TerminalSession
from agent_comms.transport.terminal_wire import TerminalGeometry, TextTerminalOutput

TERMINAL_PATH = "/terminal"


@dataclass(frozen=True, kw_only=True)
class TerminalOpening(TaggedUnion, affix="Opening"):
    geometry: TerminalGeometry

    @abstractmethod
    async def launch(self, viewer: web.WebSocketResponse, configuration: ConfigOptions) -> None: ...


@dataclass(frozen=True)
class ShellOpening(TaggedRecordMember, TerminalOpening):
    directory: Annotated[Path, AbsolutePathText]

    async def launch(self, viewer: web.WebSocketResponse, configuration: ConfigOptions) -> None:
        await TerminalSession.launch(
            viewer, ShellLaunch.for_directory(self.directory), self.geometry
        )


@dataclass(frozen=True)
class ProviderLoginOpening(TaggedRecordMember, TerminalOpening):
    provider: str
    account: ProviderAccount = DEFAULT_PROVIDER_ACCOUNT
    action: str = SignInAction.declared_name

    async def launch(self, viewer: web.WebSocketResponse, configuration: ConfigOptions) -> None:
        action = LoginAction.member_named(self.action)
        storage = ModelProvider.configured(self.provider).account_storage
        notice = await storage.prepare_login(self.account)
        if notice:
            await viewer.send_json(FieldCodec.encode(TextTerminalOutput(notice)))
        had_credentials = action.preserves_existing_credentials() and storage.has_credentials(
            self.account
        )
        try:
            invocation = LoginInvocation.for_config(
                configuration,
                self.provider,
                account=self.account,
                action=action,
            )
            await TerminalSession.launch(viewer, invocation, self.geometry)
        finally:
            storage.cleanup_unauthenticated(self.account, had_credentials=had_credentials)
