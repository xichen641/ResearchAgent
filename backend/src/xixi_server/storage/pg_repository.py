from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import psycopg
from psycopg import sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from xixi_server.domain.comparison import (
    compare_experiment_runs,
    compute_missing_conditions,
)
from xixi_server.domain.dependency import (
    NoteCurrentState,
    ResultCurrentState,
    compute_stale_basis,
    evaluate_draft_dependencies,
    evaluate_note_dependency_issues,
)
from xixi_server.domain.harness import verify_and_normalize_completion
from xixi_server.domain.text_norm import normalize_pdf_text
from xixi_server.schemas.chat import (
    AnswerBlock,
    BasisRef,
    ChatMessageOut,
    ChatRunOut,
    ChatSessionCreate,
    ChatSessionOut,
    HistoryMessageBrief,
    LockedEvidenceBundle,
    RunCancelResponse,
    RunCompleteRequest,
    RunCompleteResponse,
    RunFailRequest,
    RunHeartbeatRequest,
    RunHeartbeatResponse,
    RunInputScopeRequest,
    RunPrepareRequest,
    RunPrepareResponse,
    RunPreviewRequest,
    RunPreviewResponse,
    SessionDetailResponse,
    build_codex_output_json_schema,
)
from xixi_server.schemas.common import (
    LayoutPrefs,
    ResearchSpaceOut,
    WorkspaceViewStateOut,
    WorkspaceViewStateUpdate,
)
from xixi_server.schemas.documents import (
    DocumentBlockOut,
    DocumentBlocksResponse,
    DocumentImportResponse,
    DocumentOut,
    DocumentOutlineResponse,
    DocumentSectionOut,
    DocumentVersionOut,
    NormalizedRect,
    PageBBox,
    PaperExcerptCreate,
    PaperExcerptOut,
    ParseJobOut,
    SearchBlockHit,
    SearchBlocksRequest,
    SearchBlocksResponse,
    SoftDeleteDocumentResponse,
)
from xixi_server.schemas.experiments import (
    AffectedNoteSummary,
    CompareRunsResponse,
    ExperimentCreate,
    ExperimentOut,
    ExperimentResultOut,
    ExperimentResultRevisionOut,
    ExperimentResultUpsertRequest,
    ExperimentResultWithdrawRequest,
    ExperimentRunCreate,
    ExperimentRunOut,
    ExperimentRunPatch,
    ResultMutationResponse,
)
from xixi_server.schemas.notes import (
    DependencyLinkOut,
    DependencySnapshotItem,
    DraftCandidatePayload,
    DraftConfirmRequest,
    DraftConfirmResponse,
    ResearchDraftOut,
    ResearchNoteCreate,
    ResearchNoteOut,
    ResearchNoteRevisionCreate,
    ResearchNoteRevisionOut,
)
from xixi_server.security import canonical_request_hash, uuid7
from xixi_server.storage.bundle_builder import (
    build_locked_evidence_bundle,
    build_outbound_preview,
)
from xixi_server.storage.repository import (
    ClaimedParseJob,
    ParseResultPayload,
    RepositoryError,
)


def _normalize_dsn(url: str) -> str:
    if url.startswith("postgresql+psycopg://"):
        return url.replace("postgresql+psycopg://", "postgresql://", 1)
    return url


