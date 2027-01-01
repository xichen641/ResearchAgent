import { type ChildProcess, spawn } from "node:child_process";
import { mkdtempSync, rmSync } from "node:fs";
import os from "node:os";
import path from "node:path";

export const MAX_RPC_LINE_BYTES = 512 * 1024;

export class JsonRpcError extends Error {
  readonly code: number | null;
  constructor(code: number | null, message: string) {
    super(message);
    this.name = "JsonRpcError";
    this.code = code;
  }
}

export interface JsonRpcNotification {
  method: string;
  params?: unknown;
}

export interface JsonRpcServerRequest {
  id: string | number;
  method: string;
  params?: unknown;
}

export interface StdioTransportOptions {
  executable: string;
  args?: string[];
  /** Never inherit API keys; optionally inherit current CODEX_HOME only when explicitly requested. */
  inheritCodexHome?: boolean;
  onNotification?: (note: JsonRpcNotification) => void;
  onServerRequest?: (req: JsonRpcServerRequest) => Promise<unknown>;
  onStderr?: (chunk: string) => void;
}

interface PendingCall {
  resolve: (result: unknown) => void;
  reject: (err: Error) => void;
  timer: NodeJS.Timeout;
}

/**
 * Controlled stdio JSON-RPC 2.0 transport for `codex app-server`.
 *
 * Security invariants:
 * - Always `shell: false`, `windowsHide: true`, non-detached.
 * - Spawns inside a freshly created empty temp `cwd` and cleans it up on close.
 * - Strips OPENAI_API_KEY / CODEX_API_KEY / CODEX_ACCESS_TOKEN so subscription auth
 *   cannot silently switch to API billing.
 * - Never writes or mutates `~/.codex/config.toml`.
 */
export class CodexStdioTransport {
  private readonly child: ChildProcess;
  private readonly tempCwd: string;
  private readonly pending = new Map<number, PendingCall>();
  private nextId = 1;
  private buffer = Buffer.alloc(0);
  private closed = false;
  private readonly onNotification?: (note: JsonRpcNotification) => void;
  private readonly onServerRequest?: (req: JsonRpcServerRequest) => Promise<unknown>;

  constructor(options: StdioTransportOptions) {
    this.onNotification = options.onNotification;
    this.onServerRequest = options.onServerRequest;
    this.tempCwd = mkdtempSync(path.join(os.tmpdir(), "xixi-codex-"));

    const env: NodeJS.ProcessEnv = { ...process.env };
    if (!options.inheritCodexHome) {
      delete env.CODEX_HOME;
    }
    delete env.OPENAI_API_KEY;
    delete env.CODEX_API_KEY;
    delete env.CODEX_ACCESS_TOKEN;

    const args = options.args ?? ["app-server", "--listen", "stdio://"];
    this.child = spawn(options.executable, args, {
      cwd: this.tempCwd,
      env,
      shell: false,
      windowsHide: true,
      detached: false,
      stdio: ["pipe", "pipe", "pipe"],
    });

    this.child.stdout?.on("data", (chunk: Buffer) => this.handleStdout(chunk));
    this.child.stderr?.on("data", (chunk: Buffer) => {
      options.onStderr?.(chunk.toString("utf8"));
    });
    this.child.on("error", (err) => {
      this.rejectAll(new Error(`Codex process error: ${err.message}`));
    });
    this.child.on("exit", (code, signal) => {
      this.closed = true;
      this.rejectAll(new Error(`Codex process exited (code=${code ?? "null"}, signal=${signal ?? "null"})`));
    });
  }

  private rejectAll(err: Error): void {
    for (const [id, entry] of this.pending.entries()) {
      clearTimeout(entry.timer);
      entry.reject(err);
      this.pending.delete(id);
    }
  }

  private handleStdout(chunk: Buffer): void {
    this.buffer = Buffer.concat([this.buffer, chunk]);
    while (true) {
      const nlIndex = this.buffer.indexOf(0x0a);
      if (nlIndex === -1) {
        if (this.buffer.length > MAX_RPC_LINE_BYTES) {
          this.rejectAll(new Error("Oversized JSON-RPC line from codex app-server"));
          void this.close();
        }
        break;
      }
      const lineBuf = this.buffer.subarray(0, nlIndex);
      this.buffer = this.buffer.subarray(nlIndex + 1);
      if (lineBuf.length > MAX_RPC_LINE_BYTES) {
        this.rejectAll(new Error("Oversized JSON-RPC line from codex app-server"));
        void this.close();
        break;
      }
      const line = lineBuf.toString("utf8").trim();
      if (!line) continue;
      this.dispatchLine(line);
    }
  }

