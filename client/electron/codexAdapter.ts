import { appendFileSync, existsSync, mkdirSync, readFileSync } from "node:fs";
import path from "node:path";
import type {
  DiscoveredModelOption,
  LocalCodexLoginStatus,
  MinimalInferenceProbeResult,
  ProviderDiscoveryResult,
} from "../shared/ipc";
import { readCodexCliVersion, resolveCodexExecutable } from "./codexExecutable";
import {
  CodexStdioTransport,
  JsonRpcError,
  type JsonRpcNotification,
  type JsonRpcServerRequest,
} from "./codexTransport";

export const CODEX_PROVIDER_ID = "openai_codex_local";
export const CODEX_ADAPTER_ID = "CodexAppServerAdapter";

export interface CodexTurnRequest {
  modelId: string;
  effort: string;
  systemInstructions: string;
  developerInstructions: string;
  userPrompt: string;
  outputJsonSchema: Record<string, unknown>;
}

export interface CodexTurnCallbacks {
  onStarted?: (info: { threadId: string; turnId: string }) => void;
  onProgress?: (stage: string, detail: string) => void;
  onDelta?: (delta: string) => void;
  onDynamicToolCall?: (req: JsonRpcServerRequest) => Promise<unknown>;
}

export interface CodexTurnCompletion {
  status: "completed" | "interrupted" | "failed";
  text: string;
  usage: Record<string, unknown> | null;
  errorCode?: string;
  errorMessage?: string;
}

export interface ActiveCodexTurnHandle {
  completion: Promise<CodexTurnCompletion>;
  interrupt: () => Promise<void>;
}

function sanitizePlanType(value: unknown): string | null {
  if (typeof value === "string" && value.trim()) {
    return value.trim().slice(0, 32);
  }
  return null;
}

/**
 * Hard-deny all privileged / side-effecting server requests from Codex.
 * Xixi enforces strict read-only research isolation regardless of user ~/.codex settings.
 */
export async function handleCodexServerRequestSafely(
  req: JsonRpcServerRequest,
  onDynamicToolCall?: (req: JsonRpcServerRequest) => Promise<unknown>,
): Promise<unknown> {
  if (req.method === "item/tool/call" && onDynamicToolCall) {
    return await onDynamicToolCall(req);
  }
  if (
    req.method === "item/commandExecution/requestApproval" ||
    req.method === "item/fileChange/requestApproval" ||
    req.method === "item/permissions/requestApproval" ||
    req.method === "execCommandApproval" ||
    req.method === "applyPatchApproval"
  ) {
    return { decision: "decline" };
  }
  throw new Error(`Xixi security policy blocks server request: ${req.method}`);
}

export function classifyCodexError(err: unknown): {
  category:
    | "cli_not_found"
    | "timeout"
    | "unauthorized"
    | "network"
    | "parse_error"
    | "process_failed";
  code: string;
  message: string;
} {
  const message = err instanceof Error ? err.message : String(err);
  const lower = message.toLowerCase();
  if (lower.includes("timeout")) {
    return { category: "timeout", code: "CODEX_TIMEOUT", message };
  }
  if (lower.includes("unauthorized") || lower.includes("signed out") || lower.includes("auth")) {
    return { category: "unauthorized", code: "SIGNED_OUT", message };
  }
  if (lower.includes("rate limit") || lower.includes("quota") || lower.includes("429")) {
    return { category: "process_failed", code: "RATE_LIMITED", message };
  }
  if (lower.includes("network") || lower.includes("enotfound") || lower.includes("econnrefused")) {
    return { category: "network", code: "NETWORK_UNAVAILABLE", message };
  }
  return { category: "process_failed", code: "CODEX_EXECUTION_FAILED", message };
}

export class CodexAppServerAdapter {
  private readonly diagnosticsLogPath: string;
  private readonly executableOverride?: string;
  private readonly activeTurns = new Set<() => Promise<void>>();

  constructor(userDataDir: string, options?: { executableOverride?: string }) {
    this.diagnosticsLogPath = path.join(userDataDir, "provider_probe.jsonl");
    this.executableOverride = options?.executableOverride;
  }

  private getExecutable(): string | null {
    return this.executableOverride ?? resolveCodexExecutable();
  }

