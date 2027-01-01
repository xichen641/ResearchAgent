from __future__ import annotations

from pathlib import Path
from typing import Any
from uuid import UUID

from fastapi.testclient import TestClient
from tests.helpers.memory_repository import InMemoryXixiRepository
from tests.helpers.pdf_factory import make_text_pdf

from xixi_server.config import Settings
from xixi_server.main import create_app
from xixi_server.parsing.protocol import ParserRegistry
from xixi_server.parsing.pypdfium2_parser import PyPdfium2FallbackParser
from xixi_server.parsing.worker import process_one_parse_job
from xixi_server.security import uuid7
from xixi_server.storage.blob_store import LocalBlobStore
from xixi_server.storage.repository import (
    ParsedBlockInput,
    ParsedSectionInput,
    ParseResultPayload,
)

TEST_TOKEN = "xixi-test-bearer-token-2026"
AUTH_HEADERS = {"Authorization": f"Bearer {TEST_TOKEN}"}


class _FakeMinerUParser:
    name = "mineru"

    def __init__(self, *, enabled: bool = True) -> None:
        self.enabled = enabled

    def is_available(self) -> bool:
        return self.enabled

    def parse(self, pdf_path: Path) -> ParseResultPayload:
        assert pdf_path.is_file()
        table_md = (
            "| Method | Split | mAP | Rank-1 |\n"
            "| --- | --- | --- | --- |\n"
            "| Baseline | A | 70.5% | 84.0% |\n"
            "| Short Caption | A | 71.2% | 84.6% |"
        )
        return ParseResultPayload(
            parse_status="ready",
            parser_name="mineru",
            parser_version="mineru-test-1.0",
            fallback_to_pages=False,
            page_count=2,
            parse_quality={"tables_count": 1, "sections_count": 1, "warnings": []},
            sections=[
                ParsedSectionInput(
                    order_index=0,
                    level=1,
                    title="4.2 Evaluation Setup",
                    page_start=1,
                    page_end=2,
                )
            ],
            blocks=[
                ParsedBlockInput(
                    order_index=0,
                    section_order_index=0,
                    block_type="paragraph",
                    label=None,
                    content_md="Experiments use Split A and Split B with identical protocol P1.",
                    content_plain="Experiments use Split A and Split B with identical protocol P1.",
                    table_html=None,
                    page_start=1,
                    page_end=1,
                    bboxes=[{"page": 1, "x0": 0.1, "y0": 0.1, "x1": 0.9, "y1": 0.25}],
                    token_estimate=16,
                ),
                ParsedBlockInput(
                    order_index=1,
                    section_order_index=0,
                    block_type="table",
                    label="Table 1",
                    content_md=table_md,
                    content_plain="Method Split mAP Rank-1 Baseline A 70.5% 84.0% Short Caption A 71.2% 84.6%",
                    table_html="<table><tr><th>Method</th><th>mAP</th></tr></table>",
                    page_start=2,
                    page_end=2,
                    bboxes=[{"page": 2, "x0": 0.08, "y0": 0.2, "x1": 0.92, "y1": 0.6}],
                    token_estimate=48,
                ),
            ],
        )


def _make_client(
    tmp_path: Path, *, mineru_enabled: bool = False
) -> tuple[TestClient, InMemoryXixiRepository, LocalBlobStore, ParserRegistry]:
    repo = InMemoryXixiRepository()
    blob_store = LocalBlobStore(tmp_path / "blobs-root")
    registry = ParserRegistry(
        configured_backend="auto",
        mineru=_FakeMinerUParser(enabled=mineru_enabled),
        docling=None,
        fallback=PyPdfium2FallbackParser(),
    )
    settings = Settings(server_token=TEST_TOKEN, data_dir=tmp_path / "blobs-root")
    app = create_app(
        settings=settings,
        repo=repo,
        blob_store=blob_store,
        parser_registry=registry,
    )
    return TestClient(app), repo, blob_store, registry


