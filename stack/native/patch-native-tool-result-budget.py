#!/usr/bin/env python3
"""Bound complete tool results at Pi's normalized-result and request boundaries."""
import sys
from pathlib import Path


BUDGET_STEP = """        const settings = this.settingsManager.getCompactionSettings(this.model);
        const budgeted = await budgetToolResult({
            toolCall,
            content: normalizedContent,
            details: hookResult?.details ?? result.details,
            contextTokens: estimateContextTokens(context.messages).tokens,
            contextWindow: this._limitsModel()?.contextWindow ?? 0,
            reserveTokens: settings.reserveTokens,
            parallelCalls: assistantMessage.content.filter(block => block.type === "toolCall").length,
            artifactStore: this._toolResultArtifactStore,
        });
        this._toolResultCompactionState = budgeted.nextCompactionState(this._toolResultCompactionState);
"""
COMPACT_RESULT_CONTEXT = """    async _compactToolResultContext() {
        const previousCompaction = this.sessionManager.entryStore.latest(
            this.sessionManager.getLeafId(), "compaction")?.id;
        await this._runAutoCompaction("threshold", false);
        const currentCompaction = this.sessionManager.entryStore.latest(
            this.sessionManager.getLeafId(), "compaction")?.id;
        if (currentCompaction === previousCompaction) {
            throw new Error("The next model request requires context compaction, but no compaction could be prepared");
        }
        this._toolResultCompactionState = ToolResultCompactionState.shared;
    }
"""


def replace_once(path: Path, before: str, after: str) -> None:
    source = path.read_text()
    if source.count(before) != 1:
        raise ValueError(f"Native tool-result budget source changed: {path}: {before!r}")
    path.write_text(source.replace(before, after, 1))


def main(package: str) -> None:
    root = Path(package)
    session = root / "dist/core/agent-session.js"
    module = root / "dist/core/native-tool-result-budget.js"
    module.write_bytes(Path(__file__).with_name("native-tool-result-budget.mjs").read_bytes())

    replace_once(session,
        'import { InactiveNativeTurnRun, NativeTurnRun } from "./turn-recovery.js";\n',
        'import { InactiveNativeTurnRun, NativeTurnRun } from "./turn-recovery.js";\n'
        'import { ToolResultArtifactStore, ToolResultCompactionState, budgetToolResult } from "./native-tool-result-budget.js";\n')
    replace_once(session, "    _overflowRecoveryAttempted = false;\n",
        "    _overflowRecoveryAttempted = false;\n"
        "    _toolResultCompactionState = ToolResultCompactionState.shared;\n"
        "    _toolResultArtifactStore;\n")
    replace_once(session, "        this._modelRuntime = config.modelRuntime;\n",
        "        this._modelRuntime = config.modelRuntime;\n"
        "        this._toolResultArtifactStore = new ToolResultArtifactStore(this.sessionId);\n")

    # Keep upstream's hook, nested-call identity, image normalization and return semantics.
    replace_once(session,
        "    async _afterToolCall({ toolCall, args, result, isError }, parentToolCallId) {",
        "    async _afterToolCall({ assistantMessage, toolCall, args, result, isError, context }, parentToolCallId) {")
    replace_once(session,
        "        if (!hookResult && normalizedContent === content) {",
        BUDGET_STEP + "        if (!hookResult && normalizedContent === content && budgeted.content === content) {")
    replace_once(session, "            content: normalizedContent,\n            details: hookResult?.details,",
        "            content: budgeted.content,\n            details: hookResult?.details,")
    replace_once(session,
        "            structuredContent: hookResult ? hookResult.structuredContent : result.structuredContent,",
        "            structuredContent: budgeted.content === normalizedContent\n"
        "                ? (hookResult ? hookResult.structuredContent : result.structuredContent) : undefined,")

    # Both physical and virtual routing share the same projected threshold owner.
    replace_once(session, "        return shouldCompact(estimateProjectedContextTokens(",
        "        return this._toolResultCompactionState.shouldCompact(estimateProjectedContextTokens(")
    replace_once(session, "model.contextWindow, this.settingsManager.getCompactionSettings(this.model));",
        "model.contextWindow, this.settingsManager.getCompactionSettings(this.model), shouldCompact);")
    source = session.read_text()
    before = '        await this._runAutoCompaction("threshold", false);\n'
    if source.count(before) != 2:
        raise ValueError("Native physical/virtual request compaction closure changed")
    session.write_text(source.replace(before, "        await this._compactToolResultContext();\n"))
    replace_once(session, "    async _compactBeforeNextAssistantResponse(context) {",
        COMPACT_RESULT_CONTEXT + "    async _compactBeforeNextAssistantResponse(context) {")


if __name__ == "__main__":
    main(sys.argv[1])
