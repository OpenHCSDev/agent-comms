"""Every extension source the native import manifest declares is the snapshot it names.

stack/native/prepare-native-global-extensions.mjs refuses to build Pi's global extensions
when a snapshot differs from its declared bytes and sha256, but only CI's native-scripts job
runs it. A change to a snapshot that leaves its declaration behind (209231771f changed
extensions/pi-agent-comms/index.ts) then blocks every later PR that triggers that job, far
from the change that caused it. This guard holds the same rule where every change is tested.
"""

import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MANIFEST = ROOT / "stack" / "native" / "native-import-manifest.json"


def declared_sources():
    manifest = json.loads(MANIFEST.read_text())
    return [source for entry in manifest["extensionEntries"] for source in entry.get("sources") or ()]


def test_every_declared_extension_snapshot_is_its_declared_bytes():
    differing = []
    for source in declared_sources():
        contents = (ROOT / source["snapshot"]).read_bytes()
        actual = (len(contents), hashlib.sha256(contents).hexdigest())
        if actual != (source["bytes"], source["sha256"]):
            differing.append((source["snapshot"], (source["bytes"], source["sha256"]), actual))
    assert not differing, f"re-declare these snapshots in {MANIFEST.name}: {differing}"
