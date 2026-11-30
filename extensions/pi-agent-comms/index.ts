/**
 * OpenHCS Comms — pi tool adapter
 *
 * Tool names, schemas, descriptions, and invocation behavior come from the
 * Python tool catalog. This adapter only translates the catalog into pi tools.
 */

import { execFile, execFileSync } from "node:child_process";
import { readFileSync, statSync } from "node:fs";
import { promisify } from "node:util";
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { Type } from "typebox";

const CLI = "agent-comms";
const SERVICE_TIER_CAPABLE_APIS = new Set([
	"openai-responses",
	"openai-codex-responses",
]);

interface ToolDeclaration {
	name: string;
	label: string;
	description: string;
	parameters: Record<string, unknown>;
	loads_tools: boolean;
}

// Node's default is 1 MiB; a Core reply past this bound is refused whole, never parsed in part.
const MAX_REPLY_BYTES = 64 * 1024 * 1024;

interface ChildFailure {
	code?: string | number;
	status?: number | null;
	stdout?: string;
}

function childFailure(error: unknown): never {
	const failure = error as ChildFailure;
	if (failure.code === "ENOBUFS" || failure.code === "ERR_CHILD_PROCESS_STDIO_MAXBUFFER") {
		throw new Error(`agent-comms replied with more than ${MAX_REPLY_BYTES} bytes; the reply was refused whole`);
	}
	// Only a child that exited wrote a whole reply; never decode aborted or truncated stdout.
	if ((typeof failure.status === "number" || typeof failure.code === "number") && failure.stdout) {
		const parsed = JSON.parse(failure.stdout);
		if (typeof parsed?.error === "string") throw new Error(parsed.error);
	}
	throw new Error(`agent-comms failed: ${error instanceof Error ? error.message : String(error)}`);
}

function run(args: string[], launchArguments: string[], timeout = 30_000): Record<string, unknown> {
	try {
		const stdout = execFileSync(CLI, [...launchArguments, "--json", ...args], {
			encoding: "utf-8",
			timeout,
			maxBuffer: MAX_REPLY_BYTES,
		});
		return JSON.parse(stdout) as Record<string, unknown>;
	} catch (error) {
		childFailure(error);
	}
}

const executeFile = promisify(execFile);

async function runTool(args: string[], launchArguments: string[], signal?: AbortSignal): Promise<Record<string, unknown>> {
	try {
		// Core owns each operation's time bound; Pi owns cancellation of this call.
		const { stdout } = await executeFile(CLI, [...launchArguments, "--json", ...args], {
			encoding: "utf-8",
			maxBuffer: MAX_REPLY_BYTES,
			signal,
		});
		return JSON.parse(stdout) as Record<string, unknown>;
	} catch (error) {
		childFailure(error);
	}
}

