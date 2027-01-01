from __future__ import annotations

import json
from dataclasses import dataclass
from uuid import UUID

from pydantic import ValidationError

from xixi_server.domain.text_norm import quote_matches_source
from xixi_server.schemas.chat import (
    AnswerBlock,
    BasisRef,
    CodexResearchAnswerOutput,
    LockedEvidenceBundle,
    VerifiedCitation,
)
from xixi_server.schemas.documents import DocumentBlockOut, PaperExcerptOut
from xixi_server.schemas.experiments import ExperimentRunOut
from xixi_server.schemas.notes import (
    DependencyLinkInput,
    DependencySnapshotItem,
    DraftCandidatePayload,
)

RESEARCH_SYSTEM_INSTRUCTIONS = """你是 Xixi 科研工作台的只读分析助手。你不是代码编辑代理，禁止执行任何命令行或修改任何文件。
严格遵守以下科研可信规范：
1. 严格区分五类科研信息：paper_evidence（论文事实）、user_view（用户观点）、ai_inference（AI 推断）、hypothesis（待验证假设）、user_result（用户自报实验结果）。
2. 仅依据本次提供的锁定证据包（LockedEvidenceBundle）作答，严禁编造论文数字、表格内容或实验结果。
3. 核对实验可比性时：若系统标明 incomparable（核心评测条件不一致）或 incomplete（缺少必查条件），严禁计算可比提升或给出统一排名。
4. 遇到条件句（如“如果 mAP 改成 75% 呢”）仅作假设性分析，严禁声称已修改实验数据。
5. 首版不通过聊天直接改写实验记录；任何观察、假设、结论或待办建议只能通过 draft_proposals 提出草稿，由研究者在界面显式确认。
6. 所有论文引文必须逐字忠实于证据包中的摘录或文档块，并附准确 document_version_id 与物理页码 page_number。"""


def build_developer_instructions(bundle: LockedEvidenceBundle) -> str:
    """Serialize the locked evidence bundle into deterministic developer instructions."""
    lines: list[str] = [
        f"# 研究空间：{bundle.space_name}",
        f"空间目标：{bundle.space_goal}",
        f"锁定空间记录水位 records_revision={bundle.records_revision}；检索模式={bundle.retrieval_mode}",
    ]

    if bundle.excerpts:
        lines.append("\n## 已锁定论文划词摘录（paper_evidence）")
        for ex in bundle.excerpts:
            lines.append(
                f"- excerpt_id={ex.id} | document_version_id={ex.document_version_id} | "
                f"page={ex.page_number} | block_id={ex.block_id or 'null'}\n"
                f"  quote: {ex.quote_text}"
            )
            if ex.note:
                lines.append(f"  user_note: {ex.note}")

    if bundle.blocks:
        lines.append("\n## 已锁定论文结构块/整表（paper_evidence，整表完整未截断）")
        for blk in bundle.blocks:
            lines.append(
                f"- block_id={blk.id} | document_version_id={blk.document_version_id} | "
                f"type={blk.block_type} | label={blk.label or ''} | "
                f"pages={blk.page_start}-{blk.page_end}\n"
                f"{blk.content_md}"
            )

    if bundle.experiment_runs:
        lines.append("\n## 已锁定实验运行快照（user_result）")
        for run in bundle.experiment_runs:
            lines.append(
                f"- run_id={run.id} | {run.experiment_code} 第 {run.run_number} 次 "
                f"({run.experiment_name}) | status={run.run_status} | "
                f"dataset={run.dataset_name or '未知'} | split={run.eval_split or '未知'} | "
                f"protocol={run.eval_protocol or '未知'} | backbone={run.model_backbone or '未知'} | "
                f"seed={run.seed or '未知'}"
            )
            if run.missing_conditions:
                lines.append(f"  missing_conditions: {', '.join(run.missing_conditions)}")
            for res in run.results:
                if res.latest.status != "active":
                    continue
                lines.append(
                    f"  * result_id={res.id} rev=v{res.current_revision} | "
                    f"{res.metric_name} ({res.protocol_key or 'default'}): "
                    f"{res.latest.value_display} [{res.latest.unit}, "
                    f"{res.latest.verification_status}]"
                )

    if bundle.comparison is not None:
        comp = bundle.comparison
        lines.append(
            f"\n## 系统确定性运行对比（comparability={comp.comparability}）\n"
            f"摘要：{comp.summary}"
        )
        for m in comp.metric_rows:
            lines.append(
                f"- {m.metric_name} ({m.protocol_key or 'default'}): "
                f"baseline={m.baseline_value_display or '缺失'} vs "
                f"candidate={m.candidate_value_display or '缺失'} | "
                f"comparable={m.comparable} | delta={m.delta_display or '不计算'}"
                + (f" | reason={m.reason}" if m.reason else "")
            )

    if bundle.recent_history:
        lines.append("\n## 最近对话上下文（非论文证据）")
        for msg in bundle.recent_history:
            lines.append(f"[{msg.sequence}] {msg.role}: {msg.content_text}")

    lines.append(
        "\n请严格按 outputSchema 返回 JSON，且所有引用必须来自上述锁定材料。"
    )
    return "\n".join(lines)