  /** Persist sanitized, zero-PII probe diagnostics strictly on the local client machine. */
  private writeSanitizedProbeLog(entry: Record<string, unknown>): void {
    const forbidden = new Set(["email", "userId", "accountId", "workspaceName", "token", "accessToken"]);
    const sanitized: Record<string, unknown> = { timestamp: new Date().toISOString() };
    for (const [k, v] of Object.entries(entry)) {
      if (!forbidden.has(k)) {
        sanitized[k] = v;
      }
    }
    try {
      mkdirSync(path.dirname(this.diagnosticsLogPath), { recursive: true });
      appendFileSync(this.diagnosticsLogPath, `${JSON.stringify(sanitized)}\n`, "utf8");
    } catch {
      // non-fatal local log write
    }
  }

  readProbeDiagnostics(limit = 30): Array<Record<string, unknown>> {
    if (!existsSync(this.diagnosticsLogPath)) {
      return [];
    }
    try {
      const lines = readFileSync(this.diagnosticsLogPath, "utf8")
        .split(/\r?\n/)
        .map((l) => l.trim())
        .filter(Boolean)
        .slice(-limit);
      return lines.map((line) => JSON.parse(line) as Record<string, unknown>);
    } catch {
      return [];
    }
  }

  private async openInitializedTransport(
    callbacks?: {
      onNotification?: (note: JsonRpcNotification) => void;
      onServerRequest?: (req: JsonRpcServerRequest) => Promise<unknown>;
    },
  ): Promise<{ transport: CodexStdioTransport; executable: string }> {
    const executable = this.getExecutable();
    if (!executable) {
      throw new Error("未检测到本机 codex 可执行文件，请先安装并登录 Codex CLI");
    }
    const transport = new CodexStdioTransport({
      executable,
      onNotification: callbacks?.onNotification,
      onServerRequest: callbacks?.onServerRequest,
    });
    try {
      await transport.request("initialize", {
        clientInfo: { name: "xixi_desktop_client", version: "0.1.0" },
      });
      transport.notify("initialized", {});
      return { transport, executable };
    } catch (err) {
      await transport.close();
      throw err;
    }
  }

  /**
   * Read-only login & quota negotiation (`account/read` + `account/rateLimits/read`),
   * stripping all PII (email, userId, accountId, workspaceName, tokens).
   */
  async probeLogin(): Promise<LocalCodexLoginStatus> {
    const executable = this.getExecutable();
    if (!executable) {
      return {
        ok: false,
        cliVersion: null,
        loginMethod: "unknown",
        planType: null,
        ordinaryUsageAllowed: null,
        methodsUsed: [],
        errorCategory: "cli_not_found",
        errorMessage: "未找到本机 codex CLI；仍可连接实验室服务器阅读论文与对比实验",
      };
    }

    const cliVersion = readCodexCliVersion(executable);
    let transport: CodexStdioTransport | null = null;
    try {
      const opened = await this.openInitializedTransport({
        onServerRequest: (req) => handleCodexServerRequestSafely(req),
      });
      transport = opened.transport;

      const methodsUsed: string[] = [];
      let loginMethod: LocalCodexLoginStatus["loginMethod"] = "unknown";
      let planType: string | null = null;
      let ordinaryUsageAllowed: boolean | null = null;

      try {
        const accRes = await transport.request<Record<string, unknown>>("account/read", {
          refreshToken: false,
        });
        methodsUsed.push("account/read");
        const account = accRes.account;
        if (account === null || account === undefined) {
          loginMethod = accRes.requiresOpenaiAuth ? "signed_out" : "unknown";
        } else if (typeof account === "object") {
          const accObj = account as Record<string, unknown>;
          const accType = accObj.type;
          if (accType === "chatgpt") {
            loginMethod = "chatgpt";
            planType = sanitizePlanType(accObj.planType);
          } else if (accType === "apiKey") {
            loginMethod = "api_key";
          } else {
            loginMethod = "other";
          }
        }
      } catch (err) {
        if (!(err instanceof JsonRpcError && err.code === -32601)) {
          throw err;
        }
      }

      try {
        const rlRes = await transport.request<Record<string, unknown>>("account/rateLimits/read", null);
        methodsUsed.push("account/rateLimits/read");
        const rateLimits = rlRes.rateLimits as Record<string, unknown> | undefined;
        const rlPlan = sanitizePlanType(rateLimits?.planType);
        if (!planType && rlPlan) planType = rlPlan;
        if (typeof rlRes.ordinaryUsageAllowed === "boolean") {
          ordinaryUsageAllowed = rlRes.ordinaryUsageAllowed;
        }
        if (loginMethod === "unknown" && rlPlan) {
          loginMethod = "chatgpt";
        }
      } catch (err) {
        if (methodsUsed.length === 0) {
          throw err;
        }
      }

      const status: LocalCodexLoginStatus = {
        ok: true,
        cliVersion,
        loginMethod,
        planType,
        ordinaryUsageAllowed,
        methodsUsed,
      };
      this.writeSanitizedProbeLog({ kind: "login_probe", ...status });
      return status;
    } catch (err) {
      const classified = classifyCodexError(err);
      const status: LocalCodexLoginStatus = {
        ok: false,
        cliVersion,
        loginMethod: "unknown",
        planType: null,
        ordinaryUsageAllowed: null,
        methodsUsed: [],
        errorCategory: classified.category,
        errorMessage: classified.message,
      };
      this.writeSanitizedProbeLog({ kind: "login_probe", ...status });
      return status;
    } finally {
      if (transport) await transport.close();
    }
  }