export default function (pi: ExtensionAPI) {
	const currentThread = process.env.AGENT_COMMS_THREAD;
	pi.registerFlag("comms-catalog", { type: "string", description: "Core launch settings of this thread" });
	pi.registerFlag("comms-tools", { type: "string", description: "Core native tool catalog" });
	let catalogRevision: string | undefined;
	let catalog: Record<string, unknown>;
	const readCatalog = (): Record<string, unknown> => {
		const path = pi.getFlag("comms-catalog");
		if (typeof path !== "string") throw new Error("Native launch did not supply its thread settings");
		const revision = statSync(path, { bigint: true });
		const key = `${revision.mtimeNs}:${revision.size}`;
		if (key !== catalogRevision) {
			catalog = JSON.parse(readFileSync(path, "utf8")) as Record<string, unknown>;
			catalogRevision = key;
		}
		return catalog;
	};
	let launchArguments: string[];
	let deferredTools = new Set<string>();
	const resetTools = () => pi.setActiveTools(
		pi.getActiveTools().filter((name) => !deferredTools.has(name)),
	);
	pi.on("input", resetTools);
	pi.on("before_agent_start", resetTools);
	pi.on("session_compact", resetTools);
	const forkThread = process.env.PI_PARENT_ID ? currentThread : undefined;
	const task = process.env.PI_TASK || "";
	const managed = process.env.AGENT_COMMS_MANAGED === "1";
	pi.on("before_provider_request", (event, ctx) => {
		if (!currentThread || !ctx.model || !SERVICE_TIER_CAPABLE_APIS.has(ctx.model.api)) return;
		const serviceTier = readCatalog().service_tier;
		if (serviceTier !== "priority") return;
		if (typeof event.payload !== "object" || event.payload === null || Array.isArray(event.payload)) {
			ctx.abort();
			throw new TypeError("Provider request payload must be an object");
		}
		return { ...event.payload, service_tier: serviceTier };
	});
	// Managed lifetimes belong to Core's attested session/turn owners. Only
	// standalone forks attach themselves, checkpoint, publish activity and release.
	// Decode the launch settings and the tools before any standalone session hook uses them.
	// The tools file is named by its content, so it is read once and never read again.
	pi.on("session_start", () => {
		launchArguments = readCatalog().launch_arguments as string[];
		const tools = pi.getFlag("comms-tools");
		if (typeof tools !== "string") throw new Error("Native launch did not supply its tool catalog");
		const catalog = (JSON.parse(readFileSync(tools, "utf8")) as { tools: ToolDeclaration[] }).tools;
		for (const declaration of catalog) {
			pi.registerTool({
				name: declaration.name,
				label: declaration.label,
				description: declaration.description,
				parameters: Type.Unsafe(declaration.parameters),
				async execute(_id, params, signal, _onUpdate, ctx) {
					if (declaration.name === "comms_model" && params.model != null) {
						const selected = String(params.model).trim();
						const separator = selected.indexOf("/");
						if (separator <= 0 || separator === selected.length - 1) {
							throw new Error("Model must be an exact provider/model identifier");
						}
						const provider = selected.slice(0, separator);
						const modelId = selected.slice(separator + 1);
						const model = ctx.modelRegistry.find(provider, modelId);
						if (!model) throw new Error(`Unknown model: ${selected}`);
						const thinkingLevel = String(params.thinking_level ?? "").trim();
						if (thinkingLevel) {
							const allLevels = ["off", "minimal", "low", "medium", "high", "xhigh", "max"];
							const levels = model.reasoning
								? allLevels.filter((level) => {
									const mapped = model.thinkingLevelMap?.[level as keyof typeof model.thinkingLevelMap];
									return mapped !== null && (level !== "xhigh" && level !== "max" || mapped !== undefined);
								})
								: ["off"];
							if (!levels.includes(thinkingLevel)) {
								throw new Error(`Thinking level ${thinkingLevel} is unavailable for ${selected}; choose one of: ${levels.join(", ")}`);
							}
						}
					}
					const result = managed ? await ctx.ownerTools.execute(_id, declaration.name, params, signal) : await runTool([
						"tool", ...(currentThread ? ["--from", currentThread] : []),
						"--tool", declaration.name, "--arguments", JSON.stringify(params),
					], launchArguments, signal);
					if (declaration.loads_tools) {
						const selected = result.tools as { name: string }[];
						pi.setActiveTools([...new Set([...pi.getActiveTools(), ...selected.map((tool) => tool.name)])]);
					}
					return { content: [{ type: "text", text: JSON.stringify(result, null, 2) }], details: result };
				},
			});
		}
		deferredTools = new Set(catalog.filter((tool) => !tool.loads_tools).map((tool) => tool.name));
		resetTools();
	});
	if (forkThread && !managed) {
		const activity = (state: string, detail = "") => {
			try {
				run([
					"activity",
					"--name",
					forkThread,
					"--state",
					state,
					"--detail",
					detail.slice(0, 240),
				], launchArguments);
			} catch {
				// Activity reporting must never disrupt the agent turn.
			}
		};

		pi.on("session_start", async (_event, ctx) => {
			const sessionFile = ctx.sessionManager.getSessionFile();
			if (sessionFile) {
				run([
					"attach-session",
					"--name",
					forkThread,
					"--session-file",
					sessionFile,
					"--pid", String(process.pid),
				], launchArguments);
			}
		});

		// Before compaction starts (manual, threshold or overflow), the thread's
		// uncommitted worktree changes become a pushed branch checkpoint. The
		// command's named state is logged; the checkpoint never blocks or skips
		// the compaction that follows.
		pi.on("session_before_compact", async (_event, _ctx) => {
			try {
				const result = run(["checkpoint", "--name", forkThread], launchArguments, 150_000);
				console.error(`agent-comms checkpoint: ${JSON.stringify(result)}`);
			} catch (error) {
				console.error(
					`agent-comms checkpoint: ${error instanceof Error ? error.message : error}`,
				);
			}
		});

		pi.on("agent_start", async () => activity("thinking", task));
		pi.on("tool_call", async (event) => {
			const input = JSON.stringify(event.input ?? {});
			activity("working", `${event.toolName}: ${input}`);
		});
		pi.on("tool_result", async () => activity("thinking", task));
		pi.on("agent_settled", async () => activity("idle"));
		pi.on("session_shutdown", async () => {
			activity("idle");
			try {
				run(["release", "--name", forkThread], launchArguments);
			} catch {
				// The owner may already have stopped or deleted the thread.
			}
		});
	}

}
