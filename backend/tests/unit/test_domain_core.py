from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest
from tests.helpers.pdf_factory import make_blank_scanned_pdf, make_text_pdf

from xixi_server.domain.comparison import compare_experiment_runs
from xixi_server.domain.dependency import (
    NoteCurrentState,
    ResultCurrentState,
    evaluate_note_dependency_issues,
)
from xixi_server.domain.text_norm import estimate_tokens, normalize_pdf_text, quote_matches_source
from xixi_server.parsing.protocol import ParserRegistry
from xixi_server.parsing.pypdfium2_parser import PyPdfium2FallbackParser, render_pdf_page_png
from xixi_server.parsing.structured_parsers import MinerUHttpParser
from xixi_server.schemas.chat import build_codex_output_json_schema
from xixi_server.schemas.experiments import (
    ExperimentResultOut,
    ExperimentResultRevisionOut,
    ExperimentRunOut,
)
from xixi_server.schemas.notes import DependencySnapshotItem
from xixi_server.security import uuid7
from xixi_server.storage.blob_store import LocalBlobStore


def _make_run(
    *,
    code: str,
    run_number: int,
    dataset: str | None = "Market-1501",
    split: str | None = "A",
    protocol: str | None = "P1",
    backbone: str | None = "CLIP-ViT-B/16",
    seed: str | None = "42",
    metric_value: str | None = "70.500000",
    metric_display: str = "70.5%",
    unit: str = "percent",
    status: str = "active",
) -> ExperimentRunOut:
    from datetime import UTC, datetime

    now = datetime.now(UTC)
    exp_id = uuid7()
    run_id = uuid7()
    space_id = uuid7()
    results: list[ExperimentResultOut] = []
    if metric_value is not None:
        res_id = uuid7()
        rev = ExperimentResultRevisionOut(
            result_id=res_id,
            revision=1,
            space_id=space_id,
            records_revision=1,
            operation_id=uuid7(),
            action="create",
            status=status,  # type: ignore[arg-type]
            value_numeric=metric_value,
            value_display=metric_display,
            unit=unit,  # type: ignore[arg-type]
            direction="higher_is_better",
            verification_status="unverified",
            source_type="workspace_ui",
            reason="",
            created_at=now,
        )
        results.append(
            ExperimentResultOut(
                id=res_id,
                experiment_run_id=run_id,
                space_id=space_id,
                metric_name="mAP",
                protocol_key="P1",
                current_revision=1,
                created_at=now,
                latest=rev,
            )
        )
    return ExperimentRunOut(
        id=run_id,
        experiment_id=exp_id,
        experiment_code=code,
        experiment_name=f"Exp {code}",
        space_id=space_id,
        run_number=run_number,
        label=f"{code}#{run_number}",
        run_status="completed",
        dataset_name=dataset,
        eval_split=split,
        eval_protocol=protocol,
        model_backbone=backbone,
        seed=seed,
        notes="",
        results=results,
        created_at=now,
        updated_at=now,
    )


def test_pdf_text_normalization_and_quote_matching() -> None:
    raw = "Cross-modal  re-identifi-\ncation\u00ad improves   perfor-\nmance on Split\u3000A."
    norm = normalize_pdf_text(raw)
    assert "re-identification" in norm
    assert "performance" in norm
    assert quote_matches_source("re-identification improves performance on Split A", norm)
    assert not quote_matches_source("fabricated number 99.9%", norm)
    assert estimate_tokens("中文混合 English tokens 70.5%") > 0


def test_compare_runs_c1_incomparable_and_c2_exact_decimal() -> None:
    e1 = _make_run(code="E1", run_number=2, split="A", metric_value="70.500000", metric_display="70.5%")
    e2_split_b = _make_run(code="E2", run_number=1, split="B", metric_value="72.100000", metric_display="72.1%")
    e2_split_a = _make_run(code="E2", run_number=2, split="A", metric_value="71.200000", metric_display="71.2%")

    c1 = compare_experiment_runs(e1, e2_split_b, records_revision=5)
    assert c1.comparability == "incomparable"
    assert len(c1.metric_rows) == 1
    assert c1.metric_rows[0].comparable is False
    assert c1.metric_rows[0].delta_numeric is None
    assert c1.metric_rows[0].delta_display == "不计算"

    c2 = compare_experiment_runs(e1, e2_split_a, records_revision=6)
    assert c2.comparability == "comparable"
    assert c2.metric_rows[0].comparable is True
    assert Decimal(c2.metric_rows[0].delta_numeric or "0") == Decimal("0.7")
    assert c2.metric_rows[0].delta_display == "+0.7 个百分点"