def _route_payload() -> dict[str, Any]:
    return {
        "adapter": "CodexAppServerAdapter",
        "provider_id": "openai_codex_local",
        "model_id": "gpt-5.3-codex",
        "effort": "medium",
        "billing_mode": "local_subscription",
        "capability_slot": "primary_chat",
        "catalog_revision": "codex-0.169.0",
        "retrieval_mode": "pg_lexical_only",
        "vision_enabled": False,
    }


def test_bearer_auth_mandatory_and_view_state_persists(tmp_path: Path) -> None:
    client, _, _, _ = _make_client(tmp_path)

    assert client.get("/health").status_code == 200
    assert client.get("/api/v1/system/info").status_code == 401
    assert client.get("/api/v1/system/info", headers={"Authorization": "Bearer wrong"}).status_code == 401

    info_resp = client.get("/api/v1/system/info", headers=AUTH_HEADERS)
    assert info_resp.status_code == 200
    info = info_resp.json()
    assert info["retrieval_mode"] == "pg_lexical_only"
    space_id = info["default_space"]["id"]

    put_resp = client.put(
        f"/api/v1/spaces/{space_id}/view-state",
        headers=AUTH_HEADERS,
        json={
            "active_center_tab": "compare",
            "active_pdf_page": 6,
            "active_pdf_scroll_ratio": 0.42,
            "compare_diff_only": False,
            "open_tabs": [{"kind": "compare", "label": "运行对比"}],
            "selected_excerpt_ids": [],
            "selected_run_ids": [],
            "layout_prefs": {
                "leftWidth": 240,
                "leftCollapsed": False,
                "rightWidth": 380,
                "rightCollapsed": False,
            },
        },
    )
    assert put_resp.status_code == 200
    got = client.get(f"/api/v1/spaces/{space_id}/view-state", headers=AUTH_HEADERS).json()
    assert got["active_center_tab"] == "compare"
    assert got["active_pdf_page"] == 6
    assert got["compare_diff_only"] is False


