from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field

from xixi_server.schemas.common import (
    ChatRole,
    ChatRunEventType,
    ChatRunStatus,
    ExecutionMode,
    InformationType,
    NoteKind,
    RetrievalMode,
    StrictModel,
)
from xixi_server.schemas.documents import DocumentBlockOut, PaperExcerptOut
from xixi_server.schemas.experiments import CompareRunsResponse, ExperimentRunOut
from xixi_server.schemas.notes import ResearchDraftOut


class ChatSessionCreate(StrictModel):
    title: str = Field(default="新研究讨论", min_length=1, max_length=200)


class ChatSessionOut(BaseModel):
    id: UUID
    space_id: UUID
    title: str
    created_at: datetime
    updated_at: datetime
    active_run_id: UUID | None = None


class RouteSnapshot(StrictModel):
    adapter: str = Field(min_length=1, max_length=80)
    provider_id: str = Field(min_length=1, max_length=80)
    model_id: str = Field(min_length=1, max_length=120)
    effort: str = Field(default="medium", max_length=32)
    billing_mode: Literal["local_subscription", "api_key", "local_model"] = "local_subscription"
    capability_slot: Literal["primary_chat", "auxiliary", "vision"] = "primary_chat"
    catalog_revision: str = Field(default="local-v1", max_length=80)
    retrieval_mode: RetrievalMode = "pg_lexical_only"
    vision_enabled: bool = False


class RunInputScopeRequest(StrictModel):
    document_version_ids: list[UUID] = Field(default_factory=list)
    excerpt_ids: list[UUID] = Field(default_factory=list)
    block_ids: list[UUID] = Field(default_factory=list)
    run_ids: list[UUID] = Field(default_factory=list)
    compare_baseline_run_id: UUID | None = None
    compare_candidate_run_id: UUID | None = None
    history_limit: int = Field(default=8, ge=0, le=30)


class RunPreviewRequest(StrictModel):
    prompt: str = Field(min_length=1, max_length=20000)
    scope: RunInputScopeRequest = Field(default_factory=RunInputScopeRequest)
    route: RouteSnapshot


class OutboundItemSummary(BaseModel):
    kind: Literal["excerpt", "block", "experiment_run", "comparison", "history_message"]
    id: str
    label: str
    char_count: int
    revision: int | None = None


class RunPreviewResponse(BaseModel):
    space_id: UUID
    session_id: UUID
    records_revision: int
    retrieval_mode: RetrievalMode = "pg_lexical_only"
    destination_notice: str
    total_outbound_chars: int
    allowed_document_version_ids: list[UUID] = Field(default_factory=list)
    items: list[OutboundItemSummary] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class RunPrepareRequest(StrictModel):
    client_request_id: UUID
    prompt: str = Field(min_length=1, max_length=20000)
    scope: RunInputScopeRequest = Field(default_factory=RunInputScopeRequest)
    route: RouteSnapshot
    execution_mode: ExecutionMode = "client_local_codex"


class HistoryMessageBrief(BaseModel):
    id: UUID
    sequence: int
    role: ChatRole
    content_text: str


class LockedEvidenceBundle(BaseModel):
    space_id: UUID
    space_name: str
    space_goal: str
    session_id: UUID
    records_revision: int
    retrieval_mode: RetrievalMode = "pg_lexical_only"
    allowed_document_version_ids: list[UUID] = Field(default_factory=list)
    excerpts: list[PaperExcerptOut] = Field(default_factory=list)
    blocks: list[DocumentBlockOut] = Field(default_factory=list)
    experiment_runs: list[ExperimentRunOut] = Field(default_factory=list)
    comparison: CompareRunsResponse | None = None
    recent_history: list[HistoryMessageBrief] = Field(default_factory=list)
    system_instructions: str
    developer_instructions: str
    user_prompt: str


class RunPrepareResponse(BaseModel):
    run_id: UUID
    session_id: UUID
    user_message_id: UUID
    status: ChatRunStatus
    execution_generation: int
    lease_expires_at: datetime
    accepted_records_revision: int
    analysis_records_revision: int
    idempotent_replay: bool = False
    locked_bundle: LockedEvidenceBundle
    output_json_schema: dict[str, Any]
    max_tool_calls: int = 6


class RunHeartbeatRequest(StrictModel):
    execution_generation: int = Field(ge=1)
    stage: str | None = Field(default=None, max_length=80)
    detail: str | None = Field(default=None, max_length=500)


class RunHeartbeatResponse(BaseModel):
    run_id: UUID
    execution_generation: int
    lease_expires_at: datetime
    status: ChatRunStatus


# --- Outer Research Harness Pydantic v2 Single Source of Truth ---


class VerifiedCitation(BaseModel):
    document_version_id: str
    block_id: str | None = None
    excerpt_id: str | None = None
    page_number: int = Field(ge=1)
    quote: str = Field(min_length=1, max_length=4000)
    verified: bool = True
    verification_note: str | None = None


class AnswerBlock(BaseModel):
    information_type: InformationType
    title: str = Field(default="", max_length=200)
    text: str = Field(min_length=1, max_length=20000)
    citations: list[VerifiedCitation] = Field(default_factory=list)


class DraftProposalInput(BaseModel):
    draft_kind: NoteKind
    title: str = Field(min_length=1, max_length=300)
    body_md: str = Field(min_length=1, max_length=20000)
    scope_note: str = Field(default="", max_length=2000)
    depends_on_result_ids: list[str] = Field(default_factory=list)


