#!/usr/bin/env python3
"""Keep Pi summaries bounded and settle completed answers before compaction.

Pi's unmodified SettingsManager and shouldCompact own automatic policy:
compaction.enabled, reserveTokens, keepRecentTokens and the model context window.
This patch only shares bounded summary generation and preserves input/recovery
lifetime across manual, threshold and overflow compaction.
"""

import hashlib
import sys
from pathlib import Path


SUMMARY_DECLARATION_SHA = "9cad0e1af7998d1968e758a1af774a83934a71006b8c5f413d984844530aadbf"
SUMMARY_JS_OWNED = """function buildSummaryPrompt(conversationText, basePrompt, previousSummary) {
    let promptText = `<conversation>\\n${conversationText}\\n</conversation>\\n\\n`;
    if (previousSummary) {
        promptText += `<previous-summary>\\n${previousSummary}\\n</previous-summary>\\n\\n`;
    }
    return promptText + basePrompt;
}
async function generateBoundedSummary(conversationText, model, settings, apiKey, headers, signal, customInstructions, previousSummary, thinkingLevel, streamFn, env, retry, callbacks, sessionId, initialPrompt, updatePrompt, label, outputFraction) {
    const maxTokens = Math.min(Math.floor(outputFraction * settings.reserveTokens), model.maxTokens > 0 ? model.maxTokens : Number.POSITIVE_INFINITY);
    const inputTokenLimit = model.contextWindow - settings.reserveTokens;
    let offset = 0;
    let summary = previousSummary;
    let usage;
    do {
        let basePrompt = summary ? updatePrompt : initialPrompt;
        if (customInstructions) {
            basePrompt = `${basePrompt}\\n\\nAdditional focus: ${customInstructions}`;
        }
        const emptyPrompt = buildSummaryPrompt("", basePrompt, summary);
        const availableChars = Math.floor(inputTokenLimit * 4 - SUMMARIZATION_SYSTEM_PROMPT.length - emptyPrompt.length);
        if (availableChars < 1) {
            throw new Error(`${label} cannot fit its instructions and previous summary within the retained-context payload budget`);
        }
        const conversationChunk = conversationText.slice(offset, offset + availableChars);
        offset += conversationChunk.length;
        const promptText = buildSummaryPrompt(conversationChunk, basePrompt, summary);
        const completionOptions = { ...createSummarizationOptions(model, apiKey, headers, env, signal, thinkingLevel, sessionId), maxTokens };
        const response = await completeSummarization(model, buildSummarizationContext(promptText), completionOptions, streamFn, retry, callbacks);
        signal?.throwIfAborted();
        if (response.stopReason === "aborted")
            throw new DOMException("Compaction cancelled", "AbortError");
        const failure = getSummarizationFailure(response, label);
        if (failure) {
            throw new Error(failure);
        }
        if (response.content.some((block) => block.type === "toolCall")) {
            throw new Error(`${label} attempted to call a tool`);
        }
        summary = contentText(response.content);
        usage = usage ? combineUsage(usage, response.usage) : response.usage;
    } while (offset < conversationText.length);
    return { text: summary, usage };
}
export async function generateSummaryWithUsage(currentMessages, model, reserveTokens = DEFAULT_COMPACTION_SETTINGS.reserveTokens, apiKey, headers, signal, customInstructions, previousSummary, thinkingLevel, streamFn, env, retry, callbacks, sessionId) {
    const settings = { reserveTokens };
    const conversationText = serializeConversation(convertToLlm(currentMessages));
    return generateBoundedSummary(conversationText, model, settings, apiKey, headers, signal, customInstructions, previousSummary, thinkingLevel, streamFn, env, retry, callbacks, sessionId, SUMMARIZATION_PROMPT, UPDATE_SUMMARIZATION_PROMPT, "Summarization", 0.8);
}"""

