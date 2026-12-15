"""Launch a provider's native authentication UI for ACP / Core terminal login."""

from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass

from agent_comms.execution.config_options import ConfigOptions
from agent_comms.execution.native_arguments import ModelProvider
from agent_comms.execution.provider_account import (
    DEFAULT_PROVIDER_ACCOUNT,
    LoginAction,
    ProviderAccount,
    SignInAction,
)
from agent_comms.execution.thread_launch import ThreadLaunch


@dataclass(frozen=True)
class LoginInvocation:
    """Validated package, command and environment for a provider-account login.

    Construction validates the provider and account, resolves the installed
    package, strips thread launch state and removes project bindings. Both
    suspended-terminal login and the `/provider-login` WebSocket PTY consume
    this invocation without copying provider flags.
    """

    command: tuple[str, ...]
    env: dict[str, str]
    provider: str = ""
    account: ProviderAccount = DEFAULT_PROVIDER_ACCOUNT

    @classmethod
    def prepare(
        cls,
        provider: str = "",
        account: ProviderAccount = DEFAULT_PROVIDER_ACCOUNT,
        action: type[LoginAction] = SignInAction,
    ) -> LoginInvocation:
        """The CLI ingress uses its selected process root."""
        return cls.for_config(ConfigOptions.configured(), provider, account=account, action=action)

    @classmethod
    def for_config(
        cls,
        configuration: ConfigOptions,
        provider: str = "",
        *,
        account: ProviderAccount = DEFAULT_PROVIDER_ACCOUNT,
        action: type[LoginAction] = SignInAction,
    ) -> LoginInvocation:
        """Hosted callers supply the configuration of the Core they actually serve."""
        if provider and not re.fullmatch(r"[a-zA-Z0-9_-]+", provider):
            raise ValueError("Invalid provider identifier")
        package = configuration.package
        base_env = os.environ.copy()
        ThreadLaunch.strip(base_env)
        base_env.pop("AGENT_COMMS_PROJECT_SOCKET", None)
        base_env.pop("AGENT_COMMS_PROJECT_REQUEST", None)
        command, env = ModelProvider.configured(provider).login_process(
            package,
            base_env,
            provider=provider,
            account=account,
            action=action,
        )
        return cls(command=command, env=env, provider=provider, account=account)


def run_login(
    provider: str = "",
    account: ProviderAccount = DEFAULT_PROVIDER_ACCOUNT,
    action: type[LoginAction] = SignInAction,
) -> int:
    """Run the provider login UI on the same verified native package threads run."""
    invocation = LoginInvocation.prepare(provider, account=account, action=action)
    return subprocess.call(list(invocation.command), env=invocation.env)
