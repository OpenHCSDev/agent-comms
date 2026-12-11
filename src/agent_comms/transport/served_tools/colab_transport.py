"""Host-only Colab resolution; wire readers never import the provider SDK."""

import getopt
import shlex
import shutil
from pathlib import Path
from typing import ClassVar, Self

from colab_cli.state import StateStore

from agent_comms.execution.child_process import BoundedRun
from agent_comms.nominal.served_declaration import ServesDeclaration
from agent_comms.projects import remote_transport
from agent_comms.projects.remote_transport import (
    InstalledColabProgram,
    RemoteWriteTarget,
    TransportFile,
    TransportInput,
)
from agent_comms.transport.tool_denial import StorageDenied


class ColabTransport(remote_transport.ColabTransport, metaclass=ServesDeclaration):
    """The declared binding as the native host that validates it sees it."""

    provider_package: ClassVar[str] = StateStore.__module__.partition(".")[0]

    @classmethod
    async def capture(
        cls, store: Path, name: str, endpoint: str, alias: str, configuration: Path
    ) -> Self:
        RemoteWriteTarget.from_rsync(f"{alias}:/")
        reference = TransportInput.capture(store)
        executable = shutil.which("ssh")
        if executable is None:
            raise StorageDenied("StorageRule: OpenSSH is unavailable")
        client = TransportFile.capture(Path(executable))
        config = TransportFile.capture(configuration)
        # Includes and Match exec can change or execute the resolution itself.
        for line in config.physical.read_text().splitlines():
            words = shlex.split(line, comments=True)
            if words and words[0].partition("=")[0].lower() in ("include", "match"):
                raise StorageDenied(
                    "StorageRule: bound transport config must be self-contained (no Include/Match)"
                )
        result = await BoundedRun.run(
            (str(client.path), "-G", "-F", str(config.path), alias), timeout=30,
        )
        result.outcome.require_success(
            lambda: StorageDenied("StorageRule: OpenSSH could not read the transport config")
        )
        settings = dict(line.split(" ", 1) for line in result.stdout.decode().splitlines())
        extra_effects = (
            "controlpath", "localforward", "remoteforward", "dynamicforward",
            "knownhostscommand", "localcommand", "remotecommand",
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
        program = InstalledColabProgram.capture(Path(proxy[0]), cls.provider_package)
        try:
            options, arguments = getopt.gnu_getopt(
                proxy[1:], "",
                ("config=", "session=", "proxy-mode", "colab-internal-mode=", "identity="),
            )
        except getopt.GetoptError:
            raise StorageDenied("StorageRule: unsupported Colab proxy option") from None
        values = dict(options)
        if len(values) != len(options) or arguments != ["ssh"]:
            raise StorageDenied(
                "StorageRule: transport proxy must be one Colab SSH command without duplicate options"
            )
        if (
            set(values) - {"--identity"}
            != {"--config", "--session", "--proxy-mode", "--colab-internal-mode"}
            or values["--colab-internal-mode"] != "cmd"
            or values["--session"] != name
            or not Path(values["--config"]).is_absolute()
            or Path(values["--config"]).absolute() != reference.path
            or Path(values["--config"]).resolve() != reference.physical
        ):
            raise StorageDenied(
                "StorageRule: proxy must resolve the same store/session in existing-session cmd mode"
            )
        identity_paths = tuple(Path(value) for option, value in options if option == "--identity")
        if any(not path.is_absolute() for path in identity_paths):
            raise StorageDenied("StorageRule: an explicit Colab identity needs an absolute key path")
        identities = tuple(TransportInput.capture(path) for path in identity_paths)
        binding = cls(reference, name, endpoint, alias, client, config, program, identities)
        binding.require_current()
        return binding

    async def require_configuration(self) -> None:
        """Recapture incoming scope data, rather than trusting its claimed witnesses."""
        observed = await self.capture(
            self.store.path, self.name, self.endpoint, self.alias, self.configuration.path
        )
        if observed != self:
            raise StorageDenied("StorageRule: supplied transport is not the currently resolved binding")

    def require_current(self) -> None:
        self.client.require_current()
        self.configuration.require_current()
        self.program.require_current(self.provider_package)
        self.store.require_current()
        for identity in self.identities:
            identity.require_current()
        session = StateStore(str(self.store.path)).get(self.name)
        if session is None or session.name != self.name or session.endpoint != self.endpoint:
            raise StorageDenied(
                "StorageRule: canonical existing session is absent or no longer matches this binding"
            )
