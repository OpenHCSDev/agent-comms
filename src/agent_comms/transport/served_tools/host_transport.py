"""Native validation for ordinary, key-authenticated SSH hosts."""

import shlex
from pathlib import Path
from typing import Self

from python_introspect.nominal.served_declaration import ServesDeclaration

from agent_comms.projects import remote_transport
from agent_comms.projects.remote_transport import TransportFile, TransportInput
from agent_comms.transport.served_tools.ssh_configuration import SshConfiguration
from agent_comms.transport.tool_declaration import StorageDenied


class HostTransport(remote_transport.HostTransport, metaclass=ServesDeclaration):
    """An existing host using reviewed OpenSSH inputs, never a provider session."""

    @classmethod
    async def capture(cls, alias: str, configuration: Path) -> Self:
        reviewed = await SshConfiguration.capture(alias, configuration)
        settings = reviewed.settings
        if any(settings.get(key, 'none') != 'none' for key in ('proxycommand', 'proxyjump')):
            raise StorageDenied('StorageRule: ordinary host transport cannot run a proxy')
        if (
            settings['batchmode'] != 'yes'
            or settings['identitiesonly'] != 'yes'
            or settings['identityagent'] != 'none'
            or settings.get('pkcs11provider', 'none') != 'none'
            or settings.get('certificatefile', 'none') != 'none'
            or settings['securitykeyprovider'] != 'internal'
            or settings['preferredauthentications'] != 'publickey'
            or settings['stricthostkeychecking'] != 'true'
            or settings['updatehostkeys'] != 'false'
            or settings['checkhostip'] != 'no'
            or settings['verifyhostkeydns'] != 'false'
            or settings['addkeystoagent'] != 'false'
            or settings['forkafterauthentication'] != 'no'
            or shlex.split(settings['globalknownhostsfile']) != ['/dev/null']
        ):
            raise StorageDenied(
                'StorageRule: ordinary host transport needs batch key-only authentication, '
                'no agent or external key provider, strict known-host checking without updates, '
                'and GlobalKnownHostsFile /dev/null'
            )
        identity_paths = tuple(Path(value).expanduser() for value in reviewed.identity_files)
        known_paths = tuple(Path(value).expanduser() for value in shlex.split(settings['userknownhostsfile']))
        if not identity_paths or not known_paths or any(
            not path.is_absolute() for path in (*identity_paths, *known_paths)
        ):
            raise StorageDenied('StorageRule: host identities and known-host files need absolute paths')
        binding = cls(
            hostname=settings['hostname'], user=settings['user'], port=int(settings['port']),
            identities=tuple(TransportInput.capture(path) for path in identity_paths),
            known_hosts=tuple(TransportFile.capture(path) for path in known_paths),
            alias=alias, client=reviewed.client, configuration=reviewed.configuration,
            connection=reviewed.connection,
        )
        binding.require_current()
        return binding

    async def require_configuration(self) -> None:
        observed = await self.capture(self.alias, self.configuration.path)
        if observed != self:
            raise StorageDenied('StorageRule: supplied host transport differs from its resolved inputs')

    def require_current(self) -> None:
        self.require_ssh_inputs()
        for known in self.known_hosts:
            known.require_current()
