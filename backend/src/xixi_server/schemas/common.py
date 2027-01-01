from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

CenterTab = Literal["reader", "experiments", "compare", "pending"]
DocumentStatus = Literal["active", "deleted"]
ParseStatus = Literal[
    "pending",
    "parsing",
    "ready",
    "fallback_ready",
    "no_text_layer",
    "failed",
]
ParseJobStatus = Literal["queued", "running", "succeeded", "failed", "cancelled"]
BlockType = Literal["heading", "paragraph", "table", "figure", "caption", "equation"]
ExperimentStatus = Literal["active", "archived"]
RunStatus = Literal["planned", "running", "completed", "failed", "aborted"]
ResultAction = Literal["create", "correct", "withdraw"]
RevisionStatus = Literal["active", "withdrawn"]
MetricUnit = Literal["percent", "ratio", "raw", "ms", "count"]
MetricDirection = Literal["higher_is_better", "lower_is_better"]
VerificationStatus = Literal["unverified", "log_attached"]
SourceType = Literal["workspace_ui", "confirmed_draft"]
NoteKind = Literal["observation", "hypothesis", "conclusion", "todo"]
NoteAction = Literal["create", "correct", "withdraw", "review"]
NoteInformationType = Literal["user_view", "ai_inference", "hypothesis"]
DependencyRelation = Literal["depends_on", "mentions"]
DependencyTargetKind = Literal[
    "experiment_result",
    "research_note",
    "document_block",
    "paper_excerpt",
]
DraftStatus = Literal["pending", "confirmed", "dismissed", "expired"]
ChatRole = Literal["user", "assistant"]
ExecutionMode = Literal["client_local_codex", "server_managed"]
ChatRunStatus = Literal["queued", "running", "succeeded", "failed", "cancelled"]
ChatRunEventType = Literal[
    "route_locked",
    "progress",
    "draft_created",
    "run_completed",
    "run_failed",
    "run_cancelled",
    "done",
]
InformationType = Literal[
    "paper_evidence",
    "user_view",
    "ai_inference",
    "hypothesis",
    "user_result",
]
RetrievalMode = Literal["pg_lexical_only", "hybrid_pgvector"]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ResearchSpaceOut(BaseModel):
    id: UUID
    slug: str
    name: str
    goal: str
    is_default: bool
    revision: int
    records_revision: int
    created_at: datetime
    updated_at: datetime


class ParserAvailabilityOut(BaseModel):
    configured_backend: str
    mineru_available: bool
    docling_available: bool
    pypdfium2_available: bool
    active_parser: str
    fallback_only: bool


class SystemInfoResponse(BaseModel):
    service: str = "xixi-server"
    version: str
    pg_connected: bool
    pg_version: str
    retrieval_mode: RetrievalMode = "pg_lexical_only"
    parser: ParserAvailabilityOut
    default_space: ResearchSpaceOut


class LayoutPrefs(BaseModel):
    leftWidth: int = Field(default=232, ge=56, le=480)
    leftCollapsed: bool = False
    rightWidth: int = Field(default=368, ge=260, le=640)
    rightCollapsed: bool = False


class WorkspaceViewStateOut(BaseModel):
    space_id: UUID
    active_center_tab: CenterTab = "reader"
    open_tabs: list[dict[str, Any]] = Field(default_factory=list)
    active_document_version_id: UUID | None = None
    active_pdf_page: int = Field(default=1, ge=1)
    active_pdf_scroll_ratio: float = 0.0
    compare_baseline_run_id: UUID | None = None
    compare_candidate_run_id: UUID | None = None
    compare_diff_only: bool = True
    active_session_id: UUID | None = None
    selected_excerpt_ids: list[UUID] = Field(default_factory=list)
    selected_run_ids: list[UUID] = Field(default_factory=list)
    layout_prefs: LayoutPrefs = Field(default_factory=LayoutPrefs)
    updated_at: datetime


class WorkspaceViewStateUpdate(StrictModel):
    active_center_tab: CenterTab = "reader"
    open_tabs: list[dict[str, Any]] = Field(default_factory=list)
    active_document_version_id: UUID | None = None
    active_pdf_page: int = Field(default=1, ge=1)
    active_pdf_scroll_ratio: float = Field(default=0.0, ge=0.0, le=1.0)
    compare_baseline_run_id: UUID | None = None
    compare_candidate_run_id: UUID | None = None
    compare_diff_only: bool = True
    active_session_id: UUID | None = None
    selected_excerpt_ids: list[UUID] = Field(default_factory=list)
    selected_run_ids: list[UUID] = Field(default_factory=list)
    layout_prefs: LayoutPrefs = Field(default_factory=LayoutPrefs)


class ErrorDetail(BaseModel):
    code: str
    message: str
    details: dict[str, Any] = Field(default_factory=dict)
