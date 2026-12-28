#!/usr/bin/env python3
"""Keep recovery private and capture Git state before compaction starts.

The JavaScript recovery reader owns the historical chat forms. They remain
readable, but a public status message is no longer a prerequisite for recovery.
Run after patch-native-compaction-brief.py.
"""

import sys
from pathlib import Path

from agent_comms.installer.native_build_inputs import NativeRepositoryInputs

REPO = Path(__file__).resolve().parents[2]
RETURN_ANCHOR = (
    "        return compact(preparation, request.model, request.apiKey, request.headers, customInstructions, signal, "
    "request.thinkingLevel, this.agent.streamFunction, request.env, this.settingsManager.getRetrySettings(), "
    'this._summarizationRetryCallbacks({ source: "compaction", reason }), undefined);'
)
RETURN_CARRIED = (
    "        const recovery = await compactionRecovery(preparation, this._nativeRun.ownerTools, signal);\n"
    '        customInstructions = [customInstructions, recovery].filter(Boolean).join("\\n\\n") || undefined;\n'
    "        const result = await compact(preparation, request.model, request.apiKey, request.headers, customInstructions, "
    "signal, request.thinkingLevel, this.agent.streamFunction, request.env, this.settingsManager.getRetrySettings(), "
    'this._summarizationRetryCallbacks({ source: "compaction", reason }), undefined);\n'
    '        result.summary = [recovery, result.summary].join("\\n\\n");\n'
    "        return result;"
)
CLASS_ANCHOR = "export class AgentSession {"


def main(session: Path) -> None:
    source = session.read_text()
    if source.count(RETURN_ANCHOR) != 1:
        raise SystemExit("Native compaction summary call changed")
    if source.count(CLASS_ANCHOR) != 1:
        raise SystemExit("Native agent session declaration changed")
    inputs = NativeRepositoryInputs.of(REPO)
    helper = (REPO / inputs.compaction_recovery).read_text()
    source = source.replace(RETURN_ANCHOR, RETURN_CARRIED, 1)
    source = source.replace(CLASS_ANCHOR, helper + "\n" + CLASS_ANCHOR, 1)
    session.write_text(source)
    rpc = session.parents[1] / "modes" / "rpc" / "rpc-mode.js"
    rpc_source = rpc.read_text()
    anchor = "response = await handleCommand(command);"
    if rpc_source.count(anchor) != 1:
        raise SystemExit("Native RPC operation dispatch changed")
    rpc_source = 'import { OwnerToolConnection } from "../../owner_tool_socket.mjs";\n' + rpc_source
    rpc.write_text(rpc_source.replace(
        anchor,
        "response = await OwnerToolConnection.run(command.ownerTools, () => handleCommand(command));",
        1,
    ))


if __name__ == "__main__":
    main(Path(sys.argv[1]))