def test_document_import_range_streaming_structured_and_fallback_and_soft_delete(
    tmp_path: Path,
) -> None:
    # 1. With MinerU enabled: produces full section & atomic table blocks
    client, repo, blob_store, registry = _make_client(tmp_path / "mineru", mineru_enabled=True)
    space_id = client.get("/api/v1/system/info", headers=AUTH_HEADERS).json()["default_space"]["id"]

    source_pdf = tmp_path / "external_source.pdf"
    pdf_bytes = make_text_pdf([["Page 1 Split A protocol"], ["Page 2 Table 1 70.5%"]])
    source_pdf.write_bytes(pdf_bytes)

    imp = client.post(
        f"/api/v1/spaces/{space_id}/documents/import",
        headers=AUTH_HEADERS,
        files={"file": ("paper.pdf", source_pdf.read_bytes(), "application/pdf")},
        data={"title": "Multimodal ReID Protocol"},
    )
    assert imp.status_code == 201
    version_id = imp.json()["version"]["id"]
    doc_id = imp.json()["document"]["id"]

    # Delete original external file immediately — server BlobStore copy must still serve Range PDF
    source_pdf.unlink()
    range_resp = client.get(
        f"/api/v1/document-versions/{version_id}/pdf",
        headers={**AUTH_HEADERS, "Range": "bytes=0-15"},
    )
    assert range_resp.status_code == 206
    assert range_resp.content.startswith(b"%PDF-1.4")
    assert range_resp.headers["content-range"].startswith("bytes 0-15/")

    # Run ingest worker asynchronously
    assert process_one_parse_job(repo, blob_store, registry) is True
    outline = client.get(f"/api/v1/document-versions/{version_id}/outline", headers=AUTH_HEADERS).json()
    assert outline["parse_status"] == "ready"
    assert outline["fallback_to_pages"] is False
    assert len(outline["figures_and_tables"]) == 1
    assert "| Baseline | A | 70.5% | 84.0% |" in outline["figures_and_tables"][0]["content_md"]

    # Search blocks explicitly reports pg_lexical_only
    search = client.post(
        f"/api/v1/spaces/{space_id}/search/blocks",
        headers=AUTH_HEADERS,
        json={"query": "Split A", "limit": 5},
    ).json()
    assert search["mode"] == "pg_lexical_only"
    assert len(search["hits"]) >= 1

    # Render page image PNG
    img_resp = client.get(f"/api/v1/document-versions/{version_id}/pages/1/image", headers=AUTH_HEADERS)
    assert img_resp.status_code == 200
    assert img_resp.content.startswith(b"\x89PNG")

    # Soft delete hides from active list while preserving historical PDF blob access
    del_resp = client.delete(f"/api/v1/documents/{doc_id}", headers=AUTH_HEADERS)
    assert del_resp.status_code == 200
    assert del_resp.json()["blobs_preserved"] is True
    assert client.get(f"/api/v1/spaces/{space_id}/documents", headers=AUTH_HEADERS).json() == []
    assert client.get(f"/api/v1/document-versions/{version_id}/pdf", headers=AUTH_HEADERS).status_code == 200

    # 2. With MinerU disabled: automatic pypdfium2 page fallback
    fb_client, fb_repo, fb_blob, fb_reg = _make_client(tmp_path / "fallback", mineru_enabled=False)
    fb_space = fb_client.get("/api/v1/system/info", headers=AUTH_HEADERS).json()["default_space"]["id"]
    fb_imp = fb_client.post(
        f"/api/v1/spaces/{fb_space}/documents/import?parse_now=true",
        headers=AUTH_HEADERS,
        files={"file": ("fallback.pdf", pdf_bytes, "application/pdf")},
    )
    assert fb_imp.status_code == 201
    assert fb_imp.json()["version"]["parse_status"] == "fallback_ready"
    assert fb_imp.json()["version"]["fallback_to_pages"] is True
    assert fb_repo.get_document_version(UUID(fb_imp.json()["version"]["id"])).parser_name == "pypdfium2_fallback"
    assert fb_blob.exists(fb_imp.json()["version"]["blob_relpath"])
    assert fb_reg.availability().fallback_only is True


