import type {
  ConnectionConfigPublic,
  LocalChatSendInput,
  LocalChatStreamEvent,
  MinimalInferenceProbeResult,
  ProviderDiscoveryResult,
  RouteSnapshotInput,
  RunInputScopeInput,
} from "../../shared/ipc";

export interface ResearchSpace {
  id: string;
  slug: string;
  name: string;
  goal: string;
  is_default: boolean;
  revision: number;
  records_revision: number;
  created_at: string;
  updated_at: string;
}

export interface SystemInfo {
  service: string;
  version: string;
  pg_connected: boolean;
  pg_version: string;
  retrieval_mode: "pg_lexical_only" | "hybrid_pgvector";
  parser: {
    configured_backend: string;
    mineru_available: boolean;
    docling_available: boolean;
    pypdfium2_available: boolean;
    active_parser: string;
    fallback_only: boolean;
  };
  default_space: ResearchSpace;
}

export interface WorkspaceViewState {
  space_id: string;
  active_center_tab: "reader" | "experiments" | "compare" | "pending";
  open_tabs: Array<Record<string, unknown>>;
  active_document_version_id: string | null;
  active_pdf_page: number;
  active_pdf_scroll_ratio: number;
  compare_baseline_run_id: string | null;
  compare_candidate_run_id: string | null;
  compare_diff_only: boolean;
  active_session_id: string | null;
  selected_excerpt_ids: string[];
  selected_run_ids: string[];
  layout_prefs: {
    leftWidth: number;
    leftCollapsed: boolean;
    rightWidth: number;
    rightCollapsed: boolean;
  };
  updated_at?: string;
}

export interface DocumentVersion {
  id: string;
  document_id: string;
  version_number: number;
  original_filename: string;
  sha256: string;
  blob_relpath: string;
  byte_size: number;
  page_count: number | null;
  parse_status:
    | "pending"
    | "parsing"
    | "ready"
    | "fallback_ready"
    | "no_text_layer"
    | "failed";
  parser_name: string;
  parser_version: string;
  pipeline_version: string;
  fallback_to_pages: boolean;
  parse_quality: Record<string, unknown>;
  parse_error: string | null;
  created_at: string;
}

export interface DocumentItem {
  id: string;
  space_id: string;
  title: string;
  authors: string[];
  status: "active" | "deleted";
  current_version_id: string | null;
  current_version: DocumentVersion | null;
  created_at: string;
  updated_at: string;
}

export interface DocumentSection {
  id: string;
  document_version_id: string;
  parent_id: string | null;
  level: number;
  order_index: number;
  title: string;
  page_start: number;
  page_end: number;
}

export interface DocumentBlock {
  id: string;
  document_version_id: string;
  section_id: string | null;
  order_index: number;
  block_type: "heading" | "paragraph" | "table" | "figure" | "caption" | "equation";
  label: string | null;
  content_md: string;
  content_plain: string;
  table_html: string | null;
  page_start: number;
  page_end: number;
  bboxes: Array<{ page: number; x0: number; y0: number; x1: number; y1: number }> | null;
  token_estimate: number;
}

export interface DocumentOutline {
  document_version_id: string;
  parse_status: DocumentVersion["parse_status"];
  parser_name: string;
  fallback_to_pages: boolean;
  page_count: number | null;
  warnings: string[];
  sections: DocumentSection[];
  figures_and_tables: DocumentBlock[];
}

export interface PaperExcerpt {
  id: string;
  space_id: string;
  document_version_id: string;
  block_id: string | null;
  page_number: number;
  rects: Array<{ x0: number; y0: number; x1: number; y1: number }>;
  quote_text: string;
  normalized_quote: string;
  note: string;
  created_at: string;
}

export interface ExperimentResultRevision {
  result_id: string;
  revision: number;
  space_id: string;
  records_revision: number;
  operation_id: string;
  action: "create" | "correct" | "withdraw";
  status: "active" | "withdrawn";
  value_numeric: string;
  value_display: string;
  unit: "percent" | "ratio" | "raw" | "ms" | "count";
  direction: "higher_is_better" | "lower_is_better";
  information_type: "user_result";
  verification_status: "unverified" | "log_attached";
  log_ref: string | null;
  source_type: "workspace_ui" | "confirmed_draft";
  reason: string;
  created_at: string;
}

export interface ExperimentResult {
  id: string;
  experiment_run_id: string;
  space_id: string;
  metric_name: string;
  protocol_key: string;
  current_revision: number;
  created_at: string;
  latest: ExperimentResultRevision;
}

