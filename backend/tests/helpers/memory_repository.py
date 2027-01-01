from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from uuid import UUID

from xixi_server.domain.comparison import compare_experiment_runs, compute_missing_conditions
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


@dataclass
class _StoredResult:
    id: UUID
    experiment_run_id: UUID
    space_id: UUID
    metric_name: str
    protocol_key: str
    created_at: datetime
    revisions: list[ExperimentResultRevisionOut] = field(default_factory=list)
    request_hashes: dict[UUID, str] = field(default_factory=dict)

    @property
    def current_revision(self) -> int:
        return self.revisions[-1].revision

    def to_out(self) -> ExperimentResultOut:
        return ExperimentResultOut(
            id=self.id,
            experiment_run_id=self.experiment_run_id,
            space_id=self.space_id,
            metric_name=self.metric_name,
            protocol_key=self.protocol_key,
            current_revision=self.current_revision,
            created_at=self.created_at,
            latest=self.revisions[-1],
        )


@dataclass
class _StoredNote:
    id: UUID
    space_id: UUID
    kind: str
    created_at: datetime
    revisions: list[ResearchNoteRevisionOut] = field(default_factory=list)
    request_hashes: dict[UUID, str] = field(default_factory=dict)

    @property
    def current_revision(self) -> int:
        return self.revisions[-1].revision


