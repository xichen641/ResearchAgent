import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  Eye,
  Plus,
  Send,
  Sparkles,
  Square,
  WifiOff,
} from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import type {
  DiscoveredModelOption,
  ProviderDiscoveryResult,
  RouteSnapshotInput,
  RunInputScopeInput,
} from "../../shared/ipc";
import {
  apiJson,
  cancelLocalCodexTurn,
  previewChatRun,
  sendLocalCodexTurn,
  subscribeLocalChatEvents,
  type RunPreviewData,
  type SessionDetail,
} from "../api/client";
import { useWorkbenchStore } from "../stores/workbenchStore";

interface RightAgentPaneProps {
  spaceId: string;
  providers: ProviderDiscoveryResult[];
  pendingPrompt: string | null;
  onConsumePendingPrompt: () => void;
  onCreateSession: () => Promise<string>;
}

const INFO_BADGE: Record<string, { label: string; cls: string }> = {
  paper_evidence: { label: "论文证据", cls: "bg-[#e6f3ed] text-[#17604f]" },
  user_result: { label: "用户自报结果", cls: "bg-[#eef2ff] text-[#3730a3]" },
  user_view: { label: "用户观点", cls: "bg-[#f3f4f6] text-[#374151]" },
  hypothesis: { label: "待验证假设", cls: "bg-[#fff2d9] text-[#875313]" },
  ai_inference: { label: "AI 推断", cls: "bg-[#f0f9ff] text-[#075985]" },
};

