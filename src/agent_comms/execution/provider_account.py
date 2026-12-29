"""Nominal provider accounts and isolated credential directories.

Each provider owns how a named account isolates its credentials (OAuth tokens or
`auth.json`) while keeping non-secret conversation and configuration files shared
with the provider's default home. The `default` account always maps to the
provider's standard un-isolated home so existing threads and logins stay intact.
"""

from __future__ import annotations

import json
import os
import re
import shutil
from abc import ABC, abstractmethod
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import ClassVar

from metaclass_registry.declared_family import DeclaredFamily

from agent_comms.execution.antigravity_process_pool import external_antigravity_pids, retire_account
from agent_comms.nominal.field_codec import (
    FieldCodec,
    MalformedRecord,
    NominalSpelling,
    NominalText,
)


class ProviderAccount(NominalText):
    """Named credential profile for a provider (`default` uses the standard home)."""

    @property
    def is_default(self) -> bool:
        """Return whether this profile targets the provider's stock un-isolated credentials."""
        return self == DEFAULT_PROVIDER_ACCOUNT

    @classmethod
    def named(cls, raw: str) -> ProviderAccount:
        """Validate and construct a ``ProviderAccount`` from raw user or directory text."""
        cleaned = raw.strip()
        if not ProviderAccountText.spelling.fullmatch(cleaned):
            raise ValueError(f"Invalid provider account name: {raw!r}")
        return cls(cleaned)


class ProviderAccountText(NominalSpelling[ProviderAccount]):
    spelling = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}")


DEFAULT_PROVIDER_ACCOUNT = ProviderAccount("default")


class LoginAction(DeclaredFamily, affix="Action"):
    """Declared authentication action executed over the provider-login PTY."""

    @classmethod
    @abstractmethod
    def antigravity_arguments(cls) -> tuple[str, ...]:
        """Arguments passed to `agy` for this authentication action."""

    @classmethod
    @abstractmethod
    def preserves_existing_credentials(cls) -> bool:
        """Whether pre-existing account credentials should survive if this action aborts."""


class SignInAction(LoginAction, declared_name="login"):
    """Authenticate or re-authenticate an account interactively."""

    @classmethod
    def antigravity_arguments(cls) -> tuple[str, ...]:
        return ("acp", "--login")

    @classmethod
    def preserves_existing_credentials(cls) -> bool:
        return True


class SignOutAction(LoginAction, declared_name="logout"):
    """Clear stored credentials for an account."""

    @classmethod
    def antigravity_arguments(cls) -> tuple[str, ...]:
        return ("logout",)

    @classmethod
    def preserves_existing_credentials(cls) -> bool:
        return False


@dataclass(frozen=True)
class AccountCredentialScope:
    """Process arguments and environment delta that isolate one provider account."""

    account: ProviderAccount = DEFAULT_PROVIDER_ACCOUNT
    arguments: tuple[str, ...] = ()
    environment: Mapping[str, str] = field(default_factory=dict)

    def apply_env(self, base_env: Mapping[str, str]) -> dict[str, str]:
        merged = dict(base_env)
        merged.update(self.environment)
        return merged


@dataclass(frozen=True)
class AccountLabel:
    """Display name (e.g. OAuth email) discovered for an authenticated provider account."""

    account: ProviderAccount
    label: str


def _ensure_shared_symlinks(
    account_dir: Path,
    source_dir: Path,
    entries: tuple[str, ...],
) -> None:
    """Link non-secret shared entries from `source_dir` into `account_dir`."""
    account_dir.mkdir(parents=True, exist_ok=True)
    for name in entries:
        link_path = account_dir / name
        if link_path.exists() or link_path.is_symlink():
            continue
        target = source_dir / name
        if target.exists():
            os.symlink(target, link_path)


