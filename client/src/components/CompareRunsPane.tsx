import { useQuery } from "@tanstack/react-query";
import { AlertTriangle, CheckCircle2, Sparkles } from "lucide-react";
import { apiJson, type CompareRunsData, type ExperimentItem } from "../api/client";
import { useWorkbenchStore } from "../stores/workbenchStore";

interface CompareRunsPaneProps {
  experiments: ExperimentItem[];
  onAskCompareInAgent: (prompt: string) => void;
}

export function CompareRunsPane({ experiments, onAskCompareInAgent }: CompareRunsPaneProps) {
  const {
    compareBaselineRunId,
    compareCandidateRunId,
    compareDiffOnly,
    setCompareRuns,
    setCompareDiffOnly,
    setActiveCenterTab,
  } = useWorkbenchStore();

  const allRuns = experiments.flatMap((exp) => exp.runs);

  const compareQuery = useQuery({
    queryKey: ["compare", compareBaselineRunId, compareCandidateRunId],
    enabled: Boolean(compareBaselineRunId && compareCandidateRunId),
    queryFn: () =>
      apiJson<CompareRunsData>(
        `/api/v1/compare/runs?baseline=${compareBaselineRunId}&candidate=${compareCandidateRunId}`,
      ),
  });

  const data = compareQuery.data;

  return (
    <div className="mx-auto max-w-5xl space-y-5 p-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-[#202f36]">运行对比</h1>
          <p className="mt-1 text-xs text-[#5b6d71]">
            先核对必查评测条件，再看精确指标差值（PostgreSQL NUMERIC 零浮点误差，离线/无 Codex 时同样可用）。
          </p>
        </div>

        <button
          type="button"
          onClick={() => setCompareDiffOnly(!compareDiffOnly)}
          className="text-xs font-semibold text-[#116659] underline underline-offset-4"
        >
          {compareDiffOnly ? "显示所有条件" : "仅看差异与缺失"}
        </button>
      </div>

      {/* Baseline & Candidate Selectors */}
      <div className="grid grid-cols-1 gap-3 rounded-xl border border-[#dce4e2] bg-[#fbfcfc] p-4 sm:grid-cols-2">
        <label className="block text-xs">
          <span className="mb-1 block font-semibold text-[#5b6d71]">基线运行（Baseline）</span>
          <select
            value={compareBaselineRunId ?? ""}
            onChange={(e) => setCompareRuns(e.target.value || null, compareCandidateRunId)}
            className="w-full rounded-lg border border-[#cdd9d6] bg-white px-2.5 py-2 text-xs"
          >
            <option value="">请选择基线运行...</option>
            {allRuns.map((r) => (
              <option key={r.id} value={r.id}>
                {r.experiment_code} · 第 {r.run_number} 次{r.label ? ` (${r.label})` : ""} — 划分{" "}
                {r.eval_split ?? "未知"}
              </option>
            ))}
          </select>
        </label>

        <label className="block text-xs">
          <span className="mb-1 block font-semibold text-[#5b6d71]">对照运行（Candidate）</span>
          <select
            value={compareCandidateRunId ?? ""}
            onChange={(e) => setCompareRuns(compareBaselineRunId, e.target.value || null)}
            className="w-full rounded-lg border border-[#cdd9d6] bg-white px-2.5 py-2 text-xs"
          >
            <option value="">请选择对照运行...</option>
            {allRuns.map((r) => (
              <option key={r.id} value={r.id}>
                {r.experiment_code} · 第 {r.run_number} 次{r.label ? ` (${r.label})` : ""} — 划分{" "}
                {r.eval_split ?? "未知"}
              </option>
            ))}
          </select>
        </label>
      </div>

      {!compareBaselineRunId || !compareCandidateRunId ? (
        <div className="rounded-xl border border-[#dce4e2] bg-white p-8 text-center text-sm text-[#5b6d71]">
          请先在上方选择两次运行，或前往「实验与运行」录入运行后加入对比。
        </div>
      ) : compareQuery.isLoading ? (
        <div className="py-10 text-center text-sm text-[#5b6d71]">正在计算确定性可比性...</div>
      ) : data ? (
        <>
          {/* Comparability Banner */}
          <div
            className={`rounded-xl border p-4 text-sm ${
              data.comparability === "comparable"
                ? "border-[#d2e6dc] bg-[#f1f8f4] text-[#195949]"
                : "border-[#ecdab6] bg-[#fffaef] text-[#795020]"
            }`}
          >
            <div className="flex items-center gap-2 font-semibold">
              {data.comparability === "comparable" ? (
                <CheckCircle2 className="h-4 w-4 shrink-0" />
              ) : (
                <AlertTriangle className="h-4 w-4 shrink-0" />
              )}
              <span>
                {data.comparability === "comparable"
                  ? "已记录的必查评测条件一致（可比）"
                  : data.comparability === "incomparable"
                    ? "不可直接比较 · 核心评测条件不一致"
                    : "暂不可比 · 存在待补必查条件"}
              </span>
            </div>
            <p className="mt-1.5 text-xs leading-relaxed">{data.summary}</p>
            {data.missing_conditions.length > 0 && (
              <div className="mt-2 flex flex-wrap gap-1.5">
                {data.missing_conditions.map((item, idx) => (
                  <span
                    key={idx}
                    className="rounded bg-[#fff2d9] px-2 py-0.5 text-[11px] font-medium text-[#875313]"
                  >
                    待补：{item}
                  </span>
                ))}
              </div>
            )}
          </div>

          {/* Conditions & Metrics Table */}
          <div className="overflow-x-auto rounded-xl border border-[#dce4e2] bg-white">
            <table className="w-full border-collapse text-right text-xs tabular-nums">
              <thead>
                <tr className="border-b border-[#dce4e2] bg-[#f4f7f6] text-[#202f36]">
                  <th className="sticky left-0 bg-[#f4f7f6] px-4 py-3 text-left font-semibold">
                    条件 / 指标
                  </th>
                  <th className="px-4 py-3 font-semibold">
                    {data.baseline_run.experiment_code} · 第 {data.baseline_run.run_number} 次（基线）
                  </th>
                  <th className="px-4 py-3 font-semibold">
                    {data.candidate_run.experiment_code} · 第 {data.candidate_run.run_number} 次（对照）
                  </th>
                  <th className="px-4 py-3 font-semibold">相对基线 / 状态</th>
                </tr>
              </thead>
              <tbody>
                {data.condition_rows
                  .filter((r) => !compareDiffOnly || r.status !== "match")
                  .map((row) => (
                    <tr
                      key={row.key}
                      className={`border-b border-[#dce4e2] ${
                        row.status !== "match" ? "bg-[#fff8e8]" : "bg-white"
                      }`}
                    >
                      <td className="sticky left-0 bg-inherit px-4 py-2.5 text-left font-medium">
                        {row.label}
                      </td>
                      <td className="px-4 py-2.5">{row.baseline_value ?? "未知"}</td>
                      <td className="px-4 py-2.5">{row.candidate_value ?? "未知"}</td>
                      <td className="px-4 py-2.5">
                        {row.status === "match" ? (
                          <span className="text-[#17604f]">一致</span>
                        ) : row.status === "missing" ? (
                          <span className="font-medium text-[#875313]">待补条件</span>
                        ) : (
                          <span className="font-semibold text-[#875313]">不一致</span>
                        )}
                      </td>
                    </tr>
                  ))}

                {data.metric_rows.map((m) => (
                  <tr
                    key={`${m.metric_name}:${m.protocol_key}`}
                    className="border-b border-[#dce4e2] bg-white last:border-b-0"
                  >
                    <td className="sticky left-0 bg-white px-4 py-3 text-left font-semibold text-[#202f36]">
                      {m.metric_name}
                      {m.protocol_key && (
                        <span className="ml-1.5 text-[11px] font-normal text-[#5b6d71]">
                          ({m.protocol_key})
                        </span>
                      )}
                    </td>
                    <td className="px-4 py-3 text-sm font-semibold">
                      {m.baseline_value_display ?? "—"}
                    </td>
                    <td className="px-4 py-3 text-sm font-semibold">
                      {m.candidate_value_display ?? "—"}
                    </td>
                    <td className="px-4 py-3">
                      {m.comparable ? (
                        <span className="rounded bg-[#e6f3ed] px-2 py-0.5 font-semibold text-[#116659]">
                          {m.delta_display}
                        </span>
                      ) : (
                        <span
                          className="rounded bg-[#fff2d9] px-2 py-0.5 font-medium text-[#875313]"
                          title={m.reason ?? ""}
                        >
                          {m.delta_display ?? "不计算"}
                        </span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          {data.warnings.length > 0 && (
            <ul className="list-disc space-y-1 pl-5 text-xs text-[#5b6d71]">
              {data.warnings.map((w, idx) => (
                <li key={idx}>{w}</li>
              ))}
            </ul>
          )}

          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              onClick={() =>
                onAskCompareInAgent(
                  `请核对 ${data.baseline_run.experiment_code} 第 ${data.baseline_run.run_number} 次与 ${data.candidate_run.experiment_code} 第 ${data.candidate_run.run_number} 次是否可以直接比较？如条件匹配请总结差异并指出单次观测局限，可起草一条观察草稿。`,
                )
              }
              className="inline-flex items-center gap-1.5 rounded-lg bg-[#116659] px-4 py-2 text-xs font-medium text-white hover:bg-[#0b493f]"
            >
              <Sparkles className="h-3.5 w-3.5" />
              带入右侧 Codex 检查可比性
            </button>
            <button
              type="button"
              onClick={() => setActiveCenterTab("experiments")}
              className="rounded-lg border border-[#cdd9d6] bg-white px-3.5 py-2 text-xs hover:bg-[#eff6f3]"
            >
              前往补齐或更正运行
            </button>
          </div>
        </>
      ) : null}
    </div>
  );
}
