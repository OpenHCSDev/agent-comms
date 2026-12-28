# Remote transport admission trace (42660)

## Initial source state and ownership

Fresh Core branch `fix/remote-transport-admission`, based on fetched origin/main. No product edits yet. Existing publisher verification files remain untracked and retained. The earlier publisher goal is complete at merge53172bc836d7; do not reopen it or apply live P35 work.

Trainer owns the active existing Colab runtime, source/corpus transfer, deployment, training, checkpoints, HF and site. Core owns shell storage admission. The native uploader is in the trainer's personal-model checkout, which is READ ONLY to this task:
`/home/ts/wt/sol-pm-trainer-cloud--754fcdc105e24ca9aeb1c41d31481ac5--personal-model`.

## Complete local admission chain

- `projects/shell_effects.py:536-565`: RsyncProgram derives receiver/auxiliary destinations, includes source paths for --remove-source-files, then unconditionally raises on any colon in a destination.
- `projects/shell_effects.py:568-576`: shell_storage_effects decodes invocation effects. Remote rsync never reaches the projection because destinations already raises.
- `projects/storage_admission.py:9-32`: StorageAdmission declares local require_write, deny, allocation floor and repository checkout/donor/removal operations. It has NO remote-transport operation.
- `projects/storage_projection.py:23-132`: the actual sole admission subclass has no transport capability. check_call/check iterate effects, and require_write deals in local physical Paths, Git roots, local registry allocations and source-edit boundaries.
- `planning/orders.py:2259-2280`: OperationScope(operation, targets) records exact absolute Paths and explicitly grants neither source edits nor direct live writes. It is not an existing remote-transport grant. Do not treat its prose operation name or local Paths as a host/session authority.

Thus the remote error names a prerequisite with no implementation in this call chain. Do not fix it by deleting the colon check, resolving a remote string as a local Path, ignoring an effect, inventing an allow-list of SSH aliases, or laundering the call through an interpreter/scp.

## Existing native transport and identity

NRA traced the CURRENT trainer checkout, not the detached live personal-model checkout (which lacks this owner):
- `tools/live_training_vm.py:1410-1650` Pod inherits ResolvedSshEndpoint.
- Pod.ssh_options:1499-1501, scp_options:1504-1506, target:1509-1510, remote:1512-1513.
- Pod.upload:1553-1554 and download:1556-1558 are existing Runner-owned scp transfers. Do not add another uploader.
- `train_offbox/orchestration/pod_lifecycle.py:186-204`: ResolvedSshEndpoint carries user_host, port, optional instance_id and label. An absent Vast instance ID is already representable; do not invent one for Colab.
- Pod.at:1440-1468 and vast_identity:1470-1484 are specifically Vast provisioning/account resolution; they are NOT the existing-Colab resolution path and must not be called for this task.
- Existing HfPodSyncAction and WarmStateBackupStep retain checkpoint/HF transfer ownership.

External canonical provider source (installed, read only):
`/home/ts/.local/share/uv/tools/google-colab-cli/lib/python3.14/site-packages/colab_cli/`.
- `state.py:25-37` SessionState(BaseModel): name and endpoint are identity. token/url/token_expires_at are connection material and must not be copied/published. Other descriptive fields: variant, accelerator, machine_shape; optional kernel_id/session_id.
- `commands/ssh.py:157-180` _resolve_session(name) delegates common.state.resolve_session/get_session, failing if absent.
- `commands/ssh.py:875-887` cmd and proxy-cmd use only that resolver. Other bare/interactive/proxy paths can create a session: never use them here. No --rm, force, allocation or stop.

Trainer42745 supplied a fresh existing-session read:
selector compact350m-cloud -> endpoint gpu-g4-s-euw4a0-nxuw75apdlr5, HardwareG4/Standard/GPU.
Canonical store reference is that checkout's private `.handoff/colab-session-state.json`; alias colab-compact350m-g4 uses `.handoff/colab-g4-ssh.config` and the same store. No store/config secret contents were read by me.
Required admission binding: canonical store reference + selected SessionState name/endpoint + permitted remote path(s), not the alias alone or a new session roster. Requested prep path /content/compact350m-prep and real repo /workspace/personal-model. A changing alias/selector must not silently retarget the approved operation. A supported admission must preserve receiver auxiliary-write semantics and any remove-source effect, or explicitly reject unhandled modes.

