import { PanelLeft, PanelRight, Settings, ShieldCheck, WifiOff } from "lucide-react";
import type { ProviderDiscoveryResult } from "../../shared/ipc";
import type { SystemInfo } from "../api/client";
import { useWorkbenchStore } from "../stores/workbenchStore";

interface HeaderBarProps {
  systemInfo: SystemInfo | null;
  serverError: string | null;
  codexProvider: ProviderDiscoveryResult | null;
}

export function HeaderBar({ systemInfo, serverError, codexProvider }: HeaderBarProps) {
  const { leftCollapsed, rightCollapsed, setLeftCollapsed, setRightCollapsed, setSettingsOpen } =
    useWorkbenchStore();

  const codexReady = codexProvider?.status === "ready";

  return (
    <header className="flex h-[56px] shrink-0 items-center gap-3 border-b border-[#dce4e2] bg-white px-4">
      <button
        type="button"
        onClick={() => setLeftCollapsed(!leftCollapsed)}
        className="rounded-lg border border-[#cdd9d6] p-1.5 text-[#5b6d71] hover:bg-[#eff6f3]"
        title={leftCollapsed ? "展开左侧资源栏" : "折叠左侧资源栏"}
      >
        <PanelLeft className="h-4 w-4" />
      </button>

      <div className="flex items-center gap-2.5 pr-2">
        <span className="grid h-7 w-7 place-items-center rounded-[9px] bg-[#116659] font-serif text-lg font-bold italic text-white">
          x
        </span>
        <span className="font-serif text-[21px] font-bold tracking-tight text-[#123f38]">
          Xixi
        </span>
      </div>

      <span className="text-sm font-semibold text-[#202f36]">
        {systemInfo?.default_space.name ?? "未连接研究空间"}
      </span>

      {systemInfo ? (
        <span className="inline-flex items-center gap-1 rounded-md bg-[#e6f3ed] px-2.5 py-0.5 text-xs font-medium text-[#17604f]">
          <ShieldCheck className="h-3.5 w-3.5" />
          实验室 PG17 · {systemInfo.parser.active_parser}
        </span>
      ) : (
        <span className="inline-flex items-center gap-1 rounded-md bg-[#fff2d9] px-2.5 py-0.5 text-xs font-medium text-[#875313]">
          <WifiOff className="h-3.5 w-3.5" />
          {serverError ? "实验室服务器连接异常" : "待连接实验室服务器"}
        </span>
      )}

      <span
        className={`hidden items-center rounded-md px-2.5 py-0.5 text-xs font-medium md:inline-flex ${
          codexReady ? "bg-[#e6f3ed] text-[#17604f]" : "bg-[#fff2d9] text-[#875313]"
        }`}
      >
        {codexReady
          ? `Codex · 本机 ChatGPT 订阅${codexProvider?.login?.planType ? ` (${codexProvider.login.planType})` : ""}`
          : "本机 Codex 未就绪（仍可阅读与对比）"}
      </span>

      <div className="ml-auto flex items-center gap-2">
        <button
          type="button"
          onClick={() => setSettingsOpen(true)}
          className="inline-flex items-center gap-1.5 rounded-lg border border-[#cdd9d6] bg-white px-3 py-1.5 text-xs font-medium text-[#202f36] hover:border-[#90b6aa] hover:bg-[#eff6f3]"
        >
          <Settings className="h-3.5 w-3.5" />
          连接与模型
        </button>

        <button
          type="button"
          onClick={() => setRightCollapsed(!rightCollapsed)}
          className="inline-flex items-center gap-1.5 rounded-lg border border-[#cdd9d6] bg-white px-3 py-1.5 text-xs font-medium text-[#202f36] hover:border-[#90b6aa] hover:bg-[#eff6f3]"
        >
          <PanelRight className="h-3.5 w-3.5" />
          {rightCollapsed ? "打开 Codex" : "收起 Codex"}
        </button>
      </div>
    </header>
  );
}