def _row_to_space(row: dict[str, Any]) -> ResearchSpaceOut:
    return ResearchSpaceOut(
        id=row["id"],
        slug=row["slug"],
        name=row["name"],
        goal=row["goal"],
        is_default=row["is_default"],
        revision=row["revision"],
        records_revision=row["records_revision"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _row_to_view_state(row: dict[str, Any]) -> WorkspaceViewStateOut:
    return WorkspaceViewStateOut(
        space_id=row["space_id"],
        active_center_tab=row["active_center_tab"],
        open_tabs=list(row["open_tabs"] or []),
        active_document_version_id=row["active_document_version_id"],
        active_pdf_page=row["active_pdf_page"],
        active_pdf_scroll_ratio=row["active_pdf_scroll_ratio"],
        compare_baseline_run_id=row["compare_baseline_run_id"],
        compare_candidate_run_id=row["compare_candidate_run_id"],
        compare_diff_only=row["compare_diff_only"],
        active_session_id=row["active_session_id"],
        selected_excerpt_ids=[UUID(str(x)) for x in (row["selected_excerpt_ids"] or [])],
        selected_run_ids=[UUID(str(x)) for x in (row["selected_run_ids"] or [])],
        layout_prefs=LayoutPrefs.model_validate(row["layout_prefs"] or {}),
        updated_at=row["updated_at"],
    )


def _row_to_doc_version(row: dict[str, Any]) -> DocumentVersionOut:
    return DocumentVersionOut(
        id=row["id"],
        document_id=row["document_id"],
        version_number=row["version_number"],
        original_filename=row["original_filename"],
        sha256=row["sha256"],
        blob_relpath=row["blob_relpath"],
        byte_size=row["byte_size"],
        page_count=row["page_count"],
        parse_status=row["parse_status"],
        parser_name=row["parser_name"],
        parser_version=row["parser_version"],
        pipeline_version=row["pipeline_version"],
        fallback_to_pages=row["fallback_to_pages"],
        parse_quality=dict(row["parse_quality"] or {}),
        parse_error=row["parse_error"],
        created_at=row["created_at"],
    )


def _row_to_parse_job(row: dict[str, Any]) -> ParseJobOut:
    return ParseJobOut(
        id=row["id"],
        document_version_id=row["document_version_id"],
        parser_id=row["parser_id"],
        stage=row["stage"],
        status=row["status"],
        attempts=row["attempts"],
        max_attempts=row["max_attempts"],
        progress_current=row["progress_current"],
        progress_total=row["progress_total"],
        lease_expires_at=row["lease_expires_at"],
        error_code=row["error_code"],
        error_message=row["error_message"],
        created_at=row["created_at"],
        started_at=row["started_at"],
        finished_at=row["finished_at"],
    )


def _row_to_block(row: dict[str, Any]) -> DocumentBlockOut:
    raw_bboxes = row["bboxes"]
    bboxes = [PageBBox.model_validate(b) for b in raw_bboxes] if raw_bboxes else None
    return DocumentBlockOut(
        id=row["id"],
        document_version_id=row["document_version_id"],
        section_id=row["section_id"],
        order_index=row["order_index"],
        block_type=row["block_type"],
        label=row["label"],
        content_md=row["content_md"],
        content_plain=row["content_plain"],
        table_html=row["table_html"],
        page_start=row["page_start"],
        page_end=row["page_end"],
        bboxes=bboxes,
        token_estimate=row["token_estimate"],
    )


def _row_to_excerpt(row: dict[str, Any]) -> PaperExcerptOut:
    return PaperExcerptOut(
        id=row["id"],
        space_id=row["space_id"],
        document_version_id=row["document_version_id"],
        block_id=row["block_id"],
        page_number=row["page_number"],
        rects=[NormalizedRect.model_validate(r) for r in (row["rects"] or [])],
        quote_text=row["quote_text"],
        normalized_quote=row["normalized_quote"],
        note=row["note"],
        created_at=row["created_at"],
    )


def _row_to_result_rev(row: dict[str, Any]) -> ExperimentResultRevisionOut:
    return ExperimentResultRevisionOut(
        result_id=row["result_id"],
        revision=row["revision"],
        space_id=row["space_id"],
        records_revision=row["records_revision"],
        operation_id=row["operation_id"],
        action=row["action"],
        status=row["status"],
        value_numeric=str(row["value_numeric"]),
        value_display=row["value_display"],
        unit=row["unit"],
        direction=row["direction"],
        information_type="user_result",
        verification_status=row["verification_status"],
        log_ref=row["log_ref"],
        source_type=row["source_type"],
        source_session_id=row["source_session_id"],
        source_message_id=row["source_message_id"],
        source_run_id=row["source_run_id"],
        reason=row["reason"],
        created_at=row["created_at"],
    )


def _row_to_draft(row: dict[str, Any]) -> ResearchDraftOut:
    return ResearchDraftOut(
        id=row["id"],
        space_id=row["space_id"],
        session_id=row["session_id"],
        run_id=row["run_id"],
        message_id=row["message_id"],
        draft_kind=row["draft_kind"],
        target_note_id=row["target_note_id"],
        expected_target_revision=row["expected_target_revision"],
        dependency_snapshot=[
            DependencySnapshotItem.model_validate(x)
            for x in (row["dependency_snapshot"] or [])
        ],
        candidate=DraftCandidatePayload.model_validate(row["candidate"]),
        status=row["status"],
        operation_id=row["operation_id"],
        receipt=row["receipt"],
        created_at=row["created_at"],
        resolved_at=row["resolved_at"],
    )


def _row_to_chat_run(row: dict[str, Any]) -> ChatRunOut:
    return ChatRunOut(
        id=row["id"],
        session_id=row["session_id"],
        space_id=row["space_id"],
        client_request_id=row["client_request_id"],
        execution_mode=row["execution_mode"],
        status=row["status"],
        execution_generation=row["execution_generation"],
        lease_expires_at=row["lease_expires_at"],
        user_message_id=row["user_message_id"],
        assistant_message_id=row["assistant_message_id"],
        accepted_records_revision=row["accepted_records_revision"],
        analysis_records_revision=row["analysis_records_revision"],
        input_scope=dict(row["input_scope"] or {}),
        route_snapshot=dict(row["route_snapshot"] or {}),
        usage=row["usage"],
        error_code=row["error_code"],
        error_message=row["error_message"],
        created_at=row["created_at"],
        completed_at=row["completed_at"],
        cancelled_at=row["cancelled_at"],
    )


class PostgresXixiRepository:
    """Production PostgreSQL 17 implementation of XixiRepository using psycopg 3."""

    def __init__(self, database_url: str, *, min_size: int = 1, max_size: int = 10) -> None:
        self._dsn = _normalize_dsn(database_url)
        self._pool: ConnectionPool[psycopg.Connection[dict[str, Any]]] = ConnectionPool(
            conninfo=self._dsn,
            min_size=min_size,
            max_size=max_size,
            kwargs={"row_factory": dict_row},
            open=True,
        )

    def close(self) -> None:
        self._pool.close()

    def check_health(self) -> tuple[bool, str]:
        try:
            with self._pool.connection() as conn, conn.cursor() as cur:
                cur.execute("SELECT version() AS ver")
                row = cur.fetchone()
                return True, str(row["ver"]) if row else "PostgreSQL"
        except Exception as exc:  # noqa: BLE001
            return False, str(exc)

    def wait_for_parse_notification(self, timeout_seconds: float = 2.0) -> None:
        """Listen on PostgreSQL NOTIFY channel `parse_job_enqueued` for low-latency wakeup."""
        try:
            with psycopg.connect(self._dsn, autocommit=True) as conn:
                conn.execute("LISTEN parse_job_enqueued")
                for _notify in conn.notifies(timeout=timeout_seconds, stop_after=1):
                    break
        except Exception:  # noqa: BLE001
            return

    def ensure_default_space(self, slug: str, name: str, goal: str) -> ResearchSpaceOut:
        with self._pool.connection() as conn, conn.transaction(), conn.cursor() as cur:
            cur.execute("SELECT * FROM research_space WHERE is_default = TRUE LIMIT 1")
            row = cur.fetchone()
            if row is None:
                space_id = uuid7()
                cur.execute(
                    """
                            INSERT INTO research_space (id, slug, name, goal, is_default)
                            VALUES (%s, %s, %s, %s, TRUE)
                            ON CONFLICT (slug) DO UPDATE SET is_default = TRUE
                            RETURNING *
                            """,
                    (space_id, slug, name, goal),
                )
                row = cur.fetchone()
                assert row is not None
            cur.execute(
                """
                        INSERT INTO workspace_view_state (space_id)
                        VALUES (%s)
                        ON CONFLICT (space_id) DO NOTHING
                        """,
                (row["id"],),
            )
            return _row_to_space(row)

    def _get_space_cur(self, cur: psycopg.Cursor[dict[str, Any]], space_id: UUID) -> ResearchSpaceOut:
        cur.execute("SELECT * FROM research_space WHERE id = %s", (space_id,))
        row = cur.fetchone()
        if row is None:
            raise RepositoryError(404, "SPACE_NOT_FOUND", f"Research space {space_id} not found")
        return _row_to_space(row)

    def _bump_records_revision(self, cur: psycopg.Cursor[dict[str, Any]], space_id: UUID) -> int:
        cur.execute(
            """
            UPDATE research_space
            SET records_revision = records_revision + 1, updated_at = now()
            WHERE id = %s
            RETURNING records_revision
            """,
            (space_id,),
        )
        row = cur.fetchone()
        if row is None:
            raise RepositoryError(404, "SPACE_NOT_FOUND", f"Research space {space_id} not found")
        return int(row["records_revision"])

    def get_space(self, space_id: UUID) -> ResearchSpaceOut:
        with self._pool.connection() as conn, conn.cursor() as cur:
            return self._get_space_cur(cur, space_id)

    def get_view_state(self, space_id: UUID) -> WorkspaceViewStateOut:
        with self._pool.connection() as conn, conn.transaction(), conn.cursor() as cur:
            self._get_space_cur(cur, space_id)
            cur.execute(
                """
                        INSERT INTO workspace_view_state (space_id)
                        VALUES (%s)
                        ON CONFLICT (space_id) DO NOTHING
                        """,
                (space_id,),
            )
            cur.execute(
                "SELECT * FROM workspace_view_state WHERE space_id = %s",
                (space_id,),
            )
            row = cur.fetchone()
            assert row is not None
            return _row_to_view_state(row)

    def put_view_state(
        self, space_id: UUID, payload: WorkspaceViewStateUpdate
    ) -> WorkspaceViewStateOut:
        with self._pool.connection() as conn, conn.transaction(), conn.cursor() as cur:
            self._get_space_cur(cur, space_id)
            cur.execute(
                """
                        INSERT INTO workspace_view_state (
                            space_id, active_center_tab, open_tabs, active_document_version_id,
                            active_pdf_page, active_pdf_scroll_ratio,
                            compare_baseline_run_id, compare_candidate_run_id, compare_diff_only,
                            active_session_id, selected_excerpt_ids, selected_run_ids,
                            layout_prefs, updated_at
                        )
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, now())
                        ON CONFLICT (space_id) DO UPDATE SET
                            active_center_tab = EXCLUDED.active_center_tab,
                            open_tabs = EXCLUDED.open_tabs,
                            active_document_version_id = EXCLUDED.active_document_version_id,
                            active_pdf_page = EXCLUDED.active_pdf_page,
                            active_pdf_scroll_ratio = EXCLUDED.active_pdf_scroll_ratio,
                            compare_baseline_run_id = EXCLUDED.compare_baseline_run_id,
                            compare_candidate_run_id = EXCLUDED.compare_candidate_run_id,
                            compare_diff_only = EXCLUDED.compare_diff_only,
                            active_session_id = EXCLUDED.active_session_id,
                            selected_excerpt_ids = EXCLUDED.selected_excerpt_ids,
                            selected_run_ids = EXCLUDED.selected_run_ids,
                            layout_prefs = EXCLUDED.layout_prefs,
                            updated_at = now()
                        RETURNING *
                        """,
                (
                    space_id,
                    payload.active_center_tab,
                    Jsonb(payload.open_tabs),
                    payload.active_document_version_id,
                    payload.active_pdf_page,
                    payload.active_pdf_scroll_ratio,
                    payload.compare_baseline_run_id,
                    payload.compare_candidate_run_id,
                    payload.compare_diff_only,
                    payload.active_session_id,
                    Jsonb([str(x) for x in payload.selected_excerpt_ids]),
                    Jsonb([str(x) for x in payload.selected_run_ids]),
                    Jsonb(payload.layout_prefs.model_dump()),
                ),
            )
            row = cur.fetchone()
            assert row is not None
            return _row_to_view_state(row)

    # --- Documents & Parsing ---

    def import_document(
        self,
        *,
        space_id: UUID,
        title: str,
        original_filename: str,
        sha256: str,
        blob_relpath: str,
        byte_size: int,
        parser_id: str,
        authors: list[str] | None = None,
    ) -> DocumentImportResponse:
        with self._pool.connection() as conn, conn.transaction(), conn.cursor() as cur:
            self._get_space_cur(cur, space_id)
            cur.execute(
                """
                        SELECT d.*, dv.id AS ver_id
                        FROM document d
                        JOIN document_version dv ON dv.id = d.current_version_id
                        WHERE d.space_id = %s AND d.status = 'active' AND dv.sha256 = %s
                        LIMIT 1
                        """,
                (space_id, sha256),
            )
            existing = cur.fetchone()
            if existing is not None:
                cur.execute(
                    "SELECT * FROM document_version WHERE id = %s",
                    (existing["ver_id"],),
                )
                ver_row = cur.fetchone()
                assert ver_row is not None
                cur.execute(
                    """
                            SELECT * FROM parse_job
                            WHERE document_version_id = %s
                            ORDER BY created_at DESC LIMIT 1
                            """,
                    (ver_row["id"],),
                )
                job_row = cur.fetchone()
                if job_row is None:
                    job_id = uuid7()
                    cur.execute(
                        """
                                INSERT INTO parse_job (id, document_version_id, parser_id, stage, status)
                                VALUES (%s, %s, %s, 'queued', 'queued')
                                RETURNING *
                                """,
                        (job_id, ver_row["id"], parser_id),
                    )
                    job_row = cur.fetchone()
                    assert job_row is not None
                ver_out = _row_to_doc_version(ver_row)
                job_out = _row_to_parse_job(job_row)
                doc_out = DocumentOut(
                    id=existing["id"],
                    space_id=existing["space_id"],
                    title=existing["title"],
                    authors=list(existing["authors"] or []),
                    status=existing["status"],
                    current_version_id=existing["current_version_id"],
                    current_version=ver_out,
                    latest_parse_job=job_out,
                    created_at=existing["created_at"],
                    updated_at=existing["updated_at"],
                    deleted_at=existing["deleted_at"],
                )
                return DocumentImportResponse(
                    document=doc_out,
                    version=ver_out,
                    parse_job=job_out,
                    deduplicated=True,
                )

            doc_id = uuid7()
            ver_id = uuid7()
            job_id = uuid7()
            cur.execute(
                """
                        INSERT INTO document (id, space_id, title, authors, status, current_version_id)
                        VALUES (%s, %s, %s, %s, 'active', %s)
                        RETURNING *
                        """,
                (doc_id, space_id, title, Jsonb(authors or []), ver_id),
            )
            doc_row = cur.fetchone()
            assert doc_row is not None

            cur.execute(
                """
                        INSERT INTO document_version (
                            id, document_id, version_number, original_filename,
                            sha256, blob_relpath, byte_size, parse_status, parser_name
                        )
                        VALUES (%s, %s, 1, %s, %s, %s, %s, 'pending', %s)
                        RETURNING *
                        """,
                (
                    ver_id,
                    doc_id,
                    original_filename,
                    sha256,
                    blob_relpath,
                    byte_size,
                    parser_id,
                ),
            )
            ver_row = cur.fetchone()
            assert ver_row is not None

            cur.execute(
                """
                        INSERT INTO parse_job (id, document_version_id, parser_id, stage, status)
                        VALUES (%s, %s, %s, 'queued', 'queued')
                        RETURNING *
                        """,
                (job_id, ver_id, parser_id),
            )
            job_row = cur.fetchone()
            assert job_row is not None

            cur.execute("SELECT pg_notify('parse_job_enqueued', %s)", (str(job_id),))

            ver_out = _row_to_doc_version(ver_row)
            job_out = _row_to_parse_job(job_row)
            doc_out = DocumentOut(
                id=doc_row["id"],
                space_id=doc_row["space_id"],
                title=doc_row["title"],
                authors=list(doc_row["authors"] or []),
                status=doc_row["status"],
                current_version_id=doc_row["current_version_id"],
                current_version=ver_out,
                latest_parse_job=job_out,
                created_at=doc_row["created_at"],
                updated_at=doc_row["updated_at"],
                deleted_at=doc_row["deleted_at"],
            )
            return DocumentImportResponse(
                document=doc_out,
                version=ver_out,
                parse_job=job_out,
                deduplicated=False,
            )

    def list_documents(
        self, space_id: UUID, *, include_deleted: bool = False
    ) -> list[DocumentOut]:
        with self._pool.connection() as conn, conn.cursor() as cur:
            self._get_space_cur(cur, space_id)
            if include_deleted:
                cur.execute(
                    "SELECT * FROM document d WHERE d.space_id = %s ORDER BY d.created_at DESC",
                    (space_id,),
                )
            else:
                cur.execute(
                    "SELECT * FROM document d WHERE d.space_id = %s AND d.status = 'active' ORDER BY d.created_at DESC",
                    (space_id,),
                )
            docs = cur.fetchall()
            out: list[DocumentOut] = []
            for d in docs:
                ver_out: DocumentVersionOut | None = None
                job_out: ParseJobOut | None = None
                if d["current_version_id"] is not None:
                    cur.execute(
                        "SELECT * FROM document_version WHERE id = %s",
                        (d["current_version_id"],),
                    )
                    vrow = cur.fetchone()
                    if vrow is not None:
                        ver_out = _row_to_doc_version(vrow)
                        cur.execute(
                            """
                            SELECT * FROM parse_job
                            WHERE document_version_id = %s
                            ORDER BY created_at DESC LIMIT 1
                            """,
                            (vrow["id"],),
                        )
                        jrow = cur.fetchone()
                        if jrow is not None:
                            job_out = _row_to_parse_job(jrow)
                out.append(
                    DocumentOut(
                        id=d["id"],
                        space_id=d["space_id"],
                        title=d["title"],
                        authors=list(d["authors"] or []),
                        status=d["status"],
                        current_version_id=d["current_version_id"],
                        current_version=ver_out,
                        latest_parse_job=job_out,
                        created_at=d["created_at"],
                        updated_at=d["updated_at"],
                        deleted_at=d["deleted_at"],
                    )
                )
            return out

    def get_document_version(self, version_id: UUID) -> DocumentVersionOut:
        with self._pool.connection() as conn, conn.cursor() as cur:
            cur.execute("SELECT * FROM document_version WHERE id = %s", (version_id,))
            row = cur.fetchone()
            if row is None:
                raise RepositoryError(404, "DOCUMENT_VERSION_NOT_FOUND", f"Version {version_id} not found")
            return _row_to_doc_version(row)

    def get_document_outline(self, version_id: UUID) -> DocumentOutlineResponse:
        with self._pool.connection() as conn, conn.cursor() as cur:
            cur.execute("SELECT * FROM document_version WHERE id = %s", (version_id,))
            ver = cur.fetchone()
            if ver is None:
                raise RepositoryError(404, "DOCUMENT_VERSION_NOT_FOUND", f"Version {version_id} not found")
            cur.execute(
                """
                SELECT * FROM document_section
                WHERE document_version_id = %s
                ORDER BY order_index ASC
                """,
                (version_id,),
            )
            sections = [
                DocumentSectionOut(
                    id=r["id"],
                    document_version_id=r["document_version_id"],
                    parent_id=r["parent_id"],
                    level=r["level"],
                    order_index=r["order_index"],
                    title=r["title"],
                    page_start=r["page_start"],
                    page_end=r["page_end"],
                )
                for r in cur.fetchall()
            ]
            cur.execute(
                """
                SELECT * FROM document_block
                WHERE document_version_id = %s AND block_type IN ('table', 'figure')
                ORDER BY order_index ASC
                """,
                (version_id,),
            )
            fig_tables = [_row_to_block(r) for r in cur.fetchall()]
            quality = dict(ver["parse_quality"] or {})
            warnings = [str(w) for w in (quality.get("warnings") or [])]
            return DocumentOutlineResponse(
                document_version_id=version_id,
                parse_status=ver["parse_status"],
                parser_name=ver["parser_name"],
                fallback_to_pages=ver["fallback_to_pages"],
                page_count=ver["page_count"],
                warnings=warnings,
                sections=sections,
                figures_and_tables=fig_tables,
            )

    def get_document_blocks(
        self,
        version_id: UUID,
        *,
        section_id: UUID | None = None,
        page: int | None = None,
        around_block_id: UUID | None = None,
        radius: int = 2,
    ) -> DocumentBlocksResponse:
        with self._pool.connection() as conn, conn.cursor() as cur:
            cur.execute("SELECT 1 FROM document_version WHERE id = %s", (version_id,))
            if cur.fetchone() is None:
                raise RepositoryError(404, "DOCUMENT_VERSION_NOT_FOUND", f"Version {version_id} not found")

            if around_block_id is not None:
                cur.execute(
                    """
                    SELECT order_index FROM document_block
                    WHERE id = %s AND document_version_id = %s
                    """,
                    (around_block_id, version_id),
                )
                pivot = cur.fetchone()
                if pivot is None:
                    raise RepositoryError(404, "BLOCK_NOT_FOUND", f"Block {around_block_id} not found")
                idx = int(pivot["order_index"])
                cur.execute(
                    """
                    SELECT * FROM document_block
                    WHERE document_version_id = %s
                      AND order_index BETWEEN %s AND %s
                    ORDER BY order_index ASC
                    """,
                    (version_id, max(0, idx - radius), idx + radius),
                )
            elif section_id is not None:
                cur.execute(
                    """
                    SELECT * FROM document_block
                    WHERE document_version_id = %s AND section_id = %s
                    ORDER BY order_index ASC
                    """,
                    (version_id, section_id),
                )
            elif page is not None:
                cur.execute(
                    """
                    SELECT * FROM document_block
                    WHERE document_version_id = %s AND page_start <= %s AND page_end >= %s
                    ORDER BY order_index ASC
                    """,
                    (version_id, page, page),
                )
            else:
                cur.execute(
                    """
                    SELECT * FROM document_block
                    WHERE document_version_id = %s
                    ORDER BY order_index ASC
                    """,
                    (version_id,),
                )
            return DocumentBlocksResponse(
                document_version_id=version_id,
                blocks=[_row_to_block(r) for r in cur.fetchall()],
            )

    def get_blocks_by_ids(self, block_ids: list[UUID]) -> list[DocumentBlockOut]:
        if not block_ids:
            return []
        with self._pool.connection() as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT * FROM document_block WHERE id = ANY(%s) ORDER BY order_index ASC",
                (block_ids,),
            )
            return [_row_to_block(r) for r in cur.fetchall()]

    def search_blocks(
        self, space_id: UUID, req: SearchBlocksRequest
    ) -> SearchBlocksResponse:
        q = normalize_pdf_text(req.query)
        with self._pool.connection() as conn, conn.cursor() as cur:
            self._get_space_cur(cur, space_id)
            if req.document_version_ids:
                cur.execute(
                    """
                    SELECT
                        b.*,
                        d.id AS doc_id,
                        d.title AS doc_title,
                        (
                            COALESCE(ts_rank(b.search_tsv, websearch_to_tsquery('simple', %s)), 0.0) * 2.0
                            + COALESCE(similarity(b.content_plain, %s), 0.0)
                        ) AS rank_score
                    FROM document_block b
                    JOIN document_version dv ON dv.id = b.document_version_id
                    JOIN document d ON d.id = dv.document_id
                    WHERE d.space_id = %s
                      AND d.status = 'active'
                      AND dv.id = ANY(%s)
                      AND (
                          b.search_tsv @@ websearch_to_tsquery('simple', %s)
                          OR b.content_plain ILIKE %s
                      )
                    ORDER BY rank_score DESC, b.page_start ASC, b.order_index ASC
                    LIMIT %s
                    """,
                    (q, q, space_id, req.document_version_ids, q, f"%{q}%", req.limit),
                )
            else:
                cur.execute(
                    """
                    SELECT
                        b.*,
                        d.id AS doc_id,
                        d.title AS doc_title,
                        (
                            COALESCE(ts_rank(b.search_tsv, websearch_to_tsquery('simple', %s)), 0.0) * 2.0
                            + COALESCE(similarity(b.content_plain, %s), 0.0)
                        ) AS rank_score
                    FROM document_block b
                    JOIN document_version dv ON dv.id = b.document_version_id
                    JOIN document d ON d.id = dv.document_id
                    WHERE d.space_id = %s
                      AND d.status = 'active'
                      AND (
                          b.search_tsv @@ websearch_to_tsquery('simple', %s)
                          OR b.content_plain ILIKE %s
                      )
                    ORDER BY rank_score DESC, b.page_start ASC, b.order_index ASC
                    LIMIT %s
                    """,
                    (q, q, space_id, q, f"%{q}%", req.limit),
                )
            hits: list[SearchBlockHit] = []
            for row in cur.fetchall():
                blk = _row_to_block(row)
                snippet = blk.content_plain[:240]
                hits.append(
                    SearchBlockHit(
                        block=blk,
                        document_id=row["doc_id"],
                        document_title=row["doc_title"],
                        score=float(row["rank_score"] or 0.0),
                        matched_snippet=snippet,
                    )
                )
            return SearchBlocksResponse(
                mode="pg_lexical_only",
                query=req.query,
                hits=hits,
            )

    def create_excerpt(self, space_id: UUID, req: PaperExcerptCreate) -> PaperExcerptOut:
        with self._pool.connection() as conn, conn.transaction(), conn.cursor() as cur:
            self._get_space_cur(cur, space_id)
            cur.execute(
                """
                        SELECT dv.id FROM document_version dv
                        JOIN document d ON d.id = dv.document_id
                        WHERE dv.id = %s AND d.space_id = %s
                        """,
                (req.document_version_id, space_id),
            )
            if cur.fetchone() is None:
                raise RepositoryError(
                    404,
                    "DOCUMENT_VERSION_NOT_FOUND",
                    "Document version does not belong to this space",
                )
            excerpt_id = uuid7()
            norm_quote = normalize_pdf_text(req.quote_text)
            cur.execute(
                """
                        INSERT INTO paper_excerpt (
                            id, space_id, document_version_id, block_id,
                            page_number, rects, quote_text, normalized_quote, note
                        )
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                        RETURNING *
                        """,
                (
                    excerpt_id,
                    space_id,
                    req.document_version_id,
                    req.block_id,
                    req.page_number,
                    Jsonb([r.model_dump() for r in req.rects]),
                    req.quote_text,
                    norm_quote,
                    req.note,
                ),
            )
            row = cur.fetchone()
            assert row is not None
            return _row_to_excerpt(row)

    def list_excerpts(
        self, space_id: UUID, *, document_version_id: UUID | None = None
    ) -> list[PaperExcerptOut]:
        with self._pool.connection() as conn, conn.cursor() as cur:
            self._get_space_cur(cur, space_id)
            if document_version_id is not None:
                cur.execute(
                    """
                    SELECT * FROM paper_excerpt
                    WHERE space_id = %s AND document_version_id = %s
                    ORDER BY created_at DESC
                    """,
                    (space_id, document_version_id),
                )
            else:
                cur.execute(
                    "SELECT * FROM paper_excerpt WHERE space_id = %s ORDER BY created_at DESC",
                    (space_id,),
                )
            return [_row_to_excerpt(r) for r in cur.fetchall()]

    def enqueue_reparse(self, version_id: UUID, parser_id: str) -> ParseJobOut:
        with self._pool.connection() as conn, conn.transaction(), conn.cursor() as cur:
            cur.execute("SELECT id FROM document_version WHERE id = %s", (version_id,))
            if cur.fetchone() is None:
                raise RepositoryError(404, "DOCUMENT_VERSION_NOT_FOUND", f"Version {version_id} not found")
            cur.execute(
                """
                        UPDATE document_version
                        SET parse_status = 'pending', parse_error = NULL
                        WHERE id = %s
                        """,
                (version_id,),
            )
            job_id = uuid7()
            cur.execute(
                """
                        INSERT INTO parse_job (id, document_version_id, parser_id, stage, status)
                        VALUES (%s, %s, %s, 'queued', 'queued')
                        RETURNING *
                        """,
                (job_id, version_id, parser_id),
            )
            row = cur.fetchone()
            assert row is not None
            cur.execute("SELECT pg_notify('parse_job_enqueued', %s)", (str(job_id),))
            return _row_to_parse_job(row)

    def soft_delete_document(self, document_id: UUID) -> SoftDeleteDocumentResponse:
        with self._pool.connection() as conn, conn.transaction(), conn.cursor() as cur:
            cur.execute(
                """
                        UPDATE document
                        SET status = 'deleted', deleted_at = COALESCE(deleted_at, now()), updated_at = now()
                        WHERE id = %s
                        RETURNING id, status, deleted_at
                        """,
                (document_id,),
            )
            row = cur.fetchone()
            if row is None:
                raise RepositoryError(404, "DOCUMENT_NOT_FOUND", f"Document {document_id} not found")
            return SoftDeleteDocumentResponse(
                document_id=row["id"],
                status=row["status"],
                deleted_at=row["deleted_at"],
                blobs_preserved=True,
            )

    def claim_next_parse_job(self, lease_seconds: int) -> ClaimedParseJob | None:
        with self._pool.connection() as conn:
            with conn.transaction():
                with conn.cursor() as cur:
                    # Reclaim expired running jobs.
                    cur.execute(
                        """
                        UPDATE parse_job
                        SET status = CASE WHEN attempts < max_attempts THEN 'queued' ELSE 'failed' END,
                            error_code = CASE WHEN attempts < max_attempts THEN error_code ELSE 'PARSE_LEASE_EXPIRED' END,
                            error_message = CASE WHEN attempts < max_attempts THEN error_message ELSE 'worker lease expired' END,
                            finished_at = CASE WHEN attempts < max_attempts THEN NULL ELSE now() END
                        WHERE status = 'running' AND lease_expires_at < now()
                        """
                    )
                    cur.execute(
                        """
                        SELECT pj.id, pj.document_version_id, pj.parser_id, pj.attempts, pj.max_attempts,
                               dv.blob_relpath, dv.sha256
                        FROM parse_job pj
                        JOIN document_version dv ON dv.id = pj.document_version_id
                        WHERE pj.status = 'queued'
                        ORDER BY pj.created_at ASC
                        FOR UPDATE OF pj SKIP LOCKED
                        LIMIT 1
                        """
                    )
                    row = cur.fetchone()
                    if row is None:
                        return None
                    lease_until = datetime.now(UTC) + timedelta(seconds=lease_seconds)
                    cur.execute(
                        """
                        UPDATE parse_job
                        SET status = 'running',
                            stage = 'parsing',
                            attempts = attempts + 1,
                            lease_expires_at = %s,
                            started_at = COALESCE(started_at, now())
                        WHERE id = %s
                        """,
                        (lease_until, row["id"]),
                    )
                    cur.execute(
                        "UPDATE document_version SET parse_status = 'parsing', parse_error = NULL WHERE id = %s",
                        (row["document_version_id"],),
                    )
                    return ClaimedParseJob(
                        job_id=row["id"],
                        document_version_id=row["document_version_id"],
                        parser_id=row["parser_id"],
                        blob_relpath=row["blob_relpath"],
                        sha256=row["sha256"],
                        attempts=int(row["attempts"]) + 1,
                        max_attempts=int(row["max_attempts"]),
                    )

    def complete_parse_job(self, job_id: UUID, result: ParseResultPayload) -> None:
        with self._pool.connection() as conn, conn.transaction(), conn.cursor() as cur:
            cur.execute("SELECT document_version_id FROM parse_job WHERE id = %s FOR UPDATE", (job_id,))
            row = cur.fetchone()
            if row is None:
                return
            ver_id = row["document_version_id"]

            # Rebuild section/block tree atomically for this version.
            cur.execute("DELETE FROM document_block WHERE document_version_id = %s", (ver_id,))
            cur.execute("DELETE FROM document_section WHERE document_version_id = %s", (ver_id,))

            section_id_map: dict[int, UUID] = {}
            for sec in result.sections:
                sec_id = uuid7()
                section_id_map[sec.order_index] = sec_id
                parent_id = (
                    section_id_map.get(sec.parent_order_index)
                    if sec.parent_order_index is not None
                    else None
                )
                cur.execute(
                    """
                            INSERT INTO document_section (
                                id, document_version_id, parent_id, level,
                                order_index, title, page_start, page_end
                            )
                            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                            """,
                    (
                        sec_id,
                        ver_id,
                        parent_id,
                        sec.level,
                        sec.order_index,
                        sec.title,
                        sec.page_start,
                        sec.page_end,
                    ),
                )

            for blk in result.blocks:
                blk_id = uuid7()
                sec_id = (
                    section_id_map.get(blk.section_order_index)
                    if blk.section_order_index is not None
                    else None
                )
                cur.execute(
                    """
                            INSERT INTO document_block (
                                id, document_version_id, section_id, order_index,
                                block_type, label, content_md, content_plain,
                                table_html, page_start, page_end, bboxes, token_estimate
                            )
                            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                            """,
                    (
                        blk_id,
                        ver_id,
                        sec_id,
                        blk.order_index,
                        blk.block_type,
                        blk.label,
                        blk.content_md,
                        blk.content_plain,
                        blk.table_html,
                        blk.page_start,
                        blk.page_end,
                        Jsonb(blk.bboxes) if blk.bboxes is not None else None,
                        blk.token_estimate,
                    ),
                )

            cur.execute(
                """
                        UPDATE document_version
                        SET parse_status = %s,
                            parser_name = %s,
                            parser_version = %s,
                            fallback_to_pages = %s,
                            page_count = %s,
                            parse_quality = %s,
                            parse_error = %s
                        WHERE id = %s
                        """,
                (
                    result.parse_status,
                    result.parser_name,
                    result.parser_version,
                    result.fallback_to_pages,
                    result.page_count,
                    Jsonb(result.parse_quality),
                    result.parse_error,
                    ver_id,
                ),
            )
            cur.execute(
                """
                        UPDATE parse_job
                        SET status = 'succeeded',
                            stage = 'completed',
                            progress_current = %s,
                            progress_total = %s,
                            finished_at = now()
                        WHERE id = %s
                        """,
                (result.page_count or 1, result.page_count or 1, job_id),
            )

    def fail_parse_job(
        self, job_id: UUID, *, error_code: str, error_message: str
    ) -> None:
        with self._pool.connection() as conn, conn.transaction(), conn.cursor() as cur:
            cur.execute("SELECT document_version_id FROM parse_job WHERE id = %s FOR UPDATE", (job_id,))
            row = cur.fetchone()
            if row is None:
                return
            cur.execute(
                """
                        UPDATE parse_job
                        SET status = 'failed', stage = 'failed',
                            error_code = %s, error_message = %s, finished_at = now()
                        WHERE id = %s
                        """,
                (error_code, error_message, job_id),
            )
            cur.execute(
                """
                        UPDATE document_version
                        SET parse_status = 'failed', parse_error = %s
                        WHERE id = %s
                        """,
                (error_message, row["document_version_id"]),
            )

    # --- Experiments, Runs, Revisions & Comparison ---

    def _load_results_for_runs(
        self, cur: psycopg.Cursor[dict[str, Any]], run_ids: list[UUID]
    ) -> dict[UUID, list[ExperimentResultOut]]:
        if not run_ids:
            return {}
        cur.execute(
            """
            SELECT er.*, rev.revision, rev.records_revision, rev.operation_id,
                   rev.action, rev.status, rev.value_numeric, rev.value_display,
                   rev.unit, rev.direction, rev.information_type, rev.verification_status,
                   rev.log_ref, rev.source_type, rev.source_session_id, rev.source_message_id,
                   rev.source_run_id, rev.reason, rev.created_at AS rev_created_at
            FROM experiment_result er
            JOIN experiment_result_revision rev
              ON rev.result_id = er.id AND rev.revision = er.current_revision
            WHERE er.experiment_run_id = ANY(%s)
            ORDER BY er.metric_name ASC, er.protocol_key ASC
            """,
            (run_ids,),
        )
        grouped: dict[UUID, list[ExperimentResultOut]] = {rid: [] for rid in run_ids}
        for row in cur.fetchall():
            rev_out = ExperimentResultRevisionOut(
                result_id=row["id"],
                revision=row["revision"],
                space_id=row["space_id"],
                records_revision=row["records_revision"],
                operation_id=row["operation_id"],
                action=row["action"],
                status=row["status"],
                value_numeric=str(row["value_numeric"]),
                value_display=row["value_display"],
                unit=row["unit"],
                direction=row["direction"],
                information_type="user_result",
                verification_status=row["verification_status"],
                log_ref=row["log_ref"],
                source_type=row["source_type"],
                source_session_id=row["source_session_id"],
                source_message_id=row["source_message_id"],
                source_run_id=row["source_run_id"],
                reason=row["reason"],
                created_at=row["rev_created_at"],
            )
            grouped[row["experiment_run_id"]].append(
                ExperimentResultOut(
                    id=row["id"],
                    experiment_run_id=row["experiment_run_id"],
                    space_id=row["space_id"],
                    metric_name=row["metric_name"],
                    protocol_key=row["protocol_key"],
                    current_revision=row["current_revision"],
                    created_at=row["created_at"],
                    latest=rev_out,
                )
            )
        return grouped

    def _hydrate_runs(
        self, cur: psycopg.Cursor[dict[str, Any]], run_rows: list[dict[str, Any]]
    ) -> list[ExperimentRunOut]:
        if not run_rows:
            return []
        run_ids = [r["id"] for r in run_rows]
        results_map = self._load_results_for_runs(cur, run_ids)
        out: list[ExperimentRunOut] = []
        for r in run_rows:
            out.append(
                ExperimentRunOut(
                    id=r["id"],
                    experiment_id=r["experiment_id"],
                    experiment_code=r["experiment_code"],
                    experiment_name=r["experiment_name"],
                    space_id=r["space_id"],
                    run_number=r["run_number"],
                    label=r["label"],
                    run_status=r["run_status"],
                    dataset_name=r["dataset_name"],
                    eval_split=r["eval_split"],
                    eval_protocol=r["eval_protocol"],
                    model_backbone=r["model_backbone"],
                    code_version=r["code_version"],
                    seed=r["seed"],
                    train_config=dict(r["train_config"] or {}),
                    log_ref=r["log_ref"],
                    notes=r["notes"],
                    missing_conditions=compute_missing_conditions(
                        dataset_name=r["dataset_name"],
                        eval_split=r["eval_split"],
                        eval_protocol=r["eval_protocol"],
                        model_backbone=r["model_backbone"],
                        seed=r["seed"],
                    ),
                    results=results_map.get(r["id"], []),
                    created_at=r["created_at"],
                    updated_at=r["updated_at"],
                )
            )
        return out

    def create_experiment(self, space_id: UUID, req: ExperimentCreate) -> ExperimentOut:
        with self._pool.connection() as conn, conn.transaction(), conn.cursor() as cur:
            self._get_space_cur(cur, space_id)
            exp_id = uuid7()
            try:
                cur.execute(
                    """
                            INSERT INTO experiment (
                                id, space_id, code, name, purpose,
                                linked_version_id, changed_variables, controlled_conditions
                            )
                            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                            RETURNING *
                            """,
                    (
                        exp_id,
                        space_id,
                        req.code,
                        req.name,
                        req.purpose,
                        req.linked_version_id,
                        Jsonb(req.changed_variables),
                        Jsonb(req.controlled_conditions),
                    ),
                )
            except psycopg.errors.UniqueViolation as exc:
                raise RepositoryError(
                    409,
                    "EXPERIMENT_CODE_EXISTS",
                    f"Experiment code {req.code} already exists in this space",
                ) from exc
            row = cur.fetchone()
            assert row is not None
            return ExperimentOut(
                id=row["id"],
                space_id=row["space_id"],
                code=row["code"],
                name=row["name"],
                purpose=row["purpose"],
                linked_version_id=row["linked_version_id"],
                changed_variables=dict(row["changed_variables"] or {}),
                controlled_conditions=dict(row["controlled_conditions"] or {}),
                status=row["status"],
                runs=[],
                created_at=row["created_at"],
                updated_at=row["updated_at"],
            )

    def list_experiments(self, space_id: UUID) -> list[ExperimentOut]:
        with self._pool.connection() as conn, conn.cursor() as cur:
            self._get_space_cur(cur, space_id)
            cur.execute(
                "SELECT * FROM experiment WHERE space_id = %s ORDER BY code ASC, created_at ASC",
                (space_id,),
            )
            exps = cur.fetchall()
            cur.execute(
                """
                SELECT r.*, e.code AS experiment_code, e.name AS experiment_name
                FROM experiment_run r
                JOIN experiment e ON e.id = r.experiment_id
                WHERE r.space_id = %s
                ORDER BY r.experiment_id, r.run_number ASC
                """,
                (space_id,),
            )
            hydrated_runs = self._hydrate_runs(cur, cur.fetchall())
            runs_by_exp: dict[UUID, list[ExperimentRunOut]] = {}
            for run in hydrated_runs:
                runs_by_exp.setdefault(run.experiment_id, []).append(run)

            return [
                ExperimentOut(
                    id=e["id"],
                    space_id=e["space_id"],
                    code=e["code"],
                    name=e["name"],
                    purpose=e["purpose"],
                    linked_version_id=e["linked_version_id"],
                    changed_variables=dict(e["changed_variables"] or {}),
                    controlled_conditions=dict(e["controlled_conditions"] or {}),
                    status=e["status"],
                    runs=runs_by_exp.get(e["id"], []),
                    created_at=e["created_at"],
                    updated_at=e["updated_at"],
                )
                for e in exps
            ]

    def create_experiment_run(
        self, experiment_id: UUID, req: ExperimentRunCreate
    ) -> ExperimentRunOut:
        with self._pool.connection() as conn, conn.transaction(), conn.cursor() as cur:
            cur.execute(
                "SELECT id, space_id, code, name FROM experiment WHERE id = %s FOR UPDATE",
                (experiment_id,),
            )
            exp = cur.fetchone()
            if exp is None:
                raise RepositoryError(404, "EXPERIMENT_NOT_FOUND", f"Experiment {experiment_id} not found")
            cur.execute(
                "SELECT COALESCE(MAX(run_number), 0) + 1 AS next_num FROM experiment_run WHERE experiment_id = %s",
                (experiment_id,),
            )
            next_row = cur.fetchone()
            assert next_row is not None
            run_number = int(next_row["next_num"])
            run_id = uuid7()
            cur.execute(
                """
                        INSERT INTO experiment_run (
                            id, experiment_id, space_id, run_number, label, run_status,
                            dataset_name, eval_split, eval_protocol, model_backbone,
                            code_version, seed, train_config, log_ref, notes
                        )
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                        RETURNING *
                        """,
                (
                    run_id,
                    experiment_id,
                    exp["space_id"],
                    run_number,
                    req.label,
                    req.run_status,
                    req.dataset_name,
                    req.eval_split,
                    req.eval_protocol,
                    req.model_backbone,
                    req.code_version,
                    req.seed,
                    Jsonb(req.train_config),
                    req.log_ref,
                    req.notes,
                ),
            )
            row = cur.fetchone()
            assert row is not None
            row["experiment_code"] = exp["code"]
            row["experiment_name"] = exp["name"]
            return self._hydrate_runs(cur, [row])[0]

    def patch_experiment_run(self, run_id: UUID, req: ExperimentRunPatch) -> ExperimentRunOut:
        updates = req.model_dump(exclude_unset=True)
        with self._pool.connection() as conn, conn.transaction(), conn.cursor() as cur:
            cur.execute(
                """
                        SELECT r.*, e.code AS experiment_code, e.name AS experiment_name
                        FROM experiment_run r
                        JOIN experiment e ON e.id = r.experiment_id
                        WHERE r.id = %s FOR UPDATE OF r
                        """,
                (run_id,),
            )
            row = cur.fetchone()
            if row is None:
                raise RepositoryError(404, "RUN_NOT_FOUND", f"Experiment run {run_id} not found")
            if updates:
                assignments: list[sql.Composable] = []
                values: list[Any] = []
                for col, val in updates.items():
                    assignments.append(sql.SQL("{} = %s").format(sql.Identifier(col)))
                    values.append(Jsonb(val) if col == "train_config" else val)
                assignments.append(sql.SQL("updated_at = now()"))
                values.append(run_id)
                query = sql.SQL(
                    "UPDATE experiment_run SET {} WHERE id = %s RETURNING *"
                ).format(sql.SQL(", ").join(assignments))
                cur.execute(query, tuple(values))
                updated = cur.fetchone()
                assert updated is not None
                updated["experiment_code"] = row["experiment_code"]
                updated["experiment_name"] = row["experiment_name"]
                row = updated
            return self._hydrate_runs(cur, [row])[0]

    def get_experiment_run(self, run_id: UUID) -> ExperimentRunOut:
        with self._pool.connection() as conn, conn.cursor() as cur:
            cur.execute(
                """
                SELECT r.*, e.code AS experiment_code, e.name AS experiment_name
                FROM experiment_run r
                JOIN experiment e ON e.id = r.experiment_id
                WHERE r.id = %s
                """,
                (run_id,),
            )
            row = cur.fetchone()
            if row is None:
                raise RepositoryError(404, "RUN_NOT_FOUND", f"Experiment run {run_id} not found")
            return self._hydrate_runs(cur, [row])[0]

    def _find_affected_notes_pg(
        self, cur: psycopg.Cursor[dict[str, Any]], result_id: UUID
    ) -> list[AffectedNoteSummary]:
        """Use PostgreSQL 17 WITH RECURSIVE to find all active notes transitively depending on a result."""
        cur.execute(
            """
            WITH RECURSIVE impacted(note_id, title, kind, current_revision, path) AS (
                SELECT rn.id, rnr.title, rn.kind, rn.current_revision, ARRAY[rnr.title]
                FROM research_dependency_link rdl
                JOIN research_note rn ON rn.id = rdl.note_id
                JOIN research_note_revision rnr
                  ON rnr.note_id = rn.id AND rnr.revision = rn.current_revision
                WHERE rdl.note_revision = rn.current_revision
                  AND rdl.relation = 'depends_on'
                  AND rdl.target_kind = 'experiment_result'
                  AND rdl.target_id = %s
                  AND rnr.status = 'active'
                UNION
                SELECT rn2.id, rnr2.title, rn2.kind, rn2.current_revision, ARRAY[rnr2.title] || imp.path
                FROM research_dependency_link rdl2
                JOIN impacted imp ON rdl2.target_kind = 'research_note' AND rdl2.target_id = imp.note_id
                JOIN research_note rn2 ON rn2.id = rdl2.note_id
                JOIN research_note_revision rnr2
                  ON rnr2.note_id = rn2.id AND rnr2.revision = rn2.current_revision
                WHERE rdl2.note_revision = rn2.current_revision
                  AND rdl2.relation = 'depends_on'
                  AND rnr2.status = 'active'
                  AND NOT (rnr2.title = ANY(imp.path))
            )
            SELECT DISTINCT ON (note_id) note_id, title, kind, current_revision, path
            FROM impacted
            """,
            (result_id,),
        )
        return [
            AffectedNoteSummary(
                note_id=r["note_id"],
                title=r["title"],
                kind=r["kind"],
                current_revision=r["current_revision"],
                path=list(r["path"] or []),
            )
            for r in cur.fetchall()
        ]

    def upsert_experiment_result(
        self, run_id: UUID, req: ExperimentResultUpsertRequest
    ) -> ResultMutationResponse:
        req_hash = canonical_request_hash(req.model_dump(mode="json"))
        with self._pool.connection() as conn, conn.transaction(), conn.cursor() as cur:
            cur.execute("SELECT id, space_id FROM experiment_run WHERE id = %s", (run_id,))
            run_row = cur.fetchone()
            if run_row is None:
                raise RepositoryError(404, "RUN_NOT_FOUND", f"Experiment run {run_id} not found")
            space_id: UUID = run_row["space_id"]

            # Idempotency check on (space_id, operation_id)
            cur.execute(
                """
                        SELECT * FROM experiment_result_revision
                        WHERE space_id = %s AND operation_id = %s
                        """,
                (space_id, req.operation_id),
            )
            existing_op = cur.fetchone()
            if existing_op is not None:
                if existing_op["request_hash"] != req_hash:
                    raise RepositoryError(
                        409,
                        "IDEMPOTENCY_CONFLICT",
                        "operation_id already used with different request payload",
                    )
                cur.execute(
                    "SELECT * FROM experiment_result WHERE id = %s",
                    (existing_op["result_id"],),
                )
                res_row = cur.fetchone()
                assert res_row is not None
                rev_out = _row_to_result_rev(existing_op)
                return ResultMutationResponse(
                    result=ExperimentResultOut(
                        id=res_row["id"],
                        experiment_run_id=res_row["experiment_run_id"],
                        space_id=res_row["space_id"],
                        metric_name=res_row["metric_name"],
                        protocol_key=res_row["protocol_key"],
                        current_revision=res_row["current_revision"],
                        created_at=res_row["created_at"],
                        latest=rev_out,
                    ),
                    revision=rev_out,
                    idempotent_replay=True,
                    affected_notes=[],
                )

            cur.execute(
                """
                        SELECT * FROM experiment_result
                        WHERE experiment_run_id = %s AND metric_name = %s AND protocol_key = %s
                        FOR UPDATE
                        """,
                (run_id, req.metric_name, req.protocol_key),
            )
            existing_res = cur.fetchone()
            records_rev = self._bump_records_revision(cur, space_id)
            ver_status = "log_attached" if (req.log_ref and req.log_ref.strip()) else "unverified"
            display_val = req.resolved_display()

            if existing_res is None:
                if req.expected_revision is not None:
                    raise RepositoryError(
                        409,
                        "REVISION_CONFLICT",
                        "Expected existing revision, but metric does not exist yet",
                    )
                res_id = uuid7()
                next_rev = 1
                action = "create"
                cur.execute(
                    """
                            INSERT INTO experiment_result (
                                id, experiment_run_id, space_id, metric_name,
                                protocol_key, current_revision
                            )
                            VALUES (%s, %s, %s, %s, %s, 1)
                            RETURNING *
                            """,
                    (res_id, run_id, space_id, req.metric_name, req.protocol_key),
                )
                res_row = cur.fetchone()
                assert res_row is not None
            else:
                current_rev = int(existing_res["current_revision"])
                if req.expected_revision is None or req.expected_revision != current_rev:
                    cur.execute(
                        """
                                SELECT * FROM experiment_result_revision
                                WHERE result_id = %s AND revision = %s
                                """,
                        (existing_res["id"], current_rev),
                    )
                    latest_row = cur.fetchone()
                    raise RepositoryError(
                        409,
                        "REVISION_CONFLICT",
                        f"Expected revision {req.expected_revision}, but current revision is {current_rev}",
                        details={
                            "result_id": str(existing_res["id"]),
                            "current_revision": current_rev,
                            "current_value_display": latest_row["value_display"] if latest_row else None,
                            "current_status": latest_row["status"] if latest_row else None,
                        },
                    )
                res_id = existing_res["id"]
                next_rev = current_rev + 1
                action = "correct"
                cur.execute(
                    """
                            UPDATE experiment_result
                            SET current_revision = %s
                            WHERE id = %s
                            RETURNING *
                            """,
                    (next_rev, res_id),
                )
                res_row = cur.fetchone()
                assert res_row is not None

            cur.execute(
                """
                        INSERT INTO experiment_result_revision (
                            result_id, revision, space_id, records_revision,
                            operation_id, request_hash, action, status,
                            value_numeric, value_display, unit, direction,
                            information_type, verification_status, log_ref,
                            source_type, reason
                        )
                        VALUES (%s, %s, %s, %s, %s, %s, %s, 'active', %s, %s, %s, %s, 'user_result', %s, %s, %s, %s)
                        RETURNING *
                        """,
                (
                    res_id,
                    next_rev,
                    space_id,
                    records_rev,
                    req.operation_id,
                    req_hash,
                    action,
                    req.value_numeric,
                    display_val,
                    req.unit,
                    req.direction,
                    ver_status,
                    req.log_ref,
                    req.source_type,
                    req.reason,
                ),
            )
            rev_row = cur.fetchone()
            assert rev_row is not None
            rev_out = _row_to_result_rev(rev_row)
            affected = self._find_affected_notes_pg(cur, res_id) if action == "correct" else []
            return ResultMutationResponse(
                result=ExperimentResultOut(
                    id=res_row["id"],
                    experiment_run_id=res_row["experiment_run_id"],
                    space_id=res_row["space_id"],
                    metric_name=res_row["metric_name"],
                    protocol_key=res_row["protocol_key"],
                    current_revision=res_row["current_revision"],
                    created_at=res_row["created_at"],
                    latest=rev_out,
                ),
                revision=rev_out,
                idempotent_replay=False,
                affected_notes=affected,
            )

    def withdraw_experiment_result(
        self, result_id: UUID, req: ExperimentResultWithdrawRequest
    ) -> ResultMutationResponse:
        req_hash = canonical_request_hash(req.model_dump(mode="json"))
        with self._pool.connection() as conn:
            with conn.transaction():
                with conn.cursor() as cur:
                    cur.execute("SELECT * FROM experiment_result WHERE id = %s FOR UPDATE", (result_id,))
                    res_row = cur.fetchone()
                    if res_row is None:
                        raise RepositoryError(404, "RESULT_NOT_FOUND", f"Result {result_id} not found")
                    space_id: UUID = res_row["space_id"]

                    cur.execute(
                        "SELECT * FROM experiment_result_revision WHERE space_id = %s AND operation_id = %s",
                        (space_id, req.operation_id),
                    )
                    existing_op = cur.fetchone()
                    if existing_op is not None:
                        if existing_op["request_hash"] != req_hash:
                            raise RepositoryError(409, "IDEMPOTENCY_CONFLICT", "operation_id payload mismatch")
                        rev_out = _row_to_result_rev(existing_op)
                        return ResultMutationResponse(
                            result=ExperimentResultOut(
                                id=res_row["id"],
                                experiment_run_id=res_row["experiment_run_id"],
                                space_id=res_row["space_id"],
                                metric_name=res_row["metric_name"],
                                protocol_key=res_row["protocol_key"],
                                current_revision=res_row["current_revision"],
                                created_at=res_row["created_at"],
                                latest=rev_out,
                            ),
                            revision=rev_out,
                            idempotent_replay=True,
                            affected_notes=self._find_affected_notes_pg(cur, result_id),
                        )

                    current_rev = int(res_row["current_revision"])
                    cur.execute(
                        "SELECT * FROM experiment_result_revision WHERE result_id = %s AND revision = %s",
                        (result_id, current_rev),
                    )
                    prev_rev = cur.fetchone()
                    assert prev_rev is not None
                    if req.expected_revision != current_rev:
                        raise RepositoryError(
                            409,
                            "REVISION_CONFLICT",
                            f"Expected revision {req.expected_revision}, got {current_rev}",
                            details={"current_revision": current_rev, "current_status": prev_rev["status"]},
                        )

                    records_rev = self._bump_records_revision(cur, space_id)
                    next_rev = current_rev + 1
                    cur.execute(
                        "UPDATE experiment_result SET current_revision = %s WHERE id = %s RETURNING *",
                        (next_rev, result_id),
                    )
                    updated_res = cur.fetchone()
                    assert updated_res is not None
                    cur.execute(
                        """
                        INSERT INTO experiment_result_revision (
                            result_id, revision, space_id, records_revision,
                            operation_id, request_hash, action, status,
                            value_numeric, value_display, unit, direction,
                            information_type, verification_status, log_ref,
                            source_type, reason
                        )
                        VALUES (%s, %s, %s, %s, %s, %s, 'withdraw', 'withdrawn', %s, %s, %s, %s, 'user_result', %s, %s, 'workspace_ui', %s)
                        RETURNING *
                        """,
                        (
                            result_id,
                            next_rev,
                            space_id,
                            records_rev,
                            req.operation_id,
                            req_hash,
                            prev_rev["value_numeric"],
                            prev_rev["value_display"],
                            prev_rev["unit"],
                            prev_rev["direction"],
                            prev_rev["verification_status"],
                            prev_rev["log_ref"],
                            req.reason,
                        ),
                    )
                    rev_row = cur.fetchone()
                    assert rev_row is not None
                    rev_out = _row_to_result_rev(rev_row)
                    affected = self._find_affected_notes_pg(cur, result_id)
                    return ResultMutationResponse(
                        result=ExperimentResultOut(
                            id=updated_res["id"],
                            experiment_run_id=updated_res["experiment_run_id"],
                            space_id=updated_res["space_id"],
                            metric_name=updated_res["metric_name"],
                            protocol_key=updated_res["protocol_key"],
                            current_revision=updated_res["current_revision"],
                            created_at=updated_res["created_at"],
                            latest=rev_out,
                        ),
                        revision=rev_out,
                        idempotent_replay=False,
                        affected_notes=affected,
                    )

    def list_result_revisions(self, result_id: UUID) -> list[ExperimentResultRevisionOut]:
        with self._pool.connection() as conn, conn.cursor() as cur:
            cur.execute("SELECT 1 FROM experiment_result WHERE id = %s", (result_id,))
            if cur.fetchone() is None:
                raise RepositoryError(404, "RESULT_NOT_FOUND", f"Result {result_id} not found")
            cur.execute(
                """
                SELECT * FROM experiment_result_revision
                WHERE result_id = %s
                ORDER BY revision ASC
                """,
                (result_id,),
            )
            return [_row_to_result_rev(r) for r in cur.fetchall()]

    def compare_runs(
        self, baseline_run_id: UUID, candidate_run_id: UUID
    ) -> CompareRunsResponse:
        baseline = self.get_experiment_run(baseline_run_id)
        candidate = self.get_experiment_run(candidate_run_id)
        if baseline.space_id != candidate.space_id:
            raise RepositoryError(400, "CROSS_SPACE_COMPARE", "Runs must belong to the same space")
        space = self.get_space(baseline.space_id)
        return compare_experiment_runs(baseline, candidate, space.records_revision)

    # --- Research Notes & Drafts ---

    def _load_dependency_graph_state(
        self, cur: psycopg.Cursor[dict[str, Any]], space_id: UUID
    ) -> tuple[dict[UUID, NoteCurrentState], dict[UUID, ResultCurrentState]]:
        cur.execute(
            """
            SELECT er.id, er.metric_name, er.current_revision, rev.status, rev.value_display,
                   e.code AS exp_code, r.run_number
            FROM experiment_result er
            JOIN experiment_result_revision rev
              ON rev.result_id = er.id AND rev.revision = er.current_revision
            JOIN experiment_run r ON r.id = er.experiment_run_id
            JOIN experiment e ON e.id = r.experiment_id
            WHERE er.space_id = %s
            """,
            (space_id,),
        )
        results_by_id: dict[UUID, ResultCurrentState] = {}
        for row in cur.fetchall():
            label = f"{row['exp_code']} 第 {row['run_number']} 次 {row['metric_name']}"
            results_by_id[row["id"]] = ResultCurrentState(
                result_id=row["id"],
                label=label,
                current_revision=row["current_revision"],
                status=row["status"],
                value_display=row["value_display"],
            )

        cur.execute(
            """
            SELECT rn.id, rn.kind, rn.current_revision, rnr.title, rnr.status
            FROM research_note rn
            JOIN research_note_revision rnr
              ON rnr.note_id = rn.id AND rnr.revision = rn.current_revision
            WHERE rn.space_id = %s
            """,
            (space_id,),
        )
        note_rows = cur.fetchall()
        cur.execute(
            """
            SELECT rdl.*
            FROM research_dependency_link rdl
            JOIN research_note rn ON rn.id = rdl.note_id AND rdl.note_revision = rn.current_revision
            WHERE rn.space_id = %s AND rdl.relation = 'depends_on'
            """,
            (space_id,),
        )
        deps_by_note: dict[UUID, list[DependencySnapshotItem]] = {}
        for link in cur.fetchall():
            deps_by_note.setdefault(link["note_id"], []).append(
                DependencySnapshotItem(
                    target_kind=link["target_kind"],
                    target_id=link["target_id"],
                    target_revision=link["target_revision"],
                    document_version_id=link["document_version_id"],
                    quote=link["quote"],
                )
            )
        notes_by_id: dict[UUID, NoteCurrentState] = {}
        for row in note_rows:
            notes_by_id[row["id"]] = NoteCurrentState(
                note_id=row["id"],
                title=row["title"],
                kind=row["kind"],
                current_revision=row["current_revision"],
                status=row["status"],
                depends_on=tuple(deps_by_note.get(row["id"], [])),
            )
        return notes_by_id, results_by_id

    def _hydrate_note(
        self,
        cur: psycopg.Cursor[dict[str, Any]],
        note_id: UUID,
        notes_by_id: dict[UUID, NoteCurrentState],
        results_by_id: dict[UUID, ResultCurrentState],
    ) -> ResearchNoteOut:
        cur.execute(
            """
            SELECT rn.*, rnr.revision, rnr.records_revision, rnr.operation_id, rnr.action,
                   rnr.status, rnr.information_type, rnr.title, rnr.body_md, rnr.scope_note,
                   rnr.source_type, rnr.source_draft_id, rnr.source_run_id, rnr.reason,
                   rnr.created_at AS rev_created_at
            FROM research_note rn
            JOIN research_note_revision rnr
              ON rnr.note_id = rn.id AND rnr.revision = rn.current_revision
            WHERE rn.id = %s
            """,
            (note_id,),
        )
        row = cur.fetchone()
        if row is None:
            raise RepositoryError(404, "NOTE_NOT_FOUND", f"Note {note_id} not found")
        cur.execute(
            """
            SELECT * FROM research_dependency_link
            WHERE note_id = %s AND note_revision = %s
            """,
            (note_id, row["current_revision"]),
        )
        links = [
            DependencyLinkOut(
                id=lk["id"],
                note_id=lk["note_id"],
                note_revision=lk["note_revision"],
                relation=lk["relation"],
                target_kind=lk["target_kind"],
                target_id=lk["target_id"],
                target_revision=lk["target_revision"],
                document_version_id=lk["document_version_id"],
                quote=lk["quote"],
            )
            for lk in cur.fetchall()
        ]
        issues = evaluate_note_dependency_issues(note_id, notes_by_id, results_by_id)
        return ResearchNoteOut(
            id=row["id"],
            space_id=row["space_id"],
            kind=row["kind"],
            current_revision=row["current_revision"],
            created_at=row["created_at"],
            latest=ResearchNoteRevisionOut(
                note_id=row["id"],
                revision=row["revision"],
                space_id=row["space_id"],
                records_revision=row["records_revision"],
                operation_id=row["operation_id"],
                action=row["action"],
                status=row["status"],
                information_type=row["information_type"],
                title=row["title"],
                body_md=row["body_md"],
                scope_note=row["scope_note"],
                source_type=row["source_type"],
                source_draft_id=row["source_draft_id"],
                source_run_id=row["source_run_id"],
                reason=row["reason"],
                links=links,
                created_at=row["rev_created_at"],
            ),
            needs_review=len(issues) > 0,
            stale_issues=issues,
        )

    def create_note(self, space_id: UUID, req: ResearchNoteCreate) -> ResearchNoteOut:
        req_hash = canonical_request_hash(req.model_dump(mode="json"))
        with self._pool.connection() as conn, conn.transaction(), conn.cursor() as cur:
            self._get_space_cur(cur, space_id)
            cur.execute(
                "SELECT * FROM research_note_revision WHERE space_id = %s AND operation_id = %s",
                (space_id, req.operation_id),
            )
            existing = cur.fetchone()
            if existing is not None:
                if existing["request_hash"] != req_hash:
                    raise RepositoryError(409, "IDEMPOTENCY_CONFLICT", "operation_id payload mismatch")
                notes_map, results_map = self._load_dependency_graph_state(cur, space_id)
                return self._hydrate_note(cur, existing["note_id"], notes_map, results_map)

            records_rev = self._bump_records_revision(cur, space_id)
            note_id = uuid7()
            cur.execute(
                "INSERT INTO research_note (id, space_id, kind, current_revision) VALUES (%s, %s, %s, 1)",
                (note_id, space_id, req.kind),
            )
            cur.execute(
                """
                        INSERT INTO research_note_revision (
                            note_id, revision, space_id, records_revision, operation_id,
                            request_hash, action, status, information_type, title,
                            body_md, scope_note, source_type, reason
                        )
                        VALUES (%s, 1, %s, %s, %s, %s, 'create', 'active', %s, %s, %s, %s, 'workspace_ui', %s)
                        """,
                (
                    note_id,
                    space_id,
                    records_rev,
                    req.operation_id,
                    req_hash,
                    req.information_type,
                    req.title,
                    req.body_md,
                    req.scope_note,
                    req.reason,
                ),
            )
            for lk in req.links:
                cur.execute(
                    """
                            INSERT INTO research_dependency_link (
                                id, note_id, note_revision, relation, target_kind,
                                target_id, target_revision, document_version_id, quote
                            )
                            VALUES (%s, %s, 1, %s, %s, %s, %s, %s, %s)
                            """,
                    (
                        uuid7(),
                        note_id,
                        lk.relation,
                        lk.target_kind,
                        lk.target_id,
                        lk.target_revision,
                        lk.document_version_id,
                        lk.quote,
                    ),
                )
            notes_map, results_map = self._load_dependency_graph_state(cur, space_id)
            return self._hydrate_note(cur, note_id, notes_map, results_map)

    def add_note_revision(
        self, note_id: UUID, req: ResearchNoteRevisionCreate
    ) -> ResearchNoteOut:
        req_hash = canonical_request_hash(req.model_dump(mode="json"))
        with self._pool.connection() as conn, conn.transaction(), conn.cursor() as cur:
            cur.execute("SELECT * FROM research_note WHERE id = %s FOR UPDATE", (note_id,))
            note_row = cur.fetchone()
            if note_row is None:
                raise RepositoryError(404, "NOTE_NOT_FOUND", f"Note {note_id} not found")
            space_id: UUID = note_row["space_id"]

            cur.execute(
                "SELECT * FROM research_note_revision WHERE space_id = %s AND operation_id = %s",
                (space_id, req.operation_id),
            )
            existing = cur.fetchone()
            if existing is not None:
                if existing["request_hash"] != req_hash:
                    raise RepositoryError(409, "IDEMPOTENCY_CONFLICT", "operation_id payload mismatch")
                notes_map, results_map = self._load_dependency_graph_state(cur, space_id)
                return self._hydrate_note(cur, existing["note_id"], notes_map, results_map)

            current_rev = int(note_row["current_revision"])
            if req.expected_revision != current_rev:
                raise RepositoryError(
                    409,
                    "REVISION_CONFLICT",
                    f"Expected note revision {req.expected_revision}, got {current_rev}",
                )
            cur.execute(
                "SELECT * FROM research_note_revision WHERE note_id = %s AND revision = %s",
                (note_id, current_rev),
            )
            prev = cur.fetchone()
            assert prev is not None
            next_rev = current_rev + 1
            records_rev = self._bump_records_revision(cur, space_id)
            new_status = "withdrawn" if req.action == "withdraw" else "active"
            cur.execute(
                "UPDATE research_note SET current_revision = %s WHERE id = %s",
                (next_rev, note_id),
            )
            cur.execute(
                """
                        INSERT INTO research_note_revision (
                            note_id, revision, space_id, records_revision, operation_id,
                            request_hash, action, status, information_type, title,
                            body_md, scope_note, source_type, reason
                        )
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'workspace_ui', %s)
                        """,
                (
                    note_id,
                    next_rev,
                    space_id,
                    records_rev,
                    req.operation_id,
                    req_hash,
                    req.action,
                    new_status,
                    prev["information_type"],
                    req.title if req.title is not None else prev["title"],
                    req.body_md if req.body_md is not None else prev["body_md"],
                    req.scope_note if req.scope_note is not None else prev["scope_note"],
                    req.reason,
                ),
            )
            if req.links is not None:
                for lk in req.links:
                    cur.execute(
                        """
                                INSERT INTO research_dependency_link (
                                    id, note_id, note_revision, relation, target_kind,
                                    target_id, target_revision, document_version_id, quote
                                )
                                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                                """,
                        (
                            uuid7(),
                            note_id,
                            next_rev,
                            lk.relation,
                            lk.target_kind,
                            lk.target_id,
                            lk.target_revision,
                            lk.document_version_id,
                            lk.quote,
                        ),
                    )
            else:
                cur.execute(
                    """
                            INSERT INTO research_dependency_link (
                                id, note_id, note_revision, relation, target_kind,
                                target_id, target_revision, document_version_id, quote
                            )
                            SELECT gen_random_uuid(), note_id, %s, relation, target_kind,
                                   target_id, target_revision, document_version_id, quote
                            FROM research_dependency_link
                            WHERE note_id = %s AND note_revision = %s
                            """,
                    (next_rev, note_id, current_rev),
                )
            notes_map, results_map = self._load_dependency_graph_state(cur, space_id)
            return self._hydrate_note(cur, note_id, notes_map, results_map)

    def list_notes(self, space_id: UUID) -> list[ResearchNoteOut]:
        with self._pool.connection() as conn, conn.cursor() as cur:
            self._get_space_cur(cur, space_id)
            notes_map, results_map = self._load_dependency_graph_state(cur, space_id)
            cur.execute("SELECT id FROM research_note WHERE space_id = %s ORDER BY created_at DESC", (space_id,))
            return [self._hydrate_note(cur, r["id"], notes_map, results_map) for r in cur.fetchall()]

    def list_drafts(self, space_id: UUID, *, status: str | None = None) -> list[ResearchDraftOut]:
        with self._pool.connection() as conn, conn.cursor() as cur:
            self._get_space_cur(cur, space_id)
            if status:
                cur.execute(
                    "SELECT * FROM research_draft WHERE space_id = %s AND status = %s ORDER BY created_at DESC",
                    (space_id, status),
                )
            else:
                cur.execute(
                    "SELECT * FROM research_draft WHERE space_id = %s ORDER BY created_at DESC",
                    (space_id,),
                )
            return [_row_to_draft(r) for r in cur.fetchall()]

    def confirm_draft(self, draft_id: UUID, req: DraftConfirmRequest) -> DraftConfirmResponse:
        with self._pool.connection() as conn, conn.transaction(), conn.cursor() as cur:
            cur.execute("SELECT * FROM research_draft WHERE id = %s FOR UPDATE", (draft_id,))
            drow = cur.fetchone()
            if drow is None:
                raise RepositoryError(404, "DRAFT_NOT_FOUND", f"Draft {draft_id} not found")
            space_id: UUID = drow["space_id"]

            if drow["status"] == "confirmed":
                if drow["operation_id"] == req.operation_id:
                    receipt = drow["receipt"] or {}
                    note_id = UUID(str(receipt["note_id"]))
                    notes_map, results_map = self._load_dependency_graph_state(cur, space_id)
                    return DraftConfirmResponse(
                        draft=_row_to_draft(drow),
                        note=self._hydrate_note(cur, note_id, notes_map, results_map),
                        idempotent_replay=True,
                    )
                raise RepositoryError(409, "DRAFT_ALREADY_RESOLVED", "Draft has already been confirmed")
            if drow["status"] != "pending":
                raise RepositoryError(
                    409,
                    "DRAFT_NOT_PENDING",
                    f"Draft is in status '{drow['status']}' and cannot be confirmed",
                )

            # Object- & dependency-level verification (does NOT invalidate unrelated drafts).
            notes_map, results_map = self._load_dependency_graph_state(cur, space_id)
            if drow["target_note_id"] is not None:
                target_state = notes_map.get(drow["target_note_id"])
                if (
                    target_state is None
                    or target_state.status != "active"
                    or (
                        drow["expected_target_revision"] is not None
                        and target_state.current_revision != drow["expected_target_revision"]
                    )
                ):
                    raise RepositoryError(
                        409,
                        "REVISION_CONFLICT",
                        "Target research note has changed since this draft was created",
                    )

            dep_items = [
                DependencySnapshotItem.model_validate(x)
                for x in (drow["dependency_snapshot"] or [])
            ]
            stale_issues = evaluate_draft_dependencies(dep_items, notes_map, results_map)
            if stale_issues:
                cur.execute(
                    "UPDATE research_draft SET status = 'expired', resolved_at = now() WHERE id = %s",
                    (draft_id,),
                )
                raise RepositoryError(
                    409,
                    "STALE_DEPENDENCY",
                    "草稿依赖的实验结果或上游判断已变更/撤回，无法直接确认",
                    details={"issues": [i.model_dump(mode="json") for i in stale_issues]},
                )

            candidate = DraftCandidatePayload.model_validate(drow["candidate"])
            title = req.title if req.title is not None else candidate.title
            body_md = req.body_md if req.body_md is not None else candidate.body_md
            scope_note = req.scope_note if req.scope_note is not None else candidate.scope_note
            records_rev = self._bump_records_revision(cur, space_id)
            req_hash = canonical_request_hash(req.model_dump(mode="json"))

            if drow["target_note_id"] is None:
                note_id = uuid7()
                next_rev = 1
                action = "create"
                cur.execute(
                    "INSERT INTO research_note (id, space_id, kind, current_revision) VALUES (%s, %s, %s, 1)",
                    (note_id, space_id, drow["draft_kind"]),
                )
            else:
                note_id = drow["target_note_id"]
                next_rev = int(notes_map[note_id].current_revision) + 1
                action = "correct"
                cur.execute(
                    "UPDATE research_note SET current_revision = %s WHERE id = %s",
                    (next_rev, note_id),
                )

            cur.execute(
                """
                        INSERT INTO research_note_revision (
                            note_id, revision, space_id, records_revision, operation_id,
                            request_hash, action, status, information_type, title,
                            body_md, scope_note, source_type, source_draft_id, source_run_id, reason
                        )
                        VALUES (%s, %s, %s, %s, %s, %s, %s, 'active', %s, %s, %s, %s, 'confirmed_draft', %s, %s, %s)
                        """,
                (
                    note_id,
                    next_rev,
                    space_id,
                    records_rev,
                    req.operation_id,
                    req_hash,
                    action,
                    candidate.information_type,
                    title,
                    body_md,
                    scope_note,
                    draft_id,
                    drow["run_id"],
                    req.reason,
                ),
            )
            for lk in candidate.links:
                cur.execute(
                    """
                            INSERT INTO research_dependency_link (
                                id, note_id, note_revision, relation, target_kind,
                                target_id, target_revision, document_version_id, quote
                            )
                            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                            """,
                    (
                        uuid7(),
                        note_id,
                        next_rev,
                        lk.relation,
                        lk.target_kind,
                        lk.target_id,
                        lk.target_revision,
                        lk.document_version_id,
                        lk.quote,
                    ),
                )
            receipt = {
                "note_id": str(note_id),
                "note_revision": next_rev,
                "records_revision": records_rev,
            }
            cur.execute(
                """
                        UPDATE research_draft
                        SET status = 'confirmed', operation_id = %s, receipt = %s, resolved_at = now()
                        WHERE id = %s
                        RETURNING *
                        """,
                (req.operation_id, Jsonb(receipt), draft_id),
            )
            updated_draft = cur.fetchone()
            assert updated_draft is not None
            notes_map2, results_map2 = self._load_dependency_graph_state(cur, space_id)
            return DraftConfirmResponse(
                draft=_row_to_draft(updated_draft),
                note=self._hydrate_note(cur, note_id, notes_map2, results_map2),
                idempotent_replay=False,
            )

    def dismiss_draft(self, draft_id: UUID) -> ResearchDraftOut:
        with self._pool.connection() as conn, conn.transaction(), conn.cursor() as cur:
            cur.execute(
                """
                        UPDATE research_draft
                        SET status = 'dismissed', resolved_at = COALESCE(resolved_at, now())
                        WHERE id = %s AND status = 'pending'
                        RETURNING *
                        """,
                (draft_id,),
            )
            row = cur.fetchone()
            if row is None:
                cur.execute("SELECT * FROM research_draft WHERE id = %s", (draft_id,))
                existing = cur.fetchone()
                if existing is None:
                    raise RepositoryError(404, "DRAFT_NOT_FOUND", f"Draft {draft_id} not found")
                return _row_to_draft(existing)
            return _row_to_draft(row)

    # --- Chat Sessions & Local-Codex Lease Runs ---

    def _reclaim_expired_chat_leases(
        self, cur: psycopg.Cursor[dict[str, Any]], session_id: UUID
    ) -> None:
        cur.execute(
            """
            UPDATE chat_run
            SET status = 'failed',
                execution_generation = execution_generation + 1,
                error_code = 'CLIENT_LEASE_EXPIRED',
                error_message = '客户端本机推理租约已超时未续期，服务器已自动解锁会话',
                completed_at = now()
            WHERE session_id = %s
              AND status = 'running'
              AND lease_expires_at IS NOT NULL
              AND lease_expires_at < now()
            RETURNING id, execution_generation
            """,
            (session_id,),
        )
        for expired in cur.fetchall():
            self._append_run_event(
                cur,
                expired["id"],
                int(expired["execution_generation"]),
                "run_failed",
                {"error_code": "CLIENT_LEASE_EXPIRED"},
            )
            self._append_run_event(
                cur,
                expired["id"],
                int(expired["execution_generation"]),
                "done",
                {"terminal_status": "failed"},
            )

    def _append_run_event(
        self,
        cur: psycopg.Cursor[dict[str, Any]],
        run_id: UUID,
        generation: int,
        event_type: str,
        payload: dict[str, Any],
    ) -> None:
        cur.execute(
            "SELECT COALESCE(MAX(sequence), 0) + 1 AS next_seq FROM chat_run_event WHERE run_id = %s",
            (run_id,),
        )
        seq_row = cur.fetchone()
        assert seq_row is not None
        cur.execute(
            """
            INSERT INTO chat_run_event (run_id, sequence, execution_generation, event_type, payload)
            VALUES (%s, %s, %s, %s, %s)
            """,
            (run_id, int(seq_row["next_seq"]), generation, event_type, Jsonb(payload)),
        )

    def _resolve_scope_entities(
        self,
        cur: psycopg.Cursor[dict[str, Any]],
        space_id: UUID,
        session_id: UUID,
        scope: RunInputScopeRequest,
    ) -> tuple[
        list[PaperExcerptOut],
        list[DocumentBlockOut],
        list[ExperimentRunOut],
        ExperimentRunOut | None,
        ExperimentRunOut | None,
        list[HistoryMessageBrief],
    ]:
        excerpts: list[PaperExcerptOut] = []
        if scope.excerpt_ids:
            cur.execute(
                "SELECT * FROM paper_excerpt WHERE space_id = %s AND id = ANY(%s)",
                (space_id, scope.excerpt_ids),
            )
            excerpts = [_row_to_excerpt(r) for r in cur.fetchall()]

        blocks: list[DocumentBlockOut] = []
        if scope.block_ids:
            cur.execute(
                """
                SELECT b.* FROM document_block b
                JOIN document_version dv ON dv.id = b.document_version_id
                JOIN document d ON d.id = dv.document_id
                WHERE d.space_id = %s AND b.id = ANY(%s)
                ORDER BY b.order_index ASC
                """,
                (space_id, scope.block_ids),
            )
            blocks = [_row_to_block(r) for r in cur.fetchall()]

        run_id_set = list(
            dict.fromkeys(
                [
                    *scope.run_ids,
                    *([scope.compare_baseline_run_id] if scope.compare_baseline_run_id else []),
                    *([scope.compare_candidate_run_id] if scope.compare_candidate_run_id else []),
                ]
            )
        )
        runs: list[ExperimentRunOut] = []
        if run_id_set:
            cur.execute(
                """
                SELECT r.*, e.code AS experiment_code, e.name AS experiment_name
                FROM experiment_run r
                JOIN experiment e ON e.id = r.experiment_id
                WHERE r.space_id = %s AND r.id = ANY(%s)
                """,
                (space_id, run_id_set),
            )
            runs = self._hydrate_runs(cur, cur.fetchall())
        runs_by_id = {r.id: r for r in runs}
        baseline = runs_by_id.get(scope.compare_baseline_run_id) if scope.compare_baseline_run_id else None
        candidate = runs_by_id.get(scope.compare_candidate_run_id) if scope.compare_candidate_run_id else None

        history: list[HistoryMessageBrief] = []
        if scope.history_limit > 0:
            cur.execute(
                """
                SELECT id, sequence, role, content_text
                FROM chat_message
                WHERE session_id = %s
                ORDER BY sequence DESC
                LIMIT %s
                """,
                (session_id, scope.history_limit),
            )
            rows = list(reversed(cur.fetchall()))
            history = [
                HistoryMessageBrief(
                    id=r["id"],
                    sequence=r["sequence"],
                    role=r["role"],
                    content_text=r["content_text"],
                )
                for r in rows
            ]
        return excerpts, blocks, runs, baseline, candidate, history

    def create_session(self, space_id: UUID, req: ChatSessionCreate) -> ChatSessionOut:
        with self._pool.connection() as conn, conn.transaction(), conn.cursor() as cur:
            self._get_space_cur(cur, space_id)
            sid = uuid7()
            cur.execute(
                "INSERT INTO chat_session (id, space_id, title) VALUES (%s, %s, %s) RETURNING *",
                (sid, space_id, req.title),
            )
            row = cur.fetchone()
            assert row is not None
            return ChatSessionOut(
                id=row["id"],
                space_id=row["space_id"],
                title=row["title"],
                created_at=row["created_at"],
                updated_at=row["updated_at"],
                active_run_id=None,
            )

    def list_sessions(self, space_id: UUID) -> list[ChatSessionOut]:
        with self._pool.connection() as conn, conn.cursor() as cur:
            self._get_space_cur(cur, space_id)
            cur.execute(
                """
                SELECT s.*,
                       (
                           SELECT r.id FROM chat_run r
                           WHERE r.session_id = s.id
                             AND r.status IN ('queued', 'running')
                             AND (r.lease_expires_at IS NULL OR r.lease_expires_at >= now())
                           LIMIT 1
                       ) AS active_run_id
                FROM chat_session s
                WHERE s.space_id = %s
                ORDER BY s.updated_at DESC
                """,
                (space_id,),
            )
            return [
                ChatSessionOut(
                    id=r["id"],
                    space_id=r["space_id"],
                    title=r["title"],
                    created_at=r["created_at"],
                    updated_at=r["updated_at"],
                    active_run_id=r["active_run_id"],
                )
                for r in cur.fetchall()
            ]

    def _hydrate_message(
        self,
        row: dict[str, Any],
        results_map: dict[UUID, ResultCurrentState],
        notes_map: dict[UUID, NoteCurrentState],
    ) -> ChatMessageOut:
        basis_refs = [BasisRef.model_validate(x) for x in (row["basis_refs"] or [])]
        stale = compute_stale_basis(basis_refs, results_map, notes_map)
        return ChatMessageOut(
            id=row["id"],
            session_id=row["session_id"],
            sequence=row["sequence"],
            role=row["role"],
            content_text=row["content_text"],
            blocks=[AnswerBlock.model_validate(b) for b in (row["blocks"] or [])],
            basis_refs=basis_refs,
            draft_ids=[UUID(str(x)) for x in (row["draft_ids"] or [])],
            warnings=[str(w) for w in (row["warnings"] or [])],
            stale_basis=stale,
            created_at=row["created_at"],
        )

    def get_session_detail(self, session_id: UUID) -> SessionDetailResponse:
        with self._pool.connection() as conn, conn.transaction(), conn.cursor() as cur:
            cur.execute("SELECT * FROM chat_session WHERE id = %s FOR UPDATE", (session_id,))
            srow = cur.fetchone()
            if srow is None:
                raise RepositoryError(404, "SESSION_NOT_FOUND", f"Session {session_id} not found")
            self._reclaim_expired_chat_leases(cur, session_id)
            space_id: UUID = srow["space_id"]
            notes_map, results_map = self._load_dependency_graph_state(cur, space_id)

            cur.execute(
                "SELECT * FROM chat_message WHERE session_id = %s ORDER BY sequence ASC",
                (session_id,),
            )
            messages = [self._hydrate_message(r, results_map, notes_map) for r in cur.fetchall()]

            cur.execute(
                "SELECT * FROM chat_run WHERE session_id = %s ORDER BY created_at DESC",
                (session_id,),
            )
            runs = [_row_to_chat_run(r) for r in cur.fetchall()]
            active_run = next((r.id for r in runs if r.status in ("queued", "running")), None)

            cur.execute(
                "SELECT * FROM research_draft WHERE session_id = %s ORDER BY created_at DESC",
                (session_id,),
            )
            drafts = [_row_to_draft(r) for r in cur.fetchall()]

            return SessionDetailResponse(
                session=ChatSessionOut(
                    id=srow["id"],
                    space_id=space_id,
                    title=srow["title"],
                    created_at=srow["created_at"],
                    updated_at=srow["updated_at"],
                    active_run_id=active_run,
                ),
                messages=messages,
                runs=runs,
                drafts=drafts,
            )

    def preview_run(self, session_id: UUID, req: RunPreviewRequest) -> RunPreviewResponse:
        with self._pool.connection() as conn, conn.cursor() as cur:
            cur.execute("SELECT * FROM chat_session WHERE id = %s", (session_id,))
            srow = cur.fetchone()
            if srow is None:
                raise RepositoryError(404, "SESSION_NOT_FOUND", f"Session {session_id} not found")
            space = self._get_space_cur(cur, srow["space_id"])
            excerpts, blocks, runs, baseline, candidate, history = self._resolve_scope_entities(
                cur, space.id, session_id, req.scope
            )
            comp = (
                compare_experiment_runs(baseline, candidate, space.records_revision)
                if baseline is not None and candidate is not None
                else None
            )
            return build_outbound_preview(
                space=space,
                session_id=session_id,
                prompt=req.prompt,
                scope=req.scope,
                route=req.route,
                excerpts=excerpts,
                blocks=blocks,
                runs=runs,
                comparison=comp,
                recent_history=history,
            )

    def prepare_run(
        self, session_id: UUID, req: RunPrepareRequest, *, lease_seconds: int
    ) -> RunPrepareResponse:
        with self._pool.connection() as conn, conn.transaction(), conn.cursor() as cur:
            cur.execute("SELECT * FROM chat_session WHERE id = %s FOR UPDATE", (session_id,))
            srow = cur.fetchone()
            if srow is None:
                raise RepositoryError(404, "SESSION_NOT_FOUND", f"Session {session_id} not found")
            space = self._get_space_cur(cur, srow["space_id"])

            # 1. Reclaim expired local leases atomically before checking active lock.
            self._reclaim_expired_chat_leases(cur, session_id)

            # 2. Idempotent deduplication by (session_id, client_request_id).
            cur.execute(
                """
                        SELECT * FROM chat_run
                        WHERE session_id = %s AND client_request_id = %s
                        """,
                (session_id, req.client_request_id),
            )
            existing_run = cur.fetchone()
            if existing_run is not None:
                stored_bundle = LockedEvidenceBundle.model_validate(
                    existing_run["input_scope"]["locked_bundle"]
                )
                return RunPrepareResponse(
                    run_id=existing_run["id"],
                    session_id=session_id,
                    user_message_id=existing_run["user_message_id"],
                    status=existing_run["status"],
                    execution_generation=existing_run["execution_generation"],
                    lease_expires_at=existing_run["lease_expires_at"] or datetime.now(UTC),
                    accepted_records_revision=existing_run["accepted_records_revision"],
                    analysis_records_revision=existing_run["analysis_records_revision"],
                    idempotent_replay=True,
                    locked_bundle=stored_bundle,
                    output_json_schema=build_codex_output_json_schema(),
                    max_tool_calls=6,
                )

            # 3. Resolve evidence bundle BEFORE inserting user message so history excludes current prompt.
            excerpts, blocks, runs, baseline, candidate, history = self._resolve_scope_entities(
                cur, space.id, session_id, req.scope
            )
            bundle = build_locked_evidence_bundle(
                space=space,
                session_id=session_id,
                prompt=req.prompt,
                scope=req.scope,
                route=req.route,
                excerpts=excerpts,
                blocks=blocks,
                runs=runs,
                baseline_run=baseline,
                candidate_run=candidate,
                recent_history=history,
            )

            # 4. Write user message & chat_run under single active lock.
            cur.execute(
                "SELECT COALESCE(MAX(sequence), 0) + 1 AS next_seq FROM chat_message WHERE session_id = %s",
                (session_id,),
            )
            seq_row = cur.fetchone()
            assert seq_row is not None
            user_msg_id = uuid7()
            cur.execute(
                """
                        INSERT INTO chat_message (id, session_id, sequence, role, content_text)
                        VALUES (%s, %s, %s, 'user', %s)
                        """,
                (user_msg_id, session_id, int(seq_row["next_seq"]), req.prompt),
            )

            run_id = uuid7()
            lease_until = datetime.now(UTC) + timedelta(seconds=lease_seconds)
            input_scope_doc = {
                "request": req.scope.model_dump(mode="json"),
                "locked_bundle": bundle.model_dump(mode="json"),
            }
            try:
                cur.execute(
                    """
                            INSERT INTO chat_run (
                                id, session_id, space_id, client_request_id, execution_mode,
                                status, execution_generation, lease_expires_at,
                                user_message_id, accepted_records_revision, analysis_records_revision,
                                input_scope, route_snapshot
                            )
                            VALUES (%s, %s, %s, %s, %s, 'running', 1, %s, %s, %s, %s, %s, %s)
                            RETURNING *
                            """,
                    (
                        run_id,
                        session_id,
                        space.id,
                        req.client_request_id,
                        req.execution_mode,
                        lease_until,
                        user_msg_id,
                        space.records_revision,
                        space.records_revision,
                        Jsonb(input_scope_doc),
                        Jsonb(req.route.model_dump(mode="json")),
                    ),
                )
            except psycopg.errors.UniqueViolation as exc:
                raise RepositoryError(
                    409,
                    "ACTIVE_RUN_EXISTS",
                    "当前会话已有正在进行的分析，请先停止或等待其完成",
                ) from exc

            run_row = cur.fetchone()
            assert run_row is not None
            self._append_run_event(
                cur,
                run_id,
                1,
                "route_locked",
                {
                    "route_snapshot": req.route.model_dump(mode="json"),
                    "records_revision": space.records_revision,
                },
            )
            cur.execute("UPDATE chat_session SET updated_at = now() WHERE id = %s", (session_id,))

            return RunPrepareResponse(
                run_id=run_id,
                session_id=session_id,
                user_message_id=user_msg_id,
                status="running",
                execution_generation=1,
                lease_expires_at=run_row["lease_expires_at"],
                accepted_records_revision=space.records_revision,
                analysis_records_revision=space.records_revision,
                idempotent_replay=False,
                locked_bundle=bundle,
                output_json_schema=build_codex_output_json_schema(),
                max_tool_calls=6,
            )

    def heartbeat_run(
        self, run_id: UUID, req: RunHeartbeatRequest, *, lease_seconds: int
    ) -> RunHeartbeatResponse:
        with self._pool.connection() as conn, conn.transaction(), conn.cursor() as cur:
            lease_until = datetime.now(UTC) + timedelta(seconds=lease_seconds)
            cur.execute(
                """
                        UPDATE chat_run
                        SET lease_expires_at = %s
                        WHERE id = %s
                          AND status = 'running'
                          AND execution_generation = %s
                        RETURNING id, execution_generation, lease_expires_at, status
                        """,
                (lease_until, run_id, req.execution_generation),
            )
            row = cur.fetchone()
            if row is None:
                raise RepositoryError(
                    409,
                    "STALE_GENERATION",
                    "Run is no longer running under this execution_generation",
                )
            if req.stage:
                self._append_run_event(
                    cur,
                    run_id,
                    req.execution_generation,
                    "progress",
                    {"stage": req.stage, "detail": req.detail or ""},
                )
            return RunHeartbeatResponse(
                run_id=row["id"],
                execution_generation=row["execution_generation"],
                lease_expires_at=row["lease_expires_at"],
                status=row["status"],
            )

    def complete_run(self, run_id: UUID, req: RunCompleteRequest) -> RunCompleteResponse:
        with self._pool.connection() as conn, conn.transaction(), conn.cursor() as cur:
            cur.execute("SELECT * FROM chat_run WHERE id = %s FOR UPDATE", (run_id,))
            run_row = cur.fetchone()
            if run_row is None:
                raise RepositoryError(404, "RUN_NOT_FOUND", f"Run {run_id} not found")
            if (
                run_row["status"] != "running"
                or int(run_row["execution_generation"]) != req.execution_generation
            ):
                raise RepositoryError(
                    409,
                    "STALE_GENERATION",
                    "Run was cancelled, expired, or superseded by a newer generation",
                    details={
                        "status": run_row["status"],
                        "current_generation": run_row["execution_generation"],
                    },
                )

            bundle = LockedEvidenceBundle.model_validate(
                run_row["input_scope"]["locked_bundle"]
            )
            allowed_versions = set(bundle.allowed_document_version_ids)
            blocks_by_version: dict[UUID, list[DocumentBlockOut]] = {}
            if allowed_versions:
                cur.execute(
                    "SELECT * FROM document_block WHERE document_version_id = ANY(%s)",
                    (list(allowed_versions),),
                )
                for brow in cur.fetchall():
                    blk = _row_to_block(brow)
                    blocks_by_version.setdefault(blk.document_version_id, []).append(blk)

            try:
                verified = verify_and_normalize_completion(
                    structured_output=req.structured_output,
                    raw_text=req.raw_text,
                    allowed_version_ids=allowed_versions,
                    excerpts_by_id={e.id: e for e in bundle.excerpts},
                    blocks_by_id={b.id: b for b in bundle.blocks},
                    blocks_by_version=blocks_by_version,
                    runs=bundle.experiment_runs,
                    comparability=bundle.comparison.comparability if bundle.comparison else None,
                )
            except ValueError as exc:
                raise RepositoryError(422, "INVALID_COMPLETION_OUTPUT", str(exc)) from exc

            cur.execute(
                "SELECT COALESCE(MAX(sequence), 0) + 1 AS next_seq FROM chat_message WHERE session_id = %s",
                (run_row["session_id"],),
            )
            seq_row = cur.fetchone()
            assert seq_row is not None
            assistant_msg_id = uuid7()

            # Create drafts first so message.draft_ids links to persisted draft rows.
            created_drafts: list[ResearchDraftOut] = []
            draft_ids: list[UUID] = []
            for spec in verified.draft_specs:
                draft_id = uuid7()
                draft_ids.append(draft_id)
                cur.execute(
                    """
                            INSERT INTO research_draft (
                                id, space_id, session_id, run_id, message_id,
                                draft_kind, dependency_snapshot, candidate, status
                            )
                            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'pending')
                            RETURNING *
                            """,
                    (
                        draft_id,
                        run_row["space_id"],
                        run_row["session_id"],
                        run_id,
                        assistant_msg_id,
                        spec.draft_kind,
                        Jsonb([d.model_dump(mode="json") for d in spec.dependency_snapshot]),
                        Jsonb(spec.candidate.model_dump(mode="json")),
                    ),
                )
                drow = cur.fetchone()
                assert drow is not None
                created_drafts.append(_row_to_draft(drow))
                self._append_run_event(
                    cur,
                    run_id,
                    req.execution_generation,
                    "draft_created",
                    {"draft_id": str(draft_id), "draft_kind": spec.draft_kind},
                )

            cur.execute(
                """
                        INSERT INTO chat_message (
                            id, session_id, sequence, role, content_text,
                            blocks, basis_refs, draft_ids, warnings
                        )
                        VALUES (%s, %s, %s, 'assistant', %s, %s, %s, %s, %s)
                        RETURNING *
                        """,
                (
                    assistant_msg_id,
                    run_row["session_id"],
                    int(seq_row["next_seq"]),
                    verified.content_text,
                    Jsonb([b.model_dump(mode="json") for b in verified.blocks]),
                    Jsonb([r.model_dump(mode="json") for r in verified.basis_refs]),
                    Jsonb([str(d) for d in draft_ids]),
                    Jsonb(verified.warnings),
                ),
            )
            msg_row = cur.fetchone()
            assert msg_row is not None

            cur.execute(
                """
                        UPDATE chat_run
                        SET status = 'succeeded',
                            assistant_message_id = %s,
                            usage = %s,
                            completed_at = now()
                        WHERE id = %s
                          AND status = 'running'
                          AND execution_generation = %s
                        RETURNING *
                        """,
                (
                    assistant_msg_id,
                    Jsonb(req.usage) if req.usage is not None else None,
                    run_id,
                    req.execution_generation,
                ),
            )
            updated_run = cur.fetchone()
            if updated_run is None:
                raise RepositoryError(409, "STALE_GENERATION", "Generation conflict during completion")

            self._append_run_event(
                cur,
                run_id,
                req.execution_generation,
                "run_completed",
                {"message_id": str(assistant_msg_id), "draft_count": len(created_drafts)},
            )
            self._append_run_event(
                cur,
                run_id,
                req.execution_generation,
                "done",
                {"terminal_status": "succeeded"},
            )
            cur.execute(
                "UPDATE chat_session SET updated_at = now() WHERE id = %s",
                (run_row["session_id"],),
            )

            notes_map, results_map = self._load_dependency_graph_state(cur, run_row["space_id"])
            return RunCompleteResponse(
                run=_row_to_chat_run(updated_run),
                message=self._hydrate_message(msg_row, results_map, notes_map),
                drafts=created_drafts,
                warnings=verified.warnings,
            )

    def fail_run(self, run_id: UUID, req: RunFailRequest) -> ChatRunOut:
        with self._pool.connection() as conn, conn.transaction(), conn.cursor() as cur:
            cur.execute(
                """
                        UPDATE chat_run
                        SET status = 'failed',
                            error_code = %s,
                            error_message = %s,
                            usage = %s,
                            completed_at = now()
                        WHERE id = %s
                          AND status = 'running'
                          AND execution_generation = %s
                        RETURNING *
                        """,
                (
                    req.error_code,
                    req.error_message,
                    Jsonb(req.usage) if req.usage is not None else None,
                    run_id,
                    req.execution_generation,
                ),
            )
            row = cur.fetchone()
            if row is None:
                raise RepositoryError(
                    409,
                    "STALE_GENERATION",
                    "Run is no longer active under this execution_generation",
                )
            self._append_run_event(
                cur,
                run_id,
                req.execution_generation,
                "run_failed",
                {"error_code": req.error_code, "error_message": req.error_message},
            )
            self._append_run_event(
                cur,
                run_id,
                req.execution_generation,
                "done",
                {"terminal_status": "failed"},
            )
            return _row_to_chat_run(row)

    def cancel_run(self, run_id: UUID) -> RunCancelResponse:
        with self._pool.connection() as conn, conn.transaction(), conn.cursor() as cur:
            cur.execute(
                """
                        UPDATE chat_run
                        SET status = 'cancelled',
                            execution_generation = execution_generation + 1,
                            cancelled_at = now()
                        WHERE id = %s AND status IN ('queued', 'running')
                        RETURNING id, status, execution_generation, cancelled_at
                        """,
                (run_id,),
            )
            row = cur.fetchone()
            if row is not None:
                self._append_run_event(
                    cur,
                    run_id,
                    int(row["execution_generation"]),
                    "run_cancelled",
                    {"cancelled_at": row["cancelled_at"].isoformat()},
                )
                self._append_run_event(
                    cur,
                    run_id,
                    int(row["execution_generation"]),
                    "done",
                    {"terminal_status": "cancelled"},
                )
                return RunCancelResponse(
                    run_id=row["id"],
                    status=row["status"],
                    execution_generation=row["execution_generation"],
                    cancelled_at=row["cancelled_at"],
                )
            # Already in a terminal state: return true persisted state (no fake overwrite).
            cur.execute(
                "SELECT id, status, execution_generation, cancelled_at FROM chat_run WHERE id = %s",
                (run_id,),
            )
            existing = cur.fetchone()
            if existing is None:
                raise RepositoryError(404, "RUN_NOT_FOUND", f"Run {run_id} not found")
            return RunCancelResponse(
                run_id=existing["id"],
                status=existing["status"],
                execution_generation=existing["execution_generation"],
                cancelled_at=existing["cancelled_at"],
            )

    def get_chat_message(self, message_id: UUID) -> ChatMessageOut:
        with self._pool.connection() as conn, conn.cursor() as cur:
            cur.execute(
                """
                SELECT m.*, s.space_id
                FROM chat_message m
                JOIN chat_session s ON s.id = m.session_id
                WHERE m.id = %s
                """,
                (message_id,),
            )
            row = cur.fetchone()
            if row is None:
                raise RepositoryError(404, "MESSAGE_NOT_FOUND", f"Message {message_id} not found")
            notes_map, results_map = self._load_dependency_graph_state(cur, row["space_id"])
            return self._hydrate_message(row, results_map, notes_map)
