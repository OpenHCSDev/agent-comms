/** Warm first-class NRA tools (`nra_query`, `nra_query_batch`, `nra_codemod`, `nra_check`) for Pi via `nra-mcp`. */
import { spawn, type ChildProcessWithoutNullStreams } from "node:child_process";
import { existsSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { Type } from "typebox";

interface PendingRequest {
  resolve: (value: Record<string, unknown>) => void;
  reject: (err: Error) => void;
}

class WarmNraMcpClient {
  private proc: ChildProcessWithoutNullStreams | null = null;
  private nextId = 1;
  private pending = new Map<number, PendingRequest>();
  private buffer = Buffer.alloc(0);
  private initialized: Promise<void> | null = null;

  private command(): string {
    const local = join(homedir(), ".local", "bin", "nra-mcp");
    return existsSync(local) ? local : "nra-mcp";
  }

  private ensureProcess(): ChildProcessWithoutNullStreams {
    if (this.proc && !this.proc.killed && this.proc.exitCode === null) {
      return this.proc;
    }
    const child = spawn(this.command(), [], { stdio: ["pipe", "pipe", "pipe"] });
    this.proc = child;
    this.buffer = Buffer.alloc(0);
    this.initialized = null;
    child.stdout.on("data", (chunk: Buffer) => this.onData(chunk));
    child.on("exit", (code) => {
      const err = new Error(`nra-mcp exited (${code ?? "signal"})`);
      for (const p of this.pending.values()) p.reject(err);
      this.pending.clear();
      if (this.proc === child) {
        this.proc = null;
        this.initialized = null;
      }
    });
    child.on("error", (err) => {
      for (const p of this.pending.values()) p.reject(err);
      this.pending.clear();
      if (this.proc === child) {
        this.proc = null;
        this.initialized = null;
      }
    });
    return child;
  }

  private onData(chunk: Buffer): void {
    this.buffer = Buffer.concat([this.buffer, chunk]);
    while (true) {
      const sep = this.buffer.indexOf("\r\n\r\n");
      if (sep === -1) {
        const nl = this.buffer.indexOf("\n");
        if (nl === -1) return;
        const line = this.buffer.subarray(0, nl).toString("utf8").trim();
        this.buffer = this.buffer.subarray(nl + 1);
        if (line.startsWith("{")) this.dispatch(line);
        continue;
      }
      const header = this.buffer.subarray(0, sep).toString("utf8");
      const match = /Content-Length:\s*(\d+)/i.exec(header);
      if (!match) {
        this.buffer = this.buffer.subarray(sep + 4);
        continue;
      }
      const length = Number.parseInt(match[1], 10);
      const bodyStart = sep + 4;
      if (this.buffer.length < bodyStart + length) return;
      const body = this.buffer.subarray(bodyStart, bodyStart + length).toString("utf8");
      this.buffer = this.buffer.subarray(bodyStart + length);
      this.dispatch(body);
    }
  }

  private dispatch(raw: string): void {
    let msg: Record<string, unknown>;
    try {
      msg = JSON.parse(raw) as Record<string, unknown>;
    } catch {
      return;
    }
    const id = msg.id;
    if (typeof id !== "number") return;
    const req = this.pending.get(id);
    if (!req) return;
    this.pending.delete(id);
    if (msg.error && typeof msg.error === "object") {
      const errObj = msg.error as Record<string, unknown>;
      req.reject(new Error(String(errObj.message ?? JSON.stringify(errObj))));
      return;
    }
    req.resolve((msg.result ?? {}) as Record<string, unknown>);
  }

  private sendRaw(payload: Record<string, unknown>): void {
    const proc = this.ensureProcess();
    const json = JSON.stringify(payload);
    const body = Buffer.from(json, "utf8");
    const frame = Buffer.concat([
      Buffer.from(`Content-Length: ${body.length}\r\n\r\n`, "utf8"),
      body,
    ]);
    proc.stdin.write(frame);
  }

  private request(method: string, params: Record<string, unknown>): Promise<Record<string, unknown>> {
    const id = this.nextId++;
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject });
      this.sendRaw({ jsonrpc: "2.0", id, method, params });
    });
  }

  private async ensureInitialized(): Promise<void> {
    this.ensureProcess();
    if (!this.initialized) {
      this.initialized = (async () => {
        await this.request("initialize", {
          protocolVersion: "2024-11-05",
          capabilities: {},
          clientInfo: { name: "pi-nra", version: "1.0.0" },
        });
        this.sendRaw({ jsonrpc: "2.0", method: "notifications/initialized", params: {} });
      })();
    }
    await this.initialized;
  }

  async callTool(name: string, args: Record<string, unknown>): Promise<string> {
    await this.ensureInitialized();
    const result = await this.request("tools/call", { name, arguments: args });
    const content = Array.isArray(result.content) ? result.content : [];
    const text = content
      .map((item) => (item && typeof item === "object" && "text" in item ? String((item as { text: unknown }).text) : ""))
      .filter(Boolean)
      .join("\n");
    if (result.isError) {
      throw new Error(text || `${name} failed`);
    }
    return text;
  }
}

