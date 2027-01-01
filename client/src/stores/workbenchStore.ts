import { create } from "zustand";
import type { WorkspaceViewState } from "../api/client";

export type CenterTab = "reader" | "experiments" | "compare" | "pending";

export interface CitationHighlightTarget {
  documentVersionId: string;
  pageNumber: number;
  rects?: Array<{ x0: number; y0: number; x1: number; y1: number }>;
  quote?: string;
}

interface WorkbenchStore {
  leftCollapsed: boolean;
  rightCollapsed: boolean;
  activeCenterTab: CenterTab;
  activeDocumentVersionId: string | null;
  activePdfPage: number;
  activeHighlight: CitationHighlightTarget | null;
  compareBaselineRunId: string | null;
  compareCandidateRunId: string | null;
  compareDiffOnly: boolean;
  activeSessionId: string | null;
  selectedExcerptIds: string[];
  selectedBlockIds: string[];
  selectedRunIds: string[];
  selectedModelId: string;
  selectedEffort: string;
  settingsOpen: boolean;

  hydrateFromServer: (vs: WorkspaceViewState) => void;
  toServerViewState: (spaceId: string) => WorkspaceViewState;
  setLeftCollapsed: (v: boolean) => void;
  setRightCollapsed: (v: boolean) => void;
  setActiveCenterTab: (tab: CenterTab) => void;
  openDocumentVersion: (versionId: string, page?: number, highlight?: CitationHighlightTarget | null) => void;
  setActivePdfPage: (page: number) => void;
  setCompareRuns: (baselineId: string | null, candidateId: string | null) => void;
  setCompareDiffOnly: (v: boolean) => void;
  setActiveSessionId: (id: string | null) => void;
  toggleSelectedExcerpt: (id: string) => void;
  toggleSelectedBlock: (id: string) => void;
  toggleSelectedRun: (id: string) => void;
  setSelectedModel: (modelId: string, effort?: string) => void;
  setSettingsOpen: (open: boolean) => void;
}

export const useWorkbenchStore = create<WorkbenchStore>((set, get) => ({
  leftCollapsed: false,
  rightCollapsed: false,
  activeCenterTab: "reader",
  activeDocumentVersionId: null,
  activePdfPage: 1,
  activeHighlight: null,
  compareBaselineRunId: null,
  compareCandidateRunId: null,
  compareDiffOnly: true,
  activeSessionId: null,
  selectedExcerptIds: [],
  selectedBlockIds: [],
  selectedRunIds: [],
  selectedModelId: "",
  selectedEffort: "medium",
  settingsOpen: false,

  hydrateFromServer: (vs) =>
    set({
      leftCollapsed: vs.layout_prefs?.leftCollapsed ?? false,
      rightCollapsed: vs.layout_prefs?.rightCollapsed ?? false,
      activeCenterTab: vs.active_center_tab ?? "reader",
      activeDocumentVersionId: vs.active_document_version_id,
      activePdfPage: vs.active_pdf_page || 1,
      compareBaselineRunId: vs.compare_baseline_run_id,
      compareCandidateRunId: vs.compare_candidate_run_id,
      compareDiffOnly: vs.compare_diff_only ?? true,
      activeSessionId: vs.active_session_id,
      selectedExcerptIds: vs.selected_excerpt_ids ?? [],
      selectedRunIds: vs.selected_run_ids ?? [],
    }),

  toServerViewState: (spaceId) => {
    const s = get();
    return {
      space_id: spaceId,
      active_center_tab: s.activeCenterTab,
      open_tabs: [],
      active_document_version_id: s.activeDocumentVersionId,
      active_pdf_page: s.activePdfPage,
      active_pdf_scroll_ratio: 0,
      compare_baseline_run_id: s.compareBaselineRunId,
      compare_candidate_run_id: s.compareCandidateRunId,
      compare_diff_only: s.compareDiffOnly,
      active_session_id: s.activeSessionId,
      selected_excerpt_ids: s.selectedExcerptIds,
      selected_run_ids: s.selectedRunIds,
      layout_prefs: {
        leftWidth: 232,
        leftCollapsed: s.leftCollapsed,
        rightWidth: 368,
        rightCollapsed: s.rightCollapsed,
      },
    };
  },

  setLeftCollapsed: (leftCollapsed) => set({ leftCollapsed }),
  setRightCollapsed: (rightCollapsed) => set({ rightCollapsed }),
  setActiveCenterTab: (activeCenterTab) => set({ activeCenterTab }),
  openDocumentVersion: (versionId, page = 1, highlight = null) =>
    set({
      activeCenterTab: "reader",
      activeDocumentVersionId: versionId,
      activePdfPage: Math.max(1, page),
      activeHighlight: highlight,
    }),
  setActivePdfPage: (page) => set({ activePdfPage: Math.max(1, page) }),
  setCompareRuns: (baselineId, candidateId) =>
    set({
      compareBaselineRunId: baselineId,
      compareCandidateRunId: candidateId,
      selectedRunIds: [baselineId, candidateId].filter((x): x is string => Boolean(x)),
    }),
  setCompareDiffOnly: (compareDiffOnly) => set({ compareDiffOnly }),
  setActiveSessionId: (activeSessionId) => set({ activeSessionId }),
  toggleSelectedExcerpt: (id) =>
    set((s) => ({
      selectedExcerptIds: s.selectedExcerptIds.includes(id)
        ? s.selectedExcerptIds.filter((x) => x !== id)
        : [...s.selectedExcerptIds, id],
    })),
  toggleSelectedBlock: (id) =>
    set((s) => ({
      selectedBlockIds: s.selectedBlockIds.includes(id)
        ? s.selectedBlockIds.filter((x) => x !== id)
        : [...s.selectedBlockIds, id],
    })),
  toggleSelectedRun: (id) =>
    set((s) => ({
      selectedRunIds: s.selectedRunIds.includes(id)
        ? s.selectedRunIds.filter((x) => x !== id)
        : [...s.selectedRunIds, id],
    })),
  setSelectedModel: (modelId, effort) =>
    set((s) => ({
      selectedModelId: modelId,
      selectedEffort: effort ?? s.selectedEffort,
    })),
  setSettingsOpen: (settingsOpen) => set({ settingsOpen }),
}));
