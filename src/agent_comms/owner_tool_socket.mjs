// One native client lifetime for owner-mediated tools.
// A live owner check may wait behind the coordination database; only the
// connection owner ending the socket makes its outcome unavailable.
import { createConnection } from "node:net";
import { AsyncLocalStorage } from "node:async_hooks";

// Whether the request was written decides whether a retry is safe, so each
// answer is its own class; callers never read it out of the message.
class OwnerToolFailure extends Error {
  get name() { return this.constructor.name; }
}

export class ToolNotStarted extends OwnerToolFailure {
  constructor() { super("Tool owner is unavailable; no tool was started."); }
}

export class ToolOutcomeUnknown extends OwnerToolFailure {
  constructor() { super("Tool claim outcome UNKNOWN; inspect before retrying."); }
}

class UnavailableOwnerToolConnection {
  same(other) { return other === this; }

  request() {
    return Promise.reject(new ToolNotStarted());
  }

  execute() {
    return Promise.reject(new ToolNotStarted());
  }

  privateRecovery() {
    return Promise.resolve("Private recovery: this session has no bound Core thread; no launch-tree state was substituted.");
  }
}

export class OwnerToolConnection {
  static #operations = new AsyncLocalStorage();

  static current() {
    return this.#operations.getStore() ?? this.unavailable;
  }

  static run(value, operation) {
    return this.#operations.run(this.capture(value), operation);
  }

  static maxRequest = 1024 * 1024;
  static maxResponse = 64 * 1024 * 1024;
  static unavailable = Object.freeze(new UnavailableOwnerToolConnection());

  static capture(value) {
    if (value === undefined) return this.unavailable;
    if (!value || Object.keys(value).sort().join(",") !== "path,token" ||
        typeof value.path !== "string" || !value.path ||
        typeof value.token !== "string" || !/^[0-9a-f]{64}$/.test(value.token)) {
      throw new TypeError("Invalid per-input tool connection");
    }
    return new this(value.path, value.token);
  }

  #path;
  #token;

  constructor(path, token) {
    this.#path = path;
    this.#token = token;
  }

  same(other) {
    return other instanceof OwnerToolConnection && this.#path === other.#path && this.#token === other.#token;
  }

  request(payload, maxRequest, maxResponse, signal) {
    const request = Buffer.from(JSON.stringify({ ...payload, token: this.#token }) + "\n", "utf8");
    if (request.length > maxRequest) throw new Error("Native tool request exceeds bound");
    return requestOwnerTool(this.#path, request, maxResponse, signal);
  }

  async privateRecovery(signal) {
    const response = await this.request(
      { context: { kind: "compaction" } },
      OwnerToolConnection.maxRequest,
      OwnerToolConnection.maxResponse,
      signal,
    );
    if (response?.ok !== true || typeof response.recovery !== "string") {
      throw new Error(`Private recovery failed: ${JSON.stringify(response)}`);
    }
    return response.recovery;
  }

  async execute(callId, name, args, signal) {
    const response = await this.request(
      { call_id: callId, name, arguments: args, operation: { kind: "execute" } },
      OwnerToolConnection.maxRequest,
      OwnerToolConnection.maxResponse,
      signal,
    );
    if (response?.ok !== true) throw new Error(response?.error ?? "Core tool execution failed.");
    if (!response.result || typeof response.result !== "object" || Array.isArray(response.result)) {
      throw new ToolOutcomeUnknown();
    }
    return response.result;
  }
}

export function requestOwnerTool(path, request, maxResponse, signal) {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) return reject(new ToolNotStarted());
    const socket = createConnection(path);
    const chunks = [];
    let receivedBytes = 0;
    let complete = false;
    // Until the request is written the owner cannot have claimed anything; only a
    // failure after the write leaves the claim's outcome unknown.
    let failure = ToolNotStarted;
    const fail = () => {
      socket.destroy();
      reject(new failure());
    };
    signal?.addEventListener("abort", fail, { once: true });
    socket.once("close", () => signal?.removeEventListener("abort", fail));
    socket.once("error", fail);
    socket.once("connect", () => {
      failure = ToolOutcomeUnknown;
      socket.write(request);
    });
    socket.on("data", (part) => {
      chunks.push(part);
      receivedBytes += part.length;
      if (receivedBytes > maxResponse) return fail();
      if (part.includes(10)) {
        complete = true;
        socket.end();
        try {
          resolve(JSON.parse(Buffer.concat(chunks, receivedBytes).toString("utf8")));
        } catch {
          fail();
        }
      }
    });
    socket.once("end", () => {
      if (!complete) fail();
    });
  });
}