const client = new WarmNraMcpClient();

export default function (pi: ExtensionAPI) {
  pi.registerTool({
    name: "nra_query",
    label: "NRA Query (Fast)",
    description:
      "[FAST LANE: <15ms warm, Turn-0 default BEFORE grep/rg/read_file — NOT heavy-audit] " +
      "Indexed Python brain with zero import tax. Top verbs: symbol (with source=true), mro, " +
      "stale-members, shared-members, file-context, leverage, slice, sinks, parallel-paths, deps.",
    parameters: Type.Object({
      verb: Type.String({ description: "NRA query verb (e.g. symbol, mro, stale-members, shared-members, file-context, leverage, slice, deps)" }),
      targets: Type.Optional(Type.Array(Type.String(), { description: "Target class/symbol/file names" })),
      root: Type.Optional(Type.String({ description: "Repository root path (default '.')" })),
      source: Type.Optional(Type.Boolean({ description: "Include full source + member-read coverage (for symbol)" })),
      include_tests: Type.Optional(Type.Boolean({ description: "Include test files in index" })),
      in_subtree: Type.Optional(Type.String({ description: "Optional subtree filter (--in)" })),
      format: Type.Optional(Type.Union([Type.Literal("text"), Type.Literal("json")])),
    }),
    async execute(_id, params) {
      const text = await client.callTool("nra_query", params as Record<string, unknown>);
      return { content: [{ type: "text", text }], details: {} };
    },
  });

  pi.registerTool({
    name: "nra_query_batch",
    label: "NRA Query Batch (Fast)",
    description:
      "[FAST LANE: <30ms warm, Turn-0 batch — NOT heavy-audit] " +
      "Run multiple nra_query lookups (e.g. mro + symbol + stale-members + file-context) in ONE round-trip.",
    parameters: Type.Object({
      queries: Type.Array(Type.Record(Type.String(), Type.Unknown()), { minItems: 1 }),
      root: Type.Optional(Type.String({ description: "Default repository root path" })),
      include_tests: Type.Optional(Type.Boolean()),
      format: Type.Optional(Type.Union([Type.Literal("text"), Type.Literal("json")])),
    }),
    async execute(_id, params) {
      const text = await client.callTool("nra_query_batch", params as Record<string, unknown>);
      return { content: [{ type: "text", text }], details: {} };
    },
  });

  pi.registerTool({
    name: "nra_codemod",
    label: "NRA Codemod (Fast)",
    description:
      "[FAST LANE: ~8s preflight, atomic refactor — NOT heavy-audit] " +
      "Proof-checked repo-wide Python codemod (dry-run by default; apply=true to write, zero TIME-3 shims). " +
      "Verbs: extract, move, move-package, dissolve, extract-mixin, collapse-mixin, hoist-base, rename-member, rename-param.",
    parameters: Type.Object({
      verb: Type.String({ description: "Codemod verb" }),
      args: Type.Optional(Type.Array(Type.String(), { description: "Verb-specific CLI args/flags" })),
      root: Type.Optional(Type.String({ description: "Repository root path (default '.')" })),
      apply: Type.Optional(Type.Boolean({ description: "Write proved edits to disk (default false = dry-run)" })),
      diff: Type.Optional(Type.Boolean({ description: "Include unified diff" })),
      format: Type.Optional(Type.Union([Type.Literal("text"), Type.Literal("json")])),
    }),
    async execute(_id, params) {
      const text = await client.callTool("nra_codemod", params as Record<string, unknown>);
      return { content: [{ type: "text", text }], details: {} };
    },
  });

  pi.registerTool({
    name: "nra_check",
    label: "NRA Check (Heavy Gate)",
    description:
      "[HEAVY MERGE GATE — run before merge, NOT for Turn-0 lookup (use nra_query first)] " +
      "Full-repo structural audit and --diff-base origin/main --fail-on-new gate.",
    parameters: Type.Object({
      paths: Type.Optional(Type.Array(Type.String())),
      diff_base: Type.Optional(Type.String({ description: "Git ref for --diff-base (e.g. origin/main)" })),
      fail_on_new: Type.Optional(Type.Boolean()),
      no_economics: Type.Optional(Type.Boolean()),
      format: Type.Optional(Type.Union([Type.Literal("text"), Type.Literal("json")])),
    }),
    async execute(_id, params) {
      const text = await client.callTool("nra_check", params as Record<string, unknown>);
      return { content: [{ type: "text", text }], details: {} };
    },
  });
}
