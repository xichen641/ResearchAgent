import {
  AlertCircle,
  BookOpen,
  FlaskConical,
  GitCompare,
  MessageSquare,
  Plus,
  Upload,
} from "lucide-react";
import { useRef, useState } from "react";
import type { ChatSession, DocumentItem, ExperimentItem } from "../api/client";
import { useWorkbenchStore } from "../stores/workbenchStore";

interface LeftSidebarProps {
  documents: DocumentItem[];
  experiments: ExperimentItem[];
  sessions: ChatSession[];
  pendingCount: number;
  onUploadPdf: (file: File) => Promise<void>;
  onCreateSession: () => Promise<void>;
}

const PARSE_BADGE: Record<string, { text: string; warn?: boolean }> = {
  ready: { text: "结构就绪" },
  fallback_ready: { text: "按页降级", warn: true },
  pending: { text: "待解析", warn: true },
  parsing: { text: "解析中", warn: true },
  no_text_layer: { text: "扫描件无文字层", warn: true },
  failed: { text: "解析失败", warn: true },
};

export function LeftSidebar({
  documents,
  experiments,
  sessions,
  pendingCount,
  onUploadPdf,
  onCreateSession,
}: LeftSidebarProps) {
  const {
    leftCollapsed,
    activeCenterTab,
    activeDocumentVersionId,
    activeSessionId,
    setActiveCenterTab,
    openDocumentVersion,
    setActiveSessionId,
    setCompareRuns,
  } = useWorkbenchStore();

  const fileRef = useRef<HTMLInputElement>(null);
  const [uploading, setUploading] = useState(false);

  if (leftCollapsed) {
    return (
      <nav className="flex w-[56px] shrink-0 flex-col items-center gap-2 border-r border-[#dce4e2] bg-[#f4f7f6] py-3">
        <button
          type="button"
          onClick={() => setActiveCenterTab("reader")}
          className={`rounded-lg p-2 ${activeCenterTab === "reader" ? "bg-[#deede7] text-[#095848]" : "text-[#5b6d71]"}`}
          title="论文库与阅读"
        >
          <BookOpen className="h-4 w-4" />
        </button>
        <button
          type="button"
          onClick={() => setActiveCenterTab("experiments")}
          className={`rounded-lg p-2 ${activeCenterTab === "experiments" ? "bg-[#deede7] text-[#095848]" : "text-[#5b6d71]"}`}
          title="实验与运行"
        >
          <FlaskConical className="h-4 w-4" />
        </button>
        <button
          type="button"
          onClick={() => setActiveCenterTab("compare")}
          className={`rounded-lg p-2 ${activeCenterTab === "compare" ? "bg-[#deede7] text-[#095848]" : "text-[#5b6d71]"}`}
          title="运行对比"
        >
          <GitCompare className="h-4 w-4" />
        </button>
        <button
          type="button"
          onClick={() => setActiveCenterTab("pending")}
          className={`relative rounded-lg p-2 ${activeCenterTab === "pending" ? "bg-[#deede7] text-[#095848]" : "text-[#5b6d71]"}`}
          title="待处理与复核"
        >
          <AlertCircle className="h-4 w-4" />
          {pendingCount > 0 && (
            <span className="absolute -right-0.5 -top-0.5 rounded-full bg-[#875313] px-1 text-[10px] text-white">
              {pendingCount}
            </span>
          )}
        </button>
      </nav>
    );
  }

  return (
    <nav
      aria-label="空间资源导航"
      className="flex w-[244px] shrink-0 flex-col overflow-y-auto border-r border-[#dce4e2] bg-[#f4f7f6] px-3 py-4 text-sm"
    >
      <div className="space-y-1">
        <button
          type="button"
          onClick={() => setActiveCenterTab("reader")}
          className={`flex w-full items-center gap-2.5 rounded-lg px-2.5 py-2 text-left transition ${
            activeCenterTab === "reader"
              ? "bg-[#deede7] font-semibold text-[#095848]"
              : "text-[#202f36] hover:bg-[#e8f0ed]"
          }`}
        >
          <BookOpen className="h-4 w-4 shrink-0" />
          <span>论文阅读</span>
          <span className="ml-auto text-xs text-[#5b6d71]">{documents.length}</span>
        </button>

        <button
          type="button"
          onClick={() => setActiveCenterTab("experiments")}
          className={`flex w-full items-center gap-2.5 rounded-lg px-2.5 py-2 text-left transition ${
            activeCenterTab === "experiments"
              ? "bg-[#deede7] font-semibold text-[#095848]"
              : "text-[#202f36] hover:bg-[#e8f0ed]"
          }`}
        >
          <FlaskConical className="h-4 w-4 shrink-0" />
          <span>实验与运行</span>
          <span className="ml-auto text-xs text-[#5b6d71]">{experiments.length}</span>
        </button>

        <button
          type="button"
          onClick={() => setActiveCenterTab("compare")}
          className={`flex w-full items-center gap-2.5 rounded-lg px-2.5 py-2 text-left transition ${
            activeCenterTab === "compare"
              ? "bg-[#deede7] font-semibold text-[#095848]"
              : "text-[#202f36] hover:bg-[#e8f0ed]"
          }`}
        >
          <GitCompare className="h-4 w-4 shrink-0" />
          <span>运行对比</span>
        </button>

        <button
          type="button"
          onClick={() => setActiveCenterTab("pending")}
          className={`flex w-full items-center gap-2.5 rounded-lg px-2.5 py-2 text-left transition ${
            activeCenterTab === "pending"
              ? "bg-[#deede7] font-semibold text-[#095848]"
              : "text-[#202f36] hover:bg-[#e8f0ed]"
          }`}
        >
          <AlertCircle className="h-4 w-4 shrink-0" />
          <span>待处理与复核</span>
          {pendingCount > 0 && (
            <span className="ml-auto rounded bg-[#fff2d9] px-1.5 py-0.5 text-xs font-semibold text-[#875313]">
              {pendingCount}
            </span>
          )}
        </button>
      </div>

      <hr className="my-4 border-[#dce4e2]" />

      {/* Papers list */}
      <div className="mb-2 flex items-center justify-between px-1">
        <span className="text-xs font-semibold uppercase tracking-wide text-[#5b6d71]">
          论文库
        </span>
        <button
          type="button"
          disabled={uploading}
          onClick={() => fileRef.current?.click()}
          className="inline-flex items-center gap-1 rounded-md bg-[#116659] px-2 py-1 text-xs font-medium text-white hover:bg-[#0b493f] disabled:opacity-50"
        >
          <Upload className="h-3 w-3" />
          {uploading ? "上传中" : "导入 PDF"}
        </button>
        <input
          ref={fileRef}
          type="file"
          accept="application/pdf,.pdf"
          className="hidden"
          onChange={async (e) => {
            const file = e.target.files?.[0];
            if (!file) return;
            setUploading(true);
            try {
              await onUploadPdf(file);
            } finally {
              setUploading(false);
              e.target.value = "";
            }
          }}
        />
      </div>

      <div className="space-y-1">
        {documents.length === 0 ? (
          <p className="px-2 py-2 text-xs text-[#5b6d71]">
            尚未导入论文。点击「导入 PDF」将本机显式选择的文件存入实验室服务器。
          </p>
        ) : (
          documents.map((doc) => {
            const ver = doc.current_version;
            const badge = PARSE_BADGE[ver?.parse_status ?? "pending"] ?? { text: "未知", warn: true };
            const selected = ver && ver.id === activeDocumentVersionId && activeCenterTab === "reader";
            return (
              <button
                key={doc.id}
                type="button"
                onClick={() => {
                  if (ver) openDocumentVersion(ver.id, 1, null);
                }}
                className={`w-full rounded-lg px-2.5 py-2 text-left transition ${
                  selected ? "bg-[#deede7] text-[#095848]" : "hover:bg-[#e8f0ed]"
                }`}
              >
                <div className="truncate text-xs font-medium">{doc.title}</div>
                <div className="mt-1 flex items-center gap-1.5 text-[11px]">
                  <span
                    className={`rounded px-1.5 py-0.5 ${
                      badge.warn
                        ? "bg-[#fff2d9] text-[#875313]"
                        : "bg-[#e6f3ed] text-[#17604f]"
                    }`}
                  >
                    {badge.text}
                  </span>
                  {ver?.page_count && <span className="text-[#5b6d71]">{ver.page_count} 页</span>}
                </div>
              </button>
            );
          })
        )}
      </div>

      <hr className="my-4 border-[#dce4e2]" />

      {/* Experiments quick list */}
      <div className="mb-2 flex items-center justify-between px-1">
        <span className="text-xs font-semibold uppercase tracking-wide text-[#5b6d71]">
          实验运行
        </span>
      </div>
      <div className="space-y-1.5">
        {experiments.slice(0, 6).map((exp) => (
          <div key={exp.id} className="rounded-lg bg-white/70 px-2.5 py-1.5 text-xs">
            <div className="font-semibold text-[#202f36]">
              {exp.code} · {exp.name}
            </div>
            <div className="mt-0.5 text-[11px] text-[#5b6d71]">
              {exp.runs.length === 0 ? "尚无运行" : `${exp.runs.length} 次运行`}
              {exp.runs.length >= 2 && (
                <button
                  type="button"
                  onClick={() => {
                    setCompareRuns(exp.runs[0].id, exp.runs[1].id);
                    setActiveCenterTab("compare");
                  }}
                  className="ml-2 font-medium text-[#116659] underline"
                >
                  快速对比
                </button>
              )}
            </div>
          </div>
        ))}
      </div>

      <hr className="my-4 border-[#dce4e2]" />

      {/* Recent Discussions */}
      <div className="mb-2 flex items-center justify-between px-1">
        <span className="text-xs font-semibold uppercase tracking-wide text-[#5b6d71]">
          最近讨论
        </span>
        <button
          type="button"
          onClick={() => void onCreateSession()}
          className="inline-flex items-center gap-0.5 rounded px-1.5 py-0.5 text-xs font-medium text-[#116659] hover:bg-[#deede7]"
        >
          <Plus className="h-3.5 w-3.5" /> 新讨论
        </button>
      </div>
      <div className="space-y-1">
        {sessions.map((s) => (
          <button
            key={s.id}
            type="button"
            onClick={() => setActiveSessionId(s.id)}
            className={`flex w-full items-center gap-2 rounded-lg px-2.5 py-1.5 text-left text-xs transition ${
              s.id === activeSessionId
                ? "bg-[#deede7] font-semibold text-[#095848]"
                : "text-[#202f36] hover:bg-[#e8f0ed]"
            }`}
          >
            <MessageSquare className="h-3.5 w-3.5 shrink-0" />
            <span className="truncate">{s.title}</span>
          </button>
        ))}
      </div>
    </nav>
  );
}
