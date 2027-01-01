from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol
from uuid import UUID

from xixi_server.schemas.chat import (
    ChatMessageOut,
    ChatRunOut,
    ChatSessionCreate,
    ChatSessionOut,
    RunCancelResponse,
    RunCompleteRequest,
    RunCompleteResponse,
    RunFailRequest,
    RunHeartbeatRequest,
    RunHeartbeatResponse,
    RunPrepareRequest,
    RunPrepareResponse,
    RunPreviewRequest,
    RunPreviewResponse,
    SessionDetailResponse,
)
from xixi_server.schemas.common import (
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
    DocumentVersionOut,
    PaperExcerptCreate,
    PaperExcerptOut,
    ParseJobOut,
    SearchBlocksRequest,
    SearchBlocksResponse,
    SoftDeleteDocumentResponse,
)
from xixi_server.schemas.experiments import (
    CompareRunsResponse,
    ExperimentCreate,
    ExperimentOut,
    ExperimentResultRevisionOut,
    ExperimentResultUpsertRequest,
    ExperimentResultWithdrawRequest,
    ExperimentRunCreate,
    ExperimentRunOut,
    ExperimentRunPatch,
    ResultMutationResponse,
)
from xixi_server.schemas.notes import (
    DraftConfirmRequest,
    DraftConfirmResponse,
    ResearchDraftOut,
    ResearchNoteCreate,
    ResearchNoteOut,
    ResearchNoteRevisionCreate,
)


class RepositoryError(RuntimeError):
    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details or {}


@dataclass
class ParsedSectionInput:
    order_index: int
    level: int
    title: str
    page_start: int
    page_end: int
    parent_order_index: int | None = None


@dataclass
class ParsedBlockInput:
    order_index: int
    section_order_index: int | None
    block_type: str
    label: str | None
    content_md: str
    content_plain: str
    table_html: str | None
    page_start: int
    page_end: int
    bboxes: list[dict[str, Any]] | None
    token_estimate: int


@dataclass
class ParseResultPayload:
    parse_status: str
    parser_name: str
    parser_version: str
    fallback_to_pages: bool
    page_count: int | None
    parse_quality: dict[str, Any]
    sections: list[ParsedSectionInput]
    blocks: list[ParsedBlockInput]
    parse_error: str | None = None


@dataclass
class ClaimedParseJob:
    job_id: UUID
    document_version_id: UUID
    parser_id: str
    blob_relpath: str
    sha256: str
    attempts: int
    max_attempts: int


class XixiRepository(Protocol):
    def check_health(self) -> tuple[bool, str]: ...
    def ensure_default_space(self, slug: str, name: str, goal: str) -> ResearchSpaceOut: ...
    def get_space(self, space_id: UUID) -> ResearchSpaceOut: ...
    def get_view_state(self, space_id: UUID) -> WorkspaceViewStateOut: ...
    def put_view_state(
        self, space_id: UUID, payload: WorkspaceViewStateUpdate
    ) -> WorkspaceViewStateOut: ...

    # Documents & Parsing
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
    ) -> DocumentImportResponse: ...
    def list_documents(
        self, space_id: UUID, *, include_deleted: bool = False
    ) -> list[DocumentOut]: ...
    def get_document_version(self, version_id: UUID) -> DocumentVersionOut: ...
    def get_document_outline(self, version_id: UUID) -> DocumentOutlineResponse: ...
    def get_document_blocks(
        self,
        version_id: UUID,
        *,
        section_id: UUID | None = None,
        page: int | None = None,
        around_block_id: UUID | None = None,
        radius: int = 2,
    ) -> DocumentBlocksResponse: ...
    def get_blocks_by_ids(self, block_ids: list[UUID]) -> list[DocumentBlockOut]: ...
    def search_blocks(
        self, space_id: UUID, req: SearchBlocksRequest
    ) -> SearchBlocksResponse: ...
    def create_excerpt(
        self, space_id: UUID, req: PaperExcerptCreate
    ) -> PaperExcerptOut: ...
    def list_excerpts(
        self, space_id: UUID, *, document_version_id: UUID | None = None
    ) -> list[PaperExcerptOut]: ...
    def enqueue_reparse(self, version_id: UUID, parser_id: str) -> ParseJobOut: ...
    def soft_delete_document(self, document_id: UUID) -> SoftDeleteDocumentResponse: ...
    def claim_next_parse_job(self, lease_seconds: int) -> ClaimedParseJob | None: ...
    def complete_parse_job(self, job_id: UUID, result: ParseResultPayload) -> None: ...
    def fail_parse_job(
        self, job_id: UUID, *, error_code: str, error_message: str
    ) -> None: ...

    # Experiments, Runs, Revisions & Comparison
    def create_experiment(self, space_id: UUID, req: ExperimentCreate) -> ExperimentOut: ...
    def list_experiments(self, space_id: UUID) -> list[ExperimentOut]: ...
    def create_experiment_run(
        self, experiment_id: UUID, req: ExperimentRunCreate
    ) -> ExperimentRunOut: ...
    def patch_experiment_run(
        self, run_id: UUID, req: ExperimentRunPatch
    ) -> ExperimentRunOut: ...
    def get_experiment_run(self, run_id: UUID) -> ExperimentRunOut: ...
    def upsert_experiment_result(
        self, run_id: UUID, req: ExperimentResultUpsertRequest
    ) -> ResultMutationResponse: ...
    def withdraw_experiment_result(
        self, result_id: UUID, req: ExperimentResultWithdrawRequest
    ) -> ResultMutationResponse: ...
    def list_result_revisions(self, result_id: UUID) -> list[ExperimentResultRevisionOut]: ...
    def compare_runs(
        self, baseline_run_id: UUID, candidate_run_id: UUID
    ) -> CompareRunsResponse: ...

    # Research Notes & Drafts
    def create_note(self, space_id: UUID, req: ResearchNoteCreate) -> ResearchNoteOut: ...
    def add_note_revision(
        self, note_id: UUID, req: ResearchNoteRevisionCreate
    ) -> ResearchNoteOut: ...
    def list_notes(self, space_id: UUID) -> list[ResearchNoteOut]: ...
    def list_drafts(self, space_id: UUID, *, status: str | None = None) -> list[ResearchDraftOut]: ...
    def confirm_draft(
        self, draft_id: UUID, req: DraftConfirmRequest
    ) -> DraftConfirmResponse: ...
    def dismiss_draft(self, draft_id: UUID) -> ResearchDraftOut: ...

    # Chat Sessions & Local-Codex Lease Runs
    def create_session(self, space_id: UUID, req: ChatSessionCreate) -> ChatSessionOut: ...
    def list_sessions(self, space_id: UUID) -> list[ChatSessionOut]: ...
    def get_session_detail(self, session_id: UUID) -> SessionDetailResponse: ...
    def preview_run(self, session_id: UUID, req: RunPreviewRequest) -> RunPreviewResponse: ...
    def prepare_run(
        self, session_id: UUID, req: RunPrepareRequest, *, lease_seconds: int
    ) -> RunPrepareResponse: ...
    def heartbeat_run(
        self, run_id: UUID, req: RunHeartbeatRequest, *, lease_seconds: int
    ) -> RunHeartbeatResponse: ...
    def complete_run(
        self, run_id: UUID, req: RunCompleteRequest
    ) -> RunCompleteResponse: ...
    def fail_run(self, run_id: UUID, req: RunFailRequest) -> ChatRunOut: ...
    def cancel_run(self, run_id: UUID) -> RunCancelResponse: ...
    def get_chat_message(self, message_id: UUID) -> ChatMessageOut: ...