export interface ExperimentRun {
  id: string;
  experiment_id: string;
  experiment_code: string;
  experiment_name: string;
  space_id: string;
  run_number: number;
  label: string;
  run_status: "planned" | "running" | "completed" | "failed" | "aborted";
  dataset_name: string | null;
  eval_split: string | null;
  eval_protocol: string | null;
  model_backbone: string | null;
  code_version: string | null;
  seed: string | null;
  train_config: Record<string, unknown>;
  log_ref: string | null;
  notes: string;
  missing_conditions: string[];
  results: ExperimentResult[];
  created_at: string;
  updated_at: string;
}

export interface ExperimentItem {
  id: string;
  space_id: string;
  code: string;
  name: string;
  purpose: string;
  linked_version_id: string | null;
  status: "active" | "archived";
  runs: ExperimentRun[];
  created_at: string;
  updated_at: string;
}

export interface CompareRunsData {
  baseline_run: ExperimentRun;
  candidate_run: ExperimentRun;
  comparability: "comparable" | "incomparable" | "incomplete";
  summary: string;
  blocking_reasons: string[];
  missing_conditions: string[];
  warnings: string[];
  condition_rows: Array<{
    key: string;
    label: string;
    baseline_value: string | null;
    candidate_value: string | null;
    status: "match" | "mismatch" | "missing";
    required_for_comparability: boolean;
  }>;
  metric_rows: Array<{
    metric_name: string;
    protocol_key: string;
    baseline_result_id: string | null;
    baseline_revision: number | null;
    baseline_value_display: string | null;
    baseline_unit: string | null;
    baseline_verification: string | null;
    candidate_result_id: string | null;
    candidate_revision: number | null;
    candidate_value_display: string | null;
    candidate_unit: string | null;
    candidate_verification: string | null;
    comparable: boolean;
    delta_numeric: string | null;
    delta_display: string | null;
    reason: string | null;
  }>;
  records_revision: number;
}

export interface ResearchNote {
  id: string;
  space_id: string;
  kind: "observation" | "hypothesis" | "conclusion" | "todo";
  current_revision: number;
  created_at: string;
  latest: {
    note_id: string;
    revision: number;
    status: "active" | "withdrawn";
    information_type: "user_view" | "ai_inference" | "hypothesis";
    title: string;
    body_md: string;
    scope_note: string;
    source_type: "workspace_ui" | "confirmed_draft";
    created_at: string;
  };
  needs_review: boolean;
  stale_issues: Array<{
    target_kind: string;
    target_id: string;
    reason: string;
    path: string[];
  }>;
}

export interface ResearchDraft {
  id: string;
  space_id: string;
  session_id: string;
  run_id: string;
  message_id: string;
  draft_kind: "observation" | "hypothesis" | "conclusion" | "todo";
  dependency_snapshot: Array<{
    target_kind: string;
    target_id: string;
    target_revision: number | null;
  }>;
  candidate: {
    title: string;
    body_md: string;
    scope_note: string;
    information_type: string;
  };
  status: "pending" | "confirmed" | "dismissed" | "expired";
  created_at: string;
}

export interface ChatSession {
  id: string;
  space_id: string;
  title: string;
  created_at: string;
  updated_at: string;
  active_run_id: string | null;
}

export interface ChatMessage {
  id: string;
  session_id: string;
  sequence: number;
  role: "user" | "assistant";
  content_text: string;
  blocks: Array<{
    information_type:
      | "paper_evidence"
      | "user_view"
      | "ai_inference"
      | "hypothesis"
      | "user_result";
    title: string;
    text: string;
    citations: Array<{
      document_version_id: string;
      block_id: string | null;
      excerpt_id: string | null;
      page_number: number;
      quote: string;
      verified: boolean;
      verification_note: string | null;
    }>;
  }>;
  draft_ids: string[];
  warnings: string[];
  stale_basis: {
    changed: boolean;
    diffs: Array<{
      kind: string;
      id: string;
      label: string;
      reason: string;
    }>;
  };
  created_at: string;
}

export interface SessionDetail {
  session: ChatSession;
  messages: ChatMessage[];
  runs: Array<{
    id: string;
    status: string;
    execution_generation: number;
    error_code: string | null;
    error_message: string | null;
    route_snapshot: Record<string, unknown>;
  }>;
  drafts: ResearchDraft[];
}

export interface RunPreviewData {
  space_id: string;
  session_id: string;
  records_revision: number;
  retrieval_mode: "pg_lexical_only" | "hybrid_pgvector";
  destination_notice: string;
  total_outbound_chars: number;
  allowed_document_version_ids: string[];
  items: Array<{
    kind: string;
    id: string;
    label: string;
    char_count: number;
  }>;
  warnings: string[];
}

