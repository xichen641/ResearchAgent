import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  BookMarked,
  ChevronLeft,
  ChevronRight,
  Highlighter,
  Image as ImageIcon,
  Layers,
  RefreshCw,
  Search,
  Table2,
  ZoomIn,
  ZoomOut,
} from "lucide-react";
import * as pdfjsLib from "pdfjs-dist";
import pdfWorkerUrl from "pdfjs-dist/build/pdf.worker.min.mjs?url";
import { useEffect, useRef, useState } from "react";
import {
  apiBinary,
  apiJson,
  type DocumentBlock,
  type DocumentItem,
  type DocumentOutline,
  type PaperExcerpt,
} from "../api/client";
import { useWorkbenchStore } from "../stores/workbenchStore";

pdfjsLib.GlobalWorkerOptions.workerSrc = pdfWorkerUrl;

interface PdfReaderPaneProps {
  spaceId: string;
  documents: DocumentItem[];
}

export function PdfReaderPane({ spaceId, documents }: PdfReaderPaneProps) {
  const queryClient = useQueryClient();
  const {
    activeDocumentVersionId,
    activePdfPage,
    activeHighlight,
    selectedExcerptIds,
    selectedBlockIds,
    openDocumentVersion,
    setActivePdfPage,
    toggleSelectedExcerpt,
    toggleSelectedBlock,
  } = useWorkbenchStore();

  const canvasRef = useRef<HTMLCanvasElement>(null);
  const [pdfDoc, setPdfDoc] = useState<pdfjsLib.PDFDocumentProxy | null>(null);
  const [numPages, setNumPages] = useState<number>(1);
  const [scale, setScale] = useState<number>(1.2);
  const [pdfError, setPdfError] = useState<string | null>(null);
  const [pdfLoading, setPdfLoading] = useState<boolean>(false);
  const [sideView, setSideView] = useState<"outline" | "tables" | "excerpts" | "search">("outline");
  const [quoteInput, setQuoteInput] = useState("");
  const [noteInput, setNoteInput] = useState("");
  const [searchQuery, setSearchQuery] = useState("");
  const [searchResults, setSearchResults] = useState<{
    mode: string;
    degraded_reason: string | null;
    hits: Array<{ block: DocumentBlock; document_title: string; matched_snippet: string }>;
  } | null>(null);
  const [pageImageUrl, setPageImageUrl] = useState<string | null>(null);

  const activeDoc = documents.find((d) => d.current_version_id === activeDocumentVersionId) ?? null;

  // Fetch outline & blocks for the active document version
  const outlineQuery = useQuery({
    queryKey: ["outline", activeDocumentVersionId],
    enabled: Boolean(activeDocumentVersionId),
    queryFn: () =>
      apiJson<DocumentOutline>(`/api/v1/document-versions/${activeDocumentVersionId}/outline`),
  });

  const pageBlocksQuery = useQuery({
    queryKey: ["pageBlocks", activeDocumentVersionId, activePdfPage],
    enabled: Boolean(activeDocumentVersionId),
    queryFn: () =>
      apiJson<{ blocks: DocumentBlock[] }>(
        `/api/v1/document-versions/${activeDocumentVersionId}/blocks?page=${activePdfPage}`,
      ),
  });

  const excerptsQuery = useQuery({
    queryKey: ["excerpts", spaceId, activeDocumentVersionId],
    enabled: Boolean(spaceId),
    queryFn: () =>
      apiJson<PaperExcerpt[]>(
        `/api/v1/spaces/${spaceId}/excerpts${
          activeDocumentVersionId ? `?document_version_id=${activeDocumentVersionId}` : ""
        }`,
      ),
  });

  // Load PDF binary from authenticated server endpoint (supports Range & preserves historical blobs)
  useEffect(() => {
    let cancelled = false;
    setPdfError(null);
    setPageImageUrl(null);
    if (!activeDocumentVersionId) {
      setPdfDoc(null);
      return;
    }

    setPdfLoading(true);
    void (async () => {
      try {
        const res = await apiBinary(`/api/v1/document-versions/${activeDocumentVersionId}/pdf`);
        if (cancelled) return;
        const loadingTask = pdfjsLib.getDocument({ data: res.bytes });
        const loaded = await loadingTask.promise;
        if (cancelled) {
          await loaded.destroy();
          return;
        }
        setPdfDoc(loaded);
        setNumPages(loaded.numPages);
      } catch (err) {
        if (!cancelled) {
          setPdfDoc(null);
          setPdfError(err instanceof Error ? err.message : "PDF 加载失败");
        }
      } finally {
        if (!cancelled) setPdfLoading(false);
      }
    })();

    return () => {
      cancelled = true;
    };
  }, [activeDocumentVersionId]);

  // Render active page onto canvas
  useEffect(() => {
    let cancelled = false;
    const canvas = canvasRef.current;
    if (!pdfDoc || !canvas) return;
    const safePage = Math.min(Math.max(1, activePdfPage), pdfDoc.numPages);

    void (async () => {
      try {
        const page = await pdfDoc.getPage(safePage);
        if (cancelled) return;
        const viewport = page.getViewport({ scale });
        canvas.width = viewport.width;
        canvas.height = viewport.height;
        const ctx = canvas.getContext("2d");
        if (!ctx) return;
        await page.render({ canvasContext: ctx, viewport }).promise;
      } catch {
        // Ignore transient cancellation errors during fast page switches
      }
    })();

    return () => {
      cancelled = true;
    };
  }, [pdfDoc, activePdfPage, scale]);

  const handleCreateExcerpt = async () => {
    if (!activeDocumentVersionId || !quoteInput.trim()) return;
    const created = await apiJson<PaperExcerpt>(`/api/v1/spaces/${spaceId}/excerpts`, {
      method: "POST",
      body: {
        document_version_id: activeDocumentVersionId,
        page_number: activePdfPage,
        rects: [{ x0: 0.08, y0: 0.16, x1: 0.92, y1: 0.28 }],
        quote_text: quoteInput.trim(),
        note: noteInput.trim(),
      },
    });
    setQuoteInput("");
    setNoteInput("");
    toggleSelectedExcerpt(created.id);
    await queryClient.invalidateQueries({ queryKey: ["excerpts", spaceId] });
  };

  const handleSearch = async () => {
    if (!searchQuery.trim()) return;
    const res = await apiJson<{
      mode: string;
      degraded_reason: string | null;
      hits: Array<{ block: DocumentBlock; document_title: string; matched_snippet: string }>;
    }>(`/api/v1/spaces/${spaceId}/search/blocks`, {
      method: "POST",
      body: {
        query: searchQuery.trim(),
        document_version_ids: activeDocumentVersionId ? [activeDocumentVersionId] : null,
        limit: 15,
      },
    });
    setSearchResults(res);
  };

  const handlePreviewPageImage = async () => {
    if (!activeDocumentVersionId) return;
    const res = await apiBinary(
      `/api/v1/document-versions/${activeDocumentVersionId}/pages/${activePdfPage}/image?dpi=150`,
    );
    const blob = new Blob([res.bytes.buffer as ArrayBuffer], { type: "image/png" });
    setPageImageUrl(URL.createObjectURL(blob));
  };

  const handleReparse = async () => {
    if (!activeDocumentVersionId) return;
    await apiJson(`/api/v1/document-versions/${activeDocumentVersionId}/reparse?parse_now=true`, {
      method: "POST",
      body: {},
    });
    await queryClient.invalidateQueries({ queryKey: ["outline", activeDocumentVersionId] });
    await queryClient.invalidateQueries({ queryKey: ["pageBlocks", activeDocumentVersionId] });
    await queryClient.invalidateQueries({ queryKey: ["documents", spaceId] });
  };

  if (!activeDocumentVersionId) {
    return (
      <div className="mx-auto max-w-2xl p-10 text-center">
        <BookMarked className="mx-auto h-10 w-10 text-[#116659]" />
        <h2 className="mt-4 text-xl font-semibold text-[#202f36]">选择或导入一篇论文开始阅读</h2>
        <p className="mt-2 text-sm text-[#5b6d71]">
          上传至实验室服务器的 PDF 会按 SHA-256 永久留存副本，移动或删除本机外部文件不影响历史引文回读。
        </p>
      </div>
    );
  }

  const outline = outlineQuery.data;

  return (
    <div className="flex h-full min-h-0 flex-col">
      {/* Reader toolbar */}
      <div className="flex flex-wrap items-center gap-2 border-b border-[#dce4e2] bg-[#fbfcfc] px-4 py-2 text-xs">
        <span className="max-w-[260px] truncate font-semibold text-[#202f36]">
          {activeDoc?.title ?? "固定版本论文"}
        </span>
        <span className="rounded bg-[#e6f3ed] px-2 py-0.5 font-medium text-[#17604f]">
          v{activeDoc?.current_version?.version_number ?? 1}
        </span>

        {outline?.fallback_to_pages && (
          <span className="rounded bg-[#fff2d9] px-2 py-0.5 font-medium text-[#875313]">
            {outline.parse_status === "no_text_layer"
              ? "扫描件无文字层（仍可按页阅读与框选）"
              : "按页文本降级（未启用 MinerU/Docling 结构树）"}
          </span>
        )}

        <div className="ml-auto flex items-center gap-1.5">
          <button
            type="button"
            onClick={() => setActivePdfPage(Math.max(1, activePdfPage - 1))}
            disabled={activePdfPage <= 1}
            className="rounded border border-[#cdd9d6] bg-white p-1 hover:bg-[#eff6f3] disabled:opacity-40"
          >
            <ChevronLeft className="h-3.5 w-3.5" />
          </button>
          <span className="tabular-nums px-1.5 font-medium">
            {activePdfPage} / {numPages}
          </span>
          <button
            type="button"
            onClick={() => setActivePdfPage(Math.min(numPages, activePdfPage + 1))}
            disabled={activePdfPage >= numPages}
            className="rounded border border-[#cdd9d6] bg-white p-1 hover:bg-[#eff6f3] disabled:opacity-40"
          >
            <ChevronRight className="h-3.5 w-3.5" />
          </button>

          <button
            type="button"
            onClick={() => setScale((s) => Math.max(0.7, Number((s - 0.15).toFixed(2))))}
            className="rounded border border-[#cdd9d6] bg-white p-1 hover:bg-[#eff6f3]"
            title="缩小"
          >
            <ZoomOut className="h-3.5 w-3.5" />
          </button>
          <span className="tabular-nums w-10 text-center">{Math.round(scale * 100)}%</span>
          <button
            type="button"
            onClick={() => setScale((s) => Math.min(2.2, Number((s + 0.15).toFixed(2))))}
            className="rounded border border-[#cdd9d6] bg-white p-1 hover:bg-[#eff6f3]"
            title="放大"
          >
            <ZoomIn className="h-3.5 w-3.5" />
          </button>

          <button
            type="button"
            onClick={() => void handlePreviewPageImage()}
            className="inline-flex items-center gap-1 rounded border border-[#cdd9d6] bg-white px-2 py-1 hover:bg-[#eff6f3]"
            title="使用服务器 pypdfium2 渲染高清页图核对图表"
          >
            <ImageIcon className="h-3.5 w-3.5" /> 高清页图
          </button>

          <button
            type="button"
            onClick={() => void handleReparse()}
            className="inline-flex items-center gap-1 rounded border border-[#cdd9d6] bg-white px-2 py-1 hover:bg-[#eff6f3]"
            title="重新入队解析"
          >
            <RefreshCw className="h-3.5 w-3.5" /> 重解析
          </button>
        </div>
      </div>

      <div className="grid min-h-0 flex-1 grid-cols-1 lg:grid-cols-[minmax(0,1fr)_310px]">
        {/* PDF Canvas Area */}
        <div className="overflow-auto bg-[#eef2f1] p-5">
          {pdfLoading && <div className="py-10 text-center text-sm text-[#5b6d71]">正在从实验室服务器流式加载 PDF...</div>}
          {pdfError && (
            <div className="rounded-xl border border-[#ecdab6] bg-[#fffaef] p-4 text-sm text-[#795020]">
              PDF 加载失败：{pdfError}
            </div>
          )}

          {pageImageUrl && (
            <div className="mb-4 rounded-xl border border-[#dce4e2] bg-white p-3">
              <div className="mb-2 flex items-center justify-between text-xs">
                <span className="font-semibold text-[#116659]">
                  pypdfium2 高清页图预览 · 第 {activePdfPage} 页
                </span>
                <button
                  type="button"
                  onClick={() => setPageImageUrl(null)}
                  className="text-[#5b6d71] underline"
                >
                  关闭预览
                </button>
              </div>
              <img src={pageImageUrl} alt={`第 ${activePdfPage} 页`} className="max-w-full rounded border" />
            </div>
          )}

          {pdfDoc && (
            <div className="relative mx-auto inline-block rounded bg-white shadow-md">
              <canvas ref={canvasRef} className="block max-w-full" />
              {/* Normalized citation highlight overlay */}
              {activeHighlight &&
                activeHighlight.documentVersionId === activeDocumentVersionId &&
                activeHighlight.pageNumber === activePdfPage &&
                (activeHighlight.rects ?? [{ x0: 0.06, y0: 0.14, x1: 0.94, y1: 0.26 }]).map(
                  (rect, idx) => (
                    <div
                      key={idx}
                      style={{
                        left: `${rect.x0 * 100}%`,
                        top: `${rect.y0 * 100}%`,
                        width: `${(rect.x1 - rect.x0) * 100}%`,
                        height: `${(rect.y1 - rect.y0) * 100}%`,
                      }}
                      className="pointer-events-none absolute rounded bg-[#ffe39e]/55 ring-2 ring-[#d99b26]"
                    />
                  ),
                )}
            </div>
          )}

          {/* Extracted structured blocks on current page */}
          {pageBlocksQuery.data && pageBlocksQuery.data.blocks.length > 0 && (
            <div className="mx-auto mt-5 max-w-3xl space-y-2.5">
              <div className="text-xs font-semibold text-[#5b6d71]">
                第 {activePdfPage} 页已解析结构块（勾选后可带入右侧 Codex 本轮锁定范围）
              </div>
              {pageBlocksQuery.data.blocks.map((blk) => {
                const picked = selectedBlockIds.includes(blk.id);
                return (
                  <div
                    key={blk.id}
                    className={`rounded-xl border bg-white p-3.5 text-xs ${
                      picked ? "border-[#116659] ring-1 ring-[#116659]" : "border-[#dce4e2]"
                    }`}
                  >
                    <div className="mb-1.5 flex items-center justify-between">
                      <span className="rounded bg-[#e6f3ed] px-2 py-0.5 font-medium text-[#17604f]">
                        {blk.block_type === "table" ? "整表（未截断）" : blk.block_type}
                        {blk.label ? ` · ${blk.label}` : ""}
                      </span>
                      <div className="flex items-center gap-2">
                        <button
                          type="button"
                          onClick={() => setQuoteInput(blk.content_plain.slice(0, 600))}
                          className="text-[#116659] underline"
                        >
                          填入摘录
                        </button>
                        <button
                          type="button"
                          onClick={() => toggleSelectedBlock(blk.id)}
                          className={`rounded px-2 py-0.5 font-medium ${
                            picked
                              ? "bg-[#116659] text-white"
                              : "border border-[#cdd9d6] bg-white text-[#202f36]"
                          }`}
                        >
                          {picked ? "已加入本轮引用" : "+ 加入引用"}
                        </button>
                      </div>
                    </div>
                    <pre className="max-h-56 overflow-auto whitespace-pre-wrap font-sans leading-relaxed text-[#202f36]">
                      {blk.content_md}
                    </pre>
                  </div>
                );
              })}
            </div>
          )}
        </div>

        {/* Right sub-drawer: Outline / Tables / Excerpts / Lexical Search */}
        <div className="flex min-h-0 flex-col border-l border-[#dce4e2] bg-white">
          <div className="grid grid-cols-4 border-b border-[#dce4e2] text-xs">
            {(
              [
                ["outline", "目录", Layers],
                ["tables", "图表", Table2],
                ["excerpts", "摘录", Highlighter],
                ["search", "检索", Search],
              ] as const
            ).map(([key, label, Icon]) => (
              <button
                key={key}
                type="button"
                onClick={() => setSideView(key)}
                className={`flex items-center justify-center gap-1 border-b-2 py-2.5 font-medium ${
                  sideView === key
                    ? "border-[#116659] text-[#116659]"
                    : "border-transparent text-[#5b6d71] hover:text-[#202f36]"
                }`}
              >
                <Icon className="h-3.5 w-3.5" />
                {label}
              </button>
            ))}
          </div>

          <div className="min-h-0 flex-1 overflow-y-auto p-3 text-xs">
            {sideView === "outline" && (
              <div className="space-y-2">
                {outline?.warnings.map((w, idx) => (
                  <div
                    key={idx}
                    className="rounded-lg border border-[#ecdab6] bg-[#fffaef] p-2 text-[11px] text-[#795020]"
                  >
                    {w}
                  </div>
                ))}
                {(outline?.sections ?? []).map((sec) => (
                  <button
                    key={sec.id}
                    type="button"
                    onClick={() => setActivePdfPage(sec.page_start)}
                    style={{ paddingLeft: `${(sec.level - 1) * 12 + 8}px` }}
                    className="flex w-full items-center justify-between rounded-md py-1.5 pr-2 text-left hover:bg-[#eff6f3]"
                  >
                    <span className="truncate font-medium">{sec.title}</span>
                    <span className="tabular-nums shrink-0 text-[#5b6d71]">p.{sec.page_start}</span>
                  </button>
                ))}
              </div>
            )}

            {sideView === "tables" && (
              <div className="space-y-2">
                {(outline?.figures_and_tables ?? []).length === 0 ? (
                  <p className="text-[#5b6d71]">
                    当前解析结果无独立图表块（启用实验室服务器 MinerU/Docling 后可提取完整原子表）。
                  </p>
                ) : (
                  outline?.figures_and_tables.map((blk) => {
                    const picked = selectedBlockIds.includes(blk.id);
                    return (
                      <div key={blk.id} className="rounded-lg border border-[#dce4e2] p-2.5">
                        <div className="flex items-center justify-between">
                          <button
                            type="button"
                            onClick={() => setActivePdfPage(blk.page_start)}
                            className="font-semibold text-[#116659] underline"
                          >
                            {blk.label ?? blk.block_type} · p.{blk.page_start}
                          </button>
                          <button
                            type="button"
                            onClick={() => toggleSelectedBlock(blk.id)}
                            className={`rounded px-1.5 py-0.5 text-[11px] ${
                              picked ? "bg-[#116659] text-white" : "border border-[#cdd9d6]"
                            }`}
                          >
                            {picked ? "已引用" : "+ 引用整表"}
                          </button>
                        </div>
                        <p className="mt-1 line-clamp-3 text-[11px] text-[#5b6d71]">
                          {blk.content_plain}
                        </p>
                      </div>
                    );
                  })
                )}
              </div>
            )}

            {sideView === "excerpts" && (
              <div className="space-y-3">
                <div className="rounded-lg border border-[#dce4e2] bg-[#fbfcfc] p-2.5">
                  <div className="mb-1.5 font-semibold text-[#202f36]">
                    保存第 {activePdfPage} 页划词摘录
                  </div>
                  <textarea
                    rows={3}
                    value={quoteInput}
                    onChange={(e) => setQuoteInput(e.target.value)}
                    placeholder="粘贴或从左侧结构块填入原文摘录..."
                    className="w-full rounded border border-[#cdd9d6] bg-white p-1.5 text-xs focus:border-[#116659] focus:outline-none"
                  />
                  <input
                    type="text"
                    value={noteInput}
                    onChange={(e) => setNoteInput(e.target.value)}
                    placeholder="可选批注（如：评测划分要求）"
                    className="mt-1.5 w-full rounded border border-[#cdd9d6] bg-white px-2 py-1 text-xs focus:border-[#116659] focus:outline-none"
                  />
                  <button
                    type="button"
                    onClick={() => void handleCreateExcerpt()}
                    disabled={!quoteInput.trim()}
                    className="mt-2 w-full rounded-md bg-[#116659] py-1.5 font-medium text-white hover:bg-[#0b493f] disabled:opacity-40"
                  >
                    保存摘录并加入本轮范围
                  </button>
                </div>

                {(excerptsQuery.data ?? []).map((ex) => {
                  const picked = selectedExcerptIds.includes(ex.id);
                  return (
                    <div
                      key={ex.id}
                      className={`rounded-lg border p-2.5 ${
                        picked ? "border-[#116659] bg-[#f1f8f4]" : "border-[#dce4e2]"
                      }`}
                    >
                      <div className="flex items-center justify-between">
                        <button
                          type="button"
                          onClick={() =>
                            openDocumentVersion(ex.document_version_id, ex.page_number, {
                              documentVersionId: ex.document_version_id,
                              pageNumber: ex.page_number,
                              rects: ex.rects,
                              quote: ex.quote_text,
                            })
                          }
                          className="font-semibold text-[#116659] underline"
                        >
                          回跳第 {ex.page_number} 页高亮
                        </button>
                        <button
                          type="button"
                          onClick={() => toggleSelectedExcerpt(ex.id)}
                          className={`rounded px-1.5 py-0.5 text-[11px] ${
                            picked ? "bg-[#116659] text-white" : "border border-[#cdd9d6]"
                          }`}
                        >
                          {picked ? "本轮已选" : "+ 选入问 Codex"}
                        </button>
                      </div>
                      <p className="mt-1.5 text-[#202f36]">{ex.quote_text}</p>
                      {ex.note && <p className="mt-1 text-[11px] text-[#5b6d71]">批注：{ex.note}</p>}
                    </div>
                  );
                })}
              </div>
            )}

            {sideView === "search" && (
              <div className="space-y-3">
                <div className="flex gap-1.5">
                  <input
                    type="text"
                    value={searchQuery}
                    onChange={(e) => setSearchQuery(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === "Enter") void handleSearch();
                    }}
                    placeholder="搜索论文段落或表头..."
                    className="min-w-0 flex-1 rounded border border-[#cdd9d6] px-2 py-1.5 text-xs"
                  />
                  <button
                    type="button"
                    onClick={() => void handleSearch()}
                    className="rounded bg-[#116659] px-2.5 py-1.5 font-medium text-white"
                  >
                    检索
                  </button>
                </div>
                {searchResults && (
                  <>
                    <div className="rounded bg-[#fff2d9] px-2 py-1 text-[11px] text-[#875313]">
                      检索模式：{searchResults.mode}
                      {searchResults.degraded_reason ? ` · ${searchResults.degraded_reason}` : ""}
                    </div>
                    {searchResults.hits.map((hit) => (
                      <div
                        key={hit.block.id}
                        className="rounded-lg border border-[#dce4e2] p-2.5"
                      >
                        <button
                          type="button"
                          onClick={() => setActivePdfPage(hit.block.page_start)}
                          className="font-semibold text-[#116659] underline"
                        >
                          {hit.document_title} · p.{hit.block.page_start}
                        </button>
                        <p className="mt-1 text-[11px] text-[#202f36]">{hit.matched_snippet}</p>
                      </div>
                    ))}
                  </>
                )}
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