TURN_PREFIX_DECLARATION_SHA = "6f3801c8c81a6d1ed616d4a8f4e3cc293370cda2338397bb2a35d9f889e3d938"
TURN_PREFIX_JS_OWNED = """const UPDATE_TURN_PREFIX_SUMMARIZATION_PROMPT = `The messages above are the next part of a split turn prefix. Update the existing prefix summary in <previous-summary> so the retained suffix still has the original request, progress so far, and context needed to continue. Keep the same Original Request, Progress So Far, and Context Needed to Continue format.`;
async function generateTurnPrefixSummary(messages, model, reserveTokens, apiKey, headers, env, signal, thinkingLevel, streamFn, retry, callbacks, sessionId, customInstructions) {
    const settings = { reserveTokens };
    const conversationText = serializeConversation(convertToLlm(messages));
    return generateBoundedSummary(conversationText, model, settings, apiKey, headers, signal, customInstructions, undefined, thinkingLevel, streamFn, env, retry, callbacks, sessionId, TURN_PREFIX_SUMMARIZATION_PROMPT, UPDATE_TURN_PREFIX_SUMMARIZATION_PROMPT, "Turn prefix summarization", 0.5);
}"""

SUCCESSFUL_OVERFLOW_STOCK = """            // Case 2: the response completed successfully. Compact, but do not retry because
            // agent.continue() cannot continue from a completed assistant response.
            if (!willRetry) {
                return await this._runAutoCompaction("overflow", false);
            }"""
SUCCESSFUL_OVERFLOW_OWNED = """            // A completed response is retained context; crossing the model-safe
            // threshold is standard threshold compaction.
            // Overflow remains the reason only for an interrupted request that will retry.
            if (!willRetry) {
                return await this._runAutoCompaction("threshold", false);
            }"""


POST_RUN_OVERFLOW_STOCK = '''        if (!message)
            return this.agent.hasQueuedMessages();'''
POST_RUN_OVERFLOW_OWNED = POST_RUN_OVERFLOW_STOCK + '''
        const overflow = message.stopReason === "error" &&
            isContextOverflow(message, this.model?.contextWindow ?? 0);'''
TRACKED_COMPACTION_STOCK = '''            const overflow = message.stopReason === "error" &&
                isContextOverflow(message, this.model?.contextWindow ?? 0);
            if (message.stopReason !== "stop" && !overflow) return false;
            if (await this._checkCompaction(message)) return !this._agentRunAbortRequested;'''
TRACKED_COMPACTION_OWNED = '''            if (message.stopReason !== "stop" && !overflow) return false;
            if (overflow && await this._checkCompaction(message)) return !this._agentRunAbortRequested;'''
UNTRACKED_COMPACTION_STOCK = '''        if (await this._checkCompaction(message)) {
            return !this._agentRunAbortRequested;
        }'''
UNTRACKED_COMPACTION_OWNED = '''        const recoverableLength = isRecoverableLength(message, this._modelForMessage(message)?.maxTokens ?? 0);
        if ((overflow || recoverableLength) && await this._checkCompaction(message)) {
            return !this._agentRunAbortRequested;
        }'''


# An extension cancellation is a completed policy decision: the extension owns
# the effective context and the prompt continues without raw-history compaction.
# A user/provider abort below remains an error because no policy replaced it.
EXTENSION_CANCEL_STOCK = '''                if (extensionResult?.cancel) {
                    cancelledByExtension = true;
                    throw new Error("Compaction cancelled");
                }
'''
EXTENSION_CANCEL_OWNED = '''                if (extensionResult?.cancel) {
                    this._emit({
                        type: "compaction_end",
                        reason,
                        result: undefined,
                        aborted: true,
                        willRetry: false,
                    });
                    return false;
                }
'''