export function RightAgentPane({
  spaceId,
  providers,
  pendingPrompt,
  onConsumePendingPrompt,
  onCreateSession,
}: RightAgentPaneProps) {
  const queryClient = useQueryClient();
  const {
    rightCollapsed,
    activeSessionId,
    activeDocumentVersionId,
    selectedExcerptIds,
    selectedBlockIds,
    selectedRunIds,
    compareBaselineRunId,
    compareCandidateRunId,
    selectedModelId,
    selectedEffort,
    setSelectedModel,
    openDocumentVersion,
    setActiveCenterTab,
  } = useWorkbenchStore();

  const [prompt, setPrompt] = useState("");
  const [composing, setComposing] = useState(false);
  const [activeRunId, setActiveRunId] = useState<string | null>(null);
  const [streamStage, setStreamStage] = useState<string | null>(null);
  const [streamText, setStreamText] = useState<string>("");
  const [sendError, setSendError] = useState<string | null>(null);
  const [previewData, setPreviewData] = useState<RunPreviewData | null>(null);
  const bottomRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (pendingPrompt) {
      setPrompt(pendingPrompt);
      onConsumePendingPrompt();
    }
  }, [pendingPrompt, onConsumePendingPrompt]);

  const codexModels: DiscoveredModelOption[] = useMemo(
    () => providers.flatMap((p) => p.models),
    [providers],
  );
  const codexProvider = providers.find((p) => p.billingMode === "local_subscription") ?? null;

  useEffect(() => {
    if (!selectedModelId && codexModels.length > 0) {
      const def = codexModels.find((m) => m.isDefault) ?? codexModels[0];
      setSelectedModel(def.modelId, def.defaultEffort);
    }
  }, [codexModels, selectedModelId, setSelectedModel]);

  const selectedModel =
    codexModels.find((m) => m.modelId === selectedModelId) ?? codexModels[0] ?? null;

  const sessionQuery = useQuery({
    queryKey: ["sessionDetail", activeSessionId],
    enabled: Boolean(activeSessionId),
    queryFn: () => apiJson<SessionDetail>(`/api/v1/sessions/${activeSessionId}`),
  });

  useEffect(() => {
    const unsub = subscribeLocalChatEvents((ev) => {
      if (ev.sessionId !== activeSessionId) return;
      if (ev.type === "prepared") {
        setActiveRunId(ev.runId);
        setStreamStage("已锁定服务器证据包并签发 90s 本机租约");
        setStreamText("");
      } else if (ev.type === "progress") {
        setStreamStage(ev.detail || ev.stage || "分析中");
      } else if (ev.type === "delta" && ev.textDelta) {
        setStreamText((prev) => prev + ev.textDelta);
      } else if (ev.type === "completed") {
        setActiveRunId(null);
        setStreamStage(null);
        setStreamText("");
        void queryClient.invalidateQueries({ queryKey: ["sessionDetail", activeSessionId] });
        void queryClient.invalidateQueries({ queryKey: ["drafts", spaceId] });
      } else if (ev.type === "cancelled") {
        setActiveRunId(null);
        setStreamStage(null);
        setStreamText("");
        void queryClient.invalidateQueries({ queryKey: ["sessionDetail", activeSessionId] });
      } else if (ev.type === "failed") {
        setActiveRunId(null);
        setStreamStage(null);
        setSendError(ev.errorMessage ?? ev.errorCode ?? "本机 Codex 分析失败");
        void queryClient.invalidateQueries({ queryKey: ["sessionDetail", activeSessionId] });
      }
    });
    return unsub;
  }, [activeSessionId, queryClient, spaceId]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [sessionQuery.data?.messages.length, streamText]);

  if (rightCollapsed) return null;

  const buildScope = (): RunInputScopeInput => ({
    document_version_ids: activeDocumentVersionId ? [activeDocumentVersionId] : [],
    excerpt_ids: selectedExcerptIds,
    block_ids: selectedBlockIds,
    run_ids: selectedRunIds,
    compare_baseline_run_id: compareBaselineRunId,
    compare_candidate_run_id: compareCandidateRunId,
    history_limit: 8,
  });

  const buildRoute = (): RouteSnapshotInput => ({
    adapter: selectedModel?.adapterId ?? "CodexAppServerAdapter",
    provider_id: selectedModel?.providerId ?? "openai_codex_local",
    model_id: selectedModel?.modelId ?? "gpt-5.3-codex",
    effort: selectedEffort || selectedModel?.defaultEffort || "medium",
    billing_mode: "local_subscription",
    capability_slot: "primary_chat",
    catalog_revision: codexProvider?.catalogRevision ?? "local-v1",
    retrieval_mode: "pg_lexical_only",
    vision_enabled: Boolean(selectedModel?.supportsVision),
  });

  const ensureSession = async (): Promise<string> => {
    if (activeSessionId) return activeSessionId;
    return await onCreateSession();
  };

  const handlePreview = async () => {
    if (!prompt.trim()) return;
    setSendError(null);
    const sid = await ensureSession();
    const res = await previewChatRun(sid, prompt.trim(), buildScope(), buildRoute());
    setPreviewData(res);
  };

  const handleSend = async () => {
    if (!prompt.trim() || activeRunId) return;
    setSendError(null);
    if (!selectedModel || codexProvider?.status !== "ready") {
      setSendError(
        codexProvider?.errorMessage ??
          "本机 Codex 未登录或不可用。输入已保留，系统绝不静默切换为付费 API；您仍可正常阅读和对比实验。",
      );
      return;
    }
    try {
      const sid = await ensureSession();
      const textToSend = prompt.trim();
      setPreviewData(null);
      const started = await sendLocalCodexTurn({
        sessionId: sid,
        clientRequestId: crypto.randomUUID(),
        prompt: textToSend,
        scope: buildScope(),
        route: buildRoute(),
      });
      setActiveRunId(started.runId);
      setPrompt("");
      await queryClient.invalidateQueries({ queryKey: ["sessionDetail", sid] });
    } catch (err) {
      setSendError(err instanceof Error ? err.message : "发起分析失败");
    }
  };

  const handleCancel = async () => {
    if (!activeRunId) return;
    const targetRunId = activeRunId;
    setActiveRunId(null);
    setStreamStage(null);
    setStreamText("");
    try {
      await cancelLocalCodexTurn(targetRunId);
      await queryClient.invalidateQueries({ queryKey: ["sessionDetail", activeSessionId] });
    } catch (err) {
      setSendError(err instanceof Error ? err.message : "停止分析失败");
    }
  };

  const messages = sessionQuery.data?.messages ?? [];

  return (
    <aside
      aria-label="Xixi Codex 助手"
      className="flex w-[380px] shrink-0 flex-col border-l border-[#dce4e2] bg-[#fbfcfc]"
    >
      {/* Top Bar */}
      <div className="flex items-center justify-between border-b border-[#dce4e2] px-4 py-3">
        <div className="flex items-center gap-2">
          <Sparkles className="h-4 w-4 text-[#116659]" />
          <span className="text-sm font-semibold text-[#202f36]">
            {sessionQuery.data?.session.title ?? "Xixi Codex"}
          </span>
        </div>
        <button
          type="button"
          onClick={() => void onCreateSession()}
          className="inline-flex items-center gap-1 rounded-md border border-[#cdd9d6] bg-white px-2 py-1 text-xs hover:bg-[#eff6f3]"
        >
          <Plus className="h-3.5 w-3.5" /> 新讨论
        </button>
      </div>

      {/* Messages Feed */}
      <div className="min-h-0 flex-1 space-y-4 overflow-y-auto px-4 py-4 text-xs">
        {messages.length === 0 && !streamText && (
          <div className="rounded-xl border border-[#dce4e2] bg-white p-3.5 text-[#5b6d71]">
            <p className="font-medium text-[#202f36]">本机 Codex 科研分析助手</p>
            <p className="mt-1.5 leading-relaxed">
              默认不上传全库；仅将下方明示的摘录、整表块与选定实验运行发往本机已登录的 Codex（OpenAI）。所有观察建议以草稿形式返回，不直写实验数据。
            </p>
          </div>
        )}

        {messages.map((msg) =>
          msg.role === "user" ? (
            <div
              key={msg.id}
              className="ml-6 rounded-xl rounded-br-sm bg-[#e7f0ed] px-3.5 py-2.5 text-[#202f36]"
            >
              <div className="whitespace-pre-wrap leading-relaxed">{msg.content_text}</div>
            </div>
          ) : (
            <div key={msg.id} className="space-y-2 rounded-xl border border-[#dce4e2] bg-white p-3.5">
              {/* Stale Basis Banner */}
              {msg.stale_basis.changed && (
                <div className="rounded-lg border border-[#ecdab6] bg-[#fffaef] p-2.5 text-[11px] text-[#795020]">
                  <div className="flex items-center gap-1 font-semibold">
                    <AlertTriangle className="h-3.5 w-3.5" /> 依据已变化
                  </div>
                  {msg.stale_basis.diffs.map((d, idx) => (
                    <div key={idx} className="mt-0.5">
                      {d.reason}
                    </div>
                  ))}
                </div>
              )}

              {msg.blocks.length > 0 ? (
                msg.blocks.map((blk, idx) => {
                  const badge = INFO_BADGE[blk.information_type] ?? INFO_BADGE.ai_inference;
                  return (
                    <div key={idx} className="space-y-1">
                      <div className="flex items-center gap-1.5">
                        <span className={`rounded px-1.5 py-0.5 text-[10px] font-semibold ${badge.cls}`}>
                          {badge.label}
                        </span>
                        {blk.title && <span className="font-semibold text-[#202f36]">{blk.title}</span>}
                      </div>
                      <p className="whitespace-pre-wrap leading-relaxed text-[#202f36]">{blk.text}</p>
                      {blk.citations.length > 0 && (
                        <div className="flex flex-wrap gap-1.5 pt-1">
                          {blk.citations.map((cit, cIdx) => (
                            <button
                              key={cIdx}
                              type="button"
                              onClick={() =>
                                openDocumentVersion(cit.document_version_id, cit.page_number, {
                                  documentVersionId: cit.document_version_id,
                                  pageNumber: cit.page_number,
                                  quote: cit.quote,
                                })
                              }
                              className={`rounded border px-2 py-0.5 text-[11px] underline-offset-2 hover:underline ${
                                cit.verified
                                  ? "border-[#d2e6dc] bg-[#f1f8f4] text-[#116659]"
                                  : "border-[#ecdab6] bg-[#fffaef] text-[#875313]"
                              }`}
                              title={cit.verification_note ?? cit.quote}
                            >
                              {cit.verified ? "✓ " : "⚠ "}p.{cit.page_number} · {cit.quote.slice(0, 26)}
                            </button>
                          ))}
                        </div>
                      )}
                    </div>
                  );
                })
              ) : (
                <div className="whitespace-pre-wrap leading-relaxed">{msg.content_text}</div>
              )}

              {msg.warnings.length > 0 && (
                <div className="rounded bg-[#fff8e8] p-2 text-[11px] text-[#795020]">
                  {msg.warnings.join("；")}
                </div>
              )}

              {msg.draft_ids.length > 0 && (
                <button
                  type="button"
                  onClick={() => setActiveCenterTab("pending")}
                  className="mt-1 inline-flex items-center gap-1 rounded-md bg-[#e6f3ed] px-2.5 py-1 text-[11px] font-semibold text-[#116659] hover:bg-[#d2e6dc]"
                >
                  查看生成的 {msg.draft_ids.length} 条待确认草稿 →
                </button>
              )}
            </div>
          ),
        )}

        {(streamStage || streamText) && (
          <div className="space-y-1.5 rounded-xl border border-[#116659]/40 bg-[#f1f8f4] p-3">
            <div className="font-medium text-[#116659]">● {streamStage ?? "本机 Codex 生成中..."}</div>
            {streamText && (
              <pre className="max-h-48 overflow-auto whitespace-pre-wrap font-sans text-[11px] text-[#202f36]">
                {streamText}
              </pre>
            )}
          </div>
        )}
        <div ref={bottomRef} />
      </div>

      {/* Bottom Composer + Unified Model Selector + Outbound Scope */}
      <div className="space-y-2.5 border-t border-[#dce4e2] bg-white p-3.5 text-xs">
        {/* Unified Model Selector */}
        <div className="flex flex-wrap items-center gap-1.5">
          <select
            aria-label="统一模型选择器"
            value={selectedModel?.modelId ?? ""}
            onChange={(e) => {
              const found = codexModels.find((m) => m.modelId === e.target.value);
              if (found) setSelectedModel(found.modelId, found.defaultEffort);
            }}
            className="min-w-0 flex-1 rounded-lg border border-[#cdd9d6] bg-white px-2 py-1.5 text-xs"
          >
            {codexModels.length === 0 ? (
              <option value="">本机 Codex 未登录 / 无可用型号</option>
            ) : (
              codexModels.map((m) => (
                <option key={m.modelId} value={m.modelId}>
                  {m.displayName} · {m.billingBadge}
                </option>
              ))
            )}
          </select>

          {selectedModel && (
            <select
              aria-label="推理努力等级"
              value={selectedEffort}
              onChange={(e) => setSelectedModel(selectedModel.modelId, e.target.value)}
              className="rounded-lg border border-[#cdd9d6] bg-white px-2 py-1.5 text-xs"
            >
              {selectedModel.supportedEfforts.map((ef) => (
                <option key={ef} value={ef}>
                  {ef}
                </option>
              ))}
            </select>
          )}
        </div>

        {/* Capability / Billing Status Pills */}
        <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
          <span className="rounded bg-[#e6f3ed] px-1.5 py-0.5 font-medium text-[#17604f]">
            primary_chat · 本机订阅
          </span>
          <span className="rounded bg-[#fff2d9] px-1.5 py-0.5 text-[#875313]">
            检索：pg_lexical_only
          </span>
          <span className="rounded bg-[#f4f7f6] px-1.5 py-0.5 text-[#5b6d71]">
            vision：{selectedModel?.supportsVision ? "支持" : "关闭"}
          </span>
        </div>

        {/* Locked Scope Summary */}
        <div className="rounded-lg bg-[#edf3f1] px-2.5 py-2 text-[11px] text-[#202f36]">
          <div className="flex items-center justify-between">
            <span className="font-medium">
              本轮外发范围：{selectedExcerptIds.length} 摘录 · {selectedBlockIds.length} 结构块 ·{" "}
              {selectedRunIds.length} 运行
            </span>
            <button
              type="button"
              onClick={() => void handlePreview()}
              disabled={!prompt.trim()}
              className="inline-flex items-center gap-0.5 font-semibold text-[#116659] underline disabled:opacity-40"
            >
              <Eye className="h-3 w-3" /> 预览外发
            </button>
          </div>
          {previewData && (
            <div className="mt-1.5 space-y-1 border-t border-[#cdd9d6] pt-1.5 text-[11px] text-[#5b6d71]">
              <div>
                共 {previewData.total_outbound_chars} 字符 · 水位 records_revision=
                {previewData.records_revision}
              </div>
              <div>{previewData.destination_notice}</div>
            </div>
          )}
        </div>

        {sendError && (
          <div className="flex items-start gap-1.5 rounded-lg border border-[#ecdab6] bg-[#fffaef] p-2 text-[11px] text-[#795020]">
            <WifiOff className="mt-0.5 h-3.5 w-3.5 shrink-0" />
            <span>{sendError}</span>
          </div>
        )}

        <textarea
          rows={3}
          value={prompt}
          onChange={(e) => setPrompt(e.target.value)}
          onCompositionStart={() => setComposing(true)}
          onCompositionEnd={() => setComposing(false)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey && !composing) {
              e.preventDefault();
              void handleSend();
            }
          }}
          placeholder="输入科研问题（Enter 发送，Shift+Enter 换行；不自动修改实验结果）..."
          className="w-full resize-none rounded-lg border border-[#cdd9d6] bg-white p-2.5 text-xs focus:border-[#116659] focus:outline-none"
        />

        <div className="flex justify-end gap-2">
          {activeRunId ? (
            <button
              type="button"
              onClick={() => void handleCancel()}
              className="inline-flex items-center gap-1.5 rounded-lg bg-[#875313] px-4 py-1.5 font-medium text-white hover:opacity-90"
            >
              <Square className="h-3.5 w-3.5" /> 停止分析（立即解锁重发）
            </button>
          ) : (
            <button
              type="button"
              onClick={() => void handleSend()}
              disabled={!prompt.trim()}
              className="inline-flex items-center gap-1.5 rounded-lg bg-[#116659] px-4 py-1.5 font-medium text-white hover:bg-[#0b493f] disabled:opacity-40"
            >
              <Send className="h-3.5 w-3.5" /> 发送至本机 Codex
            </button>
          )}
        </div>
      </div>
    </aside>
  );
}