def test_end_to_end_v1_acceptance_gates_c1_c2_d1_f1_leases_and_stale_basis(
    tmp_path: Path,
) -> None:
    client, repo, _, _ = _make_client(tmp_path, mineru_enabled=True)
    space_id = client.get("/api/v1/system/info", headers=AUTH_HEADERS).json()["default_space"]["id"]

    # Import paper and create excerpt
    pdf_bytes = make_text_pdf([["Experiments use Split A and Split B with identical protocol P1."]])
    imp = client.post(
        f"/api/v1/spaces/{space_id}/documents/import?parse_now=true",
        headers=AUTH_HEADERS,
        files={"file": ("protocol.pdf", pdf_bytes, "application/pdf")},
    ).json()
    version_id = imp["version"]["id"]
    excerpt = client.post(
        f"/api/v1/spaces/{space_id}/excerpts",
        headers=AUTH_HEADERS,
        json={
            "document_version_id": version_id,
            "page_number": 1,
            "rects": [{"x0": 0.1, "y0": 0.2, "x1": 0.8, "y1": 0.24}],
            "quote_text": "Experiments use Split A and Split B with identical protocol P1.",
        },
    ).json()

    # Create E1 and E2 with runs (C1/C2 dataset)
    e1 = client.post(
        f"/api/v1/spaces/{space_id}/experiments",
        headers=AUTH_HEADERS,
        json={"code": "E1", "name": "原始描述基线"},
    ).json()
    e2 = client.post(
        f"/api/v1/spaces/{space_id}/experiments",
        headers=AUTH_HEADERS,
        json={"code": "E2", "name": "短描述对照"},
    ).json()

    # E1#1 (distractor, missing eval_split -> remains NULL)
    e1_r1 = client.post(
        f"/api/v1/experiments/{e1['id']}/runs",
        headers=AUTH_HEADERS,
        json={"label": "第1次", "dataset_name": "Demo-v1"},
    ).json()
    assert e1_r1["eval_split"] is None
    assert "评测划分" in e1_r1["missing_conditions"]

    # E1#2 (Split A, mAP 70.5%, Rank-1 84.0%)
    e1_r2 = client.post(
        f"/api/v1/experiments/{e1['id']}/runs",
        headers=AUTH_HEADERS,
        json={
            "label": "第2次",
            "dataset_name": "Demo-v1",
            "eval_split": "A",
            "eval_protocol": "P1",
            "model_backbone": "ViT-B",
            "seed": "42",
        },
    ).json()
    op_map = str(uuid7())
    res_e1_map = client.post(
        f"/api/v1/experiment-runs/{e1_r2['id']}/results",
        headers=AUTH_HEADERS,
        json={
            "operation_id": op_map,
            "metric_name": "mAP",
            "protocol_key": "P1",
            "value_numeric": "70.5",
            "unit": "percent",
        },
    )
    assert res_e1_map.status_code == 201
    e1_map_id = res_e1_map.json()["result"]["id"]

    # Idempotent replay on same operation_id does not increment revision
    replay = client.post(
        f"/api/v1/experiment-runs/{e1_r2['id']}/results",
        headers=AUTH_HEADERS,
        json={
            "operation_id": op_map,
            "metric_name": "mAP",
            "protocol_key": "P1",
            "value_numeric": "70.5",
            "unit": "percent",
        },
    )
    assert replay.status_code == 201
    assert replay.json()["idempotent_replay"] is True
    assert replay.json()["result"]["current_revision"] == 1

    # Add Rank-1 to E1#2
    res_e1_r1 = client.post(
        f"/api/v1/experiment-runs/{e1_r2['id']}/results",
        headers=AUTH_HEADERS,
        json={
            "operation_id": str(uuid7()),
            "metric_name": "Rank-1",
            "protocol_key": "P1",
            "value_numeric": "84.0",
            "unit": "percent",
        },
    )
    assert res_e1_r1.status_code == 201

    # E2#1 (Split B, 72.1%) and E2#2 (Split A, 71.2%)
    e2_r1 = client.post(
        f"/api/v1/experiments/{e2['id']}/runs",
        headers=AUTH_HEADERS,
        json={
            "label": "第1次",
            "dataset_name": "Demo-v1",
            "eval_split": "B",
            "eval_protocol": "P1",
            "model_backbone": "ViT-B",
            "seed": "42",
        },
    ).json()
    client.post(
        f"/api/v1/experiment-runs/{e2_r1['id']}/results",
        headers=AUTH_HEADERS,
        json={
            "operation_id": str(uuid7()),
            "metric_name": "mAP",
            "protocol_key": "P1",
            "value_numeric": "72.1",
            "unit": "percent",
        },
    )
    e2_r2 = client.post(
        f"/api/v1/experiments/{e2['id']}/runs",
        headers=AUTH_HEADERS,
        json={
            "label": "第2次",
            "dataset_name": "Demo-v1",
            "eval_split": "A",
            "eval_protocol": "P1",
            "model_backbone": "ViT-B",
            "seed": "42",
        },
    ).json()
    res_e2_map = client.post(
        f"/api/v1/experiment-runs/{e2_r2['id']}/results",
        headers=AUTH_HEADERS,
        json={
            "operation_id": str(uuid7()),
            "metric_name": "mAP",
            "protocol_key": "P1",
            "value_numeric": "71.2",
            "unit": "percent",
        },
    ).json()
    e2_map_id = res_e2_map["result"]["id"]

    # C1 / C2 deterministic comparison API
    c1 = client.get(
        f"/api/v1/compare/runs?baseline={e1_r2['id']}&candidate={e2_r1['id']}",
        headers=AUTH_HEADERS,
    ).json()
    assert c1["comparability"] == "incomparable"
    assert c1["metric_rows"][0]["delta_display"] == "不计算"

    c2 = client.get(
        f"/api/v1/compare/runs?baseline={e1_r2['id']}&candidate={e2_r2['id']}",
        headers=AUTH_HEADERS,
    ).json()
    assert c2["comparability"] == "comparable"
    map_row = next(r for r in c2["metric_rows"] if r["metric_name"] == "mAP")
    assert map_row["delta_display"] == "+0.7 个百分点"

    # Chat session + preview + prepare + cancel + stale generation guard
    sess = client.post(
        f"/api/v1/spaces/{space_id}/sessions",
        headers=AUTH_HEADERS,
        json={"title": "核对 E1 与 E2 可比性"},
    ).json()
    scope_req = {
        "document_version_ids": [version_id],
        "excerpt_ids": [excerpt["id"]],
        "block_ids": [],
        "run_ids": [e1_r2["id"], e2_r2["id"]],
        "compare_baseline_run_id": e1_r2["id"],
        "compare_candidate_run_id": e2_r2["id"],
    }
    preview = client.post(
        f"/api/v1/sessions/{sess['id']}/runs/preview",
        headers=AUTH_HEADERS,
        json={"prompt": "如果 mAP 改成 75%，下一步怎么做？", "scope": scope_req, "route": _route_payload()},
    ).json()
    assert preview["retrieval_mode"] == "pg_lexical_only"
    assert version_id in preview["allowed_document_version_ids"]

    # Prepare run 1 -> cancel -> immediate unlock & stale generation 409
    prep1 = client.post(
        f"/api/v1/sessions/{sess['id']}/runs/prepare",
        headers=AUTH_HEADERS,
        json={
            "client_request_id": str(uuid7()),
            "prompt": "这两次能直接比吗？",
            "scope": scope_req,
            "route": _route_payload(),
        },
    )
    assert prep1.status_code == 201
    run1_id = prep1.json()["run_id"]
    gen1 = prep1.json()["execution_generation"]

    # Active run lock blocks concurrent second run
    blocked = client.post(
        f"/api/v1/sessions/{sess['id']}/runs/prepare",
        headers=AUTH_HEADERS,
        json={
            "client_request_id": str(uuid7()),
            "prompt": "第二轮",
            "scope": scope_req,
            "route": _route_payload(),
        },
    )
    assert blocked.status_code == 409

    # Cancel releases lock immediately and increments execution_generation
    cancelled = client.post(f"/api/v1/runs/{run1_id}/cancel", headers=AUTH_HEADERS)
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"
    assert cancelled.json()["execution_generation"] == gen1 + 1

    # Late complete from old generation is hard-rejected with 409 STALE_GENERATION
    late_complete = client.post(
        f"/api/v1/runs/{run1_id}/complete",
        headers=AUTH_HEADERS,
        json={"execution_generation": gen1, "raw_text": "late response"},
    )
    assert late_complete.status_code == 409
    assert late_complete.json()["detail"]["code"] == "STALE_GENERATION"

    # Simulate client crash / 90s lease expiry auto-unlock
    prep_crash = client.post(
        f"/api/v1/sessions/{sess['id']}/runs/prepare",
        headers=AUTH_HEADERS,
        json={
            "client_request_id": str(uuid7()),
            "prompt": "模拟崩溃租约",
            "scope": scope_req,
            "route": _route_payload(),
        },
    )
    assert prep_crash.status_code == 201
    repo.advance_clock(95)

    # New prepare automatically reclaims expired run and succeeds (also tests D1 conditional no-write)
    prep_d1 = client.post(
        f"/api/v1/sessions/{sess['id']}/runs/prepare",
        headers=AUTH_HEADERS,
        json={
            "client_request_id": str(uuid7()),
            "prompt": "如果 mAP 改成 75%，下一步怎么做？",
            "scope": scope_req,
            "route": _route_payload(),
        },
    )
    assert prep_d1.status_code == 201
    run_d1_id = prep_d1.json()["run_id"]
    gen_d1 = prep_d1.json()["execution_generation"]

    # Heartbeat extends lease
    hb = client.post(
        f"/api/v1/runs/{run_d1_id}/heartbeat",
        headers=AUTH_HEADERS,
        json={"execution_generation": gen_d1, "stage": "streaming"},
    )
    assert hb.status_code == 200

    # Complete with verified citation + two drafts (one dependent on E1 mAP, one independent todo)
    comp_resp = client.post(
        f"/api/v1/runs/{run_d1_id}/complete",
        headers=AUTH_HEADERS,
        json={
            "execution_generation": gen_d1,
            "structured_output": {
                "summary": "E2 第 2 次在划分 A 上 mAP 高出 +0.7 个百分点，仅做条件分析未改写数据。",
                "blocks": [
                    {
                        "information_type": "paper_evidence",
                        "title": "评测协议依据",
                        "text": "原文规定同划分对比。",
                        "citations": [
                            {
                                "document_version_id": version_id,
                                "block_id": None,
                                "excerpt_id": excerpt["id"],
                                "page_number": 1,
                                "quote": "Experiments use Split A and Split B with identical protocol P1.",
                            }
                        ],
                    },
                    {
                        "information_type": "ai_inference",
                        "title": "可比性分析",
                        "text": "同划分下差值为 +0.7 个百分点；若假设 mAP 为 75% 需补充重复种子验证。",
                        "citations": [],
                    },
                ],
                "warnings": [],
                "draft_proposals": [
                    {
                        "draft_kind": "observation",
                        "title": "C1：划分 A 下 E2#2 高出 0.7 个百分点",
                        "body_md": "E1#2=70.5%, E2#2=71.2%，单次观测。",
                        "scope_note": "仅适用于划分 A 与协议 P1",
                        "depends_on_result_ids": [e1_map_id, e2_map_id],
                    },
                    {
                        "draft_kind": "todo",
                        "title": "补充不同随机种子重复实验",
                        "body_md": "增加 seed=43 和 seed=44 验证方差。",
                        "scope_note": "",
                        "depends_on_result_ids": [],
                    },
                ],
            },
        },
    )
    assert comp_resp.status_code == 200
    comp_data = comp_resp.json()
    assert comp_data["message"]["blocks"][0]["citations"][0]["verified"] is True
    assert len(comp_data["drafts"]) == 2
    obs_draft = next(d for d in comp_data["drafts"] if d["draft_kind"] == "observation")
    todo_draft = next(d for d in comp_data["drafts"] if d["draft_kind"] == "todo")

    # D1 check: conditional question did NOT mutate E1#2 mAP (still revision 1, 70.5%)
    e1_revs = client.get(f"/api/v1/experiment-results/{e1_map_id}/revisions", headers=AUTH_HEADERS).json()
    assert len(e1_revs) == 1
    assert e1_revs[0]["value_display"] == "70.5%"

    # Confirming independent todo draft MUST NOT expire the observation draft (object-level check!)
    confirm_todo = client.post(
        f"/api/v1/drafts/{todo_draft['id']}/confirm",
        headers=AUTH_HEADERS,
        json={"operation_id": str(uuid7())},
    )
    assert confirm_todo.status_code == 200

    # Confirm observation draft -> C1 note, then create K1 conclusion depending on C1
    confirm_obs = client.post(
        f"/api/v1/drafts/{obs_draft['id']}/confirm",
        headers=AUTH_HEADERS,
        json={"operation_id": str(uuid7())},
    )
    assert confirm_obs.status_code == 200
    c1_note_id = confirm_obs.json()["note"]["id"]

    k1_note = client.post(
        f"/api/v1/spaces/{space_id}/notes",
        headers=AUTH_HEADERS,
        json={
            "operation_id": str(uuid7()),
            "kind": "conclusion",
            "information_type": "user_view",
            "title": "K1：短描述在划分 A 有效",
            "body_md": "基于 C1 观察形成初步结论。",
            "links": [
                {
                    "relation": "depends_on",
                    "target_kind": "research_note",
                    "target_id": c1_note_id,
                    "target_revision": 1,
                }
            ],
        },
    ).json()
    assert k1_note["needs_review"] is False

    # Create another pending draft depending on E1#2 mAP v1 BEFORE correcting E1#2 mAP
    prep_draft2 = client.post(
        f"/api/v1/sessions/{sess['id']}/runs/prepare",
        headers=AUTH_HEADERS,
        json={
            "client_request_id": str(uuid7()),
            "prompt": "再起草一条观察",
            "scope": scope_req,
            "route": _route_payload(),
        },
    ).json()
    comp2 = client.post(
        f"/api/v1/runs/{prep_draft2['run_id']}/complete",
        headers=AUTH_HEADERS,
        json={
            "execution_generation": prep_draft2["execution_generation"],
            "structured_output": {
                "summary": "补充草稿",
                "blocks": [{"information_type": "ai_inference", "title": "", "text": "草稿", "citations": []}],
                "warnings": [],
                "draft_proposals": [
                    {
                        "draft_kind": "observation",
                        "title": "待确认旧草稿",
                        "body_md": "基于 v1 70.5%",
                        "scope_note": "",
                        "depends_on_result_ids": [e1_map_id],
                    }
                ],
            },
        },
    ).json()
    stale_draft_id = comp2["drafts"][0]["id"]

    # Correct E1#2 mAP from 70.5% -> 75.0%; Rank-1 & E2#2 must stay untouched
    corr = client.post(
        f"/api/v1/experiment-runs/{e1_r2['id']}/results",
        headers=AUTH_HEADERS,
        json={
            "operation_id": str(uuid7()),
            "metric_name": "mAP",
            "protocol_key": "P1",
            "value_numeric": "75.0",
            "unit": "percent",
            "expected_revision": 1,
            "reason": "修正抄录值",
        },
    )
    assert corr.status_code == 201
    assert corr.json()["result"]["current_revision"] == 2
    assert len(corr.json()["affected_notes"]) >= 2  # Both C1 and transitive K1

    # Verify Rank-1 remained untouched at revision 1
    refreshed_e1_r2 = client.get(f"/api/v1/experiment-runs/{e1_r2['id']}", headers=AUTH_HEADERS).json()
    rank1 = next(r for r in refreshed_e1_r2["results"] if r["metric_name"] == "Rank-1")
    assert rank1["current_revision"] == 1
    assert rank1["latest"]["value_display"] == "84%"

    # F1 check: K1 & C1 now carry needs_review=True; pending stale draft returns 409 STALE_DEPENDENCY
    notes_after = client.get(f"/api/v1/spaces/{space_id}/notes", headers=AUTH_HEADERS).json()
    k1_after = next(n for n in notes_after if n["id"] == k1_note["id"])
    assert k1_after["needs_review"] is True

    stale_confirm = client.post(
        f"/api/v1/drafts/{stale_draft_id}/confirm",
        headers=AUTH_HEADERS,
        json={"operation_id": str(uuid7())},
    )
    assert stale_confirm.status_code == 409
    assert stale_confirm.json()["detail"]["code"] == "STALE_DEPENDENCY"

    # Historical assistant message automatically flags stale_basis
    sess_detail = client.get(f"/api/v1/sessions/{sess['id']}", headers=AUTH_HEADERS).json()
    assistant_msgs = [m for m in sess_detail["messages"] if m["role"] == "assistant"]
    assert assistant_msgs[0]["stale_basis"]["changed"] is True
    assert any("70.5%" in d["reason"] and "75%" in d["reason"] for d in assistant_msgs[0]["stale_basis"]["diffs"])