  private dispatchLine(line: string): void {
    let msg: Record<string, unknown>;
    try {
      const parsed: unknown = JSON.parse(line);
      if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) return;
      msg = parsed as Record<string, unknown>;
    } catch {
      return;
    }

    const hasId = msg.id !== undefined && msg.id !== null;
    const hasMethod = typeof msg.method === "string";

    if (hasId && !hasMethod) {
      const numericId = typeof msg.id === "number" ? msg.id : Number(msg.id);
      const pending = this.pending.get(numericId);
      if (!pending) return;
      clearTimeout(pending.timer);
      this.pending.delete(numericId);
      if (msg.error && typeof msg.error === "object") {
        const errObj = msg.error as Record<string, unknown>;
        const code = typeof errObj.code === "number" ? errObj.code : null;
        const message = typeof errObj.message === "string" ? errObj.message : "RPC error";
        pending.reject(new JsonRpcError(code, message));
      } else {
        pending.resolve(msg.result);
      }
      return;
    }

    if (hasId && hasMethod) {
      const req: JsonRpcServerRequest = {
        id: msg.id as string | number,
        method: msg.method as string,
        params: msg.params,
      };
      void this.handleIncomingServerRequest(req);
      return;
    }

    if (!hasId && hasMethod) {
      this.onNotification?.({ method: msg.method as string, params: msg.params });
    }
  }

  private async handleIncomingServerRequest(req: JsonRpcServerRequest): Promise<void> {
    if (!this.onServerRequest) {
      this.sendRaw({
        jsonrpc: "2.0",
        id: req.id,
        error: { code: -32601, message: `Unsupported server request: ${req.method}` },
      });
      return;
    }
    try {
      const result = await this.onServerRequest(req);
      this.sendRaw({ jsonrpc: "2.0", id: req.id, result });
    } catch (err) {
      const message = err instanceof Error ? err.message : "Server request rejected";
      this.sendRaw({
        jsonrpc: "2.0",
        id: req.id,
        error: { code: -32000, message },
      });
    }
  }

  private sendRaw(payload: Record<string, unknown>): void {
    if (this.closed || !this.child.stdin || this.child.stdin.destroyed) {
      throw new Error("Codex stdio transport is closed");
    }
    this.child.stdin.write(`${JSON.stringify(payload)}\n`, "utf8");
  }

  notify(method: string, params?: Record<string, unknown>): void {
    const payload: Record<string, unknown> = { jsonrpc: "2.0", method };
    if (params !== undefined) payload.params = params;
    this.sendRaw(payload);
  }

  request<T = Record<string, unknown>>(
    method: string,
    params?: Record<string, unknown> | null,
    timeoutMs = 20000,
  ): Promise<T> {
    const id = this.nextId++;
    return new Promise<T>((resolve, reject) => {
      const timer = setTimeout(() => {
        this.pending.delete(id);
        reject(new Error(`Codex RPC timeout after ${timeoutMs}ms on ${method}`));
      }, timeoutMs);

      this.pending.set(id, {
        resolve: (val) => resolve(val as T),
        reject,
        timer,
      });

      try {
        const payload: Record<string, unknown> = { jsonrpc: "2.0", id, method };
        if (params !== undefined && params !== null) {
          payload.params = params;
        }
        this.sendRaw(payload);
      } catch (err) {
        clearTimeout(timer);
        this.pending.delete(id);
        reject(err instanceof Error ? err : new Error(String(err)));
      }
    });
  }

  async close(): Promise<void> {
    if (!this.closed) {
      this.closed = true;
      try {
        this.child.stdin?.end();
      } catch {
        // ignore
      }

      await new Promise<void>((resolve) => {
        if (this.child.exitCode !== null || this.child.killed) {
          resolve();
          return;
        }
        const termTimer = setTimeout(() => {
          try {
            this.child.kill("SIGTERM");
          } catch {
            // ignore
          }
        }, 1200);
        const killTimer = setTimeout(() => {
          try {
            this.child.kill("SIGKILL");
          } catch {
            // ignore
          }
          resolve();
        }, 3000);
        this.child.once("exit", () => {
          clearTimeout(termTimer);
          clearTimeout(killTimer);
          resolve();
        });
      });
    }

    try {
      rmSync(this.tempCwd, { recursive: true, force: true });
    } catch {
      // best-effort cleanup
    }
  }
}