AUTO_FAILURE_STOCK = '''        catch (error) {
            const message = error instanceof Error ? error.message : "compaction failed";
            const aborted = abortController?.signal.aborted === true || cancelledByExtension;
            if (started) {
                const errorMessage = aborted
                    ? undefined
                    : reason === "overflow"
                        ? `Context overflow recovery failed: ${message}`
                        : `Auto-compaction failed: ${message}`;
                this._emit({
                    type: "compaction_end",
                    reason,
                    result: undefined,
                    aborted,
                    willRetry: false,
                    errorMessage,
                });
                await this._emitSessionCompactFailed({
                    reason,
                    errorMessage,
                    aborted,
                    willRetry: false,
                    fromExtension,
                });
            }
            return false;
        }
'''
AUTO_FAILURE_OWNED = '''        catch (error) {
            const aborted = abortController?.signal.aborted === true ||
                (error instanceof Error && error.name === "AbortError");
            if (aborted && reason === "overflow") {
                this._overflowRecoveryAttempted = false;
                this._refreshFinalizedContext();
            }
            const errorMessage = error instanceof Error ? error.message : "compaction failed";
            if (started) {
                const formattedErrorMessage = aborted ? undefined : reason === "overflow"
                    ? `Context overflow recovery failed: ${errorMessage}`
                    : `Auto-compaction failed: ${errorMessage}`;
                this._emit({
                    type: "compaction_end",
                    reason,
                    result: undefined,
                    aborted,
                    willRetry: false,
                    errorMessage: formattedErrorMessage,
                });
                await this._emitSessionCompactFailed({
                    reason,
                    errorMessage: formattedErrorMessage,
                    aborted,
                    willRetry: false,
                    fromExtension,
                });
            }
            throw error;
        }
'''


# Compaction output owns bounded working context; the journal owns historical evidence.
PREVIOUS_FILE_HISTORY_STOCK = r"""    // Collect from previous compaction's details (if pi-generated)
    if (prevCompactionIndex >= 0) {
        const prevCompaction = entries[prevCompactionIndex];
        if (!prevCompaction.fromHook && prevCompaction.details) {
            // fromHook field kept for session file compatibility
            const details = prevCompaction.details;
            if (Array.isArray(details.readFiles)) {
                for (const f of details.readFiles)
                    fileOps.read.add(f);
            }
            if (Array.isArray(details.modifiedFiles)) {
                for (const f of details.modifiedFiles)
                    fileOps.edited.add(f);
            }
        }
    }
"""
PREVIOUS_FILE_HISTORY_OWNED = r""""""
FILE_OPERATION_PARAMETERS_STOCK = r"""function extractFileOperations(messages, entries, prevCompactionIndex) {"""
FILE_OPERATION_PARAMETERS_OWNED = r"""function extractFileOperations(messages) {"""
FILE_OPERATION_CALL_STOCK = r"""extractFileOperations(messagesToSummarize, sourceEntries, prevCompactionIndex)"""
FILE_OPERATION_CALL_OWNED = r"""extractFileOperations(messagesToSummarize)"""
FILE_OPERATION_SCOPE_STOCK = r"""// Extract file operations from edited model-visible messages and the previous compaction."""
FILE_OPERATION_SCOPE_OWNED = r"""// Record this compaction interval only; the native journal owns earlier history."""
BRANCH_FILE_HISTORY_STOCK = r"""    // First pass: collect file ops from ALL entries (even if they don't fit in token budget)
    // This ensures we capture cumulative file tracking from nested branch summaries
    // Only extract from pi-generated summaries (fromHook !== true), not extension-generated ones
    for (const entry of entries) {
        if (entry.type === "branch_summary" && !entry.fromHook && entry.details) {
            const details = entry.details;
            if (Array.isArray(details.readFiles)) {
                for (const f of details.readFiles)
                    fileOps.read.add(f);
            }
            if (Array.isArray(details.modifiedFiles)) {
                // Modified files go into both edited and written for proper deduplication
                for (const f of details.modifiedFiles) {
                    fileOps.edited.add(f);
                }
            }
        }
    }
"""
BRANCH_FILE_HISTORY_OWNED = r""""""
BRANCH_INTERVAL_SCOPE_STOCK = r"""    // Second pass: walk from newest to oldest, adding messages until token budget"""
BRANCH_INTERVAL_SCOPE_OWNED = r"""    // Only admitted branch messages contribute work and file-operation metadata."""
UNADMITTED_FILE_OPERATIONS_STOCK = r"""        // Extract file ops from assistant messages (tool calls)
        extractFileOpsFromMessage(message, fileOps);
"""
UNADMITTED_FILE_OPERATIONS_OWNED = r""""""
ADMITTED_FILE_OPERATIONS_STOCK = r"""        messages.unshift(message);
        totalTokens += tokens;"""