  /**
   * Stage A: Two-phase model discovery (`model/list` pagination with duplicate-cursor guard).
   * Also returns reserved v2 placeholders for API Key and local/server open-source models
   * so the unified model selector clearly displays billing boundaries without silent fallback.
   */
  async discoverProviders(): Promise<ProviderDiscoveryResult[]> {
    const login = await this.probeLogin();
    const models: DiscoveredModelOption[] = [];
    let catalogRevision = `codex-${login.cliVersion ?? "unknown"}`;
    let status: ProviderDiscoveryResult["status"] = "unavailable";
    let errorCategory: string | undefined = login.errorCategory;
    let errorMessage: string | undefined = login.errorMessage;

    if (login.ok && login.loginMethod === "chatgpt") {
      let transport: CodexStdioTransport | null = null;
      try {
        const opened = await this.openInitializedTransport({
          onServerRequest: (req) => handleCodexServerRequestSafely(req),
        });
        transport = opened.transport;

        let cursor: string | null = null;
        const seenCursors = new Set<string>();
        while (true) {
          const params: Record<string, unknown> = { limit: 50, includeHidden: false };
          if (cursor) params.cursor = cursor;
          const res = await transport.request<{
            data?: Array<Record<string, unknown>>;
            nextCursor?: string | null;
          }>("model/list", params);
          for (const raw of res.data ?? []) {
            if (raw.hidden === true) continue;
            const modelId = String(raw.model ?? raw.id ?? "").trim();
            if (!modelId) continue;
            const inputModalities = Array.isArray(raw.inputModalities)
              ? raw.inputModalities.map(String)
              : ["text"];
            const efforts = Array.isArray(raw.supportedReasoningEfforts)
              ? raw.supportedReasoningEfforts
                  .map((e) =>
                    typeof e === "object" && e && "reasoningEffort" in e
                      ? String((e as Record<string, unknown>).reasoningEffort)
                      : String(e),
                  )
                  .filter(Boolean)
              : ["medium"];
            models.push({
              adapterId: CODEX_ADAPTER_ID,
              providerId: CODEX_PROVIDER_ID,
              modelId,
              displayName: String(raw.displayName ?? modelId),
              billingMode: "local_subscription",
              billingBadge: "Codex · 本机 ChatGPT 订阅",
              capabilitySlot: "primary_chat",
              inputModalities,
              supportsVision: inputModalities.includes("image"),
              defaultEffort: String(raw.defaultReasoningEffort ?? efforts[0] ?? "medium"),
              supportedEfforts: efforts.length > 0 ? efforts : ["medium"],
              isDefault: Boolean(raw.isDefault),
            });
          }
          const next = typeof res.nextCursor === "string" && res.nextCursor ? res.nextCursor : null;
          if (!next || seenCursors.has(next)) {
            break;
          }
          seenCursors.add(next);
          cursor = next;
        }
        status = models.length > 0 ? "ready" : "unavailable";
        if (models.length === 0) {
          errorCategory = "empty_catalog";
          errorMessage = "Codex 已登录，但 model/list 返回空目录";
        }
        catalogRevision = `${login.cliVersion ?? "codex"}:${models.length}`;
      } catch (err) {
        const classified = classifyCodexError(err);
        status = "unavailable";
        errorCategory = classified.category;
        errorMessage = classified.message;
      } finally {
        if (transport) await transport.close();
      }
    } else if (login.ok && login.loginMethod === "signed_out") {
      status = "signed_out";
      errorCategory = "unauthorized";
      errorMessage = "本机 Codex 未登录 ChatGPT 订阅（不会静默切换到 API 计费）";
    } else if (login.ok && login.loginMethod === "api_key") {
      status = "unavailable";
      errorCategory = "unauthorized";
      errorMessage = "检测到本机 Codex 处于 api_key 模式；首版 local_subscription 仅接受 ChatGPT 订阅登录态";
    }

    const codexProvider: ProviderDiscoveryResult = {
      providerId: CODEX_PROVIDER_ID,
      adapterId: CODEX_ADAPTER_ID,
      billingMode: "local_subscription",
      billingBadge: "Codex · 本机 ChatGPT 订阅",
      status,
      catalogRevision,
      login,
      models,
      errorCategory,
      errorMessage,
    };

    // Reserved v2 providers (visible for transparency; never silently activated)
    const reservedProviders: ProviderDiscoveryResult[] = [
      {
        providerId: "openai_compatible_api",
        adapterId: "OpenAICompatibleAdapter",
        billingMode: "api_key",
        billingBadge: "API Key · 二期预留",
        status: "reserved_v2",
        catalogRevision: "reserved-v2",
        login: null,
        models: [],
        errorMessage: "首版仅启用本机 Codex 订阅，绝不静默切换至 API 计费",
      },
      {
        providerId: "lab_server_local_model",
        adapterId: "OpenAICompatibleAdapter",
        billingMode: "local_model",
        billingBadge: "服务器开源模型 · 二期预留",
        status: "reserved_v2",
        catalogRevision: "reserved-v2",
        login: null,
        models: [],
        errorMessage: "二期通过 server_managed 模式挂载实验室 GPU 开源模型与 pgvector",
      },
    ];

    return [codexProvider, ...reservedProviders];
  }