class ProviderAccountStorage(ABC):
    """Credential-profile preparation and lifecycle for one provider family."""

    accounts_subdir: ClassVar[Path]
    default_dir: ClassVar[Path]
    shared_entries: ClassVar[tuple[str, ...]] = ()
    credential_files: ClassVar[tuple[str, ...]] = ()

    @classmethod
    async def prepare_login(cls, account: ProviderAccount) -> str:
        """Prepare the profile for login and return any notice for the terminal."""
        return ""

    @classmethod
    def resolved_home(cls, home: Path | None = None) -> Path:
        return (home or Path.home()).expanduser()

    @classmethod
    def accounts_root(cls, home: Path | None = None) -> Path:
        return cls.resolved_home(home) / cls.accounts_subdir

    @classmethod
    def account_dir(
        cls,
        account: ProviderAccount = DEFAULT_PROVIDER_ACCOUNT,
        *,
        home: Path | None = None,
    ) -> Path:
        resolved = cls.resolved_home(home)
        if account.is_default:
            return resolved / cls.default_dir
        return cls.accounts_root(resolved) / str(account)

    @classmethod
    def has_credentials(
        cls,
        account: ProviderAccount = DEFAULT_PROVIDER_ACCOUNT,
        *,
        home: Path | None = None,
    ) -> bool:
        directory = cls.account_dir(account, home=home)
        if not directory.is_dir():
            return False
        if not cls.credential_files:
            return True
        for name in cls.credential_files:
            candidate = directory / name
            try:
                if candidate.is_file() and candidate.stat().st_size > 0:
                    return True
            except (FileNotFoundError, PermissionError):
                continue
        return False

    @classmethod
    def account_label(
        cls,
        account: ProviderAccount = DEFAULT_PROVIDER_ACCOUNT,
        *,
        home: Path | None = None,
    ) -> str:
        del account, home
        return ""

    @classmethod
    def account_labels(
        cls,
        accounts: tuple[ProviderAccount, ...],
        *,
        home: Path | None = None,
    ) -> tuple[AccountLabel, ...]:
        labels: list[AccountLabel] = []
        for account in accounts:
            label = cls.account_label(account, home=home)
            if label:
                labels.append(AccountLabel(account=account, label=label))
        return tuple(labels)

    @classmethod
    def cleanup_unauthenticated(
        cls,
        account: ProviderAccount,
        *,
        had_credentials: bool,
        home: Path | None = None,
    ) -> None:
        """Remove an isolated account directory if sign-in did not complete or sign-out cleared it."""
        if account.is_default or had_credentials:
            return
        if cls.has_credentials(account, home=home):
            return
        shutil.rmtree(cls.account_dir(account, home=home), ignore_errors=True)

    @classmethod
    def list_accounts(cls, home: Path | None = None) -> tuple[ProviderAccount, ...]:
        root = cls.accounts_root(home)
        discovered: list[ProviderAccount] = []
        if cls.has_credentials(DEFAULT_PROVIDER_ACCOUNT, home=home):
            discovered.append(DEFAULT_PROVIDER_ACCOUNT)
        if root.is_dir():
            for child in sorted(root.iterdir(), key=lambda p: p.name):
                if child.is_dir() and child.name != str(DEFAULT_PROVIDER_ACCOUNT):
                    if ProviderAccountText.spelling.fullmatch(child.name):
                        account = ProviderAccount(child.name)
                        if cls.has_credentials(account, home=home):
                            discovered.append(account)
        return tuple(discovered)

    @classmethod
    def prepare(
        cls,
        account: ProviderAccount = DEFAULT_PROVIDER_ACCOUNT,
        *,
        home: Path | None = None,
    ) -> AccountCredentialScope:
        """Materialize isolation layout if needed and return its process scope."""
        if account.is_default:
            return AccountCredentialScope(account=account)
        resolved = cls.resolved_home(home)
        account_dir = cls.accounts_root(resolved) / str(account)
        _ensure_shared_symlinks(account_dir, resolved / cls.default_dir, cls.shared_entries)
        return cls._scope_for(account, resolved, account_dir)

    @classmethod
    @abstractmethod
    def _scope_for(
        cls,
        account: ProviderAccount,
        resolved: Path,
        account_dir: Path,
    ) -> AccountCredentialScope:
        """Build the process credential scope for an already-prepared ``account_dir``."""