ADMITTED_FILE_OPERATIONS_OWNED = r"""        extractFileOpsFromMessage(message, fileOps);
        messages.unshift(message);
        totalTokens += tokens;"""
BRANCH_METADATA_DOC_STOCK = r""" * Also collects file operations from:
 * - Tool calls in assistant messages
 * - Existing branch_summary entries' details (for cumulative tracking)"""
BRANCH_METADATA_DOC_OWNED = r""" * File-operation metadata covers only messages admitted by this request's budget.
 * The native journal, not repeated summary details, owns earlier file history."""
INTERVAL_FILE_METADATA_STOCK = r"""    // Compute file lists and append to summary
    const { readFiles, modifiedFiles } = computeFileLists(fileOps);
    summary += formatFileOperations(readFiles, modifiedFiles);"""
INTERVAL_FILE_METADATA_OWNED = r"""    // Archive this interval's file operations as metadata, never model context.
    const { readFiles, modifiedFiles } = computeFileLists(fileOps);"""
SUMMARY_FILE_IMPORTS_STOCK = r"""extractFileOpsFromMessage, formatFileOperations, SUMMARIZATION_SYSTEM_PROMPT"""
SUMMARY_FILE_IMPORTS_OWNED = r"""extractFileOpsFromMessage, SUMMARIZATION_SYSTEM_PROMPT"""
FILE_INVENTORY_FORMATTER_STOCK = r"""/**
 * Format file operations as XML tags for summary.
 */
export function formatFileOperations(readFiles, modifiedFiles) {
    const sections = [];
    if (readFiles.length > 0) {
        sections.push(`<read-files>\n${readFiles.join("\n")}\n</read-files>`);
    }
    if (modifiedFiles.length > 0) {
        sections.push(`<modified-files>\n${modifiedFiles.join("\n")}\n</modified-files>`);
    }
    if (sections.length === 0)
        return "";
    return `\n\n${sections.join("\n\n")}`;
}
"""
FILE_INVENTORY_FORMATTER_OWNED = r""""""
FILE_INVENTORY_DECLARATION_STOCK = r"""/**
 * Format file operations as XML tags for summary.
 */
export declare function formatFileOperations(readFiles: string[], modifiedFiles: string[]): string;
"""
FILE_INVENTORY_DECLARATION_OWNED = r""""""
SUMMARY_ACTIVE_WORK_STOCK = r"""- PRESERVE all existing information from the previous summary
- ADD new progress, decisions, and context from the new messages"""
SUMMARY_ACTIVE_WORK_OWNED = r"""- RETAIN only the current goal, standing user decisions, unfinished work, and evidence needed to continue
- INTEGRATE relevant new progress and corrections; drop completed unrelated tasks, superseded state, and historical file inventories"""
SUMMARY_CURRENT_GOALS_STOCK = r"""[Preserve existing goals, add new ones if the task expanded]"""
SUMMARY_CURRENT_GOALS_OWNED = r"""[Current goals only; omit completed unrelated goals]"""
SPLIT_SUMMARY_REDUCTION_STOCK = r"""        if (messagesToSummarize.length > 0) {"""
SPLIT_SUMMARY_REDUCTION_OWNED = r"""        if (messagesToSummarize.length > 0 || previousSummary) {"""
OVERSIZED_TURN_CUT_STOCK = r"""            cutIndex = cutPoints.find((candidate) => candidate >= i) ?? cutPoints[cutPoints.length - 1];"""
OVERSIZED_TURN_CUT_OWNED = r"""            // Summarize an oversized turn start rather than retaining it whole.
            const minimumCut = isTurnStartEntry(entry) && messageTokens >= keepRecentTokens ? i + 1 : i;
            cutIndex = cutPoints.find((candidate) => candidate >= minimumCut) ?? cutPoints[cutPoints.length - 1];"""