def test_compare_runs_incomplete_and_refuses_silent_unit_conversion() -> None:
    missing_split = _make_run(code="E1", run_number=1, split=None, seed=None)
    complete = _make_run(code="E2", run_number=1, split="A", seed="42")
    incomplete = compare_experiment_runs(missing_split, complete, records_revision=1)
    assert incomplete.comparability == "incomplete"
    assert any("评测划分" in m for m in incomplete.missing_conditions)
    assert incomplete.metric_rows[0].comparable is False

    pct_run = _make_run(code="E1", run_number=2, metric_value="70.500000", metric_display="70.5%", unit="percent")
    ratio_run = _make_run(code="E2", run_number=2, metric_value="0.712000", metric_display="0.712", unit="ratio")
    unit_cmp = compare_experiment_runs(pct_run, ratio_run, records_revision=2)
    assert unit_cmp.comparability == "comparable"
    assert unit_cmp.metric_rows[0].comparable is False
    assert unit_cmp.metric_rows[0].delta_display == "不计算"
    assert "拒绝静默换算" in (unit_cmp.metric_rows[0].reason or "")


def test_recursive_dependency_staleness_propagation() -> None:
    res_id = uuid7()
    c1_id = uuid7()
    k1_id = uuid7()
    results = {
        res_id: ResultCurrentState(
            result_id=res_id,
            label="E1 第 2 次 mAP",
            current_revision=2,
            status="withdrawn",
            value_display="70.5%",
        )
    }
    notes = {
        c1_id: NoteCurrentState(
            note_id=c1_id,
            title="C1 观察",
            kind="observation",
            current_revision=1,
            status="active",
            depends_on=(
                DependencySnapshotItem(
                    target_kind="experiment_result",
                    target_id=res_id,
                    target_revision=1,
                ),
            ),
        ),
        k1_id: NoteCurrentState(
            note_id=k1_id,
            title="K1 结论",
            kind="conclusion",
            current_revision=1,
            status="active",
            depends_on=(
                DependencySnapshotItem(
                    target_kind="research_note",
                    target_id=c1_id,
                    target_revision=1,
                ),
            ),
        ),
    }
    issues = evaluate_note_dependency_issues(k1_id, notes, results)
    assert len(issues) == 1
    assert issues[0].path[0] == "K1 结论"
    assert issues[0].path[1] == "C1 观察"
    assert "已撤回" in issues[0].path[2]


def test_blob_store_and_pypdfium2_parser_fallback(tmp_path: Path) -> None:
    store = LocalBlobStore(tmp_path / "data")
    pdf_bytes = make_text_pdf([
        ["Evaluation Setup", "Experiments use Split A and Split B with mAP protocol P1."],
        ["Table 1 Results", "Baseline 70.5 percent vs Short Caption 71.2 percent."],
    ])
    stored = store.put_pdf(pdf_bytes)
    assert store.exists(stored.relpath)
    assert store.read_range(stored.relpath, 0, 4) == b"%PDF-"
    with pytest.raises(ValueError):
        store.resolve_path("../../etc/passwd")

    registry = ParserRegistry(
        configured_backend="mineru",
        mineru=MinerUHttpParser(api_url=None),
        docling=None,
        fallback=PyPdfium2FallbackParser(),
    )
    assert registry.availability().fallback_only is True

    parsed = registry.parse_with_fallback(store.resolve_path(stored.relpath), "mineru_gpu")
    assert parsed.parse_status == "fallback_ready"
    assert parsed.fallback_to_pages is True
    assert parsed.page_count == 2
    assert len(parsed.blocks) == 2
    assert parsed.parse_quality.get("degraded_from") == "mineru_gpu"

    png_path = store.page_image_cache_path(stored.sha256, 1)
    rendered = render_pdf_page_png(store.resolve_path(stored.relpath), 1, png_path, dpi=96)
    assert rendered.is_file()
    assert rendered.read_bytes().startswith(b"\x89PNG")

    scan_stored = store.put_pdf(make_blank_scanned_pdf(1))
    scan_parsed = registry.parse_with_fallback(store.resolve_path(scan_stored.relpath), "auto")
    assert scan_parsed.parse_status == "no_text_layer"
    assert scan_parsed.blocks == []


def test_codex_output_schema_strict_mode_valid() -> None:
    schema = build_codex_output_json_schema()
    assert schema["additionalProperties"] is False
    assert set(schema["required"]) == {"summary", "blocks", "warnings", "draft_proposals"}
