"""Transport wire values and shared file witnesses, without provider imports."""

from __future__ import annotations

import hashlib
import os
import re
import shlex
import shutil
import stat
import sys
from abc import ABC, abstractmethod
from base64 import urlsafe_b64encode
from dataclasses import dataclass
from importlib.metadata import FileHash, distribution, distributions, packages_distributions
from pathlib import Path, PurePosixPath
from typing import Self

from metaclass_registry.declared_family import DeclaredFamily

from agent_comms.execution.context_provenance import Sha256Digest
from agent_comms.transport.tool_declaration import StorageDenied


@dataclass(frozen=True)
class TransportInput:
    """The selected file reference and its resolved location; detect alias retargets."""

    path: Path
    physical: Path

    @classmethod
    def capture(cls, path: Path) -> Self:
        reference = path.expanduser().absolute()
        try:
            physical = reference.resolve(strict=True)
        except FileNotFoundError:
            raise StorageDenied(f"StorageRule: transport input is absent: {reference}") from None
        if not physical.is_file():
            raise StorageDenied("StorageRule: a transport input must be an existing regular file")
        return cls.from_physical(reference, physical)

    @classmethod
    def from_physical(cls, path: Path, physical: Path) -> Self:
        return cls(path=path, physical=physical)

    def require_current(self) -> None:
        if self.capture(self.path) != self:
            raise StorageDenied(f"StorageRule: transport input changed: {self.path}")


@dataclass(frozen=True)
class TransportFile(TransportInput, Sha256Digest):
    """Configuration and program inputs also bind the reviewed bytes."""

    @classmethod
    def from_physical(cls, path: Path, physical: Path) -> Self:
        with physical.open("rb") as stream:
            return cls(
                path=path,
                physical=physical,
                sha256=hashlib.file_digest(stream, "sha256").hexdigest(),
            )


@dataclass(frozen=True)
class TransportSocket:
    """One owner-only Unix socket incarnation, not merely its reusable path."""

    path: Path
    physical: Path
    device: int
    inode: int
    owner: int

    @classmethod
    def capture(cls, path: Path) -> Self:
        reference = path.expanduser().absolute()
        try:
            physical = reference.resolve(strict=True)
            observed = physical.stat()
        except FileNotFoundError:
            raise StorageDenied(f"StorageRule: SSH control socket is absent: {reference}") from None
        if not stat.S_ISSOCK(observed.st_mode):
            raise StorageDenied("StorageRule: SSH ControlPath must resolve to a Unix socket")
        if observed.st_uid != os.getuid() or observed.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
            raise StorageDenied(
                "StorageRule: SSH control socket must be owned by Core without group/other writes"
            )
        return cls(reference, physical, observed.st_dev, observed.st_ino, observed.st_uid)

    def require_current(self) -> None:
        if self.capture(self.path) != self:
            raise StorageDenied(f"StorageRule: SSH control socket changed: {self.path}")


