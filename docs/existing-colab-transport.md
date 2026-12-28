# Existing Colab transport

For ordinary SSH hosts, use [Existing SSH host transport](existing-host-transport.md) with the same operation scopes below.

Core can check an rsync upload against a held `RemoteOperationScope`. The scope binds an already-authorized existing Colab session to explicit receiver directories. An ordinary operation or source-edit scope grants no remote write.

This covers rsync upload preflight and exact command bodies through the native owner's SSH transport. An ordinary `RemoteOperationScope` grants uploads only; `RemoteCommandOperationScope` additionally names each permitted command. It does not grant arbitrary SSH, scp, replacement allocation, or deployment success. Keep using the existing transfer/execution owner; this adds storage checking, not another uploader or executor.

## Before recording a scope

- Install the matching Core code and its declared provider dependency together, with compatible readers, before writing a `remote_operation` order. An older reader cannot decode that scope.
- Use an accepted request covering the session and allowed remote directories. Standing Colab allocation/reallocation authorization applies without another per-session approval request. After allocation, capture the actual new canonical session/endpoint; never silently reuse the pruned session's binding or its old endpoint-specific request.
- Keep the canonical provider store private. Core stores its file reference and resolved location, not its credentials. Same-identity token refresh is allowed; changing the selected session or endpoint is not.
- Use a self-contained OpenSSH config and an absolute installed Colab launcher. The launcher must use its adjacent virtualenv Python, matching Core's resolved interpreter, and the same canonical SDK version and recorded package files. Editable installs and custom proxy programs are unsupported.

The SSH config must use the existing-session-only command:

```text
Host APPROVED_ALIAS
  HostName colab-runtime
  User root
  UserKnownHostsFile /dev/null
  ProxyCommand /absolute/bin/colab --config /absolute/provider-state.json ssh --session APPROVED_SESSION --proxy-mode --colab-internal-mode cmd --identity /absolute/existing-ed25519
```

`--identity` preserves the provider's supported explicit key selection. Use the existing private key or public-key path directly; do not copy a key into an SDK default location. Capture records its supplied file reference and resolved location, never key bytes or a private-key digest. Key contents remain credential-owned; deleting the file or retargeting its reference invalidates the binding. Omitting `--identity` keeps the SDK's own default selection.

Generate the `ProxyCommand` value with `shlex.join` over its argument list. Core requires that literal shell spelling and rejects OpenSSH `%` expansion. Include/Match blocks, extra commands, forwarding, control sockets, hostname rewriting, and other known-hosts output files are unsupported. The config is an owner-supplied input; Core does not create provider sessions or SSH identities.

## Build the scope through its declared classes

Run this with the matching native Core environment. Host capture lives in `transport.served_tools.colab_transport`; Android and other wire readers use the provider-free declaration in `projects.remote_transport`. Native served-tool discovery supplies the validation implementation before order decoding. Substitute the **authorized expected endpoint**, not whatever a mutable alias currently resolves to:

```python
import asyncio
import json
from pathlib import Path

from agent_comms.nominal.field_codec import FieldCodec
from agent_comms.planning.order_words import PlainText
from agent_comms.planning.orders import RemoteOperationScope
from agent_comms.transport.served_tools.colab_transport import ColabTransport

transport = asyncio.run(ColabTransport.capture(
    store=Path('/absolute/provider-state.json'),
    name='APPROVED_SESSION',
    endpoint='AUTHORIZED_EXPECTED_ENDPOINT',
    alias='APPROVED_ALIAS',
    configuration=Path('/absolute/ssh.config'),
))
scope = RemoteOperationScope(
    operation=PlainText('Upload to the authorized existing session'),
    targets=(Path('/content/project-prep'), Path('/workspace/project')),
    transport=transport,
)
print(json.dumps(FieldCodec.encode(scope), indent=2))
```

Put the generated object in the pending order's `scope`, retaining the real boundary owner, operation check, and accepted request. Do not invent file hashes or copy credentials into JSON. Use the supported order route:

```sh
agent-comms-team order problem ORDER.json \
  --to YOUR_THREAD --request EXACT_ACCEPTED_REQUEST \
  --where REAL_BOUNDARY_FILE:LINE
```

Creation, changed assignment, and operation-scope correction validate the supplied binding before persistence. Correct a scope through the supported correction operation, never by editing the Todo store.

## Checked upload shape

```sh
rsync -a -e 'ssh -F /absolute/ssh.config' source/ APPROVED_ALIAS:/content/project-prep/
```

The receiver must be the exact alias and an absolute descendant of a permitted root. User overrides, daemon syntax, parent traversal and receiver shell syntax fail. Competing held scopes that bind the same receiver to different transports fail rather than selecting one.

Receiver temp/partial/backup overrides, remote command/options, batch modes, keep-directory-symlinks and deletion are unsupported for remote uploads. Local log output and `--remove-source-files` still pass the normal local write checks; remote permission never grants a local source edit. Local batch modes also check their generated `.sh` sidecar.

## Native repo, cache and artifact commands

Keep `Pod.remote`, `EnvironmentStep`, `HfPodSyncAction`, `WarmStateBackupStep` and the pipeline as the execution owners. Capture their actual generated remote command bodies and put those exact strings in the scope; do not replace them with another SSH runner or uploader. The existing native path is:

```sh
ssh -F /absolute/ssh.config APPROVED_ALIAS 'EXACT_REVIEWED_COMMAND_BODY'
```

The decoder retains the invoked executable path, checks it against the bound OpenSSH executable and requires exactly the reviewed `-F` config. Forwarding and other connection options fail. Changed host or command text fails. Multiple held scopes selecting the same command with different transport bindings fail rather than picking one.

For example, native cache synchronization can be declared from the actual command body supplied by the owner:

```python
from agent_comms.planning.orders import RemoteCommandOperationScope

body = (
    'cd /workspace/personal-model && .venv/bin/python tools/live_training_vm.py '
    'hf_pod_sync --direction push --repo trissim/personal-model-pod-cache '
    '--rung compact_350m --domains all --repo-root /workspace/personal-model'
)
scope = RemoteCommandOperationScope(
    operation=PlainText('Run the reviewed native cache synchronization'),
    targets=(
        Path('/workspace/personal-model'), Path('/workspace/host_cache'),
        Path('/workspace/hf_home'), Path('/workspace/.uv_cache'),
    ),
    transport=transport,
    commands=frozenset({body}),
)
```

That example grants only the shown push body, not pull, training, provisioning or backup. Add those only as the accepted operation's actual generated strings. Use the same supported create/correct route described above. Serialization and durable corrections retain the complete command set; rendered order instructions show it.

**Receiver roots constrain rsync destinations, not arbitrary command behavior.** Exact-command permission covers the reviewed program's effects, not an inferred filesystem jail. Review every command at its native source, its executable/repository/artifact inputs and any stdin it reads. Provisioning may write `/root/.local`, `/etc/ld.so.conf.d` and run `ldconfig`; native cache hydration may write `/workspace/.hf_cache_pulled`; backup may write `/workspace/warm_state_backup.log`. A repo-only claim would be false. Declare the actual receiver roots and name these command effects in the operation; never grant `/` to avoid reviewing them. Mutable remote programs, future child processes and input streams are not pinned or sandboxed by command-text matching.

Checking re-reads the selected input references, configuration bytes, executable/interpreter/environment witnesses, canonical SDK files, and existing session identity. Keep these inputs stable through execution: this is a preflight check, not an OS sandbox, remote filesystem jail, or lifetime lease. A passing check is not evidence that an upload ran or that deployment succeeded.