@dataclass
class VerifiedDraftSpec:
    draft_kind: str
    dependency_snapshot: list[DependencySnapshotItem]
    candidate: DraftCandidatePayload


@dataclass
class HarnessVerificationResult:
    content_text: str
    blocks: list[AnswerBlock]
    basis_refs: list[BasisRef]
    draft_specs: list[VerifiedDraftSpec]
    warnings: list[str]


def _parse_output(
    structured_output: CodexResearchAnswerOutput | None,
    raw_text: str | None,
) -> tuple[CodexResearchAnswerOutput, list[str]]:
    warnings: list[str] = []
    if structured_output is not None:
        return structured_output, warnings

    text = (raw_text or "").strip()
    if not text:
        raise ValueError("Neither structured_output nor non-empty raw_text was provided")

    # Attempt strict JSON parsing when Codex returned schema-constrained JSON in raw_text.
    try:
        parsed_json = json.loads(text)
        if isinstance(parsed_json, dict):
            return CodexResearchAnswerOutput.model_validate(parsed_json), warnings
    except (json.JSONDecodeError, ValidationError):
        pass

    warnings.append("模型输出未遵循严格结构化 JSON 契约，已安全降级为单块 AI 推断展示（不生成直写）。")
    fallback = CodexResearchAnswerOutput(
        summary=text[:400],
        blocks=[
            AnswerBlock(
                information_type="ai_inference",
                title="分析回复",
                text=text,
                citations=[],
            )
        ],
        warnings=[],
        draft_proposals=[],
    )
    return fallback, warnings