PROJECTED_TURN_CUT_OWNED = r"""            // The edited projection owns both the size and the turn boundary.
            const minimumCut = isProjectedTurnStart(entries[i]) && messageTokens >= keepRecentTokens ? i + 1 : i;
            cutIndex = cutPoints.find((candidate) => candidate >= minimumCut) ?? cutPoints[cutPoints.length - 1];"""


def replace_once(path: Path, old: str, new: str) -> None:
    source = path.read_text()
    if source.count(old) != 1:
        raise SystemExit(f"Native compaction owner changed in {path}; expected one anchor: {old!r}")
    path.write_text(source.replace(old, new, 1))


def replace_declaration(path: Path, start: str, following: str, digest: str, replacement: str) -> None:
    """Require the exact pinned declaration without copying its upstream body."""
    source = path.read_text()
    if source.count(start) != 1 or source.count(following) != 1:
        raise SystemExit(f"Native compaction declaration boundary changed: {start}")
    begin = source.index(start)
    end = source.index(following, begin)
    if hashlib.sha256(source[begin:end].encode()).hexdigest() != digest:
        raise SystemExit(f"Native compaction declaration changed: {start}")
    path.write_text(source[:begin] + replacement + "\n" + source[end:])


def main(package: Path) -> None:
    compaction = package / "dist/core/compaction/compaction.js"
    session = package / "dist/core/agent-session.js"

    replace_declaration(compaction, 'export async function generateSummaryWithUsage(',
                        'function isProjectedTurnStart(', SUMMARY_DECLARATION_SHA, SUMMARY_JS_OWNED)
    replace_declaration(compaction, 'async function generateTurnPrefixSummary(',
                        '//# sourceMappingURL=compaction.js.map', TURN_PREFIX_DECLARATION_SHA, TURN_PREFIX_JS_OWNED)
    # Carry the resolved per-model reservation into both bounded reducers.
    replace_once(compaction, 'tokensBefore, previousSummary, fileOps, } = preparation;',
                 'tokensBefore, previousSummary, fileOps, settings, } = preparation;')
    source = compaction.read_text()
    summary_call = 'generateSummaryWithUsage(messagesToSummarize, model, undefined,'
    if source.count(summary_call) != 2:
        raise SystemExit('Native compaction summary call closure changed')
    compaction.write_text(source.replace(summary_call,
        'generateSummaryWithUsage(messagesToSummarize, model, settings.reserveTokens,'))
    replace_once(compaction, 'generateTurnPrefixSummary(turnPrefixMessages, model, apiKey,',
                 'generateTurnPrefixSummary(turnPrefixMessages, model, settings.reserveTokens, apiKey,')
    replace_once(session, SUCCESSFUL_OVERFLOW_STOCK, SUCCESSFUL_OVERFLOW_OWNED)
    # AgentSession.prompt already checks the threshold before the next input.
    # Post-run work owns recovery/queued continuation, not withholding a final answer.
    replace_once(session, POST_RUN_OVERFLOW_STOCK, POST_RUN_OVERFLOW_OWNED)
    replace_once(session, TRACKED_COMPACTION_STOCK, TRACKED_COMPACTION_OWNED)
    replace_once(session, UNTRACKED_COMPACTION_STOCK, UNTRACKED_COMPACTION_OWNED)
    replace_once(session, EXTENSION_CANCEL_STOCK, EXTENSION_CANCEL_OWNED)
    replace_once(session, '        let abortController;\n        let started = false;\n        let fromExtension = false;\n        let cancelledByExtension = false;\n',
                 '        let abortController;\n        let started = false;\n        let fromExtension = false;\n')
    replace_once(session, AUTO_FAILURE_STOCK, AUTO_FAILURE_OWNED)
    branch = package / "dist/core/compaction/branch-summarization.js"
    utils = package / "dist/core/compaction/utils.js"
    utils_types = package / "dist/core/compaction/utils.d.ts"
    replace_once(compaction, PREVIOUS_FILE_HISTORY_STOCK, PREVIOUS_FILE_HISTORY_OWNED)
    replace_once(compaction, '    const sourceEntries = projectedEntries.map((entry) => entry.sourceEntry);\n', '')
    replace_once(compaction, FILE_OPERATION_PARAMETERS_STOCK, FILE_OPERATION_PARAMETERS_OWNED)
    replace_once(compaction, FILE_OPERATION_CALL_STOCK, FILE_OPERATION_CALL_OWNED)
    replace_once(compaction, FILE_OPERATION_SCOPE_STOCK, FILE_OPERATION_SCOPE_OWNED)
    replace_once(branch, BRANCH_FILE_HISTORY_STOCK, BRANCH_FILE_HISTORY_OWNED)
    replace_once(branch, BRANCH_INTERVAL_SCOPE_STOCK, BRANCH_INTERVAL_SCOPE_OWNED)
    replace_once(branch, UNADMITTED_FILE_OPERATIONS_STOCK, UNADMITTED_FILE_OPERATIONS_OWNED)
    replace_once(branch, ADMITTED_FILE_OPERATIONS_STOCK, ADMITTED_FILE_OPERATIONS_OWNED)
    replace_once(branch, BRANCH_METADATA_DOC_STOCK, BRANCH_METADATA_DOC_OWNED)
    replace_once(compaction, INTERVAL_FILE_METADATA_STOCK, INTERVAL_FILE_METADATA_OWNED)
    replace_once(compaction, SUMMARY_FILE_IMPORTS_STOCK, SUMMARY_FILE_IMPORTS_OWNED)
    replace_once(branch, INTERVAL_FILE_METADATA_STOCK, INTERVAL_FILE_METADATA_OWNED)
    replace_once(branch, SUMMARY_FILE_IMPORTS_STOCK, SUMMARY_FILE_IMPORTS_OWNED)
    replace_once(utils, FILE_INVENTORY_FORMATTER_STOCK, FILE_INVENTORY_FORMATTER_OWNED)
    replace_once(utils_types, FILE_INVENTORY_DECLARATION_STOCK, FILE_INVENTORY_DECLARATION_OWNED)
    replace_once(compaction, SUMMARY_ACTIVE_WORK_STOCK, SUMMARY_ACTIVE_WORK_OWNED)
    replace_once(compaction, SUMMARY_CURRENT_GOALS_STOCK, SUMMARY_CURRENT_GOALS_OWNED)
    replace_once(compaction, SPLIT_SUMMARY_REDUCTION_STOCK, SPLIT_SUMMARY_REDUCTION_OWNED)
    source = compaction.read_text()
    if source.count(OVERSIZED_TURN_CUT_STOCK) != 2:
        raise SystemExit('Native compaction raw/projected cut closure changed')
    source = source.replace(OVERSIZED_TURN_CUT_STOCK, OVERSIZED_TURN_CUT_OWNED, 1)
    compaction.write_text(source.replace(OVERSIZED_TURN_CUT_STOCK, PROJECTED_TURN_CUT_OWNED, 1))



if __name__ == "__main__":
    main(Path(sys.argv[1]))