## Evidence

- 0a3b2efb: fetched main/new Core branch; RsyncProgram source query succeeds; Pod is absent in Core (overall exit1 for that lookup, not a product failure).
- Foreground 3s query batch timed out after successful Core upload-symbol query; it only found tools/old_reader_decodes_files.upload. No product mutation occurred, no native audit was submitted.
- da76730e EXIT0: StorageAdmission and shell_storage_effects/consumer map; live personal-model root does not contain Pod.
- a4bb943b EXIT0: irrelevant live-root POD redaction regex excluded; StorageProjection complete MRO/method owners.
- a1a22a71 EXIT0: actual trainer-root Pod and ResolvedSshEndpoint declarations/callers.
- 5e30fd89 EXIT0: OperationScope and external resolver declarations.
- Trainer42711/42745 name native owners and canonical nonsecret existing-session identity. Their receipts remain theirs, not my deployment evidence.

At that initial trace: no paid operation, source/corpus transfer, runtime allocation, GPU stop, shared source modification, product edit, or transfer/deployment/training-success claim.

## Implemented private qualification

Final behavioral receipt: `sol-pi-session-input-299937bb`, EXIT0, using this checkout's declared `.venv` without site-path injection. Actual native `CommsTodoCreateTool` creation and private Todo persistence, codec roundtrip, valid correction, held-scope projection and same-identity token refresh pass. Invalid creation and atomic `TodoStore.apply_together` correction both deny before persistence; the original row stays unchanged. Source-only scope allows its existing local operation but denies remote writes. Foreign receiver/root, stale/pruned session, conflicting bindings, foreign local log/remove-source writes, remote sources, unsupported receiver/deletion/batch options, proxy interpolation, retargeted symlinks, foreign client witnesses and malformed provider data deny. Local batch replay-script writes remain checked.

The initial negative correction run `05a8455c` failed: per-command `prepare()` was bypassed by atomic writes. It is superseded, not called successful. `TodoStore.preparing_edits` now owns the authority check for incoming creation/assignment/reopening/scope-correction work. `ChangedWorkPreview` supplies the changed-row preview once for reopening and scope correction. Actual runtime MRO resolves both to that provider, before the older holder preview; both constructor signatures and field order remain unchanged.

The provider dependency is declared as `google-colab-cli==0.8.1`. A clean declared-environment application initially exposed the old NRA pin's missing `runtime_layout` (`0c1147be`); tracking the declared NRA main selected `a43c31282d891b8962ef684ad2cfb08433c37a6f`, with pycodify `4495224c06fdd80fd410c28acb287027101f9fb2` and ZMQRuntime `963946af412538e4f982ec3a3bce784cdcb95021`. The final actual application uses that closure. New transport module Ruff and `git diff --check` pass; broad touched-file Ruff reports existing warnings and is not a clean-file claim.

No native NRA verdict: diff audit `c24345a68053445e88b5738f215e8aa2` and extraction `71e6207fb99a420797d480928ccc1b68` could not run under the current repository/host memory forecast. Both original operations were cancelled once and recovered as ReapedRun/cancelled/execution_reaped=true (`a0e62bbc`, `bf42ad42`). The original extraction input is retained privately at `.verification/nra-71e6207-input/orders.py`; the capability repair was a separately disclosed targeted edit, not an applied codemod proof. Forecast/native-proof domain follow-through belongs to NRA forge/diff-receipt (channel message `44052-d43ee8b0e0cb`). Cancellation is not NEW0.

The original Colab selector was pruned. Request `6b3034571e0343ff943f15f7132e6856` authorizes no replacement. This work publishes code and the operator recipe at `docs/existing-colab-transport.md`; live use still needs new runtime authorization, a current canonical binding and matched Core/dependency/reader activation. No live edit, restart, remote contact, source/corpus transfer, allocation, credential forwarding, or deployment claim occurred. Private synthetic session metadata is not live authority.
