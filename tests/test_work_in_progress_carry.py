"""Compaction recovery accepts historical work-in-progress forms only with the three declared headings in order."""

import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RECOVERY_MJS = ROOT / "stack/native/compaction-recovery.mjs"


def _run_recovery(assistant_texts: list[str]) -> str:
    script = f"""
import {{ compactionRecovery }} from {json.dumps(RECOVERY_MJS.as_uri())};
const messages = {json.dumps([{"role": "assistant", "content": t} for t in assistant_texts])};
const out = await compactionRecovery(
    {{ messagesToSummarize: messages, turnPrefixMessages: [] }},
    {{ privateRecovery: async () => "git-state-ok" }},
    null,
);
process.stdout.write(out);
"""
    completed = subprocess.run(
        ["node", "--input-type=module", "-e", script],
        capture_output=True,
        text=True,
        check=True,
        timeout=15,
    )
    return completed.stdout


def test_the_reader_accepts_only_the_declared_lines_in_order():
    valid = _run_recovery(["Now: a\nUncommitted: b\nNext: c"])
    assert "Historical work statement:\nNow: a\nUncommitted: b\nNext: c" in valid
    assert "Historical work statement:" not in _run_recovery(["Now: a\nNext: b\nUncommitted: c"])
    assert "Historical work statement:" not in _run_recovery(["Now: a\nNext: c"])


def test_labels_elsewhere_in_the_instruction_never_become_markers():
    surrounded = _run_recovery(["Other: unrelated\n\nNow: x\nUncommitted: y\nNext: z\n\nLater: unrelated"])
    assert "Historical work statement:\nNow: x\nUncommitted: y\nNext: z" in surrounded
    assert "Other:" not in surrounded and "Later:" not in surrounded
