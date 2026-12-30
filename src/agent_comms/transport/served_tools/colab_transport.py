"""Host-only Colab resolution; wire readers never import the provider SDK."""

import getopt
import shlex
from pathlib import Path
from typing import ClassVar, Self

from colab_cli.state import StateStore

from python_introspect.nominal.served_declaration import ServesDeclaration
from agent_comms.projects import remote_transport
from agent_comms.projects.remote_transport import (
    InstalledColabProgram,
    TransportInput,
)
from agent_comms.transport.served_tools.ssh_configuration import SshConfiguration
from agent_comms.transport.tool_declaration import StorageDenied


class ColabTransport(remote_transport.ColabTransport, metaclass=ServesDeclaration):
    """The declared binding as the native host that validates it sees it."""

    provider_package: ClassVar[str] = StateStore.__module__.partition(".")[0]

    @classmethod
    async def capture(
        cls, store: Path, name: str, endpoint: str, alias: str, configuration: Path
    ) -> Self:
        reference = TransportInput.capture(store)
        reviewed = await SshConfiguration.capture(alias, configuration)
        settings = reviewed.settings
        if shlex.split(settings['userknownhostsfile']) != ['/dev/null']:
            raise StorageDenied('StorageRule: Colab transport needs UserKnownHostsFile /dev/null')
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
        binding = cls(
            reference, name, endpoint, program, identities=identities,
            alias=alias, client=reviewed.client, configuration=reviewed.configuration,
            connection=reviewed.connection,
        )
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
        self.require_ssh_inputs()
        self.program.require_current(self.provider_package)
        self.store.require_current()
        session = StateStore(str(self.store.path)).get(self.name)
        if session is None or session.name != self.name or session.endpoint != self.endpoint:
            raise StorageDenied(
                "StorageRule: canonical existing session is absent or no longer matches this binding"
            )