@dataclass(frozen=True)
class InstalledColabProgram:
    """Bind the provider's installed package, not just its tiny console launcher."""

    command: TransportFile
    manifest: TransportFile
    interpreter: TransportFile
    environment: TransportFile

    @staticmethod
    def require_recorded(file: TransportFile, recorded: FileHash | None) -> None:
        digest = urlsafe_b64encode(bytes.fromhex(file.sha256)).decode("ascii").rstrip("=")
        if recorded is None or recorded.mode != "sha256" or recorded.value != digest:
            raise StorageDenied(
                "StorageRule: Colab program differs from the canonical installed package"
            )

    @classmethod
    def capture(cls, path: Path, package: str) -> InstalledColabProgram:
        if not path.is_absolute():
            raise StorageDenied(
                "StorageRule: ProxyCommand must name the installed Colab executable "
                "by absolute path"
            )
        command = TransportFile.capture(path)
        interpreter = TransportFile.capture(command.physical.parent / "python")
        environment = TransportFile.capture(command.physical.parent.parent / "pyvenv.cfg")
        with command.physical.open() as stream:
            shebang = stream.readline().rstrip("\n")
        if (
            shebang != f"#!{interpreter.path}"
            or interpreter.physical != Path(sys.executable).resolve()
        ):
            raise StorageDenied(
                "StorageRule: Colab launcher needs its adjacent virtualenv Python matching Core"
            )
        owners = packages_distributions()[package]
        if len(owners) != 1:
            raise StorageDenied(
                "StorageRule: the canonical Colab SDK has ambiguous installed ownership"
            )
        canonical = distribution(owners[0])
        sites = command.physical.parent.parent.glob("lib/python*/site-packages")
        providers = tuple(
            provider
            for provider in distributions(path=tuple(map(str, sites)))
            if provider.metadata["Name"] == canonical.metadata["Name"]
        )
        if len(providers) != 1 or providers[0].version != canonical.version:
            raise StorageDenied(
                "StorageRule: ProxyCommand must use the same installed canonical Colab SDK version"
            )
        provider = providers[0]
        files = provider.files
        if files is None:
            raise StorageDenied(
                "StorageRule: editable or unrecorded Colab programs are not admitted"
            )
        commands = tuple(
            item
            for item in files
            if item.name == "colab"
            and Path(provider.locate_file(item)).resolve() == command.physical
        )
        manifests = tuple(item for item in files if item.name == "RECORD")
        if len(commands) != 1 or len(manifests) != 1:
            raise StorageDenied(
                "StorageRule: Colab package must own the selected executable "
                "and its installation record"
            )
        cls.require_recorded(command, commands[0].hash)
        canonical_files = canonical.files
        if canonical_files is None:
            raise StorageDenied("StorageRule: canonical Colab SDK needs its installation record")
        library = tuple(
            item for item in canonical_files if item.parts[0] == package and item.hash is not None
        )
        if not library:
            raise StorageDenied("StorageRule: canonical Colab SDK has no recorded package files")
        for item in library:
            cls.require_recorded(TransportFile.capture(Path(provider.locate_file(item))), item.hash)
        return cls(
            command,
            TransportFile.capture(Path(provider.locate_file(manifests[0]))),
            interpreter,
            environment,
        )

    def require_current(self, package: str) -> None:
        if self.capture(self.command.path, package) != self:
            raise StorageDenied("StorageRule: installed Colab program or environment changed")


@dataclass(frozen=True)
class RemoteWriteTarget:
    """A remote SSH host and path, never a local filesystem Path."""

    host: str
    path: PurePosixPath

    @classmethod
    def from_rsync(cls, value: str) -> RemoteWriteTarget:
        host, separator, path = value.partition(":")
        if (
            not separator
            or value.startswith("rsync://")
            or re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", host) is None
            or re.fullmatch(r"/[A-Za-z0-9_./+\-]*", path) is None
        ):
            raise StorageDenied(
                "StorageRule: use one SSH alias:/absolute/path without shell syntax; "
                "daemon, IPv6 and user overrides are unsupported"
            )
        selected = PurePosixPath(path)
        if not selected.is_absolute() or ".." in selected.parts:
            raise StorageDenied(
                "StorageRule: remote destinations must be absolute without parent traversal"
            )
        return cls(host, selected)


class RemoteTransport(DeclaredFamily, affix="Transport"):
    """Provider-free declarations; native implementations serve the same wire identity."""


class SshConnection(DeclaredFamily, affix="SshConnection"):
    """How one admitted SSH command reaches its host."""

    def require_current(self) -> None:
        """Recheck any connection-specific identity before an invocation."""

    @abstractmethod
    def require_shell(self, transport: SshTransport, shell: tuple[str, ...], cwd: Path) -> None:
        """Require the command form that provides this connection guarantee."""

    def instructions(self, transport: SshTransport) -> tuple[str, ...]:
        return ()


@dataclass(frozen=True, slots=True)
class DirectSshConnection(SshConnection):
    """Open the connection declared by the reviewed configuration."""

    def require_shell(self, transport: SshTransport, shell: tuple[str, ...], cwd: Path) -> None:
        transport.require_config_shell(shell, cwd)


