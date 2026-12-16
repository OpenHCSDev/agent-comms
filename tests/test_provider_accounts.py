"""Tests for nominal provider accounts, credential isolation, and account-keyed ACP pooling."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from agent_comms.execution.antigravity_acp_process import AntigravityAcpPool
from agent_comms.execution.native_arguments import AntigravityProvider, ModelProvider
from agent_comms.execution.provider_account import (
    AntigravityAccountStorage,
    ClaudeCodeAccountStorage,
    CodexAccountStorage,
    DEFAULT_PROVIDER_ACCOUNT,
    PiAccountStorage,
    ProviderAccount,
    SignInAction,
    SignOutAction,
)
from agent_comms.installer.cli_model_settings import AntigravityModelSettings, CliModelSettings
from agent_comms.nominal.field_codec import FieldCodec
from agent_comms.transport.provider_login_wire import LoginGeometry, OpenProviderLogin


def test_antigravity_account_storage_symlinks_shared_dirs_and_isolates_token(tmp_path: Path) -> None:
    default_home = tmp_path / ".gemini" / "antigravity-cli"
    (default_home / "conversations").mkdir(parents=True)
    (default_home / "brain").mkdir(parents=True)
    (default_home / "settings.json").write_text("{}", encoding="utf-8")
    (default_home / "antigravity-oauth-token").write_text("secret-default", encoding="utf-8")

    default_scope = AntigravityAccountStorage.prepare(DEFAULT_PROVIDER_ACCOUNT, home=tmp_path)
    assert default_scope.arguments == ()
    assert default_scope.environment == {}

    work = ProviderAccount("work")
    work_scope = AntigravityAccountStorage.prepare(work, home=tmp_path)
    assert work_scope.arguments == (
        "--gemini-dir",
        str(tmp_path / ".gemini"),
        "--app-data-dir",
        "antigravity-accounts/work",
    )
    work_dir = tmp_path / ".gemini" / "antigravity-accounts" / "work"
    assert (work_dir / "conversations").is_symlink()
    assert (work_dir / "conversations").resolve() == (default_home / "conversations").resolve()
    assert (work_dir / "brain").is_symlink()
    assert (work_dir / "settings.json").is_symlink()
    assert not (work_dir / "antigravity-oauth-token").exists()

    # Unauthenticated isolated account must not appear until credentials exist
    assert AntigravityAccountStorage.list_accounts(home=tmp_path) == (DEFAULT_PROVIDER_ACCOUNT,)

    # Cleanup removes incomplete sign-in directory
    AntigravityAccountStorage.cleanup_unauthenticated(work, had_credentials=False, home=tmp_path)
    assert not work_dir.exists()

    # Once credentials are written, account appears with its OAuth email label
    AntigravityAccountStorage.prepare(work, home=tmp_path)
    (work_dir / "antigravity-oauth-token").write_text(
        '{"token": "tok", "id_token_email": "work@example.com"}',
        encoding="utf-8",
    )
    accounts = AntigravityAccountStorage.list_accounts(home=tmp_path)
    assert accounts == (DEFAULT_PROVIDER_ACCOUNT, work)
    labels = AntigravityAccountStorage.account_labels(accounts, home=tmp_path)
    assert any(entry.account == work and entry.label == "work@example.com" for entry in labels)
    # Cleanup preserves authenticated directories
    AntigravityAccountStorage.cleanup_unauthenticated(work, had_credentials=False, home=tmp_path)
    assert work_dir.is_dir()


def test_env_directory_account_storages_isolate_credentials(tmp_path: Path) -> None:
    pi_default = tmp_path / ".pi" / "agent"
    pi_default.mkdir(parents=True)
    (pi_default / "models.json").write_text("{}", encoding="utf-8")
    (pi_default / "auth.json").write_text("secret", encoding="utf-8")

    alt = ProviderAccount("alt")
    pi_scope = PiAccountStorage.prepare(alt, home=tmp_path)
    assert pi_scope.environment == {"PI_CODING_AGENT_DIR": str(tmp_path / ".pi" / "accounts" / "alt")}
    assert (tmp_path / ".pi" / "accounts" / "alt" / "models.json").is_symlink()
    assert not (tmp_path / ".pi" / "accounts" / "alt" / "auth.json").exists()

    cc_scope = ClaudeCodeAccountStorage.prepare(alt, home=tmp_path)
    assert cc_scope.environment == {"CLAUDE_CONFIG_DIR": str(tmp_path / ".claude-accounts" / "alt")}

    codex_scope = CodexAccountStorage.prepare(alt, home=tmp_path)
    assert codex_scope.environment == {"CODEX_HOME": str(tmp_path / ".codex-accounts" / "alt")}


def test_antigravity_provider_login_process_passes_account_flags(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    cmd_default, _ = AntigravityProvider.login_process(None, {}, account=DEFAULT_PROVIDER_ACCOUNT, action=SignInAction)
    assert cmd_default[1:] == ("acp", "--login")

    work = ProviderAccount("work")
    cmd_work, _ = AntigravityProvider.login_process(None, {}, account=work, action=SignInAction)
    assert cmd_work[1:3] == ("acp", "--gemini-dir")
    assert "--app-data-dir" in cmd_work
    assert "antigravity-accounts/work" in cmd_work
    assert cmd_work[-1] == "--login"

    cmd_logout, _ = AntigravityProvider.login_process(None, {}, account=DEFAULT_PROVIDER_ACCOUNT, action=SignOutAction)
    assert cmd_logout[1:] == ("logout",)


def test_open_provider_login_wire_roundtrip() -> None:
    opening = OpenProviderLogin(
        provider="antigravity",
        geometry=LoginGeometry(120, 40),
        account=ProviderAccount("backup"),
        action="login",
    )
    encoded = FieldCodec.encode(opening)
    decoded = FieldCodec.decode(OpenProviderLogin, encoded)
    assert decoded == opening


def test_antigravity_acp_pool_keys_by_runner_and_account_and_retires_selectively(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))

    class DummyRunner:
        pass

    runner = DummyRunner()
    work = ProviderAccount("work")
    proc_default = AntigravityAcpPool.for_runner(runner, account=DEFAULT_PROVIDER_ACCOUNT)
    proc_work = AntigravityAcpPool.for_runner(runner, account=work)
    assert proc_default is not proc_work
    assert AntigravityAcpPool.for_runner(runner, account=work) is proc_work
    assert "antigravity-accounts/work" in proc_work._command

    retired = asyncio.run(AntigravityAcpPool.retire_account(work))
    assert retired == 1
    assert AntigravityAcpPool.for_runner(runner, account=DEFAULT_PROVIDER_ACCOUNT) is proc_default
    assert AntigravityAcpPool.for_runner(runner, account=work) is not proc_work


def test_cli_model_settings_carries_default_account() -> None:
    assert CliModelSettings().account == DEFAULT_PROVIDER_ACCOUNT
    assert AntigravityModelSettings().account == DEFAULT_PROVIDER_ACCOUNT
    assert AntigravityModelSettings(account=ProviderAccount("backup")).account == ProviderAccount("backup")
