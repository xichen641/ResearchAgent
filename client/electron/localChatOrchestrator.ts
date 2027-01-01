import type { LocalChatSendInput, LocalChatStreamEvent } from "../shared/ipc";
import type { ActiveCodexTurnHandle, CodexAppServerAdapter } from "./codexAdapter";
import type { ConnectionStore } from "./connectionStore";
import { ResearchToolGuard } from "./researchToolGuard";

interface PrepareApiResponse {
  run_id: string;
  session_id: string;
  execution_generation: number;
  lease_expires_at: string;
  max_tool_calls: number;
  output_json_schema: Record<string, unknown>;
  locked_bundle: {
    allowed_document_version_ids: string[];
    system_instructions: string;
    developer_instructions: string;
    user_prompt: string;
  };
}

interface ActiveRunEntry {
  runId: string;
  sessionId: string;
  generation: number;
  guard: ResearchToolGuard;
  turnHandle: ActiveCodexTurnHandle;
}

/**
 * Coordinates the 3-step Plan-A cross-device chat protocol:
 * 1. POST /sessions/{id}/runs/prepare (server locks bundle + issues 90s lease & generation)
 * 2. Local CodexAppServerAdapter streaming + 20s heartbeat renewal
 * 3. POST /runs/{id}/complete | /fail | /cancel with generation enforcement
 */
export class LocalChatOrchestrator {
  private readonly connectionStore: ConnectionStore;
  private readonly codexAdapter: CodexAppServerAdapter;
  private readonly emitEvent: (event: LocalChatStreamEvent) => void;
  private readonly activeRuns = new Map<string, ActiveRunEntry>();

  constructor(
    connectionStore: ConnectionStore,
    codexAdapter: CodexAppServerAdapter,
    emitEvent: (event: LocalChatStreamEvent) => void,
  ) {
    this.connectionStore = connectionStore;
    this.codexAdapter = codexAdapter;
    this.emitEvent = emitEvent;
  }

  getActiveRuns(): Array<{ runId: string; sessionId: string }> {
    return Array.from(this.activeRuns.values()).map((r) => ({
      runId: r.runId,
      sessionId: r.sessionId,
    }));
  }

  private async serverJson<T>(apiPath: string, method: string, body?: unknown): Promise<T> {
    const creds = this.connectionStore.getCredentials();
    if (!creds.bearerToken) {
      throw new Error("尚未配置实验室服务器 Bearer Token");
    }
    const resp = await fetch(`${creds.serverBaseUrl}${apiPath}`, {
      method,
      headers: {
        Authorization: `Bearer ${creds.bearerToken}`,
        "Content-Type": "application/json",
      },
      body: body !== undefined ? JSON.stringify(body) : undefined,
    });
    const text = await resp.text();
    if (!resp.ok) {
      let msg = `服务器错误 (${resp.status})`;
      try {
        const parsed = JSON.parse(text) as { detail?: { message?: string; code?: string } | string };
        if (typeof parsed.detail === "string") msg = parsed.detail;
        else if (parsed.detail?.message) msg = `${parsed.detail.code ?? resp.status}: ${parsed.detail.message}`;
      } catch {
        if (text) msg = text.slice(0, 300);
      }
      throw new Error(msg);
    }
    return JSON.parse(text) as T;
  }

