export type BillingMode = "local_subscription" | "api_key" | "local_model";
export type CapabilitySlot = "primary_chat" | "auxiliary" | "vision";
export type RetrievalMode = "pg_lexical_only" | "hybrid_pgvector";

export interface ConnectionConfigPublic {
  serverBaseUrl: string;
  hasToken: boolean;
  encryptionBackend: "safeStorage" | "unavailable";
}

export interface ConnectionSaveInput {
  serverBaseUrl: string;
  bearerToken?: string;
}

export interface ConnectionTestResult {
  ok: boolean;
  statusCode?: number;
  error?: string;
  systemInfo?: Record<string, unknown>;
}

export interface LocalCodexLoginStatus {
  ok: boolean;
  cliVersion: string | null;
  loginMethod: "chatgpt" | "api_key" | "signed_out" | "other" | "unknown";
  planType: string | null;
  ordinaryUsageAllowed: boolean | null;
  methodsUsed: string[];
  errorCategory?:
    | "cli_not_found"
    | "timeout"
    | "unauthorized"
    | "network"
    | "parse_error"
    | "process_failed";
  errorMessage?: string;
}

export interface DiscoveredModelOption {
  adapterId: string;
  providerId: string;
  modelId: string;
  displayName: string;
  billingMode: BillingMode;
  billingBadge: string;
  capabilitySlot: CapabilitySlot;
  inputModalities: string[];
  supportsVision: boolean;
  defaultEffort: string;
  supportedEfforts: string[];
  isDefault: boolean;
}

export interface ProviderDiscoveryResult {
  providerId: string;
  adapterId: string;
  billingMode: BillingMode;
  billingBadge: string;
  status: "ready" | "signed_out" | "unavailable" | "reserved_v2";
  catalogRevision: string;
  login: LocalCodexLoginStatus | null;
  models: DiscoveredModelOption[];
  errorCategory?: string;
  errorMessage?: string;
}

export interface MinimalInferenceProbeResult {
  ok: boolean;
  providerId: string;
  modelId: string;
  effort: string;
  latencyMs: number;
  checkedAt: string;
  errorCategory?: string;
  errorMessage?: string;
}

export interface RouteSnapshotInput {
  adapter: string;
  provider_id: string;
  model_id: string;
  effort: string;
  billing_mode: BillingMode;
  capability_slot: CapabilitySlot;
  catalog_revision: string;
  retrieval_mode: RetrievalMode;
  vision_enabled: boolean;
}

export interface RunInputScopeInput {
  document_version_ids: string[];
  excerpt_ids: string[];
  block_ids: string[];
  run_ids: string[];
  compare_baseline_run_id?: string | null;
  compare_candidate_run_id?: string | null;
  history_limit?: number;
}

export interface LocalChatSendInput {
  sessionId: string;
  clientRequestId: string;
  prompt: string;
  scope: RunInputScopeInput;
  route: RouteSnapshotInput;
}

export interface LocalChatStreamEvent {
  runId: string;
  sessionId: string;
  type:
    | "prepared"
    | "progress"
    | "delta"
    | "completed"
    | "failed"
    | "cancelled";
  stage?: string;
  detail?: string;
  textDelta?: string;
  errorCode?: string;
  errorMessage?: string;
  payload?: Record<string, unknown>;
}

export interface XixiDesktopBridge {
  connection: {
    getConfig: () => Promise<ConnectionConfigPublic>;
    saveConfig: (input: ConnectionSaveInput) => Promise<ConnectionConfigPublic>;
    clearToken: () => Promise<ConnectionConfigPublic>;
    testConnection: () => Promise<ConnectionTestResult>;
    fetchServer: (req: {
      path: string;
      method?: string;
      headers?: Record<string, string>;
      body?: string | ArrayBuffer;
      binary?: boolean;
    }) => Promise<{
      status: number;
      headers: Record<string, string>;
      text?: string;
      bytes?: Uint8Array;
    }>;
  };
  localProviders: {
    probeCodexLogin: () => Promise<LocalCodexLoginStatus>;
    discoverProviders: () => Promise<ProviderDiscoveryResult[]>;
    testMinimalInference: (input: {
      modelId: string;
      effort: string;
    }) => Promise<MinimalInferenceProbeResult>;
    readProbeDiagnostics: () => Promise<Array<Record<string, unknown>>>;
  };
  localChat: {
    sendTurn: (input: LocalChatSendInput) => Promise<{ runId: string; executionGeneration: number }>;
    cancelTurn: (runId: string) => Promise<{ runId: string; status: string; executionGeneration: number }>;
    getActiveRuns: () => Promise<Array<{ runId: string; sessionId: string }>>;
    onEvent: (listener: (event: LocalChatStreamEvent) => void) => () => void;
  };
}
