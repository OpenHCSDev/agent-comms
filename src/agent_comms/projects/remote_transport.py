"""Existing-session transport identity; credentials stay in the provider's store."""

from __future__ import annotations

import getopt
import hashlib
import re
import shlex
import shutil
import sys
from abc import ABC, abstractmethod
from base64 import urlsafe_b64encode
from dataclasses import dataclass
from importlib.metadata import FileHash, distribution, distributions, packages_distributions
from pathlib import Path, PurePosixPath
from typing import Self

from colab_cli.state import StateStore

from agent_comms.execution.child_process import BoundedRun
from agent_comms.execution.context_provenance import Sha256Digest
from agent_comms.transport.tool_denial import StorageDenied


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
    def capture(cls, path: Path) -> InstalledColabProgram:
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
        package = StateStore.__module__.partition(".")[0]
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

    def require_current(self) -> None:
        if self.capture(self.command.path) != self:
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


@dataclass(frozen=True)
class ColabTransport:
    """One existing canonical session and a reviewed resolver-only OpenSSH config."""

    store: TransportInput
    name: str
    endpoint: str
    alias: str
    client: TransportFile
    configuration: TransportFile
    program: InstalledColabProgram
    identities: tuple[TransportInput, ...] = ()

    @classmethod
    async def capture(
        cls, store: Path, name: str, endpoint: str, alias: str, configuration: Path
    ) -> ColabTransport:
        RemoteWriteTarget.from_rsync(f"{alias}:/")
        reference = TransportInput.capture(store)
        executable = shutil.which("ssh")
        if executable is None:
            raise StorageDenied("StorageRule: OpenSSH is unavailable")
        client = TransportFile.capture(Path(executable))
        config = TransportFile.capture(configuration)
        # Includes and Match blocks can change the effective connection without
        # changing this file, and Match exec can run during the query itself.
        for line in config.physical.read_text().splitlines():
            words = shlex.split(line, comments=True)
            if words and words[0].partition("=")[0].lower() in ("include", "match"):
                raise StorageDenied(
                    "StorageRule: bound transport config must be self-contained (no Include/Match)"
                )
        result = await BoundedRun.run(
            (str(client.path), "-G", "-F", str(config.path), alias),
            timeout=30,
        )
        result.outcome.require_success(
            lambda: StorageDenied("StorageRule: OpenSSH could not read the transport config")
        )
        settings = dict(line.split(" ", 1) for line in result.stdout.decode().splitlines())
        # OpenSSH omits unset optional commands and sockets. The provider's
        # authenticated ephemeral bridge must not add local writes or forwards.
        extra_effects = (
            "controlpath",
            "localforward",
            "remoteforward",
            "dynamicforward",
            "knownhostscommand",
            "localcommand",
            "remotecommand",
        )
        if any(key in settings and settings[key] != "none" for key in extra_effects):
            raise StorageDenied(
                "StorageRule: bound SSH config must not add sockets, forwarding or commands"
            )
        if (
            settings["permitlocalcommand"] != "no"
            or settings["forwardagent"] != "no"
            or settings["forwardx11"] != "no"
            or settings["canonicalizehostname"] != "false"
            or shlex.split(settings["userknownhostsfile"]) != ["/dev/null"]
        ):
            raise StorageDenied(
                "StorageRule: bound SSH config needs no local commands, agent/X11 forwarding "
                "or hostname rewriting, and UserKnownHostsFile /dev/null"
            )
        if "proxycommand" not in settings:
            raise StorageDenied(
                "StorageRule: Colab transport needs its existing-session ProxyCommand"
            )
        proxy_command = settings["proxycommand"]
        proxy = shlex.split(proxy_command)
        if not proxy:
            raise StorageDenied(
                "StorageRule: Colab transport needs its existing-session ProxyCommand"
            )
        if "%" in proxy_command or proxy_command != shlex.join(proxy):
            raise StorageDenied(
                "StorageRule: ProxyCommand needs literal canonical shell quoting "
                "without SSH token expansion"
            )
        program = InstalledColabProgram.capture(Path(proxy[0]))
        try:
            options, arguments = getopt.gnu_getopt(
                proxy[1:],
                "",
                ("config=", "session=", "proxy-mode", "colab-internal-mode=", "identity="),
            )
        except getopt.GetoptError:
            raise StorageDenied("StorageRule: unsupported Colab proxy option") from None
        values = dict(options)
        if len(values) != len(options) or arguments != ["ssh"]:
            raise StorageDenied(
                "StorageRule: transport proxy must be one Colab SSH command "
                "without duplicate options"
            )
        if (
            set(values) - {"--identity"} != {"--config", "--session", "--proxy-mode", "--colab-internal-mode"}
            or values["--colab-internal-mode"] != "cmd"
            or values["--session"] != name
            or not Path(values["--config"]).is_absolute()
            or Path(values["--config"]).absolute() != reference.path
            or Path(values["--config"]).resolve() != reference.physical
        ):
            raise StorageDenied(
                "StorageRule: proxy must resolve the same store/session "
                "in existing-session cmd mode"
            )
        identity_paths = tuple(Path(value) for option, value in options if option == '--identity')
        if any(not path.is_absolute() for path in identity_paths):
            raise StorageDenied('StorageRule: an explicit Colab identity needs an absolute key path')
        identities = tuple(TransportInput.capture(path) for path in identity_paths)
        binding = cls(reference, name, endpoint, alias, client, config, program, identities)
        binding.require_current()
        return binding

    async def require_configuration(self) -> None:
        """Validate supplied scope data at acceptance, not a planner's claimed witness."""
        observed = await self.capture(
            self.store.path, self.name, self.endpoint, self.alias, self.configuration.path
        )
        if observed != self:
            raise StorageDenied(
                "StorageRule: supplied transport is not the currently resolved binding"
            )

    def require_current(self) -> None:
        self.client.require_current()
        self.configuration.require_current()
        self.program.require_current()
        self.store.require_current()
        for identity in self.identities:
            identity.require_current()
        session = StateStore(str(self.store.path)).get(self.name)
        if session is None or session.name != self.name or session.endpoint != self.endpoint:
            raise StorageDenied(
                "StorageRule: canonical existing session is absent "
                "or no longer matches this binding"
            )

    def require_shell(self, shell: tuple[str, ...], cwd: Path) -> None:
        if len(shell) != 3 or shell[1] != "-F":
            raise StorageDenied(
                "StorageRule: use exactly ssh -F with the reviewed transport config"
            )
        executable = shutil.which(shell[0])
        if executable is None or Path(executable).resolve() != self.client.physical:
            raise StorageDenied("StorageRule: rsync selected a different OpenSSH executable")
        if (cwd / shell[2]).expanduser().resolve() != self.configuration.physical:
            raise StorageDenied("StorageRule: rsync selected a different transport config")
        self.require_current()


class RemoteTransportAuthority(ABC):
    """The operation scope, not an SSH alias roster, owns permitted receiver paths."""

    transport: ColabTransport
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

    @abstractmethod
    def remote_authorities(self) -> tuple[RemoteTransportAuthority, ...]: ...
