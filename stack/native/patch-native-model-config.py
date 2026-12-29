#!/usr/bin/env python3
"""Read auth, models and MCP declarations from the owner's canonical Pi configuration.

AGENT_COMMS_NATIVE_CONFIG_DIR names that directory when the writable agent
directory (PI_CODING_AGENT_DIR) is a separate acquired resource. It is only a
location; it switches no behavior. Settings, including compaction thresholds,
come from PI_CODING_AGENT_DIR and the project, as Pi's RPC mode reads them.
"""

import hashlib
import sys
from pathlib import Path

SOURCE_SHA = "617d7d8881263b74ef2d8ed519c8e370e4b852dfbccb1c4253358d3671e2cbab"


def replace_once(source: str, old: str, new: str) -> str:
    if source.count(old) != 1:
        raise SystemExit(f"Native model services anchor changed: {old[:80]!r}")
    return source.replace(old, new, 1)


def main(services: Path) -> None:
    if hashlib.sha256(services.read_bytes()).hexdigest() != SOURCE_SHA:
        raise SystemExit("Native model services source does not match pinned build")
    source = services.read_text()
    dist = services.parent.parent
    config = dist / "config.js"
    config.write_text(config.read_text() + """
// Managed Pi separates user declarations from writable per-session resources.
export function getNativeConfigDir(agentDir = getAgentDir()) {
    const directory = process.env.AGENT_COMMS_NATIVE_CONFIG_DIR;
    return directory ? resolve(directory) : agentDir;
}
""")
    source = replace_once(source, 'import { getAgentDir } from "../config.js";',
                          'import { getAgentDir, getNativeConfigDir } from "../config.js";')
    anchor = "    const modelRuntime = options.modelRuntime ??\n"
    source = replace_once(
        source,
        anchor,
        "    const modelDir = getNativeConfigDir(agentDir);\n" + anchor,
    )
    for name in ("auth.json", "models.json"):
        source = replace_once(source, f'join(agentDir, "{name}")', f'join(modelDir, "{name}")')
    services.write_text(source)
    # Pi still owns the file format, project trust, exposure and connection lifecycle.
    # Its log stays under the writable agent directory.
    mcp = dist / "extensions/mcp/index.js"
    code = replace_once(mcp.read_text(), 'import { getAgentDir } from "../../config.js";',
                        'import { getAgentDir, getNativeConfigDir } from "../../config.js";')
    code = replace_once(code, "loadMcpConfig({ agentDir: getAgentDir(),",
                        "loadMcpConfig({ agentDir: getNativeConfigDir(),")
    mcp.write_text(code.replace('resolve(getAgentDir(), "mcp.json")',
                                'resolve(getNativeConfigDir(), "mcp.json")'))
    main_js = dist / "main.js"
    main_code = replace_once(
        main_js.read_text(),
        'import { APP_NAME, ENV_SESSION_DIR, expandTildePath, getAgentDir, getPackageDir, VERSION } from "./config.js";',
        'import { APP_NAME, ENV_SESSION_DIR, expandTildePath, getAgentDir, getNativeConfigDir, getPackageDir, VERSION } from "./config.js";',
    )
    main_code = replace_once(
        main_code,
        "const trustStore = new ProjectTrustStore(agentDir);",
        "const trustStore = new ProjectTrustStore(getNativeConfigDir(agentDir));",
    )
    main_js.write_text(main_code)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
