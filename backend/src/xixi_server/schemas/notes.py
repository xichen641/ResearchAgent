from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field

from xixi_server.schemas.common import (
    DependencyRelation,
    DependencyTargetKind,
    DraftStatus,
    NoteAction,
    NoteInformationType,
    NoteKind,
    RevisionStatus,
    SourceType,
    StrictModel,
)


class DependencyLinkInput(StrictModel):
    relation: DependencyRelation = "depends_on"
    target_kind: DependencyTargetKind
    target_id: UUID
    target_revision: int | None = Field(default=None, ge=1)
    document_version_id: UUID | None = None
    quote: str | None = Field(default=None, max_length=2000)


class DependencyLinkOut(BaseModel):
    id: UUID
    note_id: UUID
    note_revision: int
    relation: DependencyRelation
    target_kind: DependencyTargetKind
    target_id: UUID
    target_revision: int | None = None
    document_version_id: UUID | None = None
    quote: str | None = None


class DependencyIssue(BaseModel):
    target_kind: DependencyTargetKind
    target_id: UUID
    expected_revision: int | None = None
    current_revision: int | None = None
    current_status: str
    reason: str
    path: list[str]


class ResearchNoteCreate(StrictModel):
    operation_id: UUID
    kind: NoteKind
    information_type: NoteInformationType = "user_view"
    title: str = Field(min_length=1, max_length=300)
    body_md: str = Field(min_length=1, max_length=20000)
    scope_note: str = Field(default="", max_length=2000)
    reason: str = Field(default="", max_length=1000)
    links: list[DependencyLinkInput] = Field(default_factory=list)


class ResearchNoteRevisionCreate(StrictModel):
    operation_id: UUID
    expected_revision: int = Field(ge=1)
    action: NoteAction = "correct"
    title: str | None = Field(default=None, min_length=1, max_length=300)
    body_md: str | None = Field(default=None, min_length=1, max_length=20000)
    scope_note: str | None = Field(default=None, max_length=2000)
    reason: str = Field(default="", max_length=1000)
    links: list[DependencyLinkInput] | None = None


class ResearchNoteRevisionOut(BaseModel):
    note_id: UUID
    revision: int
    space_id: UUID
    records_revision: int
    operation_id: UUID
    action: NoteAction
    status: RevisionStatus
    information_type: NoteInformationType
    title: str
    body_md: str
    scope_note: str
    source_type: SourceType
    source_draft_id: UUID | None = None
    source_run_id: UUID | None = None
    reason: str
    links: list[DependencyLinkOut] = Field(default_factory=list)
    created_at: datetime


class ResearchNoteOut(BaseModel):
    id: UUID
    space_id: UUID
    kind: NoteKind
    current_revision: int
    created_at: datetime
    latest: ResearchNoteRevisionOut
    needs_review: bool = False
    stale_issues: list[DependencyIssue] = Field(default_factory=list)


class DependencySnapshotItem(BaseModel):
    target_kind: DependencyTargetKind
    target_id: UUID
    target_revision: int | None = None
    document_version_id: UUID | None = None
    quote: str | None = None


class DraftCandidatePayload(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    body_md: str = Field(min_length=1, max_length=20000)
    scope_note: str = Field(default="", max_length=2000)
    information_type: NoteInformationType = "ai_inference"
    links: list[DependencyLinkInput] = Field(default_factory=list)


class ResearchDraftOut(BaseModel):
    id: UUID
    space_id: UUID
    session_id: UUID
    run_id: UUID
    message_id: UUID
    draft_kind: NoteKind
    target_note_id: UUID | None = None
    expected_target_revision: int | None = None
    dependency_snapshot: list[DependencySnapshotItem] = Field(default_factory=list)
    candidate: DraftCandidatePayload
    status: DraftStatus
    operation_id: UUID | None = None
    receipt: dict[str, Any] | None = None
    created_at: datetime
    resolved_at: datetime | None = None


class DraftConfirmRequest(StrictModel):
    operation_id: UUID
    title: str | None = Field(default=None, min_length=1, max_length=300)
    body_md: str | None = Field(default=None, min_length=1, max_length=20000)
    scope_note: str | None = Field(default=None, max_length=2000)
    reason: str = Field(default="确认采纳 AI 草稿", max_length=1000)


class DraftConfirmResponse(BaseModel):
    draft: ResearchDraftOut
    note: ResearchNoteOut
    idempotent_replay: bool = False
