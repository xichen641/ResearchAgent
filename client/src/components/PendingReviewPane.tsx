import { useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, Check, X } from "lucide-react";
import { useState } from "react";
import { apiJson, type ResearchDraft, type ResearchNote } from "../api/client";

interface PendingReviewPaneProps {
  spaceId: string;
  drafts: ResearchDraft[];
  notes: ResearchNote[];
}

export function PendingReviewPane({ spaceId, drafts, notes }: PendingReviewPaneProps) {
  const queryClient = useQueryClient();
  const [errorBanner, setErrorBanner] = useState<string | null>(null);

  const pendingDrafts = drafts.filter((d) => d.status === "pending");
  const reviewNotes = notes.filter((n) => n.needs_review && n.latest.status === "active");
  const activeNotes = notes.filter((n) => !n.needs_review && n.latest.status === "active");

  const refresh = async () => {
    await queryClient.invalidateQueries({ queryKey: ["drafts", spaceId] });
    await queryClient.invalidateQueries({ queryKey: ["notes", spaceId] });
  };

  const handleConfirmDraft = async (draft: ResearchDraft) => {
    setErrorBanner(null);
    try {
      await apiJson(`/api/v1/drafts/${draft.id}/confirm`, {
        method: "POST",
        body: { operation_id: crypto.randomUUID() },
      });
      await refresh();
    } catch (err) {
      setErrorBanner(
        err instanceof Error ? err.message : "草稿确认失败（可能存在失效依赖 409 STALE_DEPENDENCY）",
      );
      await refresh();
    }
  };

  const handleDismissDraft = async (draftId: string) => {
    setErrorBanner(null);
    await apiJson(`/api/v1/drafts/${draftId}/dismiss`, { method: "POST" });
    await refresh();
  };

  return (
    <div className="mx-auto max-w-4xl space-y-6 p-6">
      <div>
        <h1 className="text-2xl font-bold tracking-tight text-[#202f36]">待处理与依赖复核</h1>
        <p className="mt-1 text-xs text-[#5b6d71]">
          AI 提出的观察/假设/结论草稿均按对象与依赖级校验；确认一条不会使同轮无关草稿过期；底层实验结果更正或撤回时自动沿依赖链标出待复核。
        </p>
      </div>

      {errorBanner && (
        <div className="rounded-xl border border-[#ecdab6] bg-[#fffaef] p-3.5 text-xs text-[#795020]">
          {errorBanner}
        </div>
      )}

      {/* Pending Drafts */}
      <section className="space-y-3">
        <h2 className="text-sm font-semibold text-[#202f36]">
          待确认草稿 ({pendingDrafts.length})
        </h2>
        {pendingDrafts.length === 0 ? (
          <div className="rounded-xl border border-[#dce4e2] bg-[#fbfcfc] p-4 text-xs text-[#5b6d71]">
            当前没有待确认草稿。
          </div>
        ) : (
          pendingDrafts.map((draft) => (
            <div key={draft.id} className="rounded-xl border border-[#dce4e2] bg-white p-4">
              <div className="flex items-center gap-2">
                <span className="rounded bg-[#fff2d9] px-2 py-0.5 text-[11px] font-semibold text-[#875313]">
                  待确认 · {draft.draft_kind}
                </span>
                <span className="text-xs text-[#5b6d71]">
                  依赖快照：{draft.dependency_snapshot.length} 项
                </span>
              </div>
              <h3 className="mt-2 text-sm font-semibold text-[#202f36]">{draft.candidate.title}</h3>
              <p className="mt-1 whitespace-pre-wrap text-xs leading-relaxed text-[#202f36]">
                {draft.candidate.body_md}
              </p>
              {draft.candidate.scope_note && (
                <p className="mt-1 text-[11px] text-[#5b6d71]">
                  适用范围：{draft.candidate.scope_note}
                </p>
              )}
              <div className="mt-3 flex gap-2 text-xs">
                <button
                  type="button"
                  onClick={() => void handleConfirmDraft(draft)}
                  className="inline-flex items-center gap-1 rounded-lg bg-[#116659] px-3 py-1.5 font-medium text-white hover:bg-[#0b493f]"
                >
                  <Check className="h-3.5 w-3.5" /> 确认保存
                </button>
                <button
                  type="button"
                  onClick={() => void handleDismissDraft(draft.id)}
                  className="inline-flex items-center gap-1 rounded-lg border border-[#cdd9d6] bg-white px-3 py-1.5 hover:bg-[#eff6f3]"
                >
                  <X className="h-3.5 w-3.5" /> 忽略
                </button>
              </div>
            </div>
          ))
        )}
      </section>

      {/* Needs Review Notes (WITH RECURSIVE) */}
      <section className="space-y-3">
        <h2 className="text-sm font-semibold text-[#875313]">
          待复核研究判断 ({reviewNotes.length})
        </h2>
        {reviewNotes.length === 0 ? (
          <div className="rounded-xl border border-[#dce4e2] bg-[#fbfcfc] p-4 text-xs text-[#5b6d71]">
            当前所有已确认判断的依赖依据均有效。
          </div>
        ) : (
          reviewNotes.map((note) => (
            <div key={note.id} className="rounded-xl border border-[#ecdab6] bg-[#fffaef] p-4">
              <div className="flex items-center gap-2 text-xs font-semibold text-[#875313]">
                <AlertTriangle className="h-4 w-4" />
                <span>
                  待复核 · {note.kind} (v{note.current_revision})
                </span>
              </div>
              <h3 className="mt-1.5 text-sm font-semibold text-[#202f36]">{note.latest.title}</h3>
              <p className="mt-1 text-xs text-[#202f36]">{note.latest.body_md}</p>
              <div className="mt-2.5 space-y-1">
                {note.stale_issues.map((issue, idx) => (
                  <div
                    key={idx}
                    className="rounded bg-white/80 px-2.5 py-1.5 text-[11px] text-[#795020]"
                  >
                    <div className="font-semibold">失效路径：{issue.path.join(" → ")}</div>
                    <div>{issue.reason}</div>
                  </div>
                ))}
              </div>
            </div>
          ))
        )}
      </section>

      {/* Confirmed Valid Notes */}
      {activeNotes.length > 0 && (
        <section className="space-y-2.5">
          <h2 className="text-sm font-semibold text-[#202f36]">
            已确认研究记录 ({activeNotes.length})
          </h2>
          {activeNotes.map((note) => (
            <div key={note.id} className="rounded-xl border border-[#dce4e2] bg-white p-3.5 text-xs">
              <div className="flex items-center gap-2">
                <span className="rounded bg-[#e6f3ed] px-2 py-0.5 font-medium text-[#17604f]">
                  {note.kind} · v{note.current_revision}
                </span>
                <span className="font-semibold text-[#202f36]">{note.latest.title}</span>
              </div>
              <p className="mt-1.5 text-[#202f36]">{note.latest.body_md}</p>
            </div>
          ))}
        </section>
      )}
    </div>
  );
}