// Browser-only dev fallback credentials (kept purely in memory, never written to localStorage)
let browserFallbackUrl = "http://127.0.0.1:8000";
let browserFallbackToken = "";

export function isElectronDesktop(): boolean {
  return typeof window !== "undefined" && Boolean(window.xixiDesktop);
}

export async function getConnectionConfig(): Promise<ConnectionConfigPublic> {
  if (window.xixiDesktop) {
    return window.xixiDesktop.connection.getConfig();
  }
  return {
    serverBaseUrl: browserFallbackUrl,
    hasToken: Boolean(browserFallbackToken),
    encryptionBackend: "unavailable",
  };
}

export async function saveConnectionConfig(
  serverBaseUrl: string,
  bearerToken?: string,
): Promise<ConnectionConfigPublic> {
  if (window.xixiDesktop) {
    return window.xixiDesktop.connection.saveConfig({ serverBaseUrl, bearerToken });
  }
  browserFallbackUrl = serverBaseUrl.trim().replace(/\/+$/, "");
  if (bearerToken !== undefined && bearerToken.trim() !== "") {
    browserFallbackToken = bearerToken.trim();
  }
  return getConnectionConfig();
}

export async function testServerConnection() {
  if (window.xixiDesktop) {
    return window.xixiDesktop.connection.testConnection();
  }
  try {
    const info = await apiJson<SystemInfo>("/api/v1/system/info");
    return { ok: true, statusCode: 200, systemInfo: info as unknown as Record<string, unknown> };
  } catch (err) {
    return { ok: false, error: err instanceof Error ? err.message : String(err) };
  }
}

export class ApiRequestError extends Error {
  readonly status: number;
  readonly code: string;
  readonly details: Record<string, unknown>;
  constructor(status: number, code: string, message: string, details: Record<string, unknown> = {}) {
    super(message);
    this.status = status;
    this.code = code;
    this.details = details;
  }
}

export async function apiJson<T>(
  path: string,
  options?: { method?: string; body?: unknown },
): Promise<T> {
  const method = options?.method ?? "GET";
  const headers: Record<string, string> = {};
  let body: string | undefined;
  if (options?.body !== undefined) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(options.body);
  }

  let status: number;
  let text: string;
  if (window.xixiDesktop) {
    const res = await window.xixiDesktop.connection.fetchServer({ path, method, headers, body });
    status = res.status;
    text = res.text ?? "";
  } else {
    if (browserFallbackToken) {
      headers.Authorization = `Bearer ${browserFallbackToken}`;
    }
    const resp = await fetch(`${browserFallbackUrl}${path}`, { method, headers, body });
    status = resp.status;
    text = await resp.text();
  }

  if (status < 200 || status >= 300) {
    let code = `HTTP_${status}`;
    let message = `请求失败 (${status})`;
    let details: Record<string, unknown> = {};
    try {
      const parsed = JSON.parse(text) as {
        detail?: { code?: string; message?: string; details?: Record<string, unknown> } | string;
      };
      if (typeof parsed.detail === "string") {
        message = parsed.detail;
      } else if (parsed.detail) {
        code = parsed.detail.code ?? code;
        message = parsed.detail.message ?? message;
        details = parsed.detail.details ?? {};
      }
    } catch {
      if (text) message = text.slice(0, 240);
    }
    throw new ApiRequestError(status, code, message, details);
  }
  return JSON.parse(text) as T;
}

export async function apiBinary(
  path: string,
  extraHeaders?: Record<string, string>,
): Promise<{ status: number; headers: Record<string, string>; bytes: Uint8Array }> {
  if (window.xixiDesktop) {
    const res = await window.xixiDesktop.connection.fetchServer({
      path,
      method: "GET",
      headers: extraHeaders,
      binary: true,
    });
    if (res.status < 200 || res.status >= 300) {
      throw new ApiRequestError(res.status, `HTTP_${res.status}`, `下载失败 (${res.status})`);
    }
    return { status: res.status, headers: res.headers, bytes: res.bytes ?? new Uint8Array() };
  }
  const headers: Record<string, string> = { ...(extraHeaders ?? {}) };
  if (browserFallbackToken) {
    headers.Authorization = `Bearer ${browserFallbackToken}`;
  }
  const resp = await fetch(`${browserFallbackUrl}${path}`, { headers });
  if (!resp.ok) {
    throw new ApiRequestError(resp.status, `HTTP_${resp.status}`, `下载失败 (${resp.status})`);
  }
  const outHeaders: Record<string, string> = {};
  resp.headers.forEach((v, k) => {
    outHeaders[k.toLowerCase()] = v;
  });
  return { status: resp.status, headers: outHeaders, bytes: new Uint8Array(await resp.arrayBuffer()) };
}