  /**
   * Stage B: Minimal zero-research-data inference probe.
   * Never writes into any research session, executes zero tools, and logs zero PII locally.
   */
  async testMinimalInference(modelId: string, effort: string): Promise<MinimalInferenceProbeResult> {
    const started = Date.now();
    const handle = this.startResearchTurn(
      {
        modelId,
        effort,
        systemInstructions: "You are running a minimal connectivity check. Reply strictly with JSON.",
        developerInstructions: "No research materials are attached. Do not invoke any tools.",
        userPrompt: "Reply with summary='ok' and one short block.",
        outputJsonSchema: {
          type: "object",
          additionalProperties: false,
          required: ["status"],
          properties: { status: { type: "string" } },
        },
      },
      {},
    );
    const completion = await handle.completion;
    const latencyMs = Date.now() - started;
    const result: MinimalInferenceProbeResult = {
      ok: completion.status === "completed" && completion.text.trim().length > 0,
      providerId: CODEX_PROVIDER_ID,
      modelId,
      effort,
      latencyMs,
      checkedAt: new Date().toISOString(),
      errorCategory: completion.status === "completed" ? undefined : completion.errorCode,
      errorMessage: completion.errorMessage,
    };
    this.writeSanitizedProbeLog({ kind: "minimal_inference_probe", ...result });
    return result;
  }