class InMemoryXixiRepository:
    """Strict invariant-preserving test double for unit and HTTP contract testing.

    Not used in production; mirrors PG17 schema constraints, idempotency keys,
    single-active-run locking, lease expiration, generation guards, and recursive staleness.
    """

    def __init__(self) -> None:
        self._now_override: datetime | None = None
        self.spaces: dict[UUID, ResearchSpaceOut] = {}
        self.view_states: dict[UUID, WorkspaceViewStateOut] = {}
        self.documents: dict[UUID, DocumentOut] = {}
        self.versions: dict[UUID, DocumentVersionOut] = {}
        self.parse_jobs: dict[UUID, ParseJobOut] = {}
        self.sections: dict[UUID, list[DocumentSectionOut]] = {}
        self.blocks: dict[UUID, list[DocumentBlockOut]] = {}
        self.excerpts: dict[UUID, PaperExcerptOut] = {}

        self.experiments: dict[UUID, ExperimentOut] = {}
        self.exp_runs: dict[UUID, ExperimentRunOut] = {}
        self.results: dict[UUID, _StoredResult] = {}
        self.result_ops: dict[tuple[UUID, UUID], tuple[UUID, int, str]] = {}

        self.notes: dict[UUID, _StoredNote] = {}
        self.note_ops: dict[tuple[UUID, UUID], tuple[UUID, int, str]] = {}
        self.drafts: dict[UUID, ResearchDraftOut] = {}

        self.sessions: dict[UUID, ChatSessionOut] = {}
        self.messages: dict[UUID, list[ChatMessageOut]] = {}
        self.chat_runs: dict[UUID, ChatRunOut] = {}
        self.chat_bundles: dict[UUID, LockedEvidenceBundle] = {}

    def _now(self) -> datetime:
        return self._now_override or datetime.now(UTC)

    def advance_clock(self, seconds: int) -> None:
        base = self._now()
        self._now_override = base + timedelta(seconds=seconds)

    def check_health(self) -> tuple[bool, str]:
        return True, "PostgreSQL 17 (in-memory contract test harness)"

    def ensure_default_space(self, slug: str, name: str, goal: str) -> ResearchSpaceOut:
        for sp in self.spaces.values():
            if sp.is_default:
                return sp
        now = self._now()
        sp = ResearchSpaceOut(
            id=uuid7(),
            slug=slug,
            name=name,
            goal=goal,
            is_default=True,
            revision=1,
            records_revision=0,
            created_at=now,
            updated_at=now,
        )
        self.spaces[sp.id] = sp
        self.view_states[sp.id] = WorkspaceViewStateOut(
            space_id=sp.id,
            updated_at=now,
        )
        return sp

    def get_space(self, space_id: UUID) -> ResearchSpaceOut:
        sp = self.spaces.get(space_id)
        if sp is None:
            raise RepositoryError(404, "SPACE_NOT_FOUND", f"Space {space_id} not found")
        return sp

    def _bump_records_revision(self, space_id: UUID) -> int:
        sp = self.get_space(space_id)
        updated = sp.model_copy(
            update={"records_revision": sp.records_revision + 1, "updated_at": self._now()}
        )
        self.spaces[space_id] = updated
        return updated.records_revision

    def get_view_state(self, space_id: UUID) -> WorkspaceViewStateOut:
        self.get_space(space_id)
        vs = self.view_states.get(space_id)
        if vs is None:
            vs = WorkspaceViewStateOut(space_id=space_id, updated_at=self._now())
            self.view_states[space_id] = vs
        return vs

    def put_view_state(
        self, space_id: UUID, payload: WorkspaceViewStateUpdate
    ) -> WorkspaceViewStateOut:
        self.get_space(space_id)
        vs = WorkspaceViewStateOut(
            space_id=space_id,
            active_center_tab=payload.active_center_tab,
            open_tabs=payload.open_tabs,
            active_document_version_id=payload.active_document_version_id,
            active_pdf_page=payload.active_pdf_page,
            active_pdf_scroll_ratio=payload.active_pdf_scroll_ratio,
            compare_baseline_run_id=payload.compare_baseline_run_id,
            compare_candidate_run_id=payload.compare_candidate_run_id,
            compare_diff_only=payload.compare_diff_only,
            active_session_id=payload.active_session_id,
            selected_excerpt_ids=payload.selected_excerpt_ids,
            selected_run_ids=payload.selected_run_ids,
            layout_prefs=LayoutPrefs.model_validate(payload.layout_prefs.model_dump()),
            updated_at=self._now(),
        )
        self.view_states[space_id] = vs
        return vs

    # --- Documents & Parsing ---

    def _latest_job(self, version_id: UUID) -> ParseJobOut | None:
        jobs = [j for j in self.parse_jobs.values() if j.document_version_id == version_id]
        if not jobs:
            return None
        return sorted(jobs, key=lambda j: j.created_at)[-1]

    def _hydrate_doc(self, doc: DocumentOut) -> DocumentOut:
        ver = self.versions.get(doc.current_version_id) if doc.current_version_id else None
        job = self._latest_job(ver.id) if ver else None
        return doc.model_copy(update={"current_version": ver, "latest_parse_job": job})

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
        self.get_space(space_id)
        for doc in self.documents.values():
            if doc.space_id == space_id and doc.status == "active" and doc.current_version_id:
                ver = self.versions[doc.current_version_id]
                if ver.sha256 == sha256:
                    job = self._latest_job(ver.id)
                    assert job is not None
                    return DocumentImportResponse(
                        document=self._hydrate_doc(doc),
                        version=ver,
                        parse_job=job,
                        deduplicated=True,
                    )

        now = self._now()
        doc_id = uuid7()
        ver_id = uuid7()
        job_id = uuid7()
        ver = DocumentVersionOut(
            id=ver_id,
            document_id=doc_id,
            version_number=1,
            original_filename=original_filename,
            sha256=sha256,
            blob_relpath=blob_relpath,
            byte_size=byte_size,
            page_count=None,
            parse_status="pending",
            parser_name=parser_id,
            parser_version="",
            pipeline_version="xixi-doc-tree-v1",
            fallback_to_pages=False,
            parse_quality={},
            parse_error=None,
            created_at=now,
        )
        job = ParseJobOut(
            id=job_id,
            document_version_id=ver_id,
            parser_id=parser_id,
            stage="queued",
            status="queued",
            attempts=0,
            max_attempts=2,
            progress_current=0,
            progress_total=0,
            created_at=now,
        )
        doc = DocumentOut(
            id=doc_id,
            space_id=space_id,
            title=title,
            authors=authors or [],
            status="active",
            current_version_id=ver_id,
            current_version=ver,
            latest_parse_job=job,
            created_at=now,
            updated_at=now,
        )
        self.versions[ver_id] = ver
        self.parse_jobs[job_id] = job
        self.documents[doc_id] = doc
        return DocumentImportResponse(document=doc, version=ver, parse_job=job, deduplicated=False)

    def list_documents(
        self, space_id: UUID, *, include_deleted: bool = False
    ) -> list[DocumentOut]:
        self.get_space(space_id)
        docs = [
            self._hydrate_doc(d)
            for d in self.documents.values()
            if d.space_id == space_id and (include_deleted or d.status == "active")
        ]
        return sorted(docs, key=lambda d: d.created_at, reverse=True)

    def get_document_version(self, version_id: UUID) -> DocumentVersionOut:
        ver = self.versions.get(version_id)
        if ver is None:
            raise RepositoryError(404, "DOCUMENT_VERSION_NOT_FOUND", f"Version {version_id} not found")
        return ver

    def get_document_outline(self, version_id: UUID) -> DocumentOutlineResponse:
        ver = self.get_document_version(version_id)
        sections = self.sections.get(version_id, [])
        fig_tables = [b for b in self.blocks.get(version_id, []) if b.block_type in ("table", "figure")]
        warnings = [str(w) for w in (ver.parse_quality.get("warnings") or [])]
        return DocumentOutlineResponse(
            document_version_id=version_id,
            parse_status=ver.parse_status,
            parser_name=ver.parser_name,
            fallback_to_pages=ver.fallback_to_pages,
            page_count=ver.page_count,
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
        self.get_document_version(version_id)
        all_blocks = self.blocks.get(version_id, [])
        if around_block_id is not None:
            pivot = next((b for b in all_blocks if b.id == around_block_id), None)
            if pivot is None:
                raise RepositoryError(404, "BLOCK_NOT_FOUND", f"Block {around_block_id} not found")
            filtered = [
                b for b in all_blocks if pivot.order_index - radius <= b.order_index <= pivot.order_index + radius
            ]
        elif section_id is not None:
            filtered = [b for b in all_blocks if b.section_id == section_id]
        elif page is not None:
            filtered = [b for b in all_blocks if b.page_start <= page <= b.page_end]
        else:
            filtered = list(all_blocks)
        return DocumentBlocksResponse(document_version_id=version_id, blocks=filtered)

    def get_blocks_by_ids(self, block_ids: list[UUID]) -> list[DocumentBlockOut]:
        wanted = set(block_ids)
        out: list[DocumentBlockOut] = []
        for blks in self.blocks.values():
            for b in blks:
                if b.id in wanted:
                    out.append(b)
        return sorted(out, key=lambda b: b.order_index)

    def search_blocks(self, space_id: UUID, req: SearchBlocksRequest) -> SearchBlocksResponse:
        self.get_space(space_id)
        q_norm = normalize_pdf_text(req.query).lower()
        tokens = [t for t in q_norm.split() if t]
        allowed_vers = set(req.document_version_ids) if req.document_version_ids else None

        hits: list[SearchBlockHit] = []
        for doc in self.documents.values():
            if doc.space_id != space_id or doc.status != "active":
                continue
            for ver in self.versions.values():
                if ver.document_id != doc.id:
                    continue
                if allowed_vers is not None and ver.id not in allowed_vers:
                    continue
                for blk in self.blocks.get(ver.id, []):
                    hay = f"{blk.label or ''} {blk.content_plain}".lower()
                    score = 0.0
                    if q_norm in hay:
                        score += 2.0
                    for tok in tokens:
                        if tok in hay:
                            score += 0.5
                    if score > 0:
                        hits.append(
                            SearchBlockHit(
                                block=blk,
                                document_id=doc.id,
                                document_title=doc.title,
                                score=score,
                                matched_snippet=blk.content_plain[:240],
                            )
                        )
        hits.sort(key=lambda h: (-h.score, h.block.page_start, h.block.order_index))
        return SearchBlocksResponse(mode="pg_lexical_only", query=req.query, hits=hits[: req.limit])

    def create_excerpt(self, space_id: UUID, req: PaperExcerptCreate) -> PaperExcerptOut:
        self.get_space(space_id)
        ver = self.get_document_version(req.document_version_id)
        doc = self.documents[ver.document_id]
        if doc.space_id != space_id:
            raise RepositoryError(404, "DOCUMENT_VERSION_NOT_FOUND", "Version does not belong to space")
        ex = PaperExcerptOut(
            id=uuid7(),
            space_id=space_id,
            document_version_id=req.document_version_id,
            block_id=req.block_id,
            page_number=req.page_number,
            rects=req.rects,
            quote_text=req.quote_text,
            normalized_quote=normalize_pdf_text(req.quote_text),
            note=req.note,
            created_at=self._now(),
        )
        self.excerpts[ex.id] = ex
        return ex

    def list_excerpts(
        self, space_id: UUID, *, document_version_id: UUID | None = None
    ) -> list[PaperExcerptOut]:
        self.get_space(space_id)
        items = [
            e
            for e in self.excerpts.values()
            if e.space_id == space_id
            and (document_version_id is None or e.document_version_id == document_version_id)
        ]
        return sorted(items, key=lambda e: e.created_at, reverse=True)

    def enqueue_reparse(self, version_id: UUID, parser_id: str) -> ParseJobOut:
        ver = self.get_document_version(version_id)
        self.versions[version_id] = ver.model_copy(update={"parse_status": "pending", "parse_error": None})
        job = ParseJobOut(
            id=uuid7(),
            document_version_id=version_id,
            parser_id=parser_id,
            stage="queued",
            status="queued",
            attempts=0,
            max_attempts=2,
            progress_current=0,
            progress_total=0,
            created_at=self._now(),
        )
        self.parse_jobs[job.id] = job
        return job

    def soft_delete_document(self, document_id: UUID) -> SoftDeleteDocumentResponse:
        doc = self.documents.get(document_id)
        if doc is None:
            raise RepositoryError(404, "DOCUMENT_NOT_FOUND", f"Document {document_id} not found")
        deleted_at = doc.deleted_at or self._now()
        self.documents[document_id] = doc.model_copy(
            update={"status": "deleted", "deleted_at": deleted_at, "updated_at": self._now()}
        )
        return SoftDeleteDocumentResponse(
            document_id=document_id,
            status="deleted",
            deleted_at=deleted_at,
            blobs_preserved=True,
        )

    def claim_next_parse_job(self, lease_seconds: int) -> ClaimedParseJob | None:
        now = self._now()
        for jid, j in list(self.parse_jobs.items()):
            if j.status == "running" and j.lease_expires_at and j.lease_expires_at < now:
                if j.attempts < j.max_attempts:
                    self.parse_jobs[jid] = j.model_copy(update={"status": "queued", "lease_expires_at": None})
                else:
                    self.parse_jobs[jid] = j.model_copy(
                        update={"status": "failed", "error_code": "PARSE_LEASE_EXPIRED", "finished_at": now}
                    )
        queued = sorted(
            [j for j in self.parse_jobs.values() if j.status == "queued"],
            key=lambda j: j.created_at,
        )
        if not queued:
            return None
        job = queued[0]
        updated = job.model_copy(
            update={
                "status": "running",
                "stage": "parsing",
                "attempts": job.attempts + 1,
                "lease_expires_at": now + timedelta(seconds=lease_seconds),
                "started_at": job.started_at or now,
            }
        )
        self.parse_jobs[job.id] = updated
        ver = self.versions[job.document_version_id]
        self.versions[ver.id] = ver.model_copy(update={"parse_status": "parsing", "parse_error": None})
        return ClaimedParseJob(
            job_id=job.id,
            document_version_id=ver.id,
            parser_id=job.parser_id,
            blob_relpath=ver.blob_relpath,
            sha256=ver.sha256,
            attempts=updated.attempts,
            max_attempts=updated.max_attempts,
        )

    def complete_parse_job(self, job_id: UUID, result: ParseResultPayload) -> None:
        job = self.parse_jobs.get(job_id)
        if job is None:
            return
        ver_id = job.document_version_id
        sec_map: dict[int, UUID] = {}
        stored_secs: list[DocumentSectionOut] = []
        for s in result.sections:
            sid = uuid7()
            sec_map[s.order_index] = sid
            stored_secs.append(
                DocumentSectionOut(
                    id=sid,
                    document_version_id=ver_id,
                    parent_id=sec_map.get(s.parent_order_index) if s.parent_order_index is not None else None,
                    level=s.level,
                    order_index=s.order_index,
                    title=s.title,
                    page_start=s.page_start,
                    page_end=s.page_end,
                )
            )
        stored_blks: list[DocumentBlockOut] = []
        for b in result.blocks:
            stored_blks.append(
                DocumentBlockOut(
                    id=uuid7(),
                    document_version_id=ver_id,
                    section_id=sec_map.get(b.section_order_index) if b.section_order_index is not None else None,
                    order_index=b.order_index,
                    block_type=b.block_type,  # type: ignore[arg-type]
                    label=b.label,
                    content_md=b.content_md,
                    content_plain=b.content_plain,
                    table_html=b.table_html,
                    page_start=b.page_start,
                    page_end=b.page_end,
                    bboxes=[PageBBox.model_validate(x) for x in b.bboxes] if b.bboxes else None,
                    token_estimate=b.token_estimate,
                )
            )
        self.sections[ver_id] = stored_secs
        self.blocks[ver_id] = stored_blks
        ver = self.versions[ver_id]
        self.versions[ver_id] = ver.model_copy(
            update={
                "parse_status": result.parse_status,
                "parser_name": result.parser_name,
                "parser_version": result.parser_version,
                "fallback_to_pages": result.fallback_to_pages,
                "page_count": result.page_count,
                "parse_quality": result.parse_quality,
                "parse_error": result.parse_error,
            }
        )
        self.parse_jobs[job_id] = job.model_copy(
            update={
                "status": "succeeded",
                "stage": "completed",
                "progress_current": result.page_count or 1,
                "progress_total": result.page_count or 1,
                "finished_at": self._now(),
            }
        )

    def fail_parse_job(self, job_id: UUID, *, error_code: str, error_message: str) -> None:
        job = self.parse_jobs.get(job_id)
        if job is None:
            return
        self.parse_jobs[job_id] = job.model_copy(
            update={
                "status": "failed",
                "stage": "failed",
                "error_code": error_code,
                "error_message": error_message,
                "finished_at": self._now(),
            }
        )
        ver = self.versions[job.document_version_id]
        self.versions[ver.id] = ver.model_copy(update={"parse_status": "failed", "parse_error": error_message})

    # --- Experiments, Runs, Revisions & Comparison ---

    def _hydrate_run(self, run: ExperimentRunOut) -> ExperimentRunOut:
        res_list = sorted(
            [r.to_out() for r in self.results.values() if r.experiment_run_id == run.id],
            key=lambda r: (r.metric_name, r.protocol_key),
        )
        return run.model_copy(
            update={
                "missing_conditions": compute_missing_conditions(
                    dataset_name=run.dataset_name,
                    eval_split=run.eval_split,
                    eval_protocol=run.eval_protocol,
                    model_backbone=run.model_backbone,
                    seed=run.seed,
                ),
                "results": res_list,
            }
        )

    def create_experiment(self, space_id: UUID, req: ExperimentCreate) -> ExperimentOut:
        self.get_space(space_id)
        for existing in self.experiments.values():
            if existing.space_id == space_id and existing.code == req.code:
                raise RepositoryError(409, "EXPERIMENT_CODE_EXISTS", f"Code {req.code} exists")
        now = self._now()
        exp = ExperimentOut(
            id=uuid7(),
            space_id=space_id,
            code=req.code,
            name=req.name,
            purpose=req.purpose,
            linked_version_id=req.linked_version_id,
            changed_variables=req.changed_variables,
            controlled_conditions=req.controlled_conditions,
            status="active",
            runs=[],
            created_at=now,
            updated_at=now,
        )
        self.experiments[exp.id] = exp
        return exp

    def list_experiments(self, space_id: UUID) -> list[ExperimentOut]:
        self.get_space(space_id)
        out: list[ExperimentOut] = []
        for exp in sorted(
            [e for e in self.experiments.values() if e.space_id == space_id],
            key=lambda e: (e.code, e.created_at),
        ):
            runs = sorted(
                [self._hydrate_run(r) for r in self.exp_runs.values() if r.experiment_id == exp.id],
                key=lambda r: r.run_number,
            )
            out.append(exp.model_copy(update={"runs": runs}))
        return out

    def create_experiment_run(
        self, experiment_id: UUID, req: ExperimentRunCreate
    ) -> ExperimentRunOut:
        exp = self.experiments.get(experiment_id)
        if exp is None:
            raise RepositoryError(404, "EXPERIMENT_NOT_FOUND", f"Experiment {experiment_id} not found")
        existing_nums = [r.run_number for r in self.exp_runs.values() if r.experiment_id == experiment_id]
        run_number = max(existing_nums, default=0) + 1
        now = self._now()
        run = ExperimentRunOut(
            id=uuid7(),
            experiment_id=experiment_id,
            experiment_code=exp.code,
            experiment_name=exp.name,
            space_id=exp.space_id,
            run_number=run_number,
            label=req.label,
            run_status=req.run_status,
            dataset_name=req.dataset_name,
            eval_split=req.eval_split,
            eval_protocol=req.eval_protocol,
            model_backbone=req.model_backbone,
            code_version=req.code_version,
            seed=req.seed,
            train_config=req.train_config,
            log_ref=req.log_ref,
            notes=req.notes,
            missing_conditions=[],
            results=[],
            created_at=now,
            updated_at=now,
        )
        self.exp_runs[run.id] = run
        return self._hydrate_run(run)

    def patch_experiment_run(self, run_id: UUID, req: ExperimentRunPatch) -> ExperimentRunOut:
        run = self.exp_runs.get(run_id)
        if run is None:
            raise RepositoryError(404, "RUN_NOT_FOUND", f"Run {run_id} not found")
        updates = req.model_dump(exclude_unset=True)
        updates["updated_at"] = self._now()
        updated = run.model_copy(update=updates)
        self.exp_runs[run_id] = updated
        return self._hydrate_run(updated)

    def get_experiment_run(self, run_id: UUID) -> ExperimentRunOut:
        run = self.exp_runs.get(run_id)
        if run is None:
            raise RepositoryError(404, "RUN_NOT_FOUND", f"Run {run_id} not found")
        return self._hydrate_run(run)

    def _graph_state(
        self, space_id: UUID
    ) -> tuple[dict[UUID, NoteCurrentState], dict[UUID, ResultCurrentState]]:
        results_map: dict[UUID, ResultCurrentState] = {}
        for res in self.results.values():
            if res.space_id != space_id:
                continue
            run = self.exp_runs[res.experiment_run_id]
            latest = res.revisions[-1]
            results_map[res.id] = ResultCurrentState(
                result_id=res.id,
                label=f"{run.experiment_code} 第 {run.run_number} 次 {res.metric_name}",
                current_revision=res.current_revision,
                status=latest.status,
                value_display=latest.value_display,
            )

        notes_map: dict[UUID, NoteCurrentState] = {}
        for note in self.notes.values():
            if note.space_id != space_id:
                continue
            latest = note.revisions[-1]
            deps = tuple(
                DependencySnapshotItem(
                    target_kind=lk.target_kind,
                    target_id=lk.target_id,
                    target_revision=lk.target_revision,
                    document_version_id=lk.document_version_id,
                    quote=lk.quote,
                )
                for lk in latest.links
                if lk.relation == "depends_on"
            )
            notes_map[note.id] = NoteCurrentState(
                note_id=note.id,
                title=latest.title,
                kind=note.kind,
                current_revision=note.current_revision,
                status=latest.status,
                depends_on=deps,
            )
        return notes_map, results_map

    def _find_affected_notes(self, space_id: UUID, result_id: UUID) -> list[AffectedNoteSummary]:
        notes_map, results_map = self._graph_state(space_id)
        affected: list[AffectedNoteSummary] = []
        for note_id, state in notes_map.items():
            issues = evaluate_note_dependency_issues(note_id, notes_map, results_map)
            matching = [i for i in issues if i.target_kind == "experiment_result" and i.target_id == result_id]
            if matching:
                affected.append(
                    AffectedNoteSummary(
                        note_id=note_id,
                        title=state.title,
                        kind=state.kind,
                        current_revision=state.current_revision,
                        path=matching[0].path,
                    )
                )
        return affected

    def upsert_experiment_result(
        self, run_id: UUID, req: ExperimentResultUpsertRequest
    ) -> ResultMutationResponse:
        run = self.exp_runs.get(run_id)
        if run is None:
            raise RepositoryError(404, "RUN_NOT_FOUND", f"Run {run_id} not found")
        space_id = run.space_id
        req_hash = canonical_request_hash(req.model_dump(mode="json"))

        op_key = (space_id, req.operation_id)
        if op_key in self.result_ops:
            prev_res_id, prev_rev_num, prev_hash = self.result_ops[op_key]
            if prev_hash != req_hash:
                raise RepositoryError(409, "IDEMPOTENCY_CONFLICT", "operation_id payload mismatch")
            stored = self.results[prev_res_id]
            rev_out = stored.revisions[prev_rev_num - 1]
            return ResultMutationResponse(
                result=stored.to_out(),
                revision=rev_out,
                idempotent_replay=True,
                affected_notes=[],
            )

        existing = next(
            (
                r
                for r in self.results.values()
                if r.experiment_run_id == run_id
                and r.metric_name == req.metric_name
                and r.protocol_key == req.protocol_key
            ),
            None,
        )
        ver_status = "log_attached" if (req.log_ref and req.log_ref.strip()) else "unverified"
        now = self._now()

        if existing is None:
            if req.expected_revision is not None:
                raise RepositoryError(409, "REVISION_CONFLICT", "Metric does not exist yet")
            records_rev = self._bump_records_revision(space_id)
            res_id = uuid7()
            rev_out = ExperimentResultRevisionOut(
                result_id=res_id,
                revision=1,
                space_id=space_id,
                records_revision=records_rev,
                operation_id=req.operation_id,
                action="create",
                status="active",
                value_numeric=str(req.value_numeric),
                value_display=req.resolved_display(),
                unit=req.unit,
                direction=req.direction,
                verification_status=ver_status,
                log_ref=req.log_ref,
                source_type=req.source_type,
                reason=req.reason,
                created_at=now,
            )
            stored = _StoredResult(
                id=res_id,
                experiment_run_id=run_id,
                space_id=space_id,
                metric_name=req.metric_name,
                protocol_key=req.protocol_key,
                created_at=now,
                revisions=[rev_out],
            )
            self.results[res_id] = stored
            self.result_ops[op_key] = (res_id, 1, req_hash)
            return ResultMutationResponse(
                result=stored.to_out(),
                revision=rev_out,
                idempotent_replay=False,
                affected_notes=[],
            )

        if req.expected_revision is None or req.expected_revision != existing.current_revision:
            raise RepositoryError(
                409,
                "REVISION_CONFLICT",
                f"Expected revision {req.expected_revision}, got {existing.current_revision}",
                details={
                    "result_id": str(existing.id),
                    "current_revision": existing.current_revision,
                    "current_value_display": existing.revisions[-1].value_display,
                    "current_status": existing.revisions[-1].status,
                },
            )
        records_rev = self._bump_records_revision(space_id)
        next_rev = existing.current_revision + 1
        rev_out = ExperimentResultRevisionOut(
            result_id=existing.id,
            revision=next_rev,
            space_id=space_id,
            records_revision=records_rev,
            operation_id=req.operation_id,
            action="correct",
            status="active",
            value_numeric=str(req.value_numeric),
            value_display=req.resolved_display(),
            unit=req.unit,
            direction=req.direction,
            verification_status=ver_status,
            log_ref=req.log_ref,
            source_type=req.source_type,
            reason=req.reason,
            created_at=now,
        )
        existing.revisions.append(rev_out)
        self.result_ops[op_key] = (existing.id, next_rev, req_hash)
        return ResultMutationResponse(
            result=existing.to_out(),
            revision=rev_out,
            idempotent_replay=False,
            affected_notes=self._find_affected_notes(space_id, existing.id),
        )

    def withdraw_experiment_result(
        self, result_id: UUID, req: ExperimentResultWithdrawRequest
    ) -> ResultMutationResponse:
        stored = self.results.get(result_id)
        if stored is None:
            raise RepositoryError(404, "RESULT_NOT_FOUND", f"Result {result_id} not found")
        space_id = stored.space_id
        req_hash = canonical_request_hash(req.model_dump(mode="json"))
        op_key = (space_id, req.operation_id)
        if op_key in self.result_ops:
            prev_res_id, prev_rev_num, prev_hash = self.result_ops[op_key]
            if prev_hash != req_hash:
                raise RepositoryError(409, "IDEMPOTENCY_CONFLICT", "operation_id payload mismatch")
            prev_stored = self.results[prev_res_id]
            return ResultMutationResponse(
                result=prev_stored.to_out(),
                revision=prev_stored.revisions[prev_rev_num - 1],
                idempotent_replay=True,
                affected_notes=self._find_affected_notes(space_id, result_id),
            )
        if req.expected_revision != stored.current_revision:
            raise RepositoryError(
                409,
                "REVISION_CONFLICT",
                f"Expected revision {req.expected_revision}, got {stored.current_revision}",
            )
        prev = stored.revisions[-1]
        records_rev = self._bump_records_revision(space_id)
        next_rev = stored.current_revision + 1
        rev_out = ExperimentResultRevisionOut(
            result_id=result_id,
            revision=next_rev,
            space_id=space_id,
            records_revision=records_rev,
            operation_id=req.operation_id,
            action="withdraw",
            status="withdrawn",
            value_numeric=prev.value_numeric,
            value_display=prev.value_display,
            unit=prev.unit,
            direction=prev.direction,
            verification_status=prev.verification_status,
            log_ref=prev.log_ref,
            source_type="workspace_ui",
            reason=req.reason,
            created_at=self._now(),
        )
        stored.revisions.append(rev_out)
        self.result_ops[op_key] = (result_id, next_rev, req_hash)
        return ResultMutationResponse(
            result=stored.to_out(),
            revision=rev_out,
            idempotent_replay=False,
            affected_notes=self._find_affected_notes(space_id, result_id),
        )

    def list_result_revisions(self, result_id: UUID) -> list[ExperimentResultRevisionOut]:
        stored = self.results.get(result_id)
        if stored is None:
            raise RepositoryError(404, "RESULT_NOT_FOUND", f"Result {result_id} not found")
        return list(stored.revisions)

    def compare_runs(
        self, baseline_run_id: UUID, candidate_run_id: UUID
    ) -> CompareRunsResponse:
        baseline = self.get_experiment_run(baseline_run_id)
        candidate = self.get_experiment_run(candidate_run_id)
        space = self.get_space(baseline.space_id)
        return compare_experiment_runs(baseline, candidate, space.records_revision)

    # --- Notes & Drafts ---

    def _hydrate_note(self, note: _StoredNote) -> ResearchNoteOut:
        notes_map, results_map = self._graph_state(note.space_id)
        issues = evaluate_note_dependency_issues(note.id, notes_map, results_map)
        return ResearchNoteOut(
            id=note.id,
            space_id=note.space_id,
            kind=note.kind,  # type: ignore[arg-type]
            current_revision=note.current_revision,
            created_at=note.created_at,
            latest=note.revisions[-1],
            needs_review=len(issues) > 0,
            stale_issues=issues,
        )

    def create_note(self, space_id: UUID, req: ResearchNoteCreate) -> ResearchNoteOut:
        self.get_space(space_id)
        req_hash = canonical_request_hash(req.model_dump(mode="json"))
        op_key = (space_id, req.operation_id)
        if op_key in self.note_ops:
            prev_id, _, prev_hash = self.note_ops[op_key]
            if prev_hash != req_hash:
                raise RepositoryError(409, "IDEMPOTENCY_CONFLICT", "operation_id payload mismatch")
            return self._hydrate_note(self.notes[prev_id])

        records_rev = self._bump_records_revision(space_id)
        now = self._now()
        note_id = uuid7()
        links = [
            DependencyLinkOut(
                id=uuid7(),
                note_id=note_id,
                note_revision=1,
                relation=lk.relation,
                target_kind=lk.target_kind,
                target_id=lk.target_id,
                target_revision=lk.target_revision,
                document_version_id=lk.document_version_id,
                quote=lk.quote,
            )
            for lk in req.links
        ]
        rev = ResearchNoteRevisionOut(
            note_id=note_id,
            revision=1,
            space_id=space_id,
            records_revision=records_rev,
            operation_id=req.operation_id,
            action="create",
            status="active",
            information_type=req.information_type,
            title=req.title,
            body_md=req.body_md,
            scope_note=req.scope_note,
            source_type="workspace_ui",
            reason=req.reason,
            links=links,
            created_at=now,
        )
        stored = _StoredNote(id=note_id, space_id=space_id, kind=req.kind, created_at=now, revisions=[rev])
        self.notes[note_id] = stored
        self.note_ops[op_key] = (note_id, 1, req_hash)
        return self._hydrate_note(stored)

    def add_note_revision(
        self, note_id: UUID, req: ResearchNoteRevisionCreate
    ) -> ResearchNoteOut:
        stored = self.notes.get(note_id)
        if stored is None:
            raise RepositoryError(404, "NOTE_NOT_FOUND", f"Note {note_id} not found")
        space_id = stored.space_id
        req_hash = canonical_request_hash(req.model_dump(mode="json"))
        op_key = (space_id, req.operation_id)
        if op_key in self.note_ops:
            prev_id, _, prev_hash = self.note_ops[op_key]
            if prev_hash != req_hash:
                raise RepositoryError(409, "IDEMPOTENCY_CONFLICT", "operation_id payload mismatch")
            return self._hydrate_note(self.notes[prev_id])
        if req.expected_revision != stored.current_revision:
            raise RepositoryError(409, "REVISION_CONFLICT", "Note revision mismatch")
        prev = stored.revisions[-1]
        next_rev = stored.current_revision + 1
        records_rev = self._bump_records_revision(space_id)
        new_links = (
            [
                DependencyLinkOut(
                    id=uuid7(),
                    note_id=note_id,
                    note_revision=next_rev,
                    relation=lk.relation,
                    target_kind=lk.target_kind,
                    target_id=lk.target_id,
                    target_revision=lk.target_revision,
                    document_version_id=lk.document_version_id,
                    quote=lk.quote,
                )
                for lk in req.links
            ]
            if req.links is not None
            else [lk.model_copy(update={"id": uuid7(), "note_revision": next_rev}) for lk in prev.links]
        )
        rev = ResearchNoteRevisionOut(
            note_id=note_id,
            revision=next_rev,
            space_id=space_id,
            records_revision=records_rev,
            operation_id=req.operation_id,
            action=req.action,
            status="withdrawn" if req.action == "withdraw" else "active",
            information_type=prev.information_type,
            title=req.title if req.title is not None else prev.title,
            body_md=req.body_md if req.body_md is not None else prev.body_md,
            scope_note=req.scope_note if req.scope_note is not None else prev.scope_note,
            source_type="workspace_ui",
            reason=req.reason,
            links=new_links,
            created_at=self._now(),
        )
        stored.revisions.append(rev)
        self.note_ops[op_key] = (note_id, next_rev, req_hash)
        return self._hydrate_note(stored)

    def list_notes(self, space_id: UUID) -> list[ResearchNoteOut]:
        self.get_space(space_id)
        return sorted(
            [self._hydrate_note(n) for n in self.notes.values() if n.space_id == space_id],
            key=lambda n: n.created_at,
            reverse=True,
        )

    def list_drafts(self, space_id: UUID, *, status: str | None = None) -> list[ResearchDraftOut]:
        self.get_space(space_id)
        return sorted(
            [
                d
                for d in self.drafts.values()
                if d.space_id == space_id and (status is None or d.status == status)
            ],
            key=lambda d: d.created_at,
            reverse=True,
        )

    def confirm_draft(self, draft_id: UUID, req: DraftConfirmRequest) -> DraftConfirmResponse:
        draft = self.drafts.get(draft_id)
        if draft is None:
            raise RepositoryError(404, "DRAFT_NOT_FOUND", f"Draft {draft_id} not found")
        if draft.status == "confirmed":
            if draft.operation_id == req.operation_id and draft.receipt:
                note = self._hydrate_note(self.notes[UUID(str(draft.receipt["note_id"]))])
                return DraftConfirmResponse(draft=draft, note=note, idempotent_replay=True)
            raise RepositoryError(409, "DRAFT_ALREADY_RESOLVED", "Draft already confirmed")
        if draft.status != "pending":
            raise RepositoryError(409, "DRAFT_NOT_PENDING", f"Draft status is {draft.status}")

        notes_map, results_map = self._graph_state(draft.space_id)
        issues = evaluate_draft_dependencies(draft.dependency_snapshot, notes_map, results_map)
        if issues:
            self.drafts[draft_id] = draft.model_copy(update={"status": "expired", "resolved_at": self._now()})
            raise RepositoryError(
                409,
                "STALE_DEPENDENCY",
                "草稿依赖的实验结果或上游判断已变更/撤回，无法直接确认",
                details={"issues": [i.model_dump(mode="json") for i in issues]},
            )

        now = self._now()
        records_rev = self._bump_records_revision(draft.space_id)
        note_id = uuid7()
        links = [
            DependencyLinkOut(
                id=uuid7(),
                note_id=note_id,
                note_revision=1,
                relation=lk.relation,
                target_kind=lk.target_kind,
                target_id=lk.target_id,
                target_revision=lk.target_revision,
                document_version_id=lk.document_version_id,
                quote=lk.quote,
            )
            for lk in draft.candidate.links
        ]
        rev = ResearchNoteRevisionOut(
            note_id=note_id,
            revision=1,
            space_id=draft.space_id,
            records_revision=records_rev,
            operation_id=req.operation_id,
            action="create",
            status="active",
            information_type=draft.candidate.information_type,
            title=req.title if req.title is not None else draft.candidate.title,
            body_md=req.body_md if req.body_md is not None else draft.candidate.body_md,
            scope_note=req.scope_note if req.scope_note is not None else draft.candidate.scope_note,
            source_type="confirmed_draft",
            source_draft_id=draft_id,
            source_run_id=draft.run_id,
            reason=req.reason,
            links=links,
            created_at=now,
        )
        stored = _StoredNote(
            id=note_id, space_id=draft.space_id, kind=draft.draft_kind, created_at=now, revisions=[rev]
        )
        self.notes[note_id] = stored
        receipt = {"note_id": str(note_id), "note_revision": 1, "records_revision": records_rev}
        updated_draft = draft.model_copy(
            update={
                "status": "confirmed",
                "operation_id": req.operation_id,
                "receipt": receipt,
                "resolved_at": now,
            }
        )
        self.drafts[draft_id] = updated_draft
        return DraftConfirmResponse(
            draft=updated_draft,
            note=self._hydrate_note(stored),
            idempotent_replay=False,
        )

    def dismiss_draft(self, draft_id: UUID) -> ResearchDraftOut:
        draft = self.drafts.get(draft_id)
        if draft is None:
            raise RepositoryError(404, "DRAFT_NOT_FOUND", f"Draft {draft_id} not found")
        if draft.status == "pending":
            draft = draft.model_copy(update={"status": "dismissed", "resolved_at": self._now()})
            self.drafts[draft_id] = draft
        return draft

    # --- Chat Sessions & Local-Codex Lease Runs ---

    def _reclaim_expired(self, session_id: UUID) -> None:
        now = self._now()
        for rid, run in list(self.chat_runs.items()):
            if (
                run.session_id == session_id
                and run.status == "running"
                and run.lease_expires_at is not None
                and run.lease_expires_at < now
            ):
                self.chat_runs[rid] = run.model_copy(
                    update={
                        "status": "failed",
                        "execution_generation": run.execution_generation + 1,
                        "error_code": "CLIENT_LEASE_EXPIRED",
                        "error_message": "客户端本机推理租约已超时未续期，服务器已自动解锁会话",
                        "completed_at": now,
                    }
                )

    def _resolve_scope(
        self, space_id: UUID, session_id: UUID, scope: RunInputScopeRequest
    ) -> tuple[
        list[PaperExcerptOut],
        list[DocumentBlockOut],
        list[ExperimentRunOut],
        ExperimentRunOut | None,
        ExperimentRunOut | None,
        list[HistoryMessageBrief],
    ]:
        excerpts = [
            self.excerpts[eid]
            for eid in scope.excerpt_ids
            if eid in self.excerpts and self.excerpts[eid].space_id == space_id
        ]
        blocks = self.get_blocks_by_ids(scope.block_ids)
        run_ids = list(
            dict.fromkeys(
                [
                    *scope.run_ids,
                    *([scope.compare_baseline_run_id] if scope.compare_baseline_run_id else []),
                    *([scope.compare_candidate_run_id] if scope.compare_candidate_run_id else []),
                ]
            )
        )
        runs = [self.get_experiment_run(rid) for rid in run_ids if rid in self.exp_runs]
        runs_map = {r.id: r for r in runs}
        baseline = runs_map.get(scope.compare_baseline_run_id) if scope.compare_baseline_run_id else None
        candidate = runs_map.get(scope.compare_candidate_run_id) if scope.compare_candidate_run_id else None
        msgs = self.messages.get(session_id, [])
        history = [
            HistoryMessageBrief(id=m.id, sequence=m.sequence, role=m.role, content_text=m.content_text)
            for m in (msgs[-scope.history_limit :] if scope.history_limit > 0 else [])
        ]
        return excerpts, blocks, runs, baseline, candidate, history

    def create_session(self, space_id: UUID, req: ChatSessionCreate) -> ChatSessionOut:
        self.get_space(space_id)
        now = self._now()
        sess = ChatSessionOut(
            id=uuid7(),
            space_id=space_id,
            title=req.title,
            created_at=now,
            updated_at=now,
            active_run_id=None,
        )
        self.sessions[sess.id] = sess
        self.messages[sess.id] = []
        return sess

    def list_sessions(self, space_id: UUID) -> list[ChatSessionOut]:
        self.get_space(space_id)
        out: list[ChatSessionOut] = []
        for s in sorted(
            [x for x in self.sessions.values() if x.space_id == space_id],
            key=lambda x: x.updated_at,
            reverse=True,
        ):
            self._reclaim_expired(s.id)
            active = next(
                (r.id for r in self.chat_runs.values() if r.session_id == s.id and r.status in ("queued", "running")),
                None,
            )
            out.append(s.model_copy(update={"active_run_id": active}))
        return out

    def _hydrate_msg(self, space_id: UUID, msg: ChatMessageOut) -> ChatMessageOut:
        notes_map, results_map = self._graph_state(space_id)
        return msg.model_copy(update={"stale_basis": compute_stale_basis(msg.basis_refs, results_map, notes_map)})

    def get_session_detail(self, session_id: UUID) -> SessionDetailResponse:
        sess = self.sessions.get(session_id)
        if sess is None:
            raise RepositoryError(404, "SESSION_NOT_FOUND", f"Session {session_id} not found")
        self._reclaim_expired(session_id)
        runs = sorted(
            [r for r in self.chat_runs.values() if r.session_id == session_id],
            key=lambda r: r.created_at,
            reverse=True,
        )
        active = next((r.id for r in runs if r.status in ("queued", "running")), None)
        msgs = [self._hydrate_msg(sess.space_id, m) for m in self.messages.get(session_id, [])]
        drafts = sorted(
            [d for d in self.drafts.values() if d.session_id == session_id],
            key=lambda d: d.created_at,
            reverse=True,
        )
        return SessionDetailResponse(
            session=sess.model_copy(update={"active_run_id": active}),
            messages=msgs,
            runs=runs,
            drafts=drafts,
        )

    def preview_run(self, session_id: UUID, req: RunPreviewRequest) -> RunPreviewResponse:
        sess = self.sessions.get(session_id)
        if sess is None:
            raise RepositoryError(404, "SESSION_NOT_FOUND", f"Session {session_id} not found")
        space = self.get_space(sess.space_id)
        excerpts, blocks, runs, baseline, candidate, history = self._resolve_scope(
            space.id, session_id, req.scope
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
        sess = self.sessions.get(session_id)
        if sess is None:
            raise RepositoryError(404, "SESSION_NOT_FOUND", f"Session {session_id} not found")
        space = self.get_space(sess.space_id)
        self._reclaim_expired(session_id)

        for existing in self.chat_runs.values():
            if existing.session_id == session_id and existing.client_request_id == req.client_request_id:
                return RunPrepareResponse(
                    run_id=existing.id,
                    session_id=session_id,
                    user_message_id=existing.user_message_id,
                    status=existing.status,
                    execution_generation=existing.execution_generation,
                    lease_expires_at=existing.lease_expires_at or self._now(),
                    accepted_records_revision=existing.accepted_records_revision,
                    analysis_records_revision=existing.analysis_records_revision,
                    idempotent_replay=True,
                    locked_bundle=self.chat_bundles[existing.id],
                    output_json_schema=build_codex_output_json_schema(),
                    max_tool_calls=6,
                )

        if any(
            r.session_id == session_id and r.status in ("queued", "running")
            for r in self.chat_runs.values()
        ):
            raise RepositoryError(409, "ACTIVE_RUN_EXISTS", "当前会话已有正在进行的分析")

        excerpts, blocks, runs, baseline, candidate, history = self._resolve_scope(
            space.id, session_id, req.scope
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
        now = self._now()
        seq = len(self.messages[session_id]) + 1
        user_msg = ChatMessageOut(
            id=uuid7(),
            session_id=session_id,
            sequence=seq,
            role="user",
            content_text=req.prompt,
            created_at=now,
        )
        self.messages[session_id].append(user_msg)
        run_id = uuid7()
        lease_until = now + timedelta(seconds=lease_seconds)
        run = ChatRunOut(
            id=run_id,
            session_id=session_id,
            space_id=space.id,
            client_request_id=req.client_request_id,
            execution_mode=req.execution_mode,
            status="running",
            execution_generation=1,
            lease_expires_at=lease_until,
            user_message_id=user_msg.id,
            accepted_records_revision=space.records_revision,
            analysis_records_revision=space.records_revision,
            input_scope={"request": req.scope.model_dump(mode="json")},
            route_snapshot=req.route.model_dump(mode="json"),
            created_at=now,
        )
        self.chat_runs[run_id] = run
        self.chat_bundles[run_id] = bundle
        self.sessions[session_id] = sess.model_copy(update={"updated_at": now})
        return RunPrepareResponse(
            run_id=run_id,
            session_id=session_id,
            user_message_id=user_msg.id,
            status="running",
            execution_generation=1,
            lease_expires_at=lease_until,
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
        run = self.chat_runs.get(run_id)
        if run is None or run.status != "running" or run.execution_generation != req.execution_generation:
            raise RepositoryError(409, "STALE_GENERATION", "Run generation mismatch or not running")
        lease_until = self._now() + timedelta(seconds=lease_seconds)
        self.chat_runs[run_id] = run.model_copy(update={"lease_expires_at": lease_until})
        return RunHeartbeatResponse(
            run_id=run_id,
            execution_generation=run.execution_generation,
            lease_expires_at=lease_until,
            status="running",
        )

    def complete_run(self, run_id: UUID, req: RunCompleteRequest) -> RunCompleteResponse:
        run = self.chat_runs.get(run_id)
        if run is None:
            raise RepositoryError(404, "RUN_NOT_FOUND", f"Run {run_id} not found")
        if run.status != "running" or run.execution_generation != req.execution_generation:
            raise RepositoryError(409, "STALE_GENERATION", "Stale execution_generation")
        bundle = self.chat_bundles[run_id]
        allowed_vers = set(bundle.allowed_document_version_ids)
        blocks_by_version = {v: list(self.blocks.get(v, [])) for v in allowed_vers}
        try:
            verified = verify_and_normalize_completion(
                structured_output=req.structured_output,
                raw_text=req.raw_text,
                allowed_version_ids=allowed_vers,
                excerpts_by_id={e.id: e for e in bundle.excerpts},
                blocks_by_id={b.id: b for b in bundle.blocks},
                blocks_by_version=blocks_by_version,
                runs=bundle.experiment_runs,
                comparability=bundle.comparison.comparability if bundle.comparison else None,
            )
        except ValueError as exc:
            raise RepositoryError(422, "INVALID_COMPLETION_OUTPUT", str(exc)) from exc

        now = self._now()
        assistant_msg_id = uuid7()
        created_drafts: list[ResearchDraftOut] = []
        draft_ids: list[UUID] = []
        for spec in verified.draft_specs:
            did = uuid7()
            draft_ids.append(did)
            draft = ResearchDraftOut(
                id=did,
                space_id=run.space_id,
                session_id=run.session_id,
                run_id=run_id,
                message_id=assistant_msg_id,
                draft_kind=spec.draft_kind,  # type: ignore[arg-type]
                dependency_snapshot=spec.dependency_snapshot,
                candidate=spec.candidate,
                status="pending",
                created_at=now,
            )
            self.drafts[did] = draft
            created_drafts.append(draft)

        seq = len(self.messages[run.session_id]) + 1
        assistant_msg = ChatMessageOut(
            id=assistant_msg_id,
            session_id=run.session_id,
            sequence=seq,
            role="assistant",
            content_text=verified.content_text,
            blocks=verified.blocks,
            basis_refs=verified.basis_refs,
            draft_ids=draft_ids,
            warnings=verified.warnings,
            created_at=now,
        )
        self.messages[run.session_id].append(assistant_msg)
        updated_run = run.model_copy(
            update={
                "status": "succeeded",
                "assistant_message_id": assistant_msg_id,
                "usage": req.usage,
                "completed_at": now,
            }
        )
        self.chat_runs[run_id] = updated_run
        return RunCompleteResponse(
            run=updated_run,
            message=self._hydrate_msg(run.space_id, assistant_msg),
            drafts=created_drafts,
            warnings=verified.warnings,
        )

    def fail_run(self, run_id: UUID, req: RunFailRequest) -> ChatRunOut:
        run = self.chat_runs.get(run_id)
        if run is None or run.status != "running" or run.execution_generation != req.execution_generation:
            raise RepositoryError(409, "STALE_GENERATION", "Run generation mismatch or not running")
        updated = run.model_copy(
            update={
                "status": "failed",
                "error_code": req.error_code,
                "error_message": req.error_message,
                "usage": req.usage,
                "completed_at": self._now(),
            }
        )
        self.chat_runs[run_id] = updated
        return updated

    def cancel_run(self, run_id: UUID) -> RunCancelResponse:
        run = self.chat_runs.get(run_id)
        if run is None:
            raise RepositoryError(404, "RUN_NOT_FOUND", f"Run {run_id} not found")
        if run.status in ("queued", "running"):
            now = self._now()
            updated = run.model_copy(
                update={
                    "status": "cancelled",
                    "execution_generation": run.execution_generation + 1,
                    "cancelled_at": now,
                }
            )
            self.chat_runs[run_id] = updated
            return RunCancelResponse(
                run_id=run_id,
                status="cancelled",
                execution_generation=updated.execution_generation,
                cancelled_at=now,
            )
        return RunCancelResponse(
            run_id=run_id,
            status=run.status,
            execution_generation=run.execution_generation,
            cancelled_at=run.cancelled_at,
        )

    def get_chat_message(self, message_id: UUID) -> ChatMessageOut:
        for sid, msgs in self.messages.items():
            for m in msgs:
                if m.id == message_id:
                    return self._hydrate_msg(self.sessions[sid].space_id, m)
        raise RepositoryError(404, "MESSAGE_NOT_FOUND", f"Message {message_id} not found")