export async function uploadPdfFile(spaceId: string, file: File, title?: string) {
  const boundary = `----XixiBoundary${crypto.randomUUID().replace(/-/g, "")}`;
  const encoder = new TextEncoder();
  const fileBytes = new Uint8Array(await file.arrayBuffer());

  const chunks: Uint8Array[] = [];
  if (title && title.trim()) {
    chunks.push(
      encoder.encode(
        `--${boundary}\r\nContent-Disposition: form-data; name="title"\r\n\r\n${title.trim()}\r\n`,
      ),
    );
  }
  chunks.push(
    encoder.encode(
      `--${boundary}\r\nContent-Disposition: form-data; name="file"; filename="${file.name.replace(/"/g, "")}"\r\nContent-Type: application/pdf\r\n\r\n`,
    ),
  );
  chunks.push(fileBytes);
  chunks.push(encoder.encode(`\r\n--${boundary}--\r\n`));

  const totalLen = chunks.reduce((acc, c) => acc + c.byteLength, 0);
  const bodyBuf = new Uint8Array(totalLen);
  let offset = 0;
  for (const c of chunks) {
    bodyBuf.set(c, offset);
    offset += c.byteLength;
  }

  const headers: Record<string, string> = {
    "Content-Type": `multipart/form-data; boundary=${boundary}`,
  };
  const path = `/api/v1/spaces/${spaceId}/documents/import?parse_now=true`;

  if (window.xixiDesktop) {
    const res = await window.xixiDesktop.connection.fetchServer({
      path,
      method: "POST",
      headers,
      body: bodyBuf.buffer,
    });
    if (res.status < 200 || res.status >= 300) {
      throw new ApiRequestError(res.status, `HTTP_${res.status}`, res.text ?? "PDF 导入失败");
    }
    return JSON.parse(res.text ?? "{}") as { document: DocumentItem; version: DocumentVersion };
  }

  if (browserFallbackToken) headers.Authorization = `Bearer ${browserFallbackToken}`;
  const resp = await fetch(`${browserFallbackUrl}${path}`, {
    method: "POST",
    headers,
    body: bodyBuf,
  });
  const txt = await resp.text();
  if (!resp.ok) throw new ApiRequestError(resp.status, `HTTP_${resp.status}`, txt);
  return JSON.parse(txt) as { document: DocumentItem; version: DocumentVersion };
}

// Local desktop provider & chat IPC wrappers
export async function discoverLocalProviders(): Promise<ProviderDiscoveryResult[]> {
  if (!window.xixiDesktop) {
    return [
      {
        providerId: "openai_codex_local",
        adapterId: "CodexAppServerAdapter",
        billingMode: "local_subscription",
        billingBadge: "Codex · 本机 ChatGPT 订阅",
        status: "unavailable",
        catalogRevision: "browser-preview",
        login: null,
        models: [],
        errorMessage: "浏览器预览模式无法调用本机 Codex；请在 Electron 桌面客户端中运行",
      },
    ];
  }
  return window.xixiDesktop.localProviders.discoverProviders();
}

export async function testLocalMinimalInference(
  modelId: string,
  effort: string,
): Promise<MinimalInferenceProbeResult> {
  if (!window.xixiDesktop) {
    throw new Error("仅 Electron 桌面客户端支持本机 Codex 最小推理测试");
  }
  return window.xixiDesktop.localProviders.testMinimalInference({ modelId, effort });
}

export async function previewChatRun(
  sessionId: string,
  prompt: string,
  scope: RunInputScopeInput,
  route: RouteSnapshotInput,
): Promise<RunPreviewData> {
  return apiJson<RunPreviewData>(`/api/v1/sessions/${sessionId}/runs/preview`, {
    method: "POST",
    body: { prompt, scope, route },
  });
}

export async function sendLocalCodexTurn(input: LocalChatSendInput) {
  if (!window.xixiDesktop) {
    throw new Error("本机 Codex 推理仅在 Electron 桌面客户端可用；您仍可正常阅读论文、录入并对比实验");
  }
  return window.xixiDesktop.localChat.sendTurn(input);
}

export async function cancelLocalCodexTurn(runId: string) {
  if (window.xixiDesktop) {
    return window.xixiDesktop.localChat.cancelTurn(runId);
  }
  return apiJson<{ run_id: string; status: string; execution_generation: number }>(
    `/api/v1/runs/${runId}/cancel`,
    { method: "POST" },
  );
}

export function subscribeLocalChatEvents(listener: (event: LocalChatStreamEvent) => void): () => void {
  if (!window.xixiDesktop) return () => {};
  return window.xixiDesktop.localChat.onEvent(listener);
}
