import { useQueryClient } from "@tanstack/react-query";
import { GitCompare, History, Plus, RotateCcw } from "lucide-react";
import { useState } from "react";
import {
  apiJson,
  type ExperimentItem,
  type ExperimentResult,
  type ExperimentResultRevision,
  type ExperimentRun,
} from "../api/client";
import { useWorkbenchStore } from "../stores/workbenchStore";

interface ExperimentsPaneProps {
  spaceId: string;
  experiments: ExperimentItem[];
}

export function ExperimentsPane({ spaceId, experiments }: ExperimentsPaneProps) {
  const queryClient = useQueryClient();
  const {
    compareBaselineRunId,
    compareCandidateRunId,
    setCompareRuns,
    setActiveCenterTab,
  } = useWorkbenchStore();

  const [newExpCode, setNewExpCode] = useState("");
  const [newExpName, setNewExpName] = useState("");
  const [newExpPurpose, setNewExpPurpose] = useState("");
  const [runFormExpId, setRunFormExpId] = useState<string | null>(null);
  const [runDraft, setRunDraft] = useState({
    label: "",
    run_status: "completed" as ExperimentRun["run_status"],
    dataset_name: "",
    eval_split: "",
    eval_protocol: "",
    model_backbone: "",
    seed: "",
    log_ref: "",
  });

  const [resultForm, setResultForm] = useState<{
    runId: string;
    metricName: string;
    protocolKey: string;
    valueNumeric: string;
    unit: "percent" | "ratio" | "raw" | "ms" | "count";
    logRef: string;
    reason: string;
    expectedRevision: number | null;
  } | null>(null);

  const [revisionsDialog, setRevisionsDialog] = useState<{
    metricName: string;
    revisions: ExperimentResultRevision[];
  } | null>(null);

  const [feedback, setFeedback] = useState<string | null>(null);

  const refreshAll = async () => {
    await queryClient.invalidateQueries({ queryKey: ["experiments", spaceId] });
    await queryClient.invalidateQueries({ queryKey: ["notes", spaceId] });
    await queryClient.invalidateQueries({ queryKey: ["compare"] });
  };

  const handleCreateExperiment = async () => {
    if (!newExpCode.trim() || !newExpName.trim()) return;
    setFeedback(null);
    await apiJson(`/api/v1/spaces/${spaceId}/experiments`, {
      method: "POST",
      body: {
        code: newExpCode.trim(),
        name: newExpName.trim(),
        purpose: newExpPurpose.trim(),
      },
    });
    setNewExpCode("");
    setNewExpName("");
    setNewExpPurpose("");
    await refreshAll();
  };

  const handleCreateRun = async (experimentId: string) => {
    setFeedback(null);
    const opt = (v: string) => (v.trim() ? v.trim() : null);
    await apiJson(`/api/v1/experiments/${experimentId}/runs`, {
      method: "POST",
      body: {
        label: runDraft.label.trim(),
        run_status: runDraft.run_status,
        dataset_name: opt(runDraft.dataset_name),
        eval_split: opt(runDraft.eval_split),
        eval_protocol: opt(runDraft.eval_protocol),
        model_backbone: opt(runDraft.model_backbone),
        seed: opt(runDraft.seed),
        log_ref: opt(runDraft.log_ref),
      },
    });
    setRunFormExpId(null);
    setRunDraft({
      label: "",
      run_status: "completed",
      dataset_name: "",
      eval_split: "",
      eval_protocol: "",
      model_backbone: "",
      seed: "",
      log_ref: "",
    });
    await refreshAll();
  };

  const handleSaveResult = async () => {
    if (!resultForm || !resultForm.metricName.trim() || !resultForm.valueNumeric.trim()) return;
    setFeedback(null);
    try {
      const resp = await apiJson<{ affected_notes: Array<{ title: string }> }>(
        `/api/v1/experiment-runs/${resultForm.runId}/results`,
        {
          method: "POST",
          body: {
            operation_id: crypto.randomUUID(),
            metric_name: resultForm.metricName.trim(),
            protocol_key: resultForm.protocolKey.trim(),
            value_numeric: resultForm.valueNumeric.trim(),
            unit: resultForm.unit,
            log_ref: resultForm.logRef.trim() || null,
            reason: resultForm.reason.trim(),
            expected_revision: resultForm.expectedRevision,
            source_type: "workspace_ui",
          },
        },
      );
      setResultForm(null);
      if (resp.affected_notes.length > 0) {
        setFeedback(
          `已保存新修订；以下 ${resp.affected_notes.length} 条研究判断已自动标记待复核：${resp.affected_notes
            .map((n) => n.title)
            .join("、")}`,
        );
      }
      await refreshAll();
    } catch (err) {
      setFeedback(err instanceof Error ? err.message : "保存指标失败");
    }
  };

  const handleWithdrawResult = async (res: ExperimentResult) => {
    const reason = window.prompt(`撤回 ${res.metric_name} (${res.latest.value_display}) 的原因：`, "日志核对有误");
    if (reason === null) return;
    const resp = await apiJson<{ affected_notes: Array<{ title: string }> }>(
      `/api/v1/experiment-results/${res.id}/withdraw`,
      {
        method: "POST",
        body: {
          operation_id: crypto.randomUUID(),
          expected_revision: res.current_revision,
          reason,
        },
      },
    );
    setFeedback(
      `已追加撤回修订 v${res.current_revision + 1}，不影响该次运行的其他指标或其他运行。` +
        (resp.affected_notes.length > 0
          ? `受影响判断已标记待复核：${resp.affected_notes.map((n) => n.title).join("、")}`
          : ""),
    );
    await refreshAll();
  };

  const handleSelectForCompare = (runId: string) => {
    if (!compareBaselineRunId || compareBaselineRunId === runId) {
      setCompareRuns(runId, compareCandidateRunId === runId ? null : compareCandidateRunId);
    } else {
      setCompareRuns(compareBaselineRunId, runId);
    }
  };

  return (
    <div className="mx-auto max-w-5xl space-y-6 p-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-[#202f36]">实验方案与各次运行</h1>
          <p className="mt-1 text-xs text-[#5b6d71]">
            区分实验方案与每次实际运行；未填写的评测条件保持空白（待补项），绝不用空间默认值静默回填。
          </p>
        </div>
        {compareBaselineRunId && compareCandidateRunId && (
          <button
            type="button"
            onClick={() => setActiveCenterTab("compare")}
            className="inline-flex items-center gap-1.5 rounded-lg bg-[#116659] px-3.5 py-2 text-xs font-medium text-white hover:bg-[#0b493f]"
          >
            <GitCompare className="h-4 w-4" />
            对比已选 2 次运行
          </button>
        )}
      </div>

      {feedback && (
        <div className="rounded-xl border border-[#d2e6dc] bg-[#f1f8f4] px-4 py-3 text-xs text-[#195949]">
          {feedback}
        </div>
      )}

      {/* Create Experiment Form */}
      <div className="rounded-xl border border-[#dce4e2] bg-[#fbfcfc] p-4">
        <div className="mb-2 text-xs font-semibold text-[#202f36]">新建实验方案</div>
        <div className="grid grid-cols-1 gap-2 sm:grid-cols-[100px_1fr_1fr_auto]">
          <input
            type="text"
            value={newExpCode}
            onChange={(e) => setNewExpCode(e.target.value)}
            placeholder="编号如 E1"
            className="rounded-lg border border-[#cdd9d6] bg-white px-2.5 py-1.5 text-xs"
          />
          <input
            type="text"
            value={newExpName}
            onChange={(e) => setNewExpName(e.target.value)}
            placeholder="实验名称（如：原始描述基线）"
            className="rounded-lg border border-[#cdd9d6] bg-white px-2.5 py-1.5 text-xs"
          />
          <input
            type="text"
            value={newExpPurpose}
            onChange={(e) => setNewExpPurpose(e.target.value)}
            placeholder="实验目的 / 变量说明（可选）"
            className="rounded-lg border border-[#cdd9d6] bg-white px-2.5 py-1.5 text-xs"
          />
          <button
            type="button"
            onClick={() => void handleCreateExperiment()}
            disabled={!newExpCode.trim() || !newExpName.trim()}
            className="inline-flex items-center justify-center gap-1 rounded-lg bg-[#116659] px-3 py-1.5 text-xs font-medium text-white hover:bg-[#0b493f] disabled:opacity-40"
          >
            <Plus className="h-3.5 w-3.5" /> 创建方案
          </button>
        </div>
      </div>

      {/* Experiments & Runs list */}
      <div className="space-y-4">
        {experiments.map((exp) => (
          <div key={exp.id} className="rounded-xl border border-[#dce4e2] bg-white p-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <span className="rounded bg-[#e6f3ed] px-2 py-0.5 text-xs font-bold text-[#17604f]">
                  {exp.code}
                </span>
                <span className="ml-2 text-base font-semibold text-[#202f36]">{exp.name}</span>
                {exp.purpose && <p className="mt-1 text-xs text-[#5b6d71]">{exp.purpose}</p>}
              </div>
              <button
                type="button"
                onClick={() => setRunFormExpId(runFormExpId === exp.id ? null : exp.id)}
                className="inline-flex items-center gap-1 rounded-lg border border-[#cdd9d6] px-2.5 py-1.5 text-xs font-medium hover:bg-[#eff6f3]"
              >
                <Plus className="h-3.5 w-3.5" /> 记录一次运行
              </button>
            </div>

            {runFormExpId === exp.id && (
              <div className="mt-3 rounded-lg border border-[#dce4e2] bg-[#fbfcfc] p-3 text-xs">
                <div className="mb-2 font-semibold">
                  为 {exp.code} 记录独立运行（未填项留空显示为“待补条件”）
                </div>
                <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
                  <input
                    placeholder="运行标签（如：第1次）"
                    value={runDraft.label}
                    onChange={(e) => setRunDraft({ ...runDraft, label: e.target.value })}
                    className="rounded border border-[#cdd9d6] bg-white px-2 py-1"
                  />
                  <input
                    placeholder="数据集（如 Market-1501）"
                    value={runDraft.dataset_name}
                    onChange={(e) => setRunDraft({ ...runDraft, dataset_name: e.target.value })}
                    className="rounded border border-[#cdd9d6] bg-white px-2 py-1"
                  />
                  <input
                    placeholder="评测划分（如 A / B）"
                    value={runDraft.eval_split}
                    onChange={(e) => setRunDraft({ ...runDraft, eval_split: e.target.value })}
                    className="rounded border border-[#cdd9d6] bg-white px-2 py-1"
                  />
                  <input
                    placeholder="评测协议（如 P1）"
                    value={runDraft.eval_protocol}
                    onChange={(e) => setRunDraft({ ...runDraft, eval_protocol: e.target.value })}
                    className="rounded border border-[#cdd9d6] bg-white px-2 py-1"
                  />
                  <input
                    placeholder="模型架构（如 ViT-B/16）"
                    value={runDraft.model_backbone}
                    onChange={(e) => setRunDraft({ ...runDraft, model_backbone: e.target.value })}
                    className="rounded border border-[#cdd9d6] bg-white px-2 py-1"
                  />
                  <input
                    placeholder="随机种子（如 42）"
                    value={runDraft.seed}
                    onChange={(e) => setRunDraft({ ...runDraft, seed: e.target.value })}
                    className="rounded border border-[#cdd9d6] bg-white px-2 py-1"
                  />
                  <input
                    placeholder="日志引用路径（可选）"
                    value={runDraft.log_ref}
                    onChange={(e) => setRunDraft({ ...runDraft, log_ref: e.target.value })}
                    className="rounded border border-[#cdd9d6] bg-white px-2 py-1"
                  />
                  <select
                    value={runDraft.run_status}
                    onChange={(e) =>
                      setRunDraft({
                        ...runDraft,
                        run_status: e.target.value as ExperimentRun["run_status"],
                      })
                    }
                    className="rounded border border-[#cdd9d6] bg-white px-2 py-1"
                  >
                    <option value="completed">已完成</option>
                    <option value="running">运行中</option>
                    <option value="planned">计划中</option>
                    <option value="failed">失败</option>
                    <option value="aborted">已中止</option>
                  </select>
                </div>
                <div className="mt-2.5 flex justify-end gap-2">
                  <button
                    type="button"
                    onClick={() => setRunFormExpId(null)}
                    className="rounded border border-[#cdd9d6] bg-white px-3 py-1"
                  >
                    取消
                  </button>
                  <button
                    type="button"
                    onClick={() => void handleCreateRun(exp.id)}
                    className="rounded bg-[#116659] px-3 py-1 font-medium text-white"
                  >
                    保存运行
                  </button>
                </div>
              </div>
            )}

            <div className="mt-3 space-y-2.5">
              {exp.runs.length === 0 ? (
                <div className="text-xs text-[#5b6d71]">尚无运行记录（计划方案不产生指标）。</div>
              ) : (
                exp.runs.map((run) => {
                  const isBase = compareBaselineRunId === run.id;
                  const isCand = compareCandidateRunId === run.id;
                  return (
                    <div
                      key={run.id}
                      className={`rounded-lg border p-3 text-xs ${
                        isBase || isCand ? "border-[#116659] bg-[#f1f8f4]/50" : "border-[#dce4e2]"
                      }`}
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="font-semibold text-[#202f36]">
                            {exp.code} · 第 {run.run_number} 次{run.label ? ` (${run.label})` : ""}
                          </span>
                          <span className="rounded bg-[#e6f3ed] px-1.5 py-0.5 text-[11px] text-[#17604f]">
                            划分：{run.eval_split ?? "未知"} · 协议：{run.eval_protocol ?? "未知"}
                          </span>
                          {run.missing_conditions.length > 0 && (
                            <span className="rounded bg-[#fff2d9] px-1.5 py-0.5 text-[11px] text-[#875313]">
                              待补：{run.missing_conditions.join("、")}
                            </span>
                          )}
                        </div>
                        <div className="flex items-center gap-2">
                          <button
                            type="button"
                            onClick={() =>
                              setResultForm({
                                runId: run.id,
                                metricName: "mAP",
                                protocolKey: run.eval_protocol ?? "",
                                valueNumeric: "",
                                unit: "percent",
                                logRef: run.log_ref ?? "",
                                reason: "",
                                expectedRevision: null,
                              })
                            }
                            className="rounded border border-[#cdd9d6] bg-white px-2 py-1 hover:bg-[#eff6f3]"
                          >
                            + 录入指标
                          </button>
                          <button
                            type="button"
                            onClick={() => handleSelectForCompare(run.id)}
                            className={`rounded px-2 py-1 font-medium ${
                              isBase
                                ? "bg-[#116659] text-white"
                                : isCand
                                  ? "bg-[#095848] text-white"
                                  : "border border-[#cdd9d6] bg-white"
                            }`}
                          >
                            {isBase ? "已选为基线" : isCand ? "已选为对照" : "加入对比"}
                          </button>
                        </div>
                      </div>

                      {/* Results table for this run */}
                      {run.results.length > 0 && (
                        <div className="mt-2.5 flex flex-wrap gap-2">
                          {run.results.map((res) => (
                            <div
                              key={res.id}
                              className={`flex items-center gap-2 rounded-lg border px-2.5 py-1.5 ${
                                res.latest.status === "withdrawn"
                                  ? "border-[#ecdab6] bg-[#fffaef] opacity-75"
                                  : "border-[#dce4e2] bg-white"
                              }`}
                            >
                              <span className="font-semibold">{res.metric_name}</span>
                              <span
                                className={`tabular-nums text-sm font-bold ${
                                  res.latest.status === "withdrawn" ? "line-through text-[#875313]" : "text-[#116659]"
                                }`}
                              >
                                {res.latest.value_display}
                              </span>
                              <span className="text-[11px] text-[#5b6d71]">
                                v{res.current_revision} ·{" "}
                                {res.latest.verification_status === "log_attached"
                                  ? "已附日志"
                                  : "用户自报"}
                              </span>
                              {res.latest.status === "active" && (
                                <>
                                  <button
                                    type="button"
                                    onClick={() =>
                                      setResultForm({
                                        runId: run.id,
                                        metricName: res.metric_name,
                                        protocolKey: res.protocol_key,
                                        valueNumeric: res.latest.value_numeric,
                                        unit: res.latest.unit,
                                        logRef: res.latest.log_ref ?? "",
                                        reason: "",
                                        expectedRevision: res.current_revision,
                                      })
                                    }
                                    className="text-[#116659] underline"
                                  >
                                    更正
                                  </button>
                                  <button
                                    type="button"
                                    onClick={() => void handleWithdrawResult(res)}
                                    className="inline-flex items-center gap-0.5 text-[#875313] underline"
                                  >
                                    <RotateCcw className="h-3 w-3" /> 撤回
                                  </button>
                                </>
                              )}
                              <button
                                type="button"
                                onClick={async () => {
                                  const revs = await apiJson<ExperimentResultRevision[]>(
                                    `/api/v1/experiment-results/${res.id}/revisions`,
                                  );
                                  setRevisionsDialog({ metricName: res.metric_name, revisions: revs });
                                }}
                                className="inline-flex items-center gap-0.5 text-[#5b6d71] underline"
                              >
                                <History className="h-3 w-3" /> 账本
                              </button>
                            </div>
                          ))}
                        </div>
                      )}
                    </div>
                  );
                })
              )}
            </div>
          </div>
        ))}
      </div>

      {/* Upsert / Correct Result Inline Modal */}
      {resultForm && (
        <div className="fixed inset-0 z-50 grid place-items-center bg-black/30 p-4">
          <div className="w-full max-w-md rounded-xl border border-[#dce4e2] bg-white p-5 shadow-xl">
            <h3 className="text-base font-semibold text-[#202f36]">
              {resultForm.expectedRevision ? `更正指标（当前 v${resultForm.expectedRevision}）` : "录入单项指标"}
            </h3>
            <p className="mt-1 text-xs text-[#5b6d71]">
              百分数（percent）与小数（ratio）显式区分，系统拒绝静默换算；更正仅追加新修订，不影响同次运行的其他指标。
            </p>
            <div className="mt-3 space-y-2.5 text-xs">
              <div className="grid grid-cols-2 gap-2">
                <input
                  value={resultForm.metricName}
                  disabled={resultForm.expectedRevision !== null}
                  onChange={(e) => setResultForm({ ...resultForm, metricName: e.target.value })}
                  placeholder="指标名（如 mAP / Rank-1）"
                  className="rounded border border-[#cdd9d6] px-2.5 py-1.5 disabled:bg-[#f4f7f6]"
                />
                <input
                  value={resultForm.protocolKey}
                  disabled={resultForm.expectedRevision !== null}
                  onChange={(e) => setResultForm({ ...resultForm, protocolKey: e.target.value })}
                  placeholder="协议键（如 P1）"
                  className="rounded border border-[#cdd9d6] px-2.5 py-1.5 disabled:bg-[#f4f7f6]"
                />
              </div>
              <div className="grid grid-cols-2 gap-2">
                <input
                  value={resultForm.valueNumeric}
                  onChange={(e) => setResultForm({ ...resultForm, valueNumeric: e.target.value })}
                  placeholder="数值（如 70.5）"
                  className="tabular-nums rounded border border-[#cdd9d6] px-2.5 py-1.5"
                />
                <select
                  value={resultForm.unit}
                  onChange={(e) =>
                    setResultForm({
                      ...resultForm,
                      unit: e.target.value as "percent" | "ratio" | "raw" | "ms" | "count",
                    })
                  }
                  className="rounded border border-[#cdd9d6] px-2.5 py-1.5"
                >
                  <option value="percent">percent（百分数 %）</option>
                  <option value="ratio">ratio（0..1 小数）</option>
                  <option value="raw">raw（原始数值）</option>
                  <option value="ms">ms（毫秒）</option>
                  <option value="count">count（计数）</option>
                </select>
              </div>
              <input
                value={resultForm.logRef}
                onChange={(e) => setResultForm({ ...resultForm, logRef: e.target.value })}
                placeholder="日志路径/产物引用（留空标为“用户自报 · 未独立核验”）"
                className="w-full rounded border border-[#cdd9d6] px-2.5 py-1.5"
              />
              <input
                value={resultForm.reason}
                onChange={(e) => setResultForm({ ...resultForm, reason: e.target.value })}
                placeholder="备注或更正原因"
                className="w-full rounded border border-[#cdd9d6] px-2.5 py-1.5"
              />
            </div>
            <div className="mt-4 flex justify-end gap-2 text-xs">
              <button
                type="button"
                onClick={() => setResultForm(null)}
                className="rounded-lg border border-[#cdd9d6] px-3 py-1.5"
              >
                取消
              </button>
              <button
                type="button"
                onClick={() => void handleSaveResult()}
                className="rounded-lg bg-[#116659] px-3.5 py-1.5 font-medium text-white hover:bg-[#0b493f]"
              >
                保存修订
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Revision Ledger Modal */}
      {revisionsDialog && (
        <div className="fixed inset-0 z-50 grid place-items-center bg-black/30 p-4">
          <div className="w-full max-w-lg rounded-xl border border-[#dce4e2] bg-white p-5 shadow-xl">
            <h3 className="text-base font-semibold text-[#202f36]">
              {revisionsDialog.metricName} · 追加式修订账本
            </h3>
            <div className="mt-3 max-h-80 space-y-2 overflow-y-auto text-xs">
              {revisionsDialog.revisions.map((r) => (
                <div key={r.revision} className="rounded-lg border border-[#dce4e2] p-2.5">
                  <div className="flex items-center justify-between font-semibold">
                    <span>
                      v{r.revision} · {r.action} ({r.status})
                    </span>
                    <span className="tabular-nums text-[#116659]">{r.value_display}</span>
                  </div>
                  <div className="mt-1 text-[11px] text-[#5b6d71]">
                    records_revision={r.records_revision} · {r.source_type} · {r.verification_status}
                    {r.reason ? ` · 原因：${r.reason}` : ""}
                  </div>
                </div>
              ))}
            </div>
            <div className="mt-4 flex justify-end">
              <button
                type="button"
                onClick={() => setRevisionsDialog(null)}
                className="rounded-lg border border-[#cdd9d6] px-3 py-1.5 text-xs"
              >
                关闭
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
