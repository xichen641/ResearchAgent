import { mkdtempSync, rmSync } from "node:fs";
import os from "node:os";
import path from "node:path";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { LocalChatStreamEvent } from "../shared/ipc";
import type { ActiveCodexTurnHandle, CodexAppServerAdapter } from "../electron/codexAdapter";
import { ConnectionStore, type SafeStorageLike } from "../electron/connectionStore";
import { LocalChatOrchestrator } from "../electron/localChatOrchestrator";

const fakeSafeStorage: SafeStorageLike = {
  isEncryptionAvailable: () => true,
  encryptString: (s) => Buffer.from(s, "utf8"),
  decryptString: (b) => b.toString("utf8"),
};

afterEach(() => {
  vi.restoreAllMocks();
});

describe("LocalChatOrchestrator Plan-A 3-step protocol", () => {
  it("refuses silent cross-billing fallback when billing_mode != local_subscription", async () => {
    const dir = mkdtempSync(path.join(os.tmpdir(), "xixi-orch-"));
    try {
      const conn = new ConnectionStore(dir, fakeSafeStorage);
      conn.saveConfig({ serverBaseUrl: "http://127.0.0.1:8000", bearerToken: "tok" });
      const fakeAdapter = {} as CodexAppServerAdapter;
      const orch = new LocalChatOrchestrator(conn, fakeAdapter, () => {});

      await expect(
        orch.sendTurn({
          sessionId: "sess-1",
          clientRequestId: "req-1",
          prompt: "test",
          scope: { document_version_ids: [], excerpt_ids: [], block_ids: [], run_ids: [] },
          route: {
            adapter: "OpenAICompatibleAdapter",
            provider_id: "openai_compatible_api",
            model_id: "gpt-4o",
            effort: "medium",
            billing_mode: "api_key",
            capability_slot: "primary_chat",
            catalog_revision: "v1",
            retrieval_mode: "pg_lexical_only",
            vision_enabled: false,
          },
        }),
      ).rejects.toThrow(/禁止静默切换/);
    } finally {
      rmSync(dir, { recursive: true, force: true });
    }
  });

  it("executes prepare -> stream -> complete and handles cancel unlocking cleanly", async () => {
    const dir = mkdtempSync(path.join(os.tmpdir(), "xixi-orch2-"));
    try {
      const conn = new ConnectionStore(dir, fakeSafeStorage);
      conn.saveConfig({ serverBaseUrl: "http://127.0.0.1:8000", bearerToken: "tok" });

      const calledPaths: string[] = [];
      vi.stubGlobal(
        "fetch",
        vi.fn(async (url: string) => {
          const u = new URL(url);
          calledPaths.push(u.pathname);
          if (u.pathname.endsWith("/runs/prepare")) {
            return new Response(
              JSON.stringify({
                run_id: "run-99",
                session_id: "sess-1",
                execution_generation: 1,
                lease_expires_at: new Date(Date.now() + 90_000).toISOString(),
                max_tool_calls: 6,
                output_json_schema: { type: "object" },
                locked_bundle: {
                  allowed_document_version_ids: ["ver-1"],
                  system_instructions: "sys",
                  developer_instructions: "dev",
                  user_prompt: "question",
                },
              }),
              { status: 201 },
            );
          }
          if (u.pathname.endsWith("/cancel")) {
            return new Response(
              JSON.stringify({ run_id: "run-99", status: "cancelled", execution_generation: 2 }),
              { status: 200 },
            );
          }
          return new Response(JSON.stringify({ ok: true }), { status: 200 });
        }),
      );

      let resolveTurn!: (v: { status: "interrupted"; text: string; usage: null }) => void;
      const interruptSpy = vi.fn(async () => {
        resolveTurn({ status: "interrupted", text: "", usage: null });
      });

      const fakeAdapter = {
        startResearchTurn: (_req: unknown, cbs: { onDelta?: (d: string) => void }): ActiveCodexTurnHandle => {
          cbs.onDelta?.("partial ");
          return {
            completion: new Promise((resolve) => {
              resolveTurn = resolve;
            }),
            interrupt: interruptSpy,
          };
        },
        shutdownAll: vi.fn(async () => {}),
      } as unknown as CodexAppServerAdapter;

      const events: LocalChatStreamEvent[] = [];
      const orch = new LocalChatOrchestrator(conn, fakeAdapter, (e) => events.push(e));

      const started = await orch.sendTurn({
        sessionId: "sess-1",
        clientRequestId: "req-2",
        prompt: "比较 E1 和 E2",
        scope: { document_version_ids: ["ver-1"], excerpt_ids: [], block_ids: [], run_ids: [] },
        route: {
          adapter: "CodexAppServerAdapter",
          provider_id: "openai_codex_local",
          model_id: "gpt-5.3-codex",
          effort: "medium",
          billing_mode: "local_subscription",
          capability_slot: "primary_chat",
          catalog_revision: "codex-0.169.0",
          retrieval_mode: "pg_lexical_only",
          vision_enabled: false,
        },
      });
      expect(started.runId).toBe("run-99");
      expect(orch.getActiveRuns()).toHaveLength(1);

      const cancelled = await orch.cancelTurn("run-99");
      expect(cancelled.status).toBe("cancelled");
      expect(cancelled.executionGeneration).toBe(2);
      expect(interruptSpy).toHaveBeenCalledTimes(1);
      expect(orch.getActiveRuns()).toHaveLength(0);
      expect(calledPaths).toEqual(["/api/v1/sessions/sess-1/runs/prepare", "/api/v1/runs/run-99/cancel"]);
      expect(events.some((e) => e.type === "cancelled")).toBe(true);
    } finally {
      rmSync(dir, { recursive: true, force: true });
    }
  });
});