class CodexResearchAnswerOutput(BaseModel):
    """Structured output contract enforced on local Codex and verified by the server."""

    summary: str = Field(min_length=1, max_length=4000)
    blocks: list[AnswerBlock] = Field(min_length=1)
    warnings: list[str] = Field(default_factory=list)
    draft_proposals: list[DraftProposalInput] = Field(default_factory=list)


def build_codex_output_json_schema() -> dict[str, Any]:
    """Return an OpenAI/Codex strict-mode compatible JSON Schema derived from Pydantic v2."""
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["summary", "blocks", "warnings", "draft_proposals"],
        "properties": {
            "summary": {"type": "string"},
            "blocks": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["information_type", "title", "text", "citations"],
                    "properties": {
                        "information_type": {
                            "type": "string",
                            "enum": [
                                "paper_evidence",
                                "user_view",
                                "ai_inference",
                                "hypothesis",
                                "user_result",
                            ],
                        },
                        "title": {"type": "string"},
                        "text": {"type": "string"},
                        "citations": {
                            "type": "array",
                            "items": {
                                "type": "object",
                                "additionalProperties": False,
                                "required": [
                                    "document_version_id",
                                    "block_id",
                                    "excerpt_id",
                                    "page_number",
                                    "quote",
                                ],
                                "properties": {
                                    "document_version_id": {"type": "string"},
                                    "block_id": {"type": ["string", "null"]},
                                    "excerpt_id": {"type": ["string", "null"]},
                                    "page_number": {"type": "integer"},
                                    "quote": {"type": "string"},
                                },
                            },
                        },
                    },
                },
            },
            "warnings": {"type": "array", "items": {"type": "string"}},
            "draft_proposals": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": [
                        "draft_kind",
                        "title",
                        "body_md",
                        "scope_note",
                        "depends_on_result_ids",
                    ],
                    "properties": {
                        "draft_kind": {
                            "type": "string",
                            "enum": ["observation", "hypothesis", "conclusion", "todo"],
                        },
                        "title": {"type": "string"},
                        "body_md": {"type": "string"},
                        "scope_note": {"type": "string"},
                        "depends_on_result_ids": {
                            "type": "array",
                            "items": {"type": "string"},
                        },
                    },
                },
            },
        },
    }


class RunCompleteRequest(StrictModel):
    execution_generation: int = Field(ge=1)
    raw_text: str | None = Field(default=None, max_length=100000)
    structured_output: CodexResearchAnswerOutput | None = None
    usage: dict[str, Any] | None = None


class RunFailRequest(StrictModel):
    execution_generation: int = Field(ge=1)
    error_code: str = Field(min_length=1, max_length=80)
    error_message: str = Field(min_length=1, max_length=2000)
    usage: dict[str, Any] | None = None


class RunCancelResponse(BaseModel):
    run_id: UUID
    status: ChatRunStatus
    execution_generation: int
    cancelled_at: datetime | None = None


class BasisRef(BaseModel):
    kind: Literal["experiment_result", "document_version", "research_note"]
    id: UUID
    revision: int | None = None
    label: str = ""
    value_display: str | None = None


class StaleBasisDiff(BaseModel):
    kind: Literal["experiment_result", "document_version", "research_note"]
    id: UUID
    label: str
    recorded_revision: int | None = None
    recorded_value_display: str | None = None
    current_revision: int | None = None
    current_status: str
    current_value_display: str | None = None
    reason: str


class StaleBasisOut(BaseModel):
    changed: bool = False
    diffs: list[StaleBasisDiff] = Field(default_factory=list)


class ChatMessageOut(BaseModel):
    id: UUID
    session_id: UUID
    sequence: int
    role: ChatRole
    content_text: str
    blocks: list[AnswerBlock] = Field(default_factory=list)
    basis_refs: list[BasisRef] = Field(default_factory=list)
    draft_ids: list[UUID] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    stale_basis: StaleBasisOut = Field(default_factory=StaleBasisOut)
    created_at: datetime


class ChatRunOut(BaseModel):
    id: UUID
    session_id: UUID
    space_id: UUID
    client_request_id: UUID
    execution_mode: ExecutionMode
    status: ChatRunStatus
    execution_generation: int
    lease_expires_at: datetime | None = None
    user_message_id: UUID
    assistant_message_id: UUID | None = None
    accepted_records_revision: int
    analysis_records_revision: int
    input_scope: dict[str, Any]
    route_snapshot: dict[str, Any]
    usage: dict[str, Any] | None = None
    error_code: str | None = None
    error_message: str | None = None
    created_at: datetime
    completed_at: datetime | None = None
    cancelled_at: datetime | None = None


class RunCompleteResponse(BaseModel):
    run: ChatRunOut
    message: ChatMessageOut
    drafts: list[ResearchDraftOut] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class ChatRunEventOut(BaseModel):
    run_id: UUID
    sequence: int
    execution_generation: int
    event_type: ChatRunEventType
    payload: dict[str, Any]
    created_at: datetime


class SessionDetailResponse(BaseModel):
    session: ChatSessionOut
    messages: list[ChatMessageOut] = Field(default_factory=list)
    runs: list[ChatRunOut] = Field(default_factory=list)
    drafts: list[ResearchDraftOut] = Field(default_factory=list)
