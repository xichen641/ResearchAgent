import { CheckCircle2, RefreshCw, Shield, X } from "lucide-react";
import { useEffect, useState } from "react";
import type { MinimalInferenceProbeResult, ProviderDiscoveryResult } from "../../shared/ipc";
import {
  getConnectionConfig,
  saveConnectionConfig,
  testLocalMinimalInference,
  testServerConnection,
} from "../api/client";
import { useWorkbenchStore } from "../stores/workbenchStore";

interface SettingsModalProps {
  providers: ProviderDiscoveryResult[];
  onRefreshProviders: () => Promise<void>;
  onConnectionSaved: () => Promise<void>;
}

export function SettingsModal({
  providers,
  onRefreshProviders,
  onConnectionSaved,
}: SettingsModalProps) {
  const { settingsOpen, setSettingsOpen, selectedModelId, selectedEffort } = useWorkbenchStore();
  const [serverUrl, setServerUrl] = useState("http://127.0.0.1:8000");
  const [token, setToken] = useState("");
  const [hasSavedToken, setHasSavedToken] = useState(false);
  const [encryptionBackend, setEncryptionBackend] = useState("safeStorage");
  const [connStatus, setConnStatus] = useState<string | null>(null);
  const [probeResult, setProbeResult] = useState<MinimalInferenceProbeResult | null>(null);
  const [testingProbe, setTestingProbe] = useState(false);

  useEffect(() => {
    if (!settingsOpen) return;
    void getConnectionConfig().then((cfg) => {
      setServerUrl(cfg.serverBaseUrl);
      setHasSavedToken(cfg.hasToken);
      setEncryptionBackend(cfg.encryptionBackend);
    });
  }, [settingsOpen]);

  if (!settingsOpen) return null;

  const codex = providers.find((p) => p.billingMode === "local_subscription") ?? null;

  const handleSaveAndTest = async () => {
    setConnStatus("正在保存并测试连接...");
    try {
      const saved = await saveConnectionConfig(serverUrl, token || undefined);
      setHasSavedToken(saved.hasToken);
      setToken("");
      const res = await testServerConnection();
      if (res.ok) {
        setConnStatus("连接成功：实验室服务器 PG17 与 Bearer Token 校验通过。");
        await onConnectionSaved();
      } else {
        setConnStatus(`连接失败：${res.error ?? "未知错误"}`);
      }
    } catch (err) {
      setConnStatus(err instanceof Error ? err.message : "保存失败");
    }
  };

  const handleStageBProbe = async () => {
    const modelId = selectedModelId || codex?.models[0]?.modelId;
    if (!modelId) return;
    setTestingProbe(true);
    try {
      const res = await testLocalMinimalInference(modelId, selectedEffort || "medium");
      setProbeResult(res);
    } catch (err) {
      setProbeResult({
        ok: false,
        providerId: "openai_codex_local",
        modelId,
        effort: selectedEffort || "medium",
        latencyMs: 0,
        checkedAt: new Date().toISOString(),
        errorMessage: err instanceof Error ? err.message : String(err),
      });
    } finally {
      setTestingProbe(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 grid place-items-center bg-black/35 p-4">
      <div className="max-h-[90vh] w-full max-w-2xl overflow-y-auto rounded-2xl border border-[#dce4e2] bg-white p-6 shadow-xl">
        <div className="flex items-center justify-between">
          <h2 className="text-lg font-bold text-[#202f36]">连接实验室服务器与本机 Codex 订阅</h2>
          <button
            type="button"
            onClick={() => setSettingsOpen(false)}
            className="rounded-lg p-1 text-[#5b6d71] hover:bg-[#eff6f3]"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* Section 1: Lab Server Connection */}
        <section className="mt-5 space-y-3 rounded-xl border border-[#dce4e2] bg-[#fbfcfc] p-4 text-xs">
          <div className="flex items-center gap-2 font-semibold text-[#202f36]">
            <Shield className="h-4 w-4 text-[#116659]" />
            <span>实验室服务器接入（SSH 端口转发 / Tailscale + Bearer Token）</span>
          </div>
          <p className="text-[#5b6d71]">
            令牌仅使用系统钥匙串（{encryptionBackend}）加密保存于本机；个人 `~/.codex` 订阅凭据永不上传实验室服务器。
          </p>
          <div className="grid grid-cols-1 gap-2.5">
            <label className="block">
              <span className="mb-1 block font-medium">服务器地址</span>
              <input
                type="url"
                value={serverUrl}
                onChange={(e) => setServerUrl(e.target.value)}
                placeholder="http://127.0.0.1:8000"
                className="w-full rounded-lg border border-[#cdd9d6] bg-white px-3 py-2"
              />
            </label>
            <label className="block">
              <span className="mb-1 block font-medium">
                个人 Bearer Token {hasSavedToken ? "（已加密保存，留空保持不变）" : "（必填）"}
              </span>
              <input
                type="password"
                value={token}
                onChange={(e) => setToken(e.target.value)}
                placeholder="粘贴实验室服务器 XIXI_SERVER_TOKEN"
                className="w-full rounded-lg border border-[#cdd9d6] bg-white px-3 py-2"
              />
            </label>
          </div>
          <div className="flex items-center gap-3">
            <button
              type="button"
              onClick={() => void handleSaveAndTest()}
              className="rounded-lg bg-[#116659] px-4 py-2 font-medium text-white hover:bg-[#0b493f]"
            >
              保存并测试连接
            </button>
            {connStatus && <span className="text-[#195949]">{connStatus}</span>}
          </div>
        </section>

        {/* Section 2: Local Codex Subscription Probe */}
        <section className="mt-4 space-y-3 rounded-xl border border-[#dce4e2] bg-white p-4 text-xs">
          <div className="flex items-center justify-between">
            <div className="font-semibold text-[#202f36]">本机供应商与两阶段模型发现</div>
            <button
              type="button"
              onClick={() => void onRefreshProviders()}
              className="inline-flex items-center gap-1 rounded-lg border border-[#cdd9d6] px-2.5 py-1 hover:bg-[#eff6f3]"
            >
              <RefreshCw className="h-3.5 w-3.5" /> 重新探测登录与目录
            </button>
          </div>

          {providers.map((p) => (
            <div key={p.providerId} className="rounded-lg border border-[#dce4e2] p-3">
              <div className="flex items-center justify-between">
                <span className="font-semibold">{p.billingBadge}</span>
                <span
                  className={`rounded px-2 py-0.5 text-[11px] font-medium ${
                    p.status === "ready"
                      ? "bg-[#e6f3ed] text-[#17604f]"
                      : "bg-[#fff2d9] text-[#875313]"
                  }`}
                >
                  {p.status}
                </span>
              </div>
              {p.login && (
                <div className="mt-1.5 text-[11px] text-[#5b6d71]">
                  CLI：{p.login.cliVersion ?? "未检测到"} · 登录方式：{p.login.loginMethod} · 计划：
                  {p.login.planType ?? "—"} · 协商方法：{p.login.methodsUsed.join(", ") || "无"} ·
                  已发现型号：{p.models.length}
                </div>
              )}
              {p.errorMessage && <div className="mt-1 text-[11px] text-[#875313]">{p.errorMessage}</div>}
            </div>
          ))}

          {codex?.status === "ready" && (
            <div className="flex flex-wrap items-center gap-3 pt-1">
              <button
                type="button"
                disabled={testingProbe}
                onClick={() => void handleStageBProbe()}
                className="inline-flex items-center gap-1.5 rounded-lg border border-[#116659] px-3 py-1.5 font-medium text-[#116659] hover:bg-[#eff6f3] disabled:opacity-50"
              >
                <CheckCircle2 className="h-3.5 w-3.5" />
                {testingProbe ? "正在执行阶段 B 最小推理测试..." : "阶段 B：无科研资料最小推理测试"}
              </button>
              {probeResult && (
                <span className={probeResult.ok ? "text-[#17604f]" : "text-[#875313]"}>
                  {probeResult.ok
                    ? `通过 (${probeResult.modelId} · ${probeResult.latencyMs}ms，零科研资料，脱敏记录已落本机)`
                    : `失败：${probeResult.errorMessage ?? probeResult.errorCategory}`}
                </span>
              )}
            </div>
          )}
        </section>
      </div>
    </div>
  );
}