@dataclass(frozen=True, slots=True)
class ExistingControlMasterSshConnection(SshConnection):
    """Use one captured multiplexing master; never fall back to a new connection."""

    socket: TransportSocket

    def require_current(self) -> None:
        self.socket.require_current()

    def proxy_command(self, transport: SshTransport) -> str:
        return shlex.join(
            (
                str(transport.client.path),
                "-F",
                str(transport.configuration.path),
                "-S",
                str(self.socket.path),
                "-O",
                "proxy",
                transport.alias,
            )
        )

    def require_shell(self, transport: SshTransport, shell: tuple[str, ...], cwd: Path) -> None:
        if len(shell) != 5 or shell[3:] != ("-o", f"ProxyCommand={self.proxy_command(transport)}"):
            raise StorageDenied(
                "StorageRule: existing-master SSH needs its fail-closed ProxyCommand"
            )
        transport.require_config_shell(shell[:3], cwd)

    def instructions(self, transport: SshTransport) -> tuple[str, ...]:
        proxy = shlex.quote(f"ProxyCommand={self.proxy_command(transport)}")
        return (
            f"Existing SSH master: {self.socket.path}; transport shell "
            f"ssh -F {shlex.quote(str(transport.configuration.path))} -o {proxy}",
        )


@dataclass(frozen=True, kw_only=True)
class SshTransport(RemoteTransport, declared_name=None):
    """A reviewed OpenSSH executable, alias and self-contained configuration."""

    alias: str
    client: TransportFile
    configuration: TransportFile
    connection: SshConnection
    identities: tuple[TransportInput, ...] = ()

    def require_ssh_inputs(self) -> None:
        self.client.require_current()
        self.configuration.require_current()
        self.connection.require_current()
        for identity in self.identities:
            identity.require_current()

    async def require_configuration(self) -> None:
        raise StorageDenied("StorageRule: transport validation requires the native served implementation")

    def require_current(self) -> None:
        raise StorageDenied("StorageRule: transport validation requires the native served implementation")

    def require_config_shell(self, shell: tuple[str, ...], cwd: Path) -> None:
        if len(shell) != 3 or shell[1] != "-F":
            raise StorageDenied(
                "StorageRule: use exactly ssh -F with the reviewed transport config"
            )
        executable = shutil.which(shell[0])
        if executable is None or Path(executable).resolve() != self.client.physical:
            raise StorageDenied("StorageRule: command selected a different OpenSSH executable")
        if (cwd / shell[2]).expanduser().resolve() != self.configuration.physical:
            raise StorageDenied("StorageRule: command selected a different transport config")
        self.require_current()

    def require_shell(self, shell: tuple[str, ...], cwd: Path) -> None:
        self.connection.require_shell(self, shell, cwd)

    def instructions(self) -> tuple[str, ...]:
        return (
            f'Remote SSH alias: {self.alias}; configuration {self.configuration.path}',
            *self.connection.instructions(self),
        )


@dataclass(frozen=True)
class HostTransport(SshTransport):
    """An ordinary SSH host, with pinned configuration, identities and known hosts."""

    hostname: str
    user: str
    port: int
    known_hosts: tuple[TransportFile, ...]

    def instructions(self) -> tuple[str, ...]:
        return (f'Remote host: {self.user}@{self.hostname}:{self.port}', *super().instructions())


@dataclass(frozen=True)
class ColabTransport(SshTransport):
    """One existing canonical session and a reviewed resolver-only OpenSSH config."""

    store: TransportInput
    name: str
    endpoint: str
    program: InstalledColabProgram

    def instructions(self) -> tuple[str, ...]:
        return (
            f'Remote session: {self.name} at {self.endpoint}; canonical store {self.store.path}',
            *super().instructions(),
        )


class RemoteTransportAuthority(ABC):
    """The operation scope, not an SSH alias roster, owns permitted receiver paths."""

    transport: SshTransport
    targets: tuple[Path, ...]

    def admits_remote(self, target: RemoteWriteTarget) -> bool:
        return target.host == self.transport.alias and any(
            target.path.is_relative_to(PurePosixPath(path)) for path in self.targets
        )

    def require_remote(self, target: RemoteWriteTarget, shell: tuple[str, ...], cwd: Path) -> None:
        if not self.admits_remote(target):
            raise StorageDenied(
                "StorageRule: receiver is outside this operation transport and remote roots"
            )
        self.transport.require_shell(shell, cwd)

    def admits_command(self, host: str, command: str) -> bool:
        return False

    def require_command(self, host: str, command: str, shell: tuple[str, ...], cwd: Path) -> None:
        raise StorageDenied('StorageRule: this transport scope grants rsync, not remote execution')

    @abstractmethod
    def remote_authorities(self) -> tuple[RemoteTransportAuthority, ...]: ...
