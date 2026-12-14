"""Launch Pi's native provider-login UI for ACP terminal authentication."""

from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass

from agent_comms.execution.config_options import ConfigOptions
from agent_comms.execution.native_arguments import ModelProvider
from agent_comms.execution.thread_launch import ThreadLaunch


@dataclass(frozen=True)
class LoginInvocation:
    """Validated package, command and environment for a provider login.

    The construction validates the provider, resolves the installed package,
    strips thread launch state and removes project bindings. Both the existing
    suspended-terminal login and a future Qt PTY boundary consume this
    invocation without looking for another pi or copying its flags.
    """

    command: tuple[str, ...]
    env: dict[str, str]

    @classmethod
    def prepare(cls, provider: str = "") -> LoginInvocation:
        """The CLI ingress uses its selected process root."""
        return cls.for_config(ConfigOptions.configured(), provider)

    @classmethod
    def for_config(cls, configuration: ConfigOptions, provider: str = "") -> LoginInvocation:
        """Hosted callers supply the configuration of the Core they actually serve."""
        if provider and not re.fullmatch(r"[a-zA-Z0-9_-]+", provider):
            raise ValueError("Invalid provider identifier")
        package = configuration.package
        base_env = os.environ.copy()
        ThreadLaunch.strip(base_env)
        base_env.pop("AGENT_COMMS_PROJECT_SOCKET", None)
        base_env.pop("AGENT_COMMS_PROJECT_REQUEST", None)
        command, env = ModelProvider.configured(provider).login_process(
            lambda: (
                package.node("pi_login_control.mjs"),
                {**package.node_environment(base_env), "AGENT_COMMS_LOGIN_PROVIDER": provider},
            ),
            base_env,
        )
        return cls(command=command, env=env)


def run_login(provider: str = "") -> int:
    """Run the login UI on the same verified native package the threads run."""
    invocation = LoginInvocation.prepare(provider)
    return subprocess.call(list(invocation.command), env=invocation.env)