  async sendTurn(input: LocalChatSendInput): Promise<{ runId: string; executionGeneration: number }> {
    // Enforce zero silent cross-billing fallback: v1 only executes local_subscription Codex.
    if (input.route.billing_mode !== "local_subscription") {
      throw new Error("首版仅支持本机 Codex 订阅（local_subscription），禁止静默切换至其他计费源");
    }

    const prepared = await this.serverJson<PrepareApiResponse>(
      `/api/v1/sessions/${input.sessionId}/runs/prepare`,
      "POST",
      {
        client_request_id: input.clientRequestId,
        prompt: input.prompt,
        scope: input.scope,
        route: input.route,
        execution_mode: "client_local_codex",
      },
    );

    const runId = prepared.run_id;
    const generation = prepared.execution_generation;

    this.emitEvent({
      runId,
      sessionId: input.sessionId,
      type: "prepared",
      payload: {
        executionGeneration: generation,
        leaseExpiresAt: prepared.lease_expires_at,
      },
    });

    const guard = new ResearchToolGuard({
      runId,
      executionGeneration: generation,
      allowedDocumentVersionIds: prepared.locked_bundle.allowed_document_version_ids,
      maxToolCalls: prepared.max_tool_calls,
      heartbeatIntervalMs: 20_000,
      sendHeartbeat: async (stage, detail) => {
        await this.serverJson(`/api/v1/runs/${runId}/heartbeat`, "POST", {
          execution_generation: generation,
          stage,
          detail,
        });
      },
      onHeartbeatRejected: () => {
        // Generation was superseded or run cancelled on server; interrupt local turn immediately.
        const active = this.activeRuns.get(runId);
        if (active) {
          void active.turnHandle.interrupt();
        }
      },
    });
    guard.startHeartbeat();

    const turnHandle = this.codexAdapter.startResearchTurn(
      {
        modelId: input.route.model_id,
        effort: input.route.effort,
        systemInstructions: prepared.locked_bundle.system_instructions,
        developerInstructions: prepared.locked_bundle.developer_instructions,
        userPrompt: prepared.locked_bundle.user_prompt,
        outputJsonSchema: prepared.output_json_schema,
      },
      {
        onProgress: (stage, detail) => {
          guard.setStage(stage);
          this.emitEvent({ runId, sessionId: input.sessionId, type: "progress", stage, detail });
        },
        onDelta: (textDelta) => {
          guard.setStage("streaming");
          this.emitEvent({ runId, sessionId: input.sessionId, type: "delta", textDelta });
        },
      },
    );

    this.activeRuns.set(runId, {
      runId,
      sessionId: input.sessionId,
      generation,
      guard,
      turnHandle,
    });

    void turnHandle.completion.then(async (outcome) => {
      guard.stopHeartbeat();
      this.activeRuns.delete(runId);

      if (outcome.status === "interrupted") {
        // Cancel flow already updated PG17; ignore late local turn termination.
        return;
      }

      if (outcome.status === "completed") {
        try {
          const completed = await this.serverJson<Record<string, unknown>>(
            `/api/v1/runs/${runId}/complete`,
            "POST",
            {
              execution_generation: generation,
              raw_text: outcome.text,
              usage: outcome.usage,
            },
          );
          this.emitEvent({
            runId,
            sessionId: input.sessionId,
            type: "completed",
            payload: completed,
          });
        } catch (err) {
          const msg = err instanceof Error ? err.message : String(err);
          // If server rejected due to STALE_GENERATION after cancel, stay silent.
          if (!msg.includes("STALE_GENERATION")) {
            this.emitEvent({
              runId,
              sessionId: input.sessionId,
              type: "failed",
              errorCode: "COMPLETE_SYNC_FAILED",
              errorMessage: msg,
            });
          }
        }
        return;
      }

      const errorCode = outcome.errorCode ?? "CODEX_FAILED";
      const errorMessage = outcome.errorMessage ?? "本机 Codex 推理失败";
      try {
        await this.serverJson(`/api/v1/runs/${runId}/fail`, "POST", {
          execution_generation: generation,
          error_code: errorCode,
          error_message: errorMessage,
          usage: outcome.usage,
        });
      } catch {
        // Best-effort fail reporting; stale generation errors are harmless.
      }
      this.emitEvent({
        runId,
        sessionId: input.sessionId,
        type: "failed",
        errorCode,
        errorMessage,
      });
    });

    return { runId, executionGeneration: generation };
  }

  /**
   * Cancel protocol:
   * 1. Immediately commit `cancelled` + generation++ on server PG17 (unlocks session input now).
   * 2. Concurrently issue best-effort `turn/interrupt` to the local Codex subprocess.
   */
  async cancelTurn(
    runId: string,
  ): Promise<{ runId: string; status: string; executionGeneration: number }> {
    const active = this.activeRuns.get(runId);
    if (active) {
      active.guard.markCancelled();
      this.activeRuns.delete(runId);
    }

    const serverCancelPromise = this.serverJson<{
      run_id: string;
      status: string;
      execution_generation: number;
    }>(`/api/v1/runs/${runId}/cancel`, "POST");

    const localInterruptPromise = active ? active.turnHandle.interrupt() : Promise.resolve();
    const [serverResp] = await Promise.all([serverCancelPromise, localInterruptPromise]);

    if (active) {
      this.emitEvent({
        runId,
        sessionId: active.sessionId,
        type: "cancelled",
        payload: {
          status: serverResp.status,
          executionGeneration: serverResp.execution_generation,
        },
      });
    }

    return {
      runId: serverResp.run_id,
      status: serverResp.status,
      executionGeneration: serverResp.execution_generation,
    };
  }

  async cancelAllAndShutdown(): Promise<void> {
    const ids = Array.from(this.activeRuns.keys());
    await Promise.allSettled(ids.map((id) => this.cancelTurn(id)));
    await this.codexAdapter.shutdownAll();
  }
}