def verify_and_normalize_completion(
    *,
    structured_output: CodexResearchAnswerOutput | None,
    raw_text: str | None,
    allowed_version_ids: set[UUID],
    excerpts_by_id: dict[UUID, PaperExcerptOut],
    blocks_by_id: dict[UUID, DocumentBlockOut],
    blocks_by_version: dict[UUID, list[DocumentBlockOut]],
    runs: list[ExperimentRunOut],
    comparability: str | None,
) -> HarnessVerificationResult:
    """Outer deterministic research harness post-gate.

    Responsibilities:
    - Validate output against the server Pydantic v2 schema.
    - Verify every citation against allowed document versions and normalized source text.
    - Extract immutable `basis_refs` for future stale-basis detection.
    - Convert all model proposals into `research_draft` entries with captured dependency revisions.
    """
    parsed, warnings = _parse_output(structured_output, raw_text)
    warnings.extend(parsed.warnings)

    verified_blocks: list[AnswerBlock] = []
    for block in parsed.blocks:
        checked_citations: list[VerifiedCitation] = []
        for cit in block.citations:
            note: str | None = None
            verified = False
            try:
                ver_uuid = UUID(cit.document_version_id)
            except ValueError:
                ver_uuid = None

            if ver_uuid is None or (allowed_version_ids and ver_uuid not in allowed_version_ids):
                note = "引用的论文版本不在本轮锁定范围内，已标为未核验"
                warnings.append(f"引文版本越界：{cit.document_version_id}")
            else:
                matched = False
                if cit.excerpt_id:
                    try:
                        ex = excerpts_by_id.get(UUID(cit.excerpt_id))
                    except ValueError:
                        ex = None
                    if (
                        ex is not None
                        and ex.document_version_id == ver_uuid
                        and quote_matches_source(cit.quote, ex.normalized_quote)
                    ):
                        matched = True
                if not matched and cit.block_id:
                    try:
                        blk = blocks_by_id.get(UUID(cit.block_id))
                    except ValueError:
                        blk = None
                    if (
                        blk is not None
                        and blk.document_version_id == ver_uuid
                        and quote_matches_source(cit.quote, blk.content_plain)
                    ):
                        matched = True
                if not matched:
                    for blk in blocks_by_version.get(ver_uuid, []):
                        if (
                            blk.page_start <= cit.page_number <= blk.page_end
                            and quote_matches_source(cit.quote, blk.content_plain)
                        ):
                            matched = True
                            break
                    if not matched:
                        for ex in excerpts_by_id.values():
                            if (
                                ex.document_version_id == ver_uuid
                                and ex.page_number == cit.page_number
                                and quote_matches_source(cit.quote, ex.normalized_quote)
                            ):
                                matched = True
                                break
                if matched:
                    verified = True
                else:
                    note = "引文原文未能在本轮锁定材料中精确核对，请回看原页确认"
                    warnings.append(
                        f"第 {cit.page_number} 页引文未通过精确文本核验：{cit.quote[:40]}"
                    )

            checked_citations.append(
                VerifiedCitation(
                    document_version_id=cit.document_version_id,
                    block_id=cit.block_id,
                    excerpt_id=cit.excerpt_id,
                    page_number=cit.page_number,
                    quote=cit.quote,
                    verified=verified,
                    verification_note=note,
                )
            )

        verified_blocks.append(
            AnswerBlock(
                information_type=block.information_type,
                title=block.title,
                text=block.text,
                citations=checked_citations,
            )
        )

    if comparability == "incomparable":
        warnings.append("本轮涉及不可比实验运行（核心评测条件不一致），请勿将其直接用于排名或因果定论。")

    # Collect immutable basis_refs from locked experiment results and document versions.
    basis_refs: list[BasisRef] = []
    seen_basis: set[tuple[str, UUID]] = set()
    active_results_by_id: dict[UUID, tuple[str, int]] = {}

    for run in runs:
        for res in run.results:
            if res.latest.status != "active":
                continue
            label = f"{run.experiment_code} 第 {run.run_number} 次 {res.metric_name}"
            active_results_by_id[res.id] = (label, res.current_revision)
            key = ("experiment_result", res.id)
            if key not in seen_basis:
                seen_basis.add(key)
                basis_refs.append(
                    BasisRef(
                        kind="experiment_result",
                        id=res.id,
                        revision=res.current_revision,
                        label=label,
                        value_display=res.latest.value_display,
                    )
                )

    for ver_id in sorted(allowed_version_ids, key=str):
        key = ("document_version", ver_id)
        if key not in seen_basis:
            seen_basis.add(key)
            basis_refs.append(BasisRef(kind="document_version", id=ver_id, label=str(ver_id)))

    # Convert draft proposals into server-managed draft specs with exact revision snapshots.
    draft_specs: list[VerifiedDraftSpec] = []
    for proposal in parsed.draft_proposals:
        dep_snapshot: list[DependencySnapshotItem] = []
        links: list[DependencyLinkInput] = []
        for raw_id in proposal.depends_on_result_ids:
            try:
                res_uuid = UUID(raw_id)
            except ValueError:
                continue
            if res_uuid in active_results_by_id:
                _, rev = active_results_by_id[res_uuid]
                dep_snapshot.append(
                    DependencySnapshotItem(
                        target_kind="experiment_result",
                        target_id=res_uuid,
                        target_revision=rev,
                    )
                )
                links.append(
                    DependencyLinkInput(
                        relation="depends_on",
                        target_kind="experiment_result",
                        target_id=res_uuid,
                        target_revision=rev,
                    )
                )
        # If no explicit result IDs were supplied but runs were locked in scope, attach them
        # for observation/conclusion drafts so future corrections reliably flag stale drafts.
        if not dep_snapshot and proposal.draft_kind in ("observation", "conclusion"):
            for res_uuid, (_, rev) in active_results_by_id.items():
                dep_snapshot.append(
                    DependencySnapshotItem(
                        target_kind="experiment_result",
                        target_id=res_uuid,
                        target_revision=rev,
                    )
                )
                links.append(
                    DependencyLinkInput(
                        relation="depends_on",
                        target_kind="experiment_result",
                        target_id=res_uuid,
                        target_revision=rev,
                    )
                )

        info_type = "hypothesis" if proposal.draft_kind == "hypothesis" else "ai_inference"
        draft_specs.append(
            VerifiedDraftSpec(
                draft_kind=proposal.draft_kind,
                dependency_snapshot=dep_snapshot,
                candidate=DraftCandidatePayload(
                    title=proposal.title,
                    body_md=proposal.body_md,
                    scope_note=proposal.scope_note,
                    information_type=info_type,
                    links=links,
                ),
            )
        )

    # Deduplicate warnings while preserving order.
    dedup_warnings: list[str] = list(dict.fromkeys(warnings))
    full_text = parsed.summary
    if verified_blocks:
        body_parts = [
            f"{b.title}\n{b.text}" if b.title else b.text
            for b in verified_blocks
        ]
        full_text = "\n\n".join(body_parts)

    return HarnessVerificationResult(
        content_text=full_text,
        blocks=verified_blocks,
        basis_refs=basis_refs,
        draft_specs=draft_specs,
        warnings=dedup_warnings,
    )
