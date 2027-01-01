export interface ToolGuardConfig {
  runId: string;
  executionGeneration: number;
  allowedDocumentVersionIds: string[];
  maxToolCalls: number;
  heartbeatIntervalMs?: number;
  sendHeartbeat: (stage: string, detail?: string) => Promise<void>;
  onHeartbeatRejected?: (reason: string) => void;
}

export const ALLOWED_RESEARCH_TOOLS = new Set([
  "read_outline",
  "read_blocks",
  "read_page_image",
  "search_blocks",
  "compare_runs",
]);

/**
 * Outer local-side research harness guard:
 * - Maintains 20s lease heartbeats to the lab server.
 * - Enforces cancellation checks, hard tool-call budget (default 6),
 *   and strict `allowed_document_version_ids` whitelist gating.
 */
export class ResearchToolGuard {
  private readonly cfg: ToolGuardConfig;
  private readonly allowedVersions: Set<string>;
  private toolCallsUsed = 0;
  private cancelled = false;
  private timer: NodeJS.Timeout | null = null;
  private currentStage = "running";

  constructor(cfg: ToolGuardConfig) {
    this.cfg = cfg;
    this.allowedVersions = new Set(cfg.allowedDocumentVersionIds);
  }

  startHeartbeat(): void {
    if (this.timer) return;
    const intervalMs = this.cfg.heartbeatIntervalMs ?? 20_000;
    this.timer = setInterval(() => {
      if (this.cancelled) return;
      void this.cfg.sendHeartbeat(this.currentStage).catch((err) => {
        this.cancelled = true;
        this.stopHeartbeat();
        this.cfg.onHeartbeatRejected?.(err instanceof Error ? err.message : String(err));
      });
    }, intervalMs);
  }

  setStage(stage: string): void {
    this.currentStage = stage;
  }

  markCancelled(): void {
    this.cancelled = true;
    this.stopHeartbeat();
  }

  stopHeartbeat(): void {
    if (this.timer) {
      clearInterval(this.timer);
      this.timer = null;
    }
  }

  getToolCallsUsed(): number {
    return this.toolCallsUsed;
  }

  /** Gate any Step-2 read-only research tool invocation locally before reaching the server. */
  assertToolCallAllowed(toolName: string, args: Record<string, unknown>): void {
    if (this.cancelled) {
      throw new Error("RUN_CANCELLED: 当前分析已取消，拒绝继续执行工具调用");
    }
    if (!ALLOWED_RESEARCH_TOOLS.has(toolName)) {
      throw new Error(`TOOL_FORBIDDEN: 仅允许只读科研工具，拒绝调用 ${toolName}`);
    }
    if (this.toolCallsUsed >= this.cfg.maxToolCalls) {
      throw new Error(`TOOL_BUDGET_EXCEEDED: 单轮工具调用已达上限 (${this.cfg.maxToolCalls})`);
    }
    const requestedVersionId = args.document_version_id;
    if (
      typeof requestedVersionId === "string" &&
      this.allowedVersions.size > 0 &&
      !this.allowedVersions.has(requestedVersionId)
    ) {
      throw new Error(
        `VERSION_SCOPE_VIOLATION: 论文版本 ${requestedVersionId} 不在本轮锁定范围内`,
      );
    }
    this.toolCallsUsed += 1;
  }
}
