import type { IpcMain } from "electron";
import type { ConnectionSaveInput, LocalChatSendInput } from "../shared/ipc";
import type { CodexAppServerAdapter } from "./codexAdapter";
import type { ConnectionStore } from "./connectionStore";
import type { LocalChatOrchestrator } from "./localChatOrchestrator";

/**
 * Registers strictly the 3 local-only IPC groups mandated by Xixi v1 contract:
 * 1. `connection:*` (keychain server URL/Bearer token + authenticated server proxy)
 * 2. `localProviders:*` (local Codex read-only probe, model discovery, Stage-B test)
 * 3. `localChat:*` (prepare -> local Codex stream/heartbeat -> complete/fail/cancel)
 *
 * Zero local business database exists in Electron Main.
 */
export function registerIpcHandlers(
  ipcMain: IpcMain,
  deps: {
    connectionStore: ConnectionStore;
    codexAdapter: CodexAppServerAdapter;
    chatOrchestrator: LocalChatOrchestrator;
  },
): void {
  const { connectionStore, codexAdapter, chatOrchestrator } = deps;

  // --- Group 1: connection:* ---
  ipcMain.handle("connection:getConfig", () => connectionStore.getPublicConfig());
  ipcMain.handle("connection:saveConfig", (_e, input: ConnectionSaveInput) =>
    connectionStore.saveConfig(input),
  );
  ipcMain.handle("connection:clearToken", () => connectionStore.clearToken());

  ipcMain.handle("connection:testConnection", async () => {
    try {
      const creds = connectionStore.getCredentials();
      if (!creds.bearerToken) {
        return { ok: false, error: "尚未填写实验室服务器个人 Bearer Token" };
      }
      const resp = await fetch(`${creds.serverBaseUrl}/api/v1/system/info`, {
        headers: { Authorization: `Bearer ${creds.bearerToken}` },
      });
      if (!resp.ok) {
        return {
          ok: false,
          statusCode: resp.status,
          error:
            resp.status === 401
              ? "Bearer Token 无效或未授权 (401)"
              : `服务器返回状态码 ${resp.status}`,
        };
      }
      const info = (await resp.json()) as Record<string, unknown>;
      return { ok: true, statusCode: resp.status, systemInfo: info };
    } catch (err) {
      return {
        ok: false,
        error: err instanceof Error ? err.message : "无法连接到实验室服务器",
      };
    }
  });

  ipcMain.handle(
    "connection:fetchServer",
    async (
      _e,
      req: {
        path: string;
        method?: string;
        headers?: Record<string, string>;
        body?: string | ArrayBuffer;
        binary?: boolean;
      },
    ) => {
      if (!req.path.startsWith("/api/v1/") && req.path !== "/health") {
        throw new Error(`Disallowed API path: ${req.path}`);
      }
      const creds = connectionStore.getCredentials();
      const headers = new Headers(req.headers ?? {});
      if (creds.bearerToken) {
        headers.set("Authorization", `Bearer ${creds.bearerToken}`);
      }
      const bodyInit: string | Uint8Array | undefined =
        req.body instanceof ArrayBuffer ? new Uint8Array(req.body) : req.body;
      const resp = await fetch(`${creds.serverBaseUrl}${req.path}`, {
        method: req.method ?? "GET",
        headers,
        body: bodyInit as never,
      });
      const outHeaders: Record<string, string> = {};
      resp.headers.forEach((value, key) => {
        outHeaders[key.toLowerCase()] = value;
      });
      if (req.binary) {
        const arr = new Uint8Array(await resp.arrayBuffer());
        return { status: resp.status, headers: outHeaders, bytes: arr };
      }
      const text = await resp.text();
      return { status: resp.status, headers: outHeaders, text };
    },
  );

  // --- Group 2: localProviders:* ---
  ipcMain.handle("localProviders:probeCodexLogin", () => codexAdapter.probeLogin());
  ipcMain.handle("localProviders:discoverProviders", () => codexAdapter.discoverProviders());
  ipcMain.handle(
    "localProviders:testMinimalInference",
    (_e, input: { modelId: string; effort: string }) =>
      codexAdapter.testMinimalInference(input.modelId, input.effort),
  );
  ipcMain.handle("localProviders:readProbeDiagnostics", () =>
    codexAdapter.readProbeDiagnostics(),
  );

  // --- Group 3: localChat:* ---
  ipcMain.handle("localChat:sendTurn", (_e, input: LocalChatSendInput) =>
    chatOrchestrator.sendTurn(input),
  );
  ipcMain.handle("localChat:cancelTurn", (_e, runId: string) =>
    chatOrchestrator.cancelTurn(runId),
  );
  ipcMain.handle("localChat:getActiveRuns", () => chatOrchestrator.getActiveRuns());
}