  /**
   * Start a controlled, ephemeral, read-only Codex turn aligned with codex-cli 0.169.0.
   */
  startResearchTurn(
    req: CodexTurnRequest,
    callbacks: CodexTurnCallbacks,
  ): ActiveCodexTurnHandle {
    let transport: CodexStdioTransport | null = null;
    let threadId: string | null = null;
    let turnId: string | null = null;
    let interrupted = false;
    let accumulatedText = "";
    let latestUsage: Record<string, unknown> | null = null;

    let resolveCompletion!: (val: CodexTurnCompletion) => void;
    const completion = new Promise<CodexTurnCompletion>((resolve) => {
      resolveCompletion = resolve;
    });

    const interrupt = async (): Promise<void> => {
      interrupted = true;
      if (transport && threadId && turnId) {
        try {
          await transport.request("turn/interrupt", { threadId, turnId }, 4000);
        } catch {
          // Best-effort upstream interrupt; server PG17 already incremented generation.
        }
      }
      if (transport) {
        await transport.close();
      }
    };

    this.activeTurns.add(interrupt);

    void (async () => {
      try {
        let finalTurnSettled = false;
        let resolveTurnWait!: (val: CodexTurnCompletion) => void;
        const turnDonePromise = new Promise<CodexTurnCompletion>((resolve) => {
          resolveTurnWait = resolve;
        });

        const opened = await this.openInitializedTransport({
          onServerRequest: (srvReq) =>
            handleCodexServerRequestSafely(srvReq, callbacks.onDynamicToolCall),
          onNotification: (note) => {
            const params = (note.params ?? {}) as Record<string, unknown>;
            if (note.method === "item/agentMessage/delta") {
              const delta = typeof params.delta === "string" ? params.delta : "";
              if (delta) {
                accumulatedText += delta;
                callbacks.onDelta?.(delta);
              }
            } else if (note.method === "thread/tokenUsage/updated") {
              if (params.tokenUsage && typeof params.tokenUsage === "object") {
                latestUsage = params.tokenUsage as Record<string, unknown>;
              }
            } else if (note.method === "item/started") {
              const item = params.item as Record<string, unknown> | undefined;
              if (item && item.type === "agentMessage") {
                callbacks.onProgress?.("generating", "正在生成结构化科研分析");
              }
            } else if (note.method === "item/completed") {
              const item = params.item as Record<string, unknown> | undefined;
              if (item && item.type === "agentMessage" && typeof item.text === "string" && !accumulatedText) {
                accumulatedText = item.text;
              }
            } else if (note.method === "turn/completed" && !finalTurnSettled) {
              finalTurnSettled = true;
              const turn = (params.turn ?? {}) as Record<string, unknown>;
              const turnStatus = String(turn.status ?? "completed");
              if (Array.isArray(turn.items) && !accumulatedText) {
                for (const item of turn.items as Array<Record<string, unknown>>) {
                  if (item.type === "agentMessage" && typeof item.text === "string") {
                    accumulatedText += item.text;
                  }
                }
              }
              if (turnStatus === "completed") {
                resolveTurnWait({ status: "completed", text: accumulatedText, usage: latestUsage });
              } else if (turnStatus === "interrupted" || interrupted) {
                resolveTurnWait({ status: "interrupted", text: accumulatedText, usage: latestUsage });
              } else {
                const errObj = (turn.error ?? {}) as Record<string, unknown>;
                const msg = typeof errObj.message === "string" ? errObj.message : "Codex turn failed";
                const classified = classifyCodexError(new Error(msg));
                resolveTurnWait({
                  status: "failed",
                  text: accumulatedText,
                  usage: latestUsage,
                  errorCode: classified.code,
                  errorMessage: msg,
                });
              }
            } else if (note.method === "error" && !finalTurnSettled) {
              const willRetry = Boolean(params.willRetry);
              if (!willRetry) {
                finalTurnSettled = true;
                const errObj = (params.error ?? {}) as Record<string, unknown>;
                const msg = typeof errObj.message === "string" ? errObj.message : "Codex stream error";
                const classified = classifyCodexError(new Error(msg));
                resolveTurnWait({
                  status: "failed",
                  text: accumulatedText,
                  usage: latestUsage,
                  errorCode: classified.code,
                  errorMessage: msg,
                });
              }
            }
          },
        });
        transport = opened.transport;

        callbacks.onProgress?.("starting_thread", "启动本机受控只读 Codex 会话");
        const threadRes = await transport.request<{ thread: { id: string } }>("thread/start", {
          model: req.modelId,
          ephemeral: true,
          sandbox: "read-only",
          approvalPolicy: "never",
          baseInstructions: req.systemInstructions,
          developerInstructions: req.developerInstructions,
        });
        threadId = threadRes.thread.id;

        if (interrupted) {
          resolveCompletion({ status: "interrupted", text: accumulatedText, usage: latestUsage });
          return;
        }

        callbacks.onProgress?.("starting_turn", "发送锁定证据包至本机 Codex");
        const turnRes = await transport.request<{ turn: { id: string } }>("turn/start", {
          threadId,
          model: req.modelId,
          effort: req.effort,
          approvalPolicy: "never",
          sandboxPolicy: { type: "readOnly", networkAccess: false },
          disabledPluginIds: [],
          outputSchema: req.outputJsonSchema,
          input: [{ type: "text", text: req.userPrompt, text_elements: [] }],
        });
        turnId = turnRes.turn.id;
        callbacks.onStarted?.({ threadId, turnId });

        const outcome = await turnDonePromise;
        resolveCompletion(outcome);
      } catch (err) {
        if (interrupted) {
          resolveCompletion({ status: "interrupted", text: accumulatedText, usage: latestUsage });
        } else {
          const classified = classifyCodexError(err);
          resolveCompletion({
            status: "failed",
            text: accumulatedText,
            usage: latestUsage,
            errorCode: classified.code,
            errorMessage: classified.message,
          });
        }
      } finally {
        this.activeTurns.delete(interrupt);
        if (transport) {
          await transport.close();
        }
      }
    })();

    return { completion, interrupt };
  }

  async shutdownAll(): Promise<void> {
    const runners = Array.from(this.activeTurns);
    await Promise.allSettled(runners.map((fn) => fn()));
  }
}
