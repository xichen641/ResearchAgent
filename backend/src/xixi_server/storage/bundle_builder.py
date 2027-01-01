from __future__ import annotations

from uuid import UUID

from xixi_server.domain.comparison import compare_experiment_runs
from xixi_server.domain.harness import (
    RESEARCH_SYSTEM_INSTRUCTIONS,
    build_developer_instructions,
)
from xixi_server.schemas.chat import (
    HistoryMessageBrief,
    LockedEvidenceBundle,
    OutboundItemSummary,
    RouteSnapshot,
    RunInputScopeRequest,
    RunPreviewResponse,
)
from xixi_server.schemas.common import ResearchSpaceOut
from xixi_server.schemas.documents import DocumentBlockOut, PaperExcerptOut
from xixi_server.schemas.experiments import CompareRunsResponse, ExperimentRunOut


def build_outbound_preview(
    *,
    space: ResearchSpaceOut,
    session_id: UUID,
    prompt: str,
    scope: RunInputScopeRequest,
    route: RouteSnapshot,
    excerpts: list[PaperExcerptOut],
    blocks: list[DocumentBlockOut],
    runs: list[ExperimentRunOut],
    comparison: CompareRunsResponse | None,
    recent_history: list[HistoryMessageBrief],
) -> RunPreviewResponse:
    items: list[OutboundItemSummary] = []
    allowed_versions: set[UUID] = set(scope.document_version_ids)

    for ex in excerpts:
        allowed_versions.add(ex.document_version_id)
        items.append(
            OutboundItemSummary(
                kind="excerpt",
                id=str(ex.id),
                label=f"第 {ex.page_number} 页摘录：{ex.quote_text[:48]}",
                char_count=len(ex.quote_text) + len(ex.note),
            )
        )

    for blk in blocks:
        allowed_versions.add(blk.document_version_id)
        items.append(
            OutboundItemSummary(
                kind="block",
                id=str(blk.id),
                label=f"{blk.block_type} ({blk.label or f'p.{blk.page_start}'})",
                char_count=len(blk.content_md),
            )
        )

    for run in runs:
        run_chars = len(run.notes) + sum(len(r.latest.value_display) + len(r.metric_name) for r in run.results)
        items.append(
            OutboundItemSummary(
                kind="experiment_run",
                id=str(run.id),
                label=f"{run.experiment_code} 第 {run.run_number} 次 ({run.run_status})",
                char_count=run_chars + 120,
            )
        )

    if comparison is not None:
        items.append(
            OutboundItemSummary(
                kind="comparison",
                id=f"{comparison.baseline_run.id}:{comparison.candidate_run.id}",
                label=f"运行对比 ({comparison.comparability})",
                char_count=len(comparison.summary) + len(comparison.metric_rows) * 80,
            )
        )

    for msg in recent_history:
        items.append(
            OutboundItemSummary(
                kind="history_message",
                id=str(msg.id),
                label=f"历史消息 #{msg.sequence} ({msg.role})",
                char_count=len(msg.content_text),
            )
        )

    warnings: list[str] = []
    if route.retrieval_mode == "pg_lexical_only":
        warnings.append("当前未配置 Embedding/Rerank，服务器仅启用 PostgreSQL 全文检索（pg_lexical_only），不会调用 Codex 做向量化。")
    if not route.vision_enabled:
        warnings.append("当前所选模型未启用视觉模态（vision=false），不会向模型发送 PDF 高清页图像。")
    if comparison is not None and comparison.comparability != "comparable":
        warnings.append(comparison.summary)

    total_chars = len(prompt) + sum(i.char_count for i in items)
    destination = (
        f"本机 {route.adapter}（{route.provider_id} / {route.model_id} · {route.billing_mode}）"
        "将上述锁定资料发往对应模型服务端；个人 ~/.codex 凭据保留在本机，绝不上传实验室服务器。"
    )

    return RunPreviewResponse(
        space_id=space.id,
        session_id=session_id,
        records_revision=space.records_revision,
        retrieval_mode=route.retrieval_mode,
        destination_notice=destination,
        total_outbound_chars=total_chars,
        allowed_document_version_ids=sorted(allowed_versions, key=str),
        items=items,
        warnings=warnings,
    )


def build_locked_evidence_bundle(
    *,
    space: ResearchSpaceOut,
    session_id: UUID,
    prompt: str,
    scope: RunInputScopeRequest,
    route: RouteSnapshot,
    excerpts: list[PaperExcerptOut],
    blocks: list[DocumentBlockOut],
    runs: list[ExperimentRunOut],
    baseline_run: ExperimentRunOut | None,
    candidate_run: ExperimentRunOut | None,
    recent_history: list[HistoryMessageBrief],
) -> LockedEvidenceBundle:
    allowed_versions: set[UUID] = set(scope.document_version_ids)
    for ex in excerpts:
        allowed_versions.add(ex.document_version_id)
    for blk in blocks:
        allowed_versions.add(blk.document_version_id)

    comparison: CompareRunsResponse | None = None
    if baseline_run is not None and candidate_run is not None:
        comparison = compare_experiment_runs(baseline_run, candidate_run, space.records_revision)

    bundle = LockedEvidenceBundle(
        space_id=space.id,
        space_name=space.name,
        space_goal=space.goal,
        session_id=session_id,
        records_revision=space.records_revision,
        retrieval_mode=route.retrieval_mode,
        allowed_document_version_ids=sorted(allowed_versions, key=str),
        excerpts=excerpts,
        blocks=blocks,
        experiment_runs=runs,
        comparison=comparison,
        recent_history=recent_history,
        system_instructions=RESEARCH_SYSTEM_INSTRUCTIONS,
        developer_instructions="",
        user_prompt=prompt,
    )
    bundle.developer_instructions = build_developer_instructions(bundle)
    return bundle
