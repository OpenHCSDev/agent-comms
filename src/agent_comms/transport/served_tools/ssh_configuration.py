"""Review OpenSSH inputs without opening a connection or executing config hooks."""

import shlex
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Self

from agent_comms.execution.child_process import BoundedRun
from agent_comms.projects.remote_transport import RemoteWriteTarget, TransportFile
from agent_comms.transport.tool_denial import StorageDenied


@dataclass(frozen=True)
class SshConfiguration:
    client: TransportFile
    configuration: TransportFile
    settings: dict[str, str]
    identity_files: tuple[str, ...]

    @classmethod
    async def capture(cls, alias: str, configuration: Path) -> Self:
        RemoteWriteTarget.from_rsync(f'{alias}:/')
        executable = shutil.which('ssh')
        if executable is None:
            raise StorageDenied('StorageRule: OpenSSH is unavailable')
        client = TransportFile.capture(Path(executable))
        config = TransportFile.capture(configuration)
        for line in config.physical.read_text().splitlines():
            words = shlex.split(line, comments=True)
            if words and words[0].partition('=')[0].lower() in ('include', 'match'):
                raise StorageDenied(
                    'StorageRule: bound transport config must be self-contained (no Include/Match)'
                )
        result = await BoundedRun.run(
            (str(client.path), '-G', '-F', str(config.path), alias), timeout=30,
        )
        result.outcome.require_success(
            lambda: StorageDenied('StorageRule: OpenSSH could not read the transport config')
        )
        entries = tuple(line.split(' ', 1) for line in result.stdout.decode().splitlines())
        settings = dict(entries)
        extra_effects = (
            'controlpath', 'localforward', 'remoteforward', 'dynamicforward',
            'knownhostscommand', 'localcommand', 'remotecommand',
        )
        if any(key in settings and settings[key] != 'none' for key in extra_effects):
            raise StorageDenied(
                'StorageRule: bound SSH config must not add sockets, forwarding or commands'
            )
        if (
            settings['permitlocalcommand'] != 'no'
            or settings['forwardagent'] != 'no'
            or settings['forwardx11'] != 'no'
            or settings['canonicalizehostname'] != 'false'
        ):
            raise StorageDenied(
                'StorageRule: bound SSH config needs no local commands, agent/X11 forwarding '
                'or hostname rewriting'
            )
        return cls(client, config, settings, tuple(value for key, value in entries if key == 'identityfile'))
