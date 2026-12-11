# Existing SSH host transport

An ordinary authorized host uses `HostTransport` with the same held `RemoteCommandOperationScope` and rsync path described in [Existing Colab transport](existing-colab-transport.md). It does not borrow a Colab session or grant another installer permission. The existing operation owner still runs the update and its actual installed-child checks.

Use a self-contained config, without Include, Match, proxies, extra commands, forwarding or control sockets. For example:

```text
Host APPROVED_ALIAS
    HostName APPROVED_HOSTNAME
    User APPROVED_USER
    Port 22
    IdentityFile /absolute/existing/key
    IdentityAgent none
    IdentitiesOnly yes
    BatchMode yes
    PreferredAuthentications publickey
    StrictHostKeyChecking yes
    UpdateHostKeys no
    UserKnownHostsFile /absolute/existing/known_hosts
    GlobalKnownHostsFile /dev/null
```

Keep the existing keys and known-host trust; do not copy credentials, discover a new host key during this operation, or disable checking. External key providers and explicit certificates are unsupported. OpenSSH resolves the config without connecting; Core records its hostname, user, port, client/config witnesses, identity references and known-host file witnesses. It checks those again before use. Identity bytes remain credential-owned and are not stored or hashed in the scope.

Build the transport in the matching native Core environment:

```python
import asyncio
from pathlib import Path
from agent_comms.transport.served_tools.host_transport import HostTransport

transport = asyncio.run(HostTransport.capture(
    alias='APPROVED_ALIAS',
    configuration=Path('/absolute/reviewed-host.config'),
))
```

Build and record the operation through the existing declared classes and supported create/correct route in the linked recipe. Put the actual update and verification command bodies in `commands`, and the actual upload roots in `targets`. Use `ssh -F CONFIG ALIAS COMMAND` and the existing `rsync -e 'ssh -F CONFIG'` uploader. No scp extension or opaque SSH path is added.

Receiver roots constrain rsync destinations, not the effects of exact remote commands. Review the update program, verification scripts and their mutable inputs at their existing owners. These are preflight checks, not an OS sandbox or proof that installation succeeded. Install matching wire/native readers before recording a host scope.