class AntigravityAccountStorage(ProviderAccountStorage):
    """Isolates `antigravity-oauth-token` via `agy acp --gemini-dir / --app-data-dir`
    while sharing conversations, annotations, brain, settings, and MCP config."""

    accounts_subdir: ClassVar[Path] = Path(".gemini/antigravity-accounts")
    default_dir: ClassVar[Path] = Path(".gemini/antigravity-cli")
    shared_entries: ClassVar[tuple[str, ...]] = (
        "conversations",
        "annotations",
        "brain",
        "settings.json",
        "mcp",
        "mcp_config.json",
    )
    credential_files: ClassVar[tuple[str, ...]] = ("antigravity-oauth-token",)

    @classmethod
    async def prepare_login(cls, account: ProviderAccount) -> str:
        await retire_account(account)
        if account.is_default:
            external = external_antigravity_pids()
            if external:
                pids = ", ".join(str(pid) for pid in external)
                return (
                    f"[agent-comms] Note: another Antigravity (agy) process is running outside Comms "
                    f"(PIDs: {pids}). Close it before signing into 'default' so it cannot overwrite "
                    f"the refreshed OAuth token, or sign into a named account instead.\r\n"
                )
        return ""

    @classmethod
    def account_label(
        cls,
        account: ProviderAccount = DEFAULT_PROVIDER_ACCOUNT,
        *,
        home: Path | None = None,
    ) -> str:
        token_path = cls.account_dir(account, home=home) / "antigravity-oauth-token"
        if not token_path.is_file():
            return ""
        try:
            parsed = FieldCodec.decode(
                _IdTokenEmailPayload,
                FieldCodec.parse(token_path.read_text(encoding="utf-8")),
            )
        except (FileNotFoundError, PermissionError, json.JSONDecodeError, MalformedRecord):
            return ""
        return parsed.id_token_email.strip()

    @classmethod
    def _scope_for(
        cls,
        account: ProviderAccount,
        resolved: Path,
        account_dir: Path,
    ) -> AccountCredentialScope:
        del account_dir
        gemini_dir = resolved / ".gemini"
        return AccountCredentialScope(
            account=account,
            arguments=(
                "--gemini-dir",
                str(gemini_dir),
                "--app-data-dir",
                f"antigravity-accounts/{account}",
            ),
        )


class EnvDirectoryAccountStorage(ProviderAccountStorage):
    """Isolates a provider's credentials via a config-directory environment variable."""

    env_var: ClassVar[str]

    @classmethod
    def _scope_for(
        cls,
        account: ProviderAccount,
        resolved: Path,
        account_dir: Path,
    ) -> AccountCredentialScope:
        del resolved
        return AccountCredentialScope(
            account=account,
            environment={cls.env_var: str(account_dir)},
        )


class PiAccountStorage(EnvDirectoryAccountStorage):
    """Isolates Pi `auth.json` via `PI_CODING_AGENT_DIR` while sharing models/settings."""

    env_var: ClassVar[str] = "PI_CODING_AGENT_DIR"
    accounts_subdir: ClassVar[Path] = Path(".pi/accounts")
    default_dir: ClassVar[Path] = Path(".pi/agent")
    shared_entries: ClassVar[tuple[str, ...]] = (
        "models.json",
        "settings.json",
        "extensions",
        "skills",
    )
    credential_files: ClassVar[tuple[str, ...]] = ("auth.json",)


class ClaudeCodeAccountStorage(EnvDirectoryAccountStorage):
    """Isolates Claude Code credentials via `CLAUDE_CONFIG_DIR`."""

    env_var: ClassVar[str] = "CLAUDE_CONFIG_DIR"
    accounts_subdir: ClassVar[Path] = Path(".claude-accounts")
    default_dir: ClassVar[Path] = Path(".claude")
    credential_files: ClassVar[tuple[str, ...]] = (".credentials.json",)


class CodexAccountStorage(EnvDirectoryAccountStorage):
    """Isolates Codex credentials via `CODEX_HOME`."""

    env_var: ClassVar[str] = "CODEX_HOME"
    accounts_subdir: ClassVar[Path] = Path(".codex-accounts")
    default_dir: ClassVar[Path] = Path(".codex")
    credential_files: ClassVar[tuple[str, ...]] = ("auth.json",)


class OpenCodeAccountStorage(EnvDirectoryAccountStorage):
    """Isolates OpenCode credentials via `OPENCODE_CONFIG_DIR`."""

    env_var: ClassVar[str] = "OPENCODE_CONFIG_DIR"
    accounts_subdir: ClassVar[Path] = Path(".config/opencode-accounts")
    default_dir: ClassVar[Path] = Path(".config/opencode")
    credential_files: ClassVar[tuple[str, ...]] = ("auth.json",)


@dataclass(frozen=True, slots=True)
class _IdTokenEmailPayload:
    id_token_email: str = ""
