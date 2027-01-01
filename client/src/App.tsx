import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useState } from "react";
import type { ProviderDiscoveryResult } from "../shared/ipc";
import {
  apiJson,
  discoverLocalProviders,
  uploadPdfFile,
  type ChatSession,
  type DocumentItem,
  type ExperimentItem,
  type ResearchDraft,
  type ResearchNote,
  type SystemInfo,
  type WorkspaceViewState,
} from "./api/client";
import { CompareRunsPane } from "./components/CompareRunsPane";
import { ExperimentsPane } from "./components/ExperimentsPane";
import { HeaderBar } from "./components/HeaderBar";
import { LeftSidebar } from "./components/LeftSidebar";
import { PdfReaderPane } from "./components/PdfReaderPane";
import { PendingReviewPane } from "./components/PendingReviewPane";
import { RightAgentPane } from "./components/RightAgentPane";
import { SettingsModal } from "./components/SettingsModal";
import { useWorkbenchStore } from "./stores/workbenchStore";

export function App() {
  const queryClient = useQueryClient();
  const store = useWorkbenchStore();
  const [providers, setProviders] = useState<ProviderDiscoveryResult[]>([]);
  const [hydratedSpaceId, setHydratedSpaceId] = useState<string | null>(null);
  const [pendingPrompt, setPendingPrompt] = useState<string | null>(null);

  const refreshProviders = useCallback(async () => {
    const discovered = await discoverLocalProviders();
    setProviders(discovered);
  }, []);

  useEffect(() => {
    void refreshProviders();
  }, [refreshProviders]);

  const systemInfoQuery = useQuery({
    queryKey: ["systemInfo"],
    queryFn: () => apiJson<SystemInfo>("/api/v1/system/info"),
    retry: false,
  });

  const spaceId = systemInfoQuery.data?.default_space.id ?? null;

  // Open settings automatically on first run when unauthenticated or unreachable
  useEffect(() => {
    if (systemInfoQuery.isError) {
      store.setSettingsOpen(true);
    }
  }, [systemInfoQuery.isError, store]);

  const viewStateQuery = useQuery({
    queryKey: ["viewState", spaceId],
    enabled: Boolean(spaceId),
    queryFn: () => apiJson<WorkspaceViewState>(`/api/v1/spaces/${spaceId}/view-state`),
  });

  useEffect(() => {
    if (spaceId && viewStateQuery.data && hydratedSpaceId !== spaceId) {
      store.hydrateFromServer(viewStateQuery.data);
      setHydratedSpaceId(spaceId);
    }
  }, [spaceId, viewStateQuery.data, hydratedSpaceId, store]);

  // Debounced cross-device view-state sync back to lab server PG17
  useEffect(() => {
    if (!spaceId || hydratedSpaceId !== spaceId) return;
    const timer = setTimeout(() => {
      const payload = store.toServerViewState(spaceId);
      void apiJson(`/api/v1/spaces/${spaceId}/view-state`, {
        method: "PUT",
        body: {
          active_center_tab: payload.active_center_tab,
          open_tabs: payload.open_tabs,
          active_document_version_id: payload.active_document_version_id,
          active_pdf_page: payload.active_pdf_page,
          active_pdf_scroll_ratio: payload.active_pdf_scroll_ratio,
          compare_baseline_run_id: payload.compare_baseline_run_id,
          compare_candidate_run_id: payload.compare_candidate_run_id,
          compare_diff_only: payload.compare_diff_only,
          active_session_id: payload.active_session_id,
          selected_excerpt_ids: payload.selected_excerpt_ids,
          selected_run_ids: payload.selected_run_ids,
          layout_prefs: payload.layout_prefs,
        },
      }).catch(() => {
        // Non-fatal background sync
      });
    }, 600);
    return () => clearTimeout(timer);
  }, [
    spaceId,
    hydratedSpaceId,
    store.activeCenterTab,
    store.activeDocumentVersionId,
    store.activePdfPage,
    store.compareBaselineRunId,
    store.compareCandidateRunId,
    store.compareDiffOnly,
    store.activeSessionId,
    store.selectedExcerptIds,
    store.selectedRunIds,
    store.leftCollapsed,
    store.rightCollapsed,
  ]);

  const documentsQuery = useQuery({
    queryKey: ["documents", spaceId],
    enabled: Boolean(spaceId),
    queryFn: () => apiJson<DocumentItem[]>(`/api/v1/spaces/${spaceId}/documents`),
  });

  const experimentsQuery = useQuery({
    queryKey: ["experiments", spaceId],
    enabled: Boolean(spaceId),
    queryFn: () => apiJson<ExperimentItem[]>(`/api/v1/spaces/${spaceId}/experiments`),
  });

  const sessionsQuery = useQuery({
    queryKey: ["sessions", spaceId],
    enabled: Boolean(spaceId),
    queryFn: () => apiJson<ChatSession[]>(`/api/v1/spaces/${spaceId}/sessions`),
  });

  const draftsQuery = useQuery({
    queryKey: ["drafts", spaceId],
    enabled: Boolean(spaceId),
    queryFn: () => apiJson<ResearchDraft[]>(`/api/v1/spaces/${spaceId}/drafts`),
  });

  const notesQuery = useQuery({
    queryKey: ["notes", spaceId],
    enabled: Boolean(spaceId),
    queryFn: () => apiJson<ResearchNote[]>(`/api/v1/spaces/${spaceId}/notes`),
  });

  const documents = documentsQuery.data ?? [];
  const experiments = experimentsQuery.data ?? [];
  const sessions = sessionsQuery.data ?? [];
  const drafts = draftsQuery.data ?? [];
  const notes = notesQuery.data ?? [];

  const pendingCount =
    drafts.filter((d) => d.status === "pending").length +
    notes.filter((n) => n.needs_review && n.latest.status === "active").length;

  const handleUploadPdf = async (file: File) => {
    if (!spaceId) return;
    const imported = await uploadPdfFile(spaceId, file);
    await queryClient.invalidateQueries({ queryKey: ["documents", spaceId] });
    if (imported.version?.id) {
      store.openDocumentVersion(imported.version.id, 1, null);
    }
  };

  const handleCreateSession = async (): Promise<string> => {
    if (!spaceId) throw new Error("尚未连接研究空间");
    const created = await apiJson<ChatSession>(`/api/v1/spaces/${spaceId}/sessions`, {
      method: "POST",
      body: { title: `科研讨论 ${new Date().toLocaleTimeString("zh-CN", { hour12: false })}` },
    });
    await queryClient.invalidateQueries({ queryKey: ["sessions", spaceId] });
    store.setActiveSessionId(created.id);
    return created.id;
  };

  const codexProvider = providers.find((p) => p.billingMode === "local_subscription") ?? null;

  return (
    <div className="flex h-screen flex-col overflow-hidden bg-white text-[#202f36]">
      <HeaderBar
        systemInfo={systemInfoQuery.data ?? null}
        serverError={systemInfoQuery.isError ? String(systemInfoQuery.error) : null}
        codexProvider={codexProvider}
      />

      <div className="flex min-h-0 flex-1 overflow-hidden">
        <LeftSidebar
          documents={documents}
          experiments={experiments}
          sessions={sessions}
          pendingCount={pendingCount}
          onUploadPdf={handleUploadPdf}
          onCreateSession={async () => {
            await handleCreateSession();
          }}
        />

        <main className="min-w-0 flex-1 overflow-auto bg-white">
          {!spaceId ? (
            <div className="mx-auto max-w-xl p-12 text-center">
              <h1 className="text-2xl font-bold text-[#123f38]">欢迎使用 Xixi 科研工作台</h1>
              <p className="mt-2 text-sm text-[#5b6d71]">
                请先配置实验室服务器地址（如 SSH 端口转发 `http://127.0.0.1:8000` 或 Tailscale
                私网地址）与个人 Bearer Token。
              </p>
              <button
                type="button"
                onClick={() => store.setSettingsOpen(true)}
                className="mt-5 rounded-lg bg-[#116659] px-5 py-2.5 text-sm font-medium text-white hover:bg-[#0b493f]"
              >
                配置实验室服务器连接
              </button>
            </div>
          ) : store.activeCenterTab === "reader" ? (
            <PdfReaderPane spaceId={spaceId} documents={documents} />
          ) : store.activeCenterTab === "experiments" ? (
            <ExperimentsPane spaceId={spaceId} experiments={experiments} />
          ) : store.activeCenterTab === "compare" ? (
            <CompareRunsPane
              experiments={experiments}
              onAskCompareInAgent={(q) => {
                store.setRightCollapsed(false);
                setPendingPrompt(q);
              }}
            />
          ) : (
            <PendingReviewPane spaceId={spaceId} drafts={drafts} notes={notes} />
          )}
        </main>

        {spaceId && (
          <RightAgentPane
            spaceId={spaceId}
            providers={providers}
            pendingPrompt={pendingPrompt}
            onConsumePendingPrompt={() => setPendingPrompt(null)}
            onCreateSession={handleCreateSession}
          />
        )}
      </div>

      <SettingsModal
        providers={providers}
        onRefreshProviders={refreshProviders}
        onConnectionSaved={async () => {
          await queryClient.invalidateQueries({ queryKey: ["systemInfo"] });
        }}
      />
    </div>
  );
}
